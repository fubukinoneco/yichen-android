"""Ordinary file management inside a currently granted, task-issued SAF tree.

This adapter creates no Android grant, broad filesystem path, core authority or
confirmation grant. The original Runner/Executor retains typed one-shot consent.
"""
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import wraps
import json
import re
import threading
import time

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities.execution_evidence import ToolEffectReceipt
from core.beichen_hub.capabilities.provider import CapabilityHandlerResult, CapabilityRegistration, GovernanceCallerBinding, ToolExecutionContext
from core.beichen_hub.contracts import (
    CapabilityAccessProfile, CapabilityDefinition, CapabilityExposureMode, CapabilityFailurePolicy,
    CapabilityPolicyDecision, CapabilityPolicyOutcome, CapabilitySideEffect, ConfirmationGrant,
    InteractionDecision, InteractionKind, InteractionResponsePayload, ToolExecutionRequest, canonical_json_hash, utc_now,
)
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from mobile_tool_result_budget import fit_text_result


PREFIX = "beichen.android.authorized_documents."
DELETE_ID = PREFIX + "delete"
PACKAGE_ID = "beichen.behavior.android.device_create"
REF = r"^android-resource-[0-9a-f]{32}$"
REVISION = r"^[0-9a-f]{64}$"
READS = frozenset({"inspect", "read_text"})
TTL_SECONDS = 600
MAX_ADMISSIONS = 128
_SYSTEM_WRITE_BLOCKS = frozenset({"mobile.authorized_documents.file_permission_required",
    "mobile.authorized_documents.system_write_permission_denied"})
_RESOURCE = {"type": "string", "pattern": REF, "maxLength": 49}
_REVISION = {"type": "string", "pattern": REVISION, "minLength": 64, "maxLength": 64}
_NAME = {"type": "string", "minLength": 1, "maxLength": 120}
_TEXT = {"type": "string", "maxLength": 65536}
_BOUNDARY = (
    " Only the current task's explicitly granted SAF root and its descendants, not just beichendata/documents. "
    "Use resource_ref from android_device_directories_list/directory_browse; never raw phone paths. "
    "READ/WRITE system grants and original live local authority are rechecked. No cross-tree operations, "
    "root mutation, protected databases/keys/module transactions, overwrite or unbounded recursion. "
    "Generic SAF is not atomic against another app; pause external editors during mutations. "
    "After any unknown outcome inspect the actual source/destination; never automatically repeat the operation."
)
TOOLS = {
    "inspect": ("Inspect the exact ordinary file/directory and obtain revision, source hash or bounded tree hash. "
        "Required before rename/move/delete; at most 100 MiB hashed, 1000 descendants and depth 8.", {}, []),
    "read_text": ("Read bounded UTF-8 text (64 KiB source) with BOM retained by saves. Returns revision; "
        "offset counts Unicode code points. Continue using next_offset and expected_revision; recovery files are read-only.",
        {"offset": {"type": "integer", "minimum": 0, "maximum": 65536},
         "max_chars": {"type": "integer", "minimum": 1, "maximum": 32768}, "expected_revision": _REVISION}, []),
    "create_text": ("Create one NEW UTF-8 text file in this directory, including .txt/.md/.json/.html and common "
        "text suffixes; text <=64 KiB. Never overwrite. Returns a new resource_ref.",
        {"filename": _NAME, "text": _TEXT}, ["filename", "text"]),
    "create_directory": ("Create one NEW ordinary subdirectory, without replacing an existing name. Returns its resource_ref.",
        {"name": _NAME}, ["name"]),
    "update_text": ("Read with read_text first, then save exact complete UTF-8 text using that expected_revision. "
        "Uses the existing bounded recoverable-save mechanism, not truncate-in-place or cross-app atomic CAS. "
        "saved_cleanup_required means saved: do not save again; inspect recovery_names/paths.",
        {"text": _TEXT, "expected_revision": _REVISION}, ["text", "expected_revision"]),
    "append_text": ("Read with read_text first, then append these exact characters with expected_revision; "
        "does not add a newline. Source and final UTF-8 <=64 KiB. Same recoverable-save/Unknown rules as update_text.",
        {"text": _TEXT, "expected_revision": _REVISION}, ["text", "expected_revision"]),
    "rename": ("Rename an ordinary file of any supported byte type or a bounded ordinary directory; "
        "pass inspect's exact expected_revision. Never replace another name. Returns a new resource_ref; old refs may be stale.",
        {"name": _NAME, "expected_revision": _REVISION}, ["name", "expected_revision"]),
    "move": ("Move an ordinary file or bounded directory to destination_ref within the SAME original granted tree, "
        "using inspect's expected_revision. Uses provider move support only: no copy/delete fallback, no replacement, "
        "no moving a directory into itself/descendants. Returns a new resource_ref.",
        {"destination_ref": _RESOURCE, "expected_revision": _REVISION}, ["destination_ref", "expected_revision"]),
    "delete": ("Permanently delete exactly the inspected file version or one EMPTY ordinary directory; "
        "pass expected_revision. Nonempty directories are refused, never recursively removed. Requires original "
        "one-shot core-administrator confirmation; saved genuine Beichen core authority retains its original self-approval rule.",
        {"expected_revision": _REVISION}, ["expected_revision"]),
}


class ExternalDocumentError(HubRuntimeError):
    def __init__(self, code, *, details=None):
        value = "mobile.authorized_documents." + code
        super().__init__(value, value, details=details or {})


def _permission(name):
    return HardPermission.RESTRICTED_DATA_ACCESS if name in READS else HardPermission.WORKSPACE_WRITE


def install_external_document_metadata():
    from core.beichen_hub.capabilities import registry
    if getattr(registry.metadata_for_capability, "android_authorized_documents", False):
        return
    original = registry.metadata_for_capability

    @wraps(original)
    def metadata(definition):
        if not definition.capability_id.startswith(PREFIX):
            return original(definition)
        name = definition.capability_id[len(PREFIX):]
        if name not in TOOLS or definition.canonical_action_ref != _permission(name).value:
            raise ExternalDocumentError("registry_binding_invalid")
        return {"package_id": PACKAGE_ID, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
            "access_profile": CapabilityAccessProfile.SENSITIVE_READ if name in READS else CapabilityAccessProfile.EFFECTFUL,
            "behavior_path": ("手机文件", "授权根管理", name), "canonical_action_ref": definition.canonical_action_ref,
            "prerequisite_kind": None, "foundational": False, "side_effect": definition.side_effect,
            "enabled": definition.enabled, "llm_callable": definition.llm_callable}

    metadata.android_authorized_documents = True
    registry.metadata_for_capability = metadata


def _safe_name(value):
    return isinstance(value, str) and 0 < len(value.encode("utf-8")) <= 512 and not any(ord(char) < 32 for char in value)


def _validate_output(name, output):
    common = {"operation", "scope", "atomic_against_external_apps", "authorized_root", "root_binding", "relative_path"}
    fields = common | {"resource_ref", "display_name", "kind", "mime_type", "size_bytes", "sha256", "tree_sha256",
        "revision", "descendants", "state", "read_source", "read_only", "format", "source_encoding", "offset", "original_mime_type",
        "offset_unit", "text", "next_offset", "recovery_paths", "updated", "created", "renamed", "moved", "deleted", "exists"}
    if (not isinstance(output, dict) or not common <= set(output) or set(output) - fields
            or output["operation"] != "authorized_document_" + name or output["scope"] != "authorized_saf_tree"
            or output["atomic_against_external_apps"] is not False or not _safe_name(output["authorized_root"])
            or not isinstance(output["root_binding"], str) or re.fullmatch(r"[0-9a-f]{32}", output["root_binding"]) is None
            or not isinstance(output["relative_path"], str) or len(output["relative_path"].encode("utf-8")) > 1024
            or any(ord(char) < 32 for char in output["relative_path"])):
        raise ExternalDocumentError("native_result_invalid")
    if name != "delete" and re.fullmatch(REF, str(output.get("resource_ref", ""))) is None:
        raise ExternalDocumentError("native_result_invalid")
    if not _safe_name(output.get("display_name")):
        raise ExternalDocumentError("native_result_invalid")
    if name in {"inspect", "read_text", "update_text", "append_text", "rename", "move", "delete"}:
        if re.fullmatch(REVISION, str(output.get("revision", ""))) is None:
            raise ExternalDocumentError("native_result_invalid")
    if "size_bytes" in output and output["size_bytes"] is not None and (
            type(output["size_bytes"]) is not int or not 0 <= output["size_bytes"] <= 100 * 1024 * 1024):
        raise ExternalDocumentError("native_result_invalid")
    if name == "inspect":
        if (output.get("kind") not in {"file", "directory"} or type(output.get("descendants")) is not int
                or not 0 <= output["descendants"] <= 1000
                or re.fullmatch(REVISION, str(output.get("tree_sha256" if output["kind"] == "directory" else "sha256", ""))) is None):
            raise ExternalDocumentError("native_result_invalid")
    if name == "read_text":
        if (not isinstance(output.get("text"), str) or len(output["text"].encode("utf-8")) > 65536
                or type(output.get("offset")) is not int or output["offset"] < 0
                or output.get("offset_unit") != "extracted_characters"
                or output.get("next_offset") is not None and (type(output["next_offset"]) is not int or output["next_offset"] <= output["offset"])):
            raise ExternalDocumentError("native_result_invalid")
    expected = {"create_text": "created", "create_directory": "created", "rename": "renamed", "move": "moved", "delete": "deleted"}
    if name in expected and output.get(expected[name]) is not True:
        raise ExternalDocumentError("native_result_invalid")
    if name == "delete" and output.get("exists") is not False:
        raise ExternalDocumentError("native_result_invalid")
    if name in {"update_text", "append_text"} and (output.get("state") not in {"saved", "saved_cleanup_required", "unchanged"}
            or type(output.get("updated")) is not bool):
        raise ExternalDocumentError("native_result_invalid")
    recovery = output.get("recovery_paths", [])
    if not isinstance(recovery, list) or len(recovery) > 16 or any(not _safe_name(item) or "/" in item or "\\" in item for item in recovery):
        raise ExternalDocumentError("native_result_invalid")
    return output


class ExternalDocumentsPort:
    def __init__(self, port):
        self.call = getattr(port, "native_call", None)
        self.cancel = getattr(port, "cancel_call", None)

    def invoke(self, name, arguments, context, scope, cancelled):
        writing = name not in READS
        entered = False
        finished = threading.Event()

        def uncertain(code, details=None):
            if writing and entered:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "The SAF file operation has no definitive receipt. Inspect the original target; do not repeat it.",
                    details={"error_code": "mobile.authorized_documents." + code, **(details or {})})
            raise ExternalDocumentError(code, details=details)

        if not callable(self.call) or cancelled():
            raise ExternalDocumentError("native_or_run_unavailable")
        payload = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
        if len(payload.encode("utf-8")) > 400 * 1024:
            raise ExternalDocumentError("arguments_invalid")

        def watch():
            while not finished.wait(0.05):
                if cancelled():
                    try:
                        self.cancel(scope.auth_session_id, str(context.run_id))
                    except Exception:
                        pass
                    return

        if callable(self.cancel):
            threading.Thread(target=watch, daemon=True, name="android-saf-document-cancel").start()
        try:
            entered = True
            raw = self.call(scope.auth_session_id, str(context.run_id), "authorized_document_" + name, payload)
        except Exception:
            uncertain("native_unavailable")
        finally:
            finished.set()
        try:
            if not isinstance(raw, str) or len(raw.encode("utf-8")) > 384 * 1024:
                uncertain("native_result_invalid")
            result = json.loads(raw)
        except (ValueError, UnicodeError):
            uncertain("native_result_invalid")
        if not isinstance(result, dict):
            uncertain("native_result_invalid")
        if result.get("status") in {"failed", "uncertain"} and set(result) <= {"status", "error_code", "recovery_names"}:
            code = result.get("error_code")
            names = result.get("recovery_names", [])
            if (not isinstance(code, str) or re.fullmatch(r"[a-z_]{1,64}", code) is None
                    or not isinstance(names, list) or len(names) > 16
                    or any(not _safe_name(item) or "/" in item or "\\" in item for item in names)):
                uncertain("native_result_invalid")
            details = {"recovery_names": names, "recovery_presence": "inspect_before_recovery"} if names else None
            if result["status"] == "uncertain":
                uncertain(code, details)
            raise ExternalDocumentError(code, details=details)
        if set(result) != {"status", "output"} or result.get("status") != "succeeded":
            uncertain("native_result_invalid")
        if cancelled():
            uncertain("authority_changed_after_native")
        try:
            output = _validate_output(name, result["output"])
        except ExternalDocumentError:
            uncertain("native_result_invalid")
        if name == "read_text":
            try:
                bounded = fit_text_result(output["text"], lambda text: {"status": "succeeded", "output": {**output,
                    "text": text, "next_offset": output["offset"] + len(text) if len(text) < len(output["text"]) else output["next_offset"]}})
                return bounded["output"]
            except ValueError:
                raise ExternalDocumentError("text_result_budget_exceeded") from None
        return output


@dataclass(frozen=True)
class _Admission:
    request: object
    binding: tuple
    issued_at: float
    frozen: dict | None = None
    grant: object = None
    ready: bool = False


class _Guard:
    def __init__(self, provider):
        self.provider = provider

    def evaluate(self, request, definition, context):
        return self.provider.authorize(request, definition, context, admit=True)


class _Handler:
    def __init__(self, provider, name):
        self.provider, self.name = provider, name

    def execute(self, arguments, context):
        return self.provider.execute(self.name, arguments, context)


class MobileExternalDocumentAuthorizationPolicy:
    def __init__(self, provider, delegate):
        self.provider, self.delegate = provider, delegate

    def evaluate(self, request, definition, context):
        if definition.capability_id in self.provider.ids:
            return self.provider.authorize(request, definition, context, admit=False)
        return self.delegate.evaluate(request, definition, context)


class MobileExternalDocumentProvider:
    provider_id = "android_authorized_documents"

    def __init__(self, host, port):
        self.host, self.scope, self.port = host, host.scope, ExternalDocumentsPort(port)
        self._lock, self._entries = threading.RLock(), OrderedDict()
        self.definitions = {name: CapabilityDefinition(capability_id=PREFIX + name,
            llm_name="android_authorized_documents_" + name, description=description + _BOUNDARY,
            package_id=PACKAGE_ID, exposure_mode=CapabilityExposureMode.DISCOVERABLE,
            behavior_path=("手机文件", "授权根管理", name), foundational=False,
            side_effect=CapabilitySideEffect.READ if name in READS else CapabilitySideEffect.WRITE,
            canonical_action_ref=_permission(name).value,
            access_profile=CapabilityAccessProfile.SENSITIVE_READ if name in READS else CapabilityAccessProfile.EFFECTFUL,
            failure_policy=CapabilityFailurePolicy.STOP, timeout_seconds=35,
            input_schema={"type": "object", "properties": {"resource_ref": _RESOURCE, **properties},
                "required": ["resource_ref", *required], "additionalProperties": False})
            for name, (description, properties, required) in TOOLS.items()}
        self.ids = {definition.capability_id: name for name, definition in self.definitions.items()}
        self.validators = {name: Draft202012Validator(definition.input_schema) for name, definition in self.definitions.items()}

    def load(self):
        if not callable(self.port.call):
            return ()
        return tuple(CapabilityRegistration(definition=definition, handler=_Handler(self, name), guard=_Guard(self))
            for name, definition in self.definitions.items())

    def _authority(self, request, definition, context):
        name = self.ids.get(request.capability_id)
        host = self.host
        if (name is None or not isinstance(context, ToolExecutionContext) or not isinstance(request, ToolExecutionRequest)
                or definition != self.definitions[name] or request.llm_name != definition.llm_name
                or request.run_id != context.run_id or request.invocation_id != context.invocation_id
                or request.arguments_hash != canonical_json_hash(request.arguments)
                or request.catalog_generation != context.catalog_snapshot.generation or request.catalog_hash != context.catalog_snapshot.catalog_hash
                or self.validators[name].is_valid(request.arguments) is not True or context.is_cancelled()
                or host.scope != self.scope or host.app is None or host.app.runtime.lifecycle_status.value != "running"
                or context.runtime_generation != host.app.runtime.generation):
            raise ExternalDocumentError("execution_binding_invalid")
        host.governance.authorize(self.scope, action="mobile.authorized_documents." + name)
        record = host.trusted_run(str(context.run_id), read_only=True)
        root, identity = context.root_event, host.identity.status()
        if (record.state.status.value != "running" or record.root_event != root or root is None
                or context.session != root.session or context.event_id != root.event_id or context.source != root.source or context.actor != root.actor
                or root.source.adapter != "native_frontend" or root.actor.kind.value != "user"
                or root.actor.external_id != identity.get("native_principal_id")
                or root.source.metadata.get("beichen_trusted_host_scope") != host.governance.trusted_host_scope(root.session.session_id)):
            raise ExternalDocumentError("trusted_local_run_required")
        state, permission = host.governance.status(), _permission(name)
        if state["beichen_core_enabled"] is True:
            decision = host.governance.authorize_beichen(permission)
            if (decision.get("allowed") is not True or decision.get("principal_id") != "beichen"
                    or decision.get("permission_group_id") != CORE_ADMIN_GROUP_ID or decision.get("permission") != permission.value
                    or decision.get("governance_revision") != state["governance_revision"]
                    or host.effect_authorizer.authorize_beichen_tool(permission) is not True):
                raise ExternalDocumentError("permission_denied")
            mode = "beichen_core"
        else:
            live = _core_binding(host, context.run_id, permission)
            if context.governance_caller_binding != live:
                raise ExternalDocumentError("core_administrator_required")
            if name == "delete" and context.automatic_confirmation_approved is not False:
                raise ExternalDocumentError("trusted_core_confirmation_required")
            mode = "authenticated_human_core"
        return (self.scope, mode, state["governance_revision"], context.runtime_generation,
            canonical_json_hash(root.model_dump(mode="json")), context.governance_caller_binding)

    def _confirmation(self, request, context):
        grant = context.confirmation_grant
        if not isinstance(grant, ConfirmationGrant) or not callable(context.consume_confirmation_grant):
            raise ExternalDocumentError("core_confirmation_required")
        expected = {"run_id": request.run_id, "tool_call_id": request.tool_call_id, "capability_id": request.capability_id,
            "arguments_hash": request.arguments_hash, "catalog_generation": context.catalog_snapshot.generation,
            "catalog_hash": context.catalog_snapshot.catalog_hash, "work_mode_id": context.work_mode.definition.mode_id,
            "control_mode": context.control_mode, "session_id": context.root_event.session.session_id}
        if any(getattr(grant, key) != value for key, value in expected.items()):
            raise ExternalDocumentError("confirmation_binding_invalid")
        record = self.host.trusted_run(str(request.run_id), read_only=True)
        response, identity = record.trigger_event, self.host.identity.status()
        trusted = self.host.governance.trusted_host_scope(response.session.session_id)
        payload = response.payload
        if (record.root_event != context.root_event or record.state.status.value != "running"
                or not isinstance(payload, InteractionResponsePayload) or payload.interaction_kind != InteractionKind.CONFIRMATION
                or payload.decision != InteractionDecision.ACCEPTED or payload.run_id != grant.run_id or payload.interaction_id != grant.interaction_id
                or response.session.session_id != grant.session_id or response.source.adapter != "native_frontend"
                or response.actor.kind.value != "user" or response.actor.external_id != identity.get("native_principal_id")
                or response.actor.external_id != trusted["principal_id"] or response.source.metadata.get("beichen_trusted_host_scope") != trusted):
            raise ExternalDocumentError("trusted_core_confirmation_required")
        _core_binding(self.host, request.run_id, HardPermission.WORKSPACE_WRITE)
        return grant

    def authorize(self, request, definition, context, *, admit):
        try:
            with self.host.identity.authenticated_operation():
                binding = self._authority(request, definition, context)
                name, now = self.ids[definition.capability_id], time.monotonic()
                matching = context.confirmation_grant is not None and context.confirmation_grant.tool_call_id == request.tool_call_id
                with self._lock:
                    for key, value in tuple(self._entries.items()):
                        if now - value.issued_at >= TTL_SECONDS:
                            del self._entries[key]
                    key = str(request.run_id), str(request.tool_call_id)
                    entry = self._entries.get(key)
                    if entry is not None and (entry.request.model_dump(mode="json", exclude={"execution_id"}) != request.model_dump(mode="json", exclude={"execution_id"})
                            or entry.binding != binding):
                        raise ExternalDocumentError("authorization_binding_changed")
                    if admit:
                        if entry is None:
                            if matching:
                                raise ExternalDocumentError("delete_candidate_expired_or_unknown")
                            if len(self._entries) >= MAX_ADMISSIONS:
                                raise ExternalDocumentError("admission_capacity")
                            frozen = None
                            if name == "delete":
                                frozen = self.port.invoke("inspect", {"resource_ref": request.arguments["resource_ref"]}, context,
                                    self.scope, lambda: self._cancelled(request, definition, context, binding))
                                if frozen["revision"] != request.arguments["expected_revision"]:
                                    raise ExternalDocumentError("revision_conflict")
                                if frozen["kind"] == "directory" and frozen["descendants"] != 0:
                                    raise ExternalDocumentError("directory_not_empty")
                            entry = _Admission(request.model_copy(deep=True), binding, now, frozen=frozen)
                        grant = self._confirmation(request, context).model_copy(deep=True) if name == "delete" and binding[1] == "authenticated_human_core" and matching else None
                        entry = replace(entry, request=request.model_copy(deep=True), grant=grant,
                            ready=name != "delete" or binding[1] == "beichen_core" or grant is not None)
                        self._entries[key] = entry
                if name == "delete" and binding[1] == "authenticated_human_core":
                    subject = "核心管理员确认：永久删除授权根内普通文件或空目录\n"
                    if entry is not None and entry.frozen is not None:
                        subject += json.dumps({key: entry.frozen[key] for key in ("authorized_root", "root_binding", "relative_path", "kind", "size_bytes", "sha256", "tree_sha256", "revision")},
                            ensure_ascii=False, separators=(",", ":"))
                    subject += "\n仅删除这一版本的单个文件或空目录；不递归删除。文件、树授权或身份变化即拒绝，本次确认不可复用。"
                    return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.REQUIRE_CONFIRMATION,
                        code="mobile.authorized_documents.core_confirmation_required", confirmation_subject=subject,
                        message="Deletion requires the authenticated core administrator's one-shot approval.")
                return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.authorized_documents.authorization_unavailable"),
                message=str(error) if isinstance(error, HubRuntimeError) else "Authorized-root file authority is unavailable.")

    def _cancelled(self, request, definition, context, binding):
        try:
            return self._authority(request, definition, context) != binding
        except Exception:
            return True

    def execute(self, name, arguments, context):
        with self.host.identity.authenticated_operation():
            with self._lock:
                key = next((key for key, value in self._entries.items() if value.request.execution_id == context.current_execution_id), None)
                entry = self._entries.pop(key, None)
            if (entry is None or not entry.ready or arguments != entry.request.arguments or time.monotonic() - entry.issued_at >= TTL_SECONDS
                    or self.ids.get(entry.request.capability_id) != name):
                raise ExternalDocumentError("not_admitted")
            definition = self.definitions[name]
            if self._authority(entry.request, definition, context) != entry.binding:
                raise ExternalDocumentError("authorization_binding_changed")
            if name == "delete" and entry.binding[1] == "authenticated_human_core" and self._confirmation(entry.request, context) != entry.grant:
                raise ExternalDocumentError("confirmation_binding_invalid")
            if name not in READS and context.begin_effect() is not None:
                raise ExternalDocumentError("effect_gate_rejected")
            try:
                output = self.port.invoke(name, arguments, context, self.scope,
                    lambda: self._cancelled(entry.request, definition, context, entry.binding))
            except ExternalDocumentError as error:
                if error.code not in _SYSTEM_WRITE_BLOCKS or error.details:
                    raise
                output = {"status": "permission_required", "disposition": "blocked_no_effect",
                    "operation": "authorized_document_" + name, "resource_ref": arguments["resource_ref"],
                    "error_code": error.code, "contents_changed": False, "retry_allowed": False,
                    "next_action": "Use beichen_request_input alone to ask the user to add this file's directory "
                        "and supplement READ/WRITE permission in its directory details. Do not repeat the mutation "
                        "or try another access path. After the user confirms the system grant, list the authorized "
                        "directories again, locate and read/inspect the file to obtain a fresh resource_ref/revision, "
                        "then continue the original request."}
            if name in READS:
                return output
            return CapabilityHandlerResult(output=output, effect_receipt=ToolEffectReceipt(
                receipt_id="authorized-documents:" + str(context.current_execution_id), owner_id=self.provider_id,
                effect_identity="authorized-documents:" + name + ":" + str(context.current_execution_id),
                committed_at=utc_now(), result_ref="authorized_documents:" + str(context.current_execution_id),
                result_hash=canonical_json_hash(output)))


def _core_binding(host, run_id, permission):
    state = host.governance.status()
    projection = host.governance.project(CORE_ADMIN_GROUP_ID, state["person_id"])
    if (projection.get("status") != "resolved" or projection.get("administrative_identity") is not True
            or projection.get("group_id") != CORE_ADMIN_GROUP_ID or projection.get("governance_revision") != state["governance_revision"]):
        raise ExternalDocumentError("core_administrator_required")
    binding = GovernanceCallerBinding(run_id, state["person_id"], CORE_ADMIN_GROUP_ID, state["governance_revision"])
    if host.effect_authorizer.authorize_tool(binding, permission) is not True:
        raise ExternalDocumentError("permission_denied")
    return binding


@contextmanager
def external_document_interaction_authority(owner, *, run_id, interaction_id, kind, session_id, decision):
    record = owner.app.runtime_state.run_repository.get(run_id)
    pending = record.state.pending_interaction if record is not None else None
    if pending is None or pending.metadata.get("capability_id") != DELETE_ID:
        yield False
        return
    host = owner.formal_host
    if host is None or host.app is not owner.app:
        raise ExternalDocumentError("authorization_unavailable")
    with host.identity.authenticated_operation():
        host.governance.authorize(host.scope, action="mobile.authorized_documents.confirmation_response")

        def waiting():
            current_record = owner.app.runtime_state.run_repository.get(run_id)
            current = current_record.state.pending_interaction if current_record is not None else None
            if (current_record is None or current is None or current.metadata.get("capability_id") != DELETE_ID
                    or current_record.state.status.value != "waiting_for_confirmation" or current.kind != InteractionKind.CONFIRMATION
                    or kind != "confirmation" or current.interaction_id != interaction_id
                    or decision not in {"accepted", "rejected", "cancelled"} or session_id != current_record.root_event.session.session_id
                    or current.metadata.get("session_id") != session_id or current.expires_at is None or utc_now() >= current.expires_at):
                raise ExternalDocumentError("confirmation_expired_or_mismatched")
            trusted, identity = host.trusted_run(run_id, read_only=True), host.identity.status()
            root = current_record.root_event
            if (trusted.root_event != root or trusted.state.pending_interaction != current or trusted.state.status.value != "waiting_for_confirmation"
                    or root.source.adapter != "native_frontend" or root.actor.kind.value != "user"
                    or root.actor.external_id != identity.get("native_principal_id")
                    or root.source.metadata.get("beichen_trusted_host_scope") != host.governance.trusted_host_scope(session_id)):
                raise ExternalDocumentError("trusted_core_confirmation_required")

        waiting()
        _core_binding(host, run_id, HardPermission.WORKSPACE_WRITE)
        waiting()
        yield True
        host.governance.authorize(host.scope, action="mobile.authorized_documents.confirmation_response")
        _core_binding(host, run_id, HardPermission.WORKSPACE_WRITE)
