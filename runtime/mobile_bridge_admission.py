"""Lightweight whole-call admission for first-party Android bridge entries.

Importing this module creates no domain owner, identity, database or service.
The backup error type is resolved only on a refused operation.
"""
from contextlib import contextmanager
from functools import wraps
import sys
import threading
from types import FunctionType, ModuleType


REQUIRED_BRIDGE_ENTRIES = frozenset({
    "set_speech_port", "set_automatic_task_port", "identity_initialize", "identity_status", "identity_create",
    "identity_unlock", "identity_import", "identity_confirm_backup", "identity_lock",
    "open", "submit", "poll", "ack", "reject_delivery", "interact", "cancel", "close",
    "status", "governance_status", "inspiration_start", "inspiration_get",
    "inspiration_cancel", "workbench_status", "workbench_resume", "governance_set_core",
    "component_invoke", "component_image_directory", "component_execution_status",
    "planning_change_snapshot", "component_register_image", "planning_sidebar",
    "automatic_tasks_signal", "automatic_tasks_rearm", "automatic_tasks_status",
})


def _reject(code):
    from mobile_xingshi_backup_owner import MobileXingshiBackupError
    raise MobileXingshiBackupError("offline_" + code)


def _public_functions(bridge):
    return {name: value for name, value in vars(bridge).items()
            if not name.startswith("_") and isinstance(value, FunctionType)
            and value.__module__ == bridge.__name__}


class BridgeOperationAdmission:
    """Reentrant calls, exclusive offline controller and sticky unknown cleanup."""

    def __init__(self):
        self._lock = threading.RLock()
        self._active = {}
        self._entries = {}
        self._exclusive = None
        self._poisoned = False

    def entry(self, function):
        """Explicit source decorator for every first-party public bridge call."""
        if not isinstance(function, FunctionType) or function.__name__.startswith("_"):
            _reject("admission_binding_invalid")

        @wraps(function)
        def admitted(*args, **kwargs):
            thread = threading.get_ident()
            with self._lock:
                if self._exclusive is not None:
                    _reject("admission_fenced")
                # Observe native truth or revoke it after unknown cleanup.
                # Neither entry opens business admission or clears this poison.
                if self._poisoned and function.__name__ not in {"identity_status", "identity_lock"}:
                    _reject("cleanup_unknown")
                self._active[thread] = self._active.get(thread, 0) + 1
            try:
                return function(*args, **kwargs)
            finally:
                with self._lock:
                    depth = self._active[thread] - 1
                    if depth:
                        self._active[thread] = depth
                    else:
                        del self._active[thread]

        admitted._xingshi_operation_admission = self
        with self._lock:
            if function.__name__ in self._entries:
                _reject("admission_binding_invalid")
            self._entries[function.__name__] = admitted
        return admitted

    def require_wired(self, bridge):
        if (not isinstance(bridge, ModuleType) or bridge.__name__ != "android_bridge"
                or sys.modules.get("android_bridge") is not bridge
                or getattr(bridge, "_backup_admission", None) is not self
                or type(bridge._lock) is not type(threading.RLock())):
            _reject("admission_binding_invalid")
        functions = _public_functions(bridge)
        if (not REQUIRED_BRIDGE_ENTRIES <= functions.keys()
                or any(self._entries.get(name) is not value
                       or getattr(value, "_xingshi_operation_admission", None) is not self
                       for name, value in functions.items())):
            _reject("admission_unwired")

    def poison(self):
        with self._lock:
            self._poisoned = True

    @contextmanager
    def freeze(self):
        thread, token = threading.get_ident(), object()
        with self._lock:
            if self._poisoned:
                _reject("cleanup_unknown")
            if (self._exclusive is not None or set(self._active) - {thread}
                    or self._active.get(thread, 0) > 1):
                _reject("calls_in_flight")
            self._exclusive = (token, thread)
        try:
            yield token
        finally:
            with self._lock:
                if self._exclusive != (token, thread):
                    self._poisoned = True
                    _reject("admission_binding_invalid")
                self._exclusive = None

    def require_frozen(self, token):
        with self._lock:
            if (self._poisoned or self._exclusive != (token, threading.get_ident())
                    or set(self._active) - {threading.get_ident()}):
                _reject("admission_binding_invalid")
