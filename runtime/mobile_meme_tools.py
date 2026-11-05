"""Android registrations for the shared beichen.memes capability contract."""
from __future__ import annotations

from functools import wraps

from core.beichen_hub.capabilities import packages, registry
from core.beichen_hub.capabilities.provider import CapabilityRegistration
from core.beichen_hub.contracts import (CapabilityAccessProfile, CapabilityDefinition,
    CapabilityExposureMode, CapabilityFailurePolicy, CapabilityPackage,
    CapabilityPolicyDecision, CapabilityPolicyOutcome, CapabilitySideEffect)
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from mobile_meme_library import MemeLibraryError


PACKAGE_ID = "beichen.behavior.communication.memes"
PREFIX = "beichen.memes."
_STRING = {"type": "string", "minLength": 1, "maxLength": 128}
_IDS = {"type": "array", "items": _STRING, "uniqueItems": True}
_TAGS = {**_IDS, "maxItems": 64}
_OPERATIONS = ["category.create", "category.update", "category.delete", "tag.create", "tag.update", "tag.delete", "tag.merge", "item.update", "item.trash", "item.restore", "item.delete", "command.update"]


def _schema(properties, required=None):
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


DEFINITIONS = [
    ("catalog", "仅为图库整理、检索失败/错误或明确找某张图片读取分类、受控标签和指令规范。普通表情表达使用已注入的完整词表与正文指令，不先读本工具。", _schema({}), CapabilitySideEffect.READ),
    ("query", "仅明确找某张图片或检索失败/错误时查询候选元数据，不预选、不发送。标签须全部满足。已有词表的普通表情表达直接写正文指令，无需本工具。", _schema({"meme_id": _STRING, "query": {"type": "string", "maxLength": 256}, "category_id": _STRING, "tag_ids": _IDS, "include_deleted": {"type": "boolean", "default": False}, "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 12}, "offset": {"type": "integer", "minimum": 0, "default": 0}}), CapabilitySideEffect.READ),
    ("inspect", "查看一张表情包元数据。当前视觉预览不可用，不会把查询结果发给用户。", _schema({"meme_id": _STRING}, ["meme_id"]), CapabilitySideEffect.READ),
    ("manage", "整理北辰本机图库。标签必须先建立；禁用或回收不参与新选图。永久删除只处理回收站，仍受现有确认和权限。", _schema({"operation": {"type": "string", "enum": _OPERATIONS}, "expected_revision": {"type": "integer", "minimum": 0}, "id": _STRING, "ids": _IDS, "name": {"type": "string", "minLength": 1, "maxLength": 80}, "category_id": _STRING, "tag_ids": _TAGS, "enabled": {"type": "boolean"}, "target_id": _STRING, "confirm": {"type": "boolean"}, "profile": _schema({key: {"type": "string", "minLength": 1, "maxLength": 24} for key in ("prefix", "category", "tags", "id", "separator")}, ["prefix", "category", "tags", "id", "separator"])}, ["operation", "expected_revision"]), CapabilitySideEffect.WRITE),
    ("import", "将当前触发消息的受管图片附件导入永久图库。只接受attachment_id，不接受路径或网址。", _schema({"attachment_id": _STRING, "name": {"type": "string", "minLength": 1, "maxLength": 80}, "category_id": _STRING, "tag_ids": _TAGS, "expected_revision": {"type": "integer", "minimum": 0}}, ["attachment_id", "name", "category_id", "expected_revision"]), CapabilitySideEffect.WRITE),
    ("send", "需要精确指定图片或原图时，向当前有效对话发送。普通表情表达直接用已注入的正文指令，不走catalog/query/send流程。每次正文输出最多1个表情包，动态指令和发送工具合计遵守。默认小版本，仅明确需要原图时选original；不是主动路由发送。返回prepared不代表已送达。", _schema({"meme_id": _STRING, "variant": {"type": "string", "enum": ["small", "original"], "default": "small"}, "idempotency_key": _STRING}, ["meme_id", "idempotency_key"]), CapabilitySideEffect.EXTERNAL),
]


def install_meme_metadata():
    original = registry.metadata_for_capability
    if getattr(original, "android_meme_tools", False):
        return
    specs = {name: (schema, effect) for name, _, schema, effect in DEFINITIONS}
    packages.D0_CAPABILITY_IDS = packages.D0_CAPABILITY_IDS | {PREFIX + name for name in specs}

    @wraps(original)
    def metadata(definition):
        name = definition.capability_id.removeprefix(PREFIX)
        if definition.capability_id != PREFIX + name or name not in specs:
            return original(definition)
        schema, effect = specs[name]
        if definition.llm_name != "beichen_memes_" + name or definition.input_schema != schema or definition.side_effect != effect:
            raise ValueError("Meme tool definition changed")
        return {"package_id": PACKAGE_ID, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
            "access_profile": CapabilityAccessProfile.ORDINARY if effect == CapabilitySideEffect.READ else CapabilityAccessProfile.EFFECTFUL,
            "behavior_path": ("沟通与外部交互", "查询表情包", name),
            "canonical_action_ref": definition.canonical_action_ref, "prerequisite_kind": None,
            "foundational": True, "side_effect": effect, "enabled": definition.enabled,
            "llm_callable": definition.llm_callable}

    metadata.android_meme_tools = True
    if not any(item.package_id == PACKAGE_ID for item in registry.BECHEN_CAPABILITY_PACKAGES):
        registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES,
            CapabilityPackage(package_id=PACKAGE_ID, display_name="查询表情包",
                parent_package_id="beichen.behavior.communication",
                description="按需查询、整理北辰表情包库；查询不发送，明确发送仍走当前对话。"))
    registry.metadata_for_capability = metadata


class _DeleteConfirmation:
    def evaluate(self, request, definition, context):
        if request.arguments.get("operation") == "item.delete":
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.REQUIRE_CONFIRMATION,
                confirmation_subject="永久删除所选回收站表情包", code="meme_delete_confirmation",
                message="永久删除图库原件，不影响已发送的会话历史。")
        return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)


class _Handler:
    def __init__(self, provider, name):
        self.provider, self.name = provider, name

    def execute(self, arguments, context):
        return self.provider.execute(self.name, arguments, context)


class MobileMemeProvider:
    provider_id = "beichen.memes"

    def __init__(self, host, library, *, send, import_attachment=None):
        self.host, self.scope, self.library = host, host.scope, library
        self.send, self.import_attachment = send, import_attachment

    def load(self):
        return tuple(CapabilityRegistration(definition=CapabilityDefinition(capability_id=PREFIX + name,
            llm_name="beichen_memes_" + name, description=description, package_id=PACKAGE_ID,
            input_schema=schema, strict=True, side_effect=effect, failure_policy=CapabilityFailurePolicy.CONTINUE,
            canonical_action_ref="workspace.write" if effect == CapabilitySideEffect.WRITE else None),
            handler=_Handler(self, name), guard=_DeleteConfirmation() if name == "manage" else None)
            for name, description, schema, effect in DEFINITIONS)

    def execute(self, name, arguments, context):
        try:
            if self.host.scope != self.scope or context.is_cancelled():
                raise MemeLibraryError("scope_changed")
            with self.host.identity.authenticated_operation():
                self.host.governance.authorize(self.scope, action=PREFIX + name)
                if name in {"manage", "import", "send"} and context.begin_effect() is not None:
                    raise MemeLibraryError("cancelled")
                if name == "catalog":
                    return self.library.catalog()
                if name == "query":
                    return self.library.query(arguments)
                if name == "inspect":
                    return {"status": "preview_unavailable",
                        "message": "当前工具只返回图片元数据，不自动向会话发送预览；可在人格设置的表情包库查看。",
                        **self.library.query({"meme_id": arguments["meme_id"], "include_deleted": True, "limit": 1})}
                if name == "manage":
                    return self.library.manage(arguments)
                if name == "import":
                    if self.import_attachment is None:
                        raise MemeLibraryError("attachment_unavailable")
                    return self.import_attachment(arguments, context)
                if name == "send":
                    return self.send(arguments, context)
        except MemeLibraryError as error:
            if error.outcome_unknown:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "表情库操作结果尚未确认，请先查看当前目录，不要自动重复提交。") from error
            raise HubRuntimeError(PREFIX + error.code, str(error)) from error
        except (ValueError, OSError) as error:
            raise HubRuntimeError(PREFIX + "invalid_request", str(error)) from error
        raise ValueError("unknown_meme_operation")
