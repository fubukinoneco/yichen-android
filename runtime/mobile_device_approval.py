"""Phone tool consent uses the original typed interaction and core authority.

This module does not mint a confirmation grant, store a password, enable an
Android permission, or resume a Run. The original Runner owns those grants.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import sys
import threading
import time
from uuid import uuid4

from core.beichen_hub.capabilities.provider import GovernanceCallerBinding
from core.beichen_hub.contracts import (
    ConfirmationGrant, InteractionDecision, InteractionKind,
    InteractionResponsePayload, utc_now,
)
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID


class PhoneApprovalError(RuntimeError):
    def __init__(self, code):
        self.code = "mobile.device_read." + code
        super().__init__(self.code)


def phone_consent_elapsed_seconds():
    """Android idle consent must expire during deep sleep, without wall-clock trust."""
    boot_clock = getattr(time, "CLOCK_BOOTTIME", None)
    if boot_clock is not None:
        try:
            return time.clock_gettime(boot_clock)
        except (AttributeError, OSError, ValueError):
            pass
    try:
        from java import jclass
        return jclass("android.os.SystemClock").elapsedRealtime() / 1000.0
    except (ImportError, AttributeError, RuntimeError):
        if sys.platform == "win32":
            # Host tests only. Android never falls back to a sleep-excluding clock.
            return time.monotonic()
        raise PhoneApprovalError("consent_clock_unavailable") from None


class PhoneControlConsent:
    """Process-only sliding consent. Callers must still prove live core authority."""

    IDLE_SECONDS = 600

    def __init__(self, *, clock=phone_consent_elapsed_seconds):
        self._clock, self._lock = clock, threading.Lock()
        self._binding, self._token, self._expires_at = None, None, 0.0

    def _active(self, binding):
        if binding != self._binding or self._clock() >= self._expires_at:
            self._binding, self._token, self._expires_at = None, None, 0.0
        return self._token

    def active(self, binding):
        with self._lock:
            return self._active(binding)

    def begin(self, binding):
        # Only a successfully consumed original human confirmation may call this.
        with self._lock:
            self._binding, self._token = binding, uuid4().hex
            self._expires_at = self._clock() + self.IDLE_SECONDS
            return self._token

    def refresh(self, binding, token):
        with self._lock:
            if token is None or self._active(binding) != token:
                raise PhoneApprovalError("core_confirmation_required")
            self._expires_at = self._clock() + self.IDLE_SECONDS


def phone_control_binding(host, scope, context):
    state, identity = host.governance.status(), host.identity.status()
    return (scope, context.runtime_generation, state["governance_revision"],
            state["person_id"], identity.get("native_principal_id"), state["beichen_core_enabled"])


_EXPLANATIONS = {
    "images_list": ("查找手机图片", "只列出 Android 当前授权范围内的图片名称，按页查找，不进行静默扫描。"),
    "image_read": ("读取手机图片", "只读取本任务已签发引用的一张图片缩略图。原视觉模型渠道及非本地授权仍独立复验。"),
    "directories_list": ("查看授权目录", "只列出用户已授权的文件目录，不扫描目录内容。"),
    "directory_browse": ("浏览文件目录", "只浏览本任务已签发引用的授权目录一页内容，不跨出授权范围。"),
    "document_read_text": ("读取文本文件", "只读取本任务已签发引用的一个 UTF-8 文本文件，最多 64 KiB，不修改文件。"),
    "document_read_text_page_v1": ("分页读取文本文件", "只无损分页读取本任务已签发引用的一个 UTF-8 文本文件，源文件仍最多 64 KiB；续页绑定当前任务、授权和源哈希，源变化明确拒绝，不保存正文快照或修改文件。"),
    "screenshot": ("截取当前手机屏幕", "读取当前手机屏幕的缩略图；可能包含其他应用的可见内容。受保护屏幕可被系统拒绝。"),
    "ui_observe": ("读取当前界面结构", "有界读取当前可访问界面的结构和文本，可能包含其他应用的可见内容；受限读取与非本地文本授权仍独立必需。"),
    "ui_action": ("操作当前界面目标", "使用本次界面观察返回的引用执行一次指定动作并读取后续界面结构；受限读取与非本地文本授权仍独立必需。动作回执不代表应用业务成功，未知效果不自动重试。"),
    "tap": ("点击手机屏幕", "在当前屏幕的指定相对位置点击一次，可能操作其他应用。不因未知结果自动重试。"),
    "swipe": ("滑动手机屏幕", "在当前默认显示屏上按指定起终点直线滑动一次，可向左、右、上、下滑动；坐标是包含系统栏的全屏比例，不是应用内部坐标。时长 100 至 2000 毫秒，默认 400 毫秒。可能操作其他应用，不因未知结果自动重试。"),
    "back": ("执行系统返回", "执行一次 Android 返回操作，可能退出当前页面。不因未知结果自动重试。"),
    "home": ("返回系统桌面", "执行一次 Android 返回桌面操作。不因未知结果自动重试。"),
    "recents": ("打开最近应用", "执行一次 Android 最近应用操作。不因未知结果自动重试。"),
    "input_text": ("向当前输入框插入短文本", "只在当前已聚焦的普通输入框光标或选区插入单行短文本，不覆盖已有全文、不读取原正文、不使用剪贴板，不按回车或提交；密码及明确敏感字段拒绝。请求交出不代表实际录入完成，未知效果不自动重试。"),
    "external_create_text": ("在授权目录新建文本文件", "只新建一个 UTF-8 .txt 文件，最多 64 KiB；不覆盖、追加、改名、移动或删除已有文件。未知或部分写入不自动重试。"),
    "set_alarm": ("交给钟表应用设置手机闹铃", "使用Android标准闹铃请求，固定请求钟表跳过中间确认并按参数设置（EXTRA_SKIP_UI=true），不模拟点击保存、不直接写钟表数据库；OEM仍可能显示界面。不创建北辰未来任务。空weekdays仅请求当地时间的下一次闹铃；非空weekdays表示按明确星期每周重复，不支持任意日期。请求已交出不等于闹铃已保存或会响，未知结果不自动重试。"),
}


def phone_operation(capability_id):
    from mobile_device_read_tools import IDS
    from mobile_phone_alarm import ALARM_ID
    if capability_id == ALARM_ID:
        return "set_alarm"
    return IDS.get(capability_id) if isinstance(capability_id, str) else None


def _phone_permission(operation):
    from mobile_device_read_tools import _permission
    from core.beichen_hub.governance.contracts import HardPermission
    return HardPermission.PROCESS_CONTROL if operation == "set_alarm" else _permission(operation)


def phone_confirmation_subject(operation, arguments, *, resource_name=None):
    """Bounded display data from the actual validated call, never model consent."""
    title, explanation = _EXPLANATIONS[operation]
    shown = dict(arguments)
    if operation == "swipe":
        from mobile_device_read_tools import SWIPE_DEFAULT_DURATION_MS
        shown.setdefault("duration_ms", SWIPE_DEFAULT_DURATION_MS)
    if operation == "external_create_text":
        text = shown.pop("text")
        shown["text_utf8_bytes"] = len(text.encode("utf-8"))
        shown["text_preview"] = text[:256]
        shown["text_preview_truncated"] = len(text) > 256
    details = ["核心管理员确认：" + title, explanation]
    if operation in {"tap", "swipe", "back", "home", "recents", "input_text", "ui_action"}:
        details.append("operation_description 是模型声明的目的，不是系统验证的应用业务语义。")
    if arguments.get("observe_after") is True:
        details.append("操作后将有界读取当前界面结构和文本；受限读取与非本地文本授权仍独立必需。观察和动作回执不代表应用业务成功。")
    if resource_name is not None:
        details.append("本任务引用名称：" + json.dumps(resource_name, ensure_ascii=False))
    if shown:
        details.append("实际参数：" + json.dumps(shown, ensure_ascii=False, separators=(",", ":")))
    from mobile_device_read_tools import CONTROL_OPERATIONS
    if operation in CONTROL_OPERATIONS:
        details.append("授权本机截图、点击、滑动、返回、主页、最近应用和普通焦点框短文本插入这一组屏幕操作；每次实际操作后续期至十分钟，不累加。连续十分钟未操作自动失效，下次需重新人工授权；身份、核心权限或运行环境变化也会失效。Android系统授权仍独立必需。")
    else:
        details.append("本次确认仅限这一个调用；Android 系统授权仍独立必需。")
    return "\n".join(details)


def _live_core_binding(host, run_id, permission):
    state = host.governance.status()
    projection = host.governance.project(CORE_ADMIN_GROUP_ID, state["person_id"])
    if (projection.get("status") != "resolved" or projection.get("administrative_identity") is not True
            or projection.get("governance_revision") != state["governance_revision"]):
        raise PhoneApprovalError("core_administrator_required")
    binding = GovernanceCallerBinding(run_id, state["person_id"], CORE_ADMIN_GROUP_ID, state["governance_revision"])
    if host.effect_authorizer.authorize_tool(binding, permission) is not True:
        raise PhoneApprovalError("restricted_data_denied")
    return binding


def assert_phone_confirmation(host, scope, request, context, *, accepted_event=None):
    """Check the original grant and the real trusted native acceptance event.

    CapabilityExecutor alone consumes the one-shot grant before adding its
    current_execution_id. An AI argument or an automatic-approval flag is not a
    substitute for a real human acceptance when Beichen core status is off.
    """
    grant = context.confirmation_grant
    if not isinstance(grant, ConfirmationGrant) or not callable(context.consume_confirmation_grant):
        raise PhoneApprovalError("core_confirmation_required")
    expected = {
        "run_id": request.run_id, "tool_call_id": request.tool_call_id,
        "capability_id": request.capability_id, "arguments_hash": request.arguments_hash,
        "catalog_generation": context.catalog_snapshot.generation,
        "catalog_hash": context.catalog_snapshot.catalog_hash,
        "work_mode_id": context.work_mode.definition.mode_id,
        "control_mode": context.control_mode, "session_id": context.root_event.session.session_id,
    }
    if any(getattr(grant, key) != value for key, value in expected.items()):
        raise PhoneApprovalError("confirmation_binding_invalid")
    host.governance.authorize(scope, action="mobile.device_read.confirmation")
    record = host.trusted_run(str(request.run_id), read_only=True)
    # Only the provider's completed-image proof passes a frozen real acceptance.
    # New operations always require the live trigger; a later confirmation must
    # not invalidate an already approved image awaiting its original projection.
    response = record.trigger_event if accepted_event is None else accepted_event
    payload = response.payload
    trusted = host.governance.trusted_host_scope(response.session.session_id)
    snapshot = host.identity.status()
    if (record.root_event != context.root_event or record.state.status.value != "running"
            or context.runtime_generation != host.app.runtime.generation
            or not isinstance(payload, InteractionResponsePayload)
            or payload.interaction_kind != InteractionKind.CONFIRMATION
            or payload.decision != InteractionDecision.ACCEPTED
            or payload.run_id != grant.run_id or payload.interaction_id != grant.interaction_id
            or response.session.session_id != context.root_event.session.session_id
            or response.source.adapter != "native_frontend"
            or response.actor.kind.value != "user"
            or response.actor.external_id != snapshot.get("native_principal_id")
            or response.actor.external_id != trusted["principal_id"]
            or response.source.metadata.get("beichen_trusted_host_scope") != trusted):
        raise PhoneApprovalError("trusted_core_confirmation_required")
    binding = _live_core_binding(host, request.run_id, _phone_permission(phone_operation(request.capability_id)))
    if (context.governance_caller_binding is None
            or context.governance_caller_binding.principal_id != binding.principal_id
            or context.governance_caller_binding.permission_group_id != CORE_ADMIN_GROUP_ID):
        raise PhoneApprovalError("core_administrator_required")
    return response


def _pending_phone(owner, run_id):
    record = owner.app.runtime_state.run_repository.get(run_id)
    pending = record.state.pending_interaction if record is not None else None
    operation = phone_operation(pending.metadata.get("capability_id")) if pending is not None else None
    return record, pending, operation


@contextmanager
def phone_interaction_authority(owner, *, run_id, interaction_id, kind, session_id, decision):
    """Wrap the bridge's original submit_interaction, not a new approve API.

    Other tools and ordinary input retain their existing rules. For a live
    phone-tool confirmation the currently authenticated *human core admin*
    must own the original local Run. Duplicate/stale/expired responses remain
    refused by the original Runtime and this pre-submit check.
    """
    _, pending, operation = _pending_phone(owner, run_id)
    if operation is None:
        yield False
        return
    host = owner.formal_host
    if host is None or host.app is not owner.app:
        raise PhoneApprovalError("authorization_unavailable")
    with host.identity.authenticated_operation():
        host.governance.authorize(host.scope, action="mobile.device_read.confirmation_response")

        def waiting():
            record, current, actual_operation = _pending_phone(owner, run_id)
            if (record is None or current is None or actual_operation != operation
                    or record.state.status.value != "waiting_for_confirmation"
                    or current.kind != InteractionKind.CONFIRMATION or kind != "confirmation"
                    or current.interaction_id != interaction_id
                    or decision not in {"accepted", "rejected", "cancelled"}
                    or session_id != record.root_event.session.session_id
                    or current.metadata.get("session_id") != session_id
                    or current.expires_at is None or utc_now() >= current.expires_at):
                raise PhoneApprovalError("confirmation_expired_or_mismatched")
            trusted_record = host.trusted_run(run_id, read_only=True)
            snapshot = host.identity.status()
            if (trusted_record.root_event != record.root_event
                    or trusted_record.state.status.value != "waiting_for_confirmation"
                    or trusted_record.state.pending_interaction is None
                    or trusted_record.state.pending_interaction.interaction_id != interaction_id
                    or trusted_record.state.pending_interaction.metadata != current.metadata
                    or record.root_event.source.adapter != "native_frontend"
                    or record.root_event.actor.kind.value != "user"
                    or record.root_event.actor.external_id != snapshot.get("native_principal_id")):
                raise PhoneApprovalError("trusted_human_required")
            return record

        waiting()
        _live_core_binding(host, run_id, _phone_permission(operation))
        waiting()
        yield True
        # The identity lock remains held through the trusted typed event submit.
        # Do not require the old waiting state here: a successful submit consumes it.
        host.governance.authorize(host.scope, action="mobile.device_read.confirmation_response")
        _live_core_binding(host, run_id, _phone_permission(operation))
