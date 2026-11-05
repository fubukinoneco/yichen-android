"""Explicit foreground driver for one durable, task-bound formal job.

There is no worker, timer or automatic startup replay here. Each advance performs one
original job step (or one original model poll), then returns to its caller.
Uncertain dispatch and old authentication/lease generations stay fail-closed.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone

from core.beichen_hub.sidecar_application import _select_chat_route
from core.beichen_hub.sidecar_application import _xingshi_formal_record_failure_disposition
from core.beichen_hub.contracts.delivery import ResponseDeliveryResult, ResponseDeliveryStatus
from core.beichen_hub.contracts.prompt import ModelInvocationBinding
from core.beichen_hub.xingshi_graph import formal_analysis as original
from mobile_formal_failure import HUB_FAILURE_CODES, failure_projection
from mobile_formal_diagnostics import emit_formal_diagnostic, elapsed_ms
from xingshi_business_contracts import BUSINESS_STEP, MODEL_KINDS, period_window
from xingshi_contracts import XingshiAccessDenied, XingshiIntegrityError, XingshiSourceConflict
from mobile_formal_policy import (
    CURRENT_FORMAL_POLICY_VERSION, current_policy_record, formal_job_id, require_current_policy,
    require_terminal_policy,
)


_MODEL_STEPS = {
    "daily_event": ("03-daily-event", "daily_event"),
    "daily_cognition_and_temporary_knowledge": (
        "03-daily-cognition-and-temporary-knowledge", "daily_cognition_and_temporary_knowledge"),
    "daily_relationship_and_organization": (
        "03-daily-relationship-and-organization", "daily_relationship_and_organization"),
    "weekly_journal": ("03-weekly-journal-write", "weekly_journal_write"),
    "monthly_journal": ("03-monthly-journal-write", "monthly_journal_write"),
    "yearly_journal": ("03-yearly-journal-write", "yearly_journal_write"),
}
_QUEUE_TERMINAL = {"succeeded", "failed", "cancelled"}
_SUCCESS = {"completed", "completed_noop"}
_LEASE_MS = 600_000
_AUTOMATIC_RETRY_MS = 30_000
_CONFIRMED_TERMINAL = {"terminal_acked", "terminal_confirmed", "local_failed"}
_SCRIPT_RETRYABLE = {
    "xingshi.formal_database_unavailable", "xingshi.formal_artifact_store_unavailable",
    "xingshi.formal.prepare_failed", "xingshi.formal.binding_failed",
    "beichen.runtime_not_started", "beichen.runtime_unavailable", "beichen.not_running",
}
_INVOCATION_TABLES = ("mobile_formal_manual_invocations", "mobile_formal_automatic_invocations")


def _remaining_final_step(job):
    remaining = [step for step in job["steps"] if step["state"] != "succeeded"]
    return (remaining[0] if len(job["steps"]) == 5 and len(remaining) == 1
        and remaining[0]["step_id"] == "05-finalize"
        and remaining[0]["state"] in {"running", "pending", "failed"} else None)


def _unfinished_postprocessing(record, run, job, receipt):
    return bool(run["task_kind"] == "daily_cognition_and_temporary_knowledge"
        and run["status"] in _SUCCESS and receipt is not None
        and record.get("reflection_context") is not None and record["dispatch_state"] == "terminal_acked"
        and job["state"] in {"running", "queued", "failed"} and job.get("cancellation") is None
        and _remaining_final_step(job) is not None)


def _unfinished_postprocessing_sql(db):
    tables = MobileFormalCoordinator._invocation_tables(db)
    if not tables:
        return "0"
    registrations = " UNION ALL ".join(f"SELECT workspace_id,run_id,record_json FROM {table}" for table in tables)
    return f"""EXISTS (SELECT 1 FROM ({registrations}) m JOIN run_receipts s ON s.run_id=r.run_id
        WHERE m.run_id=r.run_id AND m.workspace_id=r.workspace_id AND q.job_id=r.job_id
        AND r.task_kind='daily_cognition_and_temporary_knowledge' AND r.status IN ('completed','completed_noop')
        AND q.state IN ('running','queued','failed')
        AND json_extract(m.record_json,'$.managed_policy_version')={CURRENT_FORMAL_POLICY_VERSION}
        AND json_type(m.record_json,'$.reflection_context')='object'
        AND json_extract(m.record_json,'$.dispatch_state')='terminal_acked'
        AND json_array_length(q.record_json,'$.steps')=5
        AND json_extract(q.record_json,'$.steps[4].step_id')='05-finalize'
        AND json_extract(q.record_json,'$.steps[4].state') IN ('running','pending','failed')
        AND json_type(q.record_json,'$.cancellation')='null'
        AND (SELECT count(*) FROM json_each(q.record_json,'$.steps') step
             WHERE json_extract(step.value,'$.state')<>'succeeded')=1)"""


def _cold_postprocessing_proof(business, scope, db, record, run, job, receipt):
    ended = record.get("postprocessing_end")
    if (not isinstance(ended, dict) or ended.get("reason") not in {"user_cancel", "cold_start"} or receipt is None
            or run["status"] not in _SUCCESS or job["state"] != "succeeded"
            or ended.get("run_receipt_id") != receipt["receipt_id"]
            or ended.get("result_sha256") != receipt["result_sha256"]
            or db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_cold_start_finalized_postprocessing'").fetchone() is None):
        return None
    row = db.execute("SELECT * FROM mobile_cold_start_finalized_postprocessing WHERE workspace_id=? AND run_id=?",
        (scope.workspace_id, run["run_id"])).fetchone()
    if row is None:
        return None
    proof = json.loads(row["proof_json"])
    if (row["job_id"] != job["job_id"] or row["job_revision"] != job["revision"]
            or row["postprocessing_end_sha256"] != business._hash(ended)
            or business._hash(proof) != row["proof_sha256"]
            or any(proof.get(key) != row[key] for key in (
                "workspace_id", "run_id", "job_id", "job_revision", "postprocessing_end_sha256"))
            or not isinstance(proof.get("process_ref"), str) or not proof["process_ref"].startswith("android-cold-")
            or (proof.get("terminal_confirmation") or {}).get("state") != "succeeded"
            or (proof.get("terminal_confirmation") or {}).get("native_execution_status") != "completed"):
        return None
    return proof


class MobileFormalCoordinatorError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def select_formal_model_binding(application, route=None):
    """Select once from the original route owner, without first-route fallback."""
    provider = getattr(application, "_primary_personality_route", None)
    primary = provider() if callable(provider) else None
    requested = primary if route is None else route
    if (not isinstance(requested, dict) or requested.get("enabled", True) is not True
            or any(not isinstance(requested.get(key), str) or not requested[key].strip()
                   for key in ("channel_id", "model_id"))):
        raise MobileFormalCoordinatorError("xingshi.formal.model_route_unavailable")
    selected = _select_chat_route(application, requested)
    if any(selected.get(key) != requested[key] for key in ("channel_id", "model_id")):
        raise MobileFormalCoordinatorError("xingshi.formal.model_route_unavailable")
    values = {key: selected[key] for key in ("channel_id", "model_id")}
    if (isinstance(primary, dict) and primary.get("enabled", True) is True
            and all(primary.get(key) == selected[key] for key in values)):
        values.update({key: primary.get(key) for key in (
            "personality_generation", "configuration_revision")})
    return selected, ModelInvocationBinding.model_validate(values)


def _code(error):
    if isinstance(error, (XingshiIntegrityError, XingshiSourceConflict)) and error.args:
        detail = error.args[0]
        if isinstance(detail, str) and re.fullmatch(r"(?:xingshi|mobile)\.[a-z0-9_.]{1,150}", detail):
            return detail
    for value in (getattr(error, "code", None), *error.args[:1]):
        if isinstance(value, str) and (value in HUB_FAILURE_CODES
                or re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", value)):
            return value
    return "xingshi.formal.manual_step_failed"


def _stamp(milliseconds):
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat()


def _job(run, person_id):
    model_id, model_kind = _MODEL_STEPS[run["task_kind"]]
    steps = [("01-preflight", "preflight"), ("02-source-manifest", "source_manifest"),
             (model_id, model_kind), ("04-commit", "commit"), ("05-finalize", "finalize")]
    return {
        "trace": {"trace_id": uuid.uuid4().hex, "span_id": uuid.uuid4().hex[:16], "parent_span_id": None},
        "job_id": run["job_id"], "job_type": "xingshi.formal." + run["task_kind"],
        "workspace_id": run["workspace_id"], "created_by": person_id, "state": "created",
        "steps": [{"step_id": step_id, "operation": "xingshi.formal." + kind,
            "state": "pending", "replay_policy": "idempotent", "checkpoint_ref": None,
            "attempt": 0, "max_attempts": 3, "progress": {"completed_units": 0, "total_units": 1, "message_key": None},
            "error": None, "started_at_unix_ms": None, "finished_at_unix_ms": None}
            for step_id, kind in steps],
        "current_step_id": None, "progress": {"completed_units": 0, "total_units": 5, "message_key": None},
        "cancellation": None, "error": None, "created_at_unix_ms": run["created_at_unix_ms"],
        "updated_at_unix_ms": run["created_at_unix_ms"], "revision": 1,
    }


def cold_start_formal_record(business, scope, run_id, *, _db=None):
    """Current-authorized audit read, without installing a coordinator/kernel."""
    with (business._transaction(scope, "cold_start_read", write=False) if _db is None else nullcontext(_db)) as db:
        if _db is not None:
            if business._verification_context(db, scope) is None or db is not business.database._connection:
                raise XingshiAccessDenied("xingshi.formal.manual_read_scope_invalid")
            business._authorize(scope, "cold_start_read")
        registry = getattr(business.memory_store, "registry", None)
        if registry is not None:
            from mobile_xingshi_namespace import (
                MobileXingshiNamespaceRegistry, NamespaceStorageAuthority, verify_history_quarantine,
            )
            if (type(registry) is not MobileXingshiNamespaceRegistry
                    or type(business._access) is not NamespaceStorageAuthority
                    or business._access.registry is not registry or business._access.scope != scope):
                raise XingshiAccessDenied("mobile.restart.namespace_binding_mismatch")
            registry.require_active()
            verify_history_quarantine(db, "formal")
            if db.execute("SELECT 1 FROM mobile_xingshi_restored_ids WHERE kind='run' AND record_id=?",
                    (run_id,)).fetchone():
                return None
            if db.execute("""SELECT 1 FROM formal_runs r JOIN mobile_xingshi_restored_ids h
                    ON h.kind='job' AND h.record_id=r.job_id WHERE r.workspace_id=? AND r.run_id=?""",
                    (scope.workspace_id, run_id)).fetchone():
                raise MobileFormalCoordinatorError("mobile.restart.historical_execution_reference")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_cold_start_abandoned_formal'").fetchone() is None:
            return None
        row = db.execute("SELECT * FROM mobile_cold_start_abandoned_formal WHERE workspace_id=? AND run_id=?", (scope.workspace_id, run_id)).fetchone()
        return dict(row) if row is not None else None


def abandon_cold_start_formal(host, business, *, startup):
    """Stop old jobs; do not adopt old auth, poll models, or consume sources."""
    from mobile_cold_start import ABANDONED_REASON, cold_start_namespace_scopes, require_cold_start_permit

    scope = host.scope
    require_cold_start_permit(startup, scope, business.database)
    source_scopes = cold_start_namespace_scopes(startup, scope, business.database)
    run_isolation = "" if source_scopes is None else """ AND NOT EXISTS (
        SELECT 1 FROM mobile_xingshi_restored_ids h WHERE h.kind='run' AND h.record_id=r.run_id)"""
    job_isolation = "" if source_scopes is None else """ AND NOT EXISTS (
        SELECT 1 FROM mobile_xingshi_restored_ids h WHERE h.kind='job' AND h.record_id=q.job_id)"""
    counts = {"jobs_cancelled": 0, "runs_cancelled": 0}
    with business._transaction(scope, "cold_start_install") as db:
        require_cold_start_permit(startup, scope, business.database)
        db.execute("""CREATE TABLE IF NOT EXISTS mobile_cold_start_abandoned_formal (
            workspace_id TEXT NOT NULL, run_id TEXT PRIMARY KEY REFERENCES formal_runs(run_id),
            job_id TEXT NOT NULL REFERENCES xingshi_job_queue(job_id),
            original_run_status TEXT NOT NULL, original_error_code TEXT,
            original_job_revision INTEGER NOT NULL, stopped_job_revision INTEGER,
            reason_code TEXT NOT NULL, unknown_effects INTEGER NOT NULL CHECK(unknown_effects IN (0,1)),
            finalized INTEGER NOT NULL CHECK(finalized IN (0,1)), abandoned_at_unix_ms INTEGER NOT NULL)""")
        owned_workspaces = (scope.workspace_id,) if source_scopes is None else tuple(item.workspace_id for item in source_scopes)
        placeholders = ",".join("?" for _ in owned_workspaces)
        if db.execute("SELECT 1 FROM xingshi_job_queue WHERE workspace_id NOT IN (" + placeholders
                + ") AND state NOT IN ('succeeded','failed','cancelled') LIMIT 1", owned_workspaces).fetchone():
            raise MobileFormalCoordinatorError("mobile.restart.foreign_job_remaining")
        if source_scopes is not None:
            if db.execute("SELECT 1 FROM formal_runs WHERE workspace_id NOT IN (" + placeholders
                    + ") AND status NOT IN ('completed','completed_noop','blocked','failed','cancelled') LIMIT 1",
                    owned_workspaces).fetchone():
                raise MobileFormalCoordinatorError("mobile.restart.foreign_run_remaining")
            if db.execute("""SELECT 1 FROM formal_runs r JOIN mobile_xingshi_restored_ids h
                    ON h.kind='job' AND h.record_id=r.job_id WHERE r.workspace_id=? AND NOT EXISTS (
                        SELECT 1 FROM mobile_xingshi_restored_ids c WHERE c.kind='run' AND c.record_id=r.run_id)
                    LIMIT 1""", (scope.workspace_id,)).fetchone():
                raise MobileFormalCoordinatorError("mobile.restart.historical_execution_reference")
        require_cold_start_permit(startup, scope, business.database)
    cursor = ""
    while True:
        with business._transaction(scope, "cold_start_read", write=False) as db:
            pending_postprocessing = _unfinished_postprocessing_sql(db)
            rows = db.execute("SELECT r.run_id," + pending_postprocessing + " AS pending_postprocessing FROM formal_runs r LEFT JOIN xingshi_job_queue q"
                + """
                ON q.job_id=r.job_id AND q.workspace_id=r.workspace_id
                WHERE r.workspace_id=? AND r.run_id>? AND (
                    r.status NOT IN ('completed','completed_noop','blocked','failed','cancelled')
                    OR q.state NOT IN ('succeeded','failed','cancelled')
                    OR EXISTS (SELECT 1 FROM mobile_cold_start_abandoned_formal c WHERE c.run_id=r.run_id AND c.finalized=0)
                    OR """ + pending_postprocessing + ") " + run_isolation
                    + " ORDER BY r.run_id LIMIT 128", (scope.workspace_id, cursor)).fetchall()
        if not rows:
            break
        for row in rows:
            run_id = str(row["run_id"])
            require_cold_start_permit(startup, scope, business.database)
            run = business.get_run(scope, run_id)
            job = business.jobs.get(scope, run["job_id"])
            if job is None:
                from mobile_formal_unqueued_cancel import cancel_unqueued_cold_claim
                cancel_unqueued_cold_claim(host, business, run_id, startup=startup)
                from mobile_formal_terminal_exit import record_cold_start_exit
                exit_result = record_cold_start_exit(host, business, run_id, startup=startup)
                if exit_result["state"] == "pending_receipt":
                    counts["terminal_exit_pending"] = counts.get("terminal_exit_pending", 0) + 1
                counts["unqueued_claims_cancelled"] = counts.get("unqueued_claims_cancelled", 0) + 1
                counts["runs_cancelled"] += 1
                cursor = run_id
                continue
            if job["created_by"] != scope.person_id:
                raise MobileFormalCoordinatorError("mobile.restart.formal_job_unbound")
            if job["state"] == "succeeded" and run["status"] not in _SUCCESS:
                raise MobileFormalCoordinatorError("mobile.restart.formal_terminal_conflict")
            receipt = business.get_run_receipt(scope, run_id)
            if (receipt is not None) != (run["status"] in _SUCCESS):
                raise MobileFormalCoordinatorError("mobile.restart.formal_receipt_conflict")
            now = host.now()
            if row["pending_postprocessing"]:
                from mobile_formal_policy import historical_policy_record
                record = historical_policy_record(business, scope, run_id)
                if record is None or not _unfinished_postprocessing(record, run, job, receipt):
                    raise MobileFormalCoordinatorError("mobile.restart.formal_receipt_conflict")
                business.jobs.complete_finalized_cold_start(scope, run_id, job["revision"], now,
                    startup=startup, business=business)
                counts["postprocessing_ended"] = counts.get("postprocessing_ended", 0) + 1
                cursor = run_id
                continue
            with business._transaction(scope, "cold_start_record") as db:
                require_cold_start_permit(startup, scope, business.database)
                db.execute("INSERT OR IGNORE INTO mobile_cold_start_abandoned_formal VALUES(?,?,?,?,?,?,NULL,?,1,0,?)",
                    (scope.workspace_id, run_id, job["job_id"], run["status"], run.get("error_code"), job["revision"], ABANDONED_REASON, now))
                saved = db.execute("SELECT workspace_id,job_id,reason_code FROM mobile_cold_start_abandoned_formal WHERE run_id=?", (run_id,)).fetchone()
                if tuple(saved) != (scope.workspace_id, job["job_id"], ABANDONED_REASON):
                    raise MobileFormalCoordinatorError("mobile.restart.formal_audit_conflict")
            stopped = business.jobs.cancel_cold_start(scope, job["job_id"], job["revision"], now, startup=startup)
            if job["state"] not in _QUEUE_TERMINAL:
                counts["jobs_cancelled"] += 1
            if run["status"] not in {*_SUCCESS, "blocked", "failed", "cancelled"}:
                business.cancel_run(scope, run_id, ABANDONED_REASON,
                    expected_job_revision=stopped["revision"], now_unix_ms=now)
                counts["runs_cancelled"] += 1
            elif run["status"] == "cancelled" and run.get("error_code") == ABANDONED_REASON:
                business.cancel_run(scope, run_id, ABANDONED_REASON,
                    expected_job_revision=stopped["revision"], now_unix_ms=now)
            require_cold_start_permit(startup, scope, business.database)
            with business._transaction(scope, "cold_start_finalize") as db:
                current_job, _ = business.jobs._load(db, scope, stopped["job_id"])
                current_run = business._run(db, scope, run_id)
                if current_job["revision"] != stopped["revision"] or current_job["state"] not in _QUEUE_TERMINAL or current_run["status"] not in {*_SUCCESS, "blocked", "failed", "cancelled"}:
                    raise MobileFormalCoordinatorError("mobile.restart.formal_stop_changed")
                db.execute("UPDATE mobile_cold_start_abandoned_formal SET stopped_job_revision=?,finalized=1 WHERE workspace_id=? AND run_id=? AND job_id=?",
                    (stopped["revision"], scope.workspace_id, run_id, stopped["job_id"]))
                require_cold_start_permit(startup, scope, business.database)
            from mobile_formal_terminal_exit import record_cold_start_exit
            exit_result = record_cold_start_exit(host, business, run_id, startup=startup)
            if exit_result["state"] == "pending_receipt":
                counts["terminal_exit_pending"] = counts.get("terminal_exit_pending", 0) + 1
            cursor = run_id
    with business._transaction(scope, "cold_start_verify", write=False) as db:
        if db.execute("SELECT 1 FROM xingshi_job_queue q WHERE workspace_id=? AND state NOT IN ('succeeded','failed','cancelled')"
                + job_isolation + " LIMIT 1", (scope.workspace_id,)).fetchone():
            raise MobileFormalCoordinatorError("mobile.restart.formal_job_remaining")
    require_cold_start_permit(startup, scope, business.database)
    from mobile_formal_automatic import abandon_cold_organizer_claims
    organizer_count = abandon_cold_organizer_claims(host, business, startup=startup)
    if organizer_count:
        counts["organizer_claims_abandoned"] = organizer_count
    return counts


class MobileFormalCoordinator:
    def __init__(self, host, *, execution=True):
        self.host, self.scope = host, host.scope
        self.business = host.ensure_business()
        self.jobs = self.business.jobs
        self.kernel = None
        self._reflection_owner = None
        self._boundary_owner = None
        self._lock = threading.RLock()
        if execution:
            self._initialize_execution()

    def _initialize_execution(self):
        with self.host.identity.authenticated_operation(), self.host._business_lock:
            if self.kernel is not None:
                return
            kernel = self.host.ensure_formal_kernel()
            with self.business._transaction(self.scope, "manual_install") as db:
                for table in _INVOCATION_TABLES:
                    db.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
                        workspace_id TEXT NOT NULL, invocation_id TEXT NOT NULL,
                        request_sha256 TEXT NOT NULL, run_id TEXT NOT NULL,
                        record_json TEXT NOT NULL, revision INTEGER NOT NULL,
                        PRIMARY KEY(workspace_id,invocation_id), UNIQUE(run_id))""")
            self.kernel = kernel

    def _ready(self):
        status = self.host.manual_status()
        if not status["ready"]:
            raise MobileFormalCoordinatorError(status["reason_code"])
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        self._initialize_execution()
        self.kernel.authorize()

    def _local_ready(self):
        """Stopping known local work does not require the failed model route."""
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        if self.host._closed or self.host._business_cleanup_failed or self.host.app is None:
            raise MobileFormalCoordinatorError("xingshi.formal.host_unavailable")
        with self.host.identity.authenticated_operation():
            self.host.governance.authorize(self.scope, action="xingshi.formal.manual_cancel")
        self._initialize_execution()
        self.kernel.authorize()

    def _reflection(self):
        if self._reflection_owner is None:
            from mobile_reflection import MobileReflection
            self._reflection_owner = MobileReflection(self.host, load_record=self._load, save_record=self._save)
        return self._reflection_owner

    def _record_boundary(self, run_id, phase):
        record = require_current_policy(self.business, self.scope, run_id)
        key = "boundary_" + phase + "_state"
        if record.get(key) == "boundary_recorded" and (
                phase == "begin" or record.get("boundary_cleanup_state") == "released"):
            return {"state": record[key]}
        if self._boundary_owner is None:
            from mobile_formal_boundaries import MobileFormalBoundaryRecorder
            self._boundary_owner = MobileFormalBoundaryRecorder(
                self.host, self.business, self.scope, kernel=self.kernel)
        result = getattr(self._boundary_owner, phase)(run_id)
        changed = {key: result["state"]}
        if phase == "complete":
            changed["boundary_cleanup_state"] = result.get("cleanup_state")
        record = self._load(run_id)
        if any(record.get(name) != value for name, value in changed.items()):
            self._save(dict(record, **changed))
        return result

    def _load(self, run_id, *, _db=None):
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        with (self.business._transaction(self.scope, "manual_read", write=False) if _db is None else nullcontext(_db)) as db:
            if _db is not None:
                if self.business._verification_context(db, self.scope) is None or db is not self.business.database._connection:
                    raise XingshiAccessDenied("xingshi.formal.manual_read_scope_invalid")
                self.business._authorize(self.scope, "manual_read")
            tables = self._invocation_tables(db)
            rows = [db.execute(f"SELECT * FROM {table} WHERE workspace_id=? AND run_id=?",
                (self.scope.workspace_id, run_id)).fetchone() if table in tables else None
                for table in _INVOCATION_TABLES]
            found = [row for row in rows if row is not None]
            if len(found) != 1:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_run_not_registered")
            row = found[0]
            value = json.loads(row["record_json"])
            if value.get("run_id") != row["run_id"] or value.get("revision") != row["revision"]:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_corrupt")
            if (rows[1] is not None) != (value.get("trigger_kind", "manual") == "scheduled"):
                raise MobileFormalCoordinatorError("xingshi.formal.automatic_checkpoint_mismatch")
            return value

    def _record_terminal_exit(self, run_id, phase, *, ticket=None):
        record = self._load(run_id)
        ticket = ticket if ticket is not None else record["ticket"]
        beichen_id = ticket["beichen_run_id"] if ticket else None
        if (record.get("terminal_exit_beichen_run_id") == beichen_id
                and record.get("terminal_exit_phase") == phase
                and record.get("process_cleanup_state") in {"released", "not_applicable"}):
            return
        try:
            if self._boundary_owner is None:
                from mobile_formal_boundaries import MobileFormalBoundaryRecorder
                self._boundary_owner = MobileFormalBoundaryRecorder(
                    self.host, self.business, self.scope, kernel=self.kernel)
            result = self._boundary_owner.retire(run_id, phase, ticket=ticket)
            changed = {"terminal_exit_state": result["state"], "process_cleanup_state": result["cleanup_state"],
                "terminal_exit_receipt_id": result.get("receipt_id"), "terminal_exit_error_code": None}
        except Exception as error:
            changed = {"terminal_exit_state": "pending_verification", "process_cleanup_state": "retained",
                "terminal_exit_error_code": _code(error)}
        record = self._load(run_id)
        self._save(dict(record, terminal_exit_beichen_run_id=beichen_id, terminal_exit_phase=phase, **changed))

    def _record_queued_retry_exit(self, proof):
        from mobile_formal_terminal_exit import record_queued_retry_cancel
        try:
            result = record_queued_retry_cancel(self, proof)
            changed = {"terminal_exit_state": result["state"], "process_cleanup_state": result["cleanup_state"],
                "terminal_exit_receipt_id": result.get("receipt_id"), "terminal_exit_error_code": None}
        except Exception as error:
            changed = {"terminal_exit_state": "pending_verification", "process_cleanup_state": "retained",
                "terminal_exit_error_code": _code(error)}
        record = self._load(proof["formal_run_id"])
        self._save(dict(record, terminal_exit_beichen_run_id=None, terminal_exit_phase="cancelled", **changed))

    @staticmethod
    def _invocation_tables(db):
        rows = db.execute("SELECT name,type FROM sqlite_master WHERE name IN (?,?)", _INVOCATION_TABLES).fetchall()
        if any(row["type"] != "table" for row in rows):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_corrupt")
        return tuple(table for table in _INVOCATION_TABLES if any(row["name"] == table for row in rows))

    def _save(self, record):
        with self.business._transaction(self.scope, "manual_checkpoint") as db:
            return self._save_checkpoint(db, record)

    def _save_checkpoint(self, db, record):
        expected = record["revision"]
        record = dict(record, revision=expected + 1)
        raw = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > 4_194_304:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_too_large")
        table = "mobile_formal_automatic_invocations" if record.get("trigger_kind") == "scheduled" else "mobile_formal_manual_invocations"
        if db.execute(f"UPDATE {table} SET record_json=?,revision=? WHERE workspace_id=? AND run_id=? AND revision=?",
                (raw, record["revision"], self.scope.workspace_id, record["run_id"], expected)).rowcount != 1:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")
        return record

    def enqueue_manual(self, task_kind, period_key, *, invocation_id, source_selection=None, route=None):
        return self._enqueue(task_kind, period_key, invocation_id=invocation_id,
            source_selection=source_selection, route=route)

    def enqueue_from_tool(self, payload, context):
        """Drive only the existing local steps up to one real child admission."""
        from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
        binding = {"run_id": str(context.run_id), "invocation_id": str(context.invocation_id),
            "execution_id": str(context.current_execution_id), "generation": context.runtime_generation,
            "root_event_id": str(context.root_event.event_id)}
        invocation_id = "beichen_tool_" + self.business._hash(binding)
        with self._lock:
            self.host.validate_formal_caller(context)
            with self.business._transaction(self.scope, "manual_read", write=False) as db:
                duplicate = db.execute("SELECT 1 FROM mobile_formal_manual_invocations "
                    "WHERE workspace_id=? AND invocation_id=?", (self.scope.workspace_id, invocation_id)).fetchone() is not None
            state = self._enqueue(payload["task_kind"], payload["period_key"], invocation_id=invocation_id,
                source_selection=payload.get("source_selection"))
            run_id = state["run_id"]
            record = self._load(run_id)
            if record.get("tool_parent_binding", binding) != binding:
                raise MobileFormalCoordinatorError("xingshi.formal.tool_parent_changed")
            if record.get("managed_policy_version") != CURRENT_FORMAL_POLICY_VERSION:
                # An exact old invocation is an inert idempotent read, not a
                # reason to attach a new parent or execute its frozen steps.
                if not duplicate:
                    raise MobileFormalCoordinatorError("xingshi.formal.managed_policy_upgrade_required")
                return {"task_group_id": "xingshi_graph", "run_id": run_id,
                    "job_id": state["job_id"], "duplicate": True}
            if "tool_parent_binding" not in record:
                self._save(dict(record, tool_parent_binding=binding))
            try:
                # Preflight/source freeze/submit are bounded existing queue
                # steps, not a wait loop or a second model execution path.
                for _ in range(state["total_steps"]):
                    record = self._load(run_id)
                    if record["ticket"] is not None:
                        break
                    self.host.validate_formal_caller(context)
                    state = self._advance(run_id)
                    if state["recovery_required"] or state["job_state"] in _QUEUE_TERMINAL:
                        break
                record = self._load(run_id)
                if record["dispatch_state"] == "uncertain":
                    raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                        "Formal submission has an unknown result and must not be repeated.",
                        details={"formal_run_id": run_id, "job_id": state["job_id"]})
                if record["ticket"] is None:
                    raise MobileFormalCoordinatorError("xingshi.formal.tool_child_not_admitted")
            except BaseException as error:
                current = self._load(run_id)
                if current["dispatch_state"] in {"dispatching", "uncertain"}:
                    raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                        "Formal submission has an unknown result and must not be repeated.",
                        details={"formal_run_id": run_id, "job_id": state["job_id"]}) from error
                raise
            return {"task_group_id": "xingshi_graph", "run_id": run_id,
                "job_id": state["job_id"], "duplicate": duplicate}

    def settle_tool_child(self, beichen_run_id, *, generation):
        """One actual worker-completion signal; never poll or submit a model."""
        if (self.host.app.runtime.lifecycle_status.value != "running"
                or generation != self.host.app.runtime.generation or self.scope != self.host.scope):
            return
        with self._lock:
            execution = self.business.get_execution(self.scope, beichen_run_id=beichen_run_id)
            if execution is None:
                return
            record = self._load(execution["formal_run_id"])
            parent = record.get("tool_parent_binding")
            if parent is None or parent["generation"] != generation:
                return
            ticket = record["ticket"]
            if ticket is None or ticket["beichen_run_id"] != beichen_run_id or ticket["job_id"] != execution["job_id"]:
                raise MobileFormalCoordinatorError("xingshi.formal.tool_child_binding_mismatch")
            child = self.host.app.runtime_state.run_repository.get(beichen_run_id)
            if child.state.status.value not in {"completed", "failed", "cancelled", "timed_out"}:
                return
            original.validate_formal_run_record(child, original.XingshiFormalJobRef.model_validate(ticket))
            state = self.status(record["run_id"])
            for _ in range(state["total_steps"] + 1):
                if state["job_state"] in _QUEUE_TERMINAL:
                    break
                if state["recovery_required"]:
                    current = self._load(record["run_id"])
                    job = self.jobs.get(self.scope, current["job_id"])
                    if state["recovery_action"] != "resume_local" or not self._known_ticket(current, job):
                        break
                # _advance renews only the original verified ticket's expired
                # lease. Unknown effects and stale ownership never reach it.
                previous = (state["completed_steps"], state["dispatch_state"], state["job_revision"])
                state = self._advance(record["run_id"])
                if previous == (state["completed_steps"], state["dispatch_state"], state["job_revision"]):
                    break

    def enqueue_automatic(self, claim):
        from mobile_formal_automatic import require_automatic_claim
        require_automatic_claim(claim, self.host)
        return self._enqueue(claim.task_kind, claim.period_key,
            invocation_id=claim.plan_id + ":" + claim.lease_id, automatic_claim=claim)

    def _enqueue(self, task_kind, period_key, *, invocation_id, source_selection=None, route=None, automatic_claim=None):
        if task_kind not in MODEL_KINDS:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_task_unavailable")
        if not isinstance(invocation_id, str) or not invocation_id.strip() or len(invocation_id.encode("utf-8")) > 256:
            raise MobileFormalCoordinatorError("xingshi.formal.invalid_invocation_id")
        request = {"task_kind": task_kind, "period_key": period_key,
                   "source_selection": source_selection, "route": route}
        trigger_kind = "scheduled" if automatic_claim is not None else "manual"
        if automatic_claim is not None:
            request["organizer_claim"] = {"plan_id": automatic_claim.plan_id, "lease_id": automatic_claim.lease_id}
        request_hash = self.business._hash(request)
        with self._lock:
            if self.scope != self.host.scope:
                raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
            key = uuid.uuid5(uuid.NAMESPACE_URL, self.scope.workspace_id + "\0" + invocation_id).hex
            prefix = "scheduled" if automatic_claim is not None else "manual"
            run_id = prefix + "_run_" + key
            job_id = formal_job_id(run_id)
            table = "mobile_formal_automatic_invocations" if automatic_claim is not None else "mobile_formal_manual_invocations"
            with self.business._transaction(self.scope, "manual_read", write=False) as db:
                row = (db.execute(f"SELECT request_sha256,run_id FROM {table} WHERE workspace_id=? AND invocation_id=?",
                    (self.scope.workspace_id, invocation_id)).fetchone() if table in self._invocation_tables(db) else None)
                if row is None and db.execute("SELECT 1 FROM xingshi_job_queue WHERE state NOT IN ('succeeded','failed','cancelled') AND NOT (job_id=? AND state='queued') LIMIT 1",
                        (job_id,)).fetchone():
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_job_busy")
                if row is None and db.execute("SELECT 1 FROM formal_runs r JOIN xingshi_job_queue q ON q.job_id=r.job_id WHERE "
                        + _unfinished_postprocessing_sql(db) + " LIMIT 1").fetchone():
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_job_busy")
                settings = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                                      (self.scope.workspace_id,)).fetchone()
                # A fixed, unstarted claim can outlive a queue/checkpoint write gap.
                claimed_gap = None
                if row is None and task_kind in {"weekly_journal", "monthly_journal"} and db.execute(
                        "SELECT 1 FROM formal_runs WHERE workspace_id=? AND run_id=?",
                        (self.scope.workspace_id, run_id)).fetchone():
                    previous = self.business._run(db, self.scope, run_id)
                    if (previous["status"] == "pending" and previous["revision"] == 1
                            and previous["source_manifest_sha256"] is None and not db.execute(
                                "SELECT 1 FROM formal_steps WHERE run_id=? LIMIT 1", (run_id,)).fetchone()):
                        claimed_gap = previous
            if row is not None:
                if row["request_sha256"] != request_hash:
                    raise MobileFormalCoordinatorError("xingshi.formal.invocation_reuse_conflict")
                return self.status(row["run_id"])
            self._ready()
            timezone_name = settings[0]
            start, end = period_window(task_kind, period_key, timezone_name)
            captured = self.host.now()
            from mobile_formal_admission import admit_new_formal_request
            bounded_selection, admission = admit_new_formal_request(
                task_kind, period_key, timezone_name, source_selection, captured)
            if automatic_claim is None:
                source_selection = bounded_selection
            self.host.catch_up()
            selected_binding, health = None, None
            if claimed_gap is not None:
                selected_binding = select_formal_model_binding(self.host.app, route)
                health = self.host.app.llm_core_runtime.health_snapshot()
                expected = {"workspace_id": self.scope.workspace_id, "run_id": run_id, "job_id": job_id,
                    "task_kind": task_kind, "period_key": period_key, "trigger_kind": trigger_kind,
                    "timezone_name": timezone_name, "window_start_unix_ms": start,
                    "window_end_exclusive_unix_ms": end, "source_selection": source_selection,
                    "route": {**{key: selected_binding[0][key] for key in ("channel_id", "model_id")},
                        "generation": health["generation"]}}
                if automatic_claim is not None and hasattr(automatic_claim, "source_fingerprint_sha256"):
                    expected["source_fingerprint_sha256"] = automatic_claim.source_fingerprint_sha256
                if any(claimed_gap.get(key) != value for key, value in expected.items()):
                    raise MobileFormalCoordinatorError("xingshi.formal.invocation_reuse_conflict")
            from mobile_formal_admission import MEMORY_PERIOD_KINDS, admit_memory_period, first_memory_at
            if task_kind in MEMORY_PERIOD_KINDS and claimed_gap is None:
                with self.business._transaction(self.scope, "manual_read", write=False) as db:
                    first_memory = first_memory_at(db, self.scope.workspace_id)
                admit_memory_period(task_kind, period_key, timezone_name, first_memory)
            selected, model_binding = (selected_binding if selected_binding is not None else
                select_formal_model_binding(self.host.app, route))
            if health is None:
                health = self.host.app.llm_core_runtime.health_snapshot()
            binding = self.host.formal_request("xingshi.formal.binding", {})
            if not binding["runtime_ready"]:
                raise MobileFormalCoordinatorError("xingshi.formal.default_binding_unavailable")
            now = self.host.now()
            if automatic_claim is not None:
                from mobile_formal_automatic import require_automatic_claim
                require_automatic_claim(automatic_claim, self.host)
            # Deterministic IDs repair the claim->queue gap without making a new
            # period generation on an exact retry of this explicit invocation.
            claimed = self.business.claim_period(self.scope, {
                "run_id": prefix + "_run_" + key, "job_id": job_id,
                "workspace_id": self.scope.workspace_id, "task_kind": task_kind,
                "period_key": period_key, "trigger_kind": trigger_kind, "timezone_name": timezone_name,
                "window_start_unix_ms": start, "window_end_exclusive_unix_ms": end,
                **{name: binding[name] for name in ("graph_id", "graph_hash", "binding_version", "prompt_bundle_hash", "output_contract_version")},
                "route": {"channel_id": selected["channel_id"], "model_id": selected["model_id"], "generation": health["generation"]},
                "source_selection": source_selection, "now_unix_ms": now,
                **({"source_fingerprint_sha256": automatic_claim.source_fingerprint_sha256}
                   if automatic_claim is not None and hasattr(automatic_claim, "source_fingerprint_sha256") else {}),
                **({"supersedes_run_id": automatic_claim.supersedes_run_id,
                    "supersession_kind": automatic_claim.supersession_kind}
                   if automatic_claim is not None and automatic_claim.supersedes_run_id is not None else {}),
            })
            if claimed["run_id"] != prefix + "_run_" + key:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_period_owned")
            if claimed["job_id"] != job_id:
                raise MobileFormalCoordinatorError("xingshi.formal.managed_policy_upgrade_required")
            record = {"schema_version": 1, "run_id": claimed["run_id"], "job_id": claimed["job_id"],
                "managed_policy_version": CURRENT_FORMAL_POLICY_VERSION,
                "model_invocation_binding": model_binding.model_dump(mode="json"),
                "source_admission": admission,
                "worker_id": prefix + "_worker_" + uuid.uuid4().hex,
                "auth_session_id": self.scope.auth_session_id, "auth_generation": self.scope.auth_generation,
                "ticket": None, "dispatch_state": "not_submitted", "failure_code": None,
                "output_ref": None, "output_sha256": None, "commit": None,
                "reflection_context": None, "revision": 1}
            if automatic_claim is not None:
                record.update(trigger_kind="scheduled", organizer_plan_id=automatic_claim.plan_id,
                    organizer_claim_lease_id=automatic_claim.lease_id)
            if self.jobs.get(self.scope, claimed["job_id"]) is None:
                self.jobs.enqueue(self.scope, _job(claimed, self.scope.person_id), self.host.now())
            with self.business._transaction(self.scope, "manual_enqueue") as db:
                db.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,1)",
                    (self.scope.workspace_id, invocation_id, request_hash, claimed["run_id"],
                     json.dumps(record, ensure_ascii=False, separators=(",", ":"))))
            return self.status(claimed["run_id"])

    def status(self, run_id):
        return self._publish_state(self.status_batch([run_id])[0])

    def _read_status_snapshot(self, db, run_id, now):
        from mobile_formal_policy import historical_policy_record_in_transaction
        record = self._load(run_id, _db=db)
        run = self.business._run(db, self.scope, run_id)
        job, row = self.jobs._load(db, self.scope, record["job_id"])
        if run["job_id"] != job["job_id"]:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_corrupt")
        policy = historical_policy_record_in_transaction(self.business, self.scope, db, run_id)
        managed = policy is not None and policy["managed_policy_version"] == CURRENT_FORMAL_POLICY_VERSION
        through = None
        if job["state"] == "succeeded":
            through = self.business._completed_projection(db, self.scope, run_id)["organized_through_unix_ms"]
        receipt = self.business._run_receipt(db, run_id)
        cold_postprocessing = _cold_postprocessing_proof(self.business, self.scope, db, record, run, job, receipt)
        return {"run_id": run_id, "record": record, "run": run, "job": job, "managed": managed,
            "terminal_managed": policy is not None,
            "lease_expires_at_unix_ms": row["lease_expires_at_unix_ms"],
            "expired": job["state"] == "running" and row["lease_expires_at_unix_ms"] is not None and row["lease_expires_at_unix_ms"] <= now,
            "retry_at": row["available_at_unix_ms"] if job["state"] == "queued" and record.get("automatic_retry") else None,
            "abandonment": cold_start_formal_record(self.business, self.scope, run_id, _db=db),
            "through": through, "receipt": receipt, "cold_postprocessing": cold_postprocessing}

    def _read_status_batch(self, db, run_ids):
        context = self.business._verification_context(db, self.scope)
        if context is None or db is not self.business.database._connection or self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.manual_read_scope_invalid")
        epoch = self._read_epoch(db)
        now = self.host.now()
        values = []
        for run_id in run_ids:
            values.append(self._read_status_snapshot(db, run_id, now))
            if (self.business._verification_context(db, self.scope) is not context
                    or self._read_epoch(db) != epoch):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
            values[-1]["snapshot_epoch"] = epoch
        return values

    @staticmethod
    def _read_epoch(db):
        return (db.total_changes, db.execute("PRAGMA schema_version").fetchone()[0],
            db.execute("PRAGMA data_version").fetchone()[0])

    def _read_status_page(self, db, run_ids):
        from mobile_formal_policy import readonly_value_digest
        started = emit_formal_diagnostic("status.begin", run_count=len(run_ids), read_kind="readonly_page")
        epoch = self._read_epoch(db)
        snapshots = self._read_status_batch(db, run_ids)
        proof = readonly_value_digest([{
            "run_id": item["run_id"], "run_revision": item["run"]["revision"],
            "job_revision": item["job"]["revision"], "checkpoint_revision": item["record"]["revision"],
            "lease": item["lease_expires_at_unix_ms"], "receipt": item["receipt"],
            "through": item["through"], "abandonment": item["abandonment"],
            "cold_postprocessing": item["cold_postprocessing"],
        } for item in snapshots])
        if self._read_epoch(db) != epoch:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
        emit_formal_diagnostic("status.end", run_count=len(run_ids), read_kind="readonly_page",
            duration_ms=elapsed_ms(started))
        return snapshots, {"run_ids": list(run_ids), "proof": proof, "epoch": epoch, "revalidated": False}

    def _validate_status_token(self, db, token):
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        current = self._read_epoch(db)
        if current[1] != token["epoch"][1]:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
        if current != token["epoch"]:
            if token["revalidated"]:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
            # Native/M01 publication may append unrelated rows after the first
            # read. Reprove one fresh, complete owned snapshot, never writes.
            _, fresh = self._read_status_page(db, token["run_ids"])
            if fresh["proof"] != token["proof"]:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
            token["revalidated"] = True
        token["epoch"] = self._read_epoch(db)

    def _revalidate_status_token(self, token):
        with self.business._transaction(self.scope, "manual_read", write=False) as db:
            self._validate_status_token(db, token)

    def _project_status_batch(self, snapshots, token, *, selection=None):
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        values = [self._project_status(snapshot) for snapshot in snapshots]
        with self.business._transaction(self.scope, "manual_read", write=False) as db:
            if selection is not None:
                ids, total = self._manual_page_selection(db, selection["limit"], selection["offset"])
                if ids != selection["ids"] or total != selection["total"]:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
            self._validate_status_token(db, token)
        return values

    def status_batch(self, run_ids):
        return self._status_batch_with_proof(run_ids)["records"]

    def _status_batch_with_proof(self, run_ids):
        if (not isinstance(run_ids, list) or len(run_ids) > 50 or any(not isinstance(value, str) for value in run_ids)
                or len(set(run_ids)) != len(run_ids)):
            raise MobileFormalCoordinatorError("xingshi.formal.invalid_page")
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        with self.business._transaction(self.scope, "manual_read", write=False) as db:
            snapshots, token = self._read_status_page(db, run_ids)
        # Native ticket/diagnostic reads may enter their own stores; do not nest
        # them inside the formal SQLite transaction or retain a proof cache.
        return {"records": self._project_status_batch(snapshots, token), "token": token}

    def _project_status(self, snapshot):
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        run_id, record, run, job = (snapshot[key] for key in ("run_id", "record", "run", "job"))
        stale = (record["auth_session_id"] != self.scope.auth_session_id
                 or record["auth_generation"] != self.scope.auth_generation)
        ticket = record["ticket"]
        expired, retry_at = snapshot["expired"], snapshot["retry_at"]
        finished = job["state"] in _QUEUE_TERMINAL and run["status"] in {*_SUCCESS, "blocked", "failed", "cancelled"}
        recovery = (stale and not finished) or expired or record["dispatch_state"] == "uncertain" or (
            record["failure_code"] is not None and not (
                job["state"] in {"failed", "cancelled"} and run["status"] in {"blocked", "failed", "cancelled"}
                and record["dispatch_state"] in _CONFIRMED_TERMINAL))
        # A proved pre-submission cancellation keeps its failure history, not a
        # live recovery hold. This also reads already-cancelled old checkpoints.
        if (job["state"] == "cancelled" and run["status"] == "cancelled"
                and record["dispatch_state"] == "not_submitted" and ticket is None
                and not record.get("terminal_attempts")
                and record.get("terminal_exit_phase") == "cancelled"
                and record.get("terminal_exit_state") == "no_process_context"
                and record.get("process_cleanup_state") == "not_applicable"
                and record.get("terminal_exit_receipt_id")
                and snapshot["lease_expires_at_unix_ms"] is None):
            recovery = False
        core_completed = run["status"] in _SUCCESS and snapshot["receipt"] is not None
        pending_postprocessing = _unfinished_postprocessing(record, run, job, snapshot["receipt"])
        if snapshot["managed"] and pending_postprocessing and job["state"] == "failed":
            recovery = True
        abandonment = snapshot["abandonment"]
        stopped_finished = job["state"] in {"failed", "cancelled"} and run["status"] in {"blocked", "failed", "cancelled"}
        abandoned = bool(abandonment and abandonment["finalized"] == 1 and stopped_finished
            and abandonment["reason_code"] == "mobile.restart.task_abandoned"
            and abandonment["job_id"] == job["job_id"] and abandonment["stopped_job_revision"] == job["revision"])
        if abandoned:
            recovery = False
        managed = snapshot["managed"]
        action = None if abandoned or not managed else self._recovery_action(record, run, job, recovery)
        can_end_postprocessing = bool(managed and not stale and not abandoned and pending_postprocessing
            and job["created_by"] == self.scope.person_id and ticket is not None
            and ticket.get("job_id") == job["job_id"])
        postprocessing_state = "not_applicable"
        if record.get("reflection_context") is not None:
            postprocessing_state = ("ended" if record.get("postprocessing_end") and core_completed and job["state"] == "succeeded"
                else "ending" if record.get("postprocessing_end") else "completed" if core_completed and job["state"] == "succeeded"
                else "failed" if core_completed and (record["failure_code"] is not None or job["state"] == "failed")
                else "pending" if core_completed else "not_started")
        can_end_failed = (snapshot["terminal_managed"] and not stale and not abandoned and job["created_by"] == self.scope.person_id
            and job["state"] == "failed" and run["status"] in {"pending", "running"}
            and record["dispatch_state"] in {"terminal_acked", "terminal_confirmed"}
            and ticket is not None and ticket.get("job_id") == job["job_id"]
            and ticket.get("step_id") == _MODEL_STEPS[run["task_kind"]][0]
            and record["failure_code"] is not None
            and record["failure_code"] != "HUB-AGENT-MODEL-INVOCATION-UNCERTAIN"
            and record.get("terminal_exit_error_code") not in {
                "mobile.formal.context_terminal_effects_unknown", "mobile.formal.context_terminal_thread_not_owned",
                "mobile.formal.context_terminal_ledger_not_owned", "mobile.formal.context_terminal_ledger_unconfirmed",
                "mobile.formal.context_terminal_tool_evidence_unavailable", "mobile.formal.context_terminal_unconfirmed"})
        if can_end_failed:
            repository = getattr(getattr(self.host.app, "capability_executor", None), "_repository", None)
            blockers = getattr(repository, "release_blockers_for_runs", None)
            can_end_failed = bool(callable(blockers) and not blockers((ticket["beichen_run_id"],)))
        beichen_status = None
        if ticket is not None and self.host.app is not None:
            try:
                native = self.host.app.runtime_state.run_repository.get(ticket["beichen_run_id"])
                original.validate_formal_run_record(native, original.XingshiFormalJobRef.model_validate(ticket))
                beichen_status = native.state.status.value
            except Exception:
                pass
        cold_postprocessing_ended = bool(stale and snapshot.get("cold_postprocessing") is not None
            and core_completed and job["state"] == "succeeded")
        boundary_required = bool(managed and not abandoned and not cold_postprocessing_ended and ticket is not None
            and ticket.get("job_id") == job["job_id"] and record.get("boundary_begin_state") == "boundary_recorded")
        process_cleanup_pending = False
        if boundary_required and job["state"] in _QUEUE_TERMINAL:
            if run["status"] in _SUCCESS:
                process_cleanup_pending = (record.get("boundary_complete_state") != "boundary_recorded"
                    or record.get("boundary_cleanup_state") != "released")
            else:
                process_cleanup_pending = (record.get("terminal_exit_state") != "boundary_recorded"
                    or record.get("process_cleanup_state") != "released")
        return {"run_id": run_id, "job_id": job["job_id"], "task_kind": run["task_kind"],
            "period_key": run["period_key"], "run_status": run["status"], "job_state": job["state"],
            "current_step_id": job["current_step_id"], "job_revision": job["revision"],
            "completed_steps": sum(step["state"] == "succeeded" for step in job["steps"]),
            "total_steps": len(job["steps"]), "beichen_run_id": ticket["beichen_run_id"] if ticket else None,
            "beichen_status": beichen_status, "lease_expires_at_unix_ms": snapshot["lease_expires_at_unix_ms"],
            "dispatch_state": record["dispatch_state"], "failure_code": "xingshi.formal.auth_scope_changed" if stale and not finished and not abandoned else record["failure_code"],
            "recovery_required": recovery, "checkpoint_revision": record["revision"],
            "recovery_action": action,
            "can_end_failed": can_end_failed,
            "can_end_postprocessing": can_end_postprocessing, "core_completed": core_completed,
            "postprocessing_state": postprocessing_state,
            "postprocessing_end_reason": (record.get("postprocessing_end") or {}).get("reason"),
            "cold_postprocessing_ended": cold_postprocessing_ended,
            "receipt_id": (snapshot["receipt"] or {}).get("receipt_id"),
            "organized_through_unix_ms": snapshot["through"],
            "automatic_organizing": run["trigger_kind"] == "scheduled",
            "trigger_kind": run["trigger_kind"],
            "startup_abandoned": abandoned,
            "cold_start_abandoned": abandoned,
            "abandonment_reason": abandonment["reason_code"] if abandoned else None,
            "unknown_effects": bool(abandonment["unknown_effects"]) if abandoned else False,
            "retry_at_unix_ms": retry_at,
            "last_failure_code": record.get("last_failure_code"),
            "managed_policy_version": record.get("managed_policy_version"),
            "uses_current_framework_policy": managed,
            "boundary_begin_state": record.get("boundary_begin_state"),
            "boundary_complete_state": record.get("boundary_complete_state"),
            "boundary_cleanup_state": record.get("boundary_cleanup_state"),
            "boundary_required": boundary_required, "process_cleanup_pending": process_cleanup_pending,
            "terminal_exit_state": record.get("terminal_exit_state"),
            "process_cleanup_state": record.get("process_cleanup_state"),
            "terminal_exit_receipt_id": record.get("terminal_exit_receipt_id"),
            "terminal_exit_error_code": record.get("terminal_exit_error_code"),
            **failure_projection(self.host, self.scope, record)}

    def list_manual(self, *, limit=25, offset=0):
        if type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or not 0 <= offset <= 1_000_000:
            raise MobileFormalCoordinatorError("xingshi.formal.invalid_page")
        if self.scope != self.host.scope:
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        with self.business._transaction(self.scope, "manual_read", write=False) as db:
            ids, total = self._manual_page_selection(db, limit, offset)
            snapshots, token = self._read_status_page(db, ids)
        selection = {"ids": ids, "total": total, "offset": offset, "limit": limit}
        return {"records": self._project_status_batch(snapshots, token, selection=selection),
            "total": total, "offset": offset, "limit": limit}

    def _manual_page_selection(self, db, limit, offset):
        tables = self._invocation_tables(db)
        if not tables:
            return [], 0
        registrations = " UNION ALL ".join(f"SELECT workspace_id,run_id FROM {table}" for table in tables)
        ids = [row[0] for row in db.execute(f"""SELECT m.run_id FROM ({registrations}) m
            JOIN formal_runs r ON r.run_id=m.run_id AND r.workspace_id=m.workspace_id
            WHERE m.workspace_id=? ORDER BY r.rowid DESC,m.run_id LIMIT ? OFFSET ?""",
            (self.scope.workspace_id, limit, offset))]
        total = sum(db.execute(f"SELECT count(*) FROM {table} WHERE workspace_id=?",
            (self.scope.workspace_id,)).fetchone()[0] for table in tables)
        return ids, total

    def _recovery_action(self, record, run, job, required):
        if not required or record["dispatch_state"] in {"uncertain", "dispatching"} or job["created_by"] != self.scope.person_id:
            return None
        failed = [step for step in job["steps"] if step["state"] == "failed"]
        if job["state"] == "failed" and record["ticket"] is not None:
            if (record["dispatch_state"] == "terminal_acked" and run["status"] == "running"
                    and len(failed) == 1 and failed[0]["step_id"] == _MODEL_STEPS[run["task_kind"]][0]
                    and (job.get("error") or {}).get("cause_code") == "HUB-AGENT-MODEL-FAILED"):
                return "retry_model"
            if (record["dispatch_state"] == "terminal_acked" and run["status"] in {"running", *_SUCCESS}
                    and len(failed) == 1 and failed[0]["step_id"] in {"04-commit", "05-finalize"}):
                return "resume_local"
            return None
        # A known live-generation ticket can renew its SAME queue fence. It is
        # not requeued, its attempt is not incremented, and no model is submitted.
        if record["ticket"] is not None and record["dispatch_state"] != "terminal_acked":
            if job["state"] == "running" and self._known_ticket(record, job):
                return "resume_local"
            return None
        if job["state"] in {"queued", "running"}:
            return "resume_local"
        if job["state"] == "failed" and record["ticket"] is None and len(failed) == 1:
            return "resume_local"
        return None

    def _known_ticket(self, record, job):
        if (self.kernel is None or record["failure_code"] is not None
                or record["dispatch_state"] not in {"submitted", "terminal_acked"}
                or (record["auth_session_id"], record["auth_generation"]) !=
                    (self.scope.auth_session_id, self.scope.auth_generation)
                or job["created_by"] != self.scope.person_id or job["state"] != "running"):
            return False
        try:
            ticket = original.XingshiFormalJobRef.model_validate(record["ticket"])
            child = self.host.app.runtime_state.run_repository.get(ticket.beichen_run_id)
            original.validate_formal_run_record(child, ticket)
            binding = self.kernel.trusted_execution(ticket.beichen_run_id, child)
            step = next(item for item in job["steps"] if item["step_id"] == job["current_step_id"])
            return (binding["formal_run_id"] == record["run_id"] and binding["job_id"] == job["job_id"]
                and (step["step_id"] != ticket.step_id or step["attempt"] == ticket.attempt)
                and step["state"] == "running")
        except Exception:
            return False

    def _resume_known_ticket_lease(self, record, job):
        if not self._known_ticket(record, job):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        now = self.host.now()
        table = "mobile_formal_automatic_invocations" if record.get("trigger_kind") == "scheduled" else "mobile_formal_manual_invocations"
        with self.business._transaction(self.scope, "manual_recover") as db:
            checkpoint = db.execute(f"SELECT revision FROM {table} WHERE workspace_id=? AND run_id=?",
                (self.scope.workspace_id, record["run_id"])).fetchone()
            current, row = self.jobs._load(db, self.scope, job["job_id"])
            self.jobs._revision(row, job["revision"])
            if (checkpoint is None or checkpoint[0] != record["revision"]
                    or row["lease_owner"] != record["worker_id"]
                    or current["current_step_id"] != job["current_step_id"]
                    or row["lease_expires_at_unix_ms"] is None or row["lease_expires_at_unix_ms"] > now):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")
            expires = self.jobs._expires(now, _LEASE_MS)
            if db.execute("""UPDATE xingshi_job_queue SET lease_expires_at_unix_ms=?
                WHERE workspace_id=? AND job_id=? AND state='running' AND revision=?
                AND lease_owner=? AND lease_expires_at_unix_ms=?""",
                (expires, self.scope.workspace_id, job["job_id"], job["revision"],
                    record["worker_id"], row["lease_expires_at_unix_ms"])).rowcount != 1:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")

    def _require_postmodel_recovery(self, record, run, job):
        """Replay only local work after the exact model attempt durably finished."""
        if (record["dispatch_state"] != "terminal_acked"
                or record["failure_code"] == "HUB-AGENT-MODEL-INVOCATION-UNCERTAIN"
                or (record["auth_session_id"], record["auth_generation"]) !=
                    (self.scope.auth_session_id, self.scope.auth_generation)
                or run["status"] not in {"running", *_SUCCESS}
                or run["job_id"] != job["job_id"] or record["job_id"] != job["job_id"]
                or job["job_type"] != "xingshi.formal." + run["task_kind"]
                or job["created_by"] != self.scope.person_id
                or job.get("cancellation") is not None):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        ticket = original.XingshiFormalJobRef.model_validate(record["ticket"])
        native = self.host.app.runtime_state.run_repository.get(ticket.beichen_run_id)
        binding = self.kernel.trusted_execution(ticket.beichen_run_id, native)
        from mobile_formal_terminal_exit import _confirmed_outcome
        confirmed = _confirmed_outcome(self, binding, native, record["ticket"],
            allow_success=True, require_ack=True)
        outcome = self.kernel.artifacts.load_outcome(ticket)
        model_step = self.business.get_step(self.scope, run["run_id"], ticket.step_id)
        pending = next((step for step in job["steps"] if step["state"] in {"running", "pending", "failed"}), None)
        if (confirmed["state"] != "succeeded" or binding["formal_run_id"] != run["run_id"]
                or ticket.job_id != job["job_id"] or ticket.step_id != _MODEL_STEPS[run["task_kind"]][0]
                or binding["source_manifest_sha256"] != run["source_manifest_sha256"]
                or outcome.get("output_ref") != record["output_ref"]
                or outcome.get("output_sha256") != record["output_sha256"]
                or model_step is None or model_step["status"] not in _SUCCESS
                or model_step["step_kind"] != BUSINESS_STEP[run["task_kind"]]
                or model_step["attempt"] != ticket.attempt
                or model_step["input_sha256"] != run["source_manifest_sha256"]
                or model_step["output_sha256"] != record["output_sha256"]
                or model_step["output_artifact_ref"] != record["output_ref"]
                or model_step["beichen_run_id"] != ticket.beichen_run_id
                or pending is None or pending["step_id"] not in {ticket.step_id, "04-commit", "05-finalize"}
                or pending["replay_policy"] != "idempotent"
                or pending["step_id"] == ticket.step_id and pending["attempt"] != ticket.attempt):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        self.kernel.artifacts.load_proposal_artifact(record["output_ref"], record["output_sha256"])
        # Retained, owned ledger work is permitted; uncertain tool effects are not.
        self.kernel.contexts.terminal_evidence(ticket.beichen_run_id)

    def recover(self, run_id, *, expected_job_revision, expected_checkpoint_revision, automatic_claim=None):
        """Explicit recovery only; no model call, automatic adoption or input consumption."""
        if any(type(value) is not int or value < 1 for value in (expected_job_revision, expected_checkpoint_revision)):
            raise MobileFormalCoordinatorError("xingshi.formal.invalid_recovery_revision")
        with self._lock:
            self._ready()
            record = self._load(run_id)
            require_current_policy(self.business, self.scope, run_id)
            scheduled = record.get("trigger_kind") == "scheduled"
            if scheduled:
                from mobile_formal_automatic import require_automatic_claim
                require_automatic_claim(automatic_claim, self.host, run_id=run_id)
            elif automatic_claim is not None:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_recovery_unavailable")
            state = self.status(run_id)
            if state["job_revision"] != expected_job_revision or record["revision"] != expected_checkpoint_revision:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")
            action = state["recovery_action"]
            if action is None:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_recovery_unavailable")
            run = self.business.get_run(self.scope, run_id)
            job = self.jobs.get(self.scope, record["job_id"])
            if (action == "resume_local" and record["ticket"] is not None
                    and job["state"] == "running" and record["failure_code"] is None):
                self._resume_known_ticket_lease(record, job)
                return self.status(run_id)
            if action == "resume_local" and record["ticket"] is not None:
                self._require_postmodel_recovery(record, run, job)
            if action == "retry_model":
                ticket = original.XingshiFormalJobRef.model_validate(record["ticket"])
                outcome = self.kernel.artifacts.load_outcome(ticket)
                _, status, retryable = self._terminal_failure_evidence(record, outcome)
                if status != "failed" or not retryable:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
            now = self.host.now()
            with self.business._transaction(self.scope, "manual_recover") as db:
                table = "mobile_formal_automatic_invocations" if scheduled else "mobile_formal_manual_invocations"
                current = db.execute(f"SELECT revision FROM {table} WHERE workspace_id=? AND run_id=?",
                    (self.scope.workspace_id, run_id)).fetchone()
                if current is None or current[0] != expected_checkpoint_revision:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")
                job, row = self.jobs._load(db, self.scope, record["job_id"])
                self.jobs._revision(row, expected_job_revision)
                if job["created_by"] != self.scope.person_id:
                    raise XingshiAccessDenied("xingshi.formal.source_scope_mismatch")
                if job["state"] == "running":
                    if row["lease_expires_at_unix_ms"] is None or row["lease_expires_at_unix_ms"] > now:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_recovery_lease_active")
                    self.jobs._recover(db, self.scope, now, all_running=False, job_id=job["job_id"])
                    job, _ = self.jobs._load(db, self.scope, job["job_id"])
                if job["state"] == "failed":
                    self.jobs._retry_failed_xingshi_formal(db, self.scope, job["job_id"], job["revision"], now)
                elif job["state"] != "queued":
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_recovery_unavailable")
                changed = dict(record, revision=record["revision"] + 1,
                    worker_id=("scheduled_worker_" if scheduled else "manual_worker_") + uuid.uuid4().hex,
                    auth_session_id=self.scope.auth_session_id, auth_generation=self.scope.auth_generation,
                    failure_code=None)
                if action == "retry_model":
                    changed.update(ticket=None, dispatch_state="not_submitted", output_ref=None,
                        output_sha256=None, reflection_context=None, commit=None)
                if db.execute(f"UPDATE {table} SET record_json=?,revision=? WHERE workspace_id=? AND run_id=? AND revision=?",
                        (json.dumps(changed, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
                         changed["revision"], self.scope.workspace_id, run_id, expected_checkpoint_revision)).rowcount != 1:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")
            return self.status(run_id)

    def _fence(self, job, record):
        step = next(item for item in job["steps"] if item["step_id"] == job["current_step_id"])
        kind = {"01-preflight": "preflight", "02-source-manifest": "source_manifest",
                "04-commit": "contribution_commit", "05-finalize": "finalize"}.get(step["step_id"],
                BUSINESS_STEP[self.business.get_run(self.scope, record["run_id"])["task_kind"]])
        return {"job_id": job["job_id"], "worker_id": record["worker_id"], "step_id": step["step_id"],
                "step_kind": kind, "attempt": step["attempt"]}

    def _start(self, run, fence, input_hash, refs=None):
        return self.business.start_step(self.scope, {"run_id": run["run_id"],
            **{key: fence[key] for key in ("step_id", "step_kind", "attempt")},
            "input_sha256": input_hash, "input_artifact_refs": refs or [], "now_unix_ms": self.host.now()}, fence=fence)

    def _finish(self, run, fence, input_hash, output_hash, *, status="completed", artifact=None, beichen=None, error_code=None):
        return self.business.finish_step(self.scope, {"run_id": run["run_id"], "step_id": fence["step_id"],
            "attempt": fence["attempt"], "input_sha256": input_hash, "status": status,
            "output_sha256": output_hash, "output_artifact_ref": artifact,
            "beichen_run_id": beichen, "error_code": error_code, "now_unix_ms": self.host.now()}, fence=fence)

    def _barrier(self, run, fence, kind, evidence):
        self.business.record_barrier(self.scope, {"run_id": run["run_id"], "barrier_id": kind.replace("_", "-"),
            "barrier_kind": kind, "status": "satisfied", "evidence": evidence, "now_unix_ms": self.host.now()}, fence=fence)

    def _submit(self, run, fence, record):
        source = self.business.get_source_binding(self.scope, run["run_id"])["receipt"]
        view = source["manifest"]["reading_view"] if "manifest" in source else source["reading_view"]
        keys = ("run_id", "job_id", "workspace_id", "task_kind", "period_key", "timezone_name", "window_start_unix_ms",
                "window_end_exclusive_unix_ms", "generation", "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256",
                "graph_hash", "binding_version", "prompt_bundle_hash", "source_manifest_sha256")
        payload = {**{key: run[key] for key in keys}, "actor_id": self.scope.person_id,
            **{key: fence[key] for key in ("step_id", "step_kind", "attempt")},
            "target_journal_binding": source["bundle"]["target_journal_binding"], "output_contract_version": "xingshi.proposal.v1",
            "p0_policy_id": view["projection_policy_id"], "p0_receipt_sha256": view["receipt_sha256"],
            "source_manifest_ref": source["manifest"]["manifest_ref"] if "manifest" in source else None,
            "source_batch_refs": [batch["batch_ref"] for batch in view["batches"]],
            "channel_id": run["route"]["channel_id"], "model_id": run["route"]["model_id"], "route_generation": run["route"]["generation"],
            **self.business.freeze_task_inputs(self.scope, run["run_id"])}
        if "manifest" not in source:
            payload["business_source_bundle"] = source["bundle"]
        if run["task_kind"] == "daily_cognition_and_temporary_knowledge":
            context, record = self._reflection().prepare_context(run, fence)
            payload["reflection_task_context"] = context
            evidence = record["reflection_checkpoint"].get("evidence_bundle")
            if evidence is not None:
                payload["reflection_evidence_bundle"] = evidence
        from mobile_maintained_source import internal_source_dto
        payload = internal_source_dto(original.XingshiFormalSubmitPayload, payload,
            business=self.business, scope=self.scope)
        record = self._save(dict(record, dispatch_state="dispatching"))
        response = self.host.formal_request("xingshi.formal.submit", payload)
        ticket = original.XingshiFormalJobRef.model_validate({key: response[key]
            for key in original.XingshiFormalJobRef.model_fields}).model_dump(mode="json")
        record = self._save(dict(record, ticket=ticket, dispatch_state="submitted"))
        self._record_boundary(run["run_id"], "begin")
        return self._load(run["run_id"])

    def _terminal_failure_evidence(self, record, response):
        """Require an exact ACK, or the original confirmed response-free failure."""
        ticket = original.XingshiFormalJobRef.model_validate(record["ticket"])
        outcome = self.kernel.artifacts.load_outcome(ticket)
        prepared = self.kernel.artifacts.load_prepared_outcome(ticket)
        ack_raw = self.kernel.artifacts.load_ack_receipt(ticket)
        if not isinstance(response, dict):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        error = response.get("error") or {}
        response_id = response.get("response_id")
        if (response.get("state") not in {"failed", "cancelled"} or type(error.get("retryable")) is not bool
                or error.get("code") == "HUB-AGENT-MODEL-INVOCATION-UNCERTAIN"
                or outcome != response
                or any(outcome.get(key) != value for key, value in ticket.model_dump(mode="json").items()
                    if response_id is not None or key in {"job_id", "step_id", "attempt", "beichen_run_id", "input_sha256"})):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        raw_run = self.host.app.runtime_state.run_repository.get(ticket.beichen_run_id)
        original.validate_formal_run_record(raw_run, ticket)
        if response_id is None and record.get("trigger_kind") == "scheduled":
            disposition = _xingshi_formal_record_failure_disposition(raw_run)
            deliveries = self.host.app.runtime.inspect_run_responses(ticket.beichen_run_id)
            if (raw_run.state.status.value not in {"failed", "timed_out", "cancelled"}
                    or disposition.code != error["code"] or disposition.step_retryable != error["retryable"]
                    or response["state"] != ("cancelled" if raw_run.state.status.value == "cancelled" else "failed")
                    or response.get("response_outbox") is not None or prepared is not None or ack_raw is not None
                    or deliveries):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
            return _code(MobileFormalCoordinatorError(disposition.code)), response["state"], disposition.step_retryable
        if (not isinstance(prepared, dict) or not isinstance(ack_raw, dict)
                or not isinstance(response_id, str) or not response_id
                or prepared.get("job_ref") != record["ticket"]
                or (prepared.get("ack_intent") or {}).get("response_id") != response_id
                or outcome.get("response_outbox") != ack_raw
                or any(prepared.get("result", {}).get(key) != value for key, value in outcome.items()
                       if key != "response_outbox")):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        ack = ResponseDeliveryResult.model_validate(ack_raw)
        inspected = self.host.app.runtime.inspect_response(response_id)
        delivered = inspected.response
        if (ack.response_id != response_id or ack.status != ResponseDeliveryStatus.DELIVERED
                or inspected.status != ResponseDeliveryStatus.DELIVERED or delivered is None
                or ack.response != delivered or delivered.kind.value not in {"error", "final"}
                or str(delivered.run_id) != ticket.beichen_run_id
                or delivered.inbound_event_id != raw_run.root_event.event_id
                or delivered.reply_target != raw_run.root_event.reply_target
                or raw_run.state.status.value not in {"completed", "failed", "timed_out", "cancelled"}):
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        code = _code(MobileFormalCoordinatorError(error.get("code") or "xingshi.formal.manual_model_failed"))
        status = response["state"]
        retryable = error["retryable"]
        # The original formal policy can retry a physical MODEL-FAILED even
        # when its inner LLM error is permanent. Do not substitute that inner
        # diagnostic or finalize a recoverable business step.
        if status == "cancelled" and retryable:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        return code, status, retryable

    def _settle_model_failure(self, run, fence, record, response):
        code, status, retryable = self._terminal_failure_evidence(record, response)
        ticket = original.XingshiFormalJobRef.model_validate(record["ticket"])
        if not retryable and (run["trigger_kind"] != "scheduled" or status != "failed"):
            self._finish(run, fence, run["source_manifest_sha256"], None, status=status,
                beichen=ticket.beichen_run_id, error_code=code if status == "failed" else None)
        job = self.jobs.get(self.scope, run["job_id"])
        if status == "failed":
            envelope_code = "xingshi.formal.sidecar_failed" if code.startswith("HUB-") else code
            envelope = {
                "code": envelope_code, "category": "dependency_unavailable" if retryable else "validation",
                "message_key": "error." + envelope_code,
                "retryability": "automatic" if retryable else "manual", "severity": "error", "trace_id": job["trace"]["trace_id"],
                "cause_code": code if envelope_code != code else None}
            if run["trigger_kind"] == "scheduled":
                terminal = "terminal_confirmed" if response.get("response_id") is None else "terminal_acked"
                failed_job, record = self._fail_automatic_step(run, fence, record, envelope, code,
                    retryable=retryable, terminal_state=terminal)
                self._record_terminal_exit(run["run_id"], "failed", ticket=ticket.model_dump(mode="json"))
                if failed_job["state"] == "queued":
                    return
                if getattr(self.host, "_formal_notices", None) is not None:
                    self.host._formal_notices.signal()
                return
            self.jobs.fail_step(self.scope, run["job_id"], record["worker_id"], self.host.now(), envelope)
        else:
            cancelled = self.jobs.request_cancel(self.scope, job["job_id"], job["revision"], {
                "requested_by": self.scope.person_id, "requested_at_unix_ms": self.host.now(),
                "reason_key": "xingshi.formal.cancel.model"}, self.host.now())
            if cancelled["state"] == "cancel_requested":
                self.jobs.safe_point(self.scope, job["job_id"], record["worker_id"], self.host.now(),
                    _LEASE_MS, cancelled["progress"])
        self._save(dict(record, failure_code=code,
            dispatch_state="terminal_confirmed" if response.get("response_id") is None else "terminal_acked",
            terminal_ack_performed=response.get("response_id") is not None))
        self._record_terminal_exit(run["run_id"], status, ticket=ticket.model_dump(mode="json"))
        if status == "failed" and run["trigger_kind"] == "scheduled":
            self._queue_failure_notice(run["run_id"])

    def _fail_automatic_step(self, run, fence, record, envelope, code, *, retryable, terminal_state):
        now = self.host.now()
        with self.business._transaction(self.scope, "automatic_failure_checkpoint") as db:
            job = self.jobs._fail_step(db, self.scope, run["job_id"], record["worker_id"], now,
                envelope, now + _AUTOMATIC_RETRY_MS if retryable else None)
            changed = dict(record, failure_code=code, dispatch_state=terminal_state,
                terminal_ack_performed=terminal_state == "terminal_acked")
            if job["state"] == "queued":
                changed.update(failure_code=None, last_failure_code=code, automatic_retry=True)
                if record["ticket"] is not None:
                    changed.update(ticket=None, dispatch_state="not_submitted", reflection_context=None,
                        output_ref=None, output_sha256=None, commit=None,
                        terminal_attempts=[*record.get("terminal_attempts", []), {
                            "ticket": record["ticket"], "error_code": code, "attempt": fence["attempt"],
                            "ack_performed": terminal_state == "terminal_acked"}])
                else:
                    changed["dispatch_state"] = "not_submitted"
            saved = self._save_checkpoint(db, changed)
            if job["state"] == "failed":
                from mobile_xingshi_notice import _enqueue_formal_failure_notice
                self.business._reconcile_terminal_job_failure(db, self.scope, run["run_id"], job["revision"], now)
                _enqueue_formal_failure_notice(db, self.host, self.business, run["run_id"])
            return job, saved

    def _queue_failure_notice(self, run_id):
        from mobile_xingshi_notice import enqueue_formal_failure_notice
        try:
            enqueue_formal_failure_notice(self.host, self.business, run_id)
        except Exception as error:
            record = self._load(run_id)
            self._save(dict(record, notice_error_code=_code(error)))

    def _settle_script_failure(self, run, fence, record, error):
        """Only original safe local stages may consume a bounded queue attempt."""
        step = self.business.get_step(self.scope, run["run_id"], fence["step_id"])
        if (record["ticket"] is not None or record["dispatch_state"] in {"dispatching", "uncertain"}
                or fence["step_kind"] not in {"preflight", "source_manifest"}
                or step is not None and step["status"] in _SUCCESS):
            return False
        from xingshi_contracts import XingshiIntegrityError, XingshiInvalidRequest, XingshiSourceConflict
        code = _code(error)
        retryable = code in _SCRIPT_RETRYABLE or getattr(error, "retryable", False) is True
        if not retryable and not isinstance(error, (XingshiIntegrityError, XingshiInvalidRequest, XingshiSourceConflict)):
            return False
        job = self.jobs.get(self.scope, run["job_id"])
        envelope = {
            "code": code, "category": "temporarily_unavailable" if retryable else "validation",
            "message_key": "error." + code, "retryability": "automatic" if retryable else "manual",
            "severity": "error", "trace_id": job["trace"]["trace_id"]}
        failed, _ = self._fail_automatic_step(run, fence, record, envelope, code,
            retryable=retryable, terminal_state="local_failed")
        if failed["state"] != "queued" and getattr(self.host, "_formal_notices", None) is not None:
            self.host._formal_notices.signal()
        return True

    def _settle_owned_postmodel_failure(self, run, fence, record, code):
        """Retire only this failed local step after the exact model attempt ended."""
        if fence["step_id"] not in {"04-commit", "05-finalize"}:
            return False
        job = self.jobs.get(self.scope, record["job_id"])
        current_run = self.business.get_run(self.scope, run["run_id"])
        self._require_postmodel_recovery(record, current_run, job)
        now = self.host.now()
        with self.business._transaction(self.scope, "manual_recover") as db:
            current = self._load(run["run_id"], _db=db)
            owned_job, row = self.jobs._load(db, self.scope, job["job_id"])
            self.jobs._revision(row, job["revision"])
            step = next((item for item in owned_job["steps"]
                if item["step_id"] == fence["step_id"]), None)
            if (current != record or owned_job["current_step_id"] != fence["step_id"]
                    or step is None or step["attempt"] != fence["attempt"]):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")
            envelope_code = "xingshi.formal.local_step_failed" if code.startswith("HUB-") else code
            self.jobs._fail_step(db, self.scope, job["job_id"], record["worker_id"], now, {
                "code": envelope_code, "category": "validation", "message_key": "error." + envelope_code,
                "retryability": "manual", "severity": "error", "trace_id": job["trace"]["trace_id"],
                "cause_code": code if envelope_code != code else None})
        return True

    def _model(self, run, fence, record):
        if record["ticket"] is None:
            if record["dispatch_state"] != "not_submitted":
                raise MobileFormalCoordinatorError("xingshi.formal.manual_submission_uncertain")
            source = self.business.get_source_identity(self.scope, run["run_id"])
            self._start(run, fence, run["source_manifest_sha256"], [source["source_ref"]])
            self._submit(run, fence, record)
            return False
        self.business.assert_model_step(self.scope, run["run_id"], fence["step_id"],
            run["source_manifest_sha256"], attempt=fence["attempt"])
        self._record_boundary(run["run_id"], "begin")
        record = self._load(run["run_id"])
        started = emit_formal_diagnostic("model_poll.begin", formal_run_id=run["run_id"],
            run_id=record["ticket"]["beichen_run_id"], job_id=record["job_id"], step_id=fence["step_id"])
        response = self.host.formal_request("xingshi.formal.poll", record["ticket"])
        emit_formal_diagnostic("model_poll.end", formal_run_id=run["run_id"],
            run_id=record["ticket"]["beichen_run_id"], job_id=record["job_id"], step_id=fence["step_id"],
            outcome=response["state"], duration_ms=elapsed_ms(started))
        if response["state"] == "pending":
            return False
        if response["state"] != "succeeded":
            self._settle_model_failure(run, fence, record, response)
            return False
        if response.get("output_kind") != "proposal" or response.get("output_contract_version") != "xingshi.proposal.v1":
            raise MobileFormalCoordinatorError("xingshi.formal.manual_output_invalid")
        value = self.kernel.artifacts.load_proposal_artifact(response["output_ref"], response["output_sha256"])
        batch = self.business.stage_proposal(self.scope, run["run_id"], value)
        if batch["output_sha256"] != response["output_sha256"]:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_output_hash_mismatch")
        reflection = value.get("self_reflection")
        context = record["reflection_context"]
        if context is not None:
            if reflection is not None:
                original.validate_task_bound_reflection_draft(
                    original.XingshiTaskBoundReflectionDraft.model_validate(reflection),
                    context=original.XingshiReflectionTaskContext.model_validate(context))
        elif reflection is not None:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_reflection_task_invalid")
        self._save(dict(record, output_ref=response["output_ref"], output_sha256=response["output_sha256"], dispatch_state="terminal_acked"))
        count = sum(len(value[key]) for key in ("events", "cognitions", "cognition_revisions", "relationships", "temporary_knowledge", "organizations", "organization_memberships", "journals"))
        self._finish(run, fence, run["source_manifest_sha256"], response["output_sha256"],
            status="completed" if count else "completed_noop", artifact=response["output_ref"], beichen=record["ticket"]["beichen_run_id"])
        return True

    def _commit(self, run, fence, record):
        parent_id = _MODEL_STEPS[run["task_kind"]][0]
        batch = self.business.stage_proposal(self.scope, run["run_id"],
            self.kernel.artifacts.load_proposal_artifact(record["output_ref"], record["output_sha256"]))
        if batch["output_sha256"] != record["output_sha256"]:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_output_hash_mismatch")
        nodes = [{"run_id": run["run_id"], "source_manifest_sha256": run["source_manifest_sha256"],
                  "parent_step_id": parent_id, "parent_output_sha256": record["output_sha256"], "batches": [batch]}]
        aggregate = self.business._hash(sorted([[parent_id, record["output_sha256"], "", ""],
            [parent_id, record["output_sha256"], parent_id, batch["output_sha256"]]]))
        self._start(run, fence, aggregate, [record["output_ref"]])
        count = sum(len(batch["envelope"][key]) for key in ("events", "cognitions", "cognition_revisions", "relationships", "temporary_knowledge", "organizations", "organization_memberships", "journals"))
        evidence = {"aggregate_proposal_sha256": aggregate, "proposal_step_ids": [parent_id], "proposal_count": count}
        self._barrier(run, fence, "proposal_validated", evidence)
        receipt = self.business.commit_staged(self.scope, run["run_id"], fence["step_id"], nodes,
            now_unix_ms=self.host.now(), fence=fence)
        output_hash = receipt["commit_sha256"] if receipt else aggregate
        record = self._save(dict(record, commit={"output_sha256": output_hash, "noop": receipt is None}))
        reflection_receipt = (record.get("reflection_checkpoint") or {}).get("application_receipt")
        self._barrier(run, fence, "commit_applied", {**evidence, "commit_receipt": receipt,
            "noop": receipt is None, "self_reflection_application": reflection_receipt})
        self._finish(run, fence, aggregate, output_hash, status="completed_noop" if receipt is None else "completed",
                     artifact=receipt["commit_id"] if receipt else record["output_ref"])

    def _finalize(self, run, fence, record):
        commit = record["commit"]
        if commit is None:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_commit_checkpoint_missing")
        status = "completed_noop" if commit["noop"] else "completed"
        result = {"schema_version": 1, "run_id": run["run_id"], "task_kind": run["task_kind"],
            "period_key": run["period_key"], "status": status, "source_manifest_sha256": run["source_manifest_sha256"],
            "commit_sha256": None if commit["noop"] else commit["output_sha256"], "backup_manifest_sha256": None,
            "backup_notebook_receipt_sha256": None, "backup_notebook_chain_sha256": None, "backup_notebook_segment_count": None}
        result_hash = self.business._hash(result)
        self._start(run, fence, result_hash)
        self.business.finalize_run(self.scope, run["run_id"], status, result, now_unix_ms=self.host.now(), fence=fence)

    def _apply_finalized_reflection(self, run_id):
        record = self._load(run_id)
        if record["reflection_context"] is None:
            return
        run = self.business.get_run(self.scope, run_id)
        receipt = self.business.get_run_receipt(self.scope, run_id)
        if run["status"] not in _SUCCESS or receipt is None:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
        ended = record.get("postprocessing_end")
        if ended is not None:
            if (ended.get("reason") not in {"user_cancel", "cold_start"}
                    or ended.get("run_receipt_id") != receipt["receipt_id"]
                    or ended.get("result_sha256") != receipt["result_sha256"]):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
            return
        self._reflection().apply_after_commit(run, record, record["commit"]["output_sha256"])

    def _end_finalized_postprocessing(self, run, record, job):
        self._require_postmodel_recovery(record, run, job)
        now = self.host.now()
        with self.business._transaction(self.scope, "manual_recover") as db:
            current = self._load(run["run_id"], _db=db)
            if current != record:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_changed")
            current_job, row = self.jobs._load(db, self.scope, job["job_id"])
            self.jobs._revision(row, job["revision"])
            receipt = self.business._run_receipt(db, run["run_id"])
            final = self.business._step(db, run["run_id"], "05-finalize")
            if (not _unfinished_postprocessing(record, run, current_job, receipt)
                    or current_job["created_by"] != self.scope.person_id
                    or final is None or final["status"] != "completed"
                    or final["step_kind"] != "finalize" or final["output_sha256"] != receipt["result_sha256"]
                    or final["output_artifact_ref"] != receipt["receipt_id"]):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
            ended = record.get("postprocessing_end")
            if ended is not None and (ended.get("reason") != "user_cancel"
                    or ended.get("run_receipt_id") != receipt["receipt_id"]
                    or ended.get("result_sha256") != receipt["result_sha256"]):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
            if current_job["state"] == "running":
                if row["lease_owner"] != record["worker_id"]:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_recovery_lease_active")
                if row["lease_expires_at_unix_ms"] <= now:
                    self.jobs._recover(db, self.scope, now, all_running=False, job_id=job["job_id"])
                    current_job, _ = self.jobs._load(db, self.scope, job["job_id"])
            if current_job["state"] == "failed":
                current_job = self.jobs._retry_failed_xingshi_formal(db, self.scope,
                    job["job_id"], current_job["revision"], now)
            ended = ended or {"reason": "user_cancel", "ended_at_unix_ms": now,
                "run_receipt_id": receipt["receipt_id"], "result_sha256": receipt["result_sha256"]}
            changed = dict(record, postprocessing_end=ended, failure_code=None)
            if record["failure_code"] is not None:
                changed["last_failure_code"] = record["failure_code"]
            if current_job["state"] == "queued":
                changed["worker_id"] = ("scheduled_worker_" if record.get("trigger_kind") == "scheduled"
                    else "manual_worker_") + uuid.uuid4().hex
            record = self._save_checkpoint(db, changed)
        if current_job["state"] == "queued":
            with self.business._transaction(self.scope, "manual_read", write=False) as db:
                candidate = db.execute("SELECT job_id FROM xingshi_job_queue WHERE workspace_id=? AND state='queued' ORDER BY available_at_unix_ms,created_at_unix_ms,job_id LIMIT 1",
                    (self.scope.workspace_id,)).fetchone()
            if candidate is None or candidate[0] != job["job_id"]:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_job_busy")
            claimed = self.jobs.claim(self.scope, record["worker_id"], now,
                {"max_concurrent": 1, "lease_duration_ms": _LEASE_MS})
            if claimed is None or claimed["job"]["job_id"] != job["job_id"]:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_job_busy")
            current_job = claimed["job"]
        step = _remaining_final_step(current_job)
        self.jobs.assert_owned_step_lease(self.scope, job["job_id"], record["worker_id"],
            "05-finalize", step["attempt"], now)
        self.jobs.complete_step(self.scope, job["job_id"], record["worker_id"], now,
            {"completed_units": 5, "total_units": 5, "message_key": None})
        self._record_boundary(run["run_id"], "complete")
        return self.status(run["run_id"])

    def advance(self, run_id):
        if self._load(run_id).get("trigger_kind") == "scheduled":
            raise MobileFormalCoordinatorError("xingshi.formal.automatic_driver_required")
        return self._publish_state(self._advance(run_id))

    def advance_automatic(self, run_id, claim):
        from mobile_formal_automatic import require_automatic_claim
        require_automatic_claim(claim, self.host, run_id=run_id)
        return self._publish_state(self._advance(run_id))

    def _publish_state(self, state):
        host = getattr(self.host, "original_host", self.host)
        publisher = getattr(host, "_formal_state_publisher", None)
        if publisher is not None:
            try:
                publisher(state, self.scope)
            except Exception:
                # A view publication cannot undo or fail a durable business step.
                pass
        return state

    def drive(self, run_id, *, automatic_claim=None, observed=None):
        """One execution path for admitted UI, tool and scheduled tasks."""
        state = self.status(run_id)
        receipt_drains = 0
        for _ in range(state["total_steps"] + 17):
            before = (state["job_revision"], state["checkpoint_revision"])
            state = (self.advance(run_id) if automatic_claim is None
                else self.advance_automatic(run_id, automatic_claim))
            if observed is not None:
                observed(state)
            if (state["job_state"] in _QUEUE_TERMINAL or state["recovery_required"]
                    or state["failure_code"]):
                break
            if before == (state["job_revision"], state["checkpoint_revision"]):
                ticket = self._load(run_id).get("ticket")
                if ticket is None or not self.kernel.has_pending_delivery(ticket["beichen_run_id"]):
                    break
                if receipt_drains >= 16:
                    host = getattr(self.host, "original_host", self.host)
                    wake = getattr(host, "_formal_schedule_signal", None)
                    if wake is not None:
                        wake()
                    break
                receipt_drains += 1
        return state

    def _advance(self, run_id):
        with self._lock:
            self._ready()
            record = self._load(run_id)
            require_current_policy(self.business, self.scope, run_id)
            if (record["auth_session_id"], record["auth_generation"]) != (self.scope.auth_session_id, self.scope.auth_generation):
                raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
            if record["dispatch_state"] == "uncertain":
                raise MobileFormalCoordinatorError("xingshi.formal.manual_submission_uncertain")
            run = self.business.get_run(self.scope, run_id)
            job = self.jobs.get(self.scope, record["job_id"])
            if job["state"] in _QUEUE_TERMINAL:
                if job["state"] == "succeeded":
                    self._record_boundary(run_id, "complete")
                elif run["status"] in {"failed", "cancelled"}:
                    self._record_terminal_exit(run_id, run["status"])
                return self.status(run_id)
            if record["failure_code"] is not None:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_recovery_required")
            if job["state"] == "queued":
                if record.get("trigger_kind") == "scheduled":
                    with self.business._transaction(self.scope, "manual_read", write=False) as db:
                        available = db.execute("SELECT available_at_unix_ms FROM xingshi_job_queue WHERE job_id=?",
                            (job["job_id"],)).fetchone()[0]
                    if available > self.host.now():
                        return self.status(run_id)
                # A foreground driver must not claim another queued owner.
                with self.business._transaction(self.scope, "manual_read", write=False) as db:
                    candidate = db.execute("SELECT job_id FROM xingshi_job_queue WHERE workspace_id=? AND state='queued' ORDER BY available_at_unix_ms,created_at_unix_ms,job_id LIMIT 1",
                        (self.scope.workspace_id,)).fetchone()
                if candidate is None or candidate[0] != job["job_id"]:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_job_busy")
                claimed = self.jobs.claim(self.scope, record["worker_id"], self.host.now(),
                    {"max_concurrent": 1, "lease_duration_ms": _LEASE_MS})
                if claimed is None or claimed["job"]["job_id"] != job["job_id"]:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_job_busy")
                job = claimed["job"]
            elif job["state"] != "running":
                raise MobileFormalCoordinatorError("xingshi.formal.manual_recovery_required")
            else:
                with self.business._transaction(self.scope, "manual_read", write=False) as db:
                    expires = db.execute("SELECT lease_expires_at_unix_ms FROM xingshi_job_queue WHERE job_id=?",
                        (job["job_id"],)).fetchone()[0]
                if expires is not None and expires <= self.host.now() and self._known_ticket(record, job):
                    self._resume_known_ticket_lease(record, job)
            fence = self._fence(job, record)
            self.jobs.assert_owned_step_lease(self.scope, job["job_id"], record["worker_id"],
                fence["step_id"], fence["attempt"], self.host.now())
            self.jobs.heartbeat_lease(self.scope, job["job_id"], record["worker_id"], self.host.now(), _LEASE_MS)
            try:
                complete = True
                prior_step = self.business.get_step(self.scope, run_id, fence["step_id"])
                if prior_step is not None and prior_step["status"] in _SUCCESS:
                    # A durable business finish can precede the queue checkpoint.
                    # Retire only that queue gap; never run its model/commit again.
                    if prior_step["step_kind"] != fence["step_kind"]:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_checkpoint_corrupt")
                    if fence["step_kind"] == "finalize" and self.business.get_run_receipt(self.scope, run_id) is None:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
                elif fence["step_kind"] == "preflight":
                    input_hash = self.business._hash({key: run[key] for key in ("run_id", "task_kind", "period_key", "route")})
                    self._start(run, fence, input_hash)
                    output = {**{key: run[key] for key in ("run_id", "task_kind", "period_key")}, "preflight": "satisfied"}
                    self._finish(run, fence, input_hash, self.business._hash(output))
                elif fence["step_kind"] == "source_manifest":
                    self.host.catch_up()
                    frozen_bundle = self.business.freeze_source(self.scope, run_id, now_unix_ms=self.host.now(), fence=fence)
                    payload = self.business.prepare_payload(self.scope, run_id)
                    input_hash = self.business._hash(payload)
                    self._start(run, fence, input_hash)
                    response = self.host.formal_request("xingshi.formal.prepare", payload)
                    self.business.bind_source_receipt(self.scope, run_id, response, now_unix_ms=self.host.now(), fence=fence)
                    bound_run = self.business.get_run(self.scope, run_id)
                    self._barrier(run, fence, "source_frozen", {"source_manifest_sha256": bound_run["source_manifest_sha256"]})
                    if run["task_kind"] in {"monthly_journal", "yearly_journal"}:
                        bundle = frozen_bundle
                        monthly = run["task_kind"] == "monthly_journal"
                        self._barrier(run, fence, "weekly_runs_complete" if monthly else "december_monthly_complete", {
                            "period_key": run["period_key"], "checked_at_unix_ms": self.host.now(),
                            "policy": "period_reflection_v2", "upstream_required": False, "source_frozen": True,
                            "upstream_kind": "weekly_journal" if monthly else "monthly_journal",
                            "upstream_period_head_count": len(bundle["source_period_keys"] if monthly else bundle["source_monthly_period_keys"]),
                            "upstream_journal_record_count": len(bundle["journals"]),
                            "formal_memory_record_count": len(bundle["formal_memory_source_bundle"]["organizer_input_manifest"]["members"]),
                            "projection_sha256": bound_run["source_manifest_sha256"],
                        })
                    self._finish(run, fence, input_hash, bound_run["source_manifest_sha256"])
                elif fence["step_kind"] == "contribution_commit":
                    self._commit(run, fence, record)
                elif fence["step_kind"] == "finalize":
                    self._finalize(run, fence, record)
                else:
                    complete = self._model(run, fence, record)
                if complete:
                    if fence["step_kind"] == "finalize":
                        # Core content and its watermark are already durable.
                        # Keep this queue lease until local reflection completes.
                        self._apply_finalized_reflection(run_id)
                    done = sum(step["state"] == "succeeded" for step in job["steps"]) + 1
                    self.jobs.complete_step(self.scope, job["job_id"], record["worker_id"], self.host.now(),
                        {"completed_units": done, "total_units": 5, "message_key": None})
                    if fence["step_kind"] == "finalize":
                        self._record_boundary(run_id, "complete")
                    emit_formal_diagnostic("task.completed" if fence["step_kind"] == "finalize" else "step.completed",
                        formal_run_id=run_id, job_id=record["job_id"], step_id=fence["step_id"],
                        run_id=(record.get("ticket") or {}).get("beichen_run_id"),
                        task_kind=run["task_kind"], outcome="succeeded", completed_steps=done, total_steps=5)
            except BaseException as error:
                code = _code(error)
                # Never resubmit an accepted/possibly accepted invocation or
                # drop its fence because an observer/response failed.
                current = self._load(run_id)
                uncertain = current["dispatch_state"] == "dispatching"
                current = self._save(dict(current, failure_code=code,
                    dispatch_state="uncertain" if uncertain else current["dispatch_state"]))
                emit_formal_diagnostic("step.failed", formal_run_id=run_id, job_id=current["job_id"],
                    run_id=(current.get("ticket") or {}).get("beichen_run_id"),
                    step_id=fence["step_id"], task_kind=run["task_kind"], failure_code=code,
                    exception_type=type(error).__name__, outcome="failed")
                if not uncertain and fence["step_id"] in {"04-commit", "05-finalize"}:
                    try:
                        self._settle_owned_postmodel_failure(run, fence, current, code)
                    except Exception as settlement_error:
                        emit_formal_diagnostic("step.settlement_failed", formal_run_id=run_id,
                            job_id=current["job_id"], step_id=fence["step_id"],
                            failure_code=_code(settlement_error), outcome="failed")
                if current.get("trigger_kind") == "scheduled":
                    if self._settle_script_failure(run, fence, current, error):
                        return self.status(run_id)
                    from mobile_xingshi_notice import enqueue_formal_attention
                    enqueue_formal_attention(self.host, self.business, current)
                raise
            return self.status(run_id)

    def cancel(self, run_id, *, expected_job_revision, expected_job_id=None, intent="cancel"):
        return self._publish_state(self._cancel(run_id, expected_job_revision=expected_job_revision,
            expected_job_id=expected_job_id, intent=intent))

    def _cancel(self, run_id, *, expected_job_revision, expected_job_id, intent):
        if type(expected_job_revision) is not int or expected_job_revision < 1:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_job_revision_changed")
        if intent not in {"cancel", "end_failed"}:
            raise MobileFormalCoordinatorError("xingshi.formal.manual_cancel_intent_changed")
        with self._lock:
            self._local_ready()
            record = self._load(run_id)
            require_terminal_policy(self.business, self.scope, run_id)
            if (record["auth_session_id"], record["auth_generation"]) != (self.scope.auth_session_id, self.scope.auth_generation):
                raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
            job = self.jobs.get(self.scope, record["job_id"])
            if expected_job_id is not None and expected_job_id != record["job_id"]:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_cancel_job_changed")
            if (job["revision"] < expected_job_revision
                    or intent == "end_failed" and job["revision"] != expected_job_revision):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_job_revision_changed")
            if record["dispatch_state"] in {"uncertain", "dispatching"}:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_submission_uncertain")
            if job["state"] == "succeeded":
                raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_job")
            run = self.business.get_run(self.scope, run_id)
            receipt = self.business.get_run_receipt(self.scope, run_id)
            if intent == "cancel" and _unfinished_postprocessing(record, run, job, receipt):
                if expected_job_revision != job["revision"]:
                    raise MobileFormalCoordinatorError("xingshi.formal.manual_job_revision_changed")
                return self._end_finalized_postprocessing(run, record, job)
            if (intent == "end_failed") != (job["state"] == "failed"):
                raise MobileFormalCoordinatorError("xingshi.formal.manual_cancel_intent_changed")
            expected_job_revision = job["revision"]
            if run["status"] in _SUCCESS or receipt is not None:
                raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_job")
            if (job["created_by"] != self.scope.person_id or job["job_id"] != run["job_id"]
                    or job["job_type"] != "xingshi.formal." + run["task_kind"]):
                raise XingshiAccessDenied("xingshi.formal.source_scope_mismatch")
            queued_retry = None
            if record["ticket"] is None:
                from mobile_formal_terminal_exit import prepare_queued_retry_cancel, require_no_native_submission
                if record.get("terminal_attempts"):
                    queued_retry = prepare_queued_retry_cancel(self, run_id, stopped=job["state"] == "cancelled")
                    if queued_retry["job_revision"] != expected_job_revision:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_job_revision_changed")
                else:
                    require_no_native_submission(self.host, record["job_id"])
            if job["state"] == "failed" and record["ticket"] is not None:
                state = self.status(run_id)
                if run["status"] in {"pending", "running"}:
                    if not state["can_end_failed"]:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
                    ticket = original.XingshiFormalJobRef.model_validate(record["ticket"])
                    outcome = self.kernel.artifacts.load_outcome(ticket)
                    _, terminal, _ = self._terminal_failure_evidence(record, outcome)
                    if terminal != "failed":
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
                    self.kernel.contexts.terminal_evidence(ticket.beichen_run_id)
                    if getattr(self.host, "namespace_registry", None) is None:
                        self.business.reconcile_terminal_job_failure(self.scope, run_id, job["revision"], self.host.now())
                    else:
                        # This exact user stop already passed manual_cancel and
                        # terminal ownership proofs; reuse its owned checkpoint
                        # action, retaining the original reconciliation/CAS.
                        with self.business._transaction(self.scope, "manual_checkpoint") as db:
                            self.business._reconcile_terminal_job_failure(db, self.scope, run_id,
                                job["revision"], self.host.now())
                    self._save(dict(self._load(run_id), failed_attempt_ended=True))
                    self._record_terminal_exit(run_id, "failed")
                    self._queue_failure_notice(run_id)
                    return self.status(run_id)
                if run["status"] == "failed":
                    self._record_terminal_exit(run_id, "failed")
                    return self.status(run_id)
                raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
            if record["ticket"] is not None and job["state"] != "cancelled":
                # The original cancellation port validates the same accepted
                # root/ticket. Queue cancellation then fences any late tool.
                stopped = self.host.formal_request("xingshi.formal.cancel", record["ticket"])
                if stopped.get("state") != "cancelled":
                    from mobile_formal_terminal_exit import _confirmed_outcome
                    native = self.host.app.runtime_state.run_repository.get(record["ticket"]["beichen_run_id"])
                    binding = self.kernel.trusted_execution(record["ticket"]["beichen_run_id"], native)
                    if native.state.status.value not in {"completed", "failed", "timed_out"}:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_terminal_unconfirmed")
                    _confirmed_outcome(self, binding, native, record["ticket"], allow_success=True, require_ack=True)
                self.kernel.contexts.terminal_evidence(record["ticket"]["beichen_run_id"])
            if job["state"] not in {"cancelled", "failed"}:
                if queued_retry is not None and prepare_queued_retry_cancel(self, run_id) != queued_retry:
                    raise MobileFormalCoordinatorError("xingshi.formal.terminal_exit_unconfirmed")
                job = self.jobs.request_cancel(self.scope, job["job_id"], job["revision"],
                    {"requested_by": self.scope.person_id, "requested_at_unix_ms": self.host.now(),
                     "reason_key": "xingshi.formal.cancel.user"}, self.host.now())
                if job["state"] == "cancel_requested":
                    job = self.jobs.safe_point(self.scope, job["job_id"], record["worker_id"], self.host.now(),
                        _LEASE_MS, job["progress"])
            self.business.cancel_run(self.scope, run_id, "xingshi.formal.cancel.user",
                expected_job_revision=job["revision"], now_unix_ms=self.host.now())
            if queued_retry is not None:
                self._record_queued_retry_exit(queued_retry)
            else:
                self._record_terminal_exit(run_id, "cancelled")
            return self.status(run_id)
