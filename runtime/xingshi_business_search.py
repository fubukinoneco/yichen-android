"""Task-triggered SQLite candidate lexing with the unchanged Rust score port.

The approved mobile candidate gate uses Unicode alphanumeric words, literal
substrings, and AND across query words. PG simple URL/email/compound-word
lexemes can differ. Only this gate differs: scoring is the original Rust code.
The bounded in-memory index is refreshed from a verified task snapshot, never
by an idle scan and never by writing the authoritative business database.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import unicodedata
from contextlib import contextmanager

from xingshi_business_contracts import identifier
from xingshi_contracts import (
    XingshiIntegrityError, XingshiInvalidRequest, XingshiSourceConflict,
    checked_int, checked_text,
)

LEXICAL_ADAPTER_VERSION = "android.sqlite-unicode-words.v1"
PAGE_SIZE = 256
MAX_RECORDS = 100000
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
MAX_RECORD_BYTES = 128 * 1024
MAX_TOKENS = 1000000
MAX_CANDIDATES = 32769
MAX_SCORE_BATCH = 128
MAX_SCORE_BATCH_BYTES = 1024 * 1024


def _tokens(value):
    words, word = set(), []
    for character in value.lower():
        if character.isalnum():
            word.append(character)
        elif word:
            words.add("".join(word))
            word.clear()
    if word:
        words.add("".join(word))
    return words


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


class SqliteCognitionSemanticSearch:
    max_snapshot_bytes = MAX_SNAPSHOT_BYTES
    max_records = MAX_RECORDS

    def __init__(self, *, score_port, time_budget_ms=15000):
        if not callable(getattr(score_port, "score_batch", None)):
            raise XingshiSourceConflict("xingshi.formal.semantic_score_unavailable")
        self._score = score_port
        self.time_budget_ms = checked_int(time_budget_ms, minimum=1, maximum=60000)
        self._lock = threading.RLock()
        self._connection = None
        self._scope_key = None
        self._metadata = {}
        self._active_scope = None
        self._deadline = None

    def capabilities(self):
        return {"backend": "sqlite-btree-transient-incremental", "fts5_required": False,
                "lexical_adapter_version": LEXICAL_ADAPTER_VERSION,
                "unicode_version": unicodedata.unidata_version,
                "score_origin": getattr(self._score, "origin", "explicit-score-port"),
                "page_size": PAGE_SIZE, "max_candidates": MAX_CANDIDATES,
                "max_records": MAX_RECORDS, "max_snapshot_bytes": MAX_SNAPSHOT_BYTES,
                "max_record_bytes": MAX_RECORD_BYTES, "max_tokens": MAX_TOKENS,
                "max_score_batch": MAX_SCORE_BATCH, "time_budget_ms": self.time_budget_ms}

    def close(self):
        with self._lock:
            if self._active_scope is not None:
                raise XingshiIntegrityError("xingshi.formal.semantic_snapshot_active")
            self._drop_index()

    def _drop_index(self):
        if self._connection is not None:
            self._connection.close()
        self._connection, self._scope_key, self._metadata = None, None, {}

    def _check_budget(self):
        if self._deadline is not None and time.monotonic() >= self._deadline:
            raise XingshiInvalidRequest("xingshi.formal.semantic_budget_exhausted")

    def _open_index(self):
        connection = None
        try:
            connection = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            if connection.execute("SELECT instr('abcdef','cd')").fetchone()[0] != 3:
                raise sqlite3.DatabaseError()
            connection.execute("CREATE TABLE candidates (cognition_id TEXT PRIMARY KEY, updated_at INTEGER NOT NULL, content_lower TEXT NOT NULL, notes_lower TEXT NOT NULL, tags_lower TEXT NOT NULL, score_text TEXT NOT NULL)")
            connection.execute("CREATE TABLE record_tokens (token TEXT NOT NULL, cognition_id TEXT NOT NULL, PRIMARY KEY(token,cognition_id)) WITHOUT ROWID")
            connection.execute("CREATE INDEX record_token_owner ON record_tokens(cognition_id)")
            connection.execute("CREATE TABLE query_tokens (token TEXT PRIMARY KEY) WITHOUT ROWID")
            connection.execute("CREATE TABLE query_candidates (cognition_id TEXT PRIMARY KEY, updated_at INTEGER NOT NULL)")
            connection.execute("CREATE INDEX query_candidate_order ON query_candidates(updated_at DESC,cognition_id)")
            connection.execute("CREATE INDEX candidate_order ON candidates(updated_at DESC,cognition_id)")
            self._connection = connection
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise XingshiSourceConflict("xingshi.formal.semantic_sqlite_capability_unavailable") from exc

    def _update_index(self, scope, records):
        if not isinstance(records, list) or len(records) > MAX_RECORDS:
            raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
        key = (scope.workspace_id, scope.person_id, scope.source_scope_id, scope.auth_session_id, scope.auth_generation)
        if self._scope_key != key:
            self._drop_index()
        if self._connection is None:
            self._open_index()
        connection = self._connection
        connection.set_progress_handler(lambda: int(time.monotonic() >= self._deadline), 5000)
        metadata, snapshot_bytes, token_count = {}, 0, 0
        connection.execute("BEGIN")
        try:
            for record in records:
                self._check_budget()
                if not isinstance(record, dict) or record.get("workspace_id") != scope.workspace_id:
                    raise XingshiIntegrityError("xingshi.formal.semantic_snapshot_invalid")
                cognition_id = identifier(record.get("cognition_id"))
                if cognition_id in metadata:
                    raise XingshiIntegrityError("xingshi.formal.semantic_snapshot_invalid")
                revision = checked_int(record.get("revision"), minimum=1)
                updated_at = checked_int(record.get("updated_at_unix_ms"), minimum=1)
                content, notes, tags = record.get("content"), record.get("notes"), record.get("tags")
                if not isinstance(content, str) or (notes is not None and not isinstance(notes, str)) or (tags is not None and (not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags))):
                    raise XingshiIntegrityError("xingshi.formal.semantic_snapshot_invalid")
                notes = notes or ""
                tags_text = json.dumps(tags, ensure_ascii=False, separators=(", ", ": ")) if tags is not None else ""
                score_text = content + "\n" + notes + "\n" + tags_text
                raw = score_text.encode("utf-8")
                snapshot_bytes += len(raw)
                if len(raw) > MAX_RECORD_BYTES or snapshot_bytes > MAX_SNAPSHOT_BYTES:
                    raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
                fingerprint = (revision, updated_at, hashlib.sha256(raw).digest(), len(raw))
                previous = self._metadata.get(cognition_id)
                if previous is not None and previous[:4] == fingerprint:
                    record_tokens = previous[4]
                else:
                    words = _tokens(score_text)
                    record_tokens = len(words)
                    connection.execute("DELETE FROM record_tokens WHERE cognition_id=?", (cognition_id,))
                    connection.executemany("INSERT INTO record_tokens VALUES (?,?)", ((word, cognition_id) for word in sorted(words)))
                    connection.execute("INSERT INTO candidates VALUES (?,?,?,?,?,?) ON CONFLICT(cognition_id) DO UPDATE SET updated_at=excluded.updated_at,content_lower=excluded.content_lower,notes_lower=excluded.notes_lower,tags_lower=excluded.tags_lower,score_text=excluded.score_text", (cognition_id, updated_at, content.lower(), notes.lower(), tags_text.lower(), score_text))
                token_count += record_tokens
                if token_count > MAX_TOKENS:
                    raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
                metadata[cognition_id] = (*fingerprint, record_tokens)
            for removed in self._metadata.keys() - metadata.keys():
                self._check_budget()
                connection.execute("DELETE FROM record_tokens WHERE cognition_id=?", (removed,))
                connection.execute("DELETE FROM candidates WHERE cognition_id=?", (removed,))
            self._check_budget()
            connection.execute("COMMIT")
        except BaseException:
            # Do not let an elapsed progress hook prevent rollback itself.
            connection.set_progress_handler(None, 0)
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        self._scope_key, self._metadata = key, metadata

    @contextmanager
    def snapshot(self, scope, *, records, _started=None):
        scope.validate()
        started = time.monotonic() if _started is None else _started
        remaining = max(0, started + self.time_budget_ms / 1000 - time.monotonic())
        if not self._lock.acquire(timeout=remaining):
            raise XingshiInvalidRequest("xingshi.formal.semantic_budget_exhausted")
        if self._active_scope is not None:
            self._lock.release()
            raise XingshiIntegrityError("xingshi.formal.semantic_snapshot_nested")
        try:
            self._deadline = started + self.time_budget_ms / 1000
            self._update_index(scope, records)
            self._active_scope = scope
            try:
                yield self
                self._check_budget()
            finally:
                self._active_scope = None
        except sqlite3.Error as exc:
            self._check_budget()
            raise XingshiSourceConflict("xingshi.formal.semantic_query_unavailable") from exc
        finally:
            if self._connection is not None:
                self._connection.set_progress_handler(None, 0)
            self._deadline = None
            self._lock.release()

    def search(self, scope, *, request, records=None):
        started = time.monotonic()
        if not self._lock.acquire(timeout=self.time_budget_ms / 1000):
            raise XingshiInvalidRequest("xingshi.formal.semantic_budget_exhausted")
        try:
            if self._active_scope is None:
                with self.snapshot(scope, records=records, _started=started):
                    return self._search(scope, request)
            if self._active_scope != scope:
                raise XingshiIntegrityError("xingshi.formal.semantic_snapshot_scope_mismatch")
            return self._search(scope, request)
        finally:
            self._lock.release()

    def _score_rows(self, terms, rows):
        base_bytes = len(_json_bytes({"schema_version": 1, "terms": terms, "candidates": []}))
        batch, batch_bytes, hits = [], base_bytes, []

        def flush():
            if not batch:
                return
            self._check_budget()
            if self._connection.in_transaction:
                raise XingshiIntegrityError("xingshi.formal.semantic_scoring_in_transaction")
            try:
                scores = self._score.score_batch(terms, [row["score_text"] for row in batch])
            except Exception as exc:
                raise XingshiSourceConflict("xingshi.formal.semantic_score_unavailable") from exc
            self._check_budget()
            if not isinstance(scores, list) or len(scores) != len(batch):
                raise XingshiIntegrityError("xingshi.formal.semantic_score_response_invalid")
            for row, score in zip(batch, scores):
                checked_int(score, maximum=1000000)
                if score > 0:
                    hits.append({"cognition_id": row["cognition_id"], "score_micros": score})

        for row in rows:
            encoded_bytes = len(_json_bytes(row["score_text"]))
            if batch and (len(batch) == MAX_SCORE_BATCH or batch_bytes + encoded_bytes + 1 > MAX_SCORE_BATCH_BYTES):
                flush()
                batch, batch_bytes = [], base_bytes
            if batch_bytes + encoded_bytes + bool(batch) > MAX_SCORE_BATCH_BYTES:
                raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
            batch_bytes += encoded_bytes + bool(batch)
            batch.append(row)
        flush()
        return hits

    def _search(self, scope, request):
        self._check_budget()
        if (not isinstance(request, dict) or set(request) != {"workspace_id", "terms", "direction", "max_hits"}
                or request["workspace_id"] != scope.workspace_id
                or request["direction"] not in {"semantic", "reverse_semantic"}):
            raise XingshiInvalidRequest("xingshi.formal.semantic_invalid_request")
        terms = request["terms"]
        if not isinstance(terms, list) or not 1 <= len(terms) <= 64 or any(not isinstance(term, str) for term in terms) or len(set(terms)) != len(terms):
            raise XingshiInvalidRequest("xingshi.formal.semantic_invalid_request")
        for term in terms:
            checked_text(term, max_bytes=512)
            if term != term.strip():
                raise XingshiInvalidRequest("xingshi.formal.semantic_invalid_request")
        max_hits = checked_int(request["max_hits"], minimum=1, maximum=MAX_CANDIDATES)
        query_words = _tokens(" ".join(terms))
        connection = self._connection
        connection.execute("DELETE FROM query_tokens")
        connection.executemany("INSERT INTO query_tokens VALUES (?)", ((word,) for word in sorted(query_words)))
        clauses, parameters = [], []
        for term in terms:
            clauses.append("(instr(content_lower,?)>0 OR instr(notes_lower,?)>0 OR instr(tags_lower,?)>0)")
            parameters.extend([term.lower()] * 3)
        gate = " OR ".join(clauses)
        # PG-style literal OR / query-word AND, with the approved mobile lexer.
        gate += " OR cognition_id IN (SELECT rt.cognition_id FROM record_tokens rt JOIN query_tokens qt ON qt.token=rt.token GROUP BY rt.cognition_id HAVING count(*)=? AND ?>0)"
        parameters.extend([len(query_words), len(query_words)])
        connection.execute("DELETE FROM query_candidates")
        connection.execute("INSERT INTO query_candidates SELECT cognition_id,updated_at FROM candidates WHERE " + gate, parameters)
        if connection.execute("SELECT count(*) FROM query_candidates").fetchone()[0] > max_hits:
            raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
        examined, hits, cursor = 0, [], None
        while True:
            self._check_budget()
            cursor_clause, cursor_parameters = "", []
            if cursor is not None:
                cursor_clause = " WHERE (q.updated_at<? OR (q.updated_at=? AND q.cognition_id>?))"
                cursor_parameters = [cursor[0], cursor[0], cursor[1]]
            rows = connection.execute("SELECT q.cognition_id,q.updated_at,c.score_text FROM query_candidates q JOIN candidates c ON c.cognition_id=q.cognition_id" + cursor_clause + " ORDER BY q.updated_at DESC,q.cognition_id LIMIT ?", [*cursor_parameters, PAGE_SIZE]).fetchall()
            if not rows:
                break
            examined += len(rows)
            if examined > max_hits:
                raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
            hits.extend(self._score_rows(terms, rows))
            cursor = (rows[-1]["updated_at"], rows[-1]["cognition_id"])
            if len(rows) < PAGE_SIZE:
                break
        self._check_budget()
        return sorted(hits, key=lambda hit: (-hit["score_micros"], hit["cognition_id"]))
