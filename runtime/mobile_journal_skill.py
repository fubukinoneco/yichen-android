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
            "列出本次手机日志阅读页明确选择并授权给当前 Run 的标准页元数据、本次输出格式。用 next_index 续读清单；只读目录不是读到原页。不接受路径、书名或其他日志 ID。",
            _object({"index": {"type": "integer", "minimum": 0, "maximum": 255}})),
        _definition(READ_PAGE_ID,
            "读本 Run 中已选择的 page_id。文字返回原文，按 next_offset 续读；图片每次只取一页，实际像素投影到下一模型请求。小字通过同页 region 的原页 0-1 归一化坐标读局部高分辨率，先看整页再定位；每次模型工具批次最多一张图片。queued_for_model、页号或尺寸不表示你已经收到图片。视觉不可用不回退 OCR。",
            _object({"page_id": {"type": "string", "pattern": PAGE_ID_PATTERN},
                "offset": {"type": "integer", "minimum": 0, "maximum": 81920},
                "region": _object(dict.fromkeys(("left", "top", "right", "bottom"), _COORDINATE),
                    "left", "top", "right", "bottom"),
                "max_edge": {"type": "integer", "minimum": 256, "maximum": 2048}}, "page_id")),
        _definition(EXPORT_ID,
            "经本次打开日志时的授权新建正式 DOCX 或易辰原生文档。使用预选格式及当前工作区 beichendata/documents；不接受文件路径或覆盖。完整取材后提交 blocks；自审另用 review_items，不能同次提交两类。只有读回核验回执表示保存；结果未知不得重复提交。",
            EXPORT_SCHEMA, write=True),
    )
}


def note_organizing_protocol():
    entry = resources.files("mobile_official_skills").joinpath("note-organizing", "SKILL.md")
    header, front, body = entry.read_text(encoding="utf-8").split("---\n", 2)
    metadata = json.loads(front)
    if header or metadata["name"] != "note-organizing" or metadata["metadata"]["yichen-skill"] != SKILL_ID:
        raise ValueError("Official note-organizing Skill metadata mismatch")
    body = body.strip()
    return AbilityProtocol(protocol_id=SKILL_ID, protocol_name="日志整理", version="1.0.0",
        description=metadata["description"], disclosure=ProtocolDisclosure.ON_REQUEST, entry_node="task",
        nodes=[ProtocolNode(node_id="task", node_type=ProtocolNodeType.OUTPUT, title="日志整理三层任务说明",
            instruction=body, metadata={"argument_bindings": {"instructions": {"literal": body},
                "tool_package_id": {"literal": PACKAGE_ID}}})],
        allowed_node_types=(ProtocolNodeType.OUTPUT,),
        when_to_use="手机日志阅读页已发起 AI 整理，依据本次所选页整理成稿。",
        when_not_to_use="通用文件转换、任意设备图片、没有当前日志 Run 授权时不得取材或写稿。",
        output_contract="只返回指南与专用工具目录，不发起新任务、不调用模型、不授予权限。",
        metadata={"input_schema": _object({}), "model_calls": False}, tags=["journal", "notes", "android"])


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
        description="仅手机日志阅读页显式启动的整理 Run 可读其所选标准页并保存新稿；不给会话或目录泛化访问权。")
    previous = next((item for item in registry.BECHEN_CAPABILITY_PACKAGES if item.package_id == PACKAGE_ID), None)
    if previous is not None and previous != package:
        raise ValueError("Android journal note package conflict")
    if previous is None:
        registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES, package)
    metadata.android_journal_notes = True
    registry.metadata_for_capability = metadata
