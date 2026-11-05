"""Explicit manual jobs on the existing native signal/foreground-service owner."""
import json
import threading

from mobile_formal_coordinator import MobileFormalCoordinatorError, _code

HEARTBEAT_MS = 180_000


class MobileFormalManualDriver:
    def __init__(self, host, *, admission, request_tick, diagnostic=None):
        self.host, self.scope = host, host.scope
        self.generation = host.app.runtime.generation
        self._admission, self._request_tick, self._diagnostic = admission, request_tick, diagnostic
        self._lock = threading.RLock()
        self._runs, self._due, self._observed, self._tickets = set(), {}, {}, {}
        self._closed = self._executing = False

    def _coordinator(self, run_id):
        if (self._closed or self.scope != self.host.scope
                or self.generation != self.host.app.runtime.generation):
            raise MobileFormalCoordinatorError("xingshi.formal.auth_scope_changed")
        return self.host._data_view_for_formal_run(run_id).ensure_manual_coordinator()

    def _record(self, state, *, phase="manual_background", failure=None):
        if state.get("beichen_run_id") is not None:
            self._tickets[state["beichen_run_id"]] = state["run_id"]
        keys = ("run_id", "job_id", "task_kind", "period_key", "run_status", "job_state",
                "current_step_id", "job_revision", "checkpoint_revision", "completed_steps", "total_steps",
                "dispatch_state", "beichen_run_id", "beichen_status", "lease_expires_at_unix_ms",
                "failure_code", "recovery_required", "recovery_action",
                "receipt_id", "organized_through_unix_ms", "failure_detail_source", "failure_beichen_status",
                "failure_outer_code", "failure_model_error_code", "failure_model_error_module",
                "failure_model_timeout_subtype", "failure_model_llm_error_retryable")
        keys += ("unknown_effects", "boundary_begin_state", "boundary_complete_state", "boundary_cleanup_state",
                 "boundary_required", "process_cleanup_pending", "terminal_exit_state", "process_cleanup_state",
                 "terminal_exit_receipt_id", "terminal_exit_error_code")
        value = {key: state.get(key) for key in keys}
        value.update(category="formal", phase=phase)
        if failure:
            value["failure_code"] = failure
        signature = json.dumps(value, sort_keys=True, separators=(",", ":"))
        if self._observed.get(state["run_id"]) == signature:
            return
        self._observed[state["run_id"]] = signature
        if self._diagnostic is not None:
            try:
                self._diagnostic(signature)
            except Exception:
                pass

    def arm(self, run_id):
        with self._lock:
            state = self._coordinator(run_id).status(run_id)
            if state["automatic_organizing"]:
                raise MobileFormalCoordinatorError("xingshi.formal.automatic_driver_required")
            if state["job_state"] not in {"succeeded", "failed", "cancelled"}:
                self._runs.add(run_id)
                self._due[run_id] = self.host.now()
            self._record(state, phase="manual_admitted")
        if not self._request_tick():
            raise MobileFormalCoordinatorError("xingshi.formal.manual_background_unavailable")
        return state

    def tick_once(self):
        with self._lock:
            if self._closed:
                return
            self._executing = True
            try:
                for run_id in tuple(self._runs):
                    state = {"run_id": run_id}
                    try:
                        coordinator = self._coordinator(run_id)
                        state = coordinator.status(run_id)
                        if state["job_state"] in {"succeeded", "failed", "cancelled"}:
                            self._record(state)
                            self._retire(run_id)
                            continue
                        if state["recovery_required"]:
                            record = coordinator._load(run_id)
                            job = coordinator.jobs.get(coordinator.scope, record["job_id"])
                            if state["recovery_action"] == "resume_local" and coordinator._known_ticket(record, job):
                                if self._admission() is not True:
                                    self._record(state, phase="manual_background_admission_denied")
                                    self._due[run_id] = self.host.now() + HEARTBEAT_MS
                                    continue
                                state = coordinator.recover(run_id, expected_job_revision=state["job_revision"],
                                    expected_checkpoint_revision=state["checkpoint_revision"])
                                self._record(state, phase="manual_same_ticket_lease_resumed")
                            else:
                                self._record(state, phase="manual_recovery_required")
                                self._retire(run_id)
                                continue
                        if state["failure_code"]:
                            self._record(state, phase="manual_interrupted")
                            self._retire(run_id)
                            continue
                        if self._admission() is not True:
                            self._record(state, phase="manual_background_admission_denied")
                            self._due[run_id] = self.host.now() + HEARTBEAT_MS
                            continue
                        state = coordinator.drive(run_id, observed=self._record)
                        if (state["job_state"] in {"succeeded", "failed", "cancelled"}
                                or state["recovery_required"] or state["failure_code"]):
                            self._retire(run_id)
                        if run_id in self._runs:
                            self._due[run_id] = self.host.now() + HEARTBEAT_MS
                    except Exception as error:
                        if (isinstance(error, MobileFormalCoordinatorError)
                                and error.code == "xingshi.formal.manual_read_snapshot_changed"):
                            # A concurrent owned write invalidates only the read.
                            # Keep this admission for the existing signal/heartbeat.
                            self._record(state, phase="manual_read_retry", failure=error.code)
                            self._due[run_id] = self.host.now() + HEARTBEAT_MS
                            continue
                        self._record(state, phase="manual_interrupted", failure=_code(error))
                        self._retire(run_id)
            finally:
                self._executing = False

    def _retire(self, run_id):
        self._runs.discard(run_id)
        self._due.pop(run_id, None)
        self._tickets = {ticket: formal for ticket, formal in self._tickets.items() if formal != run_id}

    def next_due_at_millis(self):
        with self._lock:
            return None if self._closed else min(self._due.values(), default=None)

    def worker_finished(self, beichen_run_id, generation):
        if self._closed or generation != self.generation:
            return
        # The original runtime calls this only after the physical worker returns.
        # A signal is harmless if this driver has no corresponding manual job.
        if self._tickets.get(beichen_run_id) in self._runs:
            self._request_tick()

    def progress_acked(self, run_id, beichen_run_id, generation):
        # ACK may run under coordinator locks. Do not acquire the driver lock
        # in the reverse order; this only signals the existing native worker.
        if (self._closed or self.scope != self.host.scope or generation != self.generation
                or self.generation != self.host.app.runtime.generation or run_id not in self._runs):
            return
        if self._tickets.get(beichen_run_id) == run_id:
            self._request_tick()

    def active_count(self):
        return 0 if self._closed else len(self._runs)

    def active_job_count(self):
        return 0 if self._closed else len(self._runs)

    def stop(self):
        with self._lock:
            self._closed = True
            self._runs.clear()
            self._due.clear()
            self._tickets.clear()
