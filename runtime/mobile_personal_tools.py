"""Real registry tools for personal content, with exact human-only write consent."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
import hashlib
import json
from pathlib import Path
import threading
import time
from uuid import uuid4

from jsonschema import Draft202012Validator
from core.beichen_hub.capabilities import packages, registry
from core.beichen_hub.capabilities.execution_evidence import ToolEffectReceipt
from core.beichen_hub.capabilities.provider import CapabilityHandlerResult, CapabilityRegistration, ToolExecutionContext
from core.beichen_hub.contracts import (CapabilityAccessProfile, CapabilityDefinition,
    CapabilityExposureMode, CapabilityPackage, CapabilityPolicyDecision, CapabilityPolicyOutcome,
    CapabilitySideEffect, InteractionDecision, InteractionKind, InteractionResponsePayload,
    ToolExecutionRequest, canonical_json_hash)
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID
from mobile_personal_tools_content import build_mutation, read_planning, read_profile
from mobile_personal_tools_schema import PACKAGE, PREFIX, TOOLS, WRITE_IDS
from mobile_tool_result_budget import fit_text_result
from planning_domain import PlanningError


class PersonalToolError(HubRuntimeError):
    def __init__(self, message, code="request_denied"):
        super().__init__("mobile.personal." + code, message)


def install_personal_tool_metadata():
    original = registry.metadata_for_capability
    if getattr(original, "android_personal_tools", False):
        return
    packages.D0_CAPABILITY_IDS = packages.D0_CAPABILITY_IDS | {PREFIX + name for name in TOOLS}

    @wraps(original)
    def metadata(definition):
        name = definition.capability_id.removeprefix(PREFIX)
        if definition.capability_id != PREFIX + name or name not in TOOLS:
            return original(definition)
        expected = TOOLS[name]
        if definition.llm_name != expected[0] or definition.side_effect != expected[2]:
            raise PersonalToolError("个人工作区工具定义不匹配。")
        return {"package_id": PACKAGE, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
                "access_profile": CapabilityAccessProfile.EFFECTFUL if definition.side_effect == CapabilitySideEffect.WRITE
                else CapabilityAccessProfile.ORDINARY, "behavior_path": ("个人资料与计划", name),
                "canonical_action_ref": None, "prerequisite_kind": None, "foundational": True,
                "side_effect": definition.side_effect, "enabled": definition.enabled,
                "llm_callable": definition.llm_callable}

    metadata.android_personal_tools = True
    if not any(item.package_id == PACKAGE for item in registry.BECHEN_CAPABILITY_PACKAGES):
        registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES,
            CapabilityPackage(package_id=PACKAGE, display_name="个人资料与计划",
                parent_package_id="beichen.behavior.information",
                description="读取当前主人的个人资料、日程、任务和账目；明确询问并取得用户确认后帮助新增。"
                "不是北辰自己的自动执行任务；北辰执行安排仍走原自动任务。资料只读，不返回身份凭据。"))
    registry.metadata_for_capability = metadata


def _human_words(arguments):
    labels = {"kind": "类型", "title": "标题", "date": "日期", "end_date": "最后一天",
              "start_time": "开始时间", "end_time": "结束时间", "time_zone": "时区", "notes": "备注",
              "nodes": "任务及子任务", "body": "内容", "parent": "上级序号（从0起）",
              "type": "收支类型", "amount": "金额", "currency": "币种", "category": "分类"}
    def project(value):
        if isinstance(value, dict):
            return {labels[key]: ({"event": "日程", "task": "任务", "income": "收入", "expense": "支出"}.get(item, item)
                    if key in {"kind", "type"} else project(item)) for key, item in value.items()}
        if isinstance(value, list):
            return [project(item) for item in value]
        return value
    return json.dumps(project(arguments), ensure_ascii=False, indent=2)


@dataclass
class _Page:
    binding: tuple
    arguments: dict
    text: str
    offset: int
    cursor: str | None
    change_cursor: int
    issued: float
    response: dict | None = None


class _Tool:
    def __init__(self, provider, name):
        self.provider, self.name = provider, name

    def evaluate(self, request, definition, context):
        return self.provider.authorize(self.name, request, definition, context)

    def execute(self, arguments, context):
        return self.provider.execute(self.name, arguments, context)


class MobilePersonalToolsProvider:
    provider_id = "android_personal_workspace"

    def __init__(self, host, root, planning, *, personal_context=None):
        self.host, self.scope, self.root, self.planning = host, host.scope, Path(root), planning
        self.personal_context = personal_context
        self._lock, self._admissions, self._pages = threading.RLock(), OrderedDict(), OrderedDict()

    def load(self):
        return tuple(CapabilityRegistration(definition=CapabilityDefinition(capability_id=PREFIX + name,
            llm_name=spec[0], description=spec[3], input_schema=spec[1], side_effect=spec[2]),
            handler=_Tool(self, name), guard=_Tool(self, name)) for name, spec in TOOLS.items())

    def _authority(self, context, *, writing=False):
        if (not isinstance(context, ToolExecutionContext) or context.is_cancelled()
                or self.host.scope != self.scope or self.host.app is None
                or self.host.app.runtime.lifecycle_status.value != "running"
                or context.runtime_generation != self.host.app.runtime.generation):
            raise PersonalToolError("当前身份或运行已变化，请重新操作。", "scope_changed")
        self.host.governance.authorize(self.scope, action="personal.write" if writing else "personal.read")
        record = self.host.trusted_run(str(context.run_id), read_only=True)
        if record.root_event != context.root_event or record.state.status.value != "running":
            raise PersonalToolError("当前请求不属于正在运行的对话。", "run_changed")
        if writing:
            root, snapshot = context.root_event, self.host.identity.status()
            state = self.host.governance.status()
            principal = self.host.governance.project(CORE_ADMIN_GROUP_ID, state["person_id"])
            trusted = self.host.governance.trusted_host_scope(root.session.session_id)
            if (root.source.adapter != "native_frontend" or root.actor.kind.value != "user"
                    or root.actor.external_id != snapshot.get("native_principal_id")
                    or root.actor.external_id != trusted["principal_id"]
                    or root.source.metadata.get("beichen_trusted_host_scope") != trusted
                    or principal.get("status") != "resolved" or principal.get("administrative_identity") is not True
                    or principal.get("governance_revision") != state["governance_revision"]):
                raise PersonalToolError("个人计划写入须由本机主人提出并确认；北辰自己的执行安排请用自动任务。", "human_required")
        return record

    def _confirmation(self, request, context):
        record = self._authority(context, writing=True)
        grant = context.confirmation_grant
        fields = {"run_id": request.run_id, "tool_call_id": request.tool_call_id,
                  "capability_id": request.capability_id, "arguments_hash": request.arguments_hash,
                  "catalog_generation": request.catalog_generation, "catalog_hash": request.catalog_hash,
                  "work_mode_id": context.work_mode.definition.mode_id, "control_mode": context.control_mode,
                  "session_id": context.root_event.session.session_id}
        if (context.automatic_confirmation_approved or grant is None
                or not callable(context.consume_confirmation_grant)
                or any(getattr(grant, key, None) != value for key, value in fields.items())):
            raise PersonalToolError("必须由用户确认这份具体内容，不能由北辰代替确认。", "human_confirmation_required")
        response = record.trigger_event
        payload, trusted = response.payload, self.host.governance.trusted_host_scope(response.session.session_id)
        if (not isinstance(payload, InteractionResponsePayload) or payload.interaction_kind != InteractionKind.CONFIRMATION
                or payload.decision != InteractionDecision.ACCEPTED or payload.run_id != grant.run_id
                or payload.interaction_id != grant.interaction_id
                or response.session.session_id != context.root_event.session.session_id
                or response.source.adapter != "native_frontend" or response.actor.kind.value != "user"
                or response.actor.external_id != self.host.identity.status().get("native_principal_id")
                or response.actor.external_id != trusted["principal_id"]
                or response.source.metadata.get("beichen_trusted_host_scope") != trusted):
            raise PersonalToolError("用户确认的来源或内容不匹配，请重新确认。", "confirmation_changed")

    def authorize(self, name, request, definition, context):
        try:
            spec, writing = TOOLS[name], PREFIX + name in WRITE_IDS
            if (not isinstance(request, ToolExecutionRequest) or request.capability_id != PREFIX + name
                    or definition.capability_id != request.capability_id or request.llm_name != spec[0]
                    or definition.input_schema != spec[1] or definition.side_effect != spec[2]
                    or request.arguments_hash != canonical_json_hash(request.arguments)
                    or request.invocation_id != context.invocation_id or request.run_id != context.run_id
                    or request.catalog_hash != context.catalog_snapshot.catalog_hash
                    or request.catalog_generation != context.catalog_snapshot.generation
                    or not Draft202012Validator(spec[1]).is_valid(request.arguments)):
                raise PersonalToolError("参数不完整或工具定义已变化，请重新读取工具说明。")
            with self.host.identity.authenticated_operation():
                self._authority(context, writing=writing)
                if not writing:
                    return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
                if self.planning is None or self.planning._scope != self.scope:
                    raise PersonalToolError("当前个人计划不可用。")
                if len(json.dumps(request.arguments, ensure_ascii=False).encode("utf-8")) > 65_536:
                    raise PersonalToolError("本次待确认内容过长，请精简后再提交。")
                mutation = "personal-" + hashlib.sha256((str(request.run_id) + ":" + str(request.tool_call_id)).encode()).hexdigest()
                command = build_mutation(self.planning, self.scope, name, request.arguments, mutation)
                grant = context.confirmation_grant
                if grant is not None and grant.tool_call_id == request.tool_call_id:
                    self._confirmation(request, context)
                    with self._lock:
                        now = time.monotonic()
                        while self._admissions and (len(self._admissions) >= 64
                                or now - next(iter(self._admissions.values()))[2] > 120):
                            self._admissions.popitem(last=False)
                        self._admissions[str(request.execution_id)] = (request.model_copy(deep=True), command, now)
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.REQUIRE_CONFIRMATION,
                code="mobile.personal.human_confirmation_required", message="确认后才会保存，目前尚未写入；请用户核对，不得自行批准。",
                confirmation_subject="确认后才会保存，目前尚未写入。请核对以下日期、金额和任务层级：\n" + _human_words(request.arguments)
                    + "\n这里只保存你的个人安排或账目，不会启动北辰自动执行。")
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.personal.arguments_invalid"),
                message=error.message if isinstance(error, PersonalToolError) else str(error)
                if isinstance(error, (ValueError, PlanningError)) else "当前个人资料或计划读取权限不可用。")

    def _page(self, arguments, context):
        if self.planning is None:
            raise PersonalToolError("当前个人计划不可用。")
        binding = (str(context.run_id), self.scope, context.runtime_generation)
        query = {key: value for key, value in arguments.items() if key != "continuation"}
        now = time.monotonic()
        with self._lock:
            for key, value in tuple(self._pages.items()):
                if now - value.issued > 600:
                    del self._pages[key]
            token = arguments.get("continuation")
            page = self._pages.get(token) if token else None
            if token and (page is None or page.binding != binding or page.arguments != query):
                raise PersonalToolError("继续读取已失效，请按原范围重新查询。")
        if page is None:
            text, cursor, revision = read_planning(self.planning, self.scope, query)
            page = _Page(binding, query, text, 0, cursor, revision, now)
        if self.planning.change_snapshot(self.scope)["change_cursor"] != page.change_cursor:
            raise PersonalToolError("内容已经变化，请重新查询，避免混用新旧内容。")
        if page.response is not None:
            return page.response
        if page.offset == len(page.text) and page.cursor:
            text, cursor, revision = read_planning(self.planning, self.scope, query, page.cursor)
            if revision != page.change_cursor:
                raise PersonalToolError("内容已经变化，请重新查询。")
            page = _Page(binding, query, text, 0, cursor, revision, now)
        remaining, next_token = page.text[page.offset:], "personal-page-" + uuid4().hex
        output = fit_text_result(remaining, lambda text: {"内容": text,
            "继续读取": next_token if len(text) < len(remaining) or page.cursor else None})
        if output["继续读取"] is not None:
            following = _Page(binding, query, page.text, page.offset + len(output["内容"]),
                              page.cursor, page.change_cursor, now)
            with self._lock:
                # Continuation state is bounded; no private content survives owner shutdown.
                while len(self._pages) >= 8:
                    self._pages.popitem(last=False)
                self._pages[next_token] = following
        page.response = output
        if token:
            with self._lock:
                self._pages[token] = page
        return output

    def execute(self, name, arguments, context):
        with self.host.identity.authenticated_operation():
            writing = PREFIX + name in WRITE_IDS
            self._authority(context, writing=writing)
            if context.current_execution_id is None:
                raise PersonalToolError("工具必须通过正常执行入口调用。")
            if not writing:
                output = read_profile(self.root, self.host.identity.status()) if name == "profile.read" else self._page(arguments, context)
                if name == "profile.read" and self.personal_context is not None:
                    current = self.personal_context(self.scope.auth_session_id)
                    if current is not None:
                        output.update(current)
                self._authority(context)
                return CapabilityHandlerResult(output=output)
            with self._lock:
                entry = self._admissions.pop(str(context.current_execution_id), None)
            if entry is None or arguments != entry[0].arguments or time.monotonic() - entry[2] > 120:
                raise PersonalToolError("确认未生效或内容已经变化，请重新确认。", "not_admitted")
            request, (operation, payload), _ = entry
            self._confirmation(request, context)
            if context.begin_effect() is not None:
                raise PersonalToolError("操作已取消，没有提交。", "cancelled")
            try:
                result = self.planning.invoke(self.scope, "planning." + operation, payload)
            except PlanningError as error:
                if error.code == "planning.effect_uncertain":
                    lookup = "task.tree.operation.get" if operation == "task.tree.create" else (
                        "finance.operation.get" if operation == "finance.record.create" else "operation.get")
                    try:
                        result = self.planning.invoke(self.scope, "planning." + lookup,
                                                      {"mutation_id": payload["mutation_id"]})
                        if result.get("receipt") is None:
                            raise ValueError("receipt_not_visible")
                    except Exception as unavailable:
                        raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                            "保存结果尚未确认，请先查看个人计划，不要自动重复新增。") from unavailable
                else:
                    raise PersonalToolError("没有保存成功：" + error.code, "save_failed") from error
            except Exception as error:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "保存结果尚未确认，请先查看个人计划，不要自动重复新增。") from error
            receipt = result["receipt"]
            output = {"结果": "已保存", "内容": json.loads(_human_words(arguments))}
            return CapabilityHandlerResult(output=output, effect_receipt=ToolEffectReceipt(
                receipt_id="personal:" + payload["mutation_id"], owner_id=self.provider_id,
                effect_identity="personal:" + payload["mutation_id"],
                committed_at=datetime.fromtimestamp(receipt["committed_at_unix_ms"] / 1000, timezone.utc),
                result_ref="personal:" + payload["mutation_id"], result_hash=canonical_json_hash(output)))
