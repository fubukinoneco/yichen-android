"""Public Android failure text, selected before a new terminal intent is sealed."""
from __future__ import annotations

from contextvars import ContextVar
from functools import partial, wraps
from types import MethodType

from core.beichen_hub import coordinator as coordinator_module
from core.beichen_hub.coordinator import RunCoordinator
from core.beichen_hub.contracts import ModelFailureDiagnostic
from core.beichen_hub.errors import HUB_AGENT_CONTEXT_LIMIT_EXCEEDED, HUB_AGENT_MODEL_FAILED
from core.beichen_hub.runtime import BeichenHubRuntime
from mobile_formal_scheduling import (
    MobileFormalBeichenRuntime, MobileFormalRunCoordinator, _method_template,
)


CONTEXT_LIMIT_PUBLIC_MESSAGE = (
    "这次对话的内容超过了当前的上下文上限，请精简内容后再发。"
    "如果模型支持更长的上下文，也可以调大上下文设置。"
)
SERVICE_REQUEST_REJECTED_PUBLIC_MESSAGE = (
    "模型服务拒绝了这次请求，具体原因还不清楚。请核对模型名称、服务端的上下文上限"
    "和请求设置；具体的报错可以在服务端日志里查看。"
)
ACCESSIBILITY_UNAVAILABLE_PUBLIC_MESSAGE = (
    "手机无障碍服务没连上，我现在看不到屏幕，也没法继续操作。请到系统设置的“无障碍”里"
    "打开“易辰受控手机操作”；如果已经开着，请关掉再打开。回到易辰后，告诉我从哪一步继续，"
    "已经做过的步骤不用重来。"
)
_ORIGINAL_PUBLIC_ERROR = coordinator_module._public_error_message
_SERVICE_REQUEST_REJECTED = ContextVar("android_service_request_rejected", default=False)


def _public_error_message(code, fallback):
    if code == "mobile.device_read.phone_progress_stalled":
        return ("我没能确认手机页面有新进展，已经停下了，没有继续盲目点击。"
                "你可以告诉我手机现在停在哪个界面，或者帮我点一下再继续。")
    if code == "mobile.device_read.accessibility_not_enabled":
        return ACCESSIBILITY_UNAVAILABLE_PUBLIC_MESSAGE
    if code == HUB_AGENT_CONTEXT_LIMIT_EXCEEDED:
        return CONTEXT_LIMIT_PUBLIC_MESSAGE
    if code == HUB_AGENT_MODEL_FAILED and _SERVICE_REQUEST_REJECTED.get():
        return SERVICE_REQUEST_REJECTED_PUBLIC_MESSAGE
    return _ORIGINAL_PUBLIC_ERROR(code, fallback)


def _install_coordinator(coordinator):
    if (type(coordinator) not in {RunCoordinator, MobileFormalRunCoordinator}
            or getattr(coordinator._fail_run, "__func__", None) is not RunCoordinator._fail_run):
        raise RuntimeError("mobile.context_feedback.coordinator_contract_changed")
    method = _method_template(RunCoordinator._fail_run,
        expected_parameters=("self", "work", "code", "public_message", "internal_message",
            "model_failure_diagnostic"),
        replacements={"_public_error_message": (_ORIGINAL_PUBLIC_ERROR, _public_error_message)})
    @wraps(method)
    def fail(self, work, *, code, public_message, internal_message, model_failure_diagnostic=None):
        rejected = (code == HUB_AGENT_MODEL_FAILED
            and isinstance(model_failure_diagnostic, ModelFailureDiagnostic)
            and model_failure_diagnostic.error_code == "REMOTE-002"
            and model_failure_diagnostic.error_module == "REMOTE")
        token = _SERVICE_REQUEST_REJECTED.set(rejected)
        try:
            return method(self, work, code=code, public_message=public_message,
                internal_message=internal_message, model_failure_diagnostic=model_failure_diagnostic)
        finally:
            _SERVICE_REQUEST_REJECTED.reset(token)

    fail.android_context_limit_feedback = True
    coordinator._fail_run = MethodType(fail, coordinator)
    return coordinator


def install_context_limit_feedback(runtime):
    """Bind the final, not-yet-started runtime; every generation uses its real factory."""
    if type(runtime) not in {BeichenHubRuntime, MobileFormalBeichenRuntime}:
        raise RuntimeError("mobile.context_feedback.runtime_contract_changed")
    existing = getattr(runtime, "_android_context_limit_feedback", None)
    if existing is not None:
        slot, method = existing
        if getattr(getattr(runtime, slot), "__func__", None) is not method:
            raise RuntimeError("mobile.context_feedback.runtime_binding_changed")
        return
    if runtime._coordinator is not None:
        raise RuntimeError("mobile.context_feedback.install_before_start_required")
    slot = "_original_start" if type(runtime) is MobileFormalBeichenRuntime else "start"
    original = getattr(runtime, slot)
    function = getattr(original, "__func__", None)
    if function is None or function.__code__ is not BeichenHubRuntime.start.__code__:
        raise RuntimeError("mobile.context_feedback.start_contract_changed")
    factory = function.__globals__.get("RunCoordinator")
    if type(runtime) is MobileFormalBeichenRuntime:
        if not isinstance(factory, partial) or factory.func is not MobileFormalRunCoordinator:
            raise RuntimeError("mobile.context_feedback.formal_factory_changed")
    elif factory is not RunCoordinator:
        raise RuntimeError("mobile.context_feedback.factory_changed")

    def create(*args, **kwargs):
        return _install_coordinator(factory(*args, **kwargs))

    method = _method_template(function, expected_parameters=("self",),
        replacements={"RunCoordinator": (factory, create)})
    setattr(runtime, slot, MethodType(method, runtime))
    runtime._android_context_limit_feedback = (slot, method)
