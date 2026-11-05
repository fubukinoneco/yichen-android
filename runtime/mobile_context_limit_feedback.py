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
    "这次请求超出当前配置的模型上下文容量。必要提示、工具定义和最近完整工具轮次"
    "不能删减或拆开来绕过限制。请核对模型与软件的上下文配置，增大模型实际支持的"
    "上下文设置，或减少本次请求/历史内容后再提交。此次在本地请求预算检查阶段终止，"
    "不表示 API 失效；不会自动重试。"
)
SERVICE_REQUEST_REJECTED_PUBLIC_MESSAGE = (
    "模型服务拒绝了这次请求。请核对服务端模型名称、上下文窗口与请求设置，并查看"
    "服务端日志。软件的上下文预算不会自动扩展服务端窗口。当前诊断未确认具体拒绝"
    "原因；不会自动重试。"
)
_ORIGINAL_PUBLIC_ERROR = coordinator_module._public_error_message
_SERVICE_REQUEST_REJECTED = ContextVar("android_service_request_rejected", default=False)


def _public_error_message(code, fallback):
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
