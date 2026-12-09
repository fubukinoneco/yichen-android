"""Release-owned note Skill and the exact Android tool package schema."""

from functools import wraps
from importlib import resources
import json

from core.beichen_hub.capabilities import registry
from core.beichen_hub.contracts import (
    AbilityProtocol, CapabilityAccessProfile, CapabilityDefinition, CapabilityExposureMode,
    CapabilityFailurePolicy, CapabilityPackage, CapabilitySideEffect, ProtocolDisclosure, ProtocolNode,
    ProtocolNodeType,
)
from core.beichen_hub.governance.contracts import HardPermission
from mobile_note_drafts import EXPORT_SCHEMA


SKILL_ID = "beichen.notes.organize"
PACKAGE_ID = "beichen.tools.notes"
PREFIX = "beichen.notes."
INSPECT_ID = PREFIX + "inspect"
READ_PAGE_ID = PREFIX + "read_page"
EXPORT_ID = PREFIX + "export"
CONTENT_TYPE = "android.journal.organize.v1"
SOURCE_MODULE = "user.journal"
SOURCE_LABEL = "日志 · AI 整理"
IMAGE_MARKER = "android_journal_page_once"
PAGE_ID_PATTERN = "^[0-9a-f]{32}$"
ATTACHMENT_ID_PATTERN = "^att_[0-9a-f]{32}$"
MAX_CHAT_NOTE_PAGES = 64
_COORDINATE = {"type": "number", "minimum": 0, "maximum": 1}


def _object(properties, *required):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _definition(identifier, description, schema, *, write=False):
    return CapabilityDefinition(
        capability_id=identifier, llm_name=identifier.replace(".", "_"), description=description,
        input_schema=schema, strict=False, package_id=PACKAGE_ID, foundational=False,
        exposure_mode=CapabilityExposureMode.DISCOVERABLE,
        access_profile=CapabilityAccessProfile.EFFECTFUL if write else CapabilityAccessProfile.ORDINARY,
        side_effect=CapabilitySideEffect.WRITE if write else CapabilitySideEffect.READ,
        canonical_action_ref=HardPermission.WORKSPACE_WRITE.value if write else None,
        timeout_seconds=90 if write else 50,
        failure_policy=CapabilityFailurePolicy.CONTINUE,
    )


DEFINITIONS = {
    item.capability_id: item for item in (
        _definition(INSPECT_ID,
            "列出本次整理范围和输出格式。日志阅读页已选页；本机普通聊天默认取本次任务已发送的图，也可用 latest_images 选择本窗最近 N 图，或用 attachment_ids 明确指定本窗已发送图。宿主按发送顺序锁定选页。用 next_index 续读清单；不接受路径或其他窗口。",
            {**_object({"index": {"type": "integer", "minimum": 0, "maximum": 255},
                "latest_images": {"type": "integer", "minimum": 1, "maximum": MAX_CHAT_NOTE_PAGES},
                "attachment_ids": {"type": "array", "minItems": 1, "maxItems": MAX_CHAT_NOTE_PAGES,
                    "uniqueItems": True, "items": {"type": "string", "pattern": ATTACHMENT_ID_PATTERN}}}),
                "not": {"required": ["latest_images", "attachment_ids"]}}),
        _definition(READ_PAGE_ID,
            "读本 Run 中已选择的 page_id。文字返回原文，按 next_offset 续读；图片每次只取一页，实际像素投影到下一模型请求。小字通过同页 region 的原页 0-1 归一化坐标读局部高分辨率，先看整页再定位；每次模型工具批次最多一张图片。queued_for_model、页号或尺寸不表示你已经收到图片。视觉不可用不回退 OCR。",
            _object({"page_id": {"type": "string", "pattern": PAGE_ID_PATTERN},
                "offset": {"type": "integer", "minimum": 0, "maximum": 81920},
                "region": _object(dict.fromkeys(("left", "top", "right", "bottom"), _COORDINATE),
                    "left", "top", "right", "bottom"),
                "max_edge": {"type": "integer", "minimum": 256, "maximum": 2048}}, "page_id")),
        _definition(EXPORT_ID,
            "在当前已授权工作区 beichendata/documents 新建正式文档，不接受路径或覆盖。普通聊天格式为 DOCX，日志格式在阅读页预选。完整取材后提交 blocks；自审另用 review_items，不能同次提交两类。只有读回核验回执表示保存；结果未知不得重复提交。",
            EXPORT_SCHEMA, write=True),
    )
}


def _note_organizing_protocol(*, file, version, disclosure, when, when_not):
    entry = resources.files("mobile_official_skills").joinpath("note-organizing", file)
    header, front, body = entry.read_text(encoding="utf-8").split("---\n", 2)
    metadata = json.loads(front)
    if header or metadata["name"] != "note-organizing" or metadata["metadata"]["yichen-skill"] != SKILL_ID:
        raise ValueError("Official note-organizing Skill metadata mismatch")
    body = body.strip()
    return AbilityProtocol(protocol_id=SKILL_ID, protocol_name="日志整理", version=version,
        description=metadata["description"], disclosure=disclosure, entry_node="task",
        nodes=[ProtocolNode(node_id="task", node_type=ProtocolNodeType.OUTPUT, title="日志整理三层任务说明",
            instruction=body, metadata={"argument_bindings": {"instructions": {"literal": body},
                "tool_package_id": {"literal": PACKAGE_ID}}})],
        allowed_node_types=(ProtocolNodeType.OUTPUT,),
        when_to_use=when, when_not_to_use=when_not,
        output_contract="只返回指南与专用工具目录，不发起新任务、不调用模型、不授予权限。",
        metadata={"input_schema": _object({}), "model_calls": False}, tags=["journal", "notes", "android"])


def note_organizing_protocol():
    return _note_organizing_protocol(file="SKILL.md", version="1.1.0", disclosure=ProtocolDisclosure.CORE,
        when="本机普通聊天要求整理该对话已发送的手写图，或手机日志阅读页发起 AI 整理。",
        when_not="通用文件转换、相册扫描、任意路径、其他对话或外部群聊材料。")


def previous_note_organizing_protocol():
    return _note_organizing_protocol(file="history-1.0.0.md", version="1.0.0", disclosure=ProtocolDisclosure.ON_REQUEST,
        when="手机日志阅读页已发起 AI 整理，依据本次所选页整理成稿。",
        when_not="通用文件转换、任意设备图片、没有当前日志 Run 授权时不得取材或写稿。")


def install_journal_note_metadata():
    original = registry.metadata_for_capability
    if getattr(original, "android_journal_notes", False):
        return

    @wraps(original)
    def metadata(definition):
        expected = DEFINITIONS.get(definition.capability_id)
        if expected is None:
            return original(definition)
        if any(getattr(definition, key) != getattr(expected, key) for key in
                ("llm_name", "input_schema", "side_effect", "canonical_action_ref")):
            raise ValueError("Android journal note tool contract changed")
        return {"package_id": PACKAGE_ID, "exposure_mode": expected.exposure_mode,
            "access_profile": expected.access_profile, "behavior_path": ("日志整理", definition.llm_name),
            "canonical_action_ref": expected.canonical_action_ref, "prerequisite_kind": None,
            "foundational": False, "side_effect": expected.side_effect,
            "enabled": definition.enabled, "llm_callable": definition.llm_callable}

    package = CapabilityPackage(package_id=PACKAGE_ID, display_name="日志整理",
        description="本机聊天手写图或日志阅读页的笔记整理。先精读 beichen.notes.organize；只读选页，在已授权工作区保存新稿。")
    previous = next((item for item in registry.BECHEN_CAPABILITY_PACKAGES if item.package_id == PACKAGE_ID), None)
    if previous is not None and previous != package:
        raise ValueError("Android journal note package conflict")
    if previous is None:
        registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES, package)
    metadata.android_journal_notes = True
    registry.metadata_for_capability = metadata
