"""Trusted current-time manual requests, bound before the original queue claim.

This stores only local submission intent. It neither executes a model nor
advances source progress; the original coordinator and finalize still own both.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from mobile_formal_coordinator import MobileFormalCoordinatorError
from xingshi_business_contracts import MODEL_KINDS, identifier, period_window
from xingshi_contracts import XingshiAccessDenied, checked_int
from mobile_formal_manual_policy import manual_chains, manual_cutoff, manual_period


_TABLE = "mobile_formal_manual_current_requests"
_DDL = """CREATE TABLE IF NOT EXISTS mobile_formal_manual_current_requests (
    workspace_id TEXT NOT NULL, invocation_id TEXT NOT NULL,
    request_sha256 TEXT NOT NULL, record_json TEXT NOT NULL,
    PRIMARY KEY(workspace_id,invocation_id))"""
_FIELDS = frozenset(("schema_version", "task_kind", "source_workspace_id", "period_key",
    "timezone_name", "captured_at_unix_ms", "cutoff_end_exclusive_unix_ms",
    "auth_session_id", "auth_generation"))


def _reject(code="xingshi.formal.manual_current_binding_invalid"):
    raise MobileFormalCoordinatorError(code)


def current_period(task_kind, at_unix_ms, timezone_name):
    return manual_period(task_kind, at_unix_ms, timezone_name)


def _legacy_period(task_kind, at_unix_ms, timezone_name):
    """Use the persisted formal timezone, never a UI-provided date or zone."""
    if task_kind not in MODEL_KINDS:
        _reject("xingshi.formal.manual_task_unavailable")
    checked_int(at_unix_ms, minimum=1)
    try:
        day = datetime.fromtimestamp(at_unix_ms / 1000, ZoneInfo(timezone_name)).date()
        if task_kind == "weekly_journal":
            year, week, _ = day.isocalendar()
            period = f"{year:04d}-W{week:02d}"
        elif task_kind == "monthly_journal":
            period = f"{day.year:04d}-{day.month:02d}"
        elif task_kind == "yearly_journal":
            period = f"{day.year:04d}"
        else:
            period = day.isoformat()
        period_window(task_kind, period, timezone_name)
        return period
    except (ValueError, TypeError, OverflowError, KeyError) as error:
        raise MobileFormalCoordinatorError("xingshi.formal.manual_current_binding_invalid") from error


def _selection(record):
    # An exclusive millisecond bound includes sources experienced at the captured
    # instant, including an exact local midnight, without using a future period.
    end = datetime.fromtimestamp(record["cutoff_end_exclusive_unix_ms"] / 1000,
        timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"end_before": end}


def _view(root, workspace_id):
    registry = root.namespace_registry
    if registry is None or hasattr(root, "original_host"):
        if workspace_id != root.scope.workspace_id:
            _reject()
        return root
    registry.require_active()
    matches = [scope for scope in root.cognition_scopes if scope.workspace_id == workspace_id]
    if len(matches) != 1:
        raise XingshiAccessDenied("mobile.xingshi_restore.data_scope_not_owned")
    return root.cognition_view(matches[0])


def _decode(row, *, workspace_id, invocation_id, task_kind, business):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                _reject()
            result[key] = value
        return result

    raw = row["record_json"]
    try:
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > 4096:
            _reject()
        record = json.loads(raw, object_pairs_hook=pairs)
        if not isinstance(record, dict) or set(record) != _FIELDS or type(record["schema_version"]) is not int or record["schema_version"] not in (1, 2):
            _reject()
        if record["task_kind"] != task_kind:
            _reject("xingshi.formal.invocation_reuse_conflict")
        identifier(record["source_workspace_id"])
        identifier(record["auth_session_id"])
        checked_int(record["auth_generation"], minimum=1)
        captured = checked_int(record["captured_at_unix_ms"], minimum=1)
        cutoff = checked_int(record["cutoff_end_exclusive_unix_ms"], minimum=1)
        period = (_legacy_period if record["schema_version"] == 1 else current_period)(
            task_kind, captured, record["timezone_name"])
        expected_cutoff = captured + 1 if record["schema_version"] == 1 else manual_cutoff(
            task_kind, period, captured, record["timezone_name"])
        if cutoff != expected_cutoff or record["period_key"] != period:
            _reject()
        if row["request_sha256"] != business._hash({"workspace_id": workspace_id,
                "invocation_id": invocation_id, **record}):
            _reject()
        return record
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise MobileFormalCoordinatorError("xingshi.formal.manual_current_binding_invalid") from error


def enqueue_manual_current(host, task_kind, *, invocation_id):
    """Freeze one current request, then use the original exact-idempotent entry.

    A repeated invocation reads its saved binding before consulting the clock.
    No implicit cold-start retry, timer, alternate route or watermark is added.
    """
    if task_kind not in MODEL_KINDS:
        _reject("xingshi.formal.manual_task_unavailable")
    if not isinstance(invocation_id, str) or not invocation_id.strip() or len(invocation_id.encode("utf-8")) > 256:
        _reject("xingshi.formal.invalid_invocation_id")
    root = getattr(host, "original_host", host)
    readiness = root.manual_status()
    if not readiness["ready"]:
        _reject(readiness["reason_code"])

    # Pin identity before the intent-store lock, as in business initialization.
    # Release all intent-store locks before original queue/model operations.
    with root.identity.authenticated_operation(), root._business_lock:
        base = root.cognition_view()
        business = base.ensure_business()
        workspace_id = root.scope.workspace_id
        with business._transaction(base.scope, "manual_install") as db:
            db.execute(_DDL)
            if tuple(row["name"] for row in db.execute("PRAGMA table_info(" + _TABLE + ")")) != (
                    "workspace_id", "invocation_id", "request_sha256", "record_json"):
                _reject()
            size = db.execute("SELECT typeof(record_json),length(CAST(record_json AS BLOB)),"
                "typeof(request_sha256),length(CAST(request_sha256 AS BLOB)),"
                "request_sha256 GLOB '*[^0-9a-f]*' FROM " + _TABLE
                + " WHERE workspace_id=? AND invocation_id=?", (workspace_id, invocation_id)).fetchone()
            if size is not None and (size[0] != "text" or type(size[1]) is not int or not 1 <= size[1] <= 4096
                    or size[2] != "text" or size[3] != 64 or size[4] != 0):
                _reject()
            row = None if size is None else db.execute("SELECT request_sha256,record_json FROM " + _TABLE
                + " WHERE workspace_id=? AND invocation_id=?", (workspace_id, invocation_id)).fetchone()
            if row is None and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_formal_manual_invocations'").fetchone():
                if db.execute("SELECT 1 FROM mobile_formal_manual_invocations WHERE invocation_id=? LIMIT 1", (invocation_id,)).fetchone():
                    _reject("xingshi.formal.invocation_reuse_conflict")
        if row is not None:
            record = _decode(row, workspace_id=workspace_id, invocation_id=invocation_id,
                task_kind=task_kind, business=business)
            selected = _view(root, record["source_workspace_id"])
        else:
            captured = checked_int(root.now(), minimum=1)
            eligibility = next(item for item in manual_chains(root, now=captured) if item["task_kind"] == task_kind)
            if not eligibility["eligible"]:
                _reject(eligibility["reason_code"])
            selected = root._manual_data_view(task_kind, None, None, invocation_id,
                current_at_unix_ms=captured)
            selected_business = selected.ensure_business()
            with selected_business._transaction(selected.scope, "manual_read", write=False) as db:
                settings = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                    (selected.scope.workspace_id,)).fetchone()
                if settings is None:
                    _reject()
                zone = settings[0]
            period = current_period(task_kind, captured, zone)
            record = {"schema_version": 2, "task_kind": task_kind,
                "source_workspace_id": selected.scope.workspace_id,
                "period_key": period, "timezone_name": zone,
                "captured_at_unix_ms": captured,
                "cutoff_end_exclusive_unix_ms": manual_cutoff(task_kind, period, captured, zone),
                "auth_session_id": root.scope.auth_session_id, "auth_generation": root.scope.auth_generation}
            with business._transaction(base.scope, "manual_enqueue") as db:
                db.execute("INSERT INTO " + _TABLE + " VALUES(?,?,?,?)", (workspace_id, invocation_id,
                    business._hash({"workspace_id": workspace_id, "invocation_id": invocation_id, **record}),
                    json.dumps(record, ensure_ascii=True, separators=(",", ":"))))

        with business._transaction(base.scope, "manual_read", write=False) as db:
            registered = None
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_formal_manual_invocations'").fetchone():
                registered = db.execute("SELECT workspace_id FROM mobile_formal_manual_invocations WHERE invocation_id=?",
                    (invocation_id,)).fetchall()
            if registered and (len(registered) != 1 or registered[0][0] != selected.scope.workspace_id):
                _reject("xingshi.formal.invocation_reuse_conflict")
            if not registered and (record["auth_session_id"] != root.scope.auth_session_id
                    or record["auth_generation"] != root.scope.auth_generation):
                _reject("xingshi.formal.manual_current_recovery_required")
    return selected.enqueue_manual(task_kind, record["period_key"], invocation_id=invocation_id,
        source_selection=_selection(record))
