"""Original human confirmation and carried-grant checks for Sequence authoring.

The original Runtime and CapabilityExecutor create and consume confirmations.
The authoring provider separately verifies genuine Beichen Run construction
authority, independent of core qualification. This module preserves genuine
human core acceptance and ordered-batch grant provenance; it never issues a
grant, password receipt, publication reference, or Android permission.
"""
from __future__ import annotations

from contextlib import contextmanager

from core.beichen_hub.capabilities.provider import GovernanceCallerBinding
from core.beichen_hub.contracts import (
    ConfirmationGrant, InteractionDecision, InteractionKind,
    InteractionResponsePayload, utc_now,
)
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID


class SequenceAuthoringApprovalError(RuntimeError):
    def __init__(self, suffix):
        self.code = "mobile.sequence.authoring." + suffix
        super().__init__(self.code)


def authoring_operation(capability_id):
    from mobile_sequence_authoring import IDS, WRITE_OPERATIONS
    if capability_id == "beichen.sequence.authoring.put_mcp":
        return "put_mcp"
    operation = IDS.get(capability_id) if isinstance(capability_id, str) else None
    return operation if operation in WRITE_OPERATIONS else None


def authoring_permission(operation):
    from core.beichen_hub.governance.contracts import HardPermission
    from mobile_sequence_authoring import permission_for
    return HardPermission.CONNECTOR_MANAGE if operation == "put_mcp" else permission_for(operation)


def live_core_binding(host, run_id, permission):
    state = host.governance.status()
    projection = host.governance.project(CORE_ADMIN_GROUP_ID, state["person_id"])
    if (projection.get("status") != "resolved" or projection.get("administrative_identity") is not True
            or projection.get("governance_revision") != state["governance_revision"]):
        raise SequenceAuthoringApprovalError("core_administrator_required")
    binding = GovernanceCallerBinding(run_id, state["person_id"], CORE_ADMIN_GROUP_ID, state["governance_revision"])
    if host.effect_authorizer.authorize_tool(binding, permission) is not True:
        raise SequenceAuthoringApprovalError("permission_denied")
    return binding


def _confirmed_response(host, scope, context):
    grant = context.confirmation_grant
    if not isinstance(grant, ConfirmationGrant) or not callable(context.consume_confirmation_grant):
        raise SequenceAuthoringApprovalError("core_confirmation_required")
    expected = {
        "run_id": context.run_id,
        "catalog_generation": context.catalog_snapshot.generation,
        "catalog_hash": context.catalog_snapshot.catalog_hash,
        "work_mode_id": context.work_mode.definition.mode_id,
        "control_mode": context.control_mode, "session_id": context.root_event.session.session_id,
    }
    if any(getattr(grant, key) != value for key, value in expected.items()):
        raise SequenceAuthoringApprovalError("confirmation_binding_invalid")
    host.governance.authorize(scope, action="mobile.sequence.authoring.confirmation")
    record = host.trusted_run(str(context.run_id), read_only=True)
    response, snapshot = record.trigger_event, host.identity.status()
    payload = response.payload
    trusted = host.governance.trusted_host_scope(response.session.session_id)
    if (record.root_event != context.root_event or record.state.status.value != "running"
            or context.runtime_generation != host.app.runtime.generation
            or not isinstance(payload, InteractionResponsePayload)
            or payload.interaction_kind != InteractionKind.CONFIRMATION
            or payload.decision != InteractionDecision.ACCEPTED
            or payload.run_id != grant.run_id or payload.interaction_id != grant.interaction_id
            or response.session.session_id != context.root_event.session.session_id
            or response.source.adapter != "native_frontend"
            or response.actor.kind.value != "user"
            or response.actor.external_id != snapshot.get("native_principal_id")
            or response.actor.external_id != trusted["principal_id"]
            or response.source.metadata.get("beichen_trusted_host_scope") != trusted):
        raise SequenceAuthoringApprovalError("trusted_core_confirmation_required")
    return response


def assert_authoring_confirmation(host, scope, request, context):
    """Verify the exact original grant and current genuine native acceptance."""
    from mobile_sequence_authoring import IDS
    grant = context.confirmation_grant
    response = _confirmed_response(host, scope, context)
    expected = {"run_id": request.run_id, "tool_call_id": request.tool_call_id,
        "capability_id": request.capability_id, "arguments_hash": request.arguments_hash}
    if any(getattr(grant, key) != value for key, value in expected.items()):
        raise SequenceAuthoringApprovalError("confirmation_binding_invalid")
    operation = authoring_operation(request.capability_id) or IDS.get(request.capability_id)
    binding = live_core_binding(host, request.run_id, authoring_permission(operation))
    if (context.governance_caller_binding is None
            or context.governance_caller_binding.principal_id != binding.principal_id
            or context.governance_caller_binding.permission_group_id != CORE_ADMIN_GROUP_ID):
        raise SequenceAuthoringApprovalError("core_administrator_required")
    return response


def assert_carried_confirmation(host, scope, request, context):
    """A previous ordered-batch grant is context, never authority for this call."""
    grant = context.confirmation_grant
    _confirmed_response(host, scope, context)
    repository = host.app.runtime_state.tool_executions
    row = repository._database.read_one("SELECT * FROM tool_executions WHERE run_id=? AND tool_call_id=?",
        (str(context.run_id), str(grant.tool_call_id)))
    if row is None or row["result_payload"] is None or grant.tool_call_id == request.tool_call_id:
        raise SequenceAuthoringApprovalError("carried_confirmation_invalid")
    original, result = repository._decode_request(row), repository._decode_result(row)
    expected = {"run_id": original.run_id, "tool_call_id": original.tool_call_id,
        "capability_id": original.capability_id, "arguments_hash": original.arguments_hash,
        "catalog_generation": original.catalog_generation, "catalog_hash": original.catalog_hash}
    if (original.invocation_id != context.invocation_id or result.status.value != "succeeded"
            or any(getattr(grant, key) != value for key, value in expected.items())):
        raise SequenceAuthoringApprovalError("carried_confirmation_invalid")


@contextmanager
def sequence_authoring_interaction_authority(owner, *, run_id, interaction_id, kind, session_id, decision):
    """Wrap original submit_interaction; unrelated pending inputs stay unchanged."""
    record = owner.app.runtime_state.run_repository.get(run_id)
    pending = record.state.pending_interaction if record is not None else None
    operation = authoring_operation(pending.metadata.get("capability_id")) if pending is not None else None
    if operation is None:
        yield False
        return
    host = owner.formal_host
    if host is None or host.app is not owner.app:
        raise SequenceAuthoringApprovalError("authorization_unavailable")
    with host.identity.authenticated_operation():
        host.governance.authorize(host.scope, action="mobile.sequence.authoring.confirmation_response")

        def waiting():
            actual = owner.app.runtime_state.run_repository.get(run_id)
            current = actual.state.pending_interaction if actual is not None else None
            if (actual is None or current is None
                    or authoring_operation(current.metadata.get("capability_id")) != operation
                    or actual.state.status.value != "waiting_for_confirmation"
                    or current.kind != InteractionKind.CONFIRMATION or kind != "confirmation"
                    or current.interaction_id != interaction_id
                    or decision not in {"accepted", "rejected", "cancelled"}
                    or session_id != actual.root_event.session.session_id
                    or current.metadata.get("session_id") != session_id
                    or current.expires_at is None or utc_now() >= current.expires_at):
                raise SequenceAuthoringApprovalError("confirmation_expired_or_mismatched")
            trusted_record = host.trusted_run(run_id, read_only=True)
            snapshot = host.identity.status()
            if (trusted_record.root_event != actual.root_event
                    or trusted_record.state.status.value != "waiting_for_confirmation"
                    or trusted_record.state.pending_interaction is None
                    or trusted_record.state.pending_interaction.interaction_id != interaction_id
                    or trusted_record.state.pending_interaction.metadata != current.metadata
                    or actual.root_event.source.adapter != "native_frontend"
                    or actual.root_event.actor.kind.value != "user"
                    or actual.root_event.actor.external_id != snapshot.get("native_principal_id")):
                raise SequenceAuthoringApprovalError("trusted_human_required")

        waiting()
        live_core_binding(host, run_id, authoring_permission(operation))
        waiting()
        yield True
        host.governance.authorize(host.scope, action="mobile.sequence.authoring.confirmation_response")
        live_core_binding(host, run_id, authoring_permission(operation))
