"""Transactional Android storage for the original M01 formal-memory chain.

Only source ingestion/recall/recovery are implemented here. This is not the
period organizer, cognition graph, social database or protected edit service.
Those owners may share XingshiSqliteDatabase, but cannot bypass its short local
transactions with model calls or identity-password prompts inside a transaction.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from xingshi_contracts import (
    AuthenticatedXingshiScope, CanonicalJsonPort, ExactIntegerCanonicalJson,
    INGEST_RENDERER_VERSION, MAX_I64, MAX_LEASE_MS, MAX_OUTPUT_BYTES, MAX_TEXT_BYTES,
    MIN_LEASE_MS, MIN_OUTPUT_BYTES, M01Entry, M01IngestResult, M01Page, PROJECTION_VERSION,
    XingshiAccessDenied, XingshiAccessPort, XingshiIntegrityError, XingshiInvalidRequest,
    XingshiLeaseConflict, XingshiSourceConflict, canonical_bytes, canonical_hash,
    checked_hash, checked_int, checked_text, hash_without_field,
)
from xingshi_projection import (
    MAX_LOCAL_DATE_ORDINAL, audit_source, canonical_memory_identity, initial_closure,
    model_visible, prepare_entry, public_timestamp, timezone_for_name,
    validate_canonical_memory_id, zones_from_m01,
)


class XingshiSqliteDatabase:
    """One shared connection/lock; independently versioned Android components."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._connection = sqlite3.connect(str(self.path), timeout=5, isolation_level=None,
                                           check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.execute("PRAGMA synchronous = FULL")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._connection.execute("PRAGMA cache_size = -4096")
        self._connection.create_function("xingshi_lower", 1,
                                         lambda value: value.lower() if isinstance(value, str) else None,
                                         deterministic=True)
        self._closed = False
        self._transaction_token = None

    @contextmanager
    def transaction(self, write: bool = True) -> Iterator[sqlite3.Connection]:
        with self.lock:
            if self._closed or self._connection.in_transaction:
                raise XingshiIntegrityError("xingshi.sqlite.closed_or_nested_transaction")
            self._connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._transaction_token = object()
            try:
                yield self._connection
                self._connection.execute("COMMIT")
            except BaseException:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")
                raise
            finally:
                self._transaction_token = None

    def initialize_schema(self, component: str, version: int,
                          statements: Sequence[str]) -> None:
        checked_text(component)
        checked_int(version, minimum=1)
        with self.transaction() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS xingshi_schema_versions (component TEXT PRIMARY KEY, version INTEGER NOT NULL CHECK(version > 0))")
            row = connection.execute("SELECT version FROM xingshi_schema_versions WHERE component=?", (component,)).fetchone()
            if row is not None:
                if row["version"] != version:
                    raise XingshiIntegrityError("xingshi.sqlite.schema_version_unsupported")
                return
            for statement in statements:
                connection.execute(statement)
            connection.execute("INSERT INTO xingshi_schema_versions(component,version) VALUES (?,?)", (component, version))

    def close(self) -> None:
        with self.lock:
            if not self._closed:
                self._connection.close()
                self._closed = True


_DDL = (
    """CREATE TABLE formal_memory_source_bindings (
        workspace_id TEXT PRIMARY KEY, person_id TEXT NOT NULL, source_scope_id TEXT NOT NULL,
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms > 0))""",
    """CREATE TABLE formal_settings (
        workspace_id TEXT PRIMARY KEY REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)), timezone_name TEXT NOT NULL,
        binding_profile_id TEXT NOT NULL CHECK(binding_profile_id='xingshi.default.formal.v2.long_task'),
        revision INTEGER NOT NULL CHECK(revision>0), created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>=created_at_unix_ms))""",
    """CREATE TABLE organizer_write_leases (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        lease_id TEXT NOT NULL, holder_id TEXT NOT NULL, scope TEXT NOT NULL CHECK(scope='formal_memory'),
        acquired_at_unix_ms INTEGER NOT NULL CHECK(acquired_at_unix_ms>0),
        expires_at_unix_ms INTEGER NOT NULL CHECK(expires_at_unix_ms>acquired_at_unix_ms),
        released_at_unix_ms INTEGER,
        PRIMARY KEY(workspace_id,lease_id),
        CHECK(released_at_unix_ms IS NULL OR released_at_unix_ms>=acquired_at_unix_ms))""",
    """CREATE TABLE formal_memory_m01_watermarks (
        workspace_id TEXT PRIMARY KEY REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        highest_contiguous_origin_m01_seq INTEGER NOT NULL CHECK(highest_contiguous_origin_m01_seq>=0),
        updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>0))""",
    """CREATE TABLE formal_memory_organizer_commit_heads (
        workspace_id TEXT PRIMARY KEY REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        highest_contiguous_organizer_input_seq INTEGER NOT NULL CHECK(highest_contiguous_organizer_input_seq>=0),
        updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>0))""",
    """CREATE TABLE formal_memory_local_date_ordinals (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        workspace_local_date TEXT NOT NULL CHECK(length(workspace_local_date)=8 AND workspace_local_date NOT GLOB '*[^0-9]*'),
        last_allocated_ordinal INTEGER NOT NULL CHECK(last_allocated_ordinal BETWEEN 0 AND 1125899906842623),
        updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>0),
        PRIMARY KEY(workspace_id,workspace_local_date))""",
    """CREATE TABLE formal_memory_identity_registry (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        canonical_memory_id TEXT NOT NULL CHECK(length(canonical_memory_id)=34),
        identity_kind TEXT NOT NULL CHECK(identity_kind='current'), physical_memory_id TEXT NOT NULL,
        experienced_at_unix_ms INTEGER NOT NULL CHECK(experienced_at_unix_ms>0),
        workspace_local_date TEXT NOT NULL CHECK(length(workspace_local_date)=8 AND workspace_local_date NOT GLOB '*[^0-9]*'),
        local_date_ordinal INTEGER NOT NULL CHECK(local_date_ordinal BETWEEN 1 AND 1125899906842623),
        origin_m01_information_id TEXT NOT NULL CHECK(length(origin_m01_information_id) BETWEEN 1 AND 512),
        origin_m01_final_hash TEXT NOT NULL CHECK(length(origin_m01_final_hash)=64 AND origin_m01_final_hash NOT GLOB '*[^0-9a-f]*'),
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        PRIMARY KEY(workspace_id,canonical_memory_id), CHECK(physical_memory_id=canonical_memory_id),
        UNIQUE(workspace_id,experienced_at_unix_ms,physical_memory_id),
        UNIQUE(workspace_id,origin_m01_information_id), UNIQUE(workspace_id,workspace_local_date,local_date_ordinal))""",
    """CREATE TABLE formal_memory_identity_aliases (
        workspace_id TEXT NOT NULL, alias_id TEXT NOT NULL, canonical_memory_id TEXT NOT NULL,
        alias_kind TEXT NOT NULL CHECK(alias_kind='m01_sequence'),
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        PRIMARY KEY(workspace_id,alias_id),
        FOREIGN KEY(workspace_id,canonical_memory_id) REFERENCES formal_memory_identity_registry(workspace_id,canonical_memory_id) ON DELETE RESTRICT)""",
    """CREATE TABLE formal_memory_records (
        workspace_id TEXT NOT NULL, experienced_at_unix_ms INTEGER NOT NULL CHECK(experienced_at_unix_ms>0),
        memory_id TEXT NOT NULL, canonical_memory_id TEXT NOT NULL CHECK(memory_id=canonical_memory_id),
        memory_channel_scope_id TEXT NOT NULL CHECK(length(memory_channel_scope_id) BETWEEN 1 AND 160),
        memory_kind TEXT NOT NULL CHECK(memory_kind='m01.final_standard_information'),
        content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 65536 AND length(CAST(content AS BLOB))<=262144),
        context_json TEXT NOT NULL CHECK(json_valid(context_json) AND json_type(context_json)='object'),
        source_refs_json TEXT NOT NULL CHECK(json_valid(source_refs_json) AND json_type(source_refs_json)='array'),
        importance INTEGER NOT NULL CHECK(importance BETWEEN 0 AND 100), is_core INTEGER NOT NULL CHECK(is_core IN (0,1)),
        source_thread_id TEXT, source_run_id TEXT, source_event_id TEXT, write_lease_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision>0), created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>=created_at_unix_ms),
        origin_m01_seq INTEGER NOT NULL CHECK(origin_m01_seq>0), origin_m01_information_id TEXT NOT NULL,
        origin_m01_final_hash TEXT NOT NULL CHECK(length(origin_m01_final_hash)=64 AND origin_m01_final_hash NOT GLOB '*[^0-9a-f]*'),
        origin_m01_journal_content_hash TEXT NOT NULL CHECK(length(origin_m01_journal_content_hash)=64 AND origin_m01_journal_content_hash NOT GLOB '*[^0-9a-f]*'),
        final_standard_information_json TEXT NOT NULL CHECK(json_valid(final_standard_information_json) AND json_type(final_standard_information_json)='object'),
        zone_schema_version INTEGER NOT NULL CHECK(zone_schema_version=1),
        path_json TEXT NOT NULL CHECK(json_valid(path_json) AND json_type(path_json)='object'),
        ingress_domain TEXT NOT NULL, stable_endpoint TEXT NOT NULL, activity_scope TEXT NOT NULL,
        memory_type TEXT NOT NULL CHECK(length(memory_type) BETWEEN 3 AND 321),
        source_identity_json TEXT NOT NULL CHECK(json_valid(source_identity_json) AND json_type(source_identity_json)='object'),
        body_parts_json TEXT NOT NULL CHECK(json_valid(body_parts_json) AND json_type(body_parts_json)='array' AND json_array_length(body_parts_json)>0),
        relations_json TEXT NOT NULL CHECK(json_valid(relations_json) AND json_type(relations_json)='array'),
        memory_status TEXT NOT NULL CHECK(memory_status IN ('complete','partial','conflict','damaged')),
        status_report_json TEXT, is_model_visible INTEGER NOT NULL CHECK(is_model_visible IN (0,1)),
        PRIMARY KEY(workspace_id,canonical_memory_id), UNIQUE(workspace_id,origin_m01_seq),
        CHECK((memory_status='complete' AND status_report_json IS NULL) OR
              (memory_status<>'complete' AND status_report_json IS NOT NULL AND json_valid(status_report_json) AND json_type(status_report_json)='object')),
        FOREIGN KEY(workspace_id,canonical_memory_id) REFERENCES formal_memory_identity_registry(workspace_id,canonical_memory_id) ON DELETE RESTRICT)""",
    """CREATE TABLE formal_memory_m01_origins (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        origin_m01_seq INTEGER NOT NULL CHECK(origin_m01_seq>0), information_id TEXT NOT NULL,
        final_hash TEXT NOT NULL CHECK(length(final_hash)=64 AND final_hash NOT GLOB '*[^0-9a-f]*'),
        journal_content_hash TEXT NOT NULL CHECK(length(journal_content_hash)=64 AND journal_content_hash NOT GLOB '*[^0-9a-f]*'),
        memory_id TEXT, experienced_at_unix_ms INTEGER NOT NULL CHECK(experienced_at_unix_ms>0),
        ingested_at_unix_ms INTEGER NOT NULL CHECK(ingested_at_unix_ms>0), destination_kind TEXT NOT NULL,
        destination_id TEXT NOT NULL, audit_job_id TEXT, snapshot_sha256 TEXT NOT NULL,
        PRIMARY KEY(workspace_id,origin_m01_seq), UNIQUE(workspace_id,information_id),
        CHECK((destination_kind='formal_memory' AND memory_id IS NOT NULL AND audit_job_id IS NULL AND destination_id=memory_id)
           OR (destination_kind='audit_only' AND memory_id IS NULL AND audit_job_id IS NOT NULL AND destination_id=information_id)),
        FOREIGN KEY(workspace_id,memory_id) REFERENCES formal_memory_identity_registry(workspace_id,canonical_memory_id) ON DELETE RESTRICT)""",
    """CREATE TABLE formal_memory_source_receipts (
        workspace_id TEXT NOT NULL, canonical_memory_id TEXT NOT NULL,
        origin_m01_seq INTEGER NOT NULL CHECK(origin_m01_seq>0), information_id TEXT NOT NULL,
        final_hash TEXT NOT NULL CHECK(length(final_hash)=64 AND final_hash NOT GLOB '*[^0-9a-f]*'),
        journal_content_hash TEXT NOT NULL CHECK(length(journal_content_hash)=64 AND journal_content_hash NOT GLOB '*[^0-9a-f]*'),
        receipt_json TEXT NOT NULL CHECK(json_valid(receipt_json) AND json_type(receipt_json)='object'),
        receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64 AND receipt_sha256 NOT GLOB '*[^0-9a-f]*'),
        received_at_unix_ms INTEGER NOT NULL CHECK(received_at_unix_ms>0),
        PRIMARY KEY(workspace_id,canonical_memory_id), UNIQUE(workspace_id,information_id), UNIQUE(workspace_id,origin_m01_seq),
        FOREIGN KEY(workspace_id,canonical_memory_id) REFERENCES formal_memory_identity_registry(workspace_id,canonical_memory_id) ON DELETE RESTRICT)""",
    """CREATE TABLE formal_memory_organizer_inputs (
        workspace_id TEXT NOT NULL, canonical_memory_id TEXT NOT NULL, input_revision INTEGER NOT NULL CHECK(input_revision>0),
        organizer_input_json TEXT NOT NULL CHECK(json_valid(organizer_input_json) AND json_type(organizer_input_json)='object'),
        organizer_input_sha256 TEXT NOT NULL CHECK(length(organizer_input_sha256)=64 AND organizer_input_sha256 NOT GLOB '*[^0-9a-f]*'),
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0), organizer_input_seq INTEGER NOT NULL CHECK(organizer_input_seq>0),
        origin_kind TEXT NOT NULL CHECK(origin_kind IN ('initial','human_revision','recovery','error_replacement')),
        origin_m01_seq INTEGER, memory_revision INTEGER NOT NULL CHECK(memory_revision>0),
        PRIMARY KEY(workspace_id,canonical_memory_id,input_revision), UNIQUE(workspace_id,organizer_input_seq),
        UNIQUE(workspace_id,canonical_memory_id,organizer_input_sha256),
        CHECK((origin_kind='initial')=(origin_m01_seq IS NOT NULL)),
        FOREIGN KEY(workspace_id,canonical_memory_id) REFERENCES formal_memory_identity_registry(workspace_id,canonical_memory_id) ON DELETE RESTRICT)""",
    """CREATE TABLE formal_memory_revisions (
        workspace_id TEXT NOT NULL, canonical_memory_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
        revision_json TEXT NOT NULL CHECK(json_valid(revision_json) AND json_type(revision_json)='object'),
        organizer_input_revision INTEGER NOT NULL CHECK(organizer_input_revision>0),
        organizer_input_sha256 TEXT NOT NULL CHECK(length(organizer_input_sha256)=64 AND organizer_input_sha256 NOT GLOB '*[^0-9a-f]*'),
        zones_sha256 TEXT NOT NULL CHECK(length(zones_sha256)=64 AND zones_sha256 NOT GLOB '*[^0-9a-f]*'),
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        PRIMARY KEY(workspace_id,canonical_memory_id,revision),
        FOREIGN KEY(workspace_id,canonical_memory_id,organizer_input_revision) REFERENCES formal_memory_organizer_inputs(workspace_id,canonical_memory_id,input_revision) ON DELETE RESTRICT)""",
    "CREATE INDEX formal_memory_context_path ON formal_memory_records(workspace_id,ingress_domain,stable_endpoint,activity_scope,is_model_visible,experienced_at_unix_ms DESC,canonical_memory_id DESC)",
    "CREATE INDEX formal_memory_context_recent ON formal_memory_records(workspace_id,is_model_visible,experienced_at_unix_ms DESC,canonical_memory_id DESC)",
)


class XingshiMemoryStore:
    def __init__(self, database: XingshiSqliteDatabase, *, access_port: XingshiAccessPort | None = None,
                 canonical_port: CanonicalJsonPort | None = None) -> None:
        self.database = database
        self._access = access_port
        self._canonical = canonical_port or ExactIntegerCanonicalJson()
        database.initialize_schema("formal_memory", 1, _DDL)
        from mobile_memory_segments import SEGMENT_COMPONENT, SEGMENT_VERSION, SEGMENT_DDL
        database.initialize_schema(SEGMENT_COMPONENT, SEGMENT_VERSION, SEGMENT_DDL)
        with database.lock:
            database._connection.create_function("xingshi_memory_field", 6, self._storage_sql_field)

    def _authorize(self, scope: AuthenticatedXingshiScope, action: str) -> None:
        if not isinstance(scope, AuthenticatedXingshiScope) or self._access is None:
            raise XingshiAccessDenied()
        scope.validate()
        self._access.authorize(scope, action=action)

    @staticmethod
    def _binding(connection: sqlite3.Connection, scope: AuthenticatedXingshiScope) -> None:
        row = connection.execute("SELECT person_id,source_scope_id FROM formal_memory_source_bindings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
        if row is None or row["person_id"] != scope.person_id or row["source_scope_id"] != scope.source_scope_id:
            raise XingshiAccessDenied("xingshi.formal.source_scope_mismatch")

    def _json(self, value: Any) -> str:
        return canonical_bytes(value, self._canonical).decode("utf-8")

    def _storage_input(self, connection, workspace, memory_id, revision, stored_json):
        from mobile_memory_segments import restore_field
        return restore_field(connection, self._canonical, workspace=workspace, object_id=memory_id,
            version="input:" + str(revision), field="organizer_input_json", text=stored_json)

    def _storage_snapshot(self, connection, workspace, memory_id, origin_seq, stored_json):
        from mobile_memory_segments import restore_field
        return restore_field(connection, self._canonical, workspace=workspace, object_id=memory_id,
            version="source:" + str(origin_seq), field="final_standard_information_json", text=stored_json)

    def _storage_row(self, connection, row):
        from mobile_memory_segments import restore_memory_row
        return restore_memory_row(connection, self._canonical, row)

    def _store_input(self, connection, workspace, memory_id, revision, value):
        from mobile_memory_segments import store_field
        return store_field(connection, self._canonical, workspace=workspace, object_id=memory_id,
            version="input:" + str(revision), field="organizer_input_json", text=self._json(value), representation="object")

    def _storage_sql_field(self, workspace, memory_id, origin_seq, revision, field, stored):
        from mobile_memory_segments import IMMUTABLE_FIELDS, is_storage_marker, legacy_content_literal, restore_field
        if self.database._transaction_token is None or type(origin_seq) is not int or type(revision) is not int:
            raise XingshiIntegrityError()
        literal = False
        if field == "content" and is_storage_marker(stored):
            row = self.database._connection.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?",
                (workspace, memory_id)).fetchone()
            literal = (row is not None and row["origin_m01_seq"] == origin_seq
                and row["revision"] == revision and row["content"] == stored
                and legacy_content_literal(row, self._canonical))
        return restore_field(self.database._connection, self._canonical, workspace=workspace, object_id=memory_id,
            version=("source:" + str(origin_seq) if field in IMMUTABLE_FIELDS else "input:" + str(revision)),
            field=field, text=stored, literal=literal)

    def _log_snapshot(self, connection, row):
        from mobile_information_journal import storage_policy
        source = connection.execute("SELECT evidence_json FROM formal_memory_m01_segment_sources WHERE workspace_id=? AND origin_m01_seq=?", (row["workspace_id"], row["origin_m01_seq"])).fetchone()
        policy = storage_policy(json.loads(source[0])) if source is not None else {}
        if policy.get("tool_summary") or policy.get("filtered_response_errors"):
            return {"source": "m01_experience_journal", "information_id": row["origin_m01_information_id"],
                "final_hash": row["origin_m01_final_hash"], "origin_m01_seq": row["origin_m01_seq"],
                "journal_content_hash": row["origin_m01_journal_content_hash"], "raw_details_log_only": True}
        return json.loads(row["final_standard_information_json"])

    def _process_eligibility(self, connection, scope, *, verification_context=None):
        from formal_process_eligibility import FormalProcessEligibility
        if verification_context is None:
            return FormalProcessEligibility(self, connection, scope)
        context = verification_context
        if context.get("connection") is not connection or context.get("scope") != scope:
            raise XingshiIntegrityError("xingshi.formal.process_authority_mismatch")
        key = ("formal_process_eligibility", scope)
        authority = context["authorities"].get(key)
        if authority is None:
            authority = FormalProcessEligibility(self, connection, scope, verification_context=context)
            context["authorities"][key] = authority
        elif authority.memory_store is not self:
            raise XingshiIntegrityError("xingshi.formal.process_authority_mismatch")
        authority._refresh()
        return authority

    def initialize_workspace(self, scope: AuthenticatedXingshiScope, *, timezone_name: str,
                             now_unix_ms: int) -> None:
        self._authorize(scope, "formal_memory.initialize")
        timezone_for_name(timezone_name)
        checked_int(now_unix_ms, minimum=1)
        with self.database.transaction() as connection:
            row = connection.execute("SELECT person_id,source_scope_id FROM formal_memory_source_bindings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
            if row is None:
                connection.execute("INSERT INTO formal_memory_source_bindings VALUES (?,?,?,?)", (scope.workspace_id, scope.person_id, scope.source_scope_id, now_unix_ms))
                connection.execute("INSERT INTO formal_settings VALUES (?,0,?,'xingshi.default.formal.v2.long_task',?,?,?)", (scope.workspace_id, timezone_name, now_unix_ms, now_unix_ms, now_unix_ms))
                connection.execute("INSERT INTO formal_memory_m01_watermarks VALUES (?,0,?)", (scope.workspace_id, now_unix_ms))
                connection.execute("INSERT INTO formal_memory_organizer_commit_heads VALUES (?,0,?)", (scope.workspace_id, now_unix_ms))
            else:
                self._binding(connection, scope)
                settings = connection.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
                if settings is None or settings["timezone_name"] != timezone_name:
                    raise XingshiSourceConflict("xingshi.formal.timezone_binding_conflict")

    def formal_memory_m01_watermark(self, scope: AuthenticatedXingshiScope) -> int:
        self._authorize(scope, "formal_memory.read")
        with self.database.transaction(write=False) as connection:
            self._binding(connection, scope)
            watermark, _ = self._verified_heads(connection, scope.workspace_id)
            return watermark

    def acquire_organizer_write_lease(self, scope: AuthenticatedXingshiScope, *, lease_id: str,
                                      holder_id: str, lease_duration_ms: int,
                                      now_unix_ms: int) -> dict[str, Any]:
        self._authorize(scope, "formal_memory.ingest")
        checked_text(lease_id)
        checked_text(holder_id)
        checked_int(now_unix_ms, minimum=1)
        checked_int(lease_duration_ms, minimum=MIN_LEASE_MS, maximum=MAX_LEASE_MS)
        expires = checked_int(now_unix_ms + lease_duration_ms, minimum=1)
        with self.database.transaction() as connection:
            self._binding(connection, scope)
            connection.execute("DELETE FROM organizer_write_leases WHERE workspace_id=? AND expires_at_unix_ms<=?", (scope.workspace_id, now_unix_ms))
            if connection.execute("SELECT 1 FROM organizer_write_leases WHERE workspace_id=? AND lease_id=?", (scope.workspace_id, lease_id)).fetchone():
                raise XingshiLeaseConflict()
            connection.execute("INSERT INTO organizer_write_leases VALUES (?,?,?,'formal_memory',?,?,NULL)", (scope.workspace_id, lease_id, holder_id, now_unix_ms, expires))
        return {"workspace_id": scope.workspace_id, "lease_id": lease_id, "holder_id": holder_id,
                "scope": "formal_memory", "acquired_at_unix_ms": now_unix_ms,
                "expires_at_unix_ms": expires, "released_at_unix_ms": None}

    def release_organizer_write_lease(self, scope: AuthenticatedXingshiScope, *, lease_id: str,
                                      holder_id: str, released_at_unix_ms: int) -> None:
        self._authorize(scope, "formal_memory.ingest")
        checked_text(lease_id)
        checked_text(holder_id)
        checked_int(released_at_unix_ms, minimum=1)
        with self.database.transaction() as connection:
            self._binding(connection, scope)
            changed = connection.execute("DELETE FROM organizer_write_leases WHERE workspace_id=? AND lease_id=? AND holder_id=? AND acquired_at_unix_ms<=?", (scope.workspace_id, lease_id, holder_id, released_at_unix_ms)).rowcount
            if changed != 1:
                raise XingshiLeaseConflict()

    def ingest_m01_page(self, scope: AuthenticatedXingshiScope, page: M01Page, *,
                        write_lease_id: str, holder_id: str, ingested_at_unix_ms: int) -> M01IngestResult:
        self._authorize(scope, "formal_memory.ingest")
        if not isinstance(page, M01Page):
            raise XingshiInvalidRequest()
        page.validate()
        checked_text(write_lease_id)
        checked_text(holder_id)
        now = checked_int(ingested_at_unix_ms, minimum=1)
        prepared = tuple(prepare_entry(entry, self._canonical, allow_segmented=True) for entry in page.entries)
        inserted = formal_inserted = duplicate = 0
        memory_ids: list[str] = []
        try:
            with self.database.transaction() as connection:
                self._binding(connection, scope)
                lease = connection.execute("SELECT 1 FROM organizer_write_leases WHERE workspace_id=? AND lease_id=? AND holder_id=? AND scope='formal_memory' AND released_at_unix_ms IS NULL AND acquired_at_unix_ms<=? AND expires_at_unix_ms>?", (scope.workspace_id, write_lease_id, holder_id, now, now)).fetchone()
                if lease is None:
                    raise XingshiLeaseConflict()
                watermark, organizer_head = self._verified_heads(connection, scope.workspace_id)
                settings = connection.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
                if settings is None:
                    raise XingshiIntegrityError()
                if page.source_cursor > watermark or page.source_high_watermark < watermark:
                    raise XingshiSourceConflict()
                for item in prepared:
                    entry = item.entry
                    snapshot_sha = canonical_hash(entry.inline_snapshot, self._canonical)
                    from mobile_information_journal import storage_policy, verify_m01_source
                    from mobile_memory_segments import m01_budget_source, preflight_logical_bytes, preflight_memory_row, store_memory_row
                    if entry.source_evidence is not None:
                        original = verify_m01_source(connection, self._canonical, scope.workspace_id, entry.source_evidence,
                            expected_sequence=entry.origin_m01_seq, expected_information_id=entry.information_id,
                            expected_final_hash=entry.final_hash, expected_journal_hash=entry.journal_content_hash)
                        if original != entry.inline_snapshot:
                            raise XingshiIntegrityError()
                        encoded_evidence = self._json(entry.source_evidence)
                        source = connection.execute("SELECT * FROM formal_memory_m01_segment_sources WHERE workspace_id=? AND origin_m01_seq=?", (scope.workspace_id, entry.origin_m01_seq)).fetchone()
                        if source is None:
                            connection.execute("INSERT INTO formal_memory_m01_segment_sources VALUES (?,?,?,?,?,?)", (scope.workspace_id, entry.origin_m01_seq, entry.information_id, entry.final_hash, entry.journal_content_hash, encoded_evidence))
                        elif (source["information_id"] != entry.information_id or source["final_hash"] != entry.final_hash
                                or source["journal_content_hash"] != entry.journal_content_hash or source["evidence_json"] != encoded_evidence):
                            raise XingshiSourceConflict()
                    diagnostic = storage_policy(entry.source_evidence).get("diagnostic_only") is True
                    old_diagnostic = connection.execute("SELECT * FROM formal_memory_diagnostic_origins WHERE workspace_id=? AND origin_m01_seq=?", (scope.workspace_id, entry.origin_m01_seq)).fetchone()
                    if old_diagnostic is not None:
                        if (not diagnostic or old_diagnostic["information_id"] != entry.information_id
                                or old_diagnostic["final_hash"] != entry.final_hash or old_diagnostic["journal_content_hash"] != entry.journal_content_hash
                                or old_diagnostic["snapshot_sha256"] != snapshot_sha or old_diagnostic["experienced_at_unix_ms"] != item.experienced_at_unix_ms
                                or old_diagnostic["source_evidence_json"] != self._json(entry.source_evidence) or entry.origin_m01_seq > watermark):
                            raise XingshiSourceConflict()
                        duplicate += 1
                        continue
                    old = connection.execute("SELECT * FROM formal_memory_m01_origins WHERE workspace_id=? AND origin_m01_seq=?", (scope.workspace_id, entry.origin_m01_seq)).fetchone()
                    if old is not None:
                        matches = (old["information_id"] == entry.information_id and old["final_hash"] == entry.final_hash
                                   and old["journal_content_hash"] == entry.journal_content_hash
                                   and old["experienced_at_unix_ms"] == item.experienced_at_unix_ms
                                   and old["snapshot_sha256"] == snapshot_sha)
                        if old["destination_kind"] == "audit_only":
                            matches = matches and item.audit is not None and old["audit_job_id"] == item.audit[0]
                        elif old["memory_id"] is not None:
                            matches = matches and old["memory_id"] == old["destination_id"]
                            self._read_verified(connection, scope.workspace_id, old["memory_id"])
                        else:
                            matches = False
                        if not matches:
                            raise XingshiSourceConflict()
                        if entry.origin_m01_seq > watermark:
                            raise XingshiIntegrityError()
                        if old["memory_id"]:
                            memory_ids.append(old["memory_id"])
                        duplicate += 1
                        continue
                    if connection.execute("SELECT 1 FROM formal_memory_m01_origins WHERE workspace_id=? AND information_id=? UNION ALL SELECT 1 FROM formal_memory_diagnostic_origins WHERE workspace_id=? AND information_id=?", (scope.workspace_id, entry.information_id, scope.workspace_id, entry.information_id)).fetchone():
                        raise XingshiSourceConflict()
                    if entry.origin_m01_seq != watermark + 1:
                        raise XingshiSourceConflict("xingshi.formal_memory_source_gap")
                    if diagnostic:
                        connection.execute("INSERT INTO formal_memory_diagnostic_origins VALUES (?,?,?,?,?,?,?,?,?,?)", (scope.workspace_id, entry.origin_m01_seq, entry.information_id, entry.final_hash, entry.journal_content_hash, snapshot_sha, item.experienced_at_unix_ms, now, "typed_user_response_error", self._json(entry.source_evidence)))
                        watermark = entry.origin_m01_seq
                        inserted += 1
                        continue
                    audit_job = None
                    if item.audit is not None:
                        job, parent = item.audit
                        if parent is None or connection.execute("SELECT 1 FROM formal_memory_m01_origins WHERE workspace_id=? AND information_id=? AND final_hash=? AND destination_kind='audit_only' AND audit_job_id=?", (scope.workspace_id, parent[0], parent[1], job)).fetchone():
                            audit_job = job
                    memory_id = None
                    if audit_job is None:
                        memory_id, local_date = self._allocate_identity(connection, scope.workspace_id, item.experienced_at_unix_ms, settings["timezone_name"], now)
                        zones = zones_from_m01(memory_id, entry, self._canonical, allow_segmented=True)
                        snapshot = entry.inline_snapshot
                        target, runtime, proof = (snapshot.get(name) for name in ("target", "runtime", "source_proof"))
                        row = {
                            "workspace_id": scope.workspace_id, "experienced_at_unix_ms": item.experienced_at_unix_ms,
                            "memory_id": memory_id, "canonical_memory_id": memory_id,
                            "memory_channel_scope_id": item.source_path_ref, "memory_kind": "m01.final_standard_information",
                            "content": item.content, "context_json": self._json(item.context),
                            "source_refs_json": self._json([f"m01:{entry.origin_m01_seq}"]), "importance": 50, "is_core": 0,
                            "source_thread_id": self._optional_string(target, "thread_id"),
                            "source_run_id": self._optional_string(runtime, "run_id"),
                            "source_event_id": self._optional_string(proof, "external_message_id"),
                            "write_lease_id": write_lease_id, "revision": now, "created_at_unix_ms": now, "updated_at_unix_ms": now,
                            "origin_m01_seq": entry.origin_m01_seq, "origin_m01_information_id": entry.information_id,
                            "origin_m01_final_hash": entry.final_hash, "origin_m01_journal_content_hash": entry.journal_content_hash,
                            "final_standard_information_json": item.snapshot_bytes.decode("utf-8"), "zone_schema_version": 1,
                            "path_json": self._json(zones["path"]), **zones["path"], "memory_type": zones["memory_type"],
                            "source_identity_json": self._json(zones["source_identity"]), "body_parts_json": self._json(zones["body_parts"]),
                            "relations_json": self._json(zones["relations"]), "memory_status": zones["memory_status"]["state"],
                            "status_report_json": self._json(zones["memory_status"]["objective_report"]) if zones["memory_status"]["objective_report"] is not None else None,
                            "is_model_visible": int(model_visible(zones)),
                        }
                        source = m01_budget_source(entry, item.snapshot_bytes)
                        # Use the actual projection, before duplicate closure hashing or writes.
                        preflight_memory_row(row, source=source)
                        receipt, organizer_input, revision = initial_closure(scope.workspace_id, memory_id, entry, zones, now, self._canonical)
                        stored_input = {key: value for key, value in organizer_input.items() if key != "final_standard_information"}
                        input_bytes = canonical_bytes(stored_input, self._canonical)
                        preflight_logical_bytes(input_bytes, field="organizer_input_json", source=source,
                            segmented=len(input_bytes) > MAX_TEXT_BYTES)
                        organizer_head = checked_int(organizer_head + 1, minimum=1)
                        connection.execute("INSERT INTO formal_memory_identity_registry VALUES (?,?,'current',?,?,?,?,?,?,?)", (scope.workspace_id, memory_id, memory_id, item.experienced_at_unix_ms, local_date, self._decode_ordinal(memory_id), entry.information_id, entry.final_hash, now))
                        connection.execute("INSERT INTO formal_memory_identity_aliases VALUES (?,?,?,'m01_sequence',?)", (scope.workspace_id, f"m01:{entry.origin_m01_seq}", memory_id, now))
                        self._insert(connection, "formal_memory_records", store_memory_row(connection, self._canonical, row))
                        connection.execute("INSERT INTO formal_memory_source_receipts VALUES (?,?,?,?,?,?,?,?,?)", (scope.workspace_id, memory_id, entry.origin_m01_seq, entry.information_id, entry.final_hash, entry.journal_content_hash, self._json(receipt), receipt["receipt_sha256"], now))
                        connection.execute("INSERT INTO formal_memory_organizer_inputs VALUES (?,?,?,?,?,?,?,'initial',?,?)", (scope.workspace_id, memory_id, now, self._store_input(connection, scope.workspace_id, memory_id, now, stored_input), organizer_input["input_sha256"], now, organizer_head, entry.origin_m01_seq, now))
                        connection.execute("INSERT INTO formal_memory_revisions VALUES (?,?,?,?,?,?,?,?)", (scope.workspace_id, memory_id, now, self._json(revision), now, organizer_input["input_sha256"], revision["zones_sha256"], now))
                        memory_ids.append(memory_id)
                        formal_inserted += 1
                    connection.execute("INSERT INTO formal_memory_m01_origins VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (scope.workspace_id, entry.origin_m01_seq, entry.information_id, entry.final_hash, entry.journal_content_hash, memory_id, item.experienced_at_unix_ms, now, "formal_memory" if memory_id else "audit_only", memory_id or entry.information_id, audit_job, snapshot_sha))
                    watermark = entry.origin_m01_seq
                    inserted += 1
                if inserted:
                    connection.execute("UPDATE formal_memory_m01_watermarks SET highest_contiguous_origin_m01_seq=?,updated_at_unix_ms=? WHERE workspace_id=?", (watermark, now, scope.workspace_id))
                    connection.execute("UPDATE formal_memory_organizer_commit_heads SET highest_contiguous_organizer_input_seq=?,updated_at_unix_ms=? WHERE workspace_id=?", (organizer_head, now, scope.workspace_id))
        except sqlite3.IntegrityError as exc:
            raise XingshiIntegrityError() from exc
        return M01IngestResult(inserted, formal_inserted, duplicate, tuple(memory_ids), watermark, page.source_high_watermark)

    @staticmethod
    def _insert(connection: sqlite3.Connection, table: str, fields: dict[str, Any]) -> None:
        # Table/column names are internal constants, never caller input.
        columns = ",".join(fields)
        placeholders = ",".join("?" for _ in fields)
        connection.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(fields.values()))

    @staticmethod
    def _decode_ordinal(memory_id: str) -> int:
        from xingshi_projection import ORDINAL_ALPHABET
        value = 0
        for char in memory_id[24:]:
            value = value * 32 + ORDINAL_ALPHABET.index(char)
        return value

    @staticmethod
    def _allocate_identity(connection: sqlite3.Connection, workspace: str, experienced: int,
                            timezone_name: str, now: int) -> tuple[str, str]:
        _, local_date = canonical_memory_identity(experienced, timezone_name, 1)
        row = connection.execute("SELECT last_allocated_ordinal FROM formal_memory_local_date_ordinals WHERE workspace_id=? AND workspace_local_date=?", (workspace, local_date)).fetchone()
        ordinal = checked_int((row[0] if row else 0) + 1, minimum=1, maximum=MAX_LOCAL_DATE_ORDINAL)
        connection.execute("INSERT INTO formal_memory_local_date_ordinals VALUES (?,?,?,?) ON CONFLICT(workspace_id,workspace_local_date) DO UPDATE SET last_allocated_ordinal=excluded.last_allocated_ordinal,updated_at_unix_ms=excluded.updated_at_unix_ms", (workspace, local_date, ordinal, now))
        return canonical_memory_identity(experienced, timezone_name, ordinal)

    def _read_verified(self, connection: sqlite3.Connection, workspace: str, memory_id: str,
                       *, verified_heads: tuple[int, int] | None = None) -> dict[str, Any]:
        """Verify ALL initial closure fields before projecting a memory record."""
        validate_canonical_memory_id(memory_id)
        tables = (
            ("formal_memory_records", "canonical_memory_id"),
            ("formal_memory_identity_registry", "canonical_memory_id"),
            ("formal_memory_source_receipts", "canonical_memory_id"),
        )
        values = [connection.execute(f"SELECT * FROM {table} WHERE workspace_id=? AND {key}=?", (workspace, memory_id)).fetchone()
                  for table, key in tables]
        if any(row is None for row in values):
            raise XingshiIntegrityError()
        memory, identity, receipt_row = values
        memory = self._storage_row(connection, memory)
        origin = connection.execute("SELECT * FROM formal_memory_m01_origins WHERE workspace_id=? AND origin_m01_seq=?", (workspace, memory["origin_m01_seq"])).fetchone()
        revision_row = connection.execute("SELECT * FROM formal_memory_revisions WHERE workspace_id=? AND canonical_memory_id=? AND revision=?", (workspace, memory_id, memory["revision"])).fetchone()
        if origin is None or revision_row is None:
            raise XingshiIntegrityError()
        input_row = connection.execute("SELECT * FROM formal_memory_organizer_inputs WHERE workspace_id=? AND canonical_memory_id=? AND input_revision=?", (workspace, memory_id, revision_row["organizer_input_revision"])).fetchone()
        if input_row is None:
            raise XingshiIntegrityError()
        try:
            snapshot = json.loads(memory["final_standard_information_json"])
            source = connection.execute("SELECT evidence_json FROM formal_memory_m01_segment_sources WHERE workspace_id=? AND origin_m01_seq=?", (workspace, memory["origin_m01_seq"])).fetchone()
            evidence = json.loads(source[0]) if source is not None else None
            if evidence is not None:
                from mobile_information_journal import verify_m01_source
                verified_snapshot = verify_m01_source(connection, self._canonical, workspace, evidence,
                    expected_sequence=memory["origin_m01_seq"], expected_information_id=memory["origin_m01_information_id"],
                    expected_final_hash=memory["origin_m01_final_hash"], expected_journal_hash=memory["origin_m01_journal_content_hash"])
                if verified_snapshot != snapshot:
                    raise XingshiIntegrityError()
            entry = M01Entry(memory["origin_m01_seq"], memory["origin_m01_information_id"], memory["origin_m01_final_hash"], memory["origin_m01_journal_content_hash"], snapshot, evidence)
            prepared = prepare_entry(entry, self._canonical, allow_segmented=True)
            zones = {
                "zone_schema_version": memory["zone_schema_version"], "canonical_memory_id": memory_id,
                "path": json.loads(memory["path_json"]), "memory_type": memory["memory_type"],
                "source_identity": json.loads(memory["source_identity_json"]),
                "body_parts": json.loads(memory["body_parts_json"]), "relations": json.loads(memory["relations_json"]),
                "memory_status": {"state": memory["memory_status"], "objective_report": json.loads(memory["status_report_json"]) if memory["status_report_json"] else None},
            }
            expected_zones = zones_from_m01(memory_id, entry, self._canonical, allow_segmented=True)
            receipt, organizer_input, revision = initial_closure(workspace, memory_id, entry, expected_zones, memory["created_at_unix_ms"], self._canonical)
            stored_input = json.loads(self._storage_input(connection, workspace, memory_id, input_row["input_revision"], input_row["organizer_input_json"]))
            rehydrated_input = {**stored_input, "final_standard_information": snapshot}
            watermark, organizer_head = verified_heads if verified_heads is not None else self._verified_heads(connection, workspace)
            binding = connection.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?", (workspace,)).fetchone()
            if binding is None:
                raise XingshiIntegrityError()
            canonical_id, local_date = canonical_memory_identity(prepared.experienced_at_unix_ms, binding[0], identity["local_date_ordinal"])
            matches = (
                canonical_id == memory_id == memory["memory_id"] == identity["physical_memory_id"] == origin["memory_id"] == origin["destination_id"]
                and identity["identity_kind"] == "current" and identity["workspace_local_date"] == local_date
                and identity["origin_m01_information_id"] == entry.information_id
                and identity["origin_m01_final_hash"] == entry.final_hash
                and identity["experienced_at_unix_ms"] == memory["experienced_at_unix_ms"] == prepared.experienced_at_unix_ms
                and memory["created_at_unix_ms"] == memory["updated_at_unix_ms"] == memory["revision"]
                and memory["revision"] == revision_row["revision"] == revision_row["organizer_input_revision"] == input_row["input_revision"] == input_row["memory_revision"]
                and identity["created_at_unix_ms"] == receipt_row["received_at_unix_ms"] == revision_row["created_at_unix_ms"] == input_row["created_at_unix_ms"] == memory["created_at_unix_ms"]
                and origin["destination_kind"] == "formal_memory" and origin["audit_job_id"] is None
                and origin["information_id"] == receipt_row["information_id"] == entry.information_id
                and origin["final_hash"] == receipt_row["final_hash"] == entry.final_hash
                and origin["journal_content_hash"] == receipt_row["journal_content_hash"] == entry.journal_content_hash
                and origin["origin_m01_seq"] == receipt_row["origin_m01_seq"] == entry.origin_m01_seq
                and origin["experienced_at_unix_ms"] == prepared.experienced_at_unix_ms
                and origin["ingested_at_unix_ms"] == memory["created_at_unix_ms"]
                and origin["snapshot_sha256"] == canonical_hash(snapshot, self._canonical)
                and watermark >= entry.origin_m01_seq and organizer_head >= input_row["organizer_input_seq"]
                and input_row["origin_kind"] == "initial" and input_row["origin_m01_seq"] == entry.origin_m01_seq
                and zones == expected_zones and memory["content"] == prepared.content
                and json.loads(memory["context_json"]) == prepared.context
                and json.loads(memory["source_refs_json"]) == [f"m01:{entry.origin_m01_seq}"]
                and memory["memory_channel_scope_id"] == prepared.source_path_ref
                and memory["importance"] == 50 and memory["is_core"] == 0
                and memory["source_thread_id"] == self._optional_string(snapshot.get("target"), "thread_id")
                and memory["source_run_id"] == self._optional_string(snapshot.get("runtime"), "run_id")
                and memory["source_event_id"] == self._optional_string(snapshot.get("source_proof"), "external_message_id")
                and {key: memory[key] for key in ("ingress_domain", "stable_endpoint", "activity_scope")} == zones["path"]
                and memory["is_model_visible"] == int(model_visible(zones))
                and receipt == json.loads(receipt_row["receipt_json"])
                and receipt["receipt_sha256"] == receipt_row["receipt_sha256"]
                and organizer_input == rehydrated_input
                and organizer_input["input_sha256"] == input_row["organizer_input_sha256"] == revision_row["organizer_input_sha256"]
                and revision == json.loads(revision_row["revision_json"])
                and revision["zones_sha256"] == revision_row["zones_sha256"]
            )
            alias = connection.execute("SELECT canonical_memory_id,alias_kind FROM formal_memory_identity_aliases WHERE workspace_id=? AND alias_id=?", (workspace, f"m01:{entry.origin_m01_seq}")).fetchone()
            if not matches or alias is None or alias["canonical_memory_id"] != memory_id or alias["alias_kind"] != "m01_sequence":
                raise XingshiIntegrityError()
        except (ValueError, TypeError, KeyError, XingshiInvalidRequest) as exc:
            raise XingshiIntegrityError() from exc
        return {
            "record_id": memory_id, **zones, "experienced_at": public_timestamp(memory["experienced_at_unix_ms"]),
            "origin_m01_seq": entry.origin_m01_seq, "renderer_version": INGEST_RENDERER_VERSION,
            "projection_version": PROJECTION_VERSION, "revision": memory["revision"],
            "created_at_unix_ms": memory["created_at_unix_ms"], "modified_at": public_timestamp(memory["revision"]),
        }

    @staticmethod
    def _optional_string(value: Any, key: str) -> str | None:
        result = value.get(key) if isinstance(value, dict) else None
        return result if isinstance(result, str) else None

    def _verified_heads(self, connection: sqlite3.Connection, workspace: str) -> tuple[int, int]:
        origin_row = connection.execute("SELECT highest_contiguous_origin_m01_seq FROM formal_memory_m01_watermarks WHERE workspace_id=?", (workspace,)).fetchone()
        input_row = connection.execute("SELECT highest_contiguous_organizer_input_seq FROM formal_memory_organizer_commit_heads WHERE workspace_id=?", (workspace,)).fetchone()
        from mobile_memory_segments import segment_origin_range, validate_diagnostic_origins
        origins = segment_origin_range(connection, workspace)
        validate_diagnostic_origins(connection, self._canonical, workspace)
        input_tail = connection.execute("SELECT organizer_input_seq FROM formal_memory_organizer_inputs WHERE workspace_id=? ORDER BY organizer_input_seq DESC LIMIT 1", (workspace,)).fetchone()
        if (origin_row is None or input_row is None
                or origin_row[0] != origins[2]
                or origins[2] and (origins[0] != 1 or origins[1] != origin_row[0])
                or input_row[0] != (input_tail[0] if input_tail else 0)):
            raise XingshiIntegrityError("xingshi.formal.committed_head_mismatch")
        return origin_row[0], input_row[0]

    def query_formal_memory_context(self, scope: AuthenticatedXingshiScope, *, path: Any = None,
                                    query_text: str | None = None, limit: int = 50, offset: int = 0,
                                    max_output_bytes: int = MAX_OUTPUT_BYTES, _live_tool_keys=None,
                                    _dialogue_run=None) -> dict[str, Any]:
        """Whole-record page. path=None is AUTHENTICATED active recall.

        Automatic context must supply the trusted full ChannelPath; this API
        never manufactures one from a model channel name or the UI session.
        Its automatic presentation is distinct from source eligibility and
        from the lossless active record read; no stored zone/hash is changed.
        """
        self._authorize(scope, "formal_memory.query")
        checked_int(limit, minimum=1, maximum=50)
        checked_int(offset, maximum=MAX_I64 - limit - 1)
        checked_int(max_output_bytes, minimum=MIN_OUTPUT_BYTES, maximum=MAX_OUTPUT_BYTES)
        if query_text is not None:
            checked_text(query_text, max_bytes=1024)
        where = "workspace_id=? AND is_model_visible=1"
        params: list[Any] = [scope.workspace_id]
        if path is not None:
            from xingshi_contracts import TrustedContextScope
            path_values = TrustedContextScope(scope, path).path_dict()
            where += " AND ingress_domain=? AND stable_endpoint=? AND activity_scope=?"
            params.extend(path_values.values())
        if query_text is not None:
            from mobile_memory_segments import logical_field_expression
            where += " AND (" + " OR ".join(f"xingshi_lower({logical_field_expression(field)}) LIKE ? ESCAPE '\\'" for field in ("content", "memory_kind", "context_json", "body_parts_json", "relations_json")) + ")"
            params.extend(["%" + query_text.lower() + "%"] * 5)
        records: list[dict[str, Any]] = []
        output_bytes = 2
        with self.database.transaction(write=False) as connection:
            self._binding(connection, scope)
            authority = self._process_eligibility(connection, scope)
            authority.verify_page_heads()
            # The public offset remains a source-key position. Skip excluded
            # audit slots without exposing them or ending an otherwise full page.
            keys = connection.execute(f"SELECT canonical_memory_id FROM formal_memory_records WHERE {where} ORDER BY experienced_at_unix_ms DESC,canonical_memory_id DESC LIMIT ? OFFSET ?", (*params, limit + 1, offset)).fetchall()
            scanned = admitted = 0
            truncated = False
            while keys:
                for key in keys:
                    if not authority.source_eligible(key[0]):
                        scanned += 1
                        continue
                    if admitted == limit:
                        truncated = True
                        break
                    record = authority.read_verified(key[0])
                    if path is not None:
                        from mobile_memory_presentation import automatic_memory_record
                        record = automatic_memory_record(record,
                            authority=getattr(self, "_presentation_authority", None), scope=scope, connection=connection,
                            canonical=self._canonical, max_output_bytes=max_output_bytes, live_tool_keys=_live_tool_keys,
                            dialogue_run=_dialogue_run)
                        if record is None:
                            # Keep the same bounded source window. A hidden thought
                            # uses no output bytes and cannot pull older data in.
                            admitted += 1
                            scanned += 1
                            continue
                    record_size = len(canonical_bytes(record, self._canonical))
                    trial_size = output_bytes + record_size + int(bool(records))
                    if trial_size <= max_output_bytes:
                        records.append(record)
                        output_bytes = trial_size
                    admitted += 1
                    scanned += 1
                if truncated or len(keys) < limit + 1:
                    break
                last_id = keys[-1][0]
                last_time = connection.execute("SELECT experienced_at_unix_ms FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, last_id)).fetchone()[0]
                keys = connection.execute(f"SELECT canonical_memory_id FROM formal_memory_records WHERE {where} AND (experienced_at_unix_ms<? OR (experienced_at_unix_ms=? AND canonical_memory_id<?)) ORDER BY experienced_at_unix_ms DESC,canonical_memory_id DESC LIMIT ?", (*params, last_time, last_time, last_id, limit + 1)).fetchall()
        return {"dataset": "formal_memory_context", "records": records, "limit": limit,
                "offset": offset, "next_offset": offset + scanned if truncated else None,
                "output_bytes": output_bytes, "truncated": truncated}

    def get_formal_memory(self, scope: AuthenticatedXingshiScope, memory_id_or_alias: str,
                          *, model_recall: bool = True) -> dict[str, Any] | None:
        self._authorize(scope, "formal_memory.read")
        checked_text(memory_id_or_alias)
        if type(model_recall) is not bool:
            raise XingshiInvalidRequest()
        with self.database.transaction(write=False) as connection:
            self._binding(connection, scope)
            self._verified_heads(connection, scope.workspace_id)
            rows = connection.execute("SELECT canonical_memory_id FROM formal_memory_identity_registry WHERE workspace_id=? AND canonical_memory_id=? UNION SELECT canonical_memory_id FROM formal_memory_identity_aliases WHERE workspace_id=? AND alias_id=? LIMIT 2", (scope.workspace_id, memory_id_or_alias, scope.workspace_id, memory_id_or_alias)).fetchall()
            if not rows:
                return None
            if len(rows) != 1:
                raise XingshiIntegrityError()
            authority = self._process_eligibility(connection, scope)
            record = authority.read_verified(rows[0][0])
            return record if not model_recall or (model_visible(record) and authority.process_eligible(record)) else None

    def formal_memory_recovery_readback(self, scope: AuthenticatedXingshiScope, information_id: str,
                                        expected_final_hash: str) -> dict[str, Any] | None:
        self._authorize(scope, "formal_memory.recovery_readback")
        checked_text(information_id, max_bytes=512)
        checked_hash(expected_final_hash)
        with self.database.transaction(write=False) as connection:
            self._binding(connection, scope)
            watermark, _ = self._verified_heads(connection, scope.workspace_id)
            origin = connection.execute("SELECT * FROM formal_memory_m01_origins WHERE workspace_id=? AND information_id=?", (scope.workspace_id, information_id)).fetchone()
            if origin is None:
                # "No source admitted" and "lost origin of an admitted source"
                # are different recovery outcomes; never acknowledge the latter.
                stray = connection.execute("SELECT 1 FROM formal_memory_source_receipts WHERE workspace_id=? AND information_id=? UNION ALL SELECT 1 FROM formal_memory_identity_registry WHERE workspace_id=? AND origin_m01_information_id=? LIMIT 1", (scope.workspace_id, information_id, scope.workspace_id, information_id)).fetchone()
                if stray is not None:
                    raise XingshiIntegrityError()
                return None
            if origin["destination_kind"] == "audit_only":
                return None
            if origin["final_hash"] != expected_final_hash:
                raise XingshiIntegrityError()
            record = self._read_verified(connection, scope.workspace_id, origin["memory_id"])
            source = connection.execute("SELECT receipt_sha256 FROM formal_memory_source_receipts WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, origin["memory_id"])).fetchone()
            result = {"receipt_schema_version": 1, "workspace_id": scope.workspace_id,
                      "information_id": information_id, "final_hash": expected_final_hash,
                      "journal_content_hash": origin["journal_content_hash"], "origin_m01_seq": origin["origin_m01_seq"],
                      "canonical_memory_id": origin["memory_id"], "formal_revision": record["revision"],
                      "source_receipt_sha256": source[0], "highest_contiguous_origin_m01_seq": watermark}
            result["readback_sha256"] = hash_without_field(result, "readback_sha256", self._canonical)
            return result

    def read_organizer_inputs(self, scope: AuthenticatedXingshiScope, *, after_input_seq: int = 0,
                              limit: int = 50, max_output_bytes: int = MAX_OUTPUT_BYTES) -> dict[str, Any]:
        """Bounded, complete initial inputs; no organization is performed."""
        self._authorize(scope, "formal_memory.organizer_source")
        checked_int(after_input_seq)
        checked_int(limit, minimum=1, maximum=50)
        checked_int(max_output_bytes, minimum=MIN_OUTPUT_BYTES, maximum=MAX_OUTPUT_BYTES)
        records: list[dict[str, Any]] = []
        output_bytes = 2
        next_seq = after_input_seq
        with self.database.transaction(write=False) as connection:
            self._binding(connection, scope)
            _, head = self._verified_heads(connection, scope.workspace_id)
            if after_input_seq > head:
                raise XingshiSourceConflict()
            authority = self._process_eligibility(connection, scope)
            stop = False
            while next_seq < head and len(records) < limit and not stop:
                keys = connection.execute("SELECT canonical_memory_id,input_revision,organizer_input_seq FROM formal_memory_organizer_inputs WHERE workspace_id=? AND organizer_input_seq>? ORDER BY organizer_input_seq LIMIT ?", (scope.workspace_id, next_seq, limit + 1)).fetchall()
                if not keys:
                    raise XingshiIntegrityError("xingshi.formal.organizer_input_gap")
                for key in keys:
                    if key["organizer_input_seq"] != next_seq + 1:
                        raise XingshiIntegrityError("xingshi.formal.organizer_input_gap")
                    if not authority.source_eligible(key["canonical_memory_id"]):
                        next_seq = key["organizer_input_seq"]
                        continue
                    authority.read_verified(key["canonical_memory_id"])
                    row = connection.execute("SELECT organizer_input_json FROM formal_memory_organizer_inputs WHERE workspace_id=? AND canonical_memory_id=? AND input_revision=?", (scope.workspace_id, key["canonical_memory_id"], key["input_revision"])).fetchone()
                    snapshot = connection.execute("SELECT final_standard_information_json FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, key["canonical_memory_id"])).fetchone()
                    source_seq = connection.execute("SELECT origin_m01_seq FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, key["canonical_memory_id"])).fetchone()[0]
                    value = {**json.loads(self._storage_input(connection, scope.workspace_id, key["canonical_memory_id"], key["input_revision"], row[0])),
                        "final_standard_information": json.loads(self._storage_snapshot(connection, scope.workspace_id, key["canonical_memory_id"], source_seq, snapshot[0]))}
                    size = len(canonical_bytes(value, self._canonical))
                    trial = output_bytes + size + int(bool(records))
                    if trial > max_output_bytes:
                        if not records:
                            raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
                        stop = True
                        break
                    records.append(value)
                    output_bytes = trial
                    next_seq = key["organizer_input_seq"]
                    if len(records) == limit:
                        break
        return {"records": records, "highest_contiguous_organizer_input_seq": head,
                "next_after_input_seq": next_seq, "has_more": next_seq < head, "output_bytes": output_bytes}
