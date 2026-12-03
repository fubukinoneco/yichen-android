"""Resolve retired tool names only inside an immutable, restored graph."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
import json

from core.beichen_hub.application import _sequence_tool_arguments
from core.beichen_hub.capabilities.builtins import _protocol_snapshot_model_dump
from core.beichen_hub.contracts import ProtocolNodeType
from core.beichen_hub.sequence_protocol import ProtocolNodeDispatcher
from core.beichen_hub.sequence_protocol.dispatcher import ProtocolNodeDispatchResult, ProtocolNodeDispatchStatus
from mobile_sequence_authoring import READ_OPERATIONS, WRITE_OPERATIONS
from mobile_sequence_disclosure import _key
from mobile_skill_contract import (AUTHORING_PREFIX, DESCRIBE_ID, HISTORICAL_TOOL_IDS,
    LIST_ID, protocol_id_for_skill, public_graph, skill_id_for_protocol)


_ALIASES = {**HISTORICAL_TOOL_IDS, **{
    "beichen.sequence.authoring." + operation: AUTHORING_PREFIX + operation
    for operation in READ_OPERATIONS | WRITE_OPERATIONS | {"put_mcp"}}}
_LIFECYCLE_TARGETS = {AUTHORING_PREFIX + name for name in ("lifecycle", "set_enabled", "remove", "inspect_candidate")}
_GENERIC_DESCRIBE = "beichen.describe_capability"
_OLD_TARGET_KIND = "ability_protocol"


def _old_llm_name(identifier):
    if identifier.startswith("beichen.sequence.authoring."):
        return "sequence_authoring_" + identifier.rsplit(".", 1)[-1]
    if identifier.startswith("beichen.sequence.material."):
        return "sequence_materials_" + identifier.rsplit(".", 1)[-1]
    return identifier.replace(".", "_")


def _original_fields(value):
    fields = {"skill_id": "protocol_id", "skill_name": "protocol_name", "skill_version": "protocol_version"}
    return {fields.get(key, key): protocol_id_for_skill(item) if key == "skill_id" else item
        for key, item in value.items()}


class _ArchivedSkillDispatcher(ProtocolNodeDispatcher):
    def __init__(self, app, ports):
        super().__init__(ports)
        self.app = app

    def with_owner_port(self, node_type, port):
        return _ArchivedSkillDispatcher(self.app, {**self._owner_ports, node_type: port})

    def dispatch(self, request):
        reference = request.node.interface_ref
        if reference is None or request.node.node_type != ProtocolNodeType.TOOL:
            return super().dispatch(request)
        old_bindings = request.node.metadata.get("tool_argument_bindings", {})
        generic = reference.ref_id == _GENERIC_DESCRIBE and isinstance(old_bindings, dict) and "target_kind" in old_bindings
        target = _ALIASES.get(reference.ref_id, _GENERIC_DESCRIBE if generic else None)
        if target is None:
            return super().dispatch(request)
        store = self.app.sequence_activation_owner.store
        with store.lock:
            archived = store.protocols.get(_key(request.protocol)) == request.protocol and request.node in request.protocol.nodes
        if not archived:
            return super().dispatch(request)
        # Both the physical call and its audit use the canonical capability and
        # real Executor. Only the old graph's projected argument/result names
        # are adapted; it cannot use a tool missing from its actual catalog.
        metadata = dict(request.node.metadata)
        try:
            if generic:
                arguments = _sequence_tool_arguments(request)
                if arguments.get("target_kind") != _OLD_TARGET_KIND or not isinstance(arguments.get("name"), str):
                    return super().dispatch(request)
                arguments.update(target_kind="skill", name=skill_id_for_protocol(arguments["name"]))
                metadata["tool_argument_bindings"] = {key: {"literal": value} for key, value in arguments.items()}
            elif isinstance(old_bindings, dict) and "protocol_id" in old_bindings:
                arguments = public_graph(_sequence_tool_arguments(request))
                metadata["tool_argument_bindings"] = {key: {"literal": value} for key, value in arguments.items()}
            elif target == AUTHORING_PREFIX + "save_candidate":
                arguments = _sequence_tool_arguments(request)
                if isinstance(arguments.get("definition"), dict):
                    arguments["definition"] = public_graph(arguments["definition"])
                    metadata["tool_argument_bindings"] = {key: {"literal": value} for key, value in arguments.items()}
        except ValueError:
            return ProtocolNodeDispatchResult(status=ProtocolNodeDispatchStatus.FAILED,
                reason_code="tool_owner_port_failed", message="The tool protocol owner port failed.")
        node = request.node.model_copy(update={"interface_ref": reference.model_copy(update={"ref_id": target}),
            "metadata": metadata})
        result = super().dispatch(replace(request, node=node))
        if result.status != ProtocolNodeDispatchStatus.COMPLETED or not isinstance(result.output, dict):
            return result
        if target == LIST_ID and isinstance(result.output.get("skills"), list):
            include_on_request = bool(_sequence_tool_arguments(request).get("include_on_request", False))
            output = _protocol_snapshot_model_dump(self.app.sequence_protocols.snapshot(include_on_request=include_on_request))
        elif target == DESCRIBE_ID and isinstance(result.output.get("definition"), dict):
            output = _original_fields(result.output["definition"])
        elif generic and isinstance(result.output.get("definition"), dict) and isinstance(result.output.get("skill_pin"), dict):
            output = {key: item for key, item in result.output.items() if key not in {"skill_id", "skill_pin", "source", "package"}}
            output.update(target_kind=_OLD_TARGET_KIND, target_id=protocol_id_for_skill(output["target_id"]),
                definition=_original_fields(output["definition"]), protocol_pin=_original_fields(result.output["skill_pin"]))
        else:
            output = _original_fields(result.output) if "skill_id" in result.output and target != AUTHORING_PREFIX + "put_skill" else result.output.copy()
            if target in _LIFECYCLE_TARGETS:
                for key in ("definition", "current", "previous"):
                    if isinstance(output.get(key), dict):
                        output[key] = _original_fields(output[key])
                if "items" in output:
                    output["items"] = [_original_fields(item) for item in output["items"]]
                if "skill_generation" in output:
                    output["protocol_generation"] = output.pop("skill_generation")
        return replace(result, output=output)


def install_archived_skill_dispatcher(app):
    runtime = app.sequence_runtime
    runtime.install_node_dispatcher(_ArchivedSkillDispatcher(app, runtime.node_dispatcher._owner_ports))


def bind_archived_tool_validation(activation):
    registry = activation.host.app.capability_registry
    # The old verifier builds a static interface catalog via registry.snapshot.
    # Its temporary alias cards never enter provider_capability_ids.
    restore_refs = ContextVar("android_archived_skill_validation", default=frozenset())
    original_snapshot = registry.snapshot

    def snapshot(*args, **kwargs):
        catalog = original_snapshot(*args, **kwargs)
        refs = restore_refs.get()
        if not refs:
            return catalog
        actual = {item.capability_id: item for item in catalog.capabilities}
        aliases = tuple(actual[new].model_copy(update={"capability_id": old, "llm_name": _old_llm_name(old)})
            for old, new in _ALIASES.items() if old in refs and old not in actual and new in actual)
        return catalog.model_copy(update={"capabilities": (*catalog.capabilities, *aliases)})

    @contextmanager
    def restore_projection(references):
        token = restore_refs.set(frozenset(references) & _ALIASES.keys())
        try:
            yield
        finally:
            restore_refs.reset(token)

    original_material, original_bindings = activation._restored_material, activation._bindings

    def material(row):
        graph = json.loads(row["frozen_json"])["definition"]
        references = [node["interface_ref"]["ref_id"] for node in graph.get("nodes", ())
            if node.get("node_type") == ProtocolNodeType.TOOL and isinstance(node.get("interface_ref"), dict)]
        with restore_projection(references):
            return original_material(row)

    def bindings(protocol, frozen, *, restoring=False):
        if restoring:
            with restore_projection(node.interface_ref.ref_id for node in protocol.nodes
                    if node.node_type == ProtocolNodeType.TOOL and node.interface_ref is not None):
                return original_bindings(protocol, frozen, restoring=True)
        return original_bindings(protocol, frozen)

    registry.snapshot, activation._restored_material, activation._bindings = snapshot, material, bindings
