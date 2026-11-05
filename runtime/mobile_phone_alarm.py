"""One task-bound, standard Clock alarm request, never a future Beichen Run."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from functools import wraps
import json
import re
import threading
import time

from jsonschema import Draft202012Validator

from core.beichen_hub.authz import BeichenAuthorizationCapabilityPolicy
from core.beichen_hub.capabilities import registry, packages
from core.beichen_hub.capabilities.provider import CapabilityRegistration, ToolExecutionContext
from core.beichen_hub.contracts import (
    CapabilityAccessProfile, CapabilityDefinition, CapabilityExposureMode,
    CapabilityFailurePolicy, CapabilityPackage, CapabilityPolicyDecision,
    CapabilityPolicyOutcome, CapabilitySideEffect, ToolExecutionRequest, canonical_json_hash,
)
from core.beichen_hub.errors import HubRuntimeError, HUB_CAPABILITY_EXECUTION_UNCERTAIN
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from mobile_device_approval import assert_phone_confirmation, phone_confirmation_subject


ALARM_ID = "beichen.android.phone_alarm.set_alarm"
ALARM_NAME = "android_phone_alarm_set"
PACKAGE_ID = "beichen.behavior.android.phone_alarm"
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
GUIDANCE_CODES = frozenset({"none", "bring_yichen_foreground", "clock_application_settings",
    "install_or_enable_clock", "check_clock_app", "reinstall_alarm_permission"})
_SCHEMA = {"type": "object", "properties": {
    "hour": {"type": "integer", "minimum": 0, "maximum": 23},
    "minute": {"type": "integer", "minimum": 0, "maximum": 59},
    "weekdays": {"type": "array", "maxItems": 7, "uniqueItems": True,
        "items": {"type": "string", "enum": list(WEEKDAYS)}, "default": []},
    "label": {"type": "string", "maxLength": 120, "default": ""}},
    "required": ["hour", "minute"], "additionalProperties": False}
_VALIDATOR = Draft202012Validator(_SCHEMA)


class PhoneAlarmError(HubRuntimeError):
    def __init__(self, code, *, guidance="none"):
        value = "mobile.phone_alarm." + code
        super().__init__(value, value, details={"guidance_code": guidance})


def _arguments_valid(arguments):
    try:
        return (_VALIDATOR.is_valid(arguments) and type(arguments["hour"]) is int
            and type(arguments["minute"]) is int
            and not any(ord(char) < 32 or ord(char) == 127 for char in arguments.get("label", ""))
            and len(arguments.get("label", "").encode("utf-8")) <= 512)
    except (TypeError, KeyError, UnicodeError):
        return False


def install_phone_alarm_metadata():
    packages.D0_CAPABILITY_IDS = packages.D0_CAPABILITY_IDS | {ALARM_ID}
    original = registry.metadata_for_capability
    if getattr(original, "android_phone_alarm", False):
        return

    @wraps(original)
    def metadata(definition):
        if definition.capability_id != ALARM_ID:
            return original(definition)
        if (definition.side_effect != CapabilitySideEffect.WRITE
                or definition.canonical_action_ref != HardPermission.PROCESS_CONTROL.value):
            raise PhoneAlarmError("definition_changed")
        return {"package_id": PACKAGE_ID, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
            "access_profile": CapabilityAccessProfile.EFFECTFUL, "behavior_path": ("手机钟表闹铃", "set_alarm"),
            "canonical_action_ref": HardPermission.PROCESS_CONTROL.value, "prerequisite_kind": None,
            "foundational": True, "side_effect": CapabilitySideEffect.WRITE,
            "enabled": definition.enabled, "llm_callable": definition.llm_callable}

    metadata.android_phone_alarm = True
    if not any(item.package_id == PACKAGE_ID for item in registry.BECHEN_CAPABILITY_PACKAGES):
        registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES,
            CapabilityPackage(package_id=PACKAGE_ID, display_name="手机钟表闹铃",
                parent_package_id="beichen.behavior.information",
                description="Standard Android Clock request with current phone-operation authority. "
                    "Requests standard skip-UI handling, not a verified save. No Beichen schedule, arbitrary date, "
                    "application, Intent, URI, Clock database write or simulated Save click."))
    registry.metadata_for_capability = metadata


class AndroidPhoneAlarmPort:
    def __init__(self, native_call, *, cancel_call=None):
        if not callable(native_call) or cancel_call is not None and not callable(cancel_call):
            raise TypeError("phone alarm callbacks must be callable")
        self.native_call, self.cancel_call = native_call, cancel_call

    def invoke(self, arguments, *, auth_session_id, run_id, cancellation_check=None):
        if not _arguments_valid(arguments):
            raise PhoneAlarmError("arguments_invalid")

        def cancelled():
            try:
                return cancellation_check is not None and bool(cancellation_check())
            except Exception:
                return True

        def uncertain(code, guidance="check_clock_app"):
            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                "Clock may have received the request; inspect the Clock App and do not automatically retry.",
                details={"operation": "set_alarm", "error_code": code, "guidance_code": guidance})

        if cancelled():
            raise PhoneAlarmError("run_cancelled")
        finished = threading.Event()

        def watch():
            while not finished.wait(.05):
                if cancelled():
                    try:
                        self.cancel_call(auth_session_id, run_id)
                    except Exception:
                        pass
                    return

        if cancellation_check is not None and self.cancel_call is not None:
            threading.Thread(target=watch, daemon=True, name="android-alarm-cancel").start()
        try:
            raw = self.native_call(auth_session_id, run_id, json.dumps(arguments, ensure_ascii=False, separators=(",", ":")))
        except Exception:
            uncertain("native_unavailable")
        finally:
            finished.set()
        try:
            if not isinstance(raw, str) or len(raw.encode("utf-8")) > 4096:
                uncertain("native_result_invalid")
            result = json.loads(raw)
        except (ValueError, UnicodeError):
            uncertain("native_result_invalid")
        if not isinstance(result, dict):
            uncertain("native_result_invalid")
        if set(result) == {"status", "error_code", "guidance_code"} and result["status"] in {"failed", "uncertain"}:
            code, guidance = result["error_code"], result["guidance_code"]
            if (not isinstance(code, str) or not re.fullmatch(r"[a-z_]{1,64}", code)
                    or not isinstance(guidance, str) or guidance not in GUIDANCE_CODES):
                uncertain("native_result_invalid")
            if result["status"] == "uncertain":
                uncertain(code, guidance)
            raise PhoneAlarmError(code, guidance=guidance)
        expected = {"operation": "set_alarm", "request_status": "request_dispatched",
            "alarm_saved_verified": False, "ringing_verified": False, "clock_ui_requested": False,
            "skip_ui_requested": True,
            "hour": arguments["hour"], "minute": arguments["minute"],
            "weekdays": arguments.get("weekdays", []), "label": arguments.get("label", ""),
            "repeat_mode": "weekly" if arguments.get("weekdays") else "once_next_occurrence", "timezone": "device_local"}
        output = result.get("output")
        if (set(result) != {"status", "output"} or result["status"] != "succeeded" or output != expected
                or output.get("alarm_saved_verified") is not False or output.get("ringing_verified") is not False
                or output.get("clock_ui_requested") is not False or output.get("skip_ui_requested") is not True
                or type(output.get("hour")) is not int
                or type(output.get("minute")) is not int):
            uncertain("native_result_invalid")
        if cancelled():
            uncertain("run_cancelled_after_native")
        return output


@dataclass(frozen=True)
class _Admission:
    request: object
    root_event: object
    caller: object
    mode: str
    issued_at: float
    runtime_generation: int
    confirmation: object


class MobilePhoneAlarmAuthorizationPolicy:
    def __init__(self, provider, delegate):
        self.provider, self.delegate = provider, delegate

    def evaluate(self, request, definition, context):
        if definition.capability_id != ALARM_ID:
            return self.delegate.evaluate(request, definition, context)
        return self.provider.authorize(request, definition, context, admit=False)


class _Guard:
    def __init__(self, provider):
        self.provider = provider

    def evaluate(self, request, definition, context):
        return self.provider.authorize(request, definition, context, admit=True)


class _Handler:
    def __init__(self, provider):
        self.provider = provider

    def execute(self, arguments, context):
        provider = self.provider
        if not isinstance(context, ToolExecutionContext) or context.current_execution_id is None:
            raise PhoneAlarmError("execution_binding_invalid")
        with provider._lock:
            ticket = provider._admissions.pop(str(context.current_execution_id), None)
        if (ticket is None or time.monotonic() - ticket.issued_at > 90 or ticket.request.arguments != arguments
                or ticket.request.run_id != context.run_id or ticket.request.invocation_id != context.invocation_id
                or ticket.root_event != context.root_event or ticket.caller != context.governance_caller_binding
                or ticket.runtime_generation != context.runtime_generation or ticket.confirmation != context.confirmation_grant
                or ticket.mode == "human" and context.automatic_confirmation_approved is not False):
            raise PhoneAlarmError("execution_binding_invalid")
        with provider.host.identity.authenticated_operation():
            provider.assert_authority(ticket.request, provider.definition, context,
                mode=ticket.mode, require_confirmation=ticket.mode == "human")
            output = provider.port.invoke(arguments, auth_session_id=provider.scope.auth_session_id,
                run_id=str(context.run_id), cancellation_check=context.cancellation_check)
            try:
                provider.assert_authority(ticket.request, provider.definition, context,
                    mode=ticket.mode, require_confirmation=ticket.mode == "human")
            except Exception:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "Clock request was dispatched before authority changed; do not automatically repeat it.",
                    details={"operation": "set_alarm", "error_code": "authority_changed_after_action",
                        "guidance_code": "check_clock_app"}) from None
            return output


class MobilePhoneAlarmProvider:
    provider_id = "android_standard_phone_alarm"

    def __init__(self, host, port):
        self.host, self.scope, self.port = host, host.scope, port
        self._lock, self._admissions = threading.Lock(), OrderedDict()
        self._human_policy = BeichenAuthorizationCapabilityPolicy(
            effect_authorizer=lambda binding, permission: host.effect_authorizer.authorize_tool(binding, permission),
            beichen_effect_authorizer=lambda permission: host.effect_authorizer.authorize_beichen_tool(permission))
        self.definition = CapabilityDefinition(capability_id=ALARM_ID, llm_name=ALARM_NAME,
            description="手机闹铃：直接调用 android_phone_alarm_set 设置 Android 钟表应用的闹铃，"
                "不需要先构建能力或成熟工具，也不是创建北辰 schedule 或未来 Run。hour=0..23、minute=0..59，"
                "按设备当地时间；weekdays 缺省/空仅下一次，明确 mon..sun 非空数组表示每周重复，label 为标签。"
                "不支持任意日期、时间戳、时区转换、任意 App/Intent/URI；具体日期不得默认为支持。"
                "复用原 PROCESS_CONTROL 手机操作资格：真实北辰核心资格仍由原授权器判定；否则当前 native 核心管理员须逐次人工确认。"
                "必须易辰前台派发系统请求；宿主固定发送EXTRA_SKIP_UI=true，请钟表跳过中间确认并按参数设置，"
                "不模拟点击保存、不直接写钟表数据库。OEM仍可能显示界面。返回request_dispatched仅代表请求已交出，"
                "skip_ui_requested=true不是已保存证明，不能宣称已保存或必响；不确定时查看原钟表，不自动重提。",
            canonical_action_ref=HardPermission.PROCESS_CONTROL.value, side_effect=CapabilitySideEffect.WRITE,
            access_profile=CapabilityAccessProfile.EFFECTFUL, failure_policy=CapabilityFailurePolicy.STOP,
            timeout_seconds=10, input_schema=_SCHEMA)
        self.definitions = {"set_alarm": self.definition}

    def load(self):
        return () if self.port is None else (CapabilityRegistration(self.definition, _Handler(self), _Guard(self)),)

    def assert_authority(self, request, definition, context, *, mode=None, require_confirmation=False):
        projected = CapabilityDefinition.model_validate({**self.definition.model_dump(mode="python"),
            **registry.metadata_for_capability(self.definition)})
        if (self.port is None or not isinstance(request, ToolExecutionRequest) or not isinstance(context, ToolExecutionContext)
                or definition not in (self.definition, projected) or request.capability_id != ALARM_ID
                or request.llm_name != ALARM_NAME or request.run_id != context.run_id or request.invocation_id != context.invocation_id
                or request.arguments_hash != canonical_json_hash(request.arguments)
                or request.catalog_generation != context.catalog_snapshot.generation or request.catalog_hash != context.catalog_snapshot.catalog_hash
                or not _arguments_valid(request.arguments) or context.is_cancelled()):
            raise PhoneAlarmError("execution_binding_invalid")
        if self.host.scope != self.scope:
            raise PhoneAlarmError("scope_mismatch")
        if (self.host.app is None or self.host.app.runtime.lifecycle_status.value != "running"
                or context.runtime_generation != self.host.app.runtime.generation
                or request.runtime_generation != context.runtime_generation):
            raise PhoneAlarmError("runtime_generation_changed")
        self.host.governance.authorize(self.scope, action="mobile.phone_alarm")
        record = self.host.trusted_run(str(context.run_id), read_only=True)
        if (record.state.status.value != "running" or record.root_event != context.root_event
                or context.root_event is None or context.session != context.root_event.session
                or context.event_id != record.root_event.event_id or context.source != context.root_event.source
                or context.actor != context.root_event.actor):
            raise PhoneAlarmError("run_binding_invalid")
        state = self.host.governance.status()
        current_mode = "beichen" if state["beichen_core_enabled"] is True else "human"
        if mode is not None and mode != current_mode:
            raise PhoneAlarmError("authorization_changed")
        if current_mode == "beichen":
            if self.host.effect_authorizer.authorize_beichen_tool(HardPermission.PROCESS_CONTROL) is not True:
                raise PhoneAlarmError("phone_operation_permission_denied")
        else:
            binding, snapshot = context.governance_caller_binding, self.host.identity.status()
            if (binding is None or binding.run_id != context.run_id or binding.principal_id != state["person_id"]
                    or binding.permission_group_id != CORE_ADMIN_GROUP_ID or context.root_event.source.adapter != "native_frontend"
                    or context.root_event.actor.kind.value != "user" or context.root_event.actor.external_id != snapshot.get("native_principal_id")):
                raise PhoneAlarmError("trusted_human_required")
            if self._human_policy.evaluate(request, definition, context).outcome != CapabilityPolicyOutcome.ALLOW:
                raise PhoneAlarmError("phone_operation_permission_denied")
            if require_confirmation:
                assert_phone_confirmation(self.host, self.scope, request, context)
        return current_mode

    def authorize(self, request, definition, context, *, admit):
        try:
            with self.host.identity.authenticated_operation():
                mode = self.assert_authority(request, definition, context)
                confirmed = mode == "beichen"
                if mode == "human":
                    if context.automatic_confirmation_approved is not False:
                        raise PhoneAlarmError("trusted_core_confirmation_required")
                    if context.confirmation_grant is not None and context.confirmation_grant.tool_call_id == request.tool_call_id:
                        assert_phone_confirmation(self.host, self.scope, request, context)
                        confirmed = True
                if admit and confirmed:
                    now = time.monotonic()
                    with self._lock:
                        while self._admissions and (len(self._admissions) >= 128
                                or now - next(iter(self._admissions.values())).issued_at > 90):
                            self._admissions.popitem(last=False)
                        self._admissions[str(request.execution_id)] = _Admission(request.model_copy(deep=True),
                            context.root_event.model_copy(deep=True), context.governance_caller_binding, mode, now,
                            context.runtime_generation, context.confirmation_grant.model_copy(deep=True) if context.confirmation_grant else None)
            if mode == "human":
                return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.REQUIRE_CONFIRMATION,
                    code="mobile.phone_alarm.core_confirmation_required",
                    message="This one Clock request requires the current native human core administrator's informed approval.",
                    confirmation_subject=phone_confirmation_subject("set_alarm", request.arguments))
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.phone_alarm.authorization_unavailable"),
                message="Current phone-operation authority, native identity/Run or alarm arguments denied the request.")
