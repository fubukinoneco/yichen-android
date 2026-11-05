"""Bounded, transactional chart progress. PNG ownership stays in payload cache."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time


SESSION_TTL_SECONDS = 3600
MAX_IDENTITY_SESSIONS = 32
MAX_RUN_SESSIONS = 8
MAX_SESSIONS = 128
MAX_STATE_BYTES = 1024 * 1024


class ChartError(RuntimeError):
    def __init__(self, code, *, outcome_unknown=False):
        self.code, self.outcome_unknown = "mobile.data_chart." + code, outcome_unknown
        super().__init__(self.code)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


class ChartSessionStore:
    def __init__(self, root, *, clock=time.time):
        self.root, self.clock = Path(root), clock
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "sessions.sqlite3"
        self._lock = threading.RLock()
        with self._database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS chart_sessions (session_key TEXT PRIMARY KEY, "
                "identity_key TEXT NOT NULL, run_id TEXT NOT NULL, binding_json TEXT NOT NULL, "
                "state_json TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS chart_sessions_expiry ON chart_sessions(expires_at)")
            db.execute("CREATE TABLE IF NOT EXISTS chart_sends (send_key TEXT PRIMARY KEY, run_id TEXT NOT NULL, "
                "fingerprint TEXT NOT NULL, result_json TEXT NOT NULL)")

    @contextmanager
    def _database(self):
        with self._lock:
            db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA busy_timeout=15000")
                db.execute("PRAGMA secure_delete=ON")
                db.execute("BEGIN IMMEDIATE")
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            finally:
                db.close()

    @staticmethod
    def _key(binding, session):
        # A restarted runtime must not turn an interrupted operation into a new
        # session. Its new generation is checked against the durable binding.
        return digest({"binding": {k: v for k, v in binding.items() if k != "runtime_generation"},
            "session": session})

    def mutate(self, binding, session, operation, *, expected_attempt=None):
        key, now = self._key(binding, session), self.clock()
        with self._database() as db:
            self._expire(db, now)
            row = db.execute("SELECT * FROM chart_sessions WHERE session_key=?", (key,)).fetchone()
            if row is not None and row["binding_json"] != encode(binding):
                raise ChartError("session_binding_changed")
            state = json.loads(row["state_json"]) if row is not None else None
            if expected_attempt is not None and (state is None or state.get("attempt") != expected_attempt
                    or state.get("stage") != "rendering"):
                raise ChartError("execution_receipt_unknown", outcome_unknown=True)
            replacement, result = operation(state)
            if replacement is None:
                return result
            material = encode(replacement)
            if len(material.encode("utf-8")) > MAX_STATE_BYTES:
                raise ChartError("session_material_too_large")
            if row is None:
                if (db.execute("SELECT COUNT(*) FROM chart_sessions").fetchone()[0] >= MAX_SESSIONS
                        or db.execute("SELECT COUNT(*) FROM chart_sessions WHERE identity_key=?",
                            (binding["identity_key"],)).fetchone()[0] >= MAX_IDENTITY_SESSIONS
                        or db.execute("SELECT COUNT(*) FROM chart_sessions WHERE identity_key=? AND run_id=?",
                            (binding["identity_key"], binding["run_id"])).fetchone()[0] >= MAX_RUN_SESSIONS):
                    raise ChartError("session_limit")
                db.execute("INSERT INTO chart_sessions VALUES (?,?,?,?,?,?,?)", (key, binding["identity_key"],
                    binding["run_id"], encode(binding), material, now, now + SESSION_TTL_SECONDS))
            else:
                db.execute("UPDATE chart_sessions SET state_json=? WHERE session_key=?", (material, key))
            return result

    def abandon_run(self, run_id):
        with self._database() as db:
            db.execute("DELETE FROM chart_sessions WHERE run_id=?", (str(run_id),))
            db.execute("DELETE FROM chart_sends WHERE run_id=?", (str(run_id),))

    @staticmethod
    def _expire(db, now):
        # A bounded tombstone prevents an active Run from reusing an expired
        # name to redraw an already generated or interrupted session.
        db.execute("UPDATE chart_sessions SET state_json=? WHERE expires_at<=? AND state_json!=?",
            (encode({"stage": "expired"}), now, encode({"stage": "expired"})))

    def purge_expired(self):
        with self._database() as db:
            self._expire(db, self.clock())

    def clean_inactive(self, active):
        with self._database() as db:
            for row in db.execute("SELECT DISTINCT run_id FROM chart_sessions").fetchall():
                if not active(row["run_id"]):
                    db.execute("DELETE FROM chart_sessions WHERE run_id=?", (row["run_id"],))
                    db.execute("DELETE FROM chart_sends WHERE run_id=?", (row["run_id"],))

    def send(self, binding, chart_refs, idempotency_key, prepare):
        key = digest({"binding": binding, "send": idempotency_key})
        fingerprint = digest(chart_refs)
        with self._database() as db:
            self._expire(db, self.clock())
            prior = db.execute("SELECT * FROM chart_sends WHERE send_key=?", (key,)).fetchone()
            if prior is not None:
                if prior["fingerprint"] != fingerprint:
                    raise ChartError("send_idempotency_conflict")
                return {**json.loads(prior["result_json"]), "cached": True}
            rows = db.execute("SELECT * FROM chart_sessions WHERE run_id=? AND binding_json=?",
                (binding["run_id"], encode(binding))).fetchall()
            found = {}
            for row in rows:
                state = json.loads(row["state_json"])
                for receipt in state.get("receipts", []):
                    found[receipt["public"]["chart_ref"]] = receipt
            if any(ref not in found for ref in chart_refs):
                raise ChartError("chart_expired_or_not_owned")
            if db.execute("SELECT COUNT(*) FROM chart_sends WHERE run_id=?", (binding["run_id"],)).fetchone()[0] >= 32:
                raise ChartError("send_limit")
            result = prepare([found[ref] for ref in chart_refs])
            public = {k: v for k, v in result.items() if k != "_response_attachments"}
            db.execute("INSERT INTO chart_sends VALUES (?,?,?,?)", (key, binding["run_id"], fingerprint, encode(public)))
            return result

    def health(self):
        with self._database() as db:
            return {"sessions": db.execute("SELECT COUNT(*) FROM chart_sessions").fetchone()[0],
                "ttl_seconds": SESSION_TTL_SECONDS, "max_sessions": MAX_SESSIONS}
