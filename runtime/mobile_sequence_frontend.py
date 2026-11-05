"""Android-owned continuation for the PC Sequence Runtime and AgentRunner.

The unchanged Runtime still plans every graph step. This adapter carries its
cursor between native INPUT events; it never persists resumable tasks or waits
inside a Hub worker. A successful suspension receipt is not graph completion.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from contextlib import nullcontext
from types import MethodType
import json
import re
import threading

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from core.beichen_hub.capabilities.provider import CapabilityHandlerResult, ToolExecutionContext
from core.beichen_hub.contracts import (
    AgentPendingInput, InteractionKind, InteractionResponsePayload, PendingInteraction,
    CapabilitySideEffect,
    ProtocolGuardDecision, ProtocolInterfaceCard, ProtocolInterfaceKind, ProtocolNodeType,
    RunDirective, RunDirectiveKind, ToolExecutionStatus,
    HubRunPhase,
    new_invocation_id, sequence_canonical_hash, utc_now,
)
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.sequence_protocol import ProtocolRuntime
from core.beichen_hub.sequence_protocol.dispatcher import ProtocolNodeDispatchResult, ProtocolNodeDispatchStatus
from core.beichen_hub.sequence_protocol.invocation_journal import ProtocolInvocationPin
from core.beichen_hub.sequence_protocol.runtime import (
    _caller_binding, _manifest_hash, _merge_response_attachments,
)
from mobile_sequence_nodes import _json, _owner_context, _result


FRONTEND_REF = "android.native.request_input"
INVOKE_IDS = frozenset({"beichen.sequence.run_protocol", "beichen.protocol_registry.invoke"})
_WAIT_KEY = "_android_sequence_wait"
_NAME = re.compile(r"[A-Za-z][A-Za-z_0-9]{0,127}\Z")


def frontend_interface_card():
    return ProtocolInterfaceCard(kind=ProtocolInterfaceKind.FRONTEND, ref_id=FRONTEND_REF,
        display_name="Native User Input", version="1.0.0", source="android_native_frontend",
        description="Suspend this same Run until its authenticated native user supplies typed input.",
        frontend_fields={"interaction_kind": "input", "same_run": True, "cold_resume": False})


def frontend_authoring_contract():
    return {"metadata_key": "android_frontend_v1", "interface_ref": {"kind": "frontend", "ref_id": FRONTEND_REF},
        "schema": {"type": "object", "properties": {"response_key": {"type": "string", "pattern": _NAME.pattern},
            "expected_format": {"type": "object"}}, "required": ["response_key", "expected_format"], "additionalProperties": False},
        "instruction": "Non-empty user question, at most 8192 UTF-8 bytes; not authority.",
        "instructions": ["expected_format is a valid Draft 2020-12 JSON Schema. $ref/$dynamicRef must be local # references; external retrieval is forbidden.",
            "The response is added under the frozen public response_key. This suspends the same Run, not a new task.",
            "Human delegation applies only to this input. It cannot grant later tools or effects; cold restart does not resume old input."],
        "example": {"android_frontend_v1": {"response_key": "answer", "expected_format": {
            "type": "string", "minLength": 1, "maxLength": 128}}}}


def validate_frontend_binding(host, store, protocol, node):
    if node.interface_ref is None or host.app.sequence_interfaces.get(node.interface_ref) != frontend_interface_card():
        raise ValueError("FRONTEND requires the original authenticated native INPUT projection")
    spec = node.metadata.get("android_frontend_v1")
    if not isinstance(spec, dict) or set(spec) != {"response_key", "expected_format"}:
        raise ValueError("FRONTEND requires a frozen response key and JSON input schema")
    if not isinstance(spec["response_key"], str) or _NAME.fullmatch(spec["response_key"]) is None:
        raise ValueError("FRONTEND response key cannot select private runtime state")
    if not isinstance(node.instruction, str) or not node.instruction.strip() or len(node.instruction.encode("utf-8")) > 8192:
        raise ValueError("FRONTEND instruction must be its bounded question, not authority")
    schema = spec["expected_format"]
    if not isinstance(schema, dict):
        raise ValueError("FRONTEND input schema must be a JSON object")

    def local_refs(value):
        if isinstance(value, dict):
            for name, child in value.items():
                if name in {"$ref", "$dynamicRef"} and (not isinstance(child, str) or not child.startswith("#")):
                    raise ValueError("FRONTEND schemas cannot retrieve external resources")
                local_refs(child)
        elif isinstance(value, list):
            for child in value:
                local_refs(child)

    local_refs(schema)
    Draft202012Validator.check_schema(schema)
    return json.loads(_json(spec))


@dataclass(frozen=True, slots=True, kw_only=True)
class _InputRequest(ProtocolNodeDispatchResult):
    spec: dict


@dataclass(frozen=True, slots=True, kw_only=True)
class NestedSequenceInputRequest(_InputRequest):
    child_runtime: object
    child_cursor: object
    finish_child: object
    nesting_owner: object
    nesting_stack: tuple


def nested_input_request(child, cursor, finish_child, nesting_owner, nesting_stack):
    leaf = _input_leaf(cursor)
    return NestedSequenceInputRequest(status=ProtocolNodeDispatchStatus.COMPLETED,
        reason_code="frontend_child_request_prepared", message="The child is awaiting native input, not completed.",
        child_receipt={"receipt_type": "sequence_frontend_child_request"}, spec=leaf.question.spec,
        child_runtime=child, child_cursor=cursor, finish_child=finish_child,
        nesting_owner=nesting_owner, nesting_stack=nesting_stack)


def _input_leaf(cursor):
    while isinstance(cursor.question, NestedSequenceInputRequest):
        cursor = cursor.question.child_cursor
    return cursor


class MobileSequenceFrontendOwnerPort:
    def __init__(self, host, store):
        self.host, self.store = host, store

    def health(self):
        return {"kind": "frontend", "active_owner_leases": 0}

    def dispatch(self, request):
        invalid = _owner_context(request, "frontend")
        if invalid is not None:
            return invalid
        try:
            self.host.governance.authorize(self.host.scope, action="mobile.sequence.frontend")
            record = self.host.trusted_run(request.owner_context.run_id)
            from mobile_sequence_extra_nodes import graph_key
            with self.store.lock:
                spec = self.store.extra_specs.get((graph_key(request.protocol), request.node.node_id))
                if spec is None or validate_frontend_binding(self.host, self.store, request.protocol, request.node) != spec:
                    raise ValueError("Published input binding changed")
            if (record.state.status.value != "running" or record.root_event != request.owner_context.root_event
                    or record.root_event.source.adapter != "native_frontend"
                    or request.owner_context.runtime_generation != self.host.app.runtime.generation):
                raise ValueError("Native input is not bound to a live original Run")
            runtime = self.host.app.sequence_runtime
            cursor = getattr(runtime._cursor_local, "current", None)
            if cursor is None or cursor.invocation_id != request.protocol_invocation_id:
                raise ValueError("A native input owner needs a resumable original Runtime cursor")
            return _InputRequest(status=ProtocolNodeDispatchStatus.COMPLETED,
                reason_code="frontend_request_prepared", message="The native INPUT request is prepared, not answered.",
                output=None, child_receipt={"receipt_type": "sequence_frontend_request"}, spec=spec)
        except Exception:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, "frontend_binding_unavailable",
                "The exact frozen native INPUT owner or authenticated Run is unavailable.")


class SequenceInputSuspended(Exception):
    def __init__(self, cursor):
        self.cursor = cursor
        super().__init__("android.sequence.waiting_for_input")


class SequenceInputRejected(Exception):
    def __init__(self, cursor):
        self.cursor = cursor
        super().__init__("android.sequence.input_format_invalid")


@dataclass
class _Cursor:
    protocol: object
    invocation_id: str
    caller_binding: dict
    owner_context: ToolExecutionContext
    scope: object
    runtime_generation: int
    manifest_hash: str
    current_node: str
    context: dict
    guard_state: object
    cancellation_check: object = None
    steps: list = field(default_factory=list)
    attempts: dict = field(default_factory=dict)
    attachments: list = field(default_factory=list)
    question: object = None
    interaction_id: str | None = None
    waited_at: object = None
    response: object = None
    resumed_dispatch: object = None
    resuming: bool = False
    waiting_submission_execution_id: str | None = None


class _CursorGuard:
    def __init__(self, delegate, cursor):
        self.delegate, self.cursor = delegate, cursor

    def initial_state(self):
        return self.cursor.guard_state

    def record_node_step(self, state, *, node_id):
        if self.cursor.resuming and node_id == self.cursor.current_node:
            self.cursor.resuming = False
            return ProtocolGuardDecision(allowed=True, reason_code="allowed",
                message="The admitted frontend node continues without another visit.", state=state)
        decision = self.delegate.record_node_step(state, node_id=node_id)
        self.cursor.guard_state = decision.state
        return decision


class _CursorDispatcher:
    def __init__(self, runtime, cursor):
        self.runtime, self.cursor = runtime, cursor
        self._restored = False

    def dispatch(self, request):
        cursor = self.cursor
        if not self._restored:
            request.context.update(cursor.context)
            self._restored = True
        cursor.context = request.context
        request = replace(request, protocol=cursor.protocol, node_attempt=cursor.attempts[request.node.node_id])
        if cursor.resumed_dispatch is not None and request.node.node_id == cursor.current_node:
            result, cursor.resumed_dispatch = cursor.resumed_dispatch, None
        else:
            result = self.runtime.node_dispatcher.dispatch(request)
        if isinstance(result, _InputRequest):
            if cursor.response is None:
                cursor.current_node, cursor.question = request.node.node_id, result
                cursor.waited_at = utc_now()
                _json(cursor.context)
                self.runtime._record_node_event(cursor.invocation_id, node_id=request.node.node_id,
                    status="waiting_for_input", receipt={"parent_operation_id": str(cursor.owner_context.current_execution_id)})
                raise SequenceInputSuspended(cursor)
            response, authority = cursor.response
            cursor.response = None
            receipt = {"receipt_type": "sequence_frontend_input", "protocol_invocation_id": cursor.invocation_id,
                "protocol_node_id": request.node.node_id, "node_attempt": request.node_attempt,
                "parent_operation_id": str(cursor.owner_context.current_execution_id),
                "interaction_id": cursor.interaction_id, "authority": authority}
            return _result(ProtocolNodeDispatchStatus.COMPLETED, "frontend_input_received",
                "The authenticated human supplied this input." if authority["kind"] == "authenticated_human_input"
                else "Beichen generated this input under the current question's human delegation.",
                output={result.spec["response_key"]: response}, receipt=receipt)
        if result.status == ProtocolNodeDispatchStatus.COMPLETED and isinstance(result.output, dict):
            cursor.attachments = _merge_response_attachments(cursor.attachments, result.output.get("_response_attachments"))
        return result


class _OriginalRuntimeSegment(ProtocolRuntime):
    """Carry original step/journal accounting; never reimplement its graph loop."""
    def __init__(self, runtime, cursor):
        self.runtime, self.cursor = runtime, cursor
        self.guard = _CursorGuard(runtime.guard, cursor)
        self.artifact_root = runtime.artifact_root
        self.node_dispatcher = _CursorDispatcher(runtime, cursor)
        self.invocation_journal = runtime.invocation_journal

    def _record_node_event(self, protocol_invocation_id, *, node_id, status, receipt):
        if status == "admitted":
            if (self.cursor.response is not None or self.cursor.resumed_dispatch is not None) and node_id == self.cursor.current_node:
                return
            self.cursor.attempts[node_id] = self.cursor.attempts.get(node_id, 0) + 1
            receipt = {"node_attempt": self.cursor.attempts[node_id]}
        super()._record_node_event(protocol_invocation_id, node_id=node_id, status=status, receipt=receipt)

    def _append_journaled_step(self, steps, protocol_invocation_id, step):
        step = step.model_copy(update={"step_index": len(self.cursor.steps)})
        super()._append_journaled_step(steps, protocol_invocation_id, step)
        self.cursor.steps.append(step)


class MobileSequenceFrontendRuntime(ProtocolRuntime):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._cursors = {}
        self._delegations = {}
        self._cursor_local = threading.local()
        self.frontend_host = None

    def can_wait(self, protocol_id):
        protocol = self.registry.get(protocol_id)
        host = self.frontend_host
        store = host.app.sequence_activation_owner.store if host is not None and getattr(
            host.app, "sequence_activation_owner", None) is not None else None
        from mobile_sequence_extra_nodes import graph_key

        def contains(definition, seen):
            key = graph_key(definition)
            if key in seen or len(seen) >= 8:
                return False
            if any(node.node_type == ProtocolNodeType.FRONTEND for node in definition.nodes):
                return True
            if store is not None:
                for node in definition.nodes:
                    if node.node_type != ProtocolNodeType.PROTOCOL:
                        continue
                    spec = store.extra_specs.get((key, node.node_id))
                    target = store.protocols.get((spec["protocol_id"], spec["version"], spec["definition_hash"])) if spec else None
                    if target is not None and contains(target, seen | {key}):
                        return True
            return False

        if store is None:
            return contains(protocol, set())
        with store.lock:
            return store.protocols.get(graph_key(protocol)) == protocol and contains(protocol, set())

    def run(self, protocol_id, initial_context=None, *, cancellation_check=None, owner_context=None,
            caller_binding=None, protocol_invocation_id=None):
        admission = getattr(self.invocation_journal, "bind_admission", None)
        if callable(admission) and self.frontend_host is not None:
            protocol = self.registry.get(protocol_id).model_copy(deep=True)
            with admission(self, protocol, owner_context):
                return self._run_admitted(protocol_id, initial_context, cancellation_check=cancellation_check,
                    owner_context=owner_context, caller_binding=caller_binding, protocol_invocation_id=protocol_invocation_id)
        return self._run_admitted(protocol_id, initial_context, cancellation_check=cancellation_check,
            owner_context=owner_context, caller_binding=caller_binding, protocol_invocation_id=protocol_invocation_id)

    def _run_admitted(self, protocol_id, initial_context=None, *, cancellation_check=None, owner_context=None,
            caller_binding=None, protocol_invocation_id=None):
        if isinstance(owner_context, ToolExecutionContext):
            with self._lock:
                if any(cursor.owner_context.run_id == owner_context.run_id
                        and cursor.invocation_id in self._delegations for cursor in self._cursors.values()):
                    raise HubRuntimeError("mobile.sequence.frontend.delegated_answer_pending",
                        "Submit the delegated input to the existing operation; do not start its graph again.")
        if not self.can_wait(protocol_id):
            return super().run(protocol_id, initial_context, cancellation_check=cancellation_check,
                owner_context=owner_context, caller_binding=caller_binding, protocol_invocation_id=protocol_invocation_id)
        self._require_started()
        if self.frontend_host is None or not isinstance(owner_context, ToolExecutionContext) or owner_context.current_execution_id is None:
            raise HubRuntimeError("mobile.sequence.frontend.owner_unavailable", "Native input needs its issued parent operation.")
        protocol = self.registry.get(protocol_id).model_copy(deep=True)
        cursor = _Cursor(protocol, protocol_invocation_id or new_invocation_id(),
            dict(caller_binding or _caller_binding(owner_context)), owner_context, self.frontend_host.scope,
            owner_context.runtime_generation, _manifest_hash(self.trusted_script_manifest),
            protocol.entry_node, {key: value for key, value in dict(initial_context or {}).items()
                if not key.startswith("_runtime_") and not key.startswith("_protocol_")
                and key != "_response_attachments"}, self.guard.initial_state(), cancellation_check)
        store = getattr(self.invocation_journal, "store", None)
        with self.frontend_host.identity.authenticated_operation(), (store.lock if store is not None else nullcontext()), self._lock:
            if len(self._cursors) >= 32:
                raise HubRuntimeError("mobile.sequence.frontend.capacity", "Too many suspended native Sequence tasks.")
            self.invocation_journal.begin(ProtocolInvocationPin(cursor.invocation_id, protocol.protocol_id, protocol.version,
                cursor.caller_binding, self.registry.generation, sequence_canonical_hash(initial_context or {}),
                cursor.manifest_hash, str(owner_context.current_execution_id)))
            self._cursors[cursor.invocation_id] = cursor
        return self._continue(cursor)

    def pending_cursor(self, result):
        from mobile_sequence_frontend_submit import SUBMIT_ID
        if (result is None or result.capability_id not in INVOKE_IDS | {SUBMIT_ID}
                or result.status != ToolExecutionStatus.SUCCEEDED or not isinstance(result.output, dict)):
            return None
        with self._lock:
            cursor = self._cursors.get(result.output.get(_WAIT_KEY))
        expected = (cursor.waiting_submission_execution_id if cursor is not None and result.capability_id == SUBMIT_ID
            else str(cursor.owner_context.current_execution_id) if cursor is not None else None)
        if cursor is not None and str(result.execution_id) == expected:
            return cursor
        return None

    def delegate_current_input(self, owner, *, run_id, interaction_id, session_id, human_answer=None):
        from mobile_sequence_frontend_submit import delegate_current_input
        return delegate_current_input(self, owner, run_id=run_id, interaction_id=interaction_id, session_id=session_id, human_answer=human_answer)

    def _assert_live_cursor(self, cursor, *, run_id, root, generation, thread, cancelled):
        host = self.frontend_host
        self._require_started()
        host.governance.authorize(host.scope, action="mobile.sequence.frontend.resume")
        record = host.trusted_run(run_id)
        from mobile_sequence_extra_nodes import graph_key
        store = host.app.sequence_activation_owner.store
        with store.lock:
            published = store.protocols.get(graph_key(cursor.protocol))
        if (self._cursors.get(cursor.invocation_id) is not cursor or cursor.scope != host.scope
                or generation != cursor.runtime_generation or generation != host.app.runtime.generation
                or run_id != cursor.owner_context.run_id or root != cursor.owner_context.root_event or record.root_event != root
                or record.state.status.value not in {"running", "waiting_for_input"} or published != cursor.protocol
                or thread != cursor.owner_context.logical_work_thread or cancelled):
            raise HubRuntimeError("mobile.sequence.frontend.resume_revoked", "The exact native input binding is no longer valid.")
        if isinstance(cursor.question, NestedSequenceInputRequest):
            nested = cursor.question
            nested.child_runtime._assert_live_cursor(nested.child_cursor, run_id=run_id, root=root,
                generation=generation, thread=thread, cancelled=cancelled)
        return record

    def _validate_native_input(self, cursor, pending, context):
        host, payload = self.frontend_host, context.trigger_event.payload
        event, root = context.trigger_event, context.root_event
        record = self._assert_live_cursor(cursor, run_id=context.run_state.run_id, root=root,
            generation=context.generation, thread=context.logical_work_thread, cancelled=context.is_cancelled())
        snapshot = host.identity.status()
        trusted = host.governance.trusted_host_scope(root.session.session_id)
        if (record.state.status.value != "running" or record.trigger_event != event
                or not isinstance(payload, InteractionResponsePayload) or payload.run_id != cursor.owner_context.run_id
                or payload.interaction_kind != InteractionKind.INPUT
                or payload.interaction_id != cursor.interaction_id or payload.interaction_id != pending.interaction.interaction_id
                or event.session.session_id != root.session.session_id or event.source.adapter != "native_frontend"
                or event.actor.kind.value != "user" or event.actor.external_id != snapshot.get("native_principal_id")
                or event.actor.external_id != trusted["principal_id"]
                or event.source.metadata.get("beichen_trusted_host_scope") != trusted
                or pending.interaction.expires_at is not None and utc_now() >= pending.interaction.expires_at):
            raise HubRuntimeError("mobile.sequence.frontend.resume_revoked", "The exact native input binding is no longer valid.")
        return trusted

    def _validate_value(self, cursor, value):
        Draft202012Validator(_input_leaf(cursor).question.spec["expected_format"]).validate(value)
        _json(value, limit=8192)

    def resume_input(self, cursor, pending, context):
        trusted = self._validate_native_input(cursor, pending, context)
        payload, event = context.trigger_event.payload, context.trigger_event
        if any(part.kind != "text" for part in payload.content):
            self._reject_input(cursor, event)
        text = "\n".join(part.text for part in payload.content)
        spec = _input_leaf(cursor).question.spec
        try:
            response = text if spec["expected_format"].get("type") == "string" else json.loads(text)
            self._validate_value(cursor, response)
        except (ValueError, ValidationError):
            self._reject_input(cursor, event)
        authority = {"kind": "authenticated_human_input", "event_id": str(event.event_id),
            "principal_id": trusted["principal_id"], "auth_generation": self.frontend_host.scope.auth_generation}
        return self._resume_value(cursor, response, authority, cancellation_check=context.is_cancelled,
            effect_gate=context.begin_effect, runtime_generation=context.generation)

    def _resume_value(self, cursor, response, authority, *, cancellation_check, effect_gate, runtime_generation):
        cursor.guard_state = cursor.guard_state.model_copy(update={
            "started_at": cursor.guard_state.started_at + (utc_now() - cursor.waited_at)})
        cursor.owner_context = replace(cursor.owner_context, cancellation_check=cancellation_check,
            effect_gate=effect_gate, runtime_generation=runtime_generation)
        if isinstance(cursor.question, NestedSequenceInputRequest):
            nested = cursor.question
            before = getattr(nested.nesting_owner._nesting, "stack", ())
            nested.nesting_owner._nesting.stack = nested.nesting_stack
            try:
                child_result = nested.child_runtime._resume_value(nested.child_cursor, response, authority,
                    cancellation_check=cancellation_check, effect_gate=effect_gate, runtime_generation=runtime_generation)
            except SequenceInputSuspended as waiting:
                cursor.question = nested_input_request(nested.child_runtime, waiting.cursor, nested.finish_child,
                    nested.nesting_owner, nested.nesting_stack)
                cursor.waited_at = utc_now()
                raise SequenceInputSuspended(cursor)
            except SequenceInputRejected:
                cursor.waited_at = utc_now()
                raise SequenceInputRejected(cursor) from None
            finally:
                nested.nesting_owner._nesting.stack = before
            cursor.resumed_dispatch = nested.finish_child(child_result)
            nested.child_runtime.stop()
        else:
            cursor.response = (response, authority)
        cursor.resuming = True
        return self._continue(cursor)

    def _reject_input(self, cursor, event, *, input_source=None):
        current, runtime, now = cursor, self, utc_now()
        while True:
            current.guard_state = current.guard_state.model_copy(update={
                "started_at": current.guard_state.started_at + (now - current.waited_at)})
            current.waited_at = now
            if not isinstance(current.question, NestedSequenceInputRequest):
                break
            runtime, current = current.question.child_runtime, current.question.child_cursor
        receipt = {"reason_code": "input_format_invalid", "interaction_id": cursor.interaction_id,
            "event_id": str(event.event_id)}
        if input_source is not None:
            receipt["input_source"] = input_source
        runtime._record_node_event(current.invocation_id, node_id=current.current_node,
            status="input_rejected", receipt=receipt)
        raise SequenceInputRejected(cursor) from None

    def _continue(self, cursor):
        previous = getattr(self._cursor_local, "current", None)
        self._cursor_local.current = cursor
        try:
            def cancelled():
                return cursor.owner_context.is_cancelled() or (
                    cursor.cancellation_check is not None and cursor.cancellation_check())

            segment = cursor.protocol.model_copy(update={"entry_node": cursor.current_node})
            result = _OriginalRuntimeSegment(self, cursor)._run_protocol(segment, initial_context=cursor.context,
                cancellation_check=cancelled, owner_context=cursor.owner_context,
                protocol_invocation_id=cursor.invocation_id)
            result = result.model_copy(update={"steps": cursor.steps, "invocation_id": cursor.invocation_id,
                "protocol_version": cursor.protocol.version, "caller_binding": cursor.caller_binding,
                "node_receipts": [dict(step.child_receipt) for step in cursor.steps if step.child_receipt is not None],
                "response_attachments": _merge_response_attachments(cursor.attachments,
                    [item.model_dump(mode="json") for item in result.response_attachments]),
                "recovery_status": "durable_recovery_blocked_on_restart"})
            with self._lock:
                if self._cursors.get(cursor.invocation_id) is not cursor:
                    raise HubRuntimeError("mobile.sequence.frontend.continuation_abandoned",
                        "The old input cursor was abandoned and cannot complete again.")
                self.invocation_journal.finish(cursor.invocation_id, status=result.status.value,
                    output_hash=sequence_canonical_hash(result.model_dump(mode="json")))
                self._cursors.pop(cursor.invocation_id, None)
                self._run_count += 1
                self._last_error = None
            return result
        except SequenceInputSuspended:
            raise
        except Exception:
            self.abandon(cursor.invocation_id, status="recovery_blocked")
            raise
        finally:
            self._cursor_local.current = previous

    def abandon(self, invocation_id, *, status="cancelled_partial"):
        with self._lock:
            self._delegations.pop(invocation_id, None)
            cursor = self._cursors.pop(invocation_id, None)
        if cursor is not None:
            if isinstance(cursor.question, NestedSequenceInputRequest):
                child = cursor.question
                child.child_runtime.abandon(child.child_cursor.invocation_id, status=status)
                child.child_runtime.stop()
            self.invocation_journal.finish(invocation_id, status=status)

    def abandon_run(self, run_id):
        with self._lock:
            owned = [key for key, cursor in self._cursors.items() if cursor.owner_context.run_id == run_id]
        for key in owned:
            self.abandon(key)

    def stop(self):
        with self._lock:
            owned = tuple(self._cursors)
        for key in owned:
            self.abandon(key, status="recovery_blocked")
        super().stop()

    def health(self):
        result = dict(super().health())
        with self._lock:
            result["waiting_for_input"] = sum(cursor.interaction_id is not None for cursor in self._cursors.values())
        result["worker_waiters"] = 0
        result["cold_resume"] = False
        return result


def _waiting_payload(cursor):
    leaf = _input_leaf(cursor)
    node = next(node for node in leaf.protocol.nodes if node.node_id == leaf.current_node)
    return {"status": "waiting_for_input", "protocol_id": cursor.protocol.protocol_id,
        "protocol_version": cursor.protocol.version, "invocation_id": cursor.invocation_id,
        "prompt": node.instruction, "expected_format": cursor.question.spec["expected_format"],
        _WAIT_KEY: cursor.invocation_id}


class _FrontendInvokeHandler:
    def __init__(self, delegate, runtime, read_only):
        self.delegate, self.runtime, self.read_only = delegate, runtime, read_only

    def execute(self, arguments, context):
        try:
            host = getattr(self.runtime, "frontend_host", None)
            provider = getattr(host.app, "mobile_sequence_authoring", None) if host is not None else None
            if provider is not None and provider.managed_nodes is not None:
                provider.managed_nodes.refresh()
            result = self.delegate.execute(arguments, context)
            if isinstance(result, CapabilityHandlerResult) and result.effect_receipt is not None:
                receipt = result.effect_receipt
                prefix = "sequence_journal.invocation:"
                if not receipt.result_ref.startswith(prefix):
                    raise ValueError("Original Sequence completion lost its durable journal binding")
                output = dict(result.output)
                output.setdefault("invocation_id", receipt.result_ref[len(prefix):])
                return replace(result, output=output, effect_receipt=None if self.read_only else receipt)
            return result
        except SequenceInputSuspended as waiting:
            payload = _waiting_payload(waiting.cursor)
            # Input admission does not claim that child effects completed.
            payload["admission_receipt"] = {"receipt_type": "sequence_input_admitted",
                "parent_operation_id": str(waiting.cursor.owner_context.current_execution_id),
                "result_ref": "sequence_journal.invocation:" + waiting.cursor.invocation_id,
                "graph_completed": False}
            return CapabilityHandlerResult(output=payload)


def wrap_frontend_registration(registration, runtime):
    """Keep canonical/compat schemas and original non-waiting handler behavior."""
    if registration.definition.capability_id not in INVOKE_IDS:
        return registration
    if not isinstance(runtime, MobileSequenceFrontendRuntime):
        raise ValueError("Native INPUT registration needs the composition-owned Runtime")
    from core.beichen_hub.capabilities.builtins import _RunAbilityProtocolHandler
    if type(registration.handler) is not _RunAbilityProtocolHandler or registration.handler._service is not runtime:
        raise ValueError("Native INPUT must wrap the original Sequence handler")
    from core.beichen_hub.capabilities.registry import metadata_for_capability
    effective = registration.definition.model_copy(update=metadata_for_capability(registration.definition))
    definition = effective.model_copy(update={"description": effective.description +
        " Protocols containing FRONTEND input must be the only tool call in that model output."})
    return replace(registration, definition=definition, handler=_FrontendInvokeHandler(registration.handler, runtime,
        definition.side_effect == CapabilitySideEffect.READ))


def _bound_interaction(cursor, pending):
    cursor.interaction_id = pending.interaction.interaction_id
    leaf = cursor
    while isinstance(leaf.question, NestedSequenceInputRequest):
        leaf = leaf.question.child_cursor
        leaf.interaction_id = pending.interaction.interaction_id
    interaction = pending.interaction.model_copy(update={"metadata": {**pending.interaction.metadata,
        "capability_id": pending.tool_result.capability_id,
        "sequence_invocation_id": cursor.invocation_id, "sequence_node_id": cursor.current_node,
        "parent_operation_id": str(cursor.owner_context.current_execution_id),
        "sequence_input_invocation_id": leaf.invocation_id, "sequence_input_node_id": leaf.current_node,
        "mobile_sequence_delegate_available": True}})
    return pending.model_copy(update={"interaction": interaction})


def install_sequence_frontend_runner(runner, runtime):
    """Narrow hooks; retain original budgets, grants, leases, WAIT and transcript."""
    if getattr(runner, "_sequence_frontend_runtime", None) is not None:
        raise ValueError("Native INPUT runner adapter is already installed")
    runner._sequence_frontend_runtime = runtime
    original_index = runner._request_input_index
    original_ordered = runner._capability_executor.execute_ordered
    original_execute = runner._execute_pending_tool_batch
    original_resume = runner._resume_pending
    original_process = runner.process

    def process(self, context):
        def advance(phase, invocation_id):
            if phase == HubRunPhase.FINALIZING:
                with runtime._lock:
                    if any(cursor.owner_context.run_id == context.run_state.run_id
                            and cursor.invocation_id in runtime._delegations for cursor in runtime._cursors.values()):
                        raise HubRuntimeError("mobile.sequence.frontend.answer_not_submitted",
                            "Beichen did not submit a valid structured answer; the pending graph was not completed.")
            return context._advance_phase(phase, invocation_id)
        return original_process(replace(context, _advance_phase=advance))

    def input_index(self, batch):
        found = original_index(batch)
        return found if found is not None else next((index for index, result in enumerate(batch.results)
            if runtime.pending_cursor(result) is not None), None)

    def ordered(executor, calls, *, catalog, context, prepared_requests=None, prepared_from_index=None):
        from mobile_sequence_frontend_submit import SUBMIT_ID
        if len(calls) > 1:
            names = {item.llm_name: item.capability_id for item in catalog.capabilities}
            if any(names.get(call.tool_name) == SUBMIT_ID for call in calls):
                return executor.reject_ordered(calls, catalog=catalog, context=context,
                    status=ToolExecutionStatus.FAILED, code="HUB-AGENT-PROTOCOL-INVALID",
                    message="A delegated Sequence input submission must be the only tool call in its model output.")
            for call in calls:
                if names.get(call.tool_name) not in INVOKE_IDS:
                    continue
                try:
                    waits = runtime.can_wait(call.arguments["protocol_id"])
                except (KeyError, ValueError, HubRuntimeError):
                    waits = False
                if waits:
                    return executor.reject_ordered(calls, catalog=catalog, context=context,
                        status=ToolExecutionStatus.FAILED, code="HUB-AGENT-PROTOCOL-INVALID",
                        message="A Sequence protocol containing FRONTEND input must be the only tool call in its model output.")
        return original_ordered(calls, catalog=catalog, context=context,
            prepared_requests=prepared_requests, prepared_from_index=prepared_from_index)

    def execute(self, context, lease, session, pending_batch, active_started, budget_segment):
        session, directive, budget = original_execute(context, lease, session, pending_batch, active_started, budget_segment)
        if isinstance(session.pending, AgentPendingInput):
            cursor = runtime.pending_cursor(session.pending.tool_result)
            if cursor is not None:
                pending = _bound_interaction(cursor, session.pending)
                session = self._save(lease, session.model_copy(update={"pending": pending}))
                directive = directive.model_copy(update={"pending_interaction": pending.interaction})
        return session, directive, budget

    def resume(self, context, lease, session):
        from mobile_sequence_frontend_submit import SUBMIT_ID, activate_delegation
        pending = session.pending
        result = pending.tool_result if isinstance(pending, AgentPendingInput) else None
        if result is None or result.capability_id not in INVOKE_IDS | {SUBMIT_ID} or not isinstance(result.output, dict) or _WAIT_KEY not in result.output:
            return original_resume(context, lease, session)
        payload = context.trigger_event.payload
        if not isinstance(payload, InteractionResponsePayload) or payload.interaction_id != pending.interaction.interaction_id:
            return original_resume(context, lease, session)
        cursor = runtime.pending_cursor(result)
        try:
            if cursor is None:
                raise HubRuntimeError("mobile.sequence.frontend.cold_resume_rejected", "Suspended Sequence tasks are not resumed after restart.")
            if activate_delegation(runtime, cursor, pending, context):
                return original_resume(context, lease, session)
            complete = runtime.resume_input(cursor, pending, context)
            if complete.status.value != "completed":
                raise HubRuntimeError("mobile.sequence.frontend.continuation_" + complete.status.value, complete.message)
            from core.beichen_hub.capabilities.builtins import _protocol_runtime_model_dump
            output = _protocol_runtime_model_dump(complete)
            output["invocation_id"] = complete.invocation_id
            output["protocol_version"] = complete.protocol_version
            if complete.response_attachments:
                output["_response_attachments"] = [item.model_dump(mode="json") for item in complete.response_attachments]
            final = result.model_copy(update={"output": output, "response_attachments": complete.response_attachments,
                "result_bytes": len(_json(output).encode("utf-8"))})
            self._publish_tool_attachments(context, pending.invocation_id, [final])
            pending = pending.model_copy(update={"tool_result": final})
            session = self._save(lease, session.model_copy(update={"pending": pending}))
            return original_resume(context, lease, session)
        except (SequenceInputSuspended, SequenceInputRejected) as waiting:
            output = _waiting_payload(waiting.cursor)
            if isinstance(waiting, SequenceInputRejected):
                output["input_error"] = {"code": "input_format_invalid",
                    "message": "The answer does not match this question's required format."}
                output["prompt"] = output["input_error"]["message"] + "\n" + output["prompt"]
            new_result = result.model_copy(update={"output": output,
                "result_bytes": len(_json(output).encode("utf-8"))})
            interaction = PendingInteraction(**self._interaction_expiry(), kind=InteractionKind.INPUT,
                requested_by_invocation_id=pending.invocation_id, prompt=new_result.output["prompt"],
                expected_format=new_result.output["expected_format"], metadata={
                    "tool_call_id": pending.tool_call.tool_call_id, "provider_call_id": pending.tool_call.provider_call_id})
            new_pending = _bound_interaction(waiting.cursor, AgentPendingInput(interaction=interaction,
                invocation_id=pending.invocation_id, tool_call=pending.tool_call, tool_result=new_result))
            session = self._save(lease, session.model_copy(update={"pending": new_pending}))
            return session, RunDirective(kind=RunDirectiveKind.WAIT_FOR_INPUT, pending_interaction=new_pending.interaction)
        except Exception as error:
            self._record_runner_error(context, error, session)
            if cursor is not None:
                runtime.abandon(cursor.invocation_id, status="recovery_blocked")
            return session, self._fail(getattr(error, "code", "mobile.sequence.frontend.input_invalid"),
                "The suspended Sequence could not safely continue.", "The old graph is not restarted or repeated.")

    runner._request_input_index = MethodType(input_index, runner)
    runner._capability_executor.execute_ordered = MethodType(ordered, runner._capability_executor)
    runner._execute_pending_tool_batch = MethodType(execute, runner)
    runner._resume_pending = MethodType(resume, runner)
    runner.process = MethodType(process, runner)
