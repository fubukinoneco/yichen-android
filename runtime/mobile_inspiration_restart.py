"""One-shot local isolation of legacy Inspiration work, never Workbench recovery.

Only the existing private cold-start permit can write. Normal callers can read a
verified audit or check the original busy rule. Payloads and delivery facts remain
in their original row; no Workbench operation or journal event is issued here.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType

from mobile_cold_start import ABANDONED_REASON, MobileColdStartError, require_cold_start_permit
from xingshi_contracts import XingshiAccessDenied, checked_int, checked_text


_TABLE = "mobile_inspiration_rounds"
_AUDIT = "mobile_cold_start_abandoned_inspiration"
_PAGE_SIZE = 128
_BUSY = ("submitting", "running", "cancelling")
_UNFINISHED = (*_BUSY, "admission_unknown")
_TERMINAL = ("succeeded", "failed", "validation_failed", "stopped", "rejected")
_ROW_COLUMNS = frozenset((
    "round_id", "workspace_id", "request_json", "execution_ref", "status",
    "result_json", "report_json", "ack_disposition", "acked", "created_at",
    "cancel_requested", "cancel_idempotency_key",
))
_AUDIT_COLUMNS = (
    "schema_version", "workspace_id", "round_id", "person_id", "source_scope_id",
    "native_principal_id", "device_id", "execution_ref", "original_status",
    "retained_status", "original_created_at", "original_acked", "had_result",
    "had_report", "original_ack_disposition", "original_cancel_requested",
    "original_cancel_idempotency_key", "disposition", "reason_code",
    "unknown_effects", "abandoned_at_unix_ms", "process_ref",
)
_DDL = """CREATE TABLE IF NOT EXISTS mobile_cold_start_abandoned_inspiration (
    schema_version INTEGER NOT NULL CHECK(schema_version=1),
    workspace_id TEXT NOT NULL, round_id TEXT PRIMARY KEY REFERENCES mobile_inspiration_rounds(round_id),
    person_id TEXT NOT NULL, source_scope_id TEXT NOT NULL,
    native_principal_id TEXT NOT NULL, device_id TEXT NOT NULL, execution_ref TEXT,
    original_status TEXT NOT NULL, retained_status TEXT NOT NULL,
    original_created_at INTEGER NOT NULL CHECK(original_created_at>0),
    original_acked INTEGER NOT NULL CHECK(original_acked=0),
    had_result INTEGER NOT NULL CHECK(had_result IN (0,1)),
    had_report INTEGER NOT NULL CHECK(had_report IN (0,1)),
    original_ack_disposition TEXT, original_cancel_requested INTEGER NOT NULL CHECK(original_cancel_requested IN (0,1)),
    original_cancel_idempotency_key TEXT,
    disposition TEXT NOT NULL CHECK(disposition IN ('restart_abandoned','delivery_abandoned')),
    reason_code TEXT NOT NULL CHECK(reason_code='mobile.restart.task_abandoned'),
    unknown_effects INTEGER NOT NULL CHECK(unknown_effects=1),
    abandoned_at_unix_ms INTEGER NOT NULL CHECK(abandoned_at_unix_ms>0), process_ref TEXT NOT NULL)"""


def _failure(suffix):
    return MobileColdStartError("mobile.restart.inspiration_" + suffix)


@contextmanager
def _store(host, *, write=False, startup=None):
    identity, scope, database = host.identity, host.scope, host.database
    scope.validate()
    with identity.authenticated_operation() as snapshot:
        def check():
            if (host.identity is not identity or host.scope != scope or host.database is not database
                    or host._closed or host.memory.database is not database
                    or host.governance.database is not database or host.governance.identity is not identity):
                raise XingshiAccessDenied("mobile.restart.inspiration_owner_mismatch")
            identity.authorize(scope, action="inspiration.component")
            if not isinstance(snapshot, dict):
                raise XingshiAccessDenied("mobile.restart.inspiration_native_binding_required")
            for field in ("identity_directory", "formal_person_id", "workspace_database_key", "native_principal_id", "device_id"):
                checked_text(snapshot.get(field), max_bytes=4096)
            if snapshot["formal_person_id"] != scope.person_id or snapshot["workspace_database_key"] != scope.workspace_id:
                raise XingshiAccessDenied("mobile.restart.inspiration_native_binding_required")
            root = Path(snapshot["identity_directory"]).resolve() / "mobile_runtime"
            if database.path.resolve() != (root / "xingshi_formal.sqlite3").resolve():
                raise XingshiAccessDenied("mobile.restart.inspiration_storage_mismatch")
            if startup is not None:
                require_cold_start_permit(startup, scope, database)

        check()
        with database.transaction(write=write) as db:
            def check_database():
                check()
                installation, _ = host.governance._root(db, snapshot)
                if installation["source_scope_id"] != scope.source_scope_id:
                    raise XingshiAccessDenied("mobile.restart.inspiration_source_scope_mismatch")
                registry = getattr(host, "namespace_registry", None)
                if registry is None:
                    host.memory._binding(db, scope)
                else:
                    from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry, NamespaceMemoryStore
                    if (type(registry) is not MobileXingshiNamespaceRegistry
                            or registry.identity is not identity or registry.target_scope != scope
                            or registry.targets["formal"] != database.path.resolve()
                            or type(host.memory) is not NamespaceMemoryStore or host.memory.registry is not registry):
                        raise XingshiAccessDenied("mobile.restart.inspiration_owner_mismatch")
                    registry.require_active()
                    if host.cognition_scope != registry.write_scope:
                        raise XingshiAccessDenied("mobile.restart.inspiration_owner_mismatch")
                    # Inspiration retains installation authority; only the DATA
                    # existence check follows the verified current write source.
                    host.memory._binding(db, registry.write_scope)

            check_database()
            binding = {"workspace_id": scope.workspace_id, "person_id": scope.person_id,
                "source_scope_id": scope.source_scope_id, "native_principal_id": snapshot["native_principal_id"],
                "device_id": snapshot["device_id"]}
            yield db, binding
            check_database()


def _tables(db):
    present = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?)", (_TABLE, _AUDIT))}
    if _AUDIT in present and _TABLE not in present:
        raise _failure("audit_orphan")
    if _TABLE in present:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(mobile_inspiration_rounds)")}
        if not _ROW_COLUMNS.issubset(columns):
            raise _failure("schema_unsupported")
    if _AUDIT in present:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(mobile_cold_start_abandoned_inspiration)")}
        if columns != set(_AUDIT_COLUMNS):
            raise _failure("audit_schema_unsupported")
    return present


def _read(db, round_id, workspace_id):
    row = db.execute("SELECT * FROM mobile_inspiration_rounds WHERE round_id=?", (round_id,)).fetchone()
    if row is not None and row["workspace_id"] != workspace_id:
        raise XingshiAccessDenied("mobile.restart.inspiration_workspace_mismatch")
    return dict(row) if row is not None else None


def _validate_row(row, workspace_id):
    if row["workspace_id"] != workspace_id:
        raise XingshiAccessDenied("mobile.restart.inspiration_workspace_mismatch")
    for field in ("round_id", "workspace_id", "status"):
        checked_text(row[field])
    checked_int(row["created_at"], minimum=1)
    checked_int(row["acked"], maximum=1)
    checked_int(row["cancel_requested"], maximum=1)
    if not isinstance(row["request_json"], str):
        raise _failure("row_invalid")
    for field in ("execution_ref", "result_json", "report_json", "ack_disposition", "cancel_idempotency_key"):
        if row[field] is not None and not isinstance(row[field], str):
            raise _failure("row_invalid")


def _disposition(row):
    if row["acked"]:
        return None
    if row["status"] not in (*_UNFINISHED, *_TERMINAL):
        raise _failure("status_invalid")
    if row["result_json"] is not None or row["report_json"] is not None:
        return "delivery_abandoned"
    return "restart_abandoned" if row["status"] in _UNFINISHED else None


def _audit(db, row, binding, *, audit_present):
    saved = db.execute("SELECT * FROM mobile_cold_start_abandoned_inspiration WHERE round_id=?", (row["round_id"],)).fetchone() if audit_present else None
    if saved is None:
        if row["status"] == "restart_abandoned":
            raise _failure("audit_missing")
        return None
    value = dict(saved)
    if set(value) != set(_AUDIT_COLUMNS) or any(value.get(key) != expected for key, expected in binding.items()):
        raise XingshiAccessDenied("mobile.restart.inspiration_audit_binding_mismatch")
    _validate_row(row, binding["workspace_id"])
    expected = {
        "schema_version": 1, "round_id": row["round_id"], "execution_ref": row["execution_ref"],
        "retained_status": row["status"], "original_created_at": row["created_at"],
        "original_acked": row["acked"], "had_result": int(row["result_json"] is not None),
        "had_report": int(row["report_json"] is not None), "original_ack_disposition": row["ack_disposition"],
        "original_cancel_requested": row["cancel_requested"],
        "original_cancel_idempotency_key": row["cancel_idempotency_key"],
        "reason_code": ABANDONED_REASON, "unknown_effects": 1,
    }
    if (any(value.get(key) != expected_value for key, expected_value in expected.items())
            or value["original_acked"] != 0):
        raise _failure("audit_changed")
    original = {**row, "status": value["original_status"]}
    disposition = _disposition(original)
    retained = "restart_abandoned" if disposition == "restart_abandoned" else value["original_status"]
    if disposition is None or value["disposition"] != disposition or row["status"] != retained:
        raise _failure("audit_invalid")
    checked_int(value["abandoned_at_unix_ms"], minimum=1)
    checked_text(value["process_ref"])
    if not value["process_ref"].startswith("android-cold-"):
        raise _failure("audit_invalid")
    return {
        "round_id": value["round_id"], "workspace_id": value["workspace_id"],
        "execution_ref": value["execution_ref"], "original_status": value["original_status"],
        "current_status": row["status"], "disposition": value["disposition"],
        "reason_code": ABANDONED_REASON, "unknown_effects": True,
        "abandoned_at_unix_ms": value["abandoned_at_unix_ms"],
    }


def abandon_cold_start_inspiration(host, *, startup):
    """Isolate old local rounds only before this native process admits workers."""
    require_cold_start_permit(startup, host.scope, host.database)
    if host is not startup.owner.host:
        raise XingshiAccessDenied("mobile.restart.inspiration_owner_mismatch")
    result = {"rounds_abandoned": 0, "deliveries_abandoned": 0, "already_abandoned": 0,
        "table_present": False, "reason_code": ABANDONED_REASON, "unknown_effects_preserved": True}
    with _store(host, write=True, startup=startup) as (db, _):
        if _TABLE not in _tables(db):
            return result
        result["table_present"] = True
        db.execute(_DDL)
        _tables(db)
    after = ""
    while True:
        with _store(host, write=True, startup=startup) as (db, binding):
            _tables(db)
            keys = db.execute("""SELECT r.round_id FROM mobile_inspiration_rounds r
                WHERE r.workspace_id=? AND r.round_id>? AND (
                    (r.acked=0 AND (r.status IN ('submitting','running','cancelling','admission_unknown')
                        OR r.result_json IS NOT NULL OR r.report_json IS NOT NULL))
                    OR r.status='restart_abandoned'
                    OR EXISTS(SELECT 1 FROM mobile_cold_start_abandoned_inspiration a WHERE a.round_id=r.round_id))
                ORDER BY r.round_id LIMIT ?""", (binding["workspace_id"], after, _PAGE_SIZE)).fetchall()
            if not keys:
                break
            for key in keys:
                row = _read(db, key["round_id"], binding["workspace_id"])
                _validate_row(row, binding["workspace_id"])
                if _audit(db, row, binding, audit_present=True) is not None:
                    result["already_abandoned"] += 1
                    continue
                disposition = _disposition(row)
                if disposition is None:
                    continue
                retained = "restart_abandoned" if disposition == "restart_abandoned" else row["status"]
                audit = {
                    "schema_version": 1, **binding, "round_id": row["round_id"],
                    "execution_ref": row["execution_ref"], "original_status": row["status"],
                    "retained_status": retained, "original_created_at": row["created_at"],
                    "original_acked": row["acked"], "had_result": int(row["result_json"] is not None),
                    "had_report": int(row["report_json"] is not None),
                    "original_ack_disposition": row["ack_disposition"],
                    "original_cancel_requested": row["cancel_requested"],
                    "original_cancel_idempotency_key": row["cancel_idempotency_key"],
                    "disposition": disposition, "reason_code": ABANDONED_REASON, "unknown_effects": 1,
                    "abandoned_at_unix_ms": checked_int(host.now(), minimum=1),
                    "process_ref": startup.owner._process_ref,
                }
                db.execute("INSERT INTO mobile_cold_start_abandoned_inspiration (" + ",".join(_AUDIT_COLUMNS)
                    + ") VALUES (" + ",".join("?" for _ in _AUDIT_COLUMNS) + ")",
                    tuple(audit[column] for column in _AUDIT_COLUMNS))
                # Freeze the exact row, including nullable content, without hashing
                # or duplicating potentially large original payloads in the audit.
                if disposition == "restart_abandoned":
                    changed = db.execute("""UPDATE mobile_inspiration_rounds SET status=?
                        WHERE round_id=? AND workspace_id=? AND status=? AND execution_ref IS ?
                        AND request_json IS ? AND result_json IS ? AND report_json IS ?
                        AND acked=? AND ack_disposition IS ? AND created_at=?
                        AND cancel_requested=? AND cancel_idempotency_key IS ?""",
                        (retained, row["round_id"], row["workspace_id"], row["status"], row["execution_ref"],
                         row["request_json"], row["result_json"], row["report_json"], row["acked"],
                         row["ack_disposition"], row["created_at"], row["cancel_requested"], row["cancel_idempotency_key"])).rowcount
                    if changed != 1:
                        raise _failure("row_changed")
                current = _read(db, row["round_id"], binding["workspace_id"])
                if current != {**row, "status": retained}:
                    raise _failure("row_changed")
                _audit(db, current, binding, audit_present=True)
                result["rounds_abandoned" if disposition == "restart_abandoned" else "deliveries_abandoned"] += 1
            after = keys[-1]["round_id"]
    return result


def lookup_cold_start_inspiration(host, round_id):
    """Return only current-authorized, exactly bound local isolation metadata."""
    checked_text(round_id)
    with _store(host) as (db, binding):
        present = _tables(db)
        if _TABLE not in present:
            return None
        row = _read(db, round_id, binding["workspace_id"])
        if row is None:
            if _AUDIT in present and db.execute("SELECT 1 FROM mobile_cold_start_abandoned_inspiration WHERE round_id=?", (round_id,)).fetchone():
                raise _failure("audit_orphan")
            return None
        return _audit(db, row, binding, audit_present=_AUDIT in present)


def ensure_no_active_inspiration_round(host):
    """Original busy rule, excluding only individually verified isolation audits.

    The immutable snapshot can be compared with rows again inside the caller's
    insertion transaction without a nested governance or identity query.
    """
    verified, after = {}, ""
    with _store(host) as (db, binding):
        present = _tables(db)
        if _TABLE not in present:
            return MappingProxyType(verified)
        while True:
            keys = db.execute("""SELECT round_id FROM mobile_inspiration_rounds
                WHERE workspace_id=? AND round_id>? AND status IN ('submitting','running','cancelling')
                ORDER BY round_id LIMIT ?""", (binding["workspace_id"], after, _PAGE_SIZE)).fetchall()
            if not keys:
                break
            for key in keys:
                row = _read(db, key["round_id"], binding["workspace_id"])
                value = _audit(db, row, binding, audit_present=_AUDIT in present)
                if value is None:
                    raise RuntimeError("inspiration.already_running")
                verified[row["round_id"]] = MappingProxyType(value)
            after = keys[-1]["round_id"]
    return MappingProxyType(verified)
