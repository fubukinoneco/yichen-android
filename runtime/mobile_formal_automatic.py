"""Event-driven Android adapter for the original organizer plan contract.

The native owner multiplexes these deadlines with its existing AlarmManager
signal. No polling thread, generic executor, manual alias, or startup replay is
created here. Successful progress comes only from the exact bound formal receipt.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
import json
import threading
import uuid
from zoneinfo import ZoneInfo

from mobile_formal_admission import MEMORY_PERIOD_KINDS, first_memory_at, memory_period_key, memory_period_reason
from xingshi_business_contracts import DAILY_KINDS, MODEL_KINDS, SUCCESS, TERMINAL, resolve_local, sha_parts
from xingshi_contracts import XingshiAccessDenied, XingshiIntegrityError, XingshiInvalidRequest

QUIET_WINDOW_MS = 900_000
ORGANIZER_LEASE_MS = 21_600_000
JOB_HEARTBEAT_MS = 180_000
PLAN_BATCH_LIMIT = 4096
PRIORITIES = {kind: (index + 1) * 10 for index, kind in enumerate(MODEL_KINDS)}
ORGANIZER_KINDS = {kind: kind.removesuffix("_journal") for kind in MODEL_KINDS}
_CLAIM_KEY = object()
_STOPPED = {"succeeded", "failed", "cancelled"}
_DDL = (
    """CREATE TABLE IF NOT EXISTS mobile_organizer_chains (
        workspace_id TEXT NOT NULL, task_kind TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), PRIMARY KEY(workspace_id,task_kind))""",
    """CREATE TABLE IF NOT EXISTS mobile_organizer_user_activity (
        workspace_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, occurred_at_unix_ms INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mobile_organizer_plans (
        plan_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, task_kind TEXT NOT NULL,
        period_key TEXT NOT NULL, cutoff_end_unix_ms INTEGER NOT NULL, due_at_unix_ms INTEGER NOT NULL,
        priority INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN
            ('pending','running','blocked','completed','completed_noop','failed')),
        claimed_by TEXT, lease_id TEXT, lease_expires_at_unix_ms INTEGER,
        error_code TEXT, created_at_unix_ms INTEGER NOT NULL, updated_at_unix_ms INTEGER NOT NULL,
        UNIQUE(workspace_id,task_kind,period_key))""",
    """CREATE TABLE IF NOT EXISTS mobile_organizer_plan_run_bindings (
        plan_id TEXT NOT NULL REFERENCES mobile_organizer_plans(plan_id), workspace_id TEXT NOT NULL,
        claim_lease_id TEXT NOT NULL, run_id TEXT NOT NULL UNIQUE REFERENCES formal_runs(run_id),
        created_at_unix_ms INTEGER NOT NULL, PRIMARY KEY(plan_id,claim_lease_id))""",
    """CREATE TABLE IF NOT EXISTS mobile_organizer_receipts (
        receipt_id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES mobile_organizer_plans(plan_id),
        workspace_id TEXT NOT NULL, claim_lease_id TEXT NOT NULL, task_kind TEXT NOT NULL,
        period_key TEXT NOT NULL, status TEXT NOT NULL, result_json TEXT NOT NULL,
        result_sha256 TEXT NOT NULL, completed_at_unix_ms INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mobile_organizer_period_progress (
        workspace_id TEXT NOT NULL, task_kind TEXT NOT NULL, period_key TEXT NOT NULL,
        cutoff_end_unix_ms INTEGER NOT NULL, status TEXT NOT NULL, receipt_id TEXT NOT NULL
            REFERENCES mobile_organizer_receipts(receipt_id), updated_at_unix_ms INTEGER NOT NULL,
        PRIMARY KEY(workspace_id,task_kind,period_key))""",
    """CREATE TABLE IF NOT EXISTS mobile_organizer_recoveries (
        plan_id TEXT NOT NULL REFERENCES mobile_organizer_plans(plan_id), workspace_id TEXT NOT NULL,
        expected_error_code TEXT NOT NULL, expected_updated_at_unix_ms INTEGER NOT NULL,
        prior_run_id TEXT, supersedes_run_id TEXT, supersession_kind TEXT,
        recovered_at_unix_ms INTEGER NOT NULL, PRIMARY KEY(plan_id,recovered_at_unix_ms))""",
)


def _next_month(value):
    return date(value.year + (value.month == 12), 1 if value.month == 12 else value.month + 1, 1)


def calendar_plans(kind, created_at_ms, now_ms, timezone_name, *, after_cutoff=0, first_memory_at_unix_ms=None):
    """PC wall-clock boundaries, including one not-yet-due alarm projection."""
    if kind not in MODEL_KINDS:
        raise XingshiInvalidRequest("xingshi.organizer.invalid_task_kind")
    zone = ZoneInfo(timezone_name)
    created = datetime.fromtimestamp(created_at_ms / 1000, zone).date()
    if after_cutoff:
        current = datetime.fromtimestamp(after_cutoff / 1000, zone).date()
    elif kind in DAILY_KINDS:
        current = created
    elif kind == "weekly_journal":
        current = created - timedelta(days=created.weekday())
    elif kind == "monthly_journal":
        current = created.replace(day=1)
    else:
        current = date(created.year, 1, 1)
    if kind in MEMORY_PERIOD_KINDS and first_memory_at_unix_ms is not None:
        from xingshi_business_contracts import period_window
        earliest = memory_period_key(kind, first_memory_at_unix_ms, timezone_name)
        start, _ = period_window(kind, earliest, timezone_name)
        current = max(current, datetime.fromtimestamp(start / 1000, zone).date())
    for _ in range(PLAN_BATCH_LIMIT + 1):
        if kind in DAILY_KINDS:
            end, minute, period = current + timedelta(days=1), 5, current.isoformat()
        elif kind == "weekly_journal":
            end, minute = current + timedelta(days=7), 10
            iso = current.isocalendar()
            period = f"{iso.year:04d}-W{iso.week:02d}"
        elif kind == "monthly_journal":
            end, minute, period = _next_month(current), 20, current.strftime("%Y-%m")
        else:
            end, minute, period = date(current.year + 1, 1, 1), 30, str(current.year)
        cutoff = int(resolve_local(datetime.combine(end, time.min), zone).timestamp() * 1000)
        due = int(resolve_local(datetime.combine(end, time(0, minute)), zone).timestamp() * 1000)
        yield {"task_kind": kind, "period_key": period, "cutoff_end_unix_ms": cutoff, "due_at_unix_ms": due}
        if due > now_ms:
            return
        current = end


def scheduled_run_id(workspace_id, plan_id, lease_id):
    key = uuid.uuid5(uuid.NAMESPACE_URL, workspace_id + "\0" + plan_id + ":" + lease_id).hex
    return "scheduled_run_" + key


class _AutomaticClaim:
    def __init__(self, driver, plan, key):
        if key is not _CLAIM_KEY:
            raise XingshiAccessDenied("xingshi.organizer.native_claim_required")
        self.driver, self.scope = driver, driver.host.scope
        self.plan_id, self.lease_id = plan["plan_id"], plan["lease_id"]
        self.task_kind, self.period_key = plan["task_kind"], plan["period_key"]
        self.expected_run_id = scheduled_run_id(self.scope.workspace_id, self.plan_id, self.lease_id)
        recovery = driver.store.recovery_for_claim(plan)
        self.supersedes_run_id = recovery["supersedes_run_id"] if recovery else None
        self.supersession_kind = recovery["supersession_kind"] if recovery else None

    def require(self, host, run_id=None):
        driver = self.driver
        if host is not driver.host or driver._closed or host.scope != self.scope or self.plan_id not in driver._claims:
            raise XingshiAccessDenied("xingshi.organizer.claim_scope_changed")
        with driver.store.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_organizer_plans WHERE plan_id=? AND workspace_id=?",
                (self.plan_id, self.scope.workspace_id)).fetchone()
            if (row is None or row["status"] != "running" or row["lease_id"] != self.lease_id
                    or row["claimed_by"] != driver._worker_id):
                raise XingshiAccessDenied("xingshi.organizer.claim_lease_changed")
            if run_id is None:
                if row["lease_expires_at_unix_ms"] <= host.now():
                    raise XingshiAccessDenied("xingshi.organizer.claim_expired")
            else:
                bound = db.execute("SELECT run_id FROM mobile_organizer_plan_run_bindings WHERE plan_id=? AND claim_lease_id=?",
                    (self.plan_id, self.lease_id)).fetchone()
                if run_id != self.expected_run_id or bound is None or bound[0] != run_id:
                    raise XingshiAccessDenied("xingshi.organizer.run_binding_changed")


def require_automatic_claim(claim, host, *, run_id=None):
    if type(claim) is not _AutomaticClaim:
        raise XingshiAccessDenied("xingshi.organizer.native_claim_required")
    claim.require(host, run_id)


class MobileOrganizerSqliteStore:
    def __init__(self, host, business=None):
        self.host, self.scope = host, host.scope
        self.business = business if business is not None else host.ensure_business()
        if self.business.database is not host.database:
            raise XingshiIntegrityError("xingshi.organizer.database_mismatch")
        with self.transaction() as db:
            for statement in _DDL:
                db.execute(statement)
            for kind in MODEL_KINDS:
                db.execute("INSERT OR IGNORE INTO mobile_organizer_chains VALUES(?,?,0)", (self.scope.workspace_id, kind))

    @contextmanager
    def transaction(self, *, write=True):
        if self.scope != self.host.scope or self.host._closed:
            raise XingshiAccessDenied("xingshi.organizer.auth_scope_changed")
        with self.business._transaction(self.scope, "organizer_write" if write else "organizer_read", write=write) as db:
            yield db

    def settings(self):
        with self.transaction(write=False) as db:
            row = db.execute("SELECT * FROM formal_settings WHERE workspace_id=?", (self.scope.workspace_id,)).fetchone()
            value = dict(row)
            value["enabled"] = bool(value["enabled"])
            value["chains"] = {item["task_kind"]: bool(item["enabled"]) for item in db.execute(
                "SELECT task_kind,enabled FROM mobile_organizer_chains WHERE workspace_id=?", (self.scope.workspace_id,))}
            return value

    def update_settings(self, *, enabled, chains, expected_revision):
        if type(enabled) is not bool or not isinstance(chains, dict) or set(chains) != set(MODEL_KINDS) or any(type(v) is not bool for v in chains.values()) or type(expected_revision) is not int:
            raise XingshiInvalidRequest("xingshi.organizer.invalid_settings")
        with self.transaction() as db:
            changed = db.execute("UPDATE formal_settings SET enabled=?,revision=revision+1,updated_at_unix_ms=? WHERE workspace_id=? AND revision=?",
                (int(enabled), self.host.now(), self.scope.workspace_id, expected_revision)).rowcount
            if changed != 1:
                raise XingshiInvalidRequest("xingshi.organizer.settings_revision_changed")
            for kind, value in chains.items():
                if db.execute("UPDATE mobile_organizer_chains SET enabled=? WHERE workspace_id=? AND task_kind=?", (int(value), self.scope.workspace_id, kind)).rowcount != 1:
                    raise XingshiIntegrityError("xingshi.organizer.chain_settings_missing")
        return self.settings()

    def calendar_plans(self, kind, settings, now, *, after_cutoff=0, db=None):
        first_memory = None
        if kind in MEMORY_PERIOD_KINDS:
            if db is None:
                with self.transaction(write=False) as connection:
                    first_memory = first_memory_at(connection, self.scope.workspace_id)
            else:
                first_memory = first_memory_at(db, self.scope.workspace_id)
            if first_memory is None:
                return iter(())
        return calendar_plans(kind, settings["created_at_unix_ms"], now, settings["timezone_name"],
            after_cutoff=after_cutoff, first_memory_at_unix_ms=first_memory)

    def generate(self, settings, now):
        future = []
        with self.transaction() as db:
            due_plans = []
            for kind in MODEL_KINDS:
                if not settings["enabled"] or not settings["chains"][kind]:
                    continue
                after = db.execute("SELECT max(cutoff_end_unix_ms) FROM mobile_organizer_plans WHERE workspace_id=? AND task_kind=?", (self.scope.workspace_id, kind)).fetchone()[0] or 0
                for value in self.calendar_plans(kind, settings, now, after_cutoff=after, db=db):
                    if value["due_at_unix_ms"] > now:
                        future.append(value["due_at_unix_ms"])
                        break
                    due_plans.append(value)
            due_plans.sort(key=lambda value: (value["cutoff_end_unix_ms"], PRIORITIES[value["task_kind"]], value["due_at_unix_ms"], value["period_key"]))
            for value in due_plans[:PLAN_BATCH_LIMIT]:
                kind = value["task_kind"]
                plan_id = "xorg_" + sha_parts("xingshi.organizer.plan.v1", self.scope.workspace_id, ORGANIZER_KINDS[kind], value["period_key"])
                db.execute("INSERT OR IGNORE INTO mobile_organizer_plans VALUES(?,?,?,?,?,?,?,'pending',NULL,NULL,NULL,NULL,?,?)",
                    (plan_id, self.scope.workspace_id, kind, value["period_key"], value["cutoff_end_unix_ms"], value["due_at_unix_ms"], PRIORITIES[kind], now, now))
            if len(due_plans) > PLAN_BATCH_LIMIT:
                future.append(now + 1000)
            return min(future) if future else None

    def plans(self, *, running=False):
        with self.transaction(write=False) as db:
            query = "SELECT * FROM mobile_organizer_plans WHERE workspace_id=?" + (" AND status='running'" if running else "")
            return [dict(row) for row in db.execute(query + " ORDER BY priority,cutoff_end_unix_ms,due_at_unix_ms,plan_id", (self.scope.workspace_id,))]

    def next_candidate(self, settings, now):
        eligible = [p for p in self.plans() if settings["chains"][p["task_kind"]] and p["due_at_unix_ms"] <= now]
        if any(plan["task_kind"] in MEMORY_PERIOD_KINDS for plan in eligible):
            with self.transaction(write=False) as db:
                first_memory = first_memory_at(db, self.scope.workspace_id)
            eligible = [plan for plan in eligible if memory_period_reason(plan["task_kind"], plan["period_key"],
                settings["timezone_name"], first_memory) is None]
        for candidate in eligible:
            if candidate["status"] != "pending":
                continue
            if any(p["status"] not in SUCCESS and (p["priority"], p["cutoff_end_unix_ms"]) < (candidate["priority"], candidate["cutoff_end_unix_ms"]) for p in eligible):
                continue
            return candidate
        return None

    def quiet_until(self, plan):
        with self.transaction(write=False) as db:
            row = db.execute("SELECT occurred_at_unix_ms FROM mobile_organizer_user_activity WHERE workspace_id=?", (self.scope.workspace_id,)).fetchone()
        return max(plan["due_at_unix_ms"], row[0] if row else 0) + QUIET_WINDOW_MS

    def definition_due_at_millis(self):
        """Project definitions only; do not generate, claim or resume a plan."""
        settings, now = self.settings(), self.host.now()
        if not settings["enabled"] or not any(settings["chains"].values()):
            return None
        plans, deadlines = self.plans(), []
        if any(plan["status"] == "running" for plan in plans):
            raise XingshiAccessDenied("mobile.restart.organizer_cold_gate_required")
        for kind, enabled in settings["chains"].items():
            if not enabled:
                continue
            after = max((plan["cutoff_end_unix_ms"] for plan in plans if plan["task_kind"] == kind), default=0)
            for value in self.calendar_plans(kind, settings, now, after_cutoff=after):
                if value["due_at_unix_ms"] > now:
                    deadlines.append(value["due_at_unix_ms"])
                    break
        candidate = self.next_candidate(settings, now)
        if candidate is not None:
            deadlines.append(max(now, self.quiet_until(candidate)))
        return min(deadlines) if deadlines else None

    def claim(self, plan, worker, now):
        lease = "xorglease_" + sha_parts("xingshi.organizer.lease.v2", plan["plan_id"], str(now), worker, uuid.uuid4().hex)
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM mobile_organizer_plans WHERE workspace_id=? AND status='running'", (self.scope.workspace_id,)).fetchone():
                raise XingshiInvalidRequest("xingshi.organizer.busy")
            if db.execute("UPDATE mobile_organizer_plans SET status='running',claimed_by=?,lease_id=?,lease_expires_at_unix_ms=?,updated_at_unix_ms=? WHERE plan_id=? AND workspace_id=? AND status='pending'",
                    (worker, lease, now + ORGANIZER_LEASE_MS, now, plan["plan_id"], self.scope.workspace_id)).rowcount != 1:
                raise XingshiInvalidRequest("xingshi.organizer.plan_changed")
            return dict(db.execute("SELECT * FROM mobile_organizer_plans WHERE plan_id=?", (plan["plan_id"],)).fetchone())

    def recover_failed_plan(self, *, plan_id, expected_error_code, expected_updated_at_unix_ms):
        """Explicit CAS reopening of the same dependency position, never an old execution."""
        if (not isinstance(plan_id, str) or not plan_id or len(plan_id) > 160
                or not isinstance(expected_error_code, str) or not expected_error_code or len(expected_error_code) > 160
                or type(expected_updated_at_unix_ms) is not int or expected_updated_at_unix_ms < 1):
            raise XingshiInvalidRequest("xingshi.organizer_plan_recovery_invalid_request")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM mobile_organizer_plans WHERE plan_id=? AND workspace_id=?",
                (plan_id, self.scope.workspace_id)).fetchone()
            if row is None:
                raise XingshiInvalidRequest("xingshi.organizer_plan_recovery_not_found")
            plan = dict(row)
            if (plan["status"] != "failed" or plan["error_code"] != expected_error_code
                    or plan["updated_at_unix_ms"] != expected_updated_at_unix_ms
                    or any(plan[key] is not None for key in ("claimed_by", "lease_id", "lease_expires_at_unix_ms"))):
                raise XingshiInvalidRequest("xingshi.organizer_plan_recovery_conflict")
            receipt = db.execute("SELECT * FROM mobile_organizer_receipts WHERE plan_id=? AND workspace_id=? ORDER BY rowid DESC LIMIT 1",
                (plan_id, self.scope.workspace_id)).fetchone()
            if receipt is None or receipt["status"] != "failed":
                raise XingshiIntegrityError("xingshi.organizer.failure_receipt_conflict")
            result = json.loads(receipt["result_json"])
            if self.business._hash(result) != receipt["result_sha256"]:
                raise XingshiIntegrityError("xingshi.organizer.failure_receipt_conflict")
            if type(result.get("unknown_effects")) is not bool:
                raise XingshiIntegrityError("xingshi.organizer.failure_receipt_conflict")
            prior = result.get("formal_run_id")
            supersedes, supersession = None, None
            if prior is not None:
                run = self.business._run(db, self.scope, prior)
                queued = db.execute("SELECT 1 FROM xingshi_job_queue WHERE job_id=?", (run["job_id"],)).fetchone()
                if queued is None:
                    from mobile_formal_unqueued_cancel import _verified_unqueued_cold_cancel
                    stopped_job = _verified_unqueued_cold_cancel(db, self.scope, run)
                else:
                    job, _ = self.business.jobs._load(db, self.scope, run["job_id"])
                    stopped_job = job["state"] in {"failed", "cancelled"}
                if (run["status"] not in {"failed", "blocked", "cancelled"} or not stopped_job
                        or (run["task_kind"], run["period_key"], run["trigger_kind"]) != (plan["task_kind"], plan["period_key"], "scheduled")):
                    raise XingshiIntegrityError("xingshi.organizer.recovery_binding_mismatch")
                if result["unknown_effects"]:
                    self._verify_unknown_recovery(db, run, None if queued is None else job)
                head = db.execute("SELECT head_run_id FROM formal_period_heads WHERE workspace_id=? AND task_kind=? AND period_key=?",
                    (self.scope.workspace_id, plan["task_kind"], plan["period_key"])).fetchone()
                head_run = self.business._run(db, self.scope, head[0]) if head else None
                if (head_run is None or head_run["status"] not in TERMINAL
                        or head_run["run_id"] != prior and run.get("supersedes_run_id") != head_run["run_id"]
                        or db.execute("SELECT 1 FROM formal_runs WHERE workspace_id=? AND task_kind=? AND period_key=? AND status NOT IN ('completed','completed_noop','failed','blocked','cancelled')",
                            (self.scope.workspace_id, plan["task_kind"], plan["period_key"])).fetchone()):
                    raise XingshiIntegrityError("xingshi.organizer.recovery_head_changed")
                if head_run["status"] in SUCCESS:
                    success = db.execute("SELECT record_json FROM run_receipts WHERE run_id=?", (head_run["run_id"],)).fetchone()
                    saved = json.loads(success[0]) if success else {}
                    if saved.get("status") != head_run["status"] or self.business._hash(saved.get("result")) != saved.get("result_sha256"):
                        raise XingshiIntegrityError("xingshi.organizer.recovery_head_changed")
                supersedes = head_run["run_id"]
                supersession = "cancelled_rerun" if head_run["status"] == "cancelled" else "manual_rerun"
            elif result["unknown_effects"]:
                expected = scheduled_run_id(self.scope.workspace_id, plan_id, receipt["claim_lease_id"])
                if (db.execute("SELECT 1 FROM formal_runs WHERE workspace_id=? AND run_id=?", (self.scope.workspace_id, expected)).fetchone()
                        or db.execute("SELECT 1 FROM mobile_organizer_plan_run_bindings WHERE plan_id=? AND claim_lease_id=?", (plan_id, receipt["claim_lease_id"])).fetchone()):
                    raise XingshiInvalidRequest("xingshi.organizer.unknown_effects_requires_inspection")
            recovered_at = max(self.host.now(), expected_updated_at_unix_ms + 1)
            if db.execute("UPDATE mobile_organizer_plans SET status='pending',error_code=NULL,updated_at_unix_ms=? WHERE plan_id=? AND workspace_id=? AND status='failed' AND error_code=? AND updated_at_unix_ms=?",
                    (recovered_at, plan_id, self.scope.workspace_id, expected_error_code, expected_updated_at_unix_ms)).rowcount != 1:
                raise XingshiInvalidRequest("xingshi.organizer_plan_recovery_conflict")
            db.execute("INSERT INTO mobile_organizer_recoveries VALUES(?,?,?,?,?,?,?,?)",
                (plan_id, self.scope.workspace_id, expected_error_code, expected_updated_at_unix_ms,
                 prior, supersedes, supersession, recovered_at))
            return dict(db.execute("SELECT * FROM mobile_organizer_plans WHERE plan_id=?", (plan_id,)).fetchone())

    def _verify_unknown_recovery(self, db, run, job):
        """A cold audit is not a claim that transaction-external effects vanished."""
        if any(db.execute(f"SELECT 1 FROM {table} WHERE run_id=?", (run["run_id"],)).fetchone()
                for table in ("run_receipts", "formal_run_source_activations", "formal_run_input_consumptions")):
            raise XingshiInvalidRequest("xingshi.organizer.unknown_effects_requires_inspection")
        if job is None:
            return  # The original pristine unqueued audit was verified above.
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_cold_start_abandoned_formal'").fetchone() is None:
            raise XingshiInvalidRequest("xingshi.organizer.unknown_effects_requires_inspection")
        audit = db.execute("SELECT * FROM mobile_cold_start_abandoned_formal WHERE workspace_id=? AND run_id=?",
            (self.scope.workspace_id, run["run_id"])).fetchone()
        from mobile_cold_start import ABANDONED_REASON
        if (audit is None or not audit["finalized"] or audit["reason_code"] != ABANDONED_REASON
                or audit["job_id"] != job["job_id"] or audit["stopped_job_revision"] != job["revision"]
                or job["state"] != "cancelled" or run["status"] != "cancelled"):
            raise XingshiInvalidRequest("xingshi.organizer.unknown_effects_requires_inspection")
        if run["task_kind"] != "daily_cognition_and_temporary_knowledge":
            return  # Other formal chains have only the original atomic finalize effects.
        commit = next((step for step in job["steps"] if step["operation"] == "xingshi.formal.commit"), None)
        if commit is None or commit["attempt"] == 0:
            return
        table = db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_formal_automatic_invocations'").fetchone()
        row = None if table is None else db.execute("SELECT record_json FROM mobile_formal_automatic_invocations WHERE workspace_id=? AND run_id=?",
            (self.scope.workspace_id, run["run_id"])).fetchone()
        record = json.loads(row[0]) if row else {}
        context, checkpoint = record.get("reflection_context") or {}, record.get("reflection_checkpoint") or {}
        application = checkpoint.get("application_receipt") or {}
        from core.beichen_hub.xingshi_graph.formal_analysis import XingshiReflectionTaskContext
        from xingshi_contracts import checked_hash
        try:
            XingshiReflectionTaskContext.model_validate(context)
            checked_hash(application.get("preview_receipt_sha256"))
            checked_hash(application.get("daily_commit_receipt_sha256"))
        except (ValueError, XingshiInvalidRequest):
            raise XingshiInvalidRequest("xingshi.organizer.unknown_effects_requires_inspection") from None
        if (record.get("job_id") != job["job_id"] or record.get("run_id") != run["run_id"]
                or application.get("state") not in {"skipped_not_due", "skipped_no_change", "deferred_notebook_contract",
                    "deferred_target_drift", "deferred_prepare_state_changed", "deferred_notebook_rejected", "applied"}
                or application.get("eligibility") != context.get("eligibility")
                or application.get("preview_receipt_sha256") != (context.get("preview") or {}).get("preview_receipt_sha256")
                or application.get("daily_commit_receipt_sha256") != (record.get("commit") or {}).get("output_sha256")):
            raise XingshiInvalidRequest("xingshi.organizer.unknown_effects_requires_inspection")
        if application["state"] == "applied":
            prepare, submit = checkpoint.get("prepare") or {}, checkpoint.get("submit") or {}
            if (prepare.get("formal_run_id") != run["run_id"] or application.get("execution_id") != prepare.get("execution_id")
                    or submit.get("execution_id") != prepare.get("execution_id")
                    or application.get("prepare_receipt_sha256") != prepare.get("receipt_sha256")
                    or application.get("submit_receipt_sha256") != submit.get("receipt_sha256")
                    or submit.get("receipt_sha256") != self.business._hash({key: value for key, value in submit.items() if key != "receipt_sha256"})
                    or submit.get("governance_request_id") is not None and
                        (checkpoint.get("governance_submission") or {}).get("governance_request_id") != submit["governance_request_id"]):
                raise XingshiInvalidRequest("xingshi.organizer.unknown_effects_requires_inspection")

    def failure_details(self, plan):
        with self.transaction(write=False) as db:
            row = db.execute("SELECT result_json,result_sha256 FROM mobile_organizer_receipts WHERE workspace_id=? AND plan_id=? ORDER BY rowid DESC LIMIT 1",
                (self.scope.workspace_id, plan["plan_id"])).fetchone()
            if row is None:
                return None
            result = json.loads(row["result_json"])
            if self.business._hash(result) != row["result_sha256"]:
                raise XingshiIntegrityError("xingshi.organizer.failure_receipt_conflict")
            return result

    def recovery_for_claim(self, plan):
        with self.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_organizer_recoveries WHERE plan_id=? AND workspace_id=? ORDER BY recovered_at_unix_ms DESC LIMIT 1",
                (plan["plan_id"], self.scope.workspace_id)).fetchone()
            return dict(row) if row else None

    def bind(self, plan, run_id):
        run = self.business.get_run(self.scope, run_id)
        if (run["workspace_id"], run["task_kind"], run["period_key"], run["trigger_kind"]) != (self.scope.workspace_id, plan["task_kind"], plan["period_key"], "scheduled") or run_id != scheduled_run_id(self.scope.workspace_id, plan["plan_id"], plan["lease_id"]):
            raise XingshiIntegrityError("xingshi.organizer.formal_binding_mismatch")
        with self.transaction() as db:
            current = db.execute("SELECT status,claimed_by,lease_id FROM mobile_organizer_plans WHERE plan_id=? AND workspace_id=?", (plan["plan_id"], self.scope.workspace_id)).fetchone()
            if tuple(current) != ("running", plan["claimed_by"], plan["lease_id"]):
                raise XingshiInvalidRequest("xingshi.organizer.claim_changed")
            existing = db.execute("SELECT workspace_id,run_id FROM mobile_organizer_plan_run_bindings WHERE plan_id=? AND claim_lease_id=?", (plan["plan_id"], plan["lease_id"])).fetchone()
            if existing is not None:
                if tuple(existing) != (self.scope.workspace_id, run_id):
                    raise XingshiIntegrityError("xingshi.organizer.binding_changed")
                return
            db.execute("INSERT INTO mobile_organizer_plan_run_bindings VALUES(?,?,?,?,?)", (plan["plan_id"], self.scope.workspace_id, plan["lease_id"], run_id, self.host.now()))

    def bound_run(self, plan):
        with self.transaction(write=False) as db:
            row = db.execute("SELECT run_id FROM mobile_organizer_plan_run_bindings WHERE plan_id=? AND workspace_id=? AND claim_lease_id=?", (plan["plan_id"], self.scope.workspace_id, plan["lease_id"])).fetchone()
            return row[0] if row else None

    def settle(self, plan, *, run_id=None, error_code=None, unknown_effects=False):
        status, now = "failed", self.host.now()
        if run_id is not None:
            run = self.business.get_run(self.scope, run_id)
            job = self.business.jobs.get(self.scope, run["job_id"])
            if self.bound_run(plan) != run_id or run["trigger_kind"] != "scheduled" or (run["task_kind"], run["period_key"]) != (plan["task_kind"], plan["period_key"]):
                raise XingshiIntegrityError("xingshi.organizer.settlement_binding_mismatch")
            if job is None:
                from mobile_formal_unqueued_cancel import verified_unqueued_cold_cancel
                if not verified_unqueued_cold_cancel(self.business, self.scope, run):
                    raise XingshiIntegrityError("mobile.restart.unqueued_claim_audit_missing")
            elif job["state"] not in _STOPPED:
                return False
            if run["status"] not in TERMINAL:
                return False
            receipt = self.business.get_run_receipt(self.scope, run_id)
            if run["status"] in SUCCESS:
                if job["state"] != "succeeded" or not receipt or receipt["status"] != run["status"] or self.business._hash(receipt["result"]) != receipt["result_sha256"]:
                    raise XingshiIntegrityError("xingshi.organizer.formal_receipt_mismatch")
                self.business.get_source_activation(self.scope, run_id)
                status, result = run["status"], receipt["result"]
            else:
                if receipt is not None:
                    raise XingshiIntegrityError("xingshi.organizer.failure_receipt_conflict")
                result = {"formal_run_id": run_id, "formal_status": run["status"], "error_code": run.get("error_code") or error_code or "xingshi.organizer.formal_failed", "unknown_effects": bool(unknown_effects)}
        else:
            if not error_code:
                raise XingshiInvalidRequest("xingshi.organizer.failure_evidence_required")
            result = {"formal_run_id": None, "error_code": error_code, "unknown_effects": bool(unknown_effects)}
        digest = self.business._hash(result)
        receipt_id = "xorgreceipt_" + sha_parts("xingshi.organizer.formal.receipt.v1", plan["plan_id"], plan["lease_id"], run_id or "unbound")
        with self.transaction() as db:
            current = db.execute("SELECT status,lease_id FROM mobile_organizer_plans WHERE workspace_id=? AND plan_id=?", (self.scope.workspace_id, plan["plan_id"])).fetchone()
            if current["status"] != "running" or current["lease_id"] != plan["lease_id"]:
                existing = db.execute("SELECT status,result_sha256,claim_lease_id FROM mobile_organizer_receipts WHERE receipt_id=?", (receipt_id,)).fetchone()
                if existing is not None and tuple(existing) == (status, digest, plan["lease_id"]):
                    return True
                raise XingshiInvalidRequest("xingshi.organizer.settlement_changed")
            db.execute("INSERT INTO mobile_organizer_receipts VALUES(?,?,?,?,?,?,?,?,?,?)", (receipt_id, plan["plan_id"], self.scope.workspace_id, plan["lease_id"], plan["task_kind"], plan["period_key"], status, json.dumps(result, ensure_ascii=False, separators=(",", ":")), digest, now))
            db.execute("UPDATE mobile_organizer_plans SET status=?,claimed_by=NULL,lease_id=NULL,lease_expires_at_unix_ms=NULL,error_code=?,updated_at_unix_ms=? WHERE plan_id=?",
                (status, None if status in SUCCESS else result["error_code"], now, plan["plan_id"]))
            if run_id is None and not unknown_effects:
                from mobile_xingshi_notice import _enqueue_organizer_admission_attention
                _enqueue_organizer_admission_attention(db, self.host, self, plan)
            if status in SUCCESS:
                db.execute("INSERT INTO mobile_organizer_period_progress VALUES(?,?,?,?,?,?,?)", (self.scope.workspace_id, plan["task_kind"], plan["period_key"], plan["cutoff_end_unix_ms"], status, receipt_id, now))
        if run_id is None and not unknown_effects and getattr(self.host, "_formal_notices", None) is not None:
            self.host._formal_notices.signal()
        return True


def abandon_cold_organizer_claims(host, business, *, startup):
    from mobile_cold_start import ABANDONED_REASON, require_cold_start_permit
    require_cold_start_permit(startup, host.scope, business.database)
    store = MobileOrganizerSqliteStore(host, business)
    count = 0
    for plan in store.plans(running=True):
        require_cold_start_permit(startup, host.scope, business.database)
        run_id = store.bound_run(plan)
        if run_id is None:
            expected = scheduled_run_id(host.scope.workspace_id, plan["plan_id"], plan["lease_id"])
            with store.transaction(write=False) as db:
                row = db.execute("SELECT run_id FROM formal_runs WHERE workspace_id=? AND run_id=?", (host.scope.workspace_id, expected)).fetchone()
            if row is not None:
                store.bind(plan, expected)
                run_id = expected
        if run_id is not None:
            if not store.settle(plan, run_id=run_id, error_code=ABANDONED_REASON, unknown_effects=True):
                raise XingshiIntegrityError("mobile.restart.organizer_run_remaining")
        else:
            store.settle(plan, error_code=ABANDONED_REASON, unknown_effects=True)
        count += 1
    require_cold_start_permit(startup, host.scope, business.database)
    return count


class MobileFormalAutomatic:
    def __init__(self, host, *, execution_admission, request_tick):
        if not callable(execution_admission) or not callable(request_tick):
            raise XingshiInvalidRequest("xingshi.organizer.native_port_required")
        self.host, self.store = host, MobileOrganizerSqliteStore(host)
        self._admission, self._request_tick = execution_admission, request_tick
        self._lock = threading.RLock()
        self._worker_id = "android-organizer-" + uuid.uuid4().hex
        self._claims, self._heartbeat_due = {}, {}
        self._closed, self._executing, self._active_jobs = False, False, 0
        self._candidate_active = False
        self._future_due, self._reason = None, "xingshi.organizer.disabled"
        if self.store.plans(running=True):
            raise XingshiAccessDenied("mobile.restart.organizer_cold_gate_required")

    def settings(self):
        return self.store.settings()

    def update_settings(self, *, enabled, chains, expected_revision):
        with self._lock:
            if self._closed:
                raise XingshiAccessDenied("xingshi.organizer.driver_stopped")
            value = self.store.update_settings(enabled=enabled, chains=chains, expected_revision=expected_revision)
        self._request_tick()
        return value

    def record_user_activity(self):
        """Call only after a first-party direct user interaction, never group traffic."""
        with self.store.transaction() as db:
            db.execute("INSERT INTO mobile_organizer_user_activity VALUES(?,?,?) ON CONFLICT(workspace_id) DO UPDATE SET actor_id=excluded.actor_id,occurred_at_unix_ms=max(occurred_at_unix_ms,excluded.occurred_at_unix_ms)", (self.host.scope.workspace_id, self.host.scope.person_id, self.host.now()))
        self._request_tick()

    def recover_failed_plan(self, **request):
        with self._lock:
            if self._closed:
                raise XingshiAccessDenied("xingshi.organizer.driver_stopped")
            plan = self.store.recover_failed_plan(**request)
        self._request_tick()
        return plan

    def recover_checkpoint(self, run_id, *, expected_job_revision, expected_checkpoint_revision):
        """Explicit same-process repair; its live native claim is still required."""
        with self._lock:
            plan = next((p for p in self.store.plans(running=True) if self.store.bound_run(p) == run_id), None)
            claim = None if plan is None else self._claims.get(plan["plan_id"])
            require_automatic_claim(claim, self.host, run_id=run_id)
            state = self.host.ensure_manual_coordinator().recover(run_id,
                expected_job_revision=expected_job_revision,
                expected_checkpoint_revision=expected_checkpoint_revision, automatic_claim=claim)
        self._request_tick()
        return state

    def _ready(self):
        value = self.host.manual_status()
        return value["reason_code"] if not value["ready"] else None

    def _busy(self):
        counts = self.host.app.runtime_state.run_repository.status_counts()
        return sum(count for status, count in counts.items() if getattr(status, "value", status) in {"queued", "running", "waiting_for_input", "waiting_for_confirmation"}) > 0

    def tick_once(self):
        with self._lock:
            if self._closed:
                raise XingshiAccessDenied("xingshi.organizer.driver_stopped")
            self._executing = True
            try:
                self._tick()
            finally:
                self._executing = False
                self._candidate_active = False
                self._refresh_activity()
            return self.status()

    def _tick(self):
        settings, now = self.settings(), self.host.now()
        self._future_due = self.store.generate(settings, now)
        running = self.store.plans(running=True)
        if running:
            plan = running[0]
            claim = self._claims.get(plan["plan_id"])
            if claim is None:
                raise XingshiAccessDenied("mobile.restart.organizer_cold_gate_required")
            return self._drive(plan, claim)
        if not settings["enabled"] or not any(settings["chains"].values()):
            self._reason = "xingshi.organizer.disabled"
            return self.status()
        candidate = self.store.next_candidate(settings, now)
        if candidate is None:
            self._reason = "xingshi.organizer.no_eligible_plan"
            return self.status()
        quiet = self.store.quiet_until(candidate)
        if now < quiet:
            self._future_due = min(self._future_due or quiet, quiet)
            self._reason = "xingshi.organizer.waiting_for_user_quiet"
            return self.status()
        reason = self._ready()
        if reason is not None:
            self._reason = reason
            return self.status()
        if self._busy():
            self._reason = "xingshi.organizer.runtime_busy"
            return self.status()
        self._candidate_active = True
        if self._admission() is not True:
            self._reason = "xingshi.organizer.foreground_admission_denied"
            return self.status()
        plan = self.store.claim(candidate, self._worker_id, now)
        claim = _AutomaticClaim(self, plan, _CLAIM_KEY)
        self._claims[plan["plan_id"]] = claim
        try:
            run = self.host.ensure_manual_coordinator().enqueue_automatic(claim)
            self.store.bind(plan, run["run_id"])
        except BaseException as error:
            from mobile_formal_coordinator import _code
            with self.store.transaction(write=False) as db:
                registered = db.execute("SELECT run_id FROM formal_runs WHERE workspace_id=? AND run_id=?", (self.host.scope.workspace_id, claim.expected_run_id)).fetchone()
            # A partially registered job is not retried or fabricated as failed.
            # The real cold gate will stop it after an explicit process restart.
            if registered is None:
                self.store.settle(plan, error_code=_code(error))
                self._claims.pop(plan["plan_id"], None)
            else:
                self.store.bind(plan, registered[0])
            self._reason = _code(error)
            return self.status()
        return self._drive(plan, claim)

    def _drive(self, plan, claim):
        run_id = self.store.bound_run(plan)
        if run_id is None:
            raise XingshiIntegrityError("xingshi.organizer.formal_binding_missing")
        coordinator = self.host.ensure_manual_coordinator()
        try:
            state = coordinator.status(run_id)
        except Exception as error:
            from mobile_formal_coordinator import _code
            self._heartbeat_due.pop(plan["plan_id"], None)
            self._reason = _code(error)
            return self.status()
        if state["job_state"] == "failed" and state["run_status"] in {"pending", "running"}:
            from mobile_xingshi_notice import _enqueue_formal_failure_notice
            with coordinator.business._transaction(self.host.scope, "automatic_terminal_failure") as db:
                coordinator.business._reconcile_terminal_job_failure(db, self.host.scope, run_id,
                    state["job_revision"], self.host.now())
                _enqueue_formal_failure_notice(db, self.host, coordinator.business, run_id)
            state = coordinator.status(run_id)
        if self.store.settle(plan, run_id=run_id):
            self._claims.pop(plan["plan_id"], None)
            self._heartbeat_due.pop(plan["plan_id"], None)
            self._reason = "xingshi.organizer.settled"
            self._request_tick()
            return self.status()
        if state["recovery_required"] or state["failure_code"]:
            record = coordinator._load(run_id)
            job = coordinator.jobs.get(coordinator.scope, record["job_id"])
            if state["recovery_action"] == "resume_local" and coordinator._known_ticket(record, job):
                state = coordinator.recover(run_id, expected_job_revision=state["job_revision"],
                    expected_checkpoint_revision=state["checkpoint_revision"], automatic_claim=claim)
            else:
                self._heartbeat_due.pop(plan["plan_id"], None)
                self._reason = state["failure_code"] or "xingshi.formal.manual_recovery_required"
                return self.status()
        retry_at = state.get("retry_at_unix_ms")
        if retry_at is not None and retry_at > self.host.now():
            self._heartbeat_due[plan["plan_id"]] = retry_at
            self._reason = "xingshi.organizer.waiting_for_step_retry"
            return self.status()
        # The bound job includes the local stages before its physical model Run.
        self._active_jobs = 1
        reason = self._ready()
        if reason is not None or self._admission() is not True:
            self._heartbeat_due.pop(plan["plan_id"], None)
            self._reason = reason or "xingshi.organizer.foreground_admission_denied"
            return self.status()
        try:
            state = coordinator.drive(run_id, automatic_claim=claim)
        except BaseException as error:
            from mobile_formal_coordinator import _code
            self._heartbeat_due.pop(plan["plan_id"], None)
            self._reason = _code(error)
            return self.status()
        self._heartbeat_due[plan["plan_id"]] = state.get("retry_at_unix_ms") or self.host.now() + JOB_HEARTBEAT_MS
        if self.store.settle(plan, run_id=run_id):
            self._claims.pop(plan["plan_id"], None)
            self._heartbeat_due.pop(plan["plan_id"], None)
            self._reason = "xingshi.organizer.settled"
            self._request_tick()
        else:
            if state["recovery_required"] or state["failure_code"]:
                self._heartbeat_due.pop(plan["plan_id"], None)
            self._reason = state["failure_code"] or "xingshi.organizer.waiting_for_model_receipt"
        return self.status()

    def next_due_at_millis(self):
        with self._lock:
            if self._closed:
                return None
            deadlines = [v for v in (self._future_due, *self._heartbeat_due.values()) if v is not None]
            return min(deadlines) if deadlines else None

    def active_count(self):
        if self._closed:
            return 0
        return int(self._candidate_active) + self._active_jobs

    def active_job_count(self):
        return 0 if self._closed else self._active_jobs

    def _refresh_activity(self):
        count = 0
        coordinator = self.host._formal_coordinator
        if not self._closed and coordinator is not None:
            for plan in self.store.plans(running=True):
                run_id = self.store.bound_run(plan)
                if run_id is None:
                    continue
                try:
                    state = coordinator.status(run_id)
                except Exception:
                    continue
                if state["beichen_run_id"]:
                    record = self.host.app.runtime_state.run_repository.get(state["beichen_run_id"])
                    count += int(record.state.status.value in {"queued", "running"})
                elif not state["recovery_required"] and not state["failure_code"]:
                    count += int(state["job_state"] in {"queued", "running"})
        self._active_jobs = count

    def status(self):
        with self._lock:
            return self._status()

    def _status(self):
        settings = self.settings()
        with self.store.transaction(write=False) as db:
            progress = [dict(row) for row in db.execute("SELECT * FROM mobile_organizer_period_progress WHERE workspace_id=? ORDER BY task_kind,cutoff_end_unix_ms", (self.host.scope.workspace_id,))]
        plans = self.store.plans()
        return {"schema_version": 1, "enabled": settings["enabled"], "chains": settings["chains"], "revision": settings["revision"], "timezone_name": settings["timezone_name"], "driver_bound": not self._closed, "reason_code": self._reason, "next_due_at_millis": self.next_due_at_millis(), "active_count": self.active_count(), "running_plans": [p for p in plans if p["status"] == "running"], "pending_plan_count": sum(p["status"] == "pending" for p in plans), "failed_plans": [p for p in plans if p["status"] in {"failed", "blocked"}], "progress": progress, "deferred_kinds": ["monthly_backup"]}

    def stop(self):
        with self._lock:
            self._closed = True
            self._candidate_active = False
            self._active_jobs = 0
            self._heartbeat_due.clear()
            self._future_due = None
