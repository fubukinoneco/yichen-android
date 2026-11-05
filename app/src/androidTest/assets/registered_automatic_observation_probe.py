"""Test APK only: original settings CAS and passive natural-plan evidence.

The caller waits for the native quiet/alarm signal and calls observe afterwards.
No claim, enqueue, advancement, model submission or ACK occurs here. The explicit
failed-plan mode uses only the original recovery CAS; it never adopts old work.
restore is also the caller's finally hook; it never retries a failed CAS.
"""
from copy import deepcopy
import json
import re

from mobile_formal_automatic import calendar_plans, scheduled_run_id, QUIET_WINDOW_MS
from mobile_cold_start import ABANDONED_REASON
from core.beichen_hub.state_store.config import RuntimeStateConfigStore
from xingshi_business_contracts import MODEL_KINDS, SUCCESS


_FAILED_GENERATION = {
    "plan_id": "xorg_457f923dab893fd0d0ce96e408b4755f0fbbaa24c16aa3f2b6682eecbd55fda3",
    "claim_lease_id": "xorglease_6ad041ad8056fea3997ae189a5ed5c2ca501f578280a47b68ccdcf0e6ccd5c06",
    "run_id": "scheduled_run_8d9437ae58765bfc8b26a271d59d1d1c",
    "job_id": "scheduled_job_8d9437ae58765bfc8b26a271d59d1d1c",
    "task_kind": "daily_event", "period_key": "2026-10-02",
}


class AutomaticObservationError(RuntimeError):
    def __init__(self, suffix):
        self.code = "automatic_observation." + suffix
        super().__init__(self.code)


def _check(value, code):
    if not value:
        raise AutomaticObservationError(code)


class RegisteredAutomaticObservationProbe:
    def __init__(self, bridge, registered, session, *, mode="first_natural"):
        _check(isinstance(mode, str) and mode in {"first_natural", "failed_plan_new_generation"},
               "invalid_observation_mode")
        self.observation_mode = mode
        self.bridge, self.registered, self.session = bridge, registered, session
        self.host = registered["_scope"](bridge)
        self.owner = bridge._require_owner()
        state = registered["_state"]
        self.guard = state["guard"]
        _check(session in state["sessions"] and self.guard is not None
               and self.owner.formal_host is self.host, "original_owner_required")
        self.driver, self.business = self.host._formal_automatic, self.host._business_store
        _check(self.driver is None or self.driver.store.business is self.business, "original_business_required")
        self.catalog = self.owner.channel_catalog
        _check(self.catalog is not None and self.catalog is bridge._channel_catalog,
               "original_catalog_required")
        self.catalog_before = self.catalog.snapshot()
        self.original, self.earliest, self.baseline_claims = None, None, set()
        self.claims, self.failure = {}, None
        self.restore_required, self.restore_attempted, self.settings_restored = False, False, False
        self.enable_requested, self.restore_failure = False, None
        self.recovery, self.history = None, None

    def _current(self):
        _check(self.registered["_scope"](self.bridge) is self.host
               and self.bridge._require_owner() is self.owner
               and self.owner.formal_host is self.host
               and self.registered["_state"]["guard"] is self.guard
               and self.host._formal_automatic is self.driver
               and self.host._business_store is self.business
               and self.session in self.registered["_state"]["sessions"]
               and self.owner.channel_catalog is self.catalog
               and self.bridge._channel_catalog is self.catalog
               and self.catalog.snapshot() == self.catalog_before, "scope_or_owner_changed")
        self.registered["_workbench_fixture_state"](self.bridge, self.host)

    def _call(self, operation, payload):
        value = json.loads(self.bridge.component_invoke("formal_memory", operation,
            json.dumps(payload, separators=(",", ":"))))
        _check(isinstance(value, dict), "invalid_native_result")
        if "_host_error" in value:
            code = value["_host_error"].get("code", "")
            error = AutomaticObservationError("original_api_rejected")
            if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", code):
                error.code = code
            raise error
        return value

    def _rows(self):
        with self.driver.store.transaction(write=False) as db:
            scope = (self.host.scope.workspace_id,)
            plans = {row["plan_id"]: dict(row) for row in db.execute(
                "SELECT plan_id,task_kind,period_key,cutoff_end_unix_ms,due_at_unix_ms,status,lease_id,"
                "error_code,updated_at_unix_ms,claimed_by,lease_expires_at_unix_ms "
                "FROM mobile_organizer_plans WHERE workspace_id=?", scope)}
            bindings = {(row["plan_id"], row["claim_lease_id"]): row["run_id"] for row in db.execute(
                "SELECT plan_id,claim_lease_id,run_id FROM mobile_organizer_plan_run_bindings WHERE workspace_id=?", scope)}
            receipts = {(row["plan_id"], row["claim_lease_id"]): dict(row) for row in db.execute(
                "SELECT plan_id,claim_lease_id,receipt_id,status,result_sha256 "
                "FROM mobile_organizer_receipts WHERE workspace_id=?", scope)}
        claimed = set(bindings) | set(receipts) | {
            (p["plan_id"], p["lease_id"]) for p in plans.values() if p["lease_id"] is not None}
        return plans, bindings, receipts, claimed

    def _recover_known_failed_plan(self, status, head, plans, bindings, receipts):
        target = _FAILED_GENERATION
        _check((self.earliest["task_kind"], self.earliest["period_key"]) ==
               (target["task_kind"], target["period_key"]), "recovery_period_changed")
        plan = plans.get(target["plan_id"])
        pair = (target["plan_id"], target["claim_lease_id"])
        _check(plan is not None and plan["status"] == "failed" and plan["error_code"] == ABANDONED_REASON
               and (plan["task_kind"], plan["period_key"], plan["cutoff_end_unix_ms"], plan["due_at_unix_ms"]) ==
               (target["task_kind"], target["period_key"], self.earliest["cutoff_end_unix_ms"], self.earliest["due_at_unix_ms"])
               and all(plan[key] is None for key in ("claimed_by", "lease_id", "lease_expires_at_unix_ms"))
               and bindings.get(pair) == target["run_id"] and pair in receipts
               and receipts[pair]["status"] == "failed", "recovery_plan_changed")
        run = self.business.get_run(self.host.scope, target["run_id"])
        job = self.business.jobs.get(self.host.scope, target["job_id"])
        _check(head["head"] is not None
               and head["head"]["run_id"] in {target["run_id"], run.get("supersedes_run_id")}
               and head["formal_completion_confirmed"] is False
               and (run["workspace_id"], run["task_kind"], run["period_key"], run["trigger_kind"], run["job_id"]) ==
               (self.host.scope.workspace_id, target["task_kind"], target["period_key"], "scheduled", target["job_id"])
               and run["status"] == "cancelled" and run["error_code"] == ABANDONED_REASON
               and job is not None and job["state"] == "cancelled", "recovery_head_changed")
        # A cold-cancelled descendant need not be the published period head.
        semantic_run = self.business.get_run(self.host.scope, head["head"]["run_id"])
        semantic_job = self.business.jobs.get(self.host.scope, semantic_run["job_id"])
        _check((semantic_run["workspace_id"], semantic_run["task_kind"], semantic_run["period_key"]) ==
               (self.host.scope.workspace_id, target["task_kind"], target["period_key"])
               and semantic_run["status"] == "cancelled"
               and semantic_job is not None and semantic_job["state"] == "cancelled"
               and semantic_run["run_id"] in bindings.values()
               and semantic_run["generation"] <= run["generation"], "recovery_head_changed")
        _check(not status["running_plans"] and status["active_count"] == 0
               and self.host.formal_execution_active_count() == 0
               and self.owner.status()["state"] == "running", "recovery_work_not_quiescent")
        demand = self.owner.call_queue.physical_demand()
        _check(demand["physical_call_count"] == demand["waiting_call_count"] == 0,
               "recovery_work_not_quiescent")
        # Reuse the original cold-discard proof, not a blanket ACK/unknown filter.
        runtime_db = RuntimeStateConfigStore.database_path(self.owner.app.runtime_state.config)
        with self.registered["_readonly"](runtime_db) as db:
            inventory = self.registered["_runtime_preflight_inventory"](
                self.bridge, self.host, self.host.database.path.parent, db)
        failure = self.driver.store.failure_details(plan)
        _check(failure is not None and failure.get("formal_run_id") == target["run_id"]
               and failure.get("formal_status") == "cancelled" and failure.get("unknown_effects") is True,
               "recovery_failure_receipt_changed")
        self.history = {"bindings": deepcopy(bindings), "receipts": deepcopy(receipts), "run": run, "job": job,
            "semantic_head_run": semantic_run, "semantic_head_job": semantic_job}
        self.recovery = {**target, "previous_generation": run["generation"],
            "semantic_head_run_id": semantic_run["run_id"], "semantic_head_job_id": semantic_job["job_id"],
            "semantic_head_generation": semantic_run["generation"],
            "historical_unknown_effects": True, "recovery_requested": True, "recovery_confirmed": False,
            "prior_runtime_inventory": inventory}
        pending = self.driver.recover_failed_plan(plan_id=target["plan_id"],
            expected_error_code=plan["error_code"], expected_updated_at_unix_ms=plan["updated_at_unix_ms"])
        _check(pending["status"] == "pending" and pending["error_code"] is None
               and all(pending[key] == plan[key] for key in
                   ("plan_id", "task_kind", "period_key", "cutoff_end_unix_ms", "due_at_unix_ms")),
               "recovery_result_changed")
        recovery = self.driver.store.recovery_for_claim(pending)
        _check(recovery is not None and recovery["prior_run_id"] == target["run_id"]
               and recovery["supersedes_run_id"] == semantic_run["run_id"]
               and recovery["supersession_kind"] == "cancelled_rerun", "recovery_binding_changed")
        self.recovery.update(supersedes_run_id=recovery["supersedes_run_id"],
            supersession_kind=recovery["supersession_kind"])
        _, current_bindings, current_receipts, _ = self._rows()
        self._history_unchanged(current_bindings, current_receipts)
        self.recovery["recovery_confirmed"] = True

    def _history_unchanged(self, bindings, receipts):
        if self.history is None:
            return
        _check(all(bindings.get(pair) == run_id for pair, run_id in self.history["bindings"].items())
               and all(receipts.get(pair) == receipt for pair, receipt in self.history["receipts"].items())
               and self.business.get_run(self.host.scope, _FAILED_GENERATION["run_id"]) == self.history["run"]
               and self.business.jobs.get(self.host.scope, _FAILED_GENERATION["job_id"]) == self.history["job"]
               and self.business.get_run(self.host.scope, self.recovery["semantic_head_run_id"]) == self.history["semantic_head_run"]
               and self.business.jobs.get(self.host.scope, self.recovery["semantic_head_job_id"]) == self.history["semantic_head_job"],
               "historical_generation_changed")

    def _failed(self, error):
        code = getattr(error, "code", "")
        self.failure = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", code) else "automatic_observation.failed"
        restoration = self.restore()
        return {"status": "failed", "validated": False, "failure_code": self.failure,
            "observation_mode": self.observation_mode, "first_natural_automatic_validated": False,
            "failed_plan_new_generation_validated": False,
            **({"failed_plan_recovery": dict(self.recovery)} if self.recovery is not None else {}), **restoration}

    def begin(self):
        _check(self.original is None, "already_started")
        try:
            self._current()
            if self.driver is None or self.business is None:
                return {"status": "not_validated", "reason_code": "automatic_observation.baseline_not_disabled_and_bound",
                    "observation_mode": self.observation_mode, "restore_required": False}
            status = self._call("automatic.status", {})
            if status["enabled"] is not False or status["driver_bound"] is not True:
                return {"status": "not_validated", "reason_code": "automatic_observation.baseline_not_disabled_and_bound",
                    "observation_mode": self.observation_mode, "restore_required": False}
            self.original = deepcopy(self.driver.store.settings())
            _check(status["revision"] == self.original["revision"]
                   and status["chains"] == self.original["chains"] and self.original["enabled"] is False,
                   "baseline_changed")
            self.earliest = next(calendar_plans("daily_event", self.original["created_at_unix_ms"],
                self.host.now(), self.original["timezone_name"]))
            head = self.business.get_period_head(self.host.scope, "daily_event", self.earliest["period_key"])
            permitted = head["head"] is None
            if head["head"] is not None and self.observation_mode == "first_natural":
                run = self.business.get_run(self.host.scope, head["head"]["run_id"])
                permitted = run["status"] in SUCCESS and run["trigger_kind"] == "manual" and head["formal_completion_confirmed"] is True
            plans, bindings, receipts, self.baseline_claims = self._rows()
            if (self.earliest["due_at_unix_ms"] > self.host.now()
                    or self.observation_mode == "first_natural" and (not permitted or self.baseline_claims
                        or any(p["status"] in {"failed", "blocked"} for p in plans.values()))):
                return {"status": "not_validated", "reason_code": "automatic_observation.earliest_natural_period_unavailable",
                    "observation_mode": self.observation_mode, "restore_required": False}
            if self.observation_mode == "failed_plan_new_generation":
                self._recover_known_failed_plan(status, head, plans, bindings, receipts)
            quiet_until = self.driver.store.quiet_until(self.earliest)
            # Set before the public call: an exception may follow a committed CAS.
            self.restore_required = True
            self.enable_requested = True
            result = self._call("automatic.settings.update", {"enabled": True,
                "chains": {kind: kind == "daily_event" for kind in MODEL_KINDS},
                "expected_revision": self.original["revision"]})
            _check(result["enabled"] is True and result["chains"] == {kind: kind == "daily_event" for kind in MODEL_KINDS}
                   and result["revision"] == self.original["revision"] + 1, "enable_result_changed")
            return {"status": "waiting", "validated": False, "earliest_period_key": self.earliest["period_key"],
                "observation_mode": self.observation_mode,
                **({"failed_plan_recovery": dict(self.recovery)} if self.recovery is not None else {}),
                "quiet_window_ms": QUIET_WINDOW_MS, "quiet_until_unix_ms": quiet_until,
                "restore_required": True, "observer_model_submissions": 0}
        except Exception as error:
            return self._failed(error)

    def restore(self):
        if not self.restore_required or self.restore_attempted:
            return {"settings_restored": self.settings_restored, "restore_required": self.restore_required,
                "restore_attempted": self.restore_attempted,
                **({"restore_outcome": "known" if self.settings_restored else "unknown"} if self.restore_attempted else {}),
                **({"restore_failure_code": self.restore_failure} if self.restore_failure else {})}
        self.restore_attempted = True
        try:
            self._current()
            current = self._call("automatic.status", {})
            if current["enabled"] == self.original["enabled"] and current["chains"] == self.original["chains"]:
                self.settings_restored = True
            else:
                _check(current["enabled"] is True
                       and current["chains"] == {kind: kind == "daily_event" for kind in MODEL_KINDS},
                       "settings_changed_by_other_owner")
                result = self._call("automatic.settings.update", {"enabled": self.original["enabled"],
                    "chains": self.original["chains"], "expected_revision": current["revision"]})
                self.settings_restored = (result["enabled"] == self.original["enabled"]
                    and result["chains"] == self.original["chains"] and result["revision"] == current["revision"] + 1)
                if not self.settings_restored:
                    self.restore_failure = "automatic_observation.restore_result_changed"
        except Exception as error:
            self.settings_restored = False
            code = getattr(error, "code", "")
            self.restore_failure = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", code) else "automatic_observation.restore_failed"
        self.restore_required = not self.settings_restored
        return {"settings_restored": self.settings_restored, "restore_required": self.restore_required,
            "restore_attempted": True, "restore_outcome": "known" if self.settings_restored else "unknown",
            **({"restore_failure_code": self.restore_failure} if self.restore_failure else {})}

    def _project(self, pair, plan, run_id, organizer_receipt):
        value = {"plan_id": pair[0], "claim_lease_id": pair[1], "task_kind": plan["task_kind"],
            "period_key": plan["period_key"], "plan_status": plan["status"],
            "cutoff_end_unix_ms": plan["cutoff_end_unix_ms"], "run_id": run_id, "settled": False}
        _check(plan["task_kind"] == "daily_event", "unexpected_automatic_chain")
        if self.observation_mode == "failed_plan_new_generation":
            _check(pair[0] == _FAILED_GENERATION["plan_id"] and pair[1] != _FAILED_GENERATION["claim_lease_id"]
                   and plan["period_key"] == _FAILED_GENERATION["period_key"], "new_generation_claim_changed")
        if run_id is None:
            value["failed"] = plan["status"] in {"failed", "blocked"}
            return value
        run = self.business.get_run(self.host.scope, run_id)
        _check(run_id == scheduled_run_id(self.host.scope.workspace_id, pair[0], pair[1])
               and (run["workspace_id"], run["task_kind"], run["period_key"], run["trigger_kind"]) ==
               (self.host.scope.workspace_id, "daily_event", plan["period_key"], "scheduled"), "plan_run_binding_changed")
        value.update(run_status=run["status"], trigger_kind="scheduled")
        if self.observation_mode == "failed_plan_new_generation":
            _check(run_id != _FAILED_GENERATION["run_id"] and run["job_id"] != _FAILED_GENERATION["job_id"]
                   and run["generation"] == self.recovery["previous_generation"] + 1
                   and run["supersedes_run_id"] == self.recovery["supersedes_run_id"]
                   and run["supersession_kind"] == self.recovery["supersession_kind"], "new_generation_binding_changed")
            value.update(job_id=run["job_id"], generation=run["generation"],
                supersedes_run_id=run["supersedes_run_id"], supersession_kind=run["supersession_kind"])
        if organizer_receipt is None or run["status"] not in SUCCESS:
            value["failed"] = plan["status"] in {"failed", "blocked"} or run["status"] in {"failed", "blocked", "cancelled"}
            return value
        receipt = self.business.get_run_receipt(self.host.scope, run_id)
        _check(receipt is not None and organizer_receipt["status"] == plan["status"] == run["status"] == receipt["status"]
               and organizer_receipt["result_sha256"] == receipt["result_sha256"], "organizer_receipt_changed")
        source = self.business.get_source_binding(self.host.scope, run_id)
        activation = self.business.get_source_activation(self.host.scope, run_id)
        commits = self.business.get_commit_receipts(self.host.scope, run_id)
        coordinator = self.host._formal_coordinator
        _check(coordinator is not None, "original_coordinator_missing")
        state = coordinator.status(run_id)
        with self.driver.store.transaction(write=False) as db:
            consumed = db.execute("SELECT count(*) FROM formal_run_input_consumptions WHERE workspace_id=? AND run_id=? AND period_kind=? AND disposition='consumed'",
                (self.host.scope.workspace_id, run_id, "daily_event")).fetchone()[0]
            progress = db.execute("SELECT receipt_id FROM mobile_organizer_period_progress WHERE workspace_id=? AND task_kind=? AND period_key=?",
                (self.host.scope.workspace_id, "daily_event", plan["period_key"])).fetchone()
        _check(activation is not None and progress is not None and progress[0] == organizer_receipt["receipt_id"], "activation_or_progress_missing")
        manifest = source["receipt"]["bundle"].get("organizer_input_manifest")
        _check(manifest is not None and consumed == len(manifest["members"]), "source_consumption_changed")
        acked = state["dispatch_state"] == "terminal_acked" and not state["recovery_required"] and state["failure_code"] is None
        value.update(formal_receipt_id=receipt["receipt_id"], organizer_receipt_id=organizer_receipt["receipt_id"],
            source_bound=True, source_activation_verified=True, consumption_count=consumed, commit_receipt_count=len(commits),
            original_terminal_ack=acked, settled=acked and state["job_state"] == "succeeded")
        return value

    def observe(self):
        _check(self.enable_requested and self.original is not None and self.earliest is not None, "not_started")
        try:
            self._current()
            plans, bindings, receipts, claimed = self._rows()
            for pair in claimed - self.baseline_claims:
                self.claims[pair] = plans[pair[0]]
            # Stop new admission before receipt/hash checks; already claimed work continues.
            if self.claims and self.restore_required:
                self.restore()
            if self.observation_mode == "failed_plan_new_generation":
                _check(self.baseline_claims <= claimed, "historical_generation_changed")
                self._history_unchanged(bindings, receipts)
            projected = [self._project(pair, plans.get(pair[0], plan), bindings.get(pair), receipts.get(pair))
                         for pair, plan in sorted(self.claims.items())]
            earliest_observed = any(p["period_key"] == self.earliest["period_key"] for p in projected)
            complete = bool(projected) and earliest_observed and self.settings_restored and all(p["settled"] for p in projected)
            return {"status": "completed" if complete else "failed" if self.restore_failure or any(p.get("failed") for p in projected) else "waiting",
                "validated": complete, "observation_mode": self.observation_mode,
                "first_natural_automatic_validated": complete and self.observation_mode == "first_natural",
                "failed_plan_new_generation_validated": complete and self.observation_mode == "failed_plan_new_generation",
                **({"failed_plan_recovery": dict(self.recovery)} if self.recovery is not None else {}),
                "observed_claim_count": len(projected), "automatic_observation": projected,
                "settings_restored": self.settings_restored, "restore_required": self.restore_required,
                "observer_model_submissions": 0,
                **({"restore_failure_code": self.restore_failure} if self.restore_failure else {})}
        except Exception as error:
            return self._failed(error)


def create_registered_automatic_observation_probe(bridge, registered, session, *, mode="first_natural"):
    return RegisteredAutomaticObservationProbe(bridge, registered, session, mode=mode)
