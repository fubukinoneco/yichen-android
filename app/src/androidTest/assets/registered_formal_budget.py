"""Opt-in six-batch test budget on one original, fail-closed HTTP transport.

No owner/catalog/identity/database is initialized here. A trusted test caller
owns admissions and schedules the frozen single-step chain probe off the UI
thread. Importing or constructing this class installs nothing and admits nothing.
"""
from __future__ import annotations

from contextvars import ContextVar
from pathlib import Path
import sys
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent))

from business_chains_probe import BusinessGuard, MAX_REQUESTS
from live_channel_smoke import SingleRequestGuard
from registered_formal_chains_probe import (
    RegisteredFormalChainsProbe, TASK_KINDS, _binding, _chain_state,
)


MAX_BATCHES = 6
MAX_TOTAL_REQUESTS = 96
FORMAL_READ_TIMEOUT_SECONDS = 600.0


class RegisteredFormalBudgetError(RuntimeError):
    def __init__(self, suffix):
        self.code = "registered_formal_budget." + suffix
        super().__init__(self.code)


def _require(value, suffix):
    if not value:
        raise RegisteredFormalBudgetError(suffix)


def _count(value, maximum=1_000_000):
    return type(value) is int and value >= 0 and (maximum is None or value <= maximum)


class _SegmentGuard(BusinessGuard):
    """Original request validator; None is the human-approved unbounded count."""

    def __init__(self, outer, number, maximum):
        self._outer, self._local_stop = outer, False
        self.number, self._fixed_maximum = number, maximum
        super().__init__(outer.key, marker=outer.marker, max_requests=maximum)
        self.lock = outer.lock

    @property
    def no_live(self):
        return self._local_stop or self._outer.no_live or self._outer._active is not self

    @no_live.setter
    def no_live(self, value):
        if type(value) is not bool:
            self._outer._freeze("invalid_segment_stop")
        elif value:
            self._local_stop = True
            self._outer._freeze("segment_stopped")
        # A false assignment cannot revoke an earlier local or global stop.

    def checkpoint(self):
        # The outer checkpoint runs after this original counter increment and
        # before the request can leave prepare; no second per-call file write.
        return None

    def install(self):
        self._outer._freeze("segment_transport_install_forbidden")
        raise RegisteredFormalBudgetError("segment_transport_install_forbidden")

    def restore(self):
        self._outer._freeze("segment_transport_restore_forbidden")
        raise RegisteredFormalBudgetError("segment_transport_restore_forbidden")


class RegisteredFormalBudget(SingleRequestGuard):
    """One installed transport, monotonic global count, original per-batch guard."""

    def __init__(self, bridge, key, *, marker, expected_binding,
                 max_batches=MAX_BATCHES, max_requests=MAX_TOTAL_REQUESTS):
        _require(type(max_batches) is int and 1 <= max_batches <= MAX_BATCHES
                 and (max_requests is None or type(max_requests) is int and 1 <= max_requests <= MAX_TOTAL_REQUESTS),
                 "invalid_budget")
        _require(isinstance(key, str) and key, "credential_required")
        self.bridge, self.expected_binding = bridge, tuple(expected_binding)
        _require(hasattr(bridge, "_owner") and bridge._formal_host is not None,
                 "verified_preflight_host_required")
        self.host, self.scope = bridge._formal_host, bridge._formal_host.scope
        self._initial_owner = bridge._owner
        self.owner = None
        self._owner_bound = False
        self._core_enabled = self.host.governance.status()["beichen_core_enabled"]
        self.max_batches, self.max_requests = max_batches, max_requests
        self._fixed_limits = (max_batches, max_requests)
        self._frozen = None
        self._active, self._probe = None, None
        self._segments, self._reports = [], []
        self._completed = set()
        self._installed = self._ever_installed = self._restored = False
        self._inflight = None
        self._unknown_count = 0
        self._direct_blocked = self._segment_blocked_seen = 0
        self._serial = 0
        self._first_transport_failure = None
        self._context = ContextVar("registered_formal_transport_call", default=None)
        super().__init__(key, marker=marker, no_live=False)
        self.lock = threading.RLock()
        self._assert_binding()

    @property
    def no_live(self):
        return self._frozen is not None or self._active is None or not self._installed

    @no_live.setter
    def no_live(self, value):
        if type(value) is not bool or value:
            self._freeze("transport_stopped")

    def _freeze(self, suffix, *, unknown=False):
        # This also runs during the superclass constructor, before its lock.
        lock = getattr(self, "lock", None)
        if lock is None:
            if self._frozen is None:
                self._frozen = "registered_formal_budget." + suffix
            return
        with lock:
            if self._frozen is None:
                self._frozen = "registered_formal_budget." + suffix
            if unknown and self._unknown_count == 0:
                self._unknown_count = 1

    def _assert_identity_binding(self):
        _require(self.bridge._formal_host is self.host and self.host.scope == self.scope,
                 "preflight_host_changed")
        _require(_binding(self.bridge._require_identity().status()) == self.expected_binding,
                 "authentication_binding_changed")
        _require(self.host.governance.status()["beichen_core_enabled"] == self._core_enabled,
                 "core_eligibility_changed")
        self.host.governance.authorize(self.scope, action="formal_memory.read")

    def _assert_binding(self):
        self._assert_identity_binding()
        if self._owner_bound:
            owner = self.bridge._require_owner()
            _require(owner is self.owner and self.bridge._owner is self.owner
                     and owner.formal_host is self.host and self.host.app is owner.app,
                     "native_owner_changed")
        elif self._initial_owner is None:
            _require(self.bridge._owner is None and self.host.app is None,
                     "preflight_owner_phase_changed")
        else:
            _require(self.bridge._owner is self._initial_owner
                     and self._initial_owner.formal_host is self.host
                     and self.host.app is self._initial_owner.app,
                     "initial_connected_owner_changed")

    def bind_connected_owner(self):
        """One explicit transition from the installed preflight fence to its owner."""
        with self.lock:
            try:
                self._installed_current()
                _require(not self._owner_bound and self.owner is None and self._frozen is None
                         and (self._active is None and not self._segments or
                              len(self._segments) == 1 and self._active is self._segments[0]
                              and self._probe is None)
                         and self.count == 0 and self._inflight is None and self._unknown_count == 0,
                         "connected_owner_binding_unavailable")
                self._assert_identity_binding()
                owner = self.bridge._require_owner()
                _require(owner is self.bridge._owner and owner.formal_host is self.host
                         and self.host.app is owner.app
                         and (self._initial_owner is None or owner is self._initial_owner),
                         "connected_owner_binding_mismatch")
                self.owner, self._owner_bound = owner, True
                self._assert_binding()
                return self
            except BaseException:
                self._freeze("connected_owner_bind_rejected")
                raise

    def _check_counters(self):
        _require(self._fixed_limits == (self.max_batches, self.max_requests)
                 and _count(self.count, self.max_requests)
                 and _count(self.blocked) and self.blocked == 0
                 and self._segment_blocked_seen == sum(segment.blocked for segment in self._segments)
                 and self.blocked == self._direct_blocked + self._segment_blocked_seen
                 and self.count == sum(segment.count for segment in self._segments)
                 and all(_count(segment.count, segment._fixed_maximum)
                         and segment.max_requests == segment._fixed_maximum
                         and segment.blocked == 0 and not segment._local_stop
                         and segment.key == self.key for segment in self._segments),
                 "counter_or_credential_changed")

    def _sync_segment_blocked(self):
        total = sum(segment.blocked for segment in self._segments)
        _require(_count(total) and total >= self._segment_blocked_seen,
                 "segment_rejection_counter_changed")
        self.blocked += total - self._segment_blocked_seen
        self._segment_blocked_seen = total

    def _direct_rejection(self):
        self._direct_blocked += 1
        self.blocked += 1

    def reject(self):
        with self.lock:
            self._direct_rejection()
            self._freeze("original_transport_rejected")
        raise self.httpx.HTTPError("live_test_transport_rejected")

    def _native_abandoned_formal_job(self, job):
        """Prove one old stop from original stores, never from a display flag."""
        from mobile_cold_start import ABANDONED_REASON
        from mobile_formal_coordinator import cold_start_formal_record

        admission = getattr(self.bridge, "_process_admission", None)
        _require(admission is not None and callable(getattr(admission, "require_ready", None)),
                 "formal_abandonment_native_admission_required")
        admission.require_ready(self.host)
        self._assert_binding()
        business = self.host._business_store
        jobs = self.host._job_queue
        _require(business is not None and business.jobs is jobs
                 and business.database is self.host.database, "formal_abandonment_store_unavailable")
        _require(isinstance(job, dict) and job.get("state") in {"failed", "cancelled"}
                 and isinstance(job.get("job_id"), str) and job["job_id"]
                 and job.get("workspace_id") == self.scope.workspace_id
                 and job.get("created_by") == self.scope.person_id
                 and _count(job.get("revision")) and job["revision"] > 0,
                 "formal_abandonment_job_invalid")
        # Locate only this job's original unique business Run; do not scan
        # artifacts, other periods, user memory, or initialize a coordinator.
        with business._transaction(self.scope, "read", write=False) as db:
            ids = db.execute("SELECT run_id FROM formal_runs WHERE workspace_id=? AND job_id=? LIMIT 2",
                (self.scope.workspace_id, job["job_id"])).fetchall()
        _require(len(ids) == 1, "formal_abandonment_run_unbound")
        run_id = ids[0][0]
        run = business.get_run(self.scope, run_id)
        audit = cold_start_formal_record(business, self.scope, run_id)
        _require(isinstance(audit, dict) and audit.get("workspace_id") == self.scope.workspace_id
                 and audit.get("run_id") == run_id and audit.get("job_id") == job["job_id"]
                 and audit.get("reason_code") == ABANDONED_REASON
                 and type(audit.get("finalized")) is int and audit["finalized"] == 1
                 and type(audit.get("unknown_effects")) is int and audit["unknown_effects"] == 1
                 and _count(audit.get("original_job_revision")) and audit["original_job_revision"] > 0
                 and type(audit.get("stopped_job_revision")) is int
                 and audit["original_job_revision"] <= audit["stopped_job_revision"] == job["revision"],
                 "formal_abandonment_audit_invalid")
        _require(run.get("workspace_id") == self.scope.workspace_id and run.get("run_id") == run_id
                 and run.get("job_id") == job["job_id"]
                 and job.get("job_type") == "xingshi.formal." + run.get("task_kind", "")
                 and run.get("status") in {"blocked", "failed", "cancelled"}
                 and audit.get("original_run_status") in {"pending", "running", "blocked", "failed", "cancelled"}
                 and ((run["status"] == "cancelled" and run.get("error_code") == ABANDONED_REASON
                       and audit["original_run_status"] in {"pending", "running", "cancelled"})
                      or (run["status"] in {"blocked", "failed"}
                          and run["status"] == audit["original_run_status"]
                          and run.get("error_code") == audit.get("original_error_code")))
                 and business.get_run_receipt(self.scope, run_id) is None,
                 "formal_abandonment_terminal_invalid")
        with business._transaction(self.scope, "read", write=False) as db:
            stopped = db.execute("SELECT workspace_id,state,revision,lease_owner,lease_expires_at_unix_ms FROM xingshi_job_queue WHERE job_id=?",
                (job["job_id"],)).fetchone()
        _require(stopped is not None and tuple(stopped) == (
            self.scope.workspace_id, job["state"], job["revision"], None, None)
            and jobs.get(self.scope, job["job_id"]) == job, "formal_abandonment_job_changed")
        admission.require_ready(self.host)
        self._assert_binding()
        return {"run": run, "job": job}

    def _native_quiet(self):
        """Read existing first-party metadata only; do not drain or initialize."""
        self._assert_binding()
        owner = self.owner if self._owner_bound else None
        if owner is not None:
            health = owner.app.runtime.health()
            values = (health.active_runs, health.queued_runs, health.waiting_runs,
                      health.response_queue_size)
            _require(str(health.lifecycle_status) == "running"
                     and all(_count(value) and value == 0 for value in values), "hub_not_quiet")
            with owner.call_queue._condition:
                _require(not owner.call_queue._channels, "physical_queue_not_quiet")
            gateway = owner.workbench_gateway
            pending_feedback = gateway._store.pending_count() if gateway is not None else 0
            _require(_count(pending_feedback) and pending_feedback == 0,
                     "delegated_responsibility_not_settled")
            governance = owner.governance_gateway
            _require(governance is not None and not governance._pump_lock.locked(),
                     "governance_responsibility_unavailable")
            with governance._lock:
                _require(not governance._pending, "governance_adoption_pending")
        else:
            _require(self._initial_owner is None and self.bridge._owner is None and self.host.app is None
                     and not self._segments and self.count == 0, "bootstrap_owner_phase_changed")
        jobs, coordinator = self.host._job_queue, self.host._formal_coordinator
        _require(jobs is not None, "formal_inventory_unavailable")
        inventory = jobs.list(self.scope, 500)
        _require(isinstance(inventory, list) and len(inventory) < 500
                 and all(isinstance(job, dict) and job.get("state") in {"succeeded", "failed", "cancelled"}
                         for job in inventory), "formal_job_inventory_not_settled")
        abandoned = {}
        for job in inventory:
            if job["state"] != "succeeded":
                value = self._native_abandoned_formal_job(job)
                _require(job["job_id"] not in abandoned, "formal_abandonment_job_duplicate")
                abandoned[job["job_id"]] = value
        abandoned_manual = 0
        if coordinator is None:
            _require(len(inventory) == len(abandoned), "formal_coordinator_inventory_unavailable")
            manual_count = 0
        else:
            page = coordinator.list_manual(limit=50, offset=0)
            records = page.get("records")
            _require(isinstance(records, list) and _count(page.get("total"), 50)
                     and page["total"] == len(records) and page.get("offset") == 0
                     and page.get("limit") == 50, "formal_manual_inventory_incomplete")
            for record in records:
                _require(isinstance(record, dict), "formal_manual_responsibility_not_settled")
                stopped = abandoned.get(record.get("job_id"))
                if stopped is not None:
                    run, job = stopped["run"], stopped["job"]
                    _require(record.get("run_id") == run["run_id"]
                             and record.get("task_kind") == run["task_kind"]
                             and record.get("period_key") == run["period_key"]
                             and record.get("run_status") == run["status"]
                             and record.get("job_state") == job["state"]
                             and _count(record.get("job_revision"))
                             and record.get("job_revision") == job["revision"]
                             and _count(record.get("checkpoint_revision")) and record["checkpoint_revision"] > 0
                             and record.get("total_steps") == len(job["steps"]) == 5
                             and _count(record.get("completed_steps"), 5)
                             and record.get("completed_steps") == sum(step["state"] == "succeeded" for step in job["steps"])
                             and record.get("recovery_required") is False,
                             "formal_abandonment_manual_mismatch")
                    # Original auth/ticket/dispatch/failure are deliberately not
                    # rewritten into a successful ACK or semantic completion.
                    abandoned_manual += 1
                    continue
                _chain_state(record, task_kind=record.get("task_kind"),
                             period_key=record.get("period_key"))
                _require(record["job_state"] == "succeeded"
                         and record["dispatch_state"] == "terminal_acked",
                         "formal_manual_responsibility_not_settled")
            manual_count = len(records)
        if owner is not None:
            after = owner.app.runtime.health()
            _require(str(after.lifecycle_status) == "running"
                     and (after.active_runs, after.queued_runs, after.waiting_runs,
                          after.response_queue_size) == values, "hub_quiet_changed")
            with owner.call_queue._condition:
                _require(not owner.call_queue._channels, "physical_queue_quiet_changed")
        self._assert_binding()
        return {"hub_live_runs": 0, "response_queue": 0, "physical_queue": 0,
                "delegated_pending_feedback": pending_feedback if owner is not None else 0,
                "runtime_started": owner is not None,
                "governance_pending_adoptions": 0, "formal_job_count": len(inventory),
                "formal_manual_count": manual_count,
                "formal_abandoned_job_count": len(abandoned),
                "formal_abandoned_manual_count": abandoned_manual,
                "historical_abandonment_unknown_effects": bool(abandoned),
                "evidence": "same_owner_original_readonly_ports"}

    def install_once(self):
        with self.lock:
            _require(not self._ever_installed and self._frozen is None,
                     "transport_install_unavailable")
            self._assert_binding()
            self._ever_installed = True
            try:
                SingleRequestGuard.install(self)
                sync_init, async_init = self.httpx.Client.__init__, self.httpx.AsyncClient.__init__
                outer, httpx = self, self.httpx

                class ObservedSync(httpx.BaseTransport):
                    def __init__(self, inner):
                        self.inner = inner

                    def handle_request(self, request):
                        ticket = outer._enter_transport()
                        context = outer._context.set(ticket)
                        try:
                            response = self.inner.handle_request(request)
                            outer._complete_transport(ticket)
                            return response
                        except BaseException:
                            outer._failed_transport(ticket)
                            raise
                        finally:
                            outer._context.reset(context)

                    def close(self):
                        try:
                            self.inner.close()
                        except BaseException:
                            outer._freeze("transport_close_failed")
                            raise

                class ObservedAsync(httpx.AsyncBaseTransport):
                    def __init__(self, inner):
                        self.inner = inner

                    async def handle_async_request(self, request):
                        ticket = outer._enter_transport()
                        context = outer._context.set(ticket)
                        try:
                            response = await self.inner.handle_async_request(request)
                            outer._complete_transport(ticket)
                            return response
                        except BaseException:
                            outer._failed_transport(ticket)
                            raise
                        finally:
                            outer._context.reset(context)

                    async def aclose(self):
                        try:
                            await self.inner.aclose()
                        except BaseException:
                            outer._freeze("transport_close_failed")
                            raise

                def observed_sync(client, *args, **kwargs):
                    sync_init(client, *args, **kwargs)
                    client._transport = ObservedSync(client._transport)

                def observed_async(client, *args, **kwargs):
                    async_init(client, *args, **kwargs)
                    client._transport = ObservedAsync(client._transport)

                self._wrapped_sync, self._wrapped_async = observed_sync, observed_async
                httpx.Client.__init__, httpx.AsyncClient.__init__ = observed_sync, observed_async
                self._installed = True
            except BaseException:
                self._freeze("transport_install_failed")
                raise
        return self

    def install(self):
        return self.install_once()

    def _installed_current(self):
        _require(self._installed and self.httpx.Client.__init__ is self._wrapped_sync
                 and self.httpx.AsyncClient.__init__ is self._wrapped_async,
                 "installed_transport_changed")

    def open_batch(self, *, max_requests=MAX_REQUESTS):
        with self.lock:
            try:
                self._installed_current()
                _require(self._frozen is None
                         and self._active is None and self._inflight is None
                         and self._unknown_count == 0, "batch_open_unavailable")
                self._check_counters()
                _require((max_requests is None or type(max_requests) is int and 1 <= max_requests <= MAX_REQUESTS)
                         and len(self._segments) < self.max_batches
                         and (self.max_requests is None or self.count < self.max_requests),
                         "batch_budget_exhausted")
                quiet = self._native_quiet()
                remaining = None if self.max_requests is None else self.max_requests - self.count
                maximum = remaining if max_requests is None else max_requests if remaining is None else min(max_requests, remaining)
                segment = _SegmentGuard(self, len(self._segments) + 1,
                    maximum)
                self._segments.append(segment)
                self._active, self._probe, self._opening_quiet = segment, None, quiet
                return segment
            except BaseException:
                self._freeze("batch_open_rejected")
                raise

    def attach_probe(self, probe):
        with self.lock:
            try:
                _require(type(probe) is RegisteredFormalChainsProbe and self._active is not None
                         and self._probe is None and probe.bridge is self.bridge
                         and probe.owner is self.owner and probe.host is self.host
                         and probe.guard is self._active and probe.expected_binding == self.expected_binding
                         and probe.current is None and not probe.results and probe.stopped is None,
                         "probe_binding_invalid")
                self._check_counters()
                _require(self._frozen is None and self._inflight is None, "probe_attach_unavailable")
                probe._assert_owner()
                probe._counter()
                self._probe = probe
            except BaseException:
                self._freeze("probe_attach_rejected")
                raise

    def _enter_transport(self):
        with self.lock:
            try:
                self._installed_current()
                _require(not self.no_live and self._active is not None and self._inflight is None
                         and self._unknown_count == 0, "physical_admission_unavailable")
                if not self._owner_bound:
                    self.bind_connected_owner()
                self._check_counters()
                _require(self.max_requests is None or self.count < self.max_requests, "total_budget_exhausted")
                self._serial += 1
                ticket = {"number": self._serial, "segment": self._active,
                          "prepared": False, "inspected": False}
                self._inflight = ticket
                return ticket
            except BaseException:
                self._direct_rejection()
                self._freeze("physical_admission_rejected")
                raise

    def prepare(self, request):
        with self.lock:
            ticket = self._context.get()
            _require(ticket is not None and ticket is self._inflight
                     and ticket["segment"] is self._active and not ticket["prepared"],
                     "transport_call_not_bound")
            segment = self._active
            previous = segment.count
            previous_blocked = segment.blocked
            try:
                self.status = None
                outbound = BusinessGuard.prepare(segment, request)
                outbound.extensions["timeout"] = {
                    **outbound.extensions["timeout"], "read": FORMAL_READ_TIMEOUT_SECONDS}
                _require(segment.count == previous + 1, "original_request_counter_invalid")
                self.count += 1
                ticket["prepared"] = True
                self.checkpoint()
                return outbound
            except BaseException:
                # An increment is never refunded, including checkpoint failure.
                if not ticket["prepared"] and segment.count == previous + 1:
                    self.count += 1
                    ticket["prepared"] = True
                self._sync_segment_blocked()
                if segment.blocked == previous_blocked:
                    self._direct_rejection()
                self._freeze("original_prepare_rejected")
                raise

    def inspect_response(self, status, body):
        with self.lock:
            ticket = self._context.get()
            _require(ticket is not None and ticket is self._inflight and ticket["prepared"]
                     and not ticket["inspected"], "response_call_not_bound")
            segment = ticket["segment"]
            previous_blocked = segment.blocked
            try:
                BusinessGuard.inspect_response(segment, status, body)
            except BaseException:
                self._sync_segment_blocked()
                if segment.blocked == previous_blocked:
                    self._direct_rejection()
                raise
            ticket["inspected"] = True

    def _complete_transport(self, ticket):
        with self.lock:
            _require(ticket is self._inflight and ticket["prepared"] and ticket["inspected"],
                     "physical_completion_unknown")
            self._inflight = None

    def _failed_transport(self, ticket):
        with self.lock:
            self._freeze("physical_request_unknown", unknown=bool(ticket["prepared"]))
            # The handler is no longer running; uncertainty is not cleared.
            if self._inflight is ticket:
                self._inflight = None

    def observe_transport_failure(self, phase, error):
        # First structural cause only. Exception messages and response bodies
        # may contain credentials or user material and must never be exported.
        allowed = {"ReadTimeout", "ReadError", "RemoteProtocolError", "ConnectTimeout",
                   "ConnectError", "WriteTimeout", "JSONDecodeError", "HTTPError",
                   "RuntimeError", "ValueError"}
        with self.lock:
            if self._first_transport_failure is None:
                ticket = self._context.get()
                self._first_transport_failure = {
                    "request_number": ticket["number"] if isinstance(ticket, dict) and ticket is self._inflight else None,
                    "phase": phase if phase in {"read_headers", "read_body", "inspect_body", "close_response"} else "other",
                    "error_type": type(error).__name__ if type(error).__name__ in allowed else "other",
                    "http_status": self.status,
                }

    def finish_batch(self):
        with self.lock:
            try:
                self._installed_current()
                _require(self._frozen is None and self._active is not None and self._probe is not None
                         and self._inflight is None and self._unknown_count == 0,
                         "batch_finish_unavailable")
                self._check_counters()
                probe = self._probe
                probe._assert_owner()
                probe._counter()
                view = probe.snapshot()
                results = view["completed_chains"]
                _require(view["stopped"] is None and view["current_chain"] is None
                         and results and set(results) <= set(TASK_KINDS)
                         and not (set(results) & self._completed), "probe_not_complete")
                for kind, result in results.items():
                    _require(result.get("task_kind") == kind
                             and result.get("formal_completion_confirmed") is True
                             and result.get("exact_model_final_acked") is True
                             and result.get("source_activation_verified") is True
                             and probe._owned_runs.get(result.get("run_id"))
                                 == (kind, result.get("period_key"), result.get("job_id")),
                             "probe_completion_not_bound")
                    _require(self.host._formal_coordinator is not None,
                             "formal_completion_inventory_unavailable")
                    state = self.host._formal_coordinator.status(result["run_id"])
                    _chain_state(state, task_kind=kind, period_key=result["period_key"], run_id=result["run_id"])
                    _require(state["receipt_id"] == result.get("receipt_id")
                             and state["job_state"] == "succeeded", "formal_completion_changed")
                quiet = self._native_quiet()
                segment = self._active
                report = {"batch_number": segment.number, "request_count": segment.count,
                    "batch_request_limit": segment.max_requests, "total_request_count": self.count,
                    "total_request_limit": self.max_requests, "completed_kinds": sorted(results),
                    "native_quiet": quiet, "semantic_completion_proven": False,
                    "first_batch_source_budget_shared": segment.number == 1}
                self._completed.update(results)
                self._reports.append(report)
                self._active, self._probe = None, None
                return dict(report)
            except BaseException:
                self._freeze("batch_finish_rejected")
                raise

    def snapshot(self):
        with self.lock:
            first_prepare_rejection = None
            for segment in self._segments:
                first_prepare_rejection = segment.prepare_rejection_snapshot()
                if first_prepare_rejection is not None:
                    break
            return {"batch_count": len(self._segments), "max_batches": self.max_batches,
                "total_request_count": self.count, "total_request_limit": self.max_requests,
                "blocked_requests": self.blocked,
                "segment_blocked_requests": self._segment_blocked_seen,
                "outer_blocked_requests": self._direct_blocked,
                "active_batch": self._active.number if self._active is not None else None,
                "physical_inflight": int(self._inflight is not None),
                "unknown_physical_responsibilities": self._unknown_count,
                "stopped": self._frozen, "transport_installed": self._installed,
                "first_prepare_rejection": first_prepare_rejection,
                "first_transport_failure": dict(self._first_transport_failure) if self._first_transport_failure else None,
                "transport_restored": self._restored, "owner_bound": self._owner_bound,
                "batches": list(self._reports),
                "completed_kinds": [kind for kind in TASK_KINDS if kind in self._completed],
                "not_completed": [kind for kind in TASK_KINDS if kind not in self._completed],
                "semantic_completion_proven": False, "persona_vote_cycle_verified": False}

    def finish(self):
        self._freeze("test_finished")
        return self.snapshot()

    def restore(self):
        """Uninstall only after the captured native owner has truly stopped."""
        with self.lock:
            _require(self._installed and not self._restored and self._inflight is None,
                     "transport_restore_unavailable")
            if self._owner_bound:
                _require(str(self.owner.app.runtime.health().lifecycle_status) == "stopped",
                         "owner_shutdown_required")
                with self.owner.call_queue._condition:
                    _require(not self.owner.call_queue._channels, "shutdown_physical_queue_not_quiet")
            else:
                _require(self.bridge._owner is None and self.host.app is None
                         and self.count == 0 and all(segment.count == 0 for segment in self._segments)
                         and self._unknown_count == 0 and self._probe is None,
                         "unbound_owner_shutdown_unproven")
            self._installed_current()
            self._freeze("test_finished")
            SingleRequestGuard.restore(self)
            for segment in self._segments:
                segment.key = ""
            self._installed, self._restored = False, True
