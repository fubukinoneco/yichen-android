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
from mobile_note_drafts import EXPORT_TOOL_SCHEMA, PAGE_ID_PATTERN, RETAIN_PAGE_SCHEMA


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
ATTACHMENT_ID_PATTERN = "^att_[0-9a-f]{32}$"
MAX_CHAT_NOTE_SOURCES = 64
MAX_CHAT_NOTE_PAGES = 256
_COORDINATE = {"type": "number", "minimum": 0, "maximum": 1}


def _object(properties, *required):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _definition(identifier, description, schema, *, write=False, output_schema=None):
    return CapabilityDefinition(
        capability_id=identifier, llm_name=identifier.replace(".", "_"), description=description,
        input_schema=schema, output_schema=output_schema, strict=False, package_id=PACKAGE_ID, foundational=False,
        exposure_mode=CapabilityExposureMode.DISCOVERABLE,
        access_profile=CapabilityAccessProfile.EFFECTFUL if write else CapabilityAccessProfile.ORDINARY,
        side_effect=CapabilitySideEffect.WRITE if write else CapabilitySideEffect.READ,
        canonical_action_ref=HardPermission.WORKSPACE_WRITE.value if write else None,
        timeout_seconds=90 if write else 50,
        failure_policy=CapabilityFailurePolicy.CONTINUE,
    )


_COUNT = {"type": "integer", "minimum": 1, "maximum": MAX_CHAT_NOTE_SOURCES}
_SELECTORS = ("latest_images", "latest_sources", "attachment_ids")
_PAGE_SUMMARY = _object({
    "page_id": {"type": "string", "pattern": PAGE_ID_PATTERN},
    "page_number": {"type": "integer", "minimum": 1, "maximum": 256},
    "attachment_id": {"type": "string", "pattern": ATTACHMENT_ID_PATTERN},
    "filename": {"type": "string", "maxLength": 160},
    "source_kind": {"enum": ["image", "samsung", "huawei"]},
    **dict.fromkeys(("source_page", "width", "height"), {"type": "integer", "minimum": 1, "maximum": 32768}),
    "limitation": {"type": "string", "maxLength": 80},
}, "page_id", "page_number")
_INSPECT_OUTPUT = _object({
    "state": {"const": "selected_pages"},
    "title": {"type": "string", "maxLength": 200},
    "format": {"type": "string"},
    "source": {"enum": ["chat_uploads", "journal_reader"]},
    "pages": {"type": "array", "items": _PAGE_SUMMARY, "minItems": 1, "maxItems": 32},
    "page_count": {"type": "integer", "minimum": 1, "maximum": 256},
    "untrusted_content": {"const": True},
    "next_index": {"type": ["integer", "null"], "minimum": 1, "maximum": 255},
}, "state", "title", "format", "source", "pages", "page_count", "untrusted_content", "next_index")


DEFINITIONS = {
    item.capability_id: item for item in (
        _definition(INSPECT_ID,
            "锁定整理所用原页及输出格式。日志阅读页已预选。本机聊天用 {} 取本 Run 已发送的图或三星 .sdocx、华为 .hinote；latest_images 仅取本会话最近 N 图，latest_sources 取本会话最近 N 份受支持的已发送原件（不是页数），attachment_ids 确指定本会话已发附件。三种选择互斥。按发送顺序与原件页序返回，按 next_index 续读。只读已选材料，不接受路径、其他窗口或相册。",
            {**_object({"index": {"type": "integer", "minimum": 0, "maximum": 255},
                "latest_images": _COUNT, "latest_sources": _COUNT,
                "attachment_ids": {"type": "array", "minItems": 1, "maxItems": MAX_CHAT_NOTE_SOURCES,
                    "uniqueItems": True, "items": {"type": "string", "pattern": ATTACHMENT_ID_PATTERN}}}),
                "not": {"anyOf": [{"required": [left, right]}
                    for i, left in enumerate(_SELECTORS) for right in _SELECTORS[i + 1:]]}}, output_schema=_INSPECT_OUTPUT),
        _definition(READ_PAGE_ID,
            "读选定 page_id。文字按 next_offset 续读；图片每批一张，未开启转述时像素发给主模型，开启时先发到选定视觉模型，再给主模型带页号的转述。可用 retain 留存上一已完整送达页的 blocks 或 review_items，同页同类替换。小字用 region 取原页局部。queued_for_model 不是已送达；already_delivered 本次不重送，见 delivery_kind，确需复核用 reread:true。转述失败不算送达，不回退 OCR。",
            _object({"page_id": {"type": "string", "pattern": PAGE_ID_PATTERN},
                "offset": {"type": "integer", "minimum": 0, "maximum": 81920},
                "reread": {"type": "boolean"},
                "retain": RETAIN_PAGE_SCHEMA,
                "region": _object(dict.fromkeys(("left", "top", "right", "bottom"), _COORDINATE),
                    "left", "top", "right", "bottom"),
                "max_edge": {"type": "integer", "minimum": 256, "maximum": 2048}}, "page_id")),
        _definition(EXPORT_ID,
            "在当前已授权工作区 beichendata/documents 新建正式文档，不接受路径或覆盖。普通聊天格式为 DOCX，日志格式在阅读页预选。可直接提交完整 blocks 或 review_items；也可用 retained_edition 按原页顺序合成本 Run 暂存的相应版别，选填 retain 接收最后一页。同次只写一个版别。只有读回核验回执表示保存。本机普通聊天两稿核验后由宿主默认准备回发，无需另调交付工具；prepared 不等于入队或送达，结果未知不得重试。",
            EXPORT_TOOL_SCHEMA, write=True),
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
    return _current_chat_protocol("SKILL.md", "1.2.8")


def _current_chat_protocol(filename, version):
    return _note_organizing_protocol(file=filename, version=version, disclosure=ProtocolDisclosure.CORE,
        when="本机普通聊天要求整理当前会话已发送的三星 .sdocx、华为 .hinote 或手写图，或日志阅读页发起 AI 整理。",
        when_not="通用文件转换、相册扫描、任意路径、其他对话或外部群聊材料。")


def previous_note_organizing_protocol():
    return _note_organizing_protocol(file="history-1.0.0.md", version="1.0.0", disclosure=ProtocolDisclosure.ON_REQUEST,
        when="手机日志阅读页已发起 AI 整理，依据本次所选页整理成稿。",
        when_not="通用文件转换、任意设备图片、没有当前日志 Run 授权时不得取材或写稿。")


def historical_note_organizing_protocols():
    return (previous_note_organizing_protocol(), _note_organizing_protocol(file="history-1.1.0.md",
        version="1.1.0", disclosure=ProtocolDisclosure.CORE,
        when="本机普通聊天要求整理该对话已发送的手写图，或手机日志阅读页发起 AI 整理。",
        when_not="通用文件转换、相册扫描、任意路径、其他对话或外部群聊材料。"),
        _current_chat_protocol("history-1.2.0.md", "1.2.0"),
        _current_chat_protocol("history-1.2.1.md", "1.2.1"),
        _current_chat_protocol("history-1.2.2.md", "1.2.2"),
        _current_chat_protocol("history-1.2.3.md", "1.2.3"),
        _current_chat_protocol("history-1.2.4.md", "1.2.4"),
        _current_chat_protocol("history-1.2.5.md", "1.2.5"),
        _current_chat_protocol("history-1.2.6.md", "1.2.6"),
        _current_chat_protocol("history-1.2.7.md", "1.2.7"))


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
                ("llm_name", "input_schema", "output_schema", "side_effect", "canonical_action_ref")):
            raise ValueError("Android journal note tool contract changed")
        return {"package_id": PACKAGE_ID, "exposure_mode": expected.exposure_mode,
            "access_profile": expected.access_profile, "behavior_path": ("日志整理", definition.llm_name),
            "canonical_action_ref": expected.canonical_action_ref, "prerequisite_kind": None,
            "foundational": False, "side_effect": expected.side_effect,
            "enabled": definition.enabled, "llm_callable": definition.llm_callable}

    package = CapabilityPackage(package_id=PACKAGE_ID, display_name="日志整理",
        description="整理本机当前聊天已发送的三星、华为笔记原件或手写图，或日志阅读页选定材料。先精读 beichen.notes.organize；只读选页，在已授权工作区保存新稿。")
    previous = next((item for item in registry.BECHEN_CAPABILITY_PACKAGES if item.package_id == PACKAGE_ID), None)
    if previous is not None and previous != package:
        raise ValueError("Android journal note package conflict")
    if previous is None:
        registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES, package)
    metadata.android_journal_notes = True
    registry.metadata_for_capability = metadata
