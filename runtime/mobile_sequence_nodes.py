"""Trusted Android node owners in front of the unchanged Sequence dispatcher.

Bindings are created by composition, never by protocol input. MCP transport is
an explicitly supplied service; this module does not discover or launch one.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities.provider import ToolExecutionContext
from core.beichen_hub.contracts import (
    AbilityProtocol, ProtocolInterfaceCard, ProtocolInterfaceKind,
    ProtocolNodeType, sequence_canonical_hash,
)
from core.beichen_hub.sequence_protocol import (
    ProtocolNodeDispatchRequest, ProtocolNodeDispatchResult,
    ProtocolNodeDispatchStatus, TrustedScriptHandler, TrustedScriptManifest,
    TrustedScriptOwnerPort, bundled_trusted_script_manifest,
    StandardProtocolFileProvider,
)


_MAX_JSON_BYTES = 131072
_SORT_REF = "core/beichen_hub/sequence_protocol/general_search/semantic_weight_sort.py"
_ARGUMENT_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,127}\Z")


class SequenceOwnerExecutionError(RuntimeError):
    """A definitive owner failure, distinct from an unresolved effect."""
    def __init__(self, code, *, status="failed", receipt=None):
        if status not in {"failed", "blocked"}:
            raise ValueError("owner failure must be definitive")
        self.code, self.status, self.receipt = code, status, receipt
        super().__init__(code)


def _json(value: Any, *, limit: int = _MAX_JSON_BYTES) -> str:
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False,
                         sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > limit:
        raise ValueError("Sequence owner JSON exceeds its bound")
    return encoded


def _schema(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("Sequence owner requires an object schema")
    snapshot = json.loads(_json(schema, limit=65536))

    def check_refs(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"$ref", "$dynamicRef"} and (
                        not isinstance(child, str) or not child.startswith("#")):
                    raise ValueError("Sequence owner schemas cannot retrieve external refs")
                check_refs(child)
        elif isinstance(value, list):
            for child in value:
                check_refs(child)

    check_refs(snapshot)
    Draft202012Validator.check_schema(snapshot)
    return snapshot


@dataclass(frozen=True, slots=True)
class TrustedNodePin:
    protocol_id: str
    protocol_version: str
    node_id: str
    node_type: ProtocolNodeType
    interface_ref_id: str
    definition_hash: str

    @classmethod
    def from_protocol(cls, protocol: AbilityProtocol, node_id: str):
        node = next((item for item in protocol.nodes if item.node_id == node_id), None)
        if node is None or node.interface_ref is None:
            raise ValueError("Trusted node must reference a published protocol interface")
        return cls(protocol.protocol_id, protocol.version, node_id,
                   node.node_type, node.interface_ref.ref_id,
                   sequence_canonical_hash(protocol.model_dump(mode="json")))

    def matches(self, request: ProtocolNodeDispatchRequest) -> bool:
        ref = request.node.interface_ref
        if (request.protocol.protocol_id != self.protocol_id
                or request.protocol.version != self.protocol_version
                or request.node.node_id != self.node_id
                or request.node.node_type != self.node_type
                or ref is None or ref.ref_id != self.interface_ref_id):
            return False
        declared = next((node for node in request.protocol.nodes
                         if node.node_id == self.node_id), None)
        return declared == request.node and self.definition_hash == sequence_canonical_hash(
            request.protocol.model_dump(mode="json"))


@dataclass(frozen=True, slots=True)
class OwnerBindingSpec:
    pin: TrustedNodePin
    card_json: str
    argument_bindings_json: str
    owner_id: str
    permission_scope: str
    timeout_seconds: float = 30.0
    max_result_bytes: int = _MAX_JSON_BYTES
    binding_hash: str = field(init=False)

    def __post_init__(self):
        card = self.card()
        expected_kind = {ProtocolNodeType.MCP: ProtocolInterfaceKind.MCP,
                         ProtocolNodeType.SKILL: ProtocolInterfaceKind.SKILL,
                         ProtocolNodeType.SCRIPT: ProtocolInterfaceKind.SCRIPT}.get(self.pin.node_type)
        if card.kind != expected_kind or card.ref_id != self.pin.interface_ref_id:
            raise ValueError("Node binding and interface definition disagree")
        if not self.owner_id.strip() or not self.permission_scope.strip():
            raise ValueError("Sequence owner and permission must be explicit")
        if (isinstance(self.timeout_seconds, bool)
                or not 0.1 <= self.timeout_seconds <= 180
                or not 1024 <= self.max_result_bytes <= _MAX_JSON_BYTES):
            raise ValueError("Sequence owner resource bounds are invalid")
        _schema(card.input_schema)
        _schema(card.output_schema)
        bindings = json.loads(self.argument_bindings_json)
        if not isinstance(bindings, dict):
            raise ValueError("Sequence argument bindings must be an object")
        for name, binding in bindings.items():
            declared_mcp_property = card.kind == ProtocolInterfaceKind.MCP and name in card.input_schema.get("properties", {})
            if not (_ARGUMENT_NAME.fullmatch(name) or declared_mcp_property) or not isinstance(binding, dict):
                raise ValueError("Sequence argument binding is invalid")
            if set(binding) in ({"context_key"}, {"context_key", "default"}):
                key = binding["context_key"]
                if not isinstance(key, str) or not key or key.startswith("_"):
                    raise ValueError("Sequence arguments cannot select runtime-private context")
            elif set(binding) != {"literal"}:
                raise ValueError("Sequence argument binding is not declared")
        object.__setattr__(self, "binding_hash", sequence_canonical_hash({
            "protocol_definition_hash": self.pin.definition_hash,
            "node_id": self.pin.node_id, "card": json.loads(self.card_json),
            "arguments": bindings, "owner_id": self.owner_id,
            "permission_scope": self.permission_scope,
            "timeout_seconds": self.timeout_seconds,
            "max_result_bytes": self.max_result_bytes,
        }))

    @classmethod
    def create(cls, protocol, node_id, card, *, argument_bindings,
               owner_id, permission_scope, timeout_seconds=30.0,
               max_result_bytes=_MAX_JSON_BYTES):
        return cls(TrustedNodePin.from_protocol(protocol, node_id),
                   _json(card.model_dump(mode="json")), _json(argument_bindings),
                   owner_id, permission_scope, timeout_seconds, max_result_bytes)

    def card(self) -> ProtocolInterfaceCard:
        return ProtocolInterfaceCard.model_validate_json(self.card_json)

    def arguments(self, context: Mapping[str, Any]) -> dict[str, Any]:
        card = self.card()
        arguments = {}
        for name, binding in json.loads(self.argument_bindings_json).items():
            if "literal" in binding:
                arguments[name] = binding["literal"]
            else:
                key = binding["context_key"]
                if key not in context and "default" not in binding:
                    if card.kind == ProtocolInterfaceKind.MCP and name not in card.input_schema.get("required", []):
                        continue
                    raise ValueError("Sequence argument context is unavailable")
                arguments[name] = context[key] if key in context else binding["default"]
        arguments = json.loads(_json(arguments))
        Draft202012Validator(_schema(card.input_schema)).validate(arguments)
        return arguments


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    """A frozen original SKILL interface card and its exact instruction material."""
    card_json: str
    instructions: str
    source_sha256: str
    definition_hash: str = field(init=False)

    def __post_init__(self):
        card = ProtocolInterfaceCard.model_validate_json(self.card_json)
        if (card.kind != ProtocolInterfaceKind.SKILL or not card.version
                or not self.instructions.strip()
                or len(self.instructions.encode("utf-8")) > 32768
                or hashlib.sha256(self.instructions.encode("utf-8")).hexdigest() != self.source_sha256):
            raise ValueError("Published skill material is invalid")
        object.__setattr__(self, "definition_hash", sequence_canonical_hash({
            "card": json.loads(self.card_json), "instructions_sha256": self.source_sha256,
        }))

    @classmethod
    def from_published_markdown(cls, path: Path, card: ProtocolInterfaceCard, *, source_sha256: str):
        return cls.from_published_bytes(path.read_bytes(), card, source_sha256=source_sha256)

    @classmethod
    def from_published_bytes(cls, raw: bytes, card: ProtocolInterfaceCard, *, source_sha256: str):
        if hashlib.sha256(raw).hexdigest() != source_sha256:
            raise ValueError("Published SKILL.md changed after publication")
        text = raw.decode("utf-8")
        return cls(_json(card.model_dump(mode="json")), text, source_sha256)


class SkillExecutionService(Protocol):
    def execute(self, definition: SkillDefinition, arguments: dict[str, Any], *,
                owner_context: ToolExecutionContext, operation_id: str,
                cancellation_check: Callable[[], bool]) -> dict[str, Any]: ...


class McpToolService(Protocol):
    def call_tool(self, server_id: str, tool_name: str, arguments: dict[str, Any], *,
                  operation_id: str, timeout_seconds: float,
                  cancellation_check: Callable[[], bool]) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class TrustedSkillBinding:
    spec: OwnerBindingSpec
    definition: SkillDefinition
    service: SkillExecutionService | None

    def __post_init__(self):
        if self.spec.pin.node_type != ProtocolNodeType.SKILL or self.spec.card_json != self.definition.card_json:
            raise ValueError("Skill execution must bind its exact frozen definition")


@dataclass(frozen=True, slots=True)
class TrustedMcpBinding:
    spec: OwnerBindingSpec
    server_id: str
    tool_name: str
    service: McpToolService | None
    output_keys: tuple[str, ...] = ()

    def __post_init__(self):
        if (self.spec.pin.node_type != ProtocolNodeType.MCP
                or not _ARGUMENT_NAME.fullmatch(self.server_id)
                or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", self.tool_name)
                or len(set(self.output_keys)) != len(self.output_keys)
                or any(not _ARGUMENT_NAME.fullmatch(key) for key in self.output_keys)):
            raise ValueError("MCP binding target or output projection is invalid")


@dataclass(frozen=True, slots=True)
class PublishedScriptBinding:
    pin: TrustedNodePin
    handler: TrustedScriptHandler
    context_source_node_id: str | None = None

    def __post_init__(self):
        if (self.pin.node_type != ProtocolNodeType.SCRIPT
                or self.handler.protocol_id != self.pin.protocol_id
                or self.handler.node_id != self.pin.node_id
                or self.handler.interface_ref_id != self.pin.interface_ref_id):
            raise ValueError("SCRIPT handler must bind its exact published node")

    @classmethod
    def bundled_sort(cls, protocol: AbilityProtocol, node_id: str, *, source_node_id: str):
        """Rebind only the audited data-only original sorter, never arbitrary modules."""
        pin = TrustedNodePin.from_protocol(protocol, node_id)
        if pin.interface_ref_id != _SORT_REF:
            raise ValueError("Android only publishes the original data-only search sorter")
        if not any(node.node_id == source_node_id and node.node_type in {
                ProtocolNodeType.TOOL, ProtocolNodeType.MCP} for node in protocol.nodes):
            raise ValueError("Original sorter input must come from a declared TOOL or MCP child")
        import core.beichen_hub.sequence_protocol as sequence_package
        root = Path(sequence_package.__file__).resolve().parent
        source = next(item for item in StandardProtocolFileProvider(root).load()
                      if item.protocol_id == "general_search.search")
        original_node = next(item for item in source.nodes
                             if item.interface_ref is not None and item.interface_ref.ref_id == _SORT_REF)
        original = bundled_trusted_script_manifest().resolve(source, original_node)
        if original is None:
            raise ValueError("Original published sort handler is unavailable")
        handler = replace(original, protocol_id=pin.protocol_id, node_id=pin.node_id,
                          interface_ref_id=pin.interface_ref_id,
                          profile="android_original_sort_published_v1",
                          effect_profile="pure_data_transform",
                          authority_class="protocol_parent_authority")
        return cls(pin, handler, source_node_id)


@dataclass(frozen=True, slots=True)
class SequenceOwnerBindings:
    skills: tuple[TrustedSkillBinding, ...] = ()
    mcps: tuple[TrustedMcpBinding, ...] = ()
    scripts: tuple[PublishedScriptBinding, ...] = ()
    authorize: Callable[[ToolExecutionContext, str], bool] | None = None

    def __post_init__(self):
        pins = [binding.spec.pin for binding in (*self.skills, *self.mcps)]
        pins.extend(binding.pin for binding in self.scripts)
        keys = [(pin.protocol_id, pin.protocol_version, pin.node_id) for pin in pins]
        if len(keys) != len(set(keys)):
            raise ValueError("Sequence owner bindings must be unique")

    def script_manifest(self):
        return TrustedScriptManifest(tuple(item.handler for item in self.scripts),
            profile="android_published_bindings_v1", effect_profile="handler_declared",
            authority_class="protocol_parent_authority")


def _result(status, code, message, *, output=None, receipt=None):
    return ProtocolNodeDispatchResult(status=status, reason_code=code, message=message,
                                     output=output, child_receipt=receipt)


def _owner_context(request, kind):
    context = request.owner_context
    if not isinstance(context, ToolExecutionContext):
        return _result(ProtocolNodeDispatchStatus.BLOCKED, kind + "_owner_context_unavailable",
                       "The node has no trusted ToolExecutionContext.")
    if (request.protocol_invocation_id is None or context.current_execution_id is None
            or re.fullmatch(r"exec_[0-9a-f]{32}", str(context.current_execution_id)) is None):
        return _result(ProtocolNodeDispatchStatus.BLOCKED, kind + "_parent_operation_binding_missing",
                       "The node has no trusted parent protocol operation.")
    return None


class BoundScriptOwnerPort:
    def __init__(self, bindings, *, manifest, invocation_journal, authorize=None):
        self.bindings = tuple(bindings)
        self.delegate = TrustedScriptOwnerPort(manifest, invocation_journal,
                                               require_parent_operation=True)
        from mobile_sequence_sandbox import MobileIsolatedScriptOwnerPort
        self.isolated_delegate = MobileIsolatedScriptOwnerPort((), invocation_journal=invocation_journal,
                                                              authorize=authorize)

    def health(self):
        return {"configured_bindings": len(self.bindings), "isolated_owner": self.isolated_delegate.health()}

    def dispatch(self, request):
        invalid = _owner_context(request, "script")
        if invalid is not None:
            return invalid
        binding = next((item for item in self.bindings if item.pin.matches(request)), None)
        if binding is None:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, "script_binding_not_published",
                           "The SCRIPT node is not bound to an Android published version.")
        from mobile_sequence_sandbox import PublishedIsolatedScriptBinding
        if type(binding) is PublishedIsolatedScriptBinding:
            self.isolated_delegate.bindings = tuple(item for item in self.bindings
                                                    if type(item) is PublishedIsolatedScriptBinding)
            return self.isolated_delegate.dispatch(request)
        if binding.context_source_node_id is not None:
            source = request.context.get(binding.context_source_node_id)
            receipts = request.context.get("_protocol_node_receipts", [])
            admitted = any(isinstance(receipt, dict)
                and receipt.get("protocol_node_id") == binding.context_source_node_id
                and receipt.get("status") == "succeeded" for receipt in receipts)
            if not admitted or not isinstance(source, dict):
                return _result(ProtocolNodeDispatchStatus.BLOCKED, "script_source_child_unavailable",
                               "The SCRIPT input has no completed bound source child.")
            results = source.get("_full_results", source.get("results", source.get("top_5")))
            query = source.get("query")
            if (not isinstance(query, str) or not isinstance(results, list)
                    or len(results) > 10 or any(not isinstance(item, dict)
                    or any(not isinstance(item.get(key, ""), str)
                           for key in ("title", "body", "href")) for item in results)):
                return _result(ProtocolNodeDispatchStatus.BLOCKED, "script_source_child_invalid",
                               "The SCRIPT source child violates the original sorter input contract.")
            safe_results = [{key: item.get(key, "") for key in ("title", "body", "href")}
                            for item in results]
            request = replace(request, context=json.loads(_json({
                "query": query, "_full_results": safe_results})))
        return self.delegate.dispatch(request)


class _OwnedNodePort:
    kind = ""

    def __init__(self, bindings, *, invocation_journal, authorize=None):
        self.bindings = tuple(bindings)
        self.journal = invocation_journal
        self.authorize = authorize
        self._lease_lock = threading.RLock()
        self._lease_changed = threading.Condition(self._lease_lock)
        self._active_services = set()
        self._accepting = True

    def close_admission(self):
        with self._lease_lock:
            self._accepting = False

    def open_admission(self):
        with self._lease_lock:
            if self._active_services:
                raise RuntimeError("sequence physical owner has not drained")
            self._accepting = True

    def wait_for_idle(self, timeout_seconds):
        with self._lease_changed:
            return self._lease_changed.wait_for(lambda: not self._active_services, timeout_seconds)

    def health(self):
        with self._lease_lock:
            return {"kind": self.kind, "configured_bindings": len(self.bindings),
                    "active_owner_leases": len(self._active_services)}

    def dispatch(self, request):
        invalid = _owner_context(request, self.kind)
        if invalid is not None:
            return invalid
        binding = next((item for item in self.bindings if item.spec.pin.matches(request)), None)
        if binding is None:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_binding_not_configured",
                           "The node has no exact trusted owner binding.")
        if binding.service is None:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_service_unavailable",
                           "The configured node owner service is unavailable.")
        if self.authorize is None:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_authorizer_unavailable",
                           "The configured node has no live owner authorizer.")
        try:
            arguments = binding.spec.arguments(request.context)
        except Exception:
            return _result(ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_arguments_invalid",
                           "The node arguments do not satisfy its frozen schema and bindings.")
        # A timed-out waiter does not release the still-running physical owner.
        lease_key = id(binding.service)
        with self._lease_lock:
            if not self._accepting:
                return _result(ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_owner_stopping",
                               "The physical owner is closing admission.")
            if lease_key in self._active_services:
                return _result(ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_owner_busy",
                               "The physical owner is still executing a prior operation.")
            self._active_services.add(lease_key)

        def release_lease():
            with self._lease_changed:
                self._active_services.discard(lease_key)
                self._lease_changed.notify_all()

        return self._run(binding, arguments, request, release_lease)

    def _run(self, binding, arguments, request, release_lease):
        spec = binding.spec
        context = request.owner_context
        invocation = request.protocol_invocation_id
        operation_id = "seqop_" + sequence_canonical_hash({
            "invocation": invocation, "node": request.node.node_id,
            "attempt": request.node_attempt, "binding": spec.binding_hash,
        })[:32]
        receipt = {
            "receipt_type": "sequence_" + self.kind + "_operation",
            "operation_id": operation_id,
            "parent_operation_id": str(context.current_execution_id),
            "protocol_invocation_id": invocation, "protocol_id": request.protocol.protocol_id,
            "protocol_version": request.protocol.version, "protocol_node_id": request.node.node_id,
            "node_attempt": request.node_attempt, "binding_hash": spec.binding_hash,
            "owner_id": spec.owner_id, "input_hash": sequence_canonical_hash(arguments),
            **self._target_receipt(binding),
        }

        def cancelled():
            try:
                return context.is_cancelled() or (request.cancellation_check is not None
                                                 and request.cancellation_check())
            except Exception:
                return True

        if cancelled():
            release_lease()
            return _result(ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_cancelled_before_start",
                           "The node was cancelled before owner execution.",
                           receipt={**receipt, "status": "cancelled_before_start"})
        try:
            self.journal.record_node(invocation, node_id=request.node.node_id,
                                     status="child_started", receipt={**receipt, "status": "started"})
        except Exception:
            release_lease()
            return _result(ProtocolNodeDispatchStatus.FAILED, self.kind + "_admission_not_recorded",
                           "The owner admission could not be durably recorded.",
                           receipt={**receipt, "status": "not_started"})
        box = {}
        completed = threading.Event()

        def invoke():
            try:
                if cancelled():
                    box["blocked"] = "cancelled_before_effect"
                elif self.authorize(context, spec.permission_scope) is not True:
                    box["blocked"] = "permission_denied"
                elif context.begin_effect() is not None:
                    box["blocked"] = "parent_effect_gate_rejected"
                elif cancelled():
                    box["blocked"] = "cancelled_before_effect"
                else:
                    box["effect_started"] = True
                    box["output"] = self._execute(binding, arguments, request, operation_id, cancelled)
            except BaseException as exc:
                box["error"] = type(exc).__name__
                if isinstance(exc, SequenceOwnerExecutionError):
                    box["definitive_error"] = exc
            finally:
                release_lease()
                completed.set()

        try:
            threading.Thread(target=invoke, name="android-sequence-" + self.kind, daemon=True).start()
        except Exception:
            release_lease()
            return _result(ProtocolNodeDispatchStatus.FAILED, self.kind + "_worker_not_started",
                           "The owner worker could not be started.",
                           receipt={**receipt, "status": "not_started"})
        deadline = time.monotonic() + spec.timeout_seconds
        abandon = None
        while not completed.wait(min(0.05, spec.timeout_seconds)):
            if cancelled():
                abandon = "cancel"
                break
            if time.monotonic() >= deadline:
                abandon = "timeout"
                break
        if abandon is not None:
            unknown = {**receipt, "status": "effect_unknown", "abandon_reason": abandon}

            def reconcile():
                completed.wait()
                _, _, final_receipt, _ = self._settle(binding, box, receipt, context, cancelled)
                final_receipt["status"] = "late_" + final_receipt["status"]
                try:
                    self.journal.record_node(invocation, node_id=request.node.node_id,
                        status="child_late_reconciled", receipt=final_receipt)
                except Exception:
                    return

            threading.Thread(target=reconcile, name="android-sequence-late-" + self.kind,
                             daemon=True).start()
            return _result(ProtocolNodeDispatchStatus.UNCERTAIN,
                self.kind + "_effect_unknown_after_" + abandon,
                "The owner may still be executing; its effect is unknown.", receipt=unknown)
        status, code, final_receipt, output = self._settle(binding, box, receipt, context, cancelled)
        try:
            self.journal.record_node(invocation, node_id=request.node.node_id,
                                     status="child_" + status.value, receipt=final_receipt)
        except Exception:
            return _result(ProtocolNodeDispatchStatus.UNCERTAIN, self.kind + "_result_not_recorded",
                           "The owner result could not be durably recorded.",
                           receipt={**final_receipt, "status": "effect_unknown"})
        return _result(status, code, "The " + self.kind.upper() + " owner operation " + status.value + ".",
                       output=output, receipt=final_receipt)

    def _settle(self, binding, box, receipt, context, cancelled):
        if "definitive_error" in box:
            error = box["definitive_error"]
            return (ProtocolNodeDispatchStatus(error.status), error.code,
                {**receipt, "status": error.status, "owner_receipt": error.receipt}, None)
        if "blocked" in box:
            return (ProtocolNodeDispatchStatus.BLOCKED, self.kind + "_" + box["blocked"],
                    {**receipt, "status": "blocked", "reason": box["blocked"]}, None)
        if "error" in box:
            status = (ProtocolNodeDispatchStatus.UNCERTAIN if box.get("effect_started")
                      else ProtocolNodeDispatchStatus.BLOCKED)
            return status, self.kind + "_owner_execution_error", {
                **receipt, "status": "effect_unknown" if box.get("effect_started") else "blocked",
                "error_type": box["error"],
            }, None
        try:
            output = self._output(binding, box.get("output"))
            output = json.loads(_json(output, limit=binding.spec.max_result_bytes))
        except Exception:
            return ProtocolNodeDispatchStatus.FAILED, self.kind + "_result_invalid", {
                **receipt, "status": "invalid_result"}, None
        try:
            revoked = (cancelled() or self.authorize(context, binding.spec.permission_scope) is not True
                       or context.begin_effect() is not None)
        except Exception:
            revoked = True
        if revoked:
            return ProtocolNodeDispatchStatus.UNCERTAIN, self.kind + "_authority_changed_after_effect", {
                **receipt, "status": "effect_unknown", "reason": "authority_changed_after_effect"}, None
        if self.kind == "mcp" and output.get("mcp_is_error") is True:
            return ProtocolNodeDispatchStatus.FAILED, "mcp_tool_execution_error", {
                **receipt, "status": "failed", "result_hash": sequence_canonical_hash(output)}, output
        return ProtocolNodeDispatchStatus.COMPLETED, self.kind + "_operation_completed", {
            **receipt, "status": "succeeded", "result_hash": sequence_canonical_hash(output)}, output


class MobileSkillOwnerPort(_OwnedNodePort):
    kind = "skill"

    def _target_receipt(self, binding):
        return {"skill_ref_id": binding.spec.pin.interface_ref_id,
                "skill_version": binding.spec.card().version,
                "skill_definition_hash": binding.definition.definition_hash,
                "instructions_sha256": binding.definition.source_sha256}

    def _execute(self, binding, arguments, request, operation_id, cancelled):
        return binding.service.execute(binding.definition, arguments,
            owner_context=request.owner_context, operation_id=operation_id,
            cancellation_check=cancelled)

    def _output(self, binding, output):
        if not isinstance(output, dict) or any(key.startswith("_") for key in output):
            raise ValueError("Skill result must be public structured output")
        Draft202012Validator(_schema(binding.spec.card().output_schema)).validate(output)
        return output


class MobileMcpOwnerPort(_OwnedNodePort):
    kind = "mcp"

    def _target_receipt(self, binding):
        return {"server_id": binding.server_id, "mcp_tool_name": binding.tool_name,
                "interface_ref_id": binding.spec.pin.interface_ref_id}

    def _execute(self, binding, arguments, request, operation_id, cancelled):
        return binding.service.call_tool(binding.server_id, binding.tool_name, arguments,
            operation_id=operation_id, timeout_seconds=binding.spec.timeout_seconds,
            cancellation_check=cancelled)

    def _output(self, binding, output):
        return mcp_public_output(binding, output)


def mcp_public_output(binding, output):
    """The original node projection, also used by registered Beichen tool aliases."""
    if not isinstance(output, Mapping):
        raise ValueError("MCP service must return CallToolResult")
    raw = json.loads(_json(dict(output), limit=binding.spec.max_result_bytes))
    if set(raw) - {"content", "structuredContent", "isError", "_meta"}:
        raise ValueError("MCP CallToolResult has unknown fields")
    if type(raw.get("isError", False)) is not bool or not isinstance(raw.get("content"), list):
        raise ValueError("MCP CallToolResult is invalid")
    # Content is opaque data: no resource/link is fetched, no media is executed,
    # and MCP metadata never supplies owner authority.
    from mcp.types import CallToolResult
    CallToolResult.model_validate(raw, strict=True)
    structured = raw.get("structuredContent")
    metadata = {"mcp_meta": raw["_meta"]} if "_meta" in raw else {}
    if raw.get("isError", False):
        return {"mcp_is_error": True, "mcp_content": raw["content"], **metadata}
    if structured is None:
        structured = {}
    if not isinstance(structured, dict):
        raise ValueError("MCP structuredContent must be an object when present")
    Draft202012Validator(_schema(binding.spec.card().output_schema)).validate(structured)
    projected = {key: structured[key] for key in binding.output_keys}
    projected.update(mcp_is_error=False, mcp_content=raw["content"], mcp_structured=structured, **metadata)
    return projected
