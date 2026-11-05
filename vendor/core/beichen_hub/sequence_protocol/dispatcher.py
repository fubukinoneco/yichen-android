from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Protocol

from ..contracts import (
    AbilityProtocol,
    ProtocolNode,
    ProtocolNodeType,
    ToolCallItem,
    ToolExecutionStatus,
)
from ..capabilities.execution_evidence import (
    ToolExecutionCallerBinding,
    ToolExecutionOriginKind,
)
from ..capabilities.provider import ToolExecutionContext


class ProtocolNodeDispatchStatus(StrEnum):
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True)
class ProtocolNodeDispatchRequest:
    protocol: AbilityProtocol
    node: ProtocolNode
    context: Mapping[str, Any]
    protocol_invocation_id: str | None = None
    node_attempt: int = 1
    owner_context: Any = None
    cancellation_check: Callable[[], bool] | None = None


@dataclass(frozen=True, slots=True)
class ProtocolNodeDispatchResult:
    status: ProtocolNodeDispatchStatus
    reason_code: str
    message: str
    output: Any = None
    child_receipt: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.reason_code.strip() or not self.message.strip():
            raise ValueError("node dispatch results require a reason and message")
        if self.status == ProtocolNodeDispatchStatus.COMPLETED:
            if self.child_receipt is None:
                raise ValueError("completed node dispatches require a child receipt")


class ProtocolNodeOwnerPort(Protocol):
    def dispatch(
        self,
        request: ProtocolNodeDispatchRequest,
    ) -> ProtocolNodeDispatchResult: ...


class PublishedPolicyCompatibilityPort:
    """No-authority adapter for declarative POLICY nodes in frozen protocols."""

    def __init__(self, allowed_nodes: frozenset[tuple[str, str, str]]) -> None:
        self._allowed_nodes = allowed_nodes

    @classmethod
    def from_protocols(
        cls,
        protocols: tuple[AbilityProtocol, ...],
    ) -> "PublishedPolicyCompatibilityPort":
        return cls(
            frozenset(
                (protocol.protocol_id, protocol.version, node.node_id)
                for protocol in protocols
                for node in protocol.nodes
                if node.node_type == ProtocolNodeType.POLICY
            )
        )

    def dispatch(
        self,
        request: ProtocolNodeDispatchRequest,
    ) -> ProtocolNodeDispatchResult:
        key = (
            request.protocol.protocol_id,
            request.protocol.version,
            request.node.node_id,
        )
        if key not in self._allowed_nodes:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code="policy_owner_port_unavailable",
                message="The POLICY node has no installed policy owner port.",
            )
        return ProtocolNodeDispatchResult(
            status=ProtocolNodeDispatchStatus.COMPLETED,
            reason_code="published_policy_compatibility_checked",
            message="The frozen protocol policy marker passed compatibility checks.",
            output={},
            child_receipt={
                "receipt_type": "published_policy_compatibility",
                "protocol_id": request.protocol.protocol_id,
                "protocol_version": request.protocol.version,
                "node_id": request.node.node_id,
                "grants_authority": False,
            },
        )


DISPATCHED_NODE_TYPES = frozenset(
    {
        ProtocolNodeType.TOOL,
        ProtocolNodeType.SCRIPT,
        ProtocolNodeType.MCP,
        ProtocolNodeType.SKILL,
        ProtocolNodeType.PROTOCOL,
        ProtocolNodeType.LLM_STEP,
        ProtocolNodeType.FRONTEND,
        ProtocolNodeType.MEMORY,
        ProtocolNodeType.POLICY,
    }
)


class ProtocolNodeDispatcher:
    """Narrow owner-port seam in front of the existing sequence runtime.

    The dispatcher does not discover services and it never falls back to an
    implementation selected by protocol input. A node type is executable only
    when its owner explicitly installs a port.
    """

    def __init__(
        self,
        owner_ports: Mapping[ProtocolNodeType, ProtocolNodeOwnerPort] | None = None,
    ) -> None:
        ports = dict(owner_ports or {})
        unsupported = set(ports) - DISPATCHED_NODE_TYPES
        if unsupported:
            names = ", ".join(sorted(item.value for item in unsupported))
            raise ValueError(f"dispatcher ports are not valid for node types: {names}")
        self._owner_ports = ports

    def dispatch(
        self,
        request: ProtocolNodeDispatchRequest,
    ) -> ProtocolNodeDispatchResult:
        node_type = request.node.node_type
        if node_type not in DISPATCHED_NODE_TYPES:
            raise ValueError(f"node type {node_type.value} is not dispatcher-owned")
        port = self._owner_ports.get(node_type)
        if port is None:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code=f"{node_type.value}_owner_port_unavailable",
                message=(
                    f"The {node_type.value} protocol node has no installed owner port."
                ),
            )
        if request.cancellation_check is not None and request.cancellation_check():
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code="protocol_node_cancelled",
                message="The protocol node was cancelled before owner dispatch.",
            )
        try:
            result = port.dispatch(request)
        except Exception:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.FAILED,
                reason_code=f"{node_type.value}_owner_port_failed",
                message=f"The {node_type.value} protocol owner port failed.",
            )
        if not isinstance(result, ProtocolNodeDispatchResult):
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.FAILED,
                reason_code=f"{node_type.value}_owner_port_invalid",
                message=(
                    f"The {node_type.value} protocol owner port returned an "
                    "invalid result."
                ),
            )
        return result

    def with_owner_port(
        self,
        node_type: ProtocolNodeType,
        port: ProtocolNodeOwnerPort,
    ) -> "ProtocolNodeDispatcher":
        ports = dict(self._owner_ports)
        ports[node_type] = port
        return ProtocolNodeDispatcher(ports)


class CapabilityExecutionService(Protocol):
    def execute_ordered(
        self,
        calls: list[ToolCallItem],
        *,
        catalog: Any,
        context: Any,
        prepared_requests: Any = None,
        prepared_from_index: Any = None,
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class CapabilityExecutorNodePort:
    """TOOL owner-port adapter for the existing CapabilityExecutor.

    Trusted composition supplies the execution context and argument resolver.
    Protocol input cannot manufacture either identity or a catalog snapshot.
    """

    executor: CapabilityExecutionService
    context_factory: Callable[[ProtocolNodeDispatchRequest], Any]
    argument_resolver: Callable[
        [ProtocolNodeDispatchRequest], Mapping[str, Any]
    ] = field(default=lambda _request: {})

    def dispatch(
        self,
        request: ProtocolNodeDispatchRequest,
    ) -> ProtocolNodeDispatchResult:
        ref = request.node.interface_ref
        if ref is None:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code="tool_interface_reference_missing",
                message="The TOOL node has no registered capability reference.",
            )
        execution_context = self.context_factory(request)
        if execution_context is None:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code="tool_owner_context_unavailable",
                message="The TOOL node has no trusted owner execution context.",
            )
        if not isinstance(execution_context, ToolExecutionContext):
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code="tool_owner_context_invalid",
                message="The TOOL node owner context is not a trusted execution context.",
            )
        parent_operation_id = execution_context.current_execution_id
        if parent_operation_id is None or request.protocol_invocation_id is None:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code="tool_parent_operation_binding_missing",
                message="The TOOL node has no trusted parent protocol operation binding.",
            )
        thread = execution_context.logical_work_thread
        child_binding = ToolExecutionCallerBinding(
            origin_kind=ToolExecutionOriginKind.ABILITY_PROTOCOL,
            run_id=execution_context.run_id,
            invocation_id=execution_context.invocation_id,
            source_adapter=execution_context.source.adapter,
            source_instance_id=execution_context.source.instance_id,
            logical_thread_id=(thread.thread_id if thread is not None else None),
            logical_thread_generation=(
                thread.generation if thread is not None else None
            ),
            thread_bound=thread is not None,
            parent_operation_id=str(parent_operation_id),
            protocol_invocation_id=request.protocol_invocation_id,
            protocol_node_id=request.node.node_id,
        )
        execution_context = replace(
            execution_context,
            current_execution_id=None,
            caller_binding=child_binding,
            invocation_grants=None,
            provider_invocation_admitted_at=None,
            model_generation=None,
            model_configuration_revision=None,
            allow_legacy_model_without_invocation_grant=False,
        )
        catalog = execution_context.catalog_snapshot
        definition = next(
            (
                item
                for item in catalog.capabilities
                if item.capability_id == ref.ref_id or item.llm_name == ref.ref_id
            ),
            None,
        )
        if definition is None:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.BLOCKED,
                reason_code="tool_capability_not_disclosed",
                message="The TOOL node does not reference the supplied catalog.",
            )
        arguments = dict(self.argument_resolver(request))
        batch = self.executor.execute_ordered(
            [ToolCallItem(tool_name=definition.llm_name, arguments=arguments)],
            catalog=catalog,
            context=execution_context,
        )
        if not batch.results:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.FAILED,
                reason_code="tool_execution_result_missing",
                message="The capability executor returned no child result.",
            )
        child = batch.results[0]
        child_receipt = {
            "receipt_type": "capability_execution",
            "execution_id": child.execution_id,
            "capability_id": child.capability_id,
            "status": child.status.value,
            "catalog_generation": child.catalog_generation,
            "catalog_hash": child.catalog_hash,
            "parent_operation_id": str(parent_operation_id),
            "protocol_invocation_id": request.protocol_invocation_id,
            "protocol_node_id": request.node.node_id,
            "node_attempt": request.node_attempt,
            "target_definition_hash": getattr(definition, "definition_hash", None),
        }
        if child.status == ToolExecutionStatus.SUCCEEDED:
            return ProtocolNodeDispatchResult(
                status=ProtocolNodeDispatchStatus.COMPLETED,
                reason_code="tool_execution_completed",
                message="The capability executor completed the TOOL node.",
                output=child.output,
                child_receipt=child_receipt,
            )
        blocked_statuses = {
            ToolExecutionStatus.CONFIRMATION_REQUIRED,
            ToolExecutionStatus.CANCELLED,
        }
        uncertain_statuses = {
            ToolExecutionStatus.TIMED_OUT,
            ToolExecutionStatus.UNCERTAIN,
        }
        return ProtocolNodeDispatchResult(
            status=(
                ProtocolNodeDispatchStatus.UNCERTAIN
                if child.status in uncertain_statuses
                else (
                    ProtocolNodeDispatchStatus.BLOCKED
                    if child.status in blocked_statuses
                    else ProtocolNodeDispatchStatus.FAILED
                )
            ),
            reason_code=child.error_code or f"tool_execution_{child.status.value}",
            message=child.error_message or "The TOOL child execution did not succeed.",
            child_receipt=child_receipt,
        )
