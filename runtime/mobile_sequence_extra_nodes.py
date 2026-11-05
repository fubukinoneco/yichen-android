"""Real Android PROTOCOL, LLM_STEP and MEMORY owners for the original dispatcher.

The PC composition does not supply these owners. These platform bindings reuse
its Runtime, Beichen LLMCoreGateway and protected capability executor; they
do not introduce a second protocol, model chooser, memory writer or authority.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import replace

from core.beichen_hub.contracts import (
    ControlMode, ProtocolInterfaceCard, ProtocolInterfaceKind, ProtocolNodeType,
    sequence_canonical_hash,
)
from core.beichen_hub.sequence_protocol import ProtocolRuntime
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.sequence_protocol.dispatcher import (
    CapabilityExecutorNodePort, ProtocolNodeDispatchResult, ProtocolNodeDispatchStatus,
)
from mobile_sequence_nodes import SequenceOwnerExecutionError, _json, _owner_context, _result
from mobile_sequence_llm import MobileBeichenSequenceLlmOwner, REPORT_SCHEMA


EXTRA_NODE_TYPES = frozenset({ProtocolNodeType.PROTOCOL, ProtocolNodeType.LLM_STEP, ProtocolNodeType.MEMORY})
_NAME = re.compile(r"[A-Za-z][A-Za-z_0-9]{0,127}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")


def graph_key(protocol):
    return (protocol.protocol_id, protocol.version,
        sequence_canonical_hash(protocol.model_dump(mode="json")))


def _bindings(value):
    if not isinstance(value, dict) or len(value) > 64:
        raise ValueError("Sequence typed input bindings must be bounded objects")
    for name, binding in value.items():
        if not isinstance(name, str) or _NAME.fullmatch(name) is None or not isinstance(binding, dict):
            raise ValueError("Sequence typed input binding is invalid")
        if set(binding) == {"context_key"}:
            key = binding["context_key"]
            if not isinstance(key, str) or not key or key.startswith("_"):
                raise ValueError("Sequence typed input cannot read private runtime context")
        elif set(binding) != {"literal"}:
            raise ValueError("Sequence typed input must use original literal/context_key bindings")
    return json.loads(_json(value))


def _arguments(bindings, context):
    return json.loads(_json({name: value["literal"] if "literal" in value else context[value["context_key"]]
        for name, value in bindings.items()}))


def memory_interface_cards(app):
    """Read-only original capability projections, not interface registration/CRUD."""
    mode = app.persona_store.resolve_work_mode("native-sequence")
    tools = app.capability_registry.snapshot(mode, ControlMode.PROJECT).capabilities
    return tuple(ProtocolInterfaceCard.from_capability(item).model_copy(update={"kind": ProtocolInterfaceKind.MEMORY})
        for item in tools if item.enabled and item.capability_id.startswith("beichen.xingshi."))


def extra_node_authoring_contracts():
    """Exact Android metadata contracts maintained beside their validators."""
    bindings = {"type": "object", "maxProperties": 64, "propertyNames": {"pattern": _NAME.pattern},
        "additionalProperties": {"oneOf": [
            {"type": "object", "properties": {"literal": {}}, "required": ["literal"], "additionalProperties": False},
            {"type": "object", "properties": {"context_key": {"type": "string", "minLength": 1,
                "pattern": "^[^_]"}}, "required": ["context_key"], "additionalProperties": False}]}}
    acceptance = {"type": "object", "properties": {"summary": {"type": "string", "pattern": "\\S"},
        "criteria": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": "\\S"}}},
        "required": ["summary", "criteria"], "additionalProperties": False}
    return {
        "protocol": {"metadata_key": "android_protocol_binding_v1", "schema": {"type": "object", "properties": {
            "protocol_id": {"type": "string", "pattern": "\\S"}, "version": {"type": "string", "pattern": "\\S"},
            "input_bindings": bindings}, "required": ["protocol_id", "version", "input_bindings"], "additionalProperties": False},
            "instructions": ["Choose an existing activated publication's exact protocol_id and version; discover with registry list/describe and lifecycle.",
                "Do not submit definition_hash, package_hash, authority or parent IDs. The trusted owner freezes those fields.",
                "input_bindings maps child public input names to exactly one literal or context_key. A context_key cannot start with underscore.",
                "Execution keeps the original bounded graph/depth checks and current effect authority; new parents cannot bypass a stopped child."],
            "example": {"android_protocol_binding_v1": {"protocol_id": "example.published.child", "version": "1.0.0",
                "input_bindings": {"question": {"context_key": "answer"}, "limit": {"literal": 3}}}},
            "output": {"protocol_result": "Original frozen child Runtime result; child outputs live in protocol_result.context."}},
        "llm_step": {"metadata_key": "android_llm_step_v1", "schema": {"type": "object", "properties": {
            "acceptance_contract": acceptance, "context_bindings": bindings, "business_input_bindings": bindings,
            "timeout_seconds": {"type": "number", "minimum": .1, "maximum": 180}},
            "required": ["acceptance_contract", "context_bindings", "business_input_bindings", "timeout_seconds"],
            "additionalProperties": False}, "instruction": "Non-empty task goal; never permission, endpoint, credential or a Workbench request.",
            "example": {"android_llm_step_v1": {"acceptance_contract": {"summary": "Return the requested report.",
                "criteria": ["Answer the supplied question."]}, "context_bindings": {"question": {"context_key": "answer"}},
                "business_input_bindings": {}, "timeout_seconds": 30}}, "output_schema": REPORT_SCHEMA,
            "owner": "Beichen's own LLMCoreGateway and configured model; Workbench remains independent."}}




def validate_extra_binding(host, store, protocol, node, *, restored_protocol_key=None, allow_retired_reference=False):
    """Freeze owner inputs/readiness during prepare and verify them again at commit."""
    if node.node_type == ProtocolNodeType.PROTOCOL:
        value = node.metadata.get("android_protocol_binding_v1")
        fields = {"protocol_id", "version", "input_bindings"}
        if not isinstance(value, dict) or set(value) != fields:
            raise ValueError("PROTOCOL requires its frozen published target and typed input bindings")
        if any(not isinstance(value[key], str) or not value[key].strip() for key in ("protocol_id", "version")):
            raise ValueError("PROTOCOL target identity/version is invalid")
        choices = [key for key in store.protocols if key[:2] == (value["protocol_id"], value["version"])
            and (allow_retired_reference or key not in getattr(store, "reference_retired_keys", ()))]
        if restored_protocol_key is not None:
            # Only the activation owner supplies the original persisted pin.
            # New authoring still rejects ambiguous releases of the same version.
            choices = [key for key in choices if key == restored_protocol_key]
        if len(choices) != 1 or choices[0] == graph_key(protocol):
            raise ValueError("PROTOCOL target must be an existing exact published version")
        target_key = choices[0]
        package_hash = store.package_hashes.get(target_key)
        if package_hash is None and target_key not in store.bundled_protocols:
            raise ValueError("PROTOCOL target is not an activated publication")
        # Authors select a release, not security hashes. The trusted owner freezes those pins.
        migration = getattr(getattr(store, "owner", None), "reference_migration", None)
        publication_class = ("android_builtin_reference_revision" if migration is not None and target_key in migration.by_target
            else "formal_candidate" if package_hash is not None else "bundled_trusted_release")
        return {**value, "definition_hash": target_key[2], "package_hash": package_hash,
            "publication_class": publication_class,
            "bundled_manifest_hash": store.original_manifest.manifest_hash if package_hash is None else None,
            "input_bindings": _bindings(value["input_bindings"])}
    if node.node_type == ProtocolNodeType.MEMORY:
        reference = node.interface_ref
        card = next((item for item in memory_interface_cards(host.app) if reference is not None
            and reference.kind == ProtocolInterfaceKind.MEMORY and item.ref_id == reference.ref_id), None)
        if card is None:
            raise ValueError("MEMORY requires an enabled original registered Xingshi capability")
        bindings = _bindings(node.metadata.get("tool_argument_bindings", {}))
        return {"card": card.model_dump(mode="json"), "argument_bindings": bindings}
    if node.node_type == ProtocolNodeType.LLM_STEP:
        value = node.metadata.get("android_llm_step_v1")
        if not isinstance(value, dict) or set(value) != {"acceptance_contract", "context_bindings",
                "business_input_bindings", "timeout_seconds"}:
            raise ValueError("LLM_STEP requires an original acceptance contract and typed inputs")
        if not isinstance(node.instruction, str) or not node.instruction.strip():
            raise ValueError("LLM_STEP instruction is its non-empty task goal, never authority")
        timeout = value["timeout_seconds"]
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not .1 <= timeout <= 180:
            raise ValueError("LLM_STEP wait timeout is outside the existing mobile owner bounds")
        accepted = value["acceptance_contract"]
        if (not isinstance(accepted, dict) or set(accepted) != {"summary", "criteria"}
                or not isinstance(accepted["summary"], str) or not accepted["summary"].strip()
                or not isinstance(accepted["criteria"], list) or not accepted["criteria"]
                or any(not isinstance(item, str) or not item.strip() for item in accepted["criteria"])):
            raise ValueError("LLM_STEP requires its fixed summary and acceptance criteria")
        return {"acceptance_contract": json.loads(_json(accepted)),
            "context_bindings": _bindings(value["context_bindings"]),
            "business_input_bindings": _bindings(value["business_input_bindings"]), "timeout_seconds": timeout}
    raise ValueError("Not an Android extra owner node")


class _ExtraOwner:
    node_type = None

    def __init__(self, host, store):
        self.host, self.store = host, store
        self._lease_lock = threading.RLock()
        self._active_services = set()

    def health(self):
        with self._lease_lock:
            return {"kind": self.node_type.value, "active_owner_leases": len(self._active_services)}

    def _admit(self, request):
        invalid = _owner_context(request, self.node_type.value)
        if invalid is not None:
            return invalid, None
        try:
            self.host.governance.authorize(self.host.scope, action="mobile.sequence.node")
            self.host.trusted_run(request.owner_context.run_id)
            with self.store.lock:
                key = graph_key(request.protocol)
                spec = self.store.extra_specs.get((key, request.node.node_id))
                arguments = ({"restored_protocol_key": (spec.get("protocol_id"),
                    spec.get("version"), spec.get("definition_hash"))}
                    if isinstance(spec, dict) and self.node_type == ProtocolNodeType.PROTOCOL else {})
                if self.node_type == ProtocolNodeType.PROTOCOL and arguments:
                    owner = getattr(self.store, "owner", None)
                    arguments["allow_retired_reference"] = owner is not None and owner.is_frozen_request(request)
                if spec is None or request.node.node_type != self.node_type or (
                        validate_extra_binding(self.host, self.store, request.protocol, request.node, **arguments) != spec):
                    raise ValueError("Sequence owner binding changed")
            if self._cancelled(request):
                return _result(ProtocolNodeDispatchStatus.BLOCKED, self.node_type.value + "_cancelled_before_start",
                    "The node was cancelled before owner execution."), None
            return None, json.loads(_json(spec))
        except Exception:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, self.node_type.value + "_binding_unavailable",
                "The exact published binding, authenticated Run or current owner is unavailable."), None

    @staticmethod
    def _cancelled(request):
        try:
            return request.owner_context.is_cancelled() or (request.cancellation_check is not None and request.cancellation_check())
        except Exception:
            return True

    def _receipt(self, request, **values):
        return {"receipt_type": "sequence_" + self.node_type.value + "_operation",
            "parent_operation_id": str(request.owner_context.current_execution_id),
            "protocol_invocation_id": request.protocol_invocation_id,
            "protocol_id": request.protocol.protocol_id, "protocol_version": request.protocol.version,
            "protocol_node_id": request.node.node_id, "node_attempt": request.node_attempt, **values}


class _PinnedRegistry:
    def __init__(self, protocol, generation):
        self.protocol, self.generation = protocol.model_copy(deep=True), generation

    def get(self, protocol_id):
        if protocol_id != self.protocol.protocol_id:
            raise KeyError(protocol_id)
        return self.protocol.model_copy(deep=True)


class _StartedJournal:
    """Child Runtime shares the live original journal without its restart sweep."""
    def __init__(self, delegate):
        self.delegate = delegate

    def start(self):
        return 0

    def __getattr__(self, name):
        return getattr(self.delegate, name)


class MobileNestedProtocolOwnerPort(_ExtraOwner):
    node_type = ProtocolNodeType.PROTOCOL
    MAX_NESTING_DEPTH = 8

    def __init__(self, host, store):
        super().__init__(host, store)
        self._nesting = threading.local()

    def _child_result(self, request, spec, target, result, *, reauthorize=False):
        if reauthorize:
            invalid, current = self._admit(request)
            if invalid is not None:
                return invalid
            if current != spec:
                return _result(ProtocolNodeDispatchStatus.BLOCKED, "protocol_child_binding_changed",
                    "The resumed child is not the exact originally published target.")
        status = {"completed": ProtocolNodeDispatchStatus.COMPLETED,
            "blocked": ProtocolNodeDispatchStatus.BLOCKED, "failed": ProtocolNodeDispatchStatus.FAILED,
            "uncertain": ProtocolNodeDispatchStatus.UNCERTAIN,
            "cancelled_partial": ProtocolNodeDispatchStatus.UNCERTAIN}[result.status.value]
        receipt = self._receipt(request, status=result.status.value, child_invocation_id=result.invocation_id,
            child_protocol_id=target.protocol_id, child_protocol_version=target.version,
            child_definition_hash=spec["definition_hash"], child_package_hash=spec["package_hash"],
            node_receipts=result.node_receipts, child_publication_class=spec["publication_class"])
        return _result(status, "protocol_child_" + result.status.value,
            "The exact published child protocol returned its original Runtime result.",
            output={"protocol_result": result.model_dump(mode="json"),
                "_response_attachments": [item.model_dump(mode="json") for item in result.response_attachments]}
                if status == ProtocolNodeDispatchStatus.COMPLETED else None, receipt=receipt)

    def dispatch(self, request):
        invalid, spec = self._admit(request)
        if invalid is not None:
            return invalid
        key = (spec["protocol_id"], spec["version"], spec["definition_hash"])
        before = getattr(self._nesting, "stack", ())
        parent = graph_key(request.protocol)
        stack = before or (parent,)
        if stack[-1] != parent or key in stack or len(stack) >= self.MAX_NESTING_DEPTH:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, "protocol_cycle_or_depth_rejected",
                "Nested execution cannot cycle or exceed its bounded owner depth.")
        suspended = False
        try:
            inputs = _arguments(spec["input_bindings"], request.context)
            with self.store.lock:
                target = self.store.protocols[key].model_copy(deep=True)
                generation = self.host.app.sequence_protocols.generation
            original = self.host.app.sequence_runtime
            child = type(original)(registry=_PinnedRegistry(target, generation), guard=original.guard,
                artifact_root=original.artifact_root, trusted_script_manifest=self.store.manifest,
                node_dispatcher=original.node_dispatcher,
                invocation_journal=_StartedJournal(original.invocation_journal), require_script_parent_operation=True)
            child.install_node_dispatcher(original.node_dispatcher)
            child._nested_parent_request = request
            from mobile_sequence_frontend import MobileSequenceFrontendRuntime, SequenceInputSuspended, nested_input_request
            if isinstance(child, MobileSequenceFrontendRuntime):
                child.frontend_host = self.host
                child._cursor_local = original._cursor_local
            lease = id(child)
            with self._lease_lock:
                self._active_services.add(lease)
            self._nesting.stack = (*stack, key)
            child.start()
            try:
                result = child.run(target.protocol_id, inputs, owner_context=request.owner_context,
                    cancellation_check=lambda: self._cancelled(request), caller_binding={
                        "kind": "nested_protocol", "run_id": str(request.owner_context.run_id),
                        "invocation_id": str(request.owner_context.invocation_id),
                        "parent_protocol_invocation_id": request.protocol_invocation_id,
                        "parent_protocol_node_id": request.node.node_id,
                        "parent_operation_id": str(request.owner_context.current_execution_id),
                        "published_package_hash": spec["package_hash"]})
            except SequenceInputSuspended as waiting:
                suspended = True
                return nested_input_request(child, waiting.cursor,
                    lambda result: self._child_result(request, spec, target, result, reauthorize=True), self, (*stack, key))
            return self._child_result(request, spec, target, result)
        except HubRuntimeError as error:
            if error.code in {"mobile.sequence.activation.protocol_new_admission_disabled",
                    "mobile.sequence.activation.frozen_parent_unavailable", "mobile.sequence.activation.admission_definition_changed"}:
                return _result(ProtocolNodeDispatchStatus.BLOCKED, "protocol_new_admission_disabled",
                    "No child began: the real parent journal and frozen target did not admit this new invocation.")
            return _result(ProtocolNodeDispatchStatus.UNCERTAIN, "protocol_child_result_unknown",
                "The original child Runtime did not provide a durable definitive result.")
        except Exception:
            return _result(ProtocolNodeDispatchStatus.UNCERTAIN, "protocol_child_result_unknown",
                "The original child Runtime did not provide a durable definitive result.")
        finally:
            self._nesting.stack = before
            if "child" in locals() and not suspended:
                child.stop()
            if "lease" in locals():
                with self._lease_lock:
                    self._active_services.discard(lease)


class MobileMemoryNodeOwnerPort(_ExtraOwner):
    node_type = ProtocolNodeType.MEMORY

    def __init__(self, host, store, capability_port):
        super().__init__(host, store)
        if type(capability_port) is not CapabilityExecutorNodePort or capability_port.executor is not host.app.capability_executor:
            raise ValueError("MEMORY must reuse the original protected capability executor")
        self.capability_port = capability_port

    def dispatch(self, request):
        invalid, spec = self._admit(request)
        if invalid is not None:
            return invalid
        try:
            _arguments(spec["argument_bindings"], request.context)
        except Exception:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, "memory_arguments_invalid",
                "MEMORY arguments must be its frozen typed bindings, never instruction text.")
        # This preserves original catalog disclosure, D3/T0, lineage, schema and confirmation.
        return self.capability_port.dispatch(request)


class MobileBeichenLlmStepOwnerPort(_ExtraOwner):
    node_type = ProtocolNodeType.LLM_STEP

    def __init__(self, host, store):
        super().__init__(host, store)
        self.llm_owner = MobileBeichenSequenceLlmOwner(host)

    def close_admission(self):
        self.llm_owner.close()

    def wait_for_idle(self, timeout_seconds):
        deadline = time.monotonic() + timeout_seconds
        while self.health()["active_owner_leases"]:
            if time.monotonic() >= deadline:
                return False
            time.sleep(.025)
        return True

    def dispatch(self, request):
        invalid, spec = self._admit(request)
        if invalid is not None:
            return invalid
        token = "sequence-llm:" + sequence_canonical_hash({"invocation": request.protocol_invocation_id,
            "node": request.node.node_id, "attempt": request.node_attempt})
        receipt = self._receipt(request, operation_id=token, owner="beichen.llm_core_gateway")
        journal = self.host.app.sequence_runtime.invocation_journal
        try:
            inputs = {"context": _arguments(spec["context_bindings"], request.context),
                "business_input": _arguments(spec["business_input_bindings"], request.context)}
            journal.record_node(request.protocol_invocation_id, node_id=request.node.node_id,
                status="child_started", receipt={**receipt, "status": "admission_prepared"})
        except Exception:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, "llm_step_inputs_or_admission_invalid",
                "The typed inputs or durable owner admission are unavailable.")
        if self._cancelled(request) or request.owner_context.begin_effect() is not None:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, "llm_step_effect_gate_rejected",
                "The original parent effect gate did not admit this Beichen model operation.")
        with self._lease_lock:
            if token in self._active_services:
                return _result(ProtocolNodeDispatchStatus.BLOCKED, "llm_step_operation_active",
                    "This physical model operation is still unresolved.")
            self._active_services.add(token)
        box, done = {}, threading.Event()

        def invoke():
            try:
                box["output"] = self.llm_owner.execute(instruction=request.node.instruction,
                    arguments=inputs, owner_context=request.owner_context, operation_id=token,
                    cancellation_check=lambda: self._cancelled(request), timeout_seconds=spec["timeout_seconds"],
                    output_schema=REPORT_SCHEMA, acceptance_contract=spec["acceptance_contract"])
            except SequenceOwnerExecutionError as error:
                box["status"], box["code"], box["owner_receipt"] = error.status, error.code, error.receipt
            except BaseException:
                box["status"], box["code"] = "uncertain", "llm_step_effect_unknown"
            finally:
                with self._lease_lock:
                    self._active_services.discard(token)
                done.set()

        def settle(*, late=False):
            status = ProtocolNodeDispatchStatus(box.get("status", "completed"))
            if status == ProtocolNodeDispatchStatus.COMPLETED:
                try:
                    self.llm_owner._authorize(request.owner_context)
                    if self._cancelled(request) or request.owner_context.begin_effect() is not None:
                        status = ProtocolNodeDispatchStatus.UNCERTAIN
                except Exception:
                    status = ProtocolNodeDispatchStatus.UNCERTAIN
            final = {**receipt, "status": status.value, "owner_receipt": box.get("owner_receipt"),
                "physical_terminal": True}
            if "output" in box:
                final["result_hash"] = sequence_canonical_hash(box["output"])
            journal.record_node(request.protocol_invocation_id, node_id=request.node.node_id,
                status="child_late_reconciled" if late else "child_" + status.value, receipt=final)
            return _result(status, box.get("code", "llm_step_" + status.value),
                "The original Beichen model owner returned its real outcome.",
                output=box.get("output") if status == ProtocolNodeDispatchStatus.COMPLETED else None, receipt=final)

        try:
            threading.Thread(target=invoke, name="beichen-sequence-llm", daemon=True).start()
        except Exception:
            with self._lease_lock:
                self._active_services.discard(token)
            return _result(ProtocolNodeDispatchStatus.FAILED, "llm_step_worker_not_started",
                "No model worker was started.", receipt={**receipt, "status": "not_started"})
        deadline = time.monotonic() + spec["timeout_seconds"]
        while not done.wait(.025):
            if self._cancelled(request) or time.monotonic() >= deadline:
                def reconcile():
                    done.wait()
                    try:
                        settle(late=True)
                    except Exception:
                        pass
                threading.Thread(target=reconcile, name="beichen-sequence-llm-late", daemon=True).start()
                return _result(ProtocolNodeDispatchStatus.UNCERTAIN, "llm_step_cancel_or_timeout",
                    "Cancellation is a request; the physical Beichen owner lease remains until cleanup.",
                    receipt={**receipt, "status": "effect_unknown", "physical_terminal": False})
        try:
            return settle()
        except Exception:
            return _result(ProtocolNodeDispatchStatus.UNCERTAIN, "llm_step_result_not_recorded",
                "The real result could not be durably recorded; it is not redispatched.",
                receipt={**receipt, "status": "effect_unknown"})


EXTRA_OWNER_TYPES = {ProtocolNodeType.PROTOCOL: MobileNestedProtocolOwnerPort,
    ProtocolNodeType.MEMORY: MobileMemoryNodeOwnerPort, ProtocolNodeType.LLM_STEP: MobileBeichenLlmStepOwnerPort}


def extra_owner_ports(host, store):
    original_tool = host.app.sequence_runtime.node_dispatcher._owner_ports[ProtocolNodeType.TOOL]
    return {ProtocolNodeType.PROTOCOL: MobileNestedProtocolOwnerPort(host, store),
        ProtocolNodeType.MEMORY: MobileMemoryNodeOwnerPort(host, store, original_tool),
        ProtocolNodeType.LLM_STEP: MobileBeichenLlmStepOwnerPort(host, store)}
