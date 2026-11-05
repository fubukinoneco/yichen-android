"""Instance-only waiting policy for the original Android interaction maintainer."""
from __future__ import annotations

from functools import wraps
import threading

from core.beichen_hub import runtime as original_runtime
from core.beichen_hub.runtime import BeichenHubRuntime
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository


_MUTATIONS = ("register_event", "register_normalized_event", "replace_state",
              "replace_state_with_terminal_intent", "cancel_if_active")


class MobileInteractionExpiryWait:
    def __init__(self, runtime):
        self.runtime = runtime
        self._condition = threading.Condition()
        self._revision = 0
        self._thread = None
        self._original_start = runtime._start_interaction_expiry_maintenance
        self._original_stop = runtime._stop_interaction_expiry_maintenance

    def notify(self):
        with self._condition:
            self._revision += 1
            self._condition.notify_all()

    def notify_after(self, original):
        @wraps(original)
        def invoke(*args, **kwargs):
            try:
                return original(*args, **kwargs)
            finally:
                # The original transaction has committed or rolled back first.
                self.notify()
        return invoke

    def _start(self):
        previous = self._thread
        if previous is not None and previous.is_alive():
            if previous is not self.runtime._interaction_expiry_thread:
                raise RuntimeError("mobile.interaction_expiry.stop_join_unknown")
            return
        self._original_start()
        self._thread = self.runtime._interaction_expiry_thread

    def _stop(self):
        thread = self.runtime._interaction_expiry_thread or self._thread
        self.runtime._interaction_expiry_stop.set()
        self.notify()
        self._original_stop()
        self._thread = thread
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            raise RuntimeError("mobile.interaction_expiry.stop_join_unknown")

    def _timeout(self):
        deadlines = [record.state.pending_interaction.expires_at
            for record in self.runtime._repository.list_waiting()
            if record.state.pending_interaction is not None
            and record.state.pending_interaction.expires_at is not None]
        if not deadlines:
            return None
        return max(0.0, (min(deadlines) - original_runtime.utc_now()).total_seconds())

    def _loop(self):
        # start() replaces Event; never bind an old Event at installation time.
        stop = self.runtime._interaction_expiry_stop
        while not stop.is_set():
            with self._condition:
                revision = self._revision
            try:
                timeout = self._timeout()
                if timeout == 0:
                    self.runtime._expire_waiting_interactions()
                    with self._condition:
                        revision = self._revision
                    timeout = self._timeout()
                    if timeout == 0:
                        # Retain the original cadence only for unresolved expiry.
                        timeout = 0.5
            except Exception as exc:
                self.runtime._observe({"event": "run.interaction_expiry_scan_failed",
                    "exception_type": type(exc).__name__, "exception_message": str(exc)})
                with self._condition:
                    revision = self._revision
                timeout = 0.5
            with self._condition:
                if stop.is_set():
                    return
                if revision == self._revision:
                    self._condition.wait(timeout=timeout)


def install_mobile_interaction_expiry_wait(runtime):
    from mobile_formal_scheduling import MobileFormalBeichenRuntime
    existing = getattr(runtime, "mobile_interaction_expiry_wait", None)
    if existing is not None:
        if type(existing) is not MobileInteractionExpiryWait or existing.runtime is not runtime:
            raise RuntimeError("mobile.interaction_expiry.wait_contract_changed")
        return existing
    if (type(runtime) not in {BeichenHubRuntime, MobileFormalBeichenRuntime}
            or type(runtime._repository) is not SQLiteRunRepository):
        raise RuntimeError("mobile.interaction_expiry.wait_contract_changed")
    if runtime._interaction_expiry_thread is not None:
        raise RuntimeError("mobile.interaction_expiry.install_before_start_required")
    if any(getattr(getattr(runtime, name), "__func__", None) is not getattr(BeichenHubRuntime, name)
           for name in ("_interaction_expiry_loop", "_start_interaction_expiry_maintenance",
                        "_stop_interaction_expiry_maintenance", "_expire_waiting_interactions")):
        raise RuntimeError("mobile.interaction_expiry.wait_contract_changed")
    methods = {name: getattr(runtime._repository, name) for name in _MUTATIONS}
    if any(getattr(method, "__func__", None) is not getattr(SQLiteRunRepository, name)
           for name, method in methods.items()):
        raise RuntimeError("mobile.interaction_expiry.wait_contract_changed")
    adapter = MobileInteractionExpiryWait(runtime)
    for name, method in methods.items():
        setattr(runtime._repository, name, adapter.notify_after(method))
    runtime._interaction_expiry_loop = adapter._loop
    runtime._start_interaction_expiry_maintenance = adapter._start
    runtime._stop_interaction_expiry_maintenance = adapter._stop
    runtime.mobile_interaction_expiry_wait = adapter
    return adapter
