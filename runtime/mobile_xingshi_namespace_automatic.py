"""One original organizer driver over verified, source-local DATA views."""
from __future__ import annotations

from xingshi_business_contracts import MODEL_KINDS, SUCCESS, period_window, sha_parts
from xingshi_contracts import XingshiAccessDenied, XingshiIntegrityError
from mobile_formal_automatic import (
    MobileFormalAutomatic, MobileOrganizerSqliteStore, PLAN_BATCH_LIMIT, PRIORITIES,
    ORGANIZER_KINDS, _AutomaticClaim, _CLAIM_KEY,
)


def namespace_definition_due_at_millis(host):
    current = MobileOrganizerSqliteStore(host.cognition_view())
    settings, now = current.settings(), host.now()
    if not settings["enabled"] or not any(settings["chains"].values()):
        return None
    deadlines = []
    for scope in host.cognition_scopes:
        store = MobileOrganizerSqliteStore(host.cognition_view(scope))
        local = {**store.settings(), "enabled": settings["enabled"], "chains": settings["chains"]}
        plans = store.plans()
        if any(plan["status"] == "running" for plan in plans):
            raise XingshiAccessDenied("mobile.restart.organizer_cold_gate_required")
        for kind, enabled in settings["chains"].items():
            if enabled:
                after = max((plan["cutoff_end_unix_ms"] for plan in plans if plan["task_kind"] == kind), default=0)
                value = next(store.calendar_plans(kind, local, now, after_cutoff=after), None)
                if value is not None:
                    deadlines.append(max(now, store.quiet_until(value), current.quiet_until(value)))
        candidate = store.next_candidate(local, now)
        if candidate is not None:
            deadlines.append(max(now, store.quiet_until(candidate), current.quiet_until(candidate)))
    return min(deadlines) if deadlines else None


class NamespaceOrganizerStore(MobileOrganizerSqliteStore):
    def __init__(self, host):
        super().__init__(host)
        self._scan_after = {}
        self._verified_history_heads = set()

    def source_probe(self, plan, run_id):
        settings = self.settings()
        start, end = period_window(plan["task_kind"], plan["period_key"], settings["timezone_name"])
        run = {"run_id": run_id, "workspace_id": self.scope.workspace_id,
            "task_kind": plan["task_kind"], "period_key": plan["period_key"],
            "timezone_name": settings["timezone_name"], "window_start_unix_ms": start,
            "window_end_exclusive_unix_ms": end, "source_selection": None}
        with self.business._transaction(self.scope, "read", write=False) as db:
            row = db.execute("SELECT head_run_id FROM formal_period_heads WHERE workspace_id=? AND task_kind=? AND period_key=?",
                (self.scope.workspace_id, plan["task_kind"], plan["period_key"])).fetchone()
            head = self.business._run(db, self.scope, row[0]) if row else None
            historic = bool(head and db.execute("SELECT 1 FROM mobile_xingshi_restored_ids WHERE kind='run' AND record_id=?",
                                                (head["run_id"],)).fetchone())
            memory = self.business._memory_bundle(db, self.scope, run, self.host.now())
            source = (self.business._host_bundle(db, self.scope, run, memory)
                      if plan["task_kind"] in ("monthly_journal", "yearly_journal") else memory)
        if historic and head["status"] in SUCCESS and head["run_id"] not in self._verified_history_heads:
            receipt = self.business.get_run_receipt(self.scope, head["run_id"])
            if not receipt or receipt["status"] != head["status"]:
                raise XingshiIntegrityError("xingshi.organizer.formal_receipt_mismatch")
            self.business.get_source_activation(self.scope, head["run_id"])
            self._verified_history_heads.add(head["run_id"])
        return head, historic, memory, source

    def generate(self, settings, now, *, maximum=PLAN_BATCH_LIMIT):
        future, values = [], []
        with self.transaction(write=False) as db:
            for kind in MODEL_KINDS:
                if not settings["enabled"] or not settings["chains"][kind]:
                    continue
                after = db.execute("SELECT max(cutoff_end_unix_ms) FROM mobile_organizer_plans WHERE workspace_id=? AND task_kind=?",
                    (self.scope.workspace_id, kind)).fetchone()[0] or 0
                after = max(after, self._scan_after.get(kind, 0))
                for value in self.calendar_plans(kind, settings, now, after_cutoff=after, db=db):
                    if value["due_at_unix_ms"] > now:
                        future.append(value["due_at_unix_ms"])
                        break
                    values.append(value)
        values.sort(key=lambda item: (item["cutoff_end_unix_ms"], PRIORITIES[item["task_kind"]],
                                      item["due_at_unix_ms"], item["period_key"]))
        for value in values[:maximum]:
            kind = value["task_kind"]
            probe_id = "namespace_probe_" + sha_parts(self.scope.workspace_id, kind, value["period_key"])
            head, historic, memory, _ = self.source_probe(value, probe_id)
            # This is a read of an immutable, verified successful lineage, not a
            # fabricated organizer receipt or a replay of its old execution.
            consumed_history = (historic and head["status"] in SUCCESS
                and kind not in {"monthly_journal", "yearly_journal"}
                and not memory["organizer_input_manifest"]["members"])
            if not consumed_history:
                plan_id = "xorg_" + sha_parts("xingshi.organizer.plan.v1", self.scope.workspace_id,
                                             ORGANIZER_KINDS[kind], value["period_key"])
                with self.transaction() as db:
                    db.execute("INSERT OR IGNORE INTO mobile_organizer_plans VALUES(?,?,?,?,?,?,?,'pending',NULL,NULL,NULL,NULL,?,?)",
                        (plan_id, self.scope.workspace_id, kind, value["period_key"], value["cutoff_end_unix_ms"],
                         value["due_at_unix_ms"], PRIORITIES[kind], now, now))
            self._scan_after[kind] = value["cutoff_end_unix_ms"]
        if len(values) > maximum:
            future.append(now + 1000)
        return (min(future) if future else None), min(len(values), maximum)


class MobileNamespaceFormalAutomatic(MobileFormalAutomatic):
    def __init__(self, host, *, execution_admission, request_tick):
        host.namespace_registry.require_active()
        self.root_host = host
        super().__init__(host.cognition_view(), execution_admission=execution_admission, request_tick=request_tick)
        self._settings_store = self.store
        self._stores = {}
        self._select(self.root_host.cognition_scope)

    def _store(self, scope):
        self.root_host.namespace_registry.require_active()
        if scope not in self._stores:
            view = self.root_host.cognition_view(scope)
            store = NamespaceOrganizerStore(view)
            if store.plans(running=True):
                raise XingshiAccessDenied("mobile.restart.organizer_cold_gate_required")
            self._stores[scope] = store
            view._formal_automatic = self
        return self._stores[scope]

    def _select(self, scope):
        self.store = self._store(scope)
        self.host = self.store.host

    def settings(self):
        return self._settings_store.settings()

    def update_settings(self, **request):
        with self._lock:
            if self._closed:
                raise XingshiAccessDenied("xingshi.organizer.driver_stopped")
            value = self._settings_store.update_settings(**request)
        self._request_tick()
        return value

    def record_user_activity(self):
        scope = self.root_host.cognition_scope
        with self._settings_store.transaction() as db:
            db.execute("INSERT INTO mobile_organizer_user_activity VALUES(?,?,?) ON CONFLICT(workspace_id) DO UPDATE SET actor_id=excluded.actor_id,occurred_at_unix_ms=max(occurred_at_unix_ms,excluded.occurred_at_unix_ms)",
                (scope.workspace_id, scope.person_id, self.root_host.now()))
        self._request_tick()

    def _source_settings(self, store, settings):
        return {**store.settings(), "enabled": settings["enabled"], "chains": settings["chains"]}

    def _tick(self):
        self.root_host.namespace_registry.require_active()
        if self._claims:
            running = self.store.plans(running=True)
            if len(running) != 1 or running[0]["plan_id"] not in self._claims:
                raise XingshiAccessDenied("mobile.restart.organizer_cold_gate_required")
            return self._drive(running[0], self._claims[running[0]["plan_id"]])
        settings, now = self.settings(), self.root_host.now()
        if not settings["enabled"] or not any(settings["chains"].values()):
            self._reason = "xingshi.organizer.disabled"
            return self.status()
        deadlines, candidates, remaining = [], [], PLAN_BATCH_LIMIT
        for index, scope in enumerate(self.root_host.cognition_scopes):
            store = self._store(scope)
            local = self._source_settings(store, settings)
            future, used = store.generate(local, now, maximum=remaining)
            remaining -= used
            if future is not None:
                deadlines.append(future)
            candidate = store.next_candidate(local, now)
            if candidate is not None:
                candidates.append((candidate["priority"], candidate["cutoff_end_unix_ms"],
                    candidate["due_at_unix_ms"], index, candidate["plan_id"], scope, candidate))
        self._future_due = min(deadlines) if deadlines else None
        if not candidates:
            self._reason = "xingshi.organizer.no_eligible_plan"
            return self.status()
        _, _, _, _, _, scope, candidate = min(candidates, key=lambda value: value[:5])
        self._select(scope)
        quiet = max(self.store.quiet_until(candidate), self._settings_store.quiet_until(candidate))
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
            head, historic, _, source = self.store.source_probe(plan, claim.expected_run_id)
            claim.source_fingerprint_sha256 = source["source_fingerprint_sha256"]
            if historic and claim.supersedes_run_id is None:
                if head["status"] == "cancelled":
                    claim.supersedes_run_id, claim.supersession_kind = head["run_id"], "cancelled_rerun"
                elif head["status"] in {"failed", "blocked"}:
                    claim.supersedes_run_id, claim.supersession_kind = head["run_id"], "manual_rerun"
            run = self.host.ensure_manual_coordinator().enqueue_automatic(claim)
            self.store.bind(plan, run["run_id"])
        except BaseException as error:
            from mobile_formal_coordinator import _code
            with self.store.transaction(write=False) as db:
                registered = db.execute("SELECT run_id FROM formal_runs WHERE workspace_id=? AND run_id=?",
                    (self.host.scope.workspace_id, claim.expected_run_id)).fetchone()
            if registered is None:
                self.store.settle(plan, error_code=_code(error))
                self._claims.pop(plan["plan_id"], None)
            else:
                self.store.bind(plan, registered[0])
            self._reason = _code(error)
            return self.status()
        return self._drive(plan, claim)

    def recover_failed_plan(self, **request):
        with self._lock:
            if self._claims:
                raise XingshiAccessDenied("xingshi.organizer.busy")
            found = []
            for scope in self.root_host.cognition_scopes:
                store = self._store(scope)
                if any(plan["plan_id"] == request.get("plan_id") for plan in store.plans()):
                    found.append(scope)
            if len(found) != 1:
                raise XingshiAccessDenied("mobile.xingshi_restore.plan_scope_not_owned")
            self._select(found[0])
            return super().recover_failed_plan(**request)

    def _status(self):
        settings = self.settings()
        plans, progress = [], []
        for scope in self.root_host.cognition_scopes:
            store = self._store(scope)
            plans.extend({**plan, "source_workspace_id": scope.workspace_id} for plan in store.plans())
            with store.transaction(write=False) as db:
                progress.extend(dict(row) for row in db.execute("SELECT * FROM mobile_organizer_period_progress WHERE workspace_id=? ORDER BY task_kind,cutoff_end_unix_ms",
                    (scope.workspace_id,)))
        return {"schema_version": 1, "enabled": settings["enabled"], "chains": settings["chains"],
            "revision": settings["revision"], "timezone_name": settings["timezone_name"],
            "driver_bound": not self._closed, "reason_code": self._reason,
            "next_due_at_millis": self.next_due_at_millis(), "active_count": self.active_count(),
            "running_plans": [plan for plan in plans if plan["status"] == "running"],
            "pending_plan_count": sum(plan["status"] == "pending" for plan in plans),
            "failed_plans": [plan for plan in plans if plan["status"] in {"failed", "blocked"}],
            "progress": progress, "deferred_kinds": ["monthly_backup"]}
