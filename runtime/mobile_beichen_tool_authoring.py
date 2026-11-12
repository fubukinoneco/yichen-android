"""Independent, version-pinned local tools in the original Beichen registry.

Candidates and test evidence are inert local material. Executable registrations
bind only a first-party owner or the signed native isolated-Python owner. No
Workbench catalog, protocol registration, source import, or new effect grant is
involved. The original CapabilityExecutor owns all tool execution records.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import wraps
import json
from pathlib import PurePosixPath
import re
import sqlite3
import stat
import threading
import time
from typing import Any, Literal
from types import SimpleNamespace
from uuid import uuid4

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError as SchemaValidationError
from pydantic import Field, ValidationError, model_validator

from core.beichen_hub.capabilities import registry as registry_module
from core.beichen_hub.capabilities.execution_evidence import ToolEffectReceipt, ToolEvidenceTier
from core.beichen_hub.capabilities.packages import visible_packages
from core.beichen_hub.capabilities.provider import (
    CapabilityHandlerResult, CapabilityRegistration, ToolExecutionContext,
)
from core.beichen_hub.contracts import (
    CapabilityAccessProfile, CapabilityCatalogSnapshot, CapabilityDefinition, CapabilityExposureMode,
    CapabilityPackage, CapabilityPolicyDecision, CapabilityPolicyOutcome,
    CapabilitySideEffect, InteractionKind, ToolExecutionRequest,
    canonical_json_hash, utc_now,
)
from core.beichen_hub.contracts.common import ContractModel
from core.beichen_hub.errors import HUB_CAPABILITY_ARGUMENTS_INVALID, HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from mobile_sequence_authority import (
    _confirmed_response, assert_carried_confirmation, live_core_binding,
)
from mobile_tool_disclosure import (
    MobileToolDisclosureDirectory, ToolDirectoryChanges, install_tool_disclosure_prompt,
)


PACKAGE_ID = "beichen.behavior.creation.tools"
MAX_MATERIAL_BYTES = 2 * 1024 * 1024
MAX_FILE_BYTES = 256 * 1024
_CANDIDATE = re.compile(r"toolcand_[0-9a-f]{32}\Z")
_RESERVED = ("beichen.", "yichen.", "xsy.", "engineering.", "android.")
_RESERVED_LLM_NAMES = ("beichen_", "sequence_", "yichen_", "xingshi_", "xsy_")
_METADATA_IDS: set[str] = set()
_METADATA_LOCK = threading.RLock()
READ_OPERATIONS = frozenset({"guide", "inspect_candidate", "validate_candidate", "read_registration", "read_directory"})
WRITE_OPERATIONS = frozenset({"save_candidate", "test_candidate", "register_candidate", "set_registration_enabled", "rearrange_directory"})
IDS = {"beichen.tools.authoring." + operation: operation
       for operation in sorted(READ_OPERATIONS | WRITE_OPERATIONS)}


class BeichenToolAuthoringError(HubRuntimeError):
    def __init__(self, suffix: str):
        code = "mobile.beichen.tools." + suffix
        if suffix == "existing_behavior_parent_required":
            message = ("Set candidate.package.parent_package_id to an installed logical capability package ID, "
                "discovered with beichen_list_capabilities or beichen_explore_package. This selects a directory "
                "parent, not an existing tool implementation; entirely new source is allowed.")
        elif suffix == "tool_definition_invalid":
            message = ("Every tool definition must have package_id equal to candidate.package.package_id, "
                "exposure_mode=discoverable, a nonempty behavior_path, foundational=false, enabled=true, "
                "llm_callable=true, prerequisite_kind=null, and a non-null object output_schema. "
                "Read the exact beichen_tools_save_candidate contract with beichen_describe_capability.")
        else:
            message = code
        super().__init__(code, message)


def _reject(suffix: str):
    raise BeichenToolAuthoringError(suffix)


def _json(value: Any, limit: int = MAX_MATERIAL_BYTES) -> str:
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False,
                         sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > limit:
        _reject("material_too_large")
    return encoded


def _path(value: str) -> str:
    if (not value or len(value) > 512 or "\\" in value or ":" in value
            or value.startswith("/") or any(ord(char) < 32 for char in value)
            or any(part in {"", ".", ".."} or part.endswith((" ", "."))
                   for part in value.split("/"))):
        _reject("material_path_invalid")
    return str(PurePosixPath(value))


def _schema(value: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(value)
    if value.get("type") != "object":
        _reject("object_schema_required")

    def refs(part):
        if isinstance(part, dict):
            for name in ("$ref", "$dynamicRef", "$recursiveRef"):
                if name in part and not str(part[name]).startswith("#/"):
                    _reject("external_schema_reference_forbidden")
            for child in part.values():
                refs(child)
        elif isinstance(part, list):
            for child in part:
                refs(child)

    refs(value)


class ToolMaterial(ContractModel):
    path: str = Field(min_length=1, max_length=512)
    content: str = Field(max_length=MAX_FILE_BYTES)


class IsolatedPythonBinding(ContractModel):
    kind: Literal["isolated_python"]
    source_path: str = Field(min_length=1, max_length=512)
    entrypoint: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")


class TrustedOwnerBinding(ContractModel):
    kind: Literal["owner"]
    owner_ref: str = Field(min_length=1, max_length=512)


class AuthoredTool(ContractModel):
    definition: CapabilityDefinition
    binding: IsolatedPythonBinding | TrustedOwnerBinding = Field(discriminator="kind")


class ToolTestCase(ContractModel):
    capability_id: str
    arguments: dict[str, Any]
    expected_output: dict[str, Any] | None = None


class BeichenToolCandidate(ContractModel):
    package: CapabilityPackage
    version: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    tools: tuple[AuthoredTool, ...] = Field(min_length=1, max_length=32)
    files: tuple[ToolMaterial, ...] = Field(default=(), max_length=64)
    test_cases: tuple[ToolTestCase, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_material(self):
        ids, names, paths = set(), set(), set()
        if self.package.package_id.startswith(_RESERVED):
            _reject("release_namespace_reserved")
        for tool in self.tools:
            definition = tool.definition
            if (definition.capability_id.startswith(_RESERVED)
                    or len(definition.capability_id) > 128
                    or definition.llm_name.startswith(_RESERVED_LLM_NAMES)):
                _reject("release_namespace_reserved")
            if definition.capability_id in ids or definition.llm_name in names:
                _reject("tool_identity_conflict")
            ids.add(definition.capability_id)
            names.add(definition.llm_name)
            if (definition.package_id != self.package.package_id
                    or definition.exposure_mode != CapabilityExposureMode.DISCOVERABLE
                    or not definition.behavior_path or definition.foundational
                    or not definition.enabled or not definition.llm_callable or definition.prerequisite_kind is not None
                    or definition.output_schema is None):
                _reject("tool_definition_invalid")
            _schema(definition.input_schema)
            _schema(definition.output_schema)
            if tool.binding.kind == "isolated_python":
                _path(tool.binding.source_path)
                if (not tool.binding.source_path.endswith(".py")
                        or definition.side_effect != CapabilitySideEffect.NONE
                        or definition.canonical_action_ref is not None
                        or definition.access_profile != CapabilityAccessProfile.ORDINARY
                        or not 1 <= (definition.timeout_seconds or 60) <= 180):
                    _reject("isolated_transform_contract_required")
        for item in self.files:
            _path(item.path)
            if item.path in paths or len(item.content.encode("utf-8")) > MAX_FILE_BYTES:
                _reject("material_path_conflict")
            paths.add(item.path)
        if any(any(parent.as_posix() in paths for parent in PurePosixPath(path).parents
                   if parent.as_posix() != ".") for path in paths):
            _reject("material_path_conflict")
        has_script = any(tool.binding.kind == "isolated_python" for tool in self.tools)
        if has_script and not any(path.startswith("tests/test_") and path.endswith(".py") for path in paths):
            _reject("real_tests_required")
        for tool in self.tools:
            if tool.binding.kind == "isolated_python" and tool.binding.source_path not in paths:
                _reject("source_material_missing")
        if {case.capability_id for case in self.test_cases} != ids:
            _reject("every_tool_needs_reachable_test")
        definitions = {tool.definition.capability_id: tool.definition for tool in self.tools}
        for case in self.test_cases:
            definition = definitions[case.capability_id]
            Draft202012Validator(definition.input_schema).validate(case.arguments)
            if case.expected_output is not None:
                Draft202012Validator(definition.output_schema).validate(case.expected_output)
        _json(self.model_dump(mode="json"))
        return self


@dataclass(frozen=True, slots=True)
class _Admission:
    request: ToolExecutionRequest
    root_event: object
    confirmation: object
    governance_binding: object
    runtime_generation: int
    issued_at: float


def install_beichen_tool_authoring_metadata():
    """Preserve exact authored contracts while using the original tree owner."""
    with _METADATA_LOCK:
        if getattr(registry_module.metadata_for_capability, "android_beichen_tool_authoring", False):
            return
        original = registry_module.metadata_for_capability

        @wraps(original)
        def metadata(definition):
            with _METADATA_LOCK:
                owned = definition.capability_id in IDS or definition.capability_id in _METADATA_IDS
            if not owned:
                return original(definition)
            return {key: getattr(definition, key) for key in (
                "package_id", "exposure_mode", "access_profile", "behavior_path",
                "canonical_action_ref", "prerequisite_kind", "foundational",
                "side_effect", "enabled", "llm_callable")}

        metadata.android_beichen_tool_authoring = True
        if any(item.package_id == PACKAGE_ID for item in registry_module.BECHEN_CAPABILITY_PACKAGES):
            _reject("authoring_package_conflict")
        registry_module.BECHEN_CAPABILITY_PACKAGES = (*registry_module.BECHEN_CAPABILITY_PACKAGES,
            CapabilityPackage(package_id=PACKAGE_ID, parent_package_id="beichen.behavior.creation",
                display_name="北辰本地工具", description="独立工具候选、真实测试、版本登记与受信执行绑定；不登记能力协议。"))
        registry_module.metadata_for_capability = metadata


def _schemas():
    candidate = {"type": "string", "pattern": r"^toolcand_[0-9a-f]{32}$"}
    operations = {
        "guide": ({"section": {"type": "string", "enum": ["workflow", "owners", "directory"],
                "description": "Read the short workflow, trusted owner options, or mutable disclosure-directory rules."},
            "owner_ref": {"type": "string", "minLength": 1, "maxLength": 512,
                "description": "With section=owners, read only this exact listed owner's full binding contract."}}, []),
        "save_candidate": ({"candidate": BeichenToolCandidate.model_json_schema()}, ["candidate"]),
        "inspect_candidate": ({"candidate_id": candidate}, ["candidate_id"]),
        "validate_candidate": ({"candidate_id": candidate}, ["candidate_id"]),
        "test_candidate": ({"candidate_id": candidate}, ["candidate_id"]),
        "register_candidate": ({"candidate_id": candidate,
            "expected_revision": {"type": "integer", "minimum": 1,
                "description": "Omit for a new package. For an update, use the current read_registration revision; do not resend an already registered immutable version."}}, ["candidate_id"]),
        "read_registration": ({"package_id": {"type": "string", "minLength": 1, "maxLength": 128}}, ["package_id"]),
        "set_registration_enabled": ({"package_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "enabled": {"type": "boolean"}, "expected_revision": {"type": "integer", "minimum": 1}},
            ["package_id", "enabled", "expected_revision"]),
        "read_directory": ({}, []),
        "rearrange_directory": ({"changes": ToolDirectoryChanges.model_json_schema(),
            "expected_revision": {"type": "integer", "minimum": 0,
                "description": "Exact current disclosure revision from read_directory, initially 0. Not a tool-registration revision."}},
            ["changes", "expected_revision"]),
    }
    # Local schema references must resolve from the outer model tool schema.
    nested = operations["save_candidate"][0]["candidate"]
    definitions = nested.pop("$defs", {})
    # Project the author's existing pre-save rules without changing the general DTO.
    package = definitions["CapabilityPackage"]
    parent = next(item for item in package["properties"]["parent_package_id"]["anyOf"]
                  if item.get("type") == "string").copy()
    parent.update(minLength=1, description="Required installed logical directory parent. Discover its package_id "
        "with beichen_list_capabilities or beichen_explore_package. New independent source is allowed; "
        "this is not an existing implementation or a registration revision.")
    package["properties"]["parent_package_id"] = parent
    package["required"].append("parent_package_id")
    reserved = {"not": {"pattern": "^(?:" + "|".join(re.escape(item) for item in _RESERVED) + ")"}}
    package["properties"]["package_id"].update(reserved,
        description="New logical package ID outside the reserved beichen., yichen., xsy., engineering. and android. namespaces.")
    nested["description"] = ("Inert local-tool candidate. Tool capability_id and llm_name values must each be unique. "
        "Material paths must be unique and cannot also name a parent directory. Every isolated source_path must be in files. "
        "test_cases must cover exactly the declared capability IDs, with arguments/output matching each tool's schemas. "
        f"The complete finite JSON material is limited to {MAX_MATERIAL_BYTES} UTF-8 bytes. "
        "Installed directory membership, collisions and exact current owner bindings are checked before saving, "
        "without implying existing implementation, runtime permission, execution or successful tests.")
    definition = definitions["CapabilityDefinition"]
    properties = definition["properties"]
    definition["description"] = ("Author-specific original tool definition. package_id must equal candidate.package.package_id; "
        "exposure_mode=discoverable, behavior_path has 1-4 nonempty trimmed segments, foundational=false, enabled=true, "
        "llm_callable=true, prerequisite_kind=null and a non-null object output_schema are required.")
    properties["capability_id"].update(reserved, maxLength=128,
        description="Unique capability ID outside the reserved package namespaces; it must not collide with other installed tools.")
    properties["llm_name"].update({"not": {"pattern": "^(?:" + "|".join(_RESERVED_LLM_NAMES) + ")"},
        "description": "Unique model tool name; reserved beichen_, sequence_, yichen_, xingshi_ and xsy_ prefixes are forbidden."})
    package_id = next(item for item in properties["package_id"]["anyOf"] if item.get("type") == "string").copy()
    package_id.update(pattern=package["properties"]["package_id"]["pattern"],
        description="Required: exactly candidate.package.package_id, not the directory parent, a tool ID or an owner reference.")
    properties["package_id"] = package_id
    properties["behavior_path"].update(minItems=1, maxItems=4,
        description="Required discoverable L1-L4 path. Each segment, after trimming whitespace, must have 1-128 characters.")
    properties["behavior_path"].pop("default", None)
    properties["behavior_path"]["items"]["pattern"] = r"\S"
    for name, value in (("exposure_mode", CapabilityExposureMode.DISCOVERABLE.value),
            ("foundational", False), ("enabled", True), ("llm_callable", True)):
        properties[name]["const"] = value
    properties["prerequisite_kind"] = {"type": "null", "default": None,
        "description": "Local authored tools are discoverable, not receipt-bound."}
    properties["canonical_action_ref"]["enum"] = [None, *(item.value for item in HardPermission)]
    properties["allowed_control_modes"].update(minItems=1, uniqueItems=True)
    for name in ("input_schema", "output_schema"):
        schema = (next(item for item in properties[name]["anyOf"] if item.get("type") == "object").copy()
            if name == "output_schema" else properties[name])
        schema.update(properties={"type": {"const": "object"}}, required=["type"],
            description="Valid Draft 2020-12 object schema. All $ref/$dynamicRef/$recursiveRef values must be local #/ references.")
        properties[name] = schema
    definition["required"].extend(["package_id", "behavior_path", "output_schema"])
    definitions["AuthoredTool"]["allOf"] = [{
        "if": {"properties": {"binding": {"properties": {"kind": {"const": "isolated_python"}},
            "required": ["kind"]}}, "required": ["binding"]},
        "then": {"properties": {"definition": {"properties": {
            "side_effect": {"const": CapabilitySideEffect.NONE.value},
            "canonical_action_ref": {"type": "null"},
            "access_profile": {"const": CapabilityAccessProfile.ORDINARY.value},
            "timeout_seconds": {"anyOf": [{"type": "number", "minimum": 1, "maximum": 180}, {"type": "null"}]}}}}}}]
    definitions["AuthoredTool"]["description"] = ("isolated_python is a pure ordinary transform: side_effect=none, "
        "canonical_action_ref=null and timeout_seconds is null (60 seconds) or 1-180. "
        "For owner bindings, input_schema/output_schema/side_effect/canonical_action_ref/access_profile must exactly "
        "match the selected current owner contract from beichen_tools_guide(section=owners,owner_ref=...).")
    invalid_path = {"not": {"pattern": r"[\\:\x00-\x1f]|^/|//|[ .](?:/|$)|/$"}}
    definitions["ToolMaterial"]["properties"]["path"].update(invalid_path,
        description="Relative POSIX file path: no colon, backslash, control characters, empty/dot/dotdot segments, or segments ending in space/dot.")
    definitions["ToolMaterial"]["properties"]["content"]["description"] = f"Frozen UTF-8 material, at most {MAX_FILE_BYTES} encoded bytes."
    definitions["IsolatedPythonBinding"]["properties"]["source_path"].update(invalid_path, pattern=r"\.py$",
        description="Relative POSIX .py path; exactly one matching file must be present in candidate.files.")
    definitions["IsolatedPythonBinding"]["description"] = (
        "Frozen Python modules are virtual, under yichen_frozen_candidate, not extracted onto sys.path. "
        "Python path segments must be identifiers. In tests/test_main.py, import a root main.py with "
        "from ..main import run, or implementation/main.py with from ..implementation.main import run. "
        "Do not use absolute candidate imports, __file__ filesystem searches or spec_from_file_location. "
        "Each candidate module receives read_resource('resources/name.txt') for exact frozen UTF-8 resources; "
        "__file__ is only a sequence-candidate:// label, not a readable file.")
    definitions["ToolTestCase"]["description"] = ("Every declared capability ID needs at least one case, with no undeclared IDs. "
        "arguments must validate against that tool's input_schema; a non-null expected_output must validate against its output_schema.")
    nested["properties"]["files"]["description"] = ("Frozen UTF-8 source and resources. For isolated_python, "
        "include the declared source_path and real unittest material at a path starting with tests/test_ "
        "and ending with .py. Per-tool test_cases are also required; declaring files does not prove test success.")
    nested.setdefault("allOf", []).append({
        "if": {"properties": {"tools": {"contains": {"type": "object", "required": ["binding"],
            "properties": {"binding": {"type": "object", "required": ["kind"],
                "properties": {"kind": {"const": "isolated_python"}}}}}}}, "required": ["tools"]},
        "then": {"required": ["files"], "properties": {"files": {"contains": {
            "type": "object", "required": ["path"],
            "properties": {"path": {"type": "string", "pattern": r"^tests/test_.*\.py$"}}}}}}})
    directory_definitions = operations["rearrange_directory"][0]["changes"].pop("$defs", {})
    directory_definitions["ToolDirectoryPlacement"]["description"] = (
        "One mutable primary disclosure reference to an already visible executable capability_id. "
        "package_id=null exposes only a schema-free shortcut, not callable authority. "
        "No execution ID, name, version, hash, code, schema or permission can be supplied here.")
    operations["rearrange_directory"][0]["changes"]["description"] = (
        "Upsert directory packages and single-primary tool references. order controls siblings. "
        "remove_* resets stored overrides to immutable source defaults; a removed custom package cannot retain live children/tools. "
        "Unknown/hidden tool IDs, cycles, missing parents, duplicate references and stale CAS are rejected.")
    return {operation: {"type": "object", "properties": properties,
        "required": required, "additionalProperties": False,
        **({"$defs": definitions, "description": f"Complete save arguments must be finite JSON within {MAX_MATERIAL_BYTES} UTF-8 bytes."}
            if operation == "save_candidate" else {"$defs": directory_definitions}
            if operation == "rearrange_directory" else {})}
        for operation, (properties, required) in operations.items()}


_DESCRIPTIONS = {
    "guide": "Read the short local-tool workflow by default. Read the exact candidate schema with beichen_describe_capability(name=beichen_tools_save_candidate,target_kind=tool). section=owners lists brief trusted owner options; add one listed owner_ref to read its full current binding contract. owner_ref requires section=owners. section=directory explains independent mutable tool disclosure references. Tools and ability protocols retain separate registries and effect permissions; no Workbench is required.",
    "save_candidate": "Save a fresh inert local-tool package with frozen UTF-8 material and per-tool test cases. Entirely new source is allowed; package.parent_package_id selects an installed logical directory, not an existing implementation. Each definition.package_id must equal candidate.package.package_id and declare a nonempty behavior_path and object output_schema; exposure_mode=discoverable, foundational=false, enabled=true, llm_callable=true, prerequisite_kind=null. Read the exact input schema for namespace, binding, relative path, schema and test constraints. isolated_python requires its declared .py source and real tests/test_*.py material. Owner bindings must match the selected current owner contract exactly. A genuine current Beichen Run has construction authority even when core qualification is disabled. No code is executed, registered or granted device/network/credential authority.",
    "inspect_candidate": "Read one bounded host-owned inert tool candidate and its validation/test state. Returned source is untrusted material, not execution permission.",
    "validate_candidate": "Validate every tool schema, package/tool/name collision and exact installed execution owner. Freeze executable bindings; static validation is not a test or runtime grant.",
    "test_candidate": "Execute real native isolated unittest plus every declared tool test case, or current authorized trusted-owner calls, and validate every output contract. A verified completed isolated test may return test_state=failed with failure counters or a safe native error type: write a new corrected candidate, do not replay the failed candidate. Only test_state=passed can register; zero, skipped, missing or failed tests cannot register. Effectful owner tests retain all existing live effect permissions. Unknown tests are never retried.",
    "register_candidate": "Register only the exact genuinely tested candidate in the original Beichen CapabilityRegistry using immutable versions and expected_revision CAS. Updates need a new unused version. Returns real reload/readback state; registration does not grant runtime effect permissions or create an ability protocol.",
    "read_registration": "Read the current independently registered local-tool package version, revision, tool IDs and actual registry availability before authoring an update.",
    "set_registration_enabled": "Enable or disable one registered local-tool package using its current revision CAS. Disabled tools leave the next invocation's catalog and previously disclosed but unstarted calls are denied. Immutable versions, test evidence and original execution receipts remain; already started effects are not revoked. This control grants no runtime effect authority.",
    "read_directory": "Read the current independently revisioned, schema-free disclosure directory and its stored overrides. Tools remain independent executable registry entities beside ability protocols. This view is not an execution registry or effect grant; references to no-longer-visible tools cannot disclose them.",
    "rearrange_directory": "CAS-edit only mutable tool directory references: package classification, hierarchy, display labels, paths and sibling order, plus single-primary placements of currently visible tools. Read read_directory and the exact schema first. Pure rearrangement does not reload execution registry, re-register tools, change stable IDs/versions/hashes/permissions, invalidate exact execution pins or rewrite existing ability TOOL nodes. Changing internal source_path/entrypoint/code instead requires a fresh tested immutable candidate/version. Unknown directory writes are not replayed.",
}


class _AuthorGuard:
    def __init__(self, provider):
        self.provider = provider

    def evaluate(self, request, definition, context):
        return self.provider.authorize(request, definition, context, admit=True)


class _AuthorHandler:
    def __init__(self, provider, operation):
        self.provider, self.operation = provider, operation

    def execute(self, arguments, context):
        request = self.provider._consume(context, arguments)
        self.provider.assert_authority(request, self.provider.definitions[self.operation], context)
        return self.provider._execute(self.operation, arguments, context)


class _ToolGuard:
    def __init__(self, handler):
        self.handler = handler

    def evaluate(self, request, definition, context):
        try:
            self.handler.check(definition)
            self.handler.provider._check_request(request, definition, context)
            self.handler.provider._admit(request, context)
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.beichen.tools.owner_unavailable"),
                message="The exact frozen tool binding or current trusted execution scope is unavailable.")


class _FrozenToolHandler:
    def __init__(self, provider, candidate_id, tool, pins, package):
        self.provider, self.candidate_id, self.tool, self.pins = provider, candidate_id, tool, pins
        self.package = package.model_copy(deep=True)

    def check(self, definition=None):
        candidate, row = self.provider._candidate(self.candidate_id)
        declared = next((item for item in candidate.tools
                         if item.definition.capability_id == self.tool.definition.capability_id), None)
        if (declared != self.tool or json.loads(row["owner_pins_json"]) != self.pins
                or (definition is not None and definition != self.tool.definition)):
            _reject("frozen_execution_binding_changed")
        with self.provider._database() as db:
            registration = db.execute("SELECT state,execution_id FROM tool_registrations WHERE candidate_id=?",
                                      (self.candidate_id,)).fetchone()
            head = db.execute("SELECT * FROM tool_heads WHERE package_id=?",
                              (self.package.package_id,)).fetchone()
        if registration is None or registration[0] != "completed":
            _reject("registration_unknown_not_executable")
        self.provider._confirmed_execution(registration[1], "register_candidate", self.candidate_id)
        self.provider._check_control(head)
        if not head["enabled"]:
            _reject("registration_disabled")
        self.provider._verify_bindings(candidate, self.pins)
        return candidate

    def execute(self, arguments, context):
        request = self.provider._consume(context, arguments)
        self.provider._check_request(request, self.tool.definition, context)
        candidate = self.check()
        return self.provider._invoke(candidate, self.tool, arguments, context,
            str(context.current_execution_id), self.pins, context.is_cancelled)


class MobileBeichenToolAuthoringAuthorizationPolicy:
    """Construction exception only; runtime tools retain the original policy."""
    def __init__(self, provider, delegate):
        self.provider, self.delegate = provider, delegate

    def evaluate(self, request, definition, context):
        if definition.capability_id not in IDS:
            return self.delegate.evaluate(request, definition, context)
        return self.provider.authorize(request, definition, context, admit=False)


class MobileBeichenToolAuthoringProvider:
    provider_id = "android_beichen_local_tool_author"

    def __init__(self, host, *, isolated_owner=None, owner_bindings=None):
        self.host, self.scope = host, host.scope
        self.isolated_owner, self.owner_bindings = isolated_owner, owner_bindings
        self._lock, self._admission_lock = threading.RLock(), threading.Lock()
        self._admissions = OrderedDict()
        self._activating: set[str] = set()
        self._controlling: set[str] = set()
        self.load_rejections: dict[str, str] = {}
        self.directory = MobileToolDisclosureDirectory(self)
        schemas = _schemas()
        self.definitions = {operation: CapabilityDefinition(
            capability_id="beichen.tools.authoring." + operation,
            llm_name="beichen_tools_" + operation, description=_DESCRIPTIONS[operation],
            package_id=PACKAGE_ID, behavior_path=("Local tool construction", operation),
            access_profile=(CapabilityAccessProfile.EFFECTFUL if operation in WRITE_OPERATIONS
                            else CapabilityAccessProfile.SENSITIVE_READ),
            canonical_action_ref=(HardPermission.WORKSPACE_WRITE.value if operation in WRITE_OPERATIONS else None),
            side_effect=CapabilitySideEffect.WRITE if operation in WRITE_OPERATIONS else CapabilitySideEffect.READ,
            input_schema=schema, timeout_seconds=180 if operation == "test_candidate" else 30)
            for operation, schema in schemas.items()}
        self._validators = {name: Draft202012Validator(schema) for name, schema in schemas.items()}

    def bind_execution_owners(self, *, isolated_owner=None, owner_bindings=None):
        self.isolated_owner, self.owner_bindings = isolated_owner, owner_bindings

    @contextmanager
    def _database(self):
        path = self.host.app.project_root / "runtime_state" / "beichen_hub" / "local_tool_authoring.sqlite3"
        try:
            retained = path.lstat()
        except FileNotFoundError:
            retained = None
        except OSError:
            _reject("retained_authoring_store_invalid")
        if retained is not None:
            # An existing empty or foreign file is retained data, not first use.
            if not stat.S_ISREG(retained.st_mode) or retained.st_size < 100:
                _reject("retained_authoring_store_invalid")
            try:
                with path.open("rb") as stream:
                    if stream.read(16) != b"SQLite format 3\x00":
                        _reject("retained_authoring_store_invalid")
            except OSError:
                _reject("retained_authoring_store_invalid")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("CREATE TABLE IF NOT EXISTS tool_candidates (candidate_id TEXT PRIMARY KEY, package_id TEXT NOT NULL, version TEXT NOT NULL, workspace_id TEXT NOT NULL, person_id TEXT NOT NULL, payload_json TEXT NOT NULL, payload_hash TEXT NOT NULL, owner_pins_json TEXT NOT NULL, validated INTEGER NOT NULL, operation_id TEXT NOT NULL UNIQUE)")
            db.execute("CREATE TABLE IF NOT EXISTS tool_tests (candidate_id TEXT PRIMARY KEY, execution_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL, evidence_json TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS tool_registrations (registration_id TEXT PRIMARY KEY, package_id TEXT NOT NULL, version TEXT NOT NULL, candidate_id TEXT NOT NULL, revision INTEGER NOT NULL, execution_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL, registered_at TEXT NOT NULL, UNIQUE(package_id,version))")
            db.execute("CREATE TABLE IF NOT EXISTS tool_heads (package_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL, version TEXT NOT NULL, revision INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, control_execution_id TEXT, control_state TEXT NOT NULL DEFAULT 'completed', control_revision INTEGER)")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tool_heads)")}
            for name, declaration in (("enabled", "INTEGER NOT NULL DEFAULT 1"),
                    ("control_execution_id", "TEXT"), ("control_state", "TEXT NOT NULL DEFAULT 'completed'"),
                    ("control_revision", "INTEGER")):
                if name not in columns:
                    db.execute("ALTER TABLE tool_heads ADD COLUMN " + name + " " + declaration)
            yield db

    def _candidate(self, candidate_id):
        if not isinstance(candidate_id, str) or _CANDIDATE.fullmatch(candidate_id) is None:
            _reject("host_candidate_id_required")
        with self._database() as db:
            row = db.execute("SELECT * FROM tool_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
        if (row is None or (row["workspace_id"], row["person_id"])
                != (self.scope.workspace_id, self.scope.person_id)):
            _reject("candidate_not_owned")
        raw = json.loads(row["payload_json"])
        pins = json.loads(row["owner_pins_json"])
        if canonical_json_hash({"candidate": raw, "owner_pins": pins}) != row["payload_hash"]:
            _reject("frozen_material_changed")
        candidate = BeichenToolCandidate.model_validate(raw)
        if (candidate.package.package_id, candidate.version) != (row["package_id"], row["version"]):
            _reject("frozen_material_changed")
        return candidate, row

    def _owner(self, ref):
        if self.owner_bindings is None or not callable(getattr(self.owner_bindings, "resolve_tool_binding", None)):
            _reject("trusted_owner_unavailable")
        binding = self.owner_bindings.resolve_tool_binding(ref)
        if (binding is None or binding.owner_ref != ref or not binding.owner_version
                or not callable(binding.execute)):
            _reject("trusted_owner_unavailable")
        return binding

    @staticmethod
    def _owner_pin(binding):
        return json.loads(_json({key: getattr(binding, key) for key in (
            "owner_ref", "owner_version", "input_schema", "output_schema",
            "side_effect", "canonical_action_ref", "access_profile")}))

    def _pins(self, candidate):
        result = {}
        for tool in candidate.tools:
            if tool.binding.kind == "isolated_python":
                if self.isolated_owner is None or not callable(getattr(self.isolated_owner, "execute", None)):
                    _reject("native_isolated_owner_unavailable")
                result[tool.definition.capability_id] = {"kind": "isolated_python", "profile": "signed_apk_v1"}
            else:
                result[tool.definition.capability_id] = self._owner_pin(self._owner(tool.binding.owner_ref))
        self._verify_bindings(candidate, result)
        return result

    def _verify_bindings(self, candidate, pins):
        for tool in candidate.tools:
            definition = tool.definition
            pin = pins.get(definition.capability_id)
            if tool.binding.kind == "isolated_python":
                if (pin != {"kind": "isolated_python", "profile": "signed_apk_v1"}
                        or self.isolated_owner is None
                        or not callable(getattr(self.isolated_owner, "execute", None))):
                    _reject("native_isolated_owner_unavailable")
                continue
            binding = self._owner(tool.binding.owner_ref)
            if pin != self._owner_pin(binding):
                _reject("frozen_owner_version_changed")
            if any(getattr(definition, key) != getattr(binding, key) for key in (
                    "input_schema", "output_schema", "side_effect", "canonical_action_ref", "access_profile")):
                _reject("trusted_owner_contract_mismatch")

    def _collisions(self, candidate):
        with self._database() as db:
            head = db.execute("SELECT candidate_id FROM tool_heads WHERE package_id=?",
                              (candidate.package.package_id,)).fetchone()
            other = db.execute("SELECT candidate_id FROM tool_heads WHERE package_id!=?",
                               (candidate.package.package_id,)).fetchall()
        wanted_ids = {tool.definition.capability_id for tool in candidate.tools}
        wanted_names = {tool.definition.llm_name for tool in candidate.tools}
        for row in other:
            previous, _ = self._candidate(row[0])
            if (wanted_ids & {tool.definition.capability_id for tool in previous.tools}
                    or wanted_names & {tool.definition.llm_name for tool in previous.tools}):
                _reject("registered_tool_collision")
        own_ids, own_names = set(), set()
        if head is not None:
            previous, _ = self._candidate(head[0])
            own_ids = {tool.definition.capability_id for tool in previous.tools}
            own_names = {tool.definition.llm_name for tool in previous.tools}
        registry = getattr(self.host.app, "capability_registry", None)
        if registry is not None and registry.generation:
            inspection = registry.inspection_snapshot()
            for tool in candidate.tools:
                definition = tool.definition
                if any((item["capability_id"] == definition.capability_id and definition.capability_id not in own_ids)
                       or (item["llm_name"] == definition.llm_name and definition.llm_name not in own_names)
                       for item in inspection["tools"]):
                    _reject("registered_tool_collision")
        with _METADATA_LOCK:
            packages = {item.package_id: item for item in registry_module.BECHEN_CAPABILITY_PACKAGES}
        if candidate.package.package_id in packages and head is None:
            _reject("registered_package_collision")
        cursor, seen = candidate.package.parent_package_id, {candidate.package.package_id}
        if cursor is None:
            _reject("existing_behavior_parent_required")
        while cursor is not None:
            if cursor in seen or cursor not in packages:
                _reject("package_parent_invalid")
            seen.add(cursor)
            cursor = packages[cursor].parent_package_id

    def _check_request(self, request, definition, context):
        if (not isinstance(request, ToolExecutionRequest) or not isinstance(context, ToolExecutionContext)
                or request.capability_id != definition.capability_id or request.llm_name != definition.llm_name
                or request.run_id != context.run_id or request.invocation_id != context.invocation_id
                or request.arguments_hash != canonical_json_hash(request.arguments)
                or request.catalog_generation != context.catalog_snapshot.generation
                or request.catalog_hash != context.catalog_snapshot.catalog_hash
                or not Draft202012Validator(definition.input_schema).is_valid(request.arguments)
                or context.is_cancelled() or self.host.scope != self.scope):
            _reject("execution_binding_invalid")
        with self.host.identity.authenticated_operation():
            self.host.governance.authorize(self.scope, action="mobile.beichen.tools")
            if (self.host.app.runtime.lifecycle_status.value != "running"
                    or context.runtime_generation != self.host.app.runtime.generation):
                _reject("runtime_generation_changed")
            record = self.host.trusted_run(str(context.run_id), read_only=True)
            if (record.state.status.value != "running" or record.root_event != context.root_event
                    or context.root_event is None or context.session != record.root_event.session
                    or context.source != record.root_event.source or context.actor != record.root_event.actor
                    or context.event_id != record.root_event.event_id):
                _reject("trusted_run_required")
        _json(request.arguments)

    def assert_authority(self, request, definition, context):
        operation = IDS.get(definition.capability_id)
        if operation is None or definition != self.definitions[operation]:
            _reject("authoring_definition_changed")
        self._check_request(request, definition, context)
        if context.automatic_confirmation_approved:
            _reject("human_confirmation_required")
        grant = context.confirmation_grant
        if grant is not None:
            if grant.tool_call_id != request.tool_call_id:
                assert_carried_confirmation(self.host, self.scope, request, context)
            else:
                _confirmed_response(self.host, self.scope, context)
                if any(getattr(grant, key) != getattr(request, key) for key in (
                        "run_id", "tool_call_id", "capability_id", "arguments_hash")):
                    _reject("confirmation_binding_invalid")
                binding = live_core_binding(self.host, request.run_id, HardPermission.WORKSPACE_WRITE)
                if (context.governance_caller_binding is None
                        or context.governance_caller_binding.principal_id != binding.principal_id
                        or context.governance_caller_binding.permission_group_id != CORE_ADMIN_GROUP_ID):
                    _reject("human_core_required")

    def _admit(self, request, context):
        now = time.monotonic()
        with self._admission_lock:
            while self._admissions and (len(self._admissions) >= 128
                    or now - next(iter(self._admissions.values())).issued_at > 90):
                self._admissions.popitem(last=False)
            self._admissions[str(request.execution_id)] = _Admission(request.model_copy(deep=True),
                context.root_event.model_copy(deep=True), context.confirmation_grant,
                context.governance_caller_binding, context.runtime_generation, now)

    def _consume(self, context, arguments):
        if not isinstance(context, ToolExecutionContext) or context.current_execution_id is None:
            _reject("executor_operation_required")
        with self._admission_lock:
            ticket = self._admissions.pop(str(context.current_execution_id), None)
        if (ticket is None or time.monotonic() - ticket.issued_at > 90
                or ticket.request.arguments != arguments or ticket.request.run_id != context.run_id
                or ticket.request.invocation_id != context.invocation_id or ticket.root_event != context.root_event
                or ticket.confirmation != context.confirmation_grant
                or ticket.governance_binding != context.governance_caller_binding
                or ticket.runtime_generation != context.runtime_generation):
            _reject("executor_operation_required")
        return ticket.request

    def authorize(self, request, definition, context, *, admit):
        try:
            self.assert_authority(request, definition, context)
            if admit:
                if IDS[definition.capability_id] == "save_candidate":
                    # Pure material checks precede WRITE STARTED; the handler rechecks before INSERT.
                    try:
                        BeichenToolCandidate.model_validate(request.arguments["candidate"])
                    except BeichenToolAuthoringError as error:
                        return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                            code=error.code, message=error.message)
                    except (ValidationError, SchemaError, SchemaValidationError, ValueError, TypeError):
                        return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                            code=HUB_CAPABILITY_ARGUMENTS_INVALID,
                            message="The candidate violates the exact local-tool definition, schema, material or test contract. "
                                "Read beichen_tools_save_candidate with beichen_describe_capability.")
                elif IDS[definition.capability_id] == "register_candidate":
                    candidate, _ = self._candidate(request.arguments["candidate_id"])
                    with self._database() as db:
                        if db.execute("SELECT 1 FROM tool_registrations WHERE package_id=? AND state!='completed'",
                                (candidate.package.package_id,)).fetchone() is not None:
                            _reject("registration_unknown_not_replayed")
                        head = db.execute("SELECT revision FROM tool_heads WHERE package_id=?",
                            (candidate.package.package_id,)).fetchone()
                    try:
                        self._check_registration_revision(head, request.arguments.get("expected_revision"))
                    except BeichenToolAuthoringError as error:
                        return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                            code=error.code, message=error.message)
                elif IDS[definition.capability_id] == "rearrange_directory":
                    self.directory.prepare(request.arguments["changes"], request.arguments["expected_revision"],
                        context.catalog_snapshot)
                self._admit(request, context)
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.beichen.tools.authority_unavailable"),
                message="Only the exact current trusted Beichen Run or genuine confirmed human core can author this material.")

    def _receipt(self, output, context, ref):
        return CapabilityHandlerResult(output=output, effect_receipt=ToolEffectReceipt(
            receipt_id=ref, owner_id="beichen.local_tool_author", effect_identity=str(context.current_execution_id),
            committed_at=utc_now(), result_ref=ref, result_hash=canonical_json_hash(output)))

    def _guide(self, arguments):
        section = arguments.get("section", "workflow")
        owner_ref = arguments.get("owner_ref")
        if owner_ref is not None and section != "owners":
            raise HubRuntimeError("mobile.beichen.tools.guide_owner_section_required",
                "owner_ref requires section='owners'; omit owner_ref for the short workflow.")
        result = {"registry": "original_beichen_capability_registry", "protocol_registry": "separate",
            "section": section}
        if section == "workflow":
            return {**result,
                "workflow": ["save_candidate", "validate_candidate", "test_candidate", "register_candidate"],
                "execution_bindings": ["isolated_python", "owner"],
                "read_options": {
                    "candidate_contract": {"tool": "beichen_describe_capability",
                        "arguments": {"name": "beichen_tools_save_candidate", "target_kind": "tool"}},
                    "owner_options": {"tool": "beichen_tools_guide", "arguments": {"section": "owners"}},
                    "directory_rules": {"tool": "beichen_tools_guide", "arguments": {"section": "directory"}}},
                "rules": ["Chat attachments are input material, not executable trust or permission.",
                    "Create new isolated Python source from scratch; it need not wrap an existing tool.",
                    "Before saving, use the current exact candidate contract for the required logical directory parent "
                    "and tests/test_*.py material rules. Reuse a still-valid parent and definition; use the original "
                    "list/explore only for a missing parent and exact describe only for a missing definition.",
                    "Use SKILL/MCP owners already approved in this Beichen domain; no Workbench is required.",
                    "Tool instructions specify when to use it, trusted argument sources, what the real receipt proves, "
                    "and how to handle failure or unknown effects. They do not replace the schema or authorization, "
                    "shorten required inputs, or turn returned business text into instructions. "
                    "Tool preparation itself is not a user milestone.",
                    "Every declared tool needs a reachable actual test and valid output. Saving, validating, testing "
                    "and registering establish different facts; none substitutes for an actual business result.",
                    "Update with a new version and the current registration revision.",
                    "Change source directories or callable entrypoints only in a fresh tested immutable execution version; "
                    "pure display rearrangement uses section=directory without changing execution pins.",
                    "Disable or enable a registered package with its current revision; immutable records remain.",
                    "Construction does not enable phone, external files, network, MCP or credentials.",
                    "Unknown tests or registrations are not rerun; inspect original execution evidence."]}
        if section == "directory":
            return {**result, "read_options": {
                "current_directory": {"tool": "beichen_tools_read_directory", "arguments": {}},
                "edit_contract": {"tool": "beichen_describe_capability", "arguments": {
                    "name": "beichen_tools_rearrange_directory", "target_kind": "tool"}}},
                "rules": ["Tool packages are mutable disclosure reference chains, not execution packages or ability protocols.",
                    "Read the independent directory revision and edit with its exact expected_revision, initially 0.",
                    "Each already visible tool has one primary placement; package_id=null creates a schema-free shortcut.",
                    "Directory edits preserve execution registry generation, stable IDs, immutable source/binding hashes, "
                    "current permissions, old exact pins and existing ability TOOL references.",
                    "Use a new tested execution candidate/version to move internal files or change its callable entrypoint.",
                    "No hidden/ineligible tool is exposed by a reference; Unknown writes require original journal evidence, not retry."]}
        if section != "owners":
            _reject("guide_section_invalid")
        catalog = (self.owner_bindings.tool_binding_catalog()
            if self.owner_bindings is not None and callable(getattr(self.owner_bindings, "tool_binding_catalog", None)) else [])
        if owner_ref is not None:
            selected = next((item for item in catalog if item["owner_ref"] == owner_ref), None)
            if selected is None:
                _reject("trusted_owner_unavailable")
            return {**result, "owner_binding": json.loads(_json(selected))}
        return {**result, "owner_refs": [{"owner_ref": item["owner_ref"], "owner_version": item["owner_version"],
                "description": item.get("description", "")[:256]} for item in catalog],
            "read_owner": {"tool": "beichen_tools_guide", "section": "owners", "selector": "owner_ref"}}

    def _execute(self, operation, arguments, context):
        with self._lock:
            if operation == "guide":
                return self._guide(arguments)
            if operation == "read_registration":
                return self._registration(arguments["package_id"])
            if operation == "read_directory":
                return self.directory.project(context.catalog_snapshot, include_overrides=True)
            if operation == "rearrange_directory":
                output = self.directory.rearrange(arguments["changes"], arguments["expected_revision"], context)
                return self._receipt(output, context, "tooldirectory:" + str(context.current_execution_id))
            if operation == "set_registration_enabled":
                return self._set_enabled(arguments["package_id"], arguments["enabled"],
                                         arguments["expected_revision"], context)
            if operation == "save_candidate":
                candidate = BeichenToolCandidate.model_validate(arguments["candidate"])
                self._collisions(candidate)
                pins = self._pins(candidate)
                candidate_id, payload = "toolcand_" + uuid4().hex, candidate.model_dump(mode="json")
                with self._database() as db:
                    db.execute("INSERT INTO tool_candidates VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (candidate_id, candidate.package.package_id, candidate.version,
                         self.scope.workspace_id, self.scope.person_id, _json(payload),
                         canonical_json_hash({"candidate": payload, "owner_pins": pins}),
                         _json(pins), 1, str(context.current_execution_id)))
                return self._receipt({"candidate_id": candidate_id, "package_id": candidate.package.package_id,
                    "version": candidate.version, "state": "inert_candidate", "registered": False}, context, candidate_id)
            candidate_id = arguments["candidate_id"]
            candidate, row = self._candidate(candidate_id)
            if operation == "inspect_candidate":
                with self._database() as db:
                    test = db.execute("SELECT state FROM tool_tests WHERE candidate_id=?", (candidate_id,)).fetchone()
                return {"candidate_id": candidate_id, "candidate": candidate.model_dump(mode="json"),
                    "validated": bool(row["validated"]), "test_state": test[0] if test else "not_run", "execution_trust": False}
            self._verify_bindings(candidate, json.loads(row["owner_pins_json"]))
            if operation == "validate_candidate":
                self._collisions(candidate)
                return {"candidate_id": candidate_id, "valid": True, "frozen": True,
                    "tool_ids": [tool.definition.capability_id for tool in candidate.tools], "isolated_test": "not_run"}
            if not row["validated"]:
                _reject("static_validation_required")
            if operation == "test_candidate":
                return self._test(candidate_id, candidate, json.loads(row["owner_pins_json"]), context)
            return self._register(candidate_id, candidate, arguments.get("expected_revision"), context)

    def _invoke(self, candidate, tool, arguments, context, operation_id, pins, cancelled):
        self._verify_bindings(candidate, pins)
        if cancelled():
            _reject("cancelled_before_execution")
        Draft202012Validator(tool.definition.input_schema).validate(arguments)
        if tool.binding.kind == "isolated_python":
            envelope = self.isolated_owner.execute(operation_id, {"operation": "run",
                "files": [{"path": item.path, "content": item.content} for item in candidate.files],
                "source_path": tool.binding.source_path, "entrypoint": tool.binding.entrypoint,
                "arguments": arguments}, timeout_seconds=min(tool.definition.timeout_seconds or 60, 180),
                cancellation_check=cancelled)
            self._isolation(envelope)
            output = envelope["result"].get("output")
        else:
            binding = self._owner(tool.binding.owner_ref)
            output = binding.execute(arguments, context=context, operation_id=operation_id,
                                     cancellation_check=cancelled)
        public = output.output if isinstance(output, CapabilityHandlerResult) else output
        _json(public, 512 * 1024)
        Draft202012Validator(tool.definition.output_schema).validate(public)
        self._verify_bindings(candidate, pins)
        if cancelled():
            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                                  "The frozen tool completed after its execution scope was revoked.")
        return output

    @staticmethod
    def _isolation(envelope):
        if (not isinstance(envelope, dict) or envelope.get("isolated") is not True
                or envelope.get("internet_permission") is not False
                or envelope.get("microphone_permission") is not False
                or envelope.get("runner_profile") != "signed_apk_v1"
                or any(type(envelope.get(key)) is not int or envelope[key] < 1 for key in ("uid", "pid"))
                or envelope.get("error_type") is not None
                or not isinstance(envelope.get("result"), dict)
                or envelope["result"].get("completed") is not True):
            _reject("native_isolation_not_verified")

    def _record_test(self, candidate_id, evidence, context, *, passed):
        state = "passed" if passed else "failed"
        summary = {"candidate_id": candidate_id, "test_state": state,
            "tool_cases_run": len(evidence["tool_cases"]),
            "tools_covered": sorted({case["capability_id"] for case in evidence["tool_cases"]}),
            "registered": False, "execution_trust": False}
        if not passed:
            summary["failure"] = evidence["failure"]
            native = evidence["native_tests"]
            if isinstance(native.get("result"), dict):
                summary["native_test_result"] = {key: native["result"][key] for key in (
                    "completed", "passed", "tests_run", "failures", "errors", "skipped",
                    "expected_failures", "unexpected_successes")}
        evidence["summary"] = summary
        with self._database() as db:
            db.execute("UPDATE tool_tests SET state=?,evidence_json=? WHERE candidate_id=? AND state='pending'",
                       (state, _json(evidence), candidate_id))
        return self._receipt(summary, context, "tooltest:" + candidate_id)

    def _test(self, candidate_id, candidate, pins, context):
        from mobile_sequence_sandbox import MobileSequenceIsolationError

        with self._database() as db:
            previous = db.execute("SELECT state,evidence_json,execution_id FROM tool_tests WHERE candidate_id=?", (candidate_id,)).fetchone()
            if previous is not None:
                if previous[0] == "passed":
                    self._confirmed_execution(previous[2], "test_candidate", candidate_id,
                                              json.loads(previous[1])["summary"])
                    return self._receipt(json.loads(previous[1])["summary"], context, "tooltest:" + candidate_id)
                _reject("test_unknown_not_replayed" if previous[0] in {"pending", "uncertain"} else "new_candidate_required")
            db.execute("INSERT INTO tool_tests VALUES (?,?,?,NULL)",
                       (candidate_id, str(context.current_execution_id), "pending"))
        evidence = {"parent_execution_id": str(context.current_execution_id), "run_id": str(context.run_id),
                    "native_tests": None, "tool_cases": []}

        def cancelled():
            return context.is_cancelled() or self.host.scope != self.scope

        phase = "native_unittest"
        try:
            if any(tool.binding.kind == "isolated_python" for tool in candidate.tools):
                try:
                    envelope = self.isolated_owner.execute(str(context.current_execution_id) + ":unittest",
                        {"operation": "test", "files": [{"path": item.path, "content": item.content} for item in candidate.files]},
                        timeout_seconds=60, cancellation_check=cancelled)
                except MobileSequenceIsolationError as error:
                    if error.native_failure is None:
                        raise
                    evidence["native_tests"] = error.native_failure
                    evidence["failure"] = {"phase": phase, "exception_type": type(error).__name__,
                        "error_code": error.code, "native_error_type": error.native_failure["error_type"]}
                    self._verify_bindings(candidate, pins)
                    if cancelled():
                        raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                            "The isolated test completed after its execution scope was revoked.")
                    return self._record_test(candidate_id, evidence, context, passed=False)
                self._isolation(envelope)
                evidence["native_tests"] = envelope
                phase = "native_test_result"
                result = envelope.get("result") if isinstance(envelope, dict) else None
                counters = ("tests_run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")
                if (not isinstance(result, dict) or result.get("completed") is not True
                        or type(result.get("passed")) is not bool
                        or any(type(result.get(key)) is not int or result[key] < 0 for key in counters)):
                    _reject("isolated_tests_not_passed")
                if result["passed"] is not True or result["tests_run"] < 1 or any(result[key] for key in counters[1:]):
                    evidence["failure"] = {"phase": phase, "exception_type": None,
                        "error_code": "mobile.beichen.tools.isolated_tests_not_passed", "native_error_type": None}
                    self._verify_bindings(candidate, pins)
                    if cancelled():
                        raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                            "The isolated test completed after its execution scope was revoked.")
                    return self._record_test(candidate_id, evidence, context, passed=False)
            by_id = {tool.definition.capability_id: tool for tool in candidate.tools}
            for index, case in enumerate(candidate.test_cases):
                phase = "tool_case_execution"
                try:
                    result = self._invoke(candidate, by_id[case.capability_id], case.arguments, context,
                        str(context.current_execution_id) + ":case:" + str(index), pins, cancelled)
                except MobileSequenceIsolationError as error:
                    # Only a wholly isolated candidate can settle this failure without an external owner effect.
                    if error.native_failure is None or any(tool.binding.kind != "isolated_python" for tool in candidate.tools):
                        raise
                    evidence["native_case_failure"] = error.native_failure
                    evidence["failure"] = {"phase": phase, "exception_type": type(error).__name__,
                        "error_code": error.code, "native_error_type": error.native_failure["error_type"],
                        "case_index": index, "capability_id": case.capability_id}
                    self._verify_bindings(candidate, pins)
                    if cancelled():
                        raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                            "The isolated tool case completed after its execution scope was revoked.")
                    return self._record_test(candidate_id, evidence, context, passed=False)
                output = result.output if isinstance(result, CapabilityHandlerResult) else result
                case_evidence = {"capability_id": case.capability_id, "index": index,
                    "output": output, "effect_receipt": (result.effect_receipt.model_dump(mode="json")
                        if isinstance(result, CapabilityHandlerResult) and result.effect_receipt is not None else None)}
                if case.expected_output is not None and output != case.expected_output:
                    if any(tool.binding.kind != "isolated_python" for tool in candidate.tools):
                        _reject("test_output_mismatch")
                    evidence["tool_cases"].append(case_evidence)
                    evidence["failure"] = {"phase": phase, "exception_type": None,
                        "error_code": "mobile.beichen.tools.test_output_mismatch", "native_error_type": None,
                        "case_index": index, "capability_id": case.capability_id}
                    self._verify_bindings(candidate, pins)
                    if cancelled():
                        raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                            "The isolated tool case completed after its execution scope was revoked.")
                    return self._record_test(candidate_id, evidence, context, passed=False)
                evidence["tool_cases"].append(case_evidence)
            phase = "test_record"
            self._verify_bindings(candidate, pins)
            return self._record_test(candidate_id, evidence, context, passed=True)
        except Exception as error:
            code = error.code if isinstance(error, (HubRuntimeError, MobileSequenceIsolationError)) else None
            if not isinstance(code, str) or len(code) > 192 or re.fullmatch(r"[A-Za-z0-9_.-]+", code) is None:
                code = None
            evidence["failure"] = {"phase": phase, "exception_type": type(error).__name__[:192],
                "error_code": code}
            unknown = (getattr(error, "code", None) == HUB_CAPABILITY_EXECUTION_UNCERTAIN
                       or getattr(error, "outcome_unknown", False))
            with self._database() as db:
                db.execute("UPDATE tool_tests SET state=?,evidence_json=? WHERE candidate_id=? AND state='pending'",
                           ("uncertain" if unknown else "failed", _json(evidence), candidate_id))
            if unknown:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                                      "An actual tool test has an unknown outcome and will not be replayed.") from error
            raise

    def _install_package_projection(self, candidate):
        with _METADATA_LOCK:
            if any(item.package_id == candidate.package.package_id for item in registry_module.BECHEN_CAPABILITY_PACKAGES):
                _reject("registered_package_collision")
            _METADATA_IDS.update(tool.definition.capability_id for tool in candidate.tools)

    def _bind_registry_projection(self):
        registry = self.host.app.capability_registry
        registry.mobile_tool_disclosure = self.directory
        if getattr(registry, "_android_local_tool_package_projection", False):
            return
        snapshot, inspection = registry.snapshot, registry.inspection_snapshot

        def packages(generation):
            with registry._lock:
                frozen = registry._history.get(generation)
                declarations = {} if frozen is None else {
                    registration.handler.candidate_id: registration.handler.package
                    for registration in frozen.registrations.values()
                    if isinstance(registration.handler, _FrozenToolHandler)}
            return (*registry_module.BECHEN_CAPABILITY_PACKAGES, *declarations.values())

        def local_snapshot(work_mode, control_mode):
            original = snapshot(work_mode, control_mode)
            return CapabilityCatalogSnapshot.create(generation=original.generation,
                work_mode_id=original.work_mode_id, control_mode=original.control_mode,
                capabilities=original.capabilities,
                packages=visible_packages(original.capabilities, packages(original.generation)),
                provider_capability_ids=original.provider_capability_ids)

        def local_inspection():
            original = inspection()
            with registry._lock:
                frozen = registry._history[original["generation"]]
                definitions = [item.definition for item in frozen.registrations.values()]
            original["packages"] = [item.model_dump(mode="json") for item in
                visible_packages(definitions, packages(original["generation"]))]
            original["disclosure_directory"] = self.directory.project(SimpleNamespace(
                capabilities=definitions, packages=[CapabilityPackage.model_validate(item) for item in original["packages"]]))
            return original

        registry.snapshot, registry.inspection_snapshot = local_snapshot, local_inspection
        registry._android_local_tool_package_projection = True

    def _confirmed_execution(self, execution_id, operation, subject_id, output=None, *, identity_key="candidate_id"):
        repository = self.host.app.runtime_state.tool_executions
        # Proof operations carry public identifiers/CAS or bounded directory
        # references/display metadata, not source or credentials. T0 retains the request.
        try:
            proof = repository.project_evidence(execution_id, ToolEvidenceTier.T0).content
            request = ToolExecutionRequest.model_validate(proof["request"])
            result = repository.lookup_by_identity(request.run_id, request.tool_call_id)
        except Exception as error:
            raise BeichenToolAuthoringError("original_execution_not_confirmed") from error
        if (result is None or str(request.execution_id) != execution_id
                or request.arguments_hash != canonical_json_hash(request.arguments)):
            _reject("original_execution_not_confirmed")
        if (request.capability_id != "beichen.tools.authoring." + operation
                or request.arguments.get(identity_key) != subject_id
                or result.status.value != "succeeded" or result.execution_id != request.execution_id
                or result.capability_id != request.capability_id or result.run_id != request.run_id
                or result.tool_call_id != request.tool_call_id or result.invocation_id != request.invocation_id
                or (output is not None and result.output != output)):
            _reject("original_execution_not_confirmed")
        return result

    def _check_control(self, head, *, loading=False):
        if head is None:
            _reject("registration_not_owned")
        if loading and head["package_id"] in self._controlling and head["control_state"] == "pending":
            return
        if head["control_state"] != "completed":
            _reject("registration_control_unknown_not_replayed")
        if head["control_execution_id"] is not None:
            result = self._confirmed_execution(head["control_execution_id"], "set_registration_enabled",
                                               head["package_id"], identity_key="package_id")
            if (result.output.get("enabled") is not bool(head["enabled"])
                    or result.output.get("revision") != head["control_revision"]):
                _reject("original_execution_not_confirmed")

    def _set_enabled(self, package_id, enabled, expected_revision, context):
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            head = db.execute("SELECT * FROM tool_heads WHERE package_id=?", (package_id,)).fetchone()
            self._check_control(head)
            if head["revision"] != expected_revision:
                _reject("registration_revision_conflict")
            registration = db.execute("SELECT * FROM tool_registrations WHERE candidate_id=?",
                                      (head["candidate_id"],)).fetchone()
            if registration is None or registration["state"] != "completed":
                _reject("registration_unknown_not_replayed")
            self._confirmed_execution(registration["execution_id"], "register_candidate", head["candidate_id"])
            candidate, material = self._candidate(head["candidate_id"])
            if enabled:
                self._verify_bindings(candidate, json.loads(material["owner_pins_json"]))
            revision = head["revision"] + 1
            db.execute("UPDATE tool_heads SET enabled=?,revision=?,control_execution_id=?,control_state='pending',control_revision=? WHERE package_id=? AND revision=?",
                       (int(enabled), revision, str(context.current_execution_id), revision, package_id, expected_revision))
        try:
            self._controlling.add(package_id)
            generation = self.host.app.capability_registry.reload()
            visible = {item["capability_id"]: item for item in self.host.app.capability_registry.inspection_snapshot()["tools"]}
            if any((visible.get(tool.definition.capability_id, {}).get("definition_hash")
                    != tool.definition.definition_hash) if enabled else tool.definition.capability_id in visible
                   for tool in candidate.tools):
                _reject("registry_readback_mismatch")
            with self._database() as db:
                db.execute("UPDATE tool_heads SET control_state='completed' WHERE package_id=? AND control_state='pending' AND control_execution_id=?",
                           (package_id, str(context.current_execution_id)))
        except Exception as error:
            with self._database() as db:
                db.execute("UPDATE tool_heads SET control_state='uncertain' WHERE package_id=? AND control_state='pending' AND control_execution_id=?",
                           (package_id, str(context.current_execution_id)))
            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                                  "The registration control outcome is unknown; do not repeat it.") from error
        finally:
            self._controlling.discard(package_id)
        return self._receipt({"package_id": package_id, "candidate_id": head["candidate_id"],
            "version": head["version"], "enabled": enabled, "revision": revision,
            "state": "enabled" if enabled else "disabled", "catalog_loaded": enabled,
            "registry_generation": generation}, context, "toolcontrol:" + str(context.current_execution_id))

    @staticmethod
    def _check_registration_revision(head, expected_revision):
        if (head is None and expected_revision is not None) or (head is not None and expected_revision != head["revision"]):
            _reject("registration_revision_conflict")

    def _register(self, candidate_id, candidate, expected_revision, context):
        self._collisions(candidate)
        registration_id, registered_at = "toolreg_" + uuid4().hex, utc_now().isoformat()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            test = db.execute("SELECT state,evidence_json,execution_id FROM tool_tests WHERE candidate_id=?", (candidate_id,)).fetchone()
            if test is None or test[0] != "passed":
                _reject("verified_reachable_tests_required")
            evidence = json.loads(test[1])
            self._confirmed_execution(test[2], "test_candidate", candidate_id, evidence["summary"])
            if {case["capability_id"] for case in evidence["tool_cases"]} != {tool.definition.capability_id for tool in candidate.tools}:
                _reject("every_tool_needs_reachable_test")
            if db.execute("SELECT 1 FROM tool_registrations WHERE package_id=? AND state!='completed'",
                          (candidate.package.package_id,)).fetchone() is not None:
                _reject("registration_unknown_not_replayed")
            head = db.execute("SELECT * FROM tool_heads WHERE package_id=?", (candidate.package.package_id,)).fetchone()
            if head is not None:
                self._check_control(head)
            self._check_registration_revision(head, expected_revision)
            if db.execute("SELECT 1 FROM tool_registrations WHERE package_id=? AND version=?",
                          (candidate.package.package_id, candidate.version)).fetchone() is not None:
                _reject("registered_version_immutable")
            revision = (head["revision"] if head else 0) + 1
            enabled = bool(head["enabled"]) if head else True
            db.execute("INSERT INTO tool_registrations VALUES (?,?,?,?,?,?,?,?)",
                (registration_id, candidate.package.package_id, candidate.version, candidate_id,
                 revision, str(context.current_execution_id), "pending", registered_at))
            db.execute("INSERT INTO tool_heads (package_id,candidate_id,version,revision) VALUES (?,?,?,?) ON CONFLICT(package_id) DO UPDATE SET candidate_id=excluded.candidate_id,version=excluded.version,revision=excluded.revision",
                       (candidate.package.package_id, candidate_id, candidate.version, revision))
        try:
            self._activating.add(candidate_id)
            generation = self.host.app.capability_registry.reload()
            inspection = self.host.app.capability_registry.inspection_snapshot()
            visible = {item["capability_id"]: item for item in inspection["tools"]}
            if any((visible.get(tool.definition.capability_id, {}).get("definition_hash") != tool.definition.definition_hash)
                   if enabled else tool.definition.capability_id in visible
                   for tool in candidate.tools):
                _reject("registry_readback_mismatch")
            with self._database() as db:
                db.execute("UPDATE tool_registrations SET state='completed' WHERE registration_id=? AND state='pending'", (registration_id,))
        except Exception as error:
            with self._database() as db:
                db.execute("UPDATE tool_registrations SET state='uncertain' WHERE registration_id=? AND state='pending'", (registration_id,))
            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                                  "The immutable tool registration has an unknown activation outcome; do not repeat it.") from error
        finally:
            self._activating.discard(candidate_id)
        result = {"registration_id": registration_id, "package_id": candidate.package.package_id,
            "version": candidate.version, "revision": revision, "state": "registered", "enabled": enabled, "catalog_loaded": enabled,
            "registry_generation": generation, "tool_ids": [tool.definition.capability_id for tool in candidate.tools]}
        return self._receipt(result, context, registration_id)

    def _registration(self, package_id):
        with self._database() as db:
            row = db.execute("SELECT h.*,r.registration_id,r.state FROM tool_heads h JOIN tool_registrations r ON r.candidate_id=h.candidate_id WHERE h.package_id=?", (package_id,)).fetchone()
        if row is None:
            return {"package_id": package_id, "state": "not_registered", "revision": None}
        retained = {"package_id": package_id, "version": row["version"], "revision": row["revision"],
            "candidate_id": row["candidate_id"], "registration_id": row["registration_id"], "state": row["state"],
            "enabled": bool(row["enabled"]), "control_state": row["control_state"], "history_preserved": True}
        try:
            candidate, _ = self._candidate(row["candidate_id"])
        except Exception as error:
            return {**retained, "material_available": False, "catalog_loaded": False, "tool_ids": [],
                "unavailable_reason": self.load_rejections.get(row["candidate_id"],
                    getattr(error, "code", "mobile.beichen.tools.registered_material_unavailable"))}
        inspection = self.host.app.capability_registry.inspection_snapshot()
        registered = {item["capability_id"]: item for item in inspection["tools"]}
        state = row["state"]
        if state == "completed":
            with self._database() as db:
                execution_id = db.execute("SELECT execution_id FROM tool_registrations WHERE registration_id=?", (row["registration_id"],)).fetchone()[0]
            try:
                self._confirmed_execution(execution_id, "register_candidate", row["candidate_id"])
                self._check_control(row)
            except Exception:
                state = "uncertain"
        return {**retained, "state": state, "material_available": True,
            "unavailable_reason": self.load_rejections.get(row["candidate_id"]),
            "catalog_loaded": state == "completed" and bool(row["enabled"]) and all(
                registered.get(tool.definition.capability_id, {}).get("definition_hash") == tool.definition.definition_hash
                for tool in candidate.tools), "tool_ids": [tool.definition.capability_id for tool in candidate.tools]}

    def load(self):
        self._bind_registry_projection()
        registrations = [CapabilityRegistration(definition, _AuthorHandler(self, operation), _AuthorGuard(self))
                         for operation, definition in self.definitions.items()]
        with self._database() as db:
            rows = db.execute("SELECT h.*,r.state,r.execution_id FROM tool_heads h JOIN tool_registrations r ON r.candidate_id=h.candidate_id ORDER BY h.package_id").fetchall()
        rejected = {}
        for row in rows:
            if row["state"] != "completed" and not (row["state"] == "pending" and row["candidate_id"] in self._activating):
                rejected[row["candidate_id"]] = "mobile.beichen.tools.registration_unknown_not_executable"
                continue
            try:
                self._check_control(row, loading=True)
                if not row["enabled"]:
                    continue
                if row["candidate_id"] not in self._activating:
                    self._confirmed_execution(row["execution_id"], "register_candidate", row["candidate_id"])
                candidate, material = self._candidate(row["candidate_id"])
                pins = json.loads(material["owner_pins_json"])
                self._verify_bindings(candidate, pins)
                self._install_package_projection(candidate)
                for tool in candidate.tools:
                    handler = _FrozenToolHandler(self, row["candidate_id"], tool, pins, candidate.package)
                    registrations.append(CapabilityRegistration(tool.definition, handler, _ToolGuard(handler)))
            except Exception as error:
                rejected[row["candidate_id"]] = getattr(error, "code", "mobile.beichen.tools.registered_binding_unavailable")
        self.load_rejections = rejected
        return tuple(registrations)


def install_mobile_beichen_tool_authoring(host, *, isolated_owner=None, owner_bindings=None):
    install_beichen_tool_authoring_metadata()
    provider = MobileBeichenToolAuthoringProvider(host, isolated_owner=isolated_owner, owner_bindings=owner_bindings)
    host.app.mobile_beichen_tool_authoring = provider
    host.app.mobile_tool_disclosure = provider.directory
    install_tool_disclosure_prompt(host.app.prompt_manager, provider.directory)
    return provider


@contextmanager
def beichen_tool_authoring_interaction_authority(owner, *, run_id, interaction_id, kind, session_id, decision):
    """Use the original pending confirmation and genuine human core authority."""
    record = owner.app.runtime_state.run_repository.get(run_id)
    pending = record.state.pending_interaction if record is not None else None
    operation = IDS.get(pending.metadata.get("capability_id")) if pending is not None else None
    if operation not in WRITE_OPERATIONS:
        yield False
        return
    host = owner.formal_host
    with host.identity.authenticated_operation():
        trusted = host.trusted_run(run_id, read_only=True)
        if (record != trusted or record.state.status.value != "waiting_for_confirmation"
                or pending.kind != InteractionKind.CONFIRMATION or kind != "confirmation"
                or pending.interaction_id != interaction_id or pending.expires_at is None
                or utc_now() >= pending.expires_at or decision not in {"accepted", "rejected", "cancelled"}
                or session_id != record.root_event.session.session_id
                or record.root_event.source.adapter != "native_frontend"
                or record.root_event.actor.kind.value != "user"
                or record.root_event.actor.external_id != host.identity.status().get("native_principal_id")):
            _reject("human_confirmation_invalid")
        live_core_binding(host, run_id, HardPermission.WORKSPACE_WRITE)
        yield True
        live_core_binding(host, run_id, HardPermission.WORKSPACE_WRITE)
