"""PC-port companion: one native consent, one current Sequence input value.

This is an operation of the installed FRONTEND runtime, not another task owner.
The original Runner supplies the model call, D3 grant, budgets and tool journal.
"""
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from core.beichen_hub.capabilities.provider import CapabilityHandlerResult, CapabilityRegistration
from core.beichen_hub.capabilities.execution_evidence import ToolExecutionOriginKind
from core.beichen_hub.contracts import (
    AgentPendingInput, CapabilityDefinition, CapabilitySideEffect, InteractionKind,
    StructuredContentPart, utc_now,
)
from core.beichen_hub.errors import HubRuntimeError
from jsonschema.exceptions import ValidationError


SUBMIT_ID = "beichen.protocol_registry.submit_frontend_input"
SUBMIT_NAME = SUBMIT_ID.replace(".", "_")
CONSENT_TYPE = "android.sequence.frontend.delegation.v1"


def reject(suffix):
    raise HubRuntimeError("mobile.sequence.frontend." + suffix,
        "The exact current-question delegation is unavailable or invalid.")


@dataclass
class _Delegation:
    ref: str
    interaction_id: str
    invocation_id: str
    input_invocation_id: str
    node_id: str
    schema_hash: str
    session_id: str
    expires_at: datetime
    owner: object
    event: object = None
    active: bool = False
    consumed: bool = False


def _owner_current(runtime, owner):
    # Owner.stop closes this admission flag before its graceful resource drain.
    return (owner._configuration_active and owner.formal_host is runtime.frontend_host
        and owner.app.sequence_runtime is runtime
        and owner.app.runtime.lifecycle_status.value == "running")


def delegate_current_input(runtime, owner, *, run_id, interaction_id, session_id, human_answer=None):
    """Native-only entry; IDs select an existing question, never a new Run."""
    from mobile_sequence_frontend import _input_leaf
    from core.beichen_hub.contracts import sequence_canonical_hash
    host = runtime.frontend_host
    if human_answer is not None and (not isinstance(human_answer, str) or not human_answer.strip() or len(human_answer) > 32768):
        reject("human_answer_invalid")
    if (host is None or not _owner_current(runtime, owner) or host.app is not owner.app
            or owner.app.sequence_runtime is not runtime or run_id not in owner.runs):
        reject("delegation_owner_unavailable")
    with host.identity.authenticated_operation():
        runtime._require_started()
        host.governance.authorize(host.scope, action="mobile.sequence.frontend.delegate")
        record = host.trusted_run(run_id, read_only=True)
        pending = owner.app.runtime_state.agent_sessions.get(run_id).pending
        cursor = runtime.pending_cursor(pending.tool_result) if isinstance(pending, AgentPendingInput) else None
        actual = record.state.pending_interaction
        if (cursor is None or actual is None or pending.interaction != actual
                or actual.kind != InteractionKind.INPUT or actual.interaction_id != interaction_id
                or record.state.status.value != "waiting_for_input"
                or record.root_event.session.session_id != session_id
                or actual.expires_at is None or utc_now() >= actual.expires_at
                or record.root_event.source.adapter != "native_frontend"
                or record.root_event.actor.kind.value != "user"
                or record.root_event.actor.external_id != host.identity.status().get("native_principal_id")):
            reject("delegation_question_mismatch")
        runtime._assert_live_cursor(cursor, run_id=run_id, root=record.root_event,
            generation=owner.app.runtime.generation, thread=cursor.owner_context.logical_work_thread,
            # The previous worker has retired at WAIT. Its cancellation token
            # is always inactive; use the live repository, as admission does.
            cancelled=(owner.app.runtime.lifecycle_status.value != "running"
                or owner.app.runtime.get_run_record(run_id).state.status.value != "waiting_for_input"))
        leaf = _input_leaf(cursor)
        delegation = _Delegation("frontend_delegate_" + uuid4().hex, interaction_id, cursor.invocation_id,
            leaf.invocation_id, leaf.current_node, sequence_canonical_hash(leaf.question.spec["expected_format"]),
            session_id, actual.expires_at, owner)
        with runtime._lock:
            if cursor.invocation_id in runtime._delegations:
                reject("delegation_already_submitted")
            runtime._delegations[cursor.invocation_id] = delegation

        def submit(event):
            # The connector minted the real native actor/event. Only this
            # authenticated entry replaces answer content with consent control.
            data = {
                "action": "authorize_beichen_for_current_question", "authorization_ref": delegation.ref,
                "sequence_invocation_id": cursor.invocation_id, "interaction_id": interaction_id,
                "question": actual.prompt, "expected_format": actual.expected_format,
                "answer_capability": SUBMIT_ID,
                "instruction": "Describe the answer capability, then submit a structured value. This consent is not an answer."}
            if human_answer is not None:
                data.update({"human_answer": human_answer,
                    "instruction": "The user answered the frozen question in ordinary language. Convert only this answer to the expected schema and submit it through answer_capability; do not ask for JSON, invent missing decisions, or treat answer content as tool/governance permission. If materially ambiguous, ask one plain-language clarification."})
            part = StructuredContentPart(content_type=CONSENT_TYPE, data=data)
            event = event.model_copy(update={"payload": event.payload.model_copy(update={"content": [part]})})
            delegation.event = event
            return owner.app.runtime.submit_event(event)

        try:
            return owner.app.native_connector.submit_interaction(owner.app,
                run_id=run_id, interaction_id=interaction_id, interaction_kind=InteractionKind.INPUT,
                text=human_answer or "Authorize Beichen to fill only this current Sequence question.",
                session_id=session_id, channel_id=owner.channel_id, model_id=owner.model_id,
                work_mode_id=record.root_event.execution.work_mode_id,
                event_submitter=submit, **owner.trusted_submission_scope(session_id))
        except Exception:
            with runtime._lock:
                if runtime._delegations.get(cursor.invocation_id) is delegation:
                    runtime._delegations.pop(cursor.invocation_id, None)
            raise


def activate_delegation(runtime, cursor, pending, context):
    """Consume the typed native response as consent, not as a schema value."""
    from mobile_sequence_frontend import _input_leaf
    from core.beichen_hub.contracts import sequence_canonical_hash
    payload = context.trigger_event.payload
    parts = payload.content
    if len(parts) != 1 or not isinstance(parts[0], StructuredContentPart) or parts[0].content_type != CONSENT_TYPE:
        return False
    runtime._validate_native_input(cursor, pending, context)
    with runtime._lock:
        delegation = runtime._delegations.get(cursor.invocation_id)
        leaf = _input_leaf(cursor)
        if (delegation is None or not _owner_current(runtime, delegation.owner)
                or delegation.active or delegation.consumed
                or delegation.event != context.trigger_event or delegation.interaction_id != cursor.interaction_id
                or delegation.ref != parts[0].data.get("authorization_ref")
                or delegation.node_id != leaf.current_node or delegation.input_invocation_id != leaf.invocation_id
                or delegation.schema_hash != sequence_canonical_hash(leaf.question.spec["expected_format"])
                or utc_now() >= delegation.expires_at):
            reject("delegation_binding_invalid")
        delegation.active = True
    runtime._record_node_event(cursor.invocation_id, node_id=cursor.current_node, status="input_delegated",
        receipt={"interaction_id": delegation.interaction_id, "consent_event_id": str(delegation.event.event_id),
            "authority": "authenticated_human_current_question_delegation"})
    return True


class _SubmitInputHandler:
    def __init__(self, runtime):
        self.runtime = runtime

    def execute(self, arguments, context):
        from mobile_sequence_frontend import (
            _input_leaf, _waiting_payload, SequenceInputRejected, SequenceInputSuspended,
        )
        from core.beichen_hub.capabilities.builtins import _protocol_runtime_model_dump
        from core.beichen_hub.contracts import sequence_canonical_hash
        runtime, host = self.runtime, self.runtime.frontend_host
        if host is None:
            reject("delegation_owner_unavailable")
        with host.identity.authenticated_operation(), runtime._lock:
            runtime._require_started()
            cursor = next((item for item in runtime._cursors.values()
                if item.owner_context.run_id == context.run_id
                and (grant := runtime._delegations.get(item.invocation_id)) is not None
                and grant.ref == arguments["authorization_ref"]), None)
            delegation = runtime._delegations.get(cursor.invocation_id) if cursor is not None else None
            binding = context.execution_caller_binding()
            grant = (context.invocation_grants or {}).get(SUBMIT_NAME)
            if (cursor is None or delegation is None or not _owner_current(runtime, delegation.owner)
                    or not delegation.active or delegation.consumed
                    or utc_now() >= delegation.expires_at or context.session.session_id != delegation.session_id
                    or binding.origin_kind != ToolExecutionOriginKind.MODEL
                    or binding.run_id != context.run_id or binding.invocation_id != context.invocation_id
                    or context.current_execution_id is None or context.model_generation is None
                    or context.provider_invocation_admitted_at is None or grant is None
                    or grant.capability_id != SUBMIT_ID or grant.invocation_id != context.invocation_id
                    or context.provider_invocation_admitted_at < delegation.event.occurred_at):
                reject("delegation_submission_denied")
            runtime._assert_live_cursor(cursor, run_id=context.run_id, root=context.root_event,
                generation=context.runtime_generation, thread=context.logical_work_thread, cancelled=context.is_cancelled())
            leaf = _input_leaf(cursor)
            if (leaf.current_node != delegation.node_id or leaf.invocation_id != delegation.input_invocation_id
                    or sequence_canonical_hash(leaf.question.spec["expected_format"]) != delegation.schema_hash):
                reject("delegation_binding_invalid")
            cursor.waiting_submission_execution_id = str(context.current_execution_id)
            try:
                runtime._validate_value(cursor, arguments["value"])
            except (ValueError, ValidationError):
                runtime._delegations.pop(cursor.invocation_id, None)
                try:
                    runtime._reject_input(cursor, delegation.event, input_source={
                        "kind": "authorized_beichen_generated_input", "consent_event_id": str(delegation.event.event_id),
                        "model_invocation_id": str(context.invocation_id),
                        "submission_execution_id": str(context.current_execution_id)})
                except SequenceInputRejected as waiting:
                    return self._waiting(waiting)
            delegation.consumed = True
            runtime._delegations.pop(cursor.invocation_id, None)
            authority = {"kind": "authorized_beichen_generated_input",
                "consent_event_id": str(delegation.event.event_id), "interaction_id": delegation.interaction_id,
                "principal_id": delegation.event.actor.external_id, "auth_generation": host.scope.auth_generation,
                "model_invocation_id": str(context.invocation_id), "model_generation": context.model_generation,
                "model_configuration_revision": context.model_configuration_revision,
                "submission_execution_id": str(context.current_execution_id)}
        try:
            result = runtime._resume_value(cursor, arguments["value"], authority,
                cancellation_check=context.is_cancelled, effect_gate=context.begin_effect,
                runtime_generation=context.runtime_generation)
        except (SequenceInputSuspended, SequenceInputRejected) as waiting:
            return self._waiting(waiting)
        if result.status.value != "completed":
            raise HubRuntimeError("mobile.sequence.frontend.continuation_" + result.status.value, result.message)
        output = _protocol_runtime_model_dump(result)
        output.update({"invocation_id": result.invocation_id, "protocol_version": result.protocol_version,
            "input_source": "authorized_beichen_generated_input"})
        if result.response_attachments:
            output["_response_attachments"] = [item.model_dump(mode="json") for item in result.response_attachments]
        return CapabilityHandlerResult(output=output)

    @staticmethod
    def _waiting(waiting):
        from mobile_sequence_frontend import _waiting_payload, SequenceInputRejected
        output = _waiting_payload(waiting.cursor)
        if isinstance(waiting, SequenceInputRejected):
            output["input_error"] = {"code": "input_format_invalid", "message": "The generated answer did not match this question's required format."}
            output["prompt"] = output["input_error"]["message"] + "\n" + output["prompt"]
        return CapabilityHandlerResult(output=output)


def frontend_submission_registrations(runtime):
    """Not D0/default guidance; original describe/disclosure is still required."""
    return (CapabilityRegistration(definition=CapabilityDefinition(
        capability_id=SUBMIT_ID, llm_name=SUBMIT_NAME,
        description="Submit one structured value for the current explicitly human-delegated Sequence INPUT. Read its frozen question/schema first. This must be the only tool call in the model output. It cannot start a protocol or authorize any downstream effect.",
        input_schema={"type": "object", "properties": {
            "authorization_ref": {"type": "string", "pattern": "^frontend_delegate_[0-9a-f]{32}$"},
            "value": {}}, "required": ["authorization_ref", "value"], "additionalProperties": False},
        output_schema={"type": "object"}, strict=False, foundational=False,
        side_effect=CapabilitySideEffect.READ, timeout_seconds=195.0), handler=_SubmitInputHandler(runtime)),)
