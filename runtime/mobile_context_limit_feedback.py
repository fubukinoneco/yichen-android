"""Public Android failure text, selected before a new terminal intent is sealed."""
from __future__ import annotations

from contextvars import ContextVar
from functools import partial, wraps
from types import MethodType

from core.beichen_hub import coordinator as coordinator_module
from core.beichen_hub.coordinator import RunCoordinator
from core.beichen_hub.contracts import ModelFailureDiagnostic
from core.beichen_hub.errors import (
    HUB_AGENT_ACTIVE_TIME_EXCEEDED,
    HUB_AGENT_CONTEXT_LIMIT_EXCEEDED,
    HUB_AGENT_MODEL_BUDGET_EXCEEDED,
    HUB_AGENT_MODEL_FAILED,
    HUB_AGENT_MODEL_INVOCATION_UNCERTAIN,
    HUB_AGENT_PROTOCOL_INVALID,
    HUB_AGENT_TOOL_BUDGET_EXCEEDED,
    HUB_AGENT_TOOL_FAILURE_LIMIT,
    HUB_AGENT_TRANSCRIPT_LIMIT,
    HUB_CAPABILITY_EXECUTION_TIMEOUT,
    HUB_LLM_INVOCATION_TIMEOUT,
    HUB_LLM_OUTPUT_INVALID,
)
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
_MODEL_FAILURE = ContextVar("android_public_model_failure", default=None)
_CONTINUE_UNFINISHED = "请先确认哪些步骤已完成，再告诉我下一步；已完成的操作不用重做。"
_CHECK_UNCERTAIN = "请先核对已执行的操作，不要直接重做结果还没确认的写入。"
_MODEL_TIMEOUT = "模型在等待时限内没有给出完整回复，这次运行已停止。" + _CHECK_UNCERTAIN
_NO_FINAL = "没有收到可交付的回复，这次运行已停止。" + _CONTINUE_UNFINISHED
_FINAL_ERROR_DETAILS = {
    (HUB_AGENT_PROTOCOL_INVALID, "The final model output contained no public result."): _NO_FINAL,
    (HUB_AGENT_PROTOCOL_INVALID, "The final model output contained no public or internal result."): _NO_FINAL,
    (HUB_AGENT_PROTOCOL_INVALID, "A formal task requires a public terminal result for its outbox."): _NO_FINAL,
    (HUB_AGENT_PROTOCOL_INVALID, "The model output reached its token limit before a complete result."):
        "模型的回复达到了输出上限，本次没有生成完整结果。" + _CONTINUE_UNFINISHED,
    (HUB_LLM_OUTPUT_INVALID, "The completed chat result contained no actionable output."): _NO_FINAL,
}
_BUDGET_STOP_REASONS = {
    "The next lifecycle budget segment requires review.": "继续需要先审核运行额度。",
    "The lifecycle budget was stopped by the safety fuse.": "运行额度已触发安全停止。",
}
_TERMINAL_MESSAGES = {
    HUB_AGENT_ACTIVE_TIME_EXCEEDED: "这次运行已达到执行时限。" + _CONTINUE_UNFINISHED,
    HUB_AGENT_TOOL_FAILURE_LIMIT: "连续几批工具调用未能成功，这次运行已停止。"
        "请检查输入或所需权限，再说明要继续的步骤。",
    HUB_AGENT_TRANSCRIPT_LIMIT: "这次运行的工作记录已达到上限。请缩小下一步的范围。" + _CONTINUE_UNFINISHED,
    HUB_AGENT_MODEL_INVOCATION_UNCERTAIN: "上一次模型调用的结果无法确认，这次没有重新发起调用。"
        + _CHECK_UNCERTAIN,
    HUB_AGENT_PROTOCOL_INVALID: "执行流程出现异常，已停止继续执行。" + _CHECK_UNCERTAIN,
    HUB_CAPABILITY_EXECUTION_TIMEOUT: "工具在等待时限内未返回结果，后续操作已停止。" + _CHECK_UNCERTAIN,
    HUB_LLM_INVOCATION_TIMEOUT: _MODEL_TIMEOUT,
}


def _public_error_message(code, fallback):
    if (code, fallback) in _FINAL_ERROR_DETAILS:
        return _FINAL_ERROR_DETAILS[code, fallback]
    if code == "mobile.device_read.phone_progress_stalled":
        return ("我没能确认手机页面有新进展，已经停下了，没有继续盲目点击。"
                "你可以告诉我手机现在停在哪个界面，或者帮我点一下再继续。")
    if code == "mobile.device_read.accessibility_not_enabled":
        return ACCESSIBILITY_UNAVAILABLE_PUBLIC_MESSAGE
    if code == HUB_AGENT_CONTEXT_LIMIT_EXCEEDED:
        return CONTEXT_LIMIT_PUBLIC_MESSAGE
    if code == HUB_AGENT_MODEL_FAILED and (diagnostic := _MODEL_FAILURE.get()) is not None:
        if diagnostic.error_code == "QUEUE-003" and diagnostic.timeout_subtype is not None:
            return _MODEL_TIMEOUT
        if diagnostic.error_module == "REMOTE":
            if diagnostic.error_code == "REMOTE-002":
                return SERVICE_REQUEST_REJECTED_PUBLIC_MESSAGE
            return "模型服务没有返回完整、可用的回复，这次运行已停止。" + _CHECK_UNCERTAIN
    if code in {HUB_AGENT_MODEL_BUDGET_EXCEEDED, HUB_AGENT_TOOL_BUDGET_EXCEEDED}:
        # The Runner supplies fixed public reasons for the review and fuse outcomes.
        reason = _BUDGET_STOP_REASONS.get(fallback, "当前运行额度不足。")
        blocked = ("这批工具调用未获准执行。" if code == HUB_AGENT_TOOL_BUDGET_EXCEEDED
            else "这次没有继续调用模型。")
        next_step = (_CHECK_UNCERTAIN if fallback in _BUDGET_STOP_REASONS else _CONTINUE_UNFINISHED)
        return reason + blocked + next_step
    if code in _TERMINAL_MESSAGES:
        return _TERMINAL_MESSAGES[code]
    return _ORIGINAL_PUBLIC_ERROR(code, fallback)


def _install_coordinator(coordinator):
    if (type(coordinator) not in {RunCoordinator, MobileFormalRunCoordinator}
            or getattr(coordinator._fail_run, "__func__", None) is not RunCoordinator._fail_run
            or getattr(coordinator._time_out_run, "__func__", None) is not RunCoordinator._time_out_run):
        raise RuntimeError("mobile.context_feedback.coordinator_contract_changed")
    safe_error_binding = {"_public_error_message": (_ORIGINAL_PUBLIC_ERROR, _public_error_message)}
    method = _method_template(RunCoordinator._fail_run,
        expected_parameters=("self", "work", "code", "public_message", "internal_message",
            "model_failure_diagnostic"),
        replacements=safe_error_binding)
    time_out = _method_template(RunCoordinator._time_out_run,
        expected_parameters=("self", "work", "code", "public_message", "internal_message"),
        replacements=safe_error_binding)

    @wraps(method)
    def fail(self, work, *, code, public_message, internal_message, model_failure_diagnostic=None):
        if (code, internal_message) in _FINAL_ERROR_DETAILS:
            public_message = internal_message
        diagnostic = (model_failure_diagnostic
            if isinstance(model_failure_diagnostic, ModelFailureDiagnostic) else None)
        token = _MODEL_FAILURE.set(diagnostic)
        try:
            return method(self, work, code=code, public_message=public_message,
                internal_message=internal_message, model_failure_diagnostic=model_failure_diagnostic)
        finally:
            _MODEL_FAILURE.reset(token)

    fail.android_context_limit_feedback = True
    coordinator._fail_run = MethodType(fail, coordinator)
    coordinator._time_out_run = MethodType(time_out, coordinator)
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
