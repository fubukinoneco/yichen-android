"""Android-owned chart catalog and executable Sequence entry; no model calls."""
from __future__ import annotations

from functools import lru_cache, wraps
from importlib.resources import files
import json
import sqlite3

from core.beichen_hub.capabilities import registry
from core.beichen_hub.capabilities.provider import CapabilityRegistration
from core.beichen_hub.contracts import (AbilityProtocol, CapabilityAccessProfile, CapabilityDefinition,
    CapabilityExposureMode, CapabilityFailurePolicy, CapabilityPackage, CapabilitySideEffect,
    ProtocolBinding, ProtocolDisclosure, ProtocolInterfaceKind, ProtocolInterfaceRef,
    ProtocolNode, ProtocolNodeType)
from core.beichen_hub.errors import HubRuntimeError
from mobile_data_chart_guidance import COMMON_TEXT_FIELDS, REGISTRATION_GUIDE, STAGE_GUIDE


PACKAGE_ID = "beichen.behavior.data_chart"
PREFIX = "beichen.data_chart."
PROTOCOL_ID = "beichen.data_chart.design"
MAX_REQUEST_BYTES = 512 * 1024
MAX_RESULT_BYTES = 24 * 1024
MAX_CHARTS = 4
_ID = {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,63}$", "maxLength": 64,
    "description": "当前Run内自定的会话/图实例编号，例如chart_1或bars；不用点号。不是bar.general.v2这样的图类型标识。"}
_TEXT = {"type": "string", "minLength": 1, "maxLength": 8000}


@lru_cache(maxsize=1)
def chart_entry():
    return json.loads(files("mobile_data_chart_assets").joinpath("entry.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=32)
def chart_form(branch):
    item = next((item for item in chart_entry()["navigation"] if item["id"] == branch), None)
    if item is None:
        raise ValueError("unknown chart branch")
    return json.loads(files("mobile_data_chart_assets").joinpath(*item["form"].split("/")).read_text(encoding="utf-8"))


def _object(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


_BRANCH = {"type": "string", "enum": [item["id"] for item in chart_entry()["navigation"]],
    "description": "完整图类型叶子标识，例如bar.general.v2；使用导航首列值，不用bar/general展示路径。"}
_FIELD_DESCRIPTIONS = {"title": "图标题", "note_id": "来源笔记/说明材料编号", "audience": "图的读者",
    "question": "具体要解释的问题", "prototype": "可独立成立的讲解，包含理由、条件和未知，不能只写图标题",
    "object": "图中的对象；select已填则submit可省略继承，重填须逐字一致",
    "angle": "解释角度；select已填则submit可省略继承，重填须逐字一致",
    "purpose": "具体理解增益；select已填则submit可省略继承，重填须逐字一致",
    "source": "数据来源并明确实录、计划或模拟，不能捏造真实来源", "limits": "图不能证明什么或有意省略什么"}
_REGISTRATION = {**_object({"id": _ID, "branch": _BRANCH,
    "type": {"type": "string", "enum": [item["type"] for item in chart_entry()["navigation"]],
        "description": "快捷render的明确图型；submit通常省略继承，不与branch矛盾"},
    **{name: {**_TEXT, "description": _FIELD_DESCRIPTIONS[name]} for name in COMMON_TEXT_FIELDS},
    "note_version": {"type": "integer", "minimum": 1, "description": "说明材料的正整数版本，模板null须填写"},
    "semantics": {"type": "object", "description": "完整回答所选表单semanticFields的每个专属问题；未知应澄清，不填空值"},
    "data": {"type": "object", "description": "按所选表单dataContract填写；先form可读结构模板，不猜字段、不提供代码"}}, ("id",)),
    "description": REGISTRATION_GUIDE}
_REQUEST = {**_object({"session": _ID,
    "action": {"type": "string", "enum": ["navigate", "select", "submit", "exit", "form"],
        "description": "按request说明选择阶段：导航、选型、提交、退出或只读单型表单"},
    "branch": _BRANCH,
    "trigger": {"type": "string", "enum": ["teaching", "explicit_visual_request", "persistent_confusion"],
        "description": "navigate必填；教学、明确图示要求或已有解释仍不理解。所有类型均需need/trigger_evidence/expected_gain"},
    "need": {**_TEXT, "description": "navigate必填：要解决的具体理解需求"},
    "trigger_evidence": {**_TEXT, "description": "navigate必填：当前对话满足trigger的真实依据"},
    "expected_gain": {**_TEXT, "description": "navigate必填，对所有trigger适用：图相对纯文字的具体增益"},
    "confusion_evidence": {**_TEXT, "description": "persistent_confusion必填：已有解释后仍未理解的真实依据"},
    "single_insufficient": {**_TEXT, "description": "select多图必填：为何一张图不足；单图省略"},
    "reason": {**_TEXT, "description": "exit必填：退出不画图的理由"},
    "prior_explanation_refs": {"type": "array", "minItems": 1, "maxItems": 32, "items": _TEXT,
        "description": "persistent_confusion必填：当前对话中已有解释的引用，不新造证据"},
    "selection": {"type": "array", "minItems": 1, "maxItems": MAX_CHARTS,
        "description": "select必填。单图最小示例[{id:'bars',branch:'bar.general.v2'}]；多图才必须补各图角色字段。",
        "items": _object({"id": _ID, "branch": _BRANCH,
            **{name: _TEXT for name in ("object", "angle", "purpose")}}, ("id", "branch"))},
    "pairwise": {"type": "array", "maxItems": 6, "items": _object({"ids": {"type": "array", "minItems": 2,
        "maxItems": 2, "uniqueItems": True, "items": _ID}, "distinction": _TEXT}, ("ids", "distinction"))},
    "registrations": {"type": "array", "minItems": 1, "maxItems": MAX_CHARTS, "items": _REGISTRATION,
        "description": "submit必填：每个已选实例一份登记；沿select返回next_request模板填空，角色锁定字段可省略"}}, ("action", "session")),
    "description": STAGE_GUIDE}
SCHEMAS = {
    "design_stage": _object({"request": _REQUEST}, ("request",)),
    "render": _object({"request": {**_object({"session": _ID,
        "action": {"type": "string", "enum": ["form", "render"],
            "description": "form只读单型表单/模板，须branch；render或省略action直接生成，须完整registration。两者不自动发送"},
        "branch": _BRANCH, "registration": _REGISTRATION}, ("session",)),
        "description": "图型已知时先action=form+branch取得完整表单，填好返回模板再render；已有完整契约则直接render，无需额外三阶段。"}}, ("request",)),
    "send": _object({"chart_refs": {"type": "array", "minItems": 1, "maxItems": MAX_CHARTS,
        "uniqueItems": True, "items": {"type": "string", "pattern": "^chart_[0-9a-f]{32}$"}},
        "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128,
            "description": "当前Run内本次发送自定唯一键；同一次重试复用原键，不换键重复发图"}}, ("chart_refs", "idempotency_key")),
}
DESCRIPTIONS = {
    "design_stage": "图型未定用navigate→select→submit，按返回next_request填空；阶段条件见request说明。图型已知可用render的form→render，不重复完整导航。只生成PNG缓存引用，不发送。最多4图；绑定当前真实Run/对话，过期和未知结果不重建重放；披露超24KiB整体失败不截断。需发送时另读并调用beichen_data_chart_send。",
    "render": "图型已知的固定制图入口，工具内部不调用模型。先request={session:'chart_1',action:'form',branch:'bar.general.v2'}只读完整类型表单和模板，不占会话；填空后按next_call生成，已有完整材料可直接request={session,registration}。只生成PNG引用不发送、不自动保存到用户目录；成功重放不重画，未知不重试。需发送时另行调用beichen_data_chart_send。",
    "send": "显式将已生成chart_refs发送到当前真实Run的原对话，不能跨身份/授权代次/Run/对话借用引用。生成工具不会自行发送；北辰决定是否及何时调用本工具，可以先输出正常讲解再send，也可以send后继续讲解。idempotency_key在当前Run唯一，成功重放不重复加入附件队列；已过期缓存拒绝发送且不重新制图。返回prepared只表示附件已交原回复链，不表示已送达。",
}
EFFECTS = {name: CapabilitySideEffect.EXTERNAL if name == "send" else CapabilitySideEffect.WRITE for name in SCHEMAS}


def install_data_chart_metadata():
    original = registry.metadata_for_capability
    if getattr(original, "android_data_chart", False):
        return

    @wraps(original)
    def metadata(definition):
        name = definition.capability_id.removeprefix(PREFIX)
        if definition.capability_id != PREFIX + name or name not in SCHEMAS:
            return original(definition)
        if (definition.llm_name != "beichen_data_chart_" + name or definition.input_schema != SCHEMAS[name]
                or definition.side_effect != EFFECTS[name] or definition.canonical_action_ref is not None):
            raise ValueError("Android chart definition changed")
        return {"package_id": PACKAGE_ID + (".design" if name == "design_stage" else ".render"),
            "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
            "access_profile": CapabilityAccessProfile.EFFECTFUL, "behavior_path": ("数据图表",
                "设计与选型" if name == "design_stage" else "固定制图", name),
            "canonical_action_ref": None, "prerequisite_kind": None, "foundational": False,
            "side_effect": definition.side_effect, "enabled": definition.enabled, "llm_callable": definition.llm_callable}

    packages = (
        CapabilityPackage(package_id=PACKAGE_ID, display_name="数据图表", description="按需设计、固定生成与显式发送图表。生成不发送，不替代正文解释。"),
        CapabilityPackage(package_id=PACKAGE_ID + ".design", display_name="设计与选型", parent_package_id=PACKAGE_ID,
            description="完整导航、所选表单、提交生成；允许不用图。"),
        CapabilityPackage(package_id=PACKAGE_ID + ".render", display_name="固定制图", parent_package_id=PACKAGE_ID,
            description="数据图、文本两模式与独立标准表格及显式发送；不调用模型，不自动交付。"),
    )
    existing = {item.package_id: item for item in registry.BECHEN_CAPABILITY_PACKAGES}
    for item in packages:
        if item.package_id in existing and existing[item.package_id] != item:
            raise ValueError("Android chart package conflict")
    registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES,
        *(item for item in packages if item.package_id not in existing))
    metadata.android_data_chart = True
    registry.metadata_for_capability = metadata


class _Handler:
    def __init__(self, provider, name):
        self.provider, self.name = provider, name

    def execute(self, arguments, context):
        return self.provider.execute(self.name, arguments, context)


class MobileDataChartProvider:
    provider_id = "android_data_chart"

    def __init__(self, owner, *, files=None, store=None):
        from mobile_data_chart_runtime import MobileDataChartRuntime
        self.runtime = None
        self.storage_error = None
        try:
            self.runtime = MobileDataChartRuntime(owner, files=files, store=store)
        except (sqlite3.Error, OSError) as error:
            # A damaged optional chart store is unavailable, not an excuse to
            # replace its material or prevent the original conversation owner.
            self.storage_error = type(error).__name__

    def load(self):
        return tuple(CapabilityRegistration(definition=CapabilityDefinition(capability_id=PREFIX + name,
            llm_name="beichen_data_chart_" + name, description=DESCRIPTIONS[name], input_schema=schema,
            package_id=PACKAGE_ID + (".design" if name == "design_stage" else ".render"), strict=False,
            side_effect=EFFECTS[name], timeout_seconds=150,
            failure_policy=CapabilityFailurePolicy.CONTINUE), handler=_Handler(self, name))
            for name, schema in SCHEMAS.items())

    def execute(self, name, arguments, context):
        if self.runtime is None or self.storage_error is not None:
            raise HubRuntimeError("mobile.data_chart.storage_unavailable", "Chart storage is unavailable; no source was overwritten.", retryable=False)
        try:
            return self.runtime.execute(name, arguments, context)
        except (sqlite3.Error, OSError) as error:
            self.storage_error = type(error).__name__
            from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN
            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                "Chart storage outcome is unconfirmed. Do not redraw or resend; the source was not replaced.", retryable=False) from error

    def abandon_run(self, run_id):
        if self.runtime is not None:
            try:
                self.runtime.abandon_run(run_id)
            except (sqlite3.Error, OSError) as error:
                self.storage_error = type(error).__name__

    def maintenance(self):
        if self.runtime is not None and self.storage_error is None:
            try:
                self.runtime.maintenance()
            except Exception as error:
                # Existing owner maintenance must continue even if this
                # optional progress database becomes unavailable.
                self.storage_error = type(error).__name__

    def close(self):
        if self.runtime is not None:
            try:
                self.runtime.close()
            except (sqlite3.Error, OSError) as error:
                self.storage_error = type(error).__name__


def data_chart_protocol():
    entry = chart_entry()
    return AbilityProtocol(protocol_id=PROTOCOL_ID, protocol_name=entry["name"], version="0.2.3",
        description=entry["description"] + " 调用前先精读本能力及依赖工具beichen.data_chart.design_stage；仅阅读能力不会自动披露依赖。图型已知可直接精读render并读取其form。",
        disclosure=ProtocolDisclosure.CORE, entry_node="disclose",
        nodes=[ProtocolNode(node_id="disclose", node_type=ProtocolNodeType.TOOL, title="按会话阶段披露",
            interface_ref=ProtocolInterfaceRef(kind=ProtocolInterfaceKind.TOOL, ref_id=PREFIX + "design_stage"),
            metadata={"tool_argument_bindings": {"request": {"context_key": "request"}}}),
            ProtocolNode(node_id="output", node_type=ProtocolNodeType.OUTPUT, title="返回本阶段材料")],
        bindings=[ProtocolBinding(from_node="disclose", to_node="output")],
        when_to_use="数据图/流程图沿原条件按需使用；文本作图仅在明确需要文字转图、图片总结或长图阅读稿时使用，标准表格独立并列。",
        when_not_to_use="普通文本回答直接回复，不自动转图；不改写已成稿正文，不做复合图/嵌图，不伪造文章时间；进入后仍可exit。",
        output_contract="三阶段完整导航、所选登记表与可填模板、固定生成PNG引用。先补全真实事实再提交；生成不发送，发送由独立工具明确决定。正常对话只讲解释和必要澄清，不逐字段播报内部试错。",
        repair_notes="执行前先通过beichen_describe_capability精读本能力定义与beichen.data_chart.design_stage工具，两者缺一不可；已读当前定义无需反复描述。能力披露不自动授予依赖工具，不绕过D2。阶段条件见本能力input_schema.request说明；按每次next_request填空。生成后仅需发送时另读并调用beichen.data_chart.send。输入错误按issues一次修正，不盲换session。",
        tags=["android", "education", "visual-explanation"],
        metadata={"publication": "android_data_chart_v1", "model_calls": False,
            "input_schema": _object({"request": _REQUEST}, ("request",)),
            "generation_sends": False, "maintenance_owner": "android_data_chart"})
