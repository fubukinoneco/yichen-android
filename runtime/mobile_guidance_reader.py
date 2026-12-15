"""Read only release-owned Android manuals, without Skill execution grants."""
from __future__ import annotations

from dataclasses import dataclass
from functools import wraps
import re

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities import registry
from core.beichen_hub.capabilities.provider import CapabilityRegistration
from core.beichen_hub.contracts import (
    CapabilityAccessProfile, CapabilityDefinition, CapabilityExposureMode,
    CapabilitySideEffect, ProtocolNodeType,
)
from core.beichen_hub.errors import HubRuntimeError
from mobile_conversation_expression import PURPOSE as EXPRESSION_PURPOSE, local_guide_addendum
from mobile_operating_guidance import BEICHEN_GUIDE_ID, YICHEN_GUIDE_ID
from mobile_sequence_guidance import (
    COMPONENT_GUIDE_ID, PET_GUIDE_ID, PHONE_GUIDE_ID, SEQUENCE_GUIDE_ID,
    SPEECH_GUIDE_ID, XINGSHI_GUIDE_ID,
)
from mobile_skill_contract import SKILL_AUTHORING_GUIDE_ID, skill_id_for_protocol
from mobile_skill_guidance import standard_guidance_protocols
from mobile_tool_result_budget import (
    GUIDANCE_READER_ID as CAPABILITY_ID, GUIDANCE_RESULT_MAX_BYTES,
    serialized_output_bytes,
)


LLM_NAME = "beichen_skill_read_guide"
OWNED_GUIDE_IDS = frozenset({
    SEQUENCE_GUIDE_ID, XINGSHI_GUIDE_ID, PHONE_GUIDE_ID,
    BEICHEN_GUIDE_ID, YICHEN_GUIDE_ID,
})
NAVIGABLE_GUIDE_IDS = frozenset({BEICHEN_GUIDE_ID, YICHEN_GUIDE_ID})
RETIRED_GUIDE_ALIASES = {
    SEQUENCE_GUIDE_ID: (SKILL_AUTHORING_GUIDE_ID, "index"),
    SPEECH_GUIDE_ID: (YICHEN_GUIDE_ID, "expression.speech"),
    PET_GUIDE_ID: (YICHEN_GUIDE_ID, "expression.pet"),
    COMPONENT_GUIDE_ID: (YICHEN_GUIDE_ID, "components"),
}
INPUT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["guide_id"],
    "properties": {
        "guide_id": {"type": "string", "minLength": 1, "maxLength": 128,
            "description": "Exact standard guide ID. Current IDs: " + ", ".join(sorted(
                skill_id_for_protocol(identifier) for identifier in OWNED_GUIDE_IDS))},
        "purpose": {"type": "string", "minLength": 1, "maxLength": 128,
            "description": "Exact purpose from children; omit or use index for the root directory. No fuzzy matching."},
    },
}
DEFINITION = CapabilityDefinition(
    capability_id=CAPABILITY_ID, llm_name=LLM_NAME,
    description=(
        "Read complete release-owned Android guidance without issuing tool or Skill execution permission. "
        "Supply guide_id; omit purpose or use index for its directory, then pass an exact child purpose. "
        "Groups return direct children, breadcrumbs and full required sections plus the exact selected body. "
        "Unknown purpose returns matched=false and the root, never a guessed section. "
        "Framework/voice/pet/components: yichen.framework.operating_guide; "
        "Beichen/personality/channels/memes/plans/permissions: beichen.hub.operating_guide; "
        "Skill authoring: beichen.skill.authoring_guide; Xingshi and phone control retain their standard guides. "
        "This reader cannot read user Skills, arbitrary files or database contents."
    ),
    input_schema=INPUT_SCHEMA, side_effect=CapabilitySideEffect.READ,
    access_profile=CapabilityAccessProfile.ORDINARY,
    exposure_mode=CapabilityExposureMode.DISCOVERABLE, foundational=True,
)
_PURPOSE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\Z")


def install_guidance_reader_metadata():
    original = registry.metadata_for_capability
    if getattr(original, "android_guidance_reader", False):
        return

    @wraps(original)
    def metadata(definition):
        if definition.capability_id != CAPABILITY_ID:
            return original(definition)
        # Overrides may disable a tool, but cannot change its read-only contract.
        ignored = {"enabled", "llm_callable", "description", "timeout_seconds"}
        if definition.model_dump(exclude=ignored) != DEFINITION.model_dump(exclude=ignored):
            raise ValueError("Android guidance reader definition changed")
        return {"package_id": None, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
            "access_profile": CapabilityAccessProfile.ORDINARY, "behavior_path": (),
            "canonical_action_ref": None, "prerequisite_kind": None, "foundational": True,
            "side_effect": CapabilitySideEffect.READ,
            "enabled": definition.enabled, "llm_callable": definition.llm_callable}

    metadata.android_guidance_reader = True
    registry.metadata_for_capability = metadata


@dataclass(frozen=True)
class _Section:
    purpose: str
    title: str
    parent: str | None
    body: str
    requires: tuple[str, ...]

    def card(self):
        return {"purpose": self.purpose, "title": self.title}


@dataclass(frozen=True)
class _Guide:
    guide_id: str
    title: str
    version: str
    sections: tuple[_Section, ...]


def _invalid_metadata():
    raise ValueError("Invalid release-owned Android guidance metadata")


def _sections(protocol):
    if protocol.protocol_id == PHONE_GUIDE_ID and protocol.metadata.get("publication") == "android_phone_operation_v1":
        from mobile_phone_operation import phone_operation_protocol
        if protocol != phone_operation_protocol():
            _invalid_metadata()
        return (_Section("index", protocol.protocol_name, None, protocol.metadata["protocol_markdown"], ()),)
    if (protocol.metadata.get("publication") != "android_standard_guidance_v1"
            or len(protocol.nodes) != 1 or protocol.entry_node != "guide"
            or protocol.nodes[0].node_id != "guide"
            or protocol.nodes[0].node_type != ProtocolNodeType.OUTPUT):
        _invalid_metadata()
    navigation = protocol.metadata.get("android_guidance_v1")
    if navigation is None:
        body = protocol.metadata.get("protocol_markdown")
        if (protocol.protocol_id in NAVIGABLE_GUIDE_IDS or not isinstance(body, str)
                or not body or body != protocol.nodes[0].instruction):
            _invalid_metadata()
        return (_Section("index", protocol.protocol_name, None, body, ()),)
    if (protocol.protocol_id not in NAVIGABLE_GUIDE_IDS or not isinstance(navigation, dict)
            or set(navigation) != {"sections"} or not isinstance(navigation["sections"], list)
            or not 1 <= len(navigation["sections"]) <= 256):
        _invalid_metadata()
    result = []
    for item in navigation["sections"]:
        if (not isinstance(item, dict) or set(item) != {"purpose", "title", "parent", "body", "requires"}
                or not isinstance(item["purpose"], str) or len(item["purpose"]) > 128
                or _PURPOSE.fullmatch(item["purpose"]) is None
                or not isinstance(item["title"], str) or not 1 <= len(item["title"]) <= 128
                or not isinstance(item["body"], str) or not item["body"]
                or item["parent"] is not None and not isinstance(item["parent"], str)
                or not isinstance(item["requires"], list)
                or any(not isinstance(key, str) for key in item["requires"])):
            _invalid_metadata()
        result.append(_Section(item["purpose"], item["title"], item["parent"],
            item["body"], tuple(item["requires"])))
    by_key = {item.purpose: item for item in result}
    if (len(by_key) != len(result) or "index" not in by_key
            or by_key["index"].parent is not None):
        _invalid_metadata()
    for item in result:
        if (item.purpose != "index" and item.parent not in by_key
                or len(set(item.requires)) != len(item.requires)
                or any(key not in by_key for key in item.requires)):
            _invalid_metadata()

    def visit(key, relation, active, visited):
        if key in active:
            _invalid_metadata()
        if key in visited:
            return
        item = by_key[key]
        children = (item.parent,) if relation == "parent" and item.parent is not None else (
            () if relation == "parent" else item.requires)
        for child in children:
            visit(child, relation, active | {key}, visited)
        visited.add(key)

    for relation in ("parent", "requires"):
        visited = set()
        for key in by_key:
            visit(key, relation, set(), visited)
    return tuple(result)


class MobileGuidanceReader:
    def __init__(self):
        guides = tuple(protocol for protocol in standard_guidance_protocols()
            if protocol.protocol_id in OWNED_GUIDE_IDS)
        if ({item.protocol_id for item in guides} != OWNED_GUIDE_IDS
                or len(guides) != len(OWNED_GUIDE_IDS)):
            _invalid_metadata()
        self._guides = {}
        for item in guides:
            identifier = skill_id_for_protocol(item.protocol_id)
            self._guides[identifier] = _Guide(identifier, item.protocol_name, item.version, _sections(item))

    def execute(self, arguments, context):
        if not Draft202012Validator(INPUT_SCHEMA).is_valid(arguments):
            raise HubRuntimeError("mobile.guidance.arguments_invalid", "Use guide_id and an optional exact purpose only.")
        try:
            for value in arguments.values():
                value.encode("utf-8")
        except UnicodeError as error:
            raise HubRuntimeError("mobile.guidance.arguments_invalid", "Guide arguments must contain valid UTF-8 text.") from error
        requested_id = arguments["guide_id"]
        requested_purpose = arguments.get("purpose", "index")
        identifier, alias_purpose = RETIRED_GUIDE_ALIASES.get(requested_id, (requested_id, "index"))
        guide = self._guides.get(identifier)
        if guide is None:
            raise HubRuntimeError("mobile.guidance.guide_unknown", "Only the five shipped Android standard guides are readable here.")
        purpose = alias_purpose if requested_purpose == "index" else requested_purpose
        by_key = {item.purpose: item for item in guide.sections}
        matched = purpose in by_key
        selected = by_key[purpose] if matched else by_key["index"]
        breadcrumbs, current = [], selected
        while current is not None:
            breadcrumbs.append(current.card())
            current = by_key[current.parent] if current.parent is not None else None
        required, seen = [], set()

        def include(key):
            if key in seen:
                return
            item = by_key[key]
            for dependency in item.requires:
                include(dependency)
            seen.add(key)
            required.append({**item.card(), "body": item.body})

        for dependency in selected.requires:
            include(dependency)
        body = selected.body
        if identifier == YICHEN_GUIDE_ID and selected.purpose == EXPRESSION_PURPOSE:
            body += local_guide_addendum(context)
        result = {"guide_id": identifier, "version": guide.version, "title": guide.title,
            "requested_guide_id": requested_id, "requested_purpose": requested_purpose,
            "purpose": selected.purpose, "matched": matched,
            "breadcrumb": list(reversed(breadcrumbs)),
            "children": [item.card() for item in guide.sections if item.parent == selected.purpose],
            "required_sections": required, "body": body, "read_only": True}
        if serialized_output_bytes(result) > GUIDANCE_RESULT_MAX_BYTES:
            raise HubRuntimeError("mobile.guidance.result_too_large",
                "The complete requested guide section exceeds the model output budget; no body was truncated. "
                "Read a narrower published purpose or report this guide's publication error.")
        return result


def guidance_reader_registration():
    install_guidance_reader_metadata()
    return CapabilityRegistration(definition=DEFINITION, handler=MobileGuidanceReader())
