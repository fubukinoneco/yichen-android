"""Exact human-approved MCP configuration through the original Executor.

This writes inert, credential-free managed material. It does not discover,
connect, execute server code, issue confirmation or grant Beichen ambient
connector-management authority.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from functools import wraps
import json
import re
import threading
import time

from jsonschema.exceptions import SchemaError

from core.beichen_hub.capabilities import registry
from core.beichen_hub.capabilities.provider import CapabilityRegistration, ToolExecutionContext
from core.beichen_hub.contracts import (
    CapabilityAccessProfile, CapabilityDefinition, CapabilityExposureMode,
    CapabilityFailurePolicy, CapabilityPolicyDecision, CapabilityPolicyOutcome,
    CapabilitySideEffect,
)
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from mobile_beichen_managed_catalog import ManagedMCPEntry
from mobile_sequence_authoring import PACKAGE_ID
from mobile_sequence_authority import (
    assert_authoring_confirmation, assert_carried_confirmation, live_core_binding,
)
from mobile_sequence_managed_nodes import MobileManagedNodeSettings, MobileManagedRequestError


from mobile_skill_contract import AUTHORING_PREFIX


MCP_AUTHOR_ID = AUTHORING_PREFIX + "put_mcp"
MCP_AUTHOR_NAME = "beichen_skill_authoring_put_mcp"


def _reject(reason):
    code = "mobile.sequence.mcp_author." + reason
    raise HubRuntimeError(code, code)


def install_mcp_author_metadata():
    original = registry.metadata_for_capability
    if getattr(original, "android_mcp_author", False):
        return

    @wraps(original)
    def metadata(definition):
        if definition.capability_id != MCP_AUTHOR_ID:
            return original(definition)
        if (definition.side_effect != CapabilitySideEffect.WRITE
                or definition.canonical_action_ref != HardPermission.CONNECTOR_MANAGE.value):
            _reject("definition_changed")
        return {"package_id": PACKAGE_ID, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
            "access_profile": CapabilityAccessProfile.EFFECTFUL,
            "behavior_path": ("Human-approved MCP configuration", "put_mcp"),
            "canonical_action_ref": HardPermission.CONNECTOR_MANAGE.value,
            "prerequisite_kind": None, "foundational": False,
            "side_effect": CapabilitySideEffect.WRITE, "enabled": definition.enabled,
            "llm_callable": definition.llm_callable}

    metadata.android_mcp_author = True
    registry.metadata_for_capability = metadata


def _input_schema():
    tool = {"type": "object", "properties": {
        "name": {"type": "string", "pattern": "^[a-zA-Z0-9_.-]{1,128}$"},
        "display_name": {"type": "string", "minLength": 1, "maxLength": 128},
        "description": {"type": "string", "maxLength": 4096},
        "input_schema": {"type": "object", "description": "Valid object JSON Schema with local-only references."},
        "output_schema": {"type": "object", "description": "Object schema of MCP structuredContent, not flattened node output."},
        "timeout_ms": {"type": "integer", "minimum": 100, "maximum": 180000}},
        "required": ["name", "description", "input_schema"], "additionalProperties": False}
    return {"type": "object", "properties": {
        "expected_revision": {"type": "integer", "minimum": 1},
        "server_id": {"type": "string", "pattern": "^[a-zA-Z][a-zA-Z0-9_-]{0,63}$"},
        "display_name": {"type": "string", "minLength": 1, "maxLength": 128},
        "enabled": {"type": "boolean", "default": False},
        "endpoint": {"type": "string", "minLength": 1, "maxLength": 2048,
            "description": "HTTPS or literal-loopback HTTP; no userinfo, query, fragment or credential."},
        "tools": {"type": "array", "minItems": 1, "maxItems": 64, "items": tool},
        "max_result_bytes": {"type": "integer", "minimum": 1024, "maximum": 131072}},
        "required": ["expected_revision", "server_id", "endpoint", "tools"], "additionalProperties": False}


@dataclass(frozen=True)
class _Admission:
    request: object
    root_event: object
    caller: object
    issued_at: float
    runtime_generation: int
    confirmation: object
    mode: str = "human"


class MobileSequenceMcpAuthoringAuthorizationPolicy:
    def __init__(self, provider, delegate):
        self.provider, self.delegate = provider, delegate

    def evaluate(self, request, definition, context):
        if definition.capability_id != MCP_AUTHOR_ID:
            return self.delegate.evaluate(request, definition, context)
        return self.provider.authorize(request, definition, context, admit=False)


class _Guard:
    def __init__(self, provider):
        self.provider = provider

    def evaluate(self, request, definition, context):
        return self.provider.authorize(request, definition, context, admit=True)


class _Handler:
    def __init__(self, provider):
        self.provider = provider

    def execute(self, arguments, context):
        provider = self.provider
        ticket = provider.consume(arguments, context)
        with provider._mutation_lock, provider.host.identity.authenticated_operation():
            provider.assert_authority(ticket.request, provider.definition, context, require_confirmation=True)
            provider.authoring_provider._reserve("put_mcp", ticket, context)
            try:
                output = provider.settings.save_authored_mcp(
                    {**arguments, "operation": "mcp.put", "request_id": "r" + str(ticket.request.execution_id)},
                    authority=provider.proof(ticket, context),
                    assert_authority=lambda: provider.assert_authority(ticket.request,
                        provider.definition, context, require_confirmation=True),
                    mutation_allowed=lambda: provider.writer_gate(ticket.request, context))
            except MobileManagedRequestError as error:
                if error.outcome_unknown:
                    provider.authoring_provider._uncertain(context, "mcp_commit_unconfirmed")
                provider.authoring_provider._settle(context, "rejected")
                raise
            except Exception as error:
                provider.authoring_provider._settle(context, "rejected")
                code = str(error)
                if re.fullmatch(r"mobile\.sequence\.managed\.[a-z_]+", code):
                    if code == "mobile.sequence.managed.revision_conflict":
                        code = "mobile.sequence.mcp_author.revision_conflict"
                    raise HubRuntimeError(code, code) from None
                raise
            try:
                provider.assert_authority(ticket.request, provider.definition, context, require_confirmation=True)
                provider.authoring_provider._settle(context, "completed", output)
                return {**output, "next_action": "read_sequence_materials_describe_after_author_result_settles"}
            except Exception:
                provider.authoring_provider._uncertain(context, "mcp_commit_unconfirmed")


class MobileSequenceMcpAuthoringProvider:
    provider_id = "android_human_confirmed_mcp_authoring"

    def __init__(self, host, *, authoring_provider, managed_settings, managed_writer_gate):
        self.host, self.scope = host, host.scope
        self.authoring_provider, self.settings, self.writer_gate = authoring_provider, managed_settings, managed_writer_gate
        if (managed_settings is None or not callable(managed_writer_gate)
                or any(not callable(getattr(authoring_provider, method, None))
                    for method in ("_reserve", "_settle", "_uncertain", "_proof"))
                or authoring_provider.host is not host or managed_settings.host is not host):
            raise TypeError("mobile.sequence.mcp_author.owner_binding_required")
        self._admission_lock, self._mutation_lock = threading.Lock(), threading.RLock()
        self._admissions = OrderedDict()
        self.definition = CapabilityDefinition(capability_id=MCP_AUTHOR_ID, llm_name=MCP_AUTHOR_NAME,
            description="Submit one credential-free MCP destination and exact tool contracts for real current human "
                "core-administrator confirmation under CONNECTOR_MANAGE. Every call requires its own original "
                "Runtime confirmation even when Beichen has core qualification or tool auto-approval is enabled. "
                "Read sequence_authoring_guide(section=owners) for the current managed expected_revision CAS. "
                "Submit the request once; the original Executor then presents the human confirmation. "
                "Do not seek a separate prior grant or resubmit while its result is unknown. "
                "No bearer, secret, credential_ref, headers, server code or approval fields are accepted; native "
                "credential-bound routes require native management. Save is local only: no discovery, connection "
                "or network request. Enabled defaults false. After the author result durably settles, exact "
                "interfaces become available at the existing idle boundary through nodes or "
                "sequence_materials_describe/use. Read the returned exact owner version; CAS conflicts and "
                "unknown commits must not be automatically repeated.",
            canonical_action_ref=HardPermission.CONNECTOR_MANAGE.value,
            access_profile=CapabilityAccessProfile.EFFECTFUL, side_effect=CapabilitySideEffect.WRITE,
            failure_policy=CapabilityFailurePolicy.STOP, timeout_seconds=15, input_schema=_input_schema())
        self.definitions = {"put_mcp": self.definition}

    def load(self):
        return (CapabilityRegistration(self.definition, _Handler(self), _Guard(self)),)

    def assert_authority(self, request, definition, context, *, require_confirmation=False):
        projected = CapabilityDefinition.model_validate({**self.definition.model_dump(mode="python"),
            **registry.metadata_for_capability(self.definition)})
        if definition not in (self.definition, projected) or self.host.scope != self.scope:
            _reject("definition_changed")
        self.host.app.mobile_beichen_tool_authoring._check_request(request, definition, context)
        if request.runtime_generation != context.runtime_generation:
            _reject("runtime_generation_changed")
        if context.automatic_confirmation_approved is not False:
            _reject("human_confirmation_required")
        with self.host.identity.authenticated_operation():
            root, state = context.root_event, self.host.governance.status()
            binding = live_core_binding(self.host, request.run_id, HardPermission.CONNECTOR_MANAGE)
            if (root.source.adapter != "native_frontend" or root.actor.kind.value != "user"
                    or root.actor.external_id != self.host.identity.status().get("native_principal_id")
                    or context.governance_caller_binding is None
                    or context.governance_caller_binding.run_id != request.run_id
                    or context.governance_caller_binding.principal_id != state["person_id"]
                    or context.governance_caller_binding.principal_id != binding.principal_id
                    or context.governance_caller_binding.permission_group_id != CORE_ADMIN_GROUP_ID):
                _reject("human_core_required")
            if self.host.effect_authorizer.authorize_tool(
                    context.governance_caller_binding, HardPermission.CONNECTOR_MANAGE) is not True:
                _reject("permission_denied")
            grant, confirmed = context.confirmation_grant, False
            if grant is not None:
                if grant.tool_call_id == request.tool_call_id:
                    assert_authoring_confirmation(self.host, self.scope, request, context)
                    confirmed = True
                else:
                    assert_carried_confirmation(self.host, self.scope, request, context)
            if require_confirmation and not confirmed:
                _reject("human_confirmation_required")
            return confirmed

    def proof(self, ticket, context):
        return {**self.authoring_provider._proof(ticket, context),
            "authority": "authenticated_human_core_mcp", "permission": HardPermission.CONNECTOR_MANAGE.value,
            "permission_group_id": CORE_ADMIN_GROUP_ID,
            "native_principal_id": self.host.identity.status()["native_principal_id"],
            "work_mode_id": context.work_mode.definition.mode_id, "control_mode": context.control_mode.value}

    def _subject(self, request):
        return "\n".join((
            "核心管理员确认：保存这一份 MCP 地址与工具合同（CONNECTOR_MANAGE）。",
            "只批准当前 Run 的这一个调用；保存不联网、不发现、不执行，不接收或修改凭据。未知提交不自动重做。",
            json.dumps(request.arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"))))

    def authorize(self, request, definition, context, *, admit):
        try:
            confirmed = self.assert_authority(request, definition, context)
            try:
                MobileManagedNodeSettings._mcp_mutation(request.arguments)
            except (KeyError, TypeError, ValueError, SchemaError):
                _reject("configuration_contract_invalid")
            catalog, revision, _ = self.settings.frozen()
            if request.arguments["expected_revision"] != revision:
                _reject("revision_conflict")
            existing = next((item for item in catalog.entries
                if item.entry_ref == "android:mcp:" + request.arguments["server_id"]), None)
            if type(existing) is ManagedMCPEntry and existing.credential_ref is not None:
                _reject("native_credential_route_requires_management")
            if admit and confirmed:
                now = time.monotonic()
                with self._admission_lock:
                    while self._admissions and (len(self._admissions) >= 128
                            or now - next(iter(self._admissions.values())).issued_at > 90):
                        self._admissions.popitem(last=False)
                    self._admissions[str(request.execution_id)] = _Admission(request.model_copy(deep=True),
                        context.root_event.model_copy(deep=True), context.governance_caller_binding, now,
                        context.runtime_generation, context.confirmation_grant.model_copy(deep=True))
            # Even after approval, the original Executor must consume the exact
            # one-call grant. Its automatic branch never gets an admission.
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.REQUIRE_CONFIRMATION,
                code="mobile.sequence.mcp_author.human_confirmation_required",
                message="A real current human core administrator must approve this exact MCP configuration call.",
                confirmation_subject=self._subject(request))
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.sequence.mcp_author.authority_unavailable"),
                message="Current native human authority, exact Run/confirmation, CAS or MCP configuration contract denied saving.")

    def consume(self, arguments, context):
        if not isinstance(context, ToolExecutionContext) or context.current_execution_id is None:
            _reject("executor_operation_required")
        if context.automatic_confirmation_approved is not False:
            _reject("human_confirmation_required")
        with self._admission_lock:
            ticket = self._admissions.pop(str(context.current_execution_id), None)
        if (ticket is None or time.monotonic() - ticket.issued_at > 90
                or ticket.request.arguments != arguments or ticket.request.run_id != context.run_id
                or ticket.request.invocation_id != context.invocation_id or ticket.root_event != context.root_event
                or ticket.caller != context.governance_caller_binding
                or ticket.runtime_generation != context.runtime_generation or ticket.confirmation != context.confirmation_grant):
            _reject("executor_operation_required")
        return ticket
