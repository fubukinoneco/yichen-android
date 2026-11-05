"""Single ordinary-document deletion on the original core consent boundary.

No privilege, confirmation grant, Android permission or Run is created here.
The guard freezes a source version; the original Executor alone consumes the
human one-shot grant. Beichen approval uses the live persisted core authority.
"""
from collections import OrderedDict
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
import json
import threading
import time

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities.execution_evidence import ToolEffectReceipt
from core.beichen_hub.capabilities.provider import (
    CapabilityHandlerResult, GovernanceCallerBinding, ToolExecutionContext,
)
from core.beichen_hub.contracts import (
    CapabilityPolicyDecision, CapabilityPolicyOutcome, CapabilitySideEffect,
    ConfirmationGrant, InteractionDecision, InteractionKind,
    InteractionResponsePayload, ToolExecutionRequest, canonical_json_hash, utc_now,
)
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from mobile_document_files import DocumentFileError


DELETE_ID = "beichen.android.documents.delete_file"
DELETE_NAME = "android_documents_delete_file"
DELETE_PERMISSION = HardPermission.WORKSPACE_WRITE
DELETE_SCHEMA = {"type": "object", "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 512}},
    "required": ["path"], "additionalProperties": False}
DELETE_TTL_SECONDS = 600
MAX_DELETE_CANDIDATES = 128


class DocumentDeleteError(HubRuntimeError):
    def __init__(self, code):
        value = "mobile.documents." + code
        super().__init__(value, value)


def _core_binding(host, run_id):
    state = host.governance.status()
    projection = host.governance.project(CORE_ADMIN_GROUP_ID, state["person_id"])
    if (projection.get("status") != "resolved" or projection.get("administrative_identity") is not True
            or projection.get("group_id") != CORE_ADMIN_GROUP_ID
            or projection.get("governance_revision") != state["governance_revision"]):
        raise DocumentDeleteError("core_administrator_required")
    binding = GovernanceCallerBinding(run_id, state["person_id"], CORE_ADMIN_GROUP_ID, state["governance_revision"])
    if host.effect_authorizer.authorize_tool(binding, DELETE_PERMISSION) is not True:
        raise DocumentDeleteError("delete_permission_denied")
    return binding


def _assert_confirmation(host, scope, request, context):
    grant = context.confirmation_grant
    if not isinstance(grant, ConfirmationGrant) or not callable(context.consume_confirmation_grant):
        raise DocumentDeleteError("core_confirmation_required")
    expected = {"run_id": request.run_id, "tool_call_id": request.tool_call_id,
        "capability_id": request.capability_id, "arguments_hash": request.arguments_hash,
        "catalog_generation": context.catalog_snapshot.generation,
        "catalog_hash": context.catalog_snapshot.catalog_hash,
        "work_mode_id": context.work_mode.definition.mode_id,
        "control_mode": context.control_mode, "session_id": context.root_event.session.session_id}
    if any(getattr(grant, key) != value for key, value in expected.items()):
        raise DocumentDeleteError("confirmation_binding_invalid")
    host.governance.authorize(scope, action="mobile.documents.delete_confirmation")
    record = host.trusted_run(str(request.run_id), read_only=True)
    response, snapshot = record.trigger_event, host.identity.status()
    payload = response.payload
    trusted = host.governance.trusted_host_scope(response.session.session_id)
    if (record.root_event != context.root_event or record.state.status.value != "running"
            or not isinstance(payload, InteractionResponsePayload)
            or payload.interaction_kind != InteractionKind.CONFIRMATION
            or payload.decision != InteractionDecision.ACCEPTED
            or payload.run_id != grant.run_id or payload.interaction_id != grant.interaction_id
            or response.session.session_id != context.root_event.session.session_id
            or response.source.adapter != "native_frontend" or response.actor.kind.value != "user"
            or response.actor.external_id != snapshot.get("native_principal_id")
            or response.actor.external_id != trusted["principal_id"]
            or response.source.metadata.get("beichen_trusted_host_scope") != trusted):
        raise DocumentDeleteError("trusted_core_confirmation_required")
    binding = _core_binding(host, request.run_id)
    if (context.governance_caller_binding is None
            or context.governance_caller_binding.principal_id != binding.principal_id
            or context.governance_caller_binding.permission_group_id != CORE_ADMIN_GROUP_ID):
        raise DocumentDeleteError("core_administrator_required")
    return grant


@dataclass(frozen=True)
class _DeleteAdmission:
    request: object
    candidate: object
    binding: tuple
    issued_at: float
    ready: bool = False
    grant: object = None


class MobileDocumentDelete:
    """Both the registration guard and its single-use trusted handler."""

    def __init__(self, provider):
        self.provider, self.host, self.scope = provider, provider.host, provider.host.scope
        self._entries, self._lock = OrderedDict(), threading.RLock()
        self._validator = Draft202012Validator(DELETE_SCHEMA)

    def _authority(self, request, context):
        host = self.host
        if (not isinstance(context, ToolExecutionContext) or not isinstance(request, ToolExecutionRequest)
                or request.capability_id != DELETE_ID or request.llm_name != DELETE_NAME
                or request.run_id != context.run_id or request.invocation_id != context.invocation_id
                or request.arguments_hash != canonical_json_hash(request.arguments)
                or request.catalog_generation != context.catalog_snapshot.generation
                or request.catalog_hash != context.catalog_snapshot.catalog_hash
                or self._validator.is_valid(request.arguments) is not True or context.is_cancelled()
                or host.scope != self.scope or host.app is None
                or host.app.runtime.lifecycle_status.value != "running"
                or context.runtime_generation != host.app.runtime.generation):
            raise DocumentDeleteError("delete_execution_binding_invalid")
        host.governance.authorize(self.scope, action="mobile.documents.delete_file")
        record = host.trusted_run(str(context.run_id), read_only=True)
        if (record.state.status.value != "running" or record.root_event != context.root_event
                or context.root_event is None or context.session != context.root_event.session
                or context.event_id != context.root_event.event_id
                or context.source != context.root_event.source or context.actor != context.root_event.actor):
            raise DocumentDeleteError("run_binding_invalid")
        state = host.governance.status()
        if state["beichen_core_enabled"] is True:
            decision = host.governance.authorize_beichen(DELETE_PERMISSION)
            if (decision.get("allowed") is not True or decision.get("principal_id") != "beichen"
                    or decision.get("permission_group_id") != CORE_ADMIN_GROUP_ID
                    or decision.get("permission") != DELETE_PERMISSION.value
                    or decision.get("governance_revision") != state["governance_revision"]
                    or host.effect_authorizer.authorize_beichen_tool(DELETE_PERMISSION) is not True):
                raise DocumentDeleteError("delete_permission_denied")
            mode = "beichen_core"
        else:
            binding, snapshot = context.governance_caller_binding, host.identity.status()
            live = _core_binding(host, context.run_id)
            if (binding is None or binding.run_id != context.run_id or binding.principal_id != live.principal_id
                    or binding.permission_group_id != CORE_ADMIN_GROUP_ID
                    or context.root_event.source.adapter != "native_frontend"
                    or context.root_event.actor.kind.value != "user"
                    or context.root_event.actor.external_id != snapshot.get("native_principal_id")):
                raise DocumentDeleteError("core_administrator_required")
            if context.automatic_confirmation_approved is not False:
                raise DocumentDeleteError("trusted_core_confirmation_required")
            mode = "authenticated_human_core"
        return (self.scope, mode, state["governance_revision"], context.runtime_generation,
            canonical_json_hash(context.root_event.model_dump(mode="json")), context.governance_caller_binding)

    def evaluate(self, request, definition, context):
        try:
            if (definition.capability_id != DELETE_ID or definition.llm_name != DELETE_NAME
                    or definition.side_effect != CapabilitySideEffect.WRITE
                    or definition.canonical_action_ref != DELETE_PERMISSION.value
                    or definition.input_schema != DELETE_SCHEMA):
                raise DocumentDeleteError("delete_execution_binding_invalid")
            with self.host.identity.authenticated_operation():
                binding, now = self._authority(request, context), time.monotonic()
                with self._lock:
                    for key, value in tuple(self._entries.items()):
                        if now - value.issued_at >= DELETE_TTL_SECONDS:
                            del self._entries[key]
                    key = (str(request.run_id), str(request.tool_call_id))
                    entry = self._entries.get(key)
                    matching_grant = context.confirmation_grant is not None and context.confirmation_grant.tool_call_id == request.tool_call_id
                    if entry is None:
                        if matching_grant:
                            raise DocumentDeleteError("delete_candidate_expired_or_unknown")
                        if len(self._entries) >= MAX_DELETE_CANDIDATES:
                            raise DocumentDeleteError("delete_candidate_capacity")
                        authorize = getattr(self.provider.files, "authorized_context", None)
                        with authorize(context) if callable(authorize) else nullcontext():
                            candidate = self.provider.files.prepare_delete(request.arguments["path"], cancelled=context.is_cancelled)
                        entry = _DeleteAdmission(request.model_copy(deep=True), candidate, binding, now)
                    elif (entry.request.model_dump(mode="json", exclude={"execution_id"})
                            != request.model_dump(mode="json", exclude={"execution_id"}) or entry.binding != binding):
                        raise DocumentDeleteError("delete_authorization_or_source_binding_changed")
                    grant = None
                    if binding[1] == "authenticated_human_core" and matching_grant:
                        grant = _assert_confirmation(self.host, self.scope, request, context).model_copy(deep=True)
                    # Original confirmation recovery assigns a new execution ID,
                    # while the stable Run/call and every prepared field stay bound.
                    entry = replace(entry, request=request.model_copy(deep=True),
                        ready=binding[1] == "beichen_core" or grant is not None, grant=grant)
                    self._entries[key] = entry
            if binding[1] == "beichen_core":
                return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
            subject = "核心管理员确认：删除易辰普通文件\n" + json.dumps({
                "path": entry.candidate.path, "size_bytes": entry.candidate.size_bytes,
                "sha256": entry.candidate.sha256}, ensure_ascii=False, separators=(",", ":"))
            subject += "\n仅永久删除所选工作文件夹 beichendata/documents、保留旧私有普通目录或另行授权的软件普通业务卷中这一版本的单个文件，不删除目录或操作其他手机目录。文件变化会拒绝；本次确认不可复用。"
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.REQUIRE_CONFIRMATION,
                code="mobile.documents.core_confirmation_required", confirmation_subject=subject,
                message="Deletion requires approval from the authenticated core administrator.")
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.documents.delete_authorization_unavailable"),
                message=str(error) if isinstance(error, (DocumentDeleteError, DocumentFileError)) else "Document deletion authority is unavailable.")

    def execute(self, arguments, context):
        with self.host.identity.authenticated_operation():
            with self._lock:
                key = next((key for key, value in self._entries.items()
                    if value.request.execution_id == context.current_execution_id), None)
                entry = self._entries.pop(key, None)
            if (entry is None or not entry.ready or arguments != entry.request.arguments
                    or time.monotonic() - entry.issued_at >= DELETE_TTL_SECONDS):
                raise DocumentDeleteError("delete_not_admitted")
            if self._authority(entry.request, context) != entry.binding:
                raise DocumentDeleteError("delete_authorization_or_source_binding_changed")
            if entry.binding[1] == "authenticated_human_core" and _assert_confirmation(
                    self.host, self.scope, entry.request, context) != entry.grant:
                raise DocumentDeleteError("confirmation_binding_invalid")
            if context.begin_effect() is not None:
                raise DocumentDeleteError("effect_gate_rejected")

            def cancelled():
                try:
                    return self._authority(entry.request, context) != entry.binding
                except Exception:
                    return True

            try:
                authorize = getattr(self.provider.files, "authorized_context", None)
                with authorize(context) if callable(authorize) else nullcontext():
                    output = self.provider.files.delete_file(entry.candidate, cancelled=cancelled)
            except DocumentFileError as error:
                self.provider.report("delete_file", context.run_id, error_code=error.code)
                if not error.known_no_effect:
                    raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                        "Ordinary-document deletion has no definitive effect receipt; do not retry.") from error
                raise DocumentDeleteError(error.code.removeprefix("mobile.documents.")) from error
            self.provider.report("delete_file", context.run_id, size_bytes=output["size_bytes"], deleted=True)
            return CapabilityHandlerResult(output=output, effect_receipt=ToolEffectReceipt(
                receipt_id="documents:" + str(context.current_execution_id), owner_id=self.provider.provider_id,
                effect_identity="documents:delete_file:" + str(context.current_execution_id), committed_at=utc_now(),
                result_ref="ordinary_documents:" + str(context.current_execution_id), result_hash=canonical_json_hash(output)))


def _pending_delete(owner, run_id):
    record = owner.app.runtime_state.run_repository.get(run_id)
    pending = record.state.pending_interaction if record is not None else None
    return record, pending


@contextmanager
def document_delete_interaction_authority(owner, *, run_id, interaction_id, kind, session_id, decision):
    """Constrain only this tool's existing native submit_interaction pathway."""
    _, pending = _pending_delete(owner, run_id)
    if pending is None or pending.metadata.get("capability_id") != DELETE_ID:
        yield False
        return
    host = owner.formal_host
    if host is None or host.app is not owner.app:
        raise DocumentDeleteError("delete_authorization_unavailable")
    with host.identity.authenticated_operation():
        host.governance.authorize(host.scope, action="mobile.documents.delete_confirmation_response")

        def waiting():
            record, current = _pending_delete(owner, run_id)
            if (record is None or current is None or current.metadata.get("capability_id") != DELETE_ID
                    or record.state.status.value != "waiting_for_confirmation"
                    or current.kind != InteractionKind.CONFIRMATION or kind != "confirmation"
                    or current.interaction_id != interaction_id
                    or decision not in {"accepted", "rejected", "cancelled"}
                    or session_id != record.root_event.session.session_id
                    or current.metadata.get("session_id") != session_id
                    or current.expires_at is None or utc_now() >= current.expires_at):
                raise DocumentDeleteError("confirmation_expired_or_mismatched")
            trusted = host.trusted_run(run_id, read_only=True)
            snapshot = host.identity.status()
            if (trusted.root_event != record.root_event or trusted.state.status.value != "waiting_for_confirmation"
                    or trusted.state.pending_interaction is None
                    or trusted.state.pending_interaction.interaction_id != interaction_id
                    or trusted.state.pending_interaction.metadata != current.metadata
                    or record.root_event.source.adapter != "native_frontend" or record.root_event.actor.kind.value != "user"
                    or record.root_event.actor.external_id != snapshot.get("native_principal_id")):
                raise DocumentDeleteError("trusted_core_confirmation_required")

        waiting()
        _core_binding(host, run_id)
        waiting()
        yield True
        host.governance.authorize(host.scope, action="mobile.documents.delete_confirmation_response")
        _core_binding(host, run_id)
