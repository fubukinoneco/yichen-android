"""Test APK only: one original WB list, with no exception or business values."""
import json
import re
import threading
from collections import deque


_once = threading.Lock()
_used = False
_PAYLOAD = '{"schema_version":"2.0","operation":"llm.control.observation.task.list","limit":50}'


class _Rejected(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__()


def _check(condition, code):
    if not condition:
        raise _Rejected(code)


def _presence(bridge):
    with bridge._lock:
        workbench = bridge._workbench_owner
        return {"beichen_owner_present": bridge._owner is not None,
                "workbench_owner_present": workbench is not None,
                "workbench_runtime_present": workbench is not None and workbench._runtime is not None}


def _frames(error):
    frames = deque(maxlen=12)
    current = error.__traceback__
    while current is not None:
        code = current.tb_frame.f_code
        filename = code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", filename):
            filename = "<external>"
        module = current.tb_frame.f_globals.get("__name__", "")
        if not isinstance(module, str) or not re.fullmatch(r"[A-Za-z0-9_.]{1,192}", module):
            module = "<external>"
        function = code.co_name if re.fullmatch(r"[A-Za-z0-9_]{1,96}", code.co_name) else "<external>"
        frames.append({"file": filename, "module": module, "line": current.tb_lineno, "function": function})
        current = current.tb_next
    return list(frames)


def run():
    global _used
    result = {"ok": False, "readonly_list_calls": 0, "paid_calls": 0}
    with _once:
        if _used:
            return json.dumps({**result, "error_code": "workbench_readonly.already_run"})
        _used = True
    import android_bridge as bridge

    result["before"] = _presence(bridge)
    try:
        identity = bridge._require_identity()
        with identity.authenticated_operation() as native:
            _check(native.get("authenticated") is True and native.get("auth_method") == "password",
                   "workbench_readonly.native_password_required")
            host = bridge._formal_host
            _check(host is not None and not host._closed and host.identity is identity
                   and host.scope.auth_session_id == native.get("auth_session_id")
                   and host.scope.auth_generation == native.get("generation"),
                   "workbench_readonly.formal_scope_not_ready")
        result["native_password_authenticated"] = True
        result["formal_scope_ready"] = True
        _check(not result["before"]["beichen_owner_present"]
               and not result["before"]["workbench_runtime_present"], "workbench_readonly.executor_already_present")
        result["readonly_list_calls"] = 1
        value = json.loads(bridge.component_invoke("workbench", "control.invoke", _PAYLOAD))
        _check(isinstance(value, dict) and "_host_error" not in value, "workbench_readonly.host_error")
        _check(value.get("schema_version") == "2.0"
               and value.get("operation") == "llm.control.observation.task.list.result"
               and isinstance(value.get("tasks"), list) and len(value["tasks"]) <= 50,
               "workbench_readonly.invalid_response")
        result["list_response_valid"] = True
        result["ok"] = True
    except _Rejected as error:
        result["error_code"] = error.code
    except Exception as error:
        result["error_code"] = "workbench_readonly.original_exception"
        name = type(error).__name__
        result["error_type"] = name if re.fullmatch(r"[A-Za-z0-9_]{1,96}", name) else "<external>"
        result["failure_frames"] = _frames(error)
    finally:
        result["after"] = _presence(bridge)
        result["no_executor_started"] = not result["after"]["beichen_owner_present"] and not result["after"]["workbench_runtime_present"]
        if not result["no_executor_started"]:
            result["ok"] = False
            result.setdefault("error_code", "workbench_readonly.executor_changed")
    return json.dumps(result)
