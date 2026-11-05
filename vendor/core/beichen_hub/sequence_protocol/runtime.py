from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..contracts import (
    AbilityProtocol,
    AttachmentReference,
    ProtocolBinding,
    ProtocolNode,
    ProtocolNodeType,
    ProtocolRuntimeResult,
    ProtocolRuntimeStatus,
    ProtocolRuntimeStep,
    ProtocolRuntimeStepOutcome,
    new_invocation_id,
    sequence_canonical_hash,
)
from ..errors import (
    HUB_CAPABILITY_EXECUTION_UNCERTAIN,
    HUB_SEQUENCE_PROTOCOL_RUNTIME_INVALID,
    HUB_SEQUENCE_PROTOCOL_RUNTIME_NOT_RUNNING,
    HubRuntimeError,
)
from .guard import ProtocolRuntimeGuard
from .dispatcher import (
    DISPATCHED_NODE_TYPES,
    PublishedPolicyCompatibilityPort,
    ProtocolNodeDispatcher,
    ProtocolNodeDispatchRequest,
    ProtocolNodeDispatchStatus,
)
from .registry import AbilityProtocolRegistry
from .invocation_journal import (
    InMemoryProtocolInvocationJournal,
    ProtocolInvocationJournal,
    ProtocolInvocationPin,
)
from .script_manifest import (
    TrustedScriptManifest,
    bundled_trusted_script_manifest,
)
from .script_gateway import TrustedScriptOwnerPort


class ProtocolRuntime:
    component_name = "sequence_protocol_runtime"

    def __init__(
        self,
        *,
        registry: AbilityProtocolRegistry,
        guard: ProtocolRuntimeGuard | None = None,
        artifact_root: str | Path | None = None,
        node_dispatcher: ProtocolNodeDispatcher | None = None,
        trusted_script_manifest: TrustedScriptManifest | None = None,
        invocation_journal: ProtocolInvocationJournal | None = None,
        require_script_parent_operation: bool = False,
    ) -> None:
        self.registry = registry
        self.guard = guard or ProtocolRuntimeGuard()
        self.artifact_root = (
            Path(artifact_root).resolve() if artifact_root is not None else None
        )
        self.trusted_script_manifest = (
            trusted_script_manifest or bundled_trusted_script_manifest()
        )
        self.invocation_journal = (
            invocation_journal or InMemoryProtocolInvocationJournal()
        )
        script_owner_port = TrustedScriptOwnerPort(
            manifest=self.trusted_script_manifest,
            invocation_journal=self.invocation_journal,
            require_parent_operation=require_script_parent_operation,
        )
        if node_dispatcher is None:
            from .standard_provider import StandardProtocolFileProvider

            bundled_protocols = StandardProtocolFileProvider(
                Path(__file__).resolve().parent
            ).load()
            node_dispatcher = ProtocolNodeDispatcher(
                {
                    ProtocolNodeType.POLICY: (
                        PublishedPolicyCompatibilityPort.from_protocols(
                            bundled_protocols
                        )
                    ),
                    ProtocolNodeType.SCRIPT: script_owner_port,
                }
            )
        else:
            node_dispatcher = node_dispatcher.with_owner_port(
                ProtocolNodeType.SCRIPT,
                script_owner_port,
            )
        self.node_dispatcher = node_dispatcher
        self._lock = threading.RLock()
        self._started = False
        self._run_count = 0
        self._last_error: str | None = None

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self.invocation_journal.start()
            self._started = True

    def stop(self) -> None:
        with self._lock:
            self._started = False

    def install_node_dispatcher(self, dispatcher: ProtocolNodeDispatcher) -> None:
        """Install the composition-owned dispatcher before runtime start."""
        with self._lock:
            if self._started:
                raise RuntimeError("cannot replace the protocol dispatcher while running")
            self.node_dispatcher = dispatcher

    def install_node_owner_port(
        self,
        node_type: ProtocolNodeType,
        port: Any,
    ) -> None:
        """Add one owner port while preserving installed compatibility ports."""
        self.install_node_dispatcher(
            self.node_dispatcher.with_owner_port(node_type, port)
        )

    def health(self) -> Mapping[str, Any]:
        with self._lock:
            return {
                "status": (
                    "healthy"
                    if self._started and self._last_error is None
                    else "degraded"
                    if self._started
                    else "stopped"
                ),
                "run_count": self._run_count,
                "last_error": self._last_error,
                "trusted_scripts": self.trusted_script_manifest.summary(),
                "invocation_journal": self.invocation_journal.health(),
            }

    def run(
        self,
        protocol_id: str,
        initial_context: dict[str, Any] | None = None,
        *,
        cancellation_check: Callable[[], bool] | None = None,
        owner_context: Any = None,
        caller_binding: Mapping[str, Any] | None = None,
        protocol_invocation_id: str | None = None,
    ) -> ProtocolRuntimeResult:
        self._require_started()
        invocation_id = protocol_invocation_id or new_invocation_id()
        protocol: AbilityProtocol | None = None
        journaled = False
        try:
            protocol = self.registry.get(protocol_id)
            binding = dict(caller_binding or _caller_binding(owner_context))
            manifest_hash = _manifest_hash(self.trusted_script_manifest)
            parent_operation_id = getattr(
                owner_context,
                "current_execution_id",
                None,
            )
            self.invocation_journal.begin(
                ProtocolInvocationPin(
                    invocation_id=invocation_id,
                    protocol_id=protocol.protocol_id,
                    protocol_version=protocol.version,
                    caller_binding=binding,
                    registry_generation=self.registry.generation,
                    input_hash=sequence_canonical_hash(initial_context or {}),
                    script_manifest_hash=manifest_hash,
                    parent_operation_id=(
                        str(parent_operation_id)
                        if parent_operation_id is not None
                        else None
                    ),
                )
            )
            journaled = True
            result = self._run_protocol(
                protocol,
                initial_context=initial_context,
                cancellation_check=cancellation_check,
                owner_context=owner_context,
                protocol_invocation_id=invocation_id,
            )
        except Exception as exc:
            if journaled:
                self.invocation_journal.finish(
                    invocation_id,
                    status="recovery_blocked",
                )
            with self._lock:
                self._last_error = (
                    exc.code if isinstance(exc, HubRuntimeError) else type(exc).__name__
                )
            raise
        node_receipts = [
            dict(step.child_receipt)
            for step in result.steps
            if step.child_receipt is not None
        ]
        result_output_hash = sequence_canonical_hash(result.model_dump(mode="json"))
        try:
            self.invocation_journal.finish(
                invocation_id,
                status=result.status.value,
                output_hash=result_output_hash,
            )
        except Exception as exc:
            try:
                self.invocation_journal.finish(
                    invocation_id,
                    status="recovery_blocked",
                )
            except Exception:
                pass
            with self._lock:
                self._last_error = HUB_CAPABILITY_EXECUTION_UNCERTAIN
            raise HubRuntimeError(
                HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                "The protocol completed work but its durable result pin failed.",
                details={
                    "protocol_id": protocol.protocol_id,
                    "protocol_invocation_id": invocation_id,
                },
            ) from exc
        result = result.model_copy(
            update={
                "invocation_id": invocation_id,
                "protocol_version": protocol.version,
                "caller_binding": binding,
                "node_receipts": node_receipts,
                "recovery_status": (
                    "durable_recovery_blocked_on_restart"
                    if self.invocation_journal.health().get("kind") == "sqlite"
                    else "volatile_no_crash_resume"
                ),
            }
        )
        with self._lock:
            self._run_count += 1
            self._last_error = None
        return result

    def run_compatibility_adapter(
        self,
        protocol_id: str,
        initial_context: dict[str, Any] | None = None,
        *,
        cancellation_check: Callable[[], bool] | None = None,
    ) -> ProtocolRuntimeResult:
        """Retired direct-run adapter retained only for explicit failure."""
        del protocol_id, initial_context, cancellation_check
        raise HubRuntimeError(
            HUB_SEQUENCE_PROTOCOL_RUNTIME_INVALID,
            "Direct Sequence execution is retired; use the governed capability path.",
        )

    def _run_protocol(
        self,
        protocol: AbilityProtocol,
        initial_context: dict[str, Any] | None = None,
        cancellation_check: Callable[[], bool] | None = None,
        owner_context: Any = None,
        protocol_invocation_id: str | None = None,
    ) -> ProtocolRuntimeResult:
        nodes = {node.node_id: node for node in protocol.nodes}
        bindings = _outgoing_bindings(protocol)
        current_id = protocol.entry_node
        state = self.guard.initial_state()
        steps: list[ProtocolRuntimeStep] = []
        node_attempts: dict[str, int] = {}
        # 累积上下文，把前面步骤的输出都放进去
        context: dict[str, Any] = {
            key: value
            for key, value in dict(initial_context or {}).items()
            if not key.startswith("_runtime_")
            and not key.startswith("_protocol_")
            and key != "_response_attachments"
        }
        if self.artifact_root is not None:
            self.artifact_root.mkdir(parents=True, exist_ok=True)
            context["_runtime_artifact_dir"] = str(self.artifact_root)
        response_attachments: list[AttachmentReference] = []
        # 单独记一个 previous_output 用于 CONDITION 节点判断
        previous_output: dict[str, Any] | None = None

        while True:
            node = nodes.get(current_id)
            if node is None:
                raise HubRuntimeError(
                    HUB_SEQUENCE_PROTOCOL_RUNTIME_INVALID,
                    "The protocol runtime reached an unknown node.",
                )

            decision = self.guard.record_node_step(
                state,
                node_id=current_id,
            )
            state = decision.state
            if not decision.allowed:
                self._append_journaled_step(
                    steps,
                    protocol_invocation_id,
                    _step(
                        index=len(steps),
                        node=node,
                        outcome=ProtocolRuntimeStepOutcome.GUARD_REJECTED,
                        reason_code=decision.reason_code,
                        message=decision.message,
                    ),
                )
                return ProtocolRuntimeResult(
                    protocol_id=protocol.protocol_id,
                    protocol_name=protocol.protocol_name,
                    status=ProtocolRuntimeStatus.FAILED,
                    reason_code=decision.reason_code,
                    message=decision.message,
                    steps=steps,
                    guard_state=state,
                )

            node_attempt = node_attempts.get(node.node_id, 0) + 1
            node_attempts[node.node_id] = node_attempt
            self._record_node_event(
                protocol_invocation_id,
                node_id=node.node_id,
                status="admitted",
                receipt={"node_attempt": node_attempt},
            )

            if node.node_type in DISPATCHED_NODE_TYPES:
                dispatched = self.node_dispatcher.dispatch(
                    ProtocolNodeDispatchRequest(
                        protocol=protocol,
                        node=node,
                        context=context,
                        protocol_invocation_id=protocol_invocation_id,
                        node_attempt=node_attempt,
                        owner_context=owner_context,
                        cancellation_check=cancellation_check,
                    )
                )
                if dispatched.status != ProtocolNodeDispatchStatus.COMPLETED:
                    step_message = dispatched.message
                    if dispatched.child_receipt is not None:
                        step_message = json.dumps(
                            {
                                "message": dispatched.message,
                                "_node_receipt": dict(dispatched.child_receipt),
                            },
                            ensure_ascii=False,
                            default=str,
                        )
                    self._append_journaled_step(
                        steps,
                        protocol_invocation_id,
                        _step(
                            index=len(steps),
                            node=node,
                            outcome=_dispatch_step_outcome(dispatched.status),
                            reason_code=dispatched.reason_code,
                            message=step_message,
                            child_receipt=(
                                dict(dispatched.child_receipt)
                                if dispatched.child_receipt is not None
                                else None
                            ),
                        ),
                    )
                    return ProtocolRuntimeResult(
                        protocol_id=protocol.protocol_id,
                        protocol_name=protocol.protocol_name,
                        status=(
                            ProtocolRuntimeStatus.UNCERTAIN
                            if dispatched.status
                            == ProtocolNodeDispatchStatus.UNCERTAIN
                            else (
                                ProtocolRuntimeStatus.BLOCKED
                                if dispatched.status
                                == ProtocolNodeDispatchStatus.BLOCKED
                                else ProtocolRuntimeStatus.FAILED
                            )
                        ),
                        reason_code=dispatched.reason_code,
                        message=dispatched.message,
                        steps=steps,
                        guard_state=state,
                        blocked_node_id=(
                            node.node_id
                            if dispatched.status
                            in {
                                ProtocolNodeDispatchStatus.BLOCKED,
                                ProtocolNodeDispatchStatus.UNCERTAIN,
                            }
                            else None
                        ),
                    )
                full_result_data = dispatched.output
                if not isinstance(full_result_data, dict):
                    full_result_data = {"result": full_result_data}
                safe_result_data = {
                    key: value
                    for key, value in full_result_data.items()
                    if not key.startswith("_")
                }
                safe_result_data["_node_receipt"] = dict(
                    dispatched.child_receipt or {}
                )
                self._append_journaled_step(
                    steps,
                    protocol_invocation_id,
                    _step(
                        index=len(steps),
                        node=node,
                        outcome=ProtocolRuntimeStepOutcome.COMPLETED,
                        reason_code=dispatched.reason_code,
                        message=json.dumps(
                            safe_result_data,
                            ensure_ascii=False,
                            default=str,
                        ),
                        child_receipt=dict(dispatched.child_receipt or {}),
                    ),
                )
                previous_output = safe_result_data
                context.update(
                    {
                        key: value
                        for key, value in full_result_data.items()
                        if not key.startswith("_runtime_")
                        and not key.startswith("_protocol_")
                    }
                )
                context[node.node_id] = full_result_data
                context.setdefault("_protocol_node_receipts", []).append(
                    dict(dispatched.child_receipt or {})
                )
                response_attachments = _merge_response_attachments(
                    response_attachments,
                    full_result_data.get("_response_attachments"),
                )

            outgoing = bindings.get(node.node_id, ())
            if node.node_type == ProtocolNodeType.OUTPUT or not outgoing:
                self._append_journaled_step(
                    steps,
                    protocol_invocation_id,
                    _step(
                        index=len(steps),
                        node=node,
                        outcome=ProtocolRuntimeStepOutcome.COMPLETED,
                        reason_code="protocol_completed",
                        message="The protocol runtime reached a terminal node.",
                    ),
                )
                return ProtocolRuntimeResult(
                    protocol_id=protocol.protocol_id,
                    protocol_name=protocol.protocol_name,
                    status=ProtocolRuntimeStatus.COMPLETED,
                    reason_code="protocol_completed",
                    message="The protocol runtime reached a terminal node.",
                    steps=steps,
                    guard_state=state,
                    completed_node_id=node.node_id,
                    response_attachments=response_attachments,
                )

            selected = _select_next_binding(node, outgoing, previous_output)
            if selected is None:
                message = (
                    "The protocol runtime could not choose a branch without "
                    "a single binding or explicit default binding."
                )
                self._append_journaled_step(
                    steps,
                    protocol_invocation_id,
                    _step(
                        index=len(steps),
                        node=node,
                        outcome=ProtocolRuntimeStepOutcome.BLOCKED,
                        reason_code="branch_unresolved",
                        message=message,
                        next_node_ids=[binding.to_node for binding in outgoing],
                    ),
                )
                return ProtocolRuntimeResult(
                    protocol_id=protocol.protocol_id,
                    protocol_name=protocol.protocol_name,
                    status=ProtocolRuntimeStatus.BLOCKED,
                    reason_code="branch_unresolved",
                    message=message,
                    steps=steps,
                    guard_state=state,
                    blocked_node_id=node.node_id,
                )

            self._append_journaled_step(
                steps,
                protocol_invocation_id,
                _step(
                    index=len(steps),
                    node=node,
                    outcome=ProtocolRuntimeStepOutcome.VISITED,
                    reason_code="node_planned",
                    message="The protocol runtime selected the next node.",
                    next_node_ids=[selected.to_node],
                ),
            )
            current_id = selected.to_node

    def _record_node_event(
        self,
        protocol_invocation_id: str | None,
        *,
        node_id: str,
        status: str,
        receipt: Mapping[str, Any] | None,
    ) -> None:
        if protocol_invocation_id is None:
            raise HubRuntimeError(
                HUB_SEQUENCE_PROTOCOL_RUNTIME_INVALID,
                "The protocol invocation identity is missing.",
            )
        try:
            self.invocation_journal.record_node(
                protocol_invocation_id,
                node_id=node_id,
                status=status,
                receipt=receipt,
            )
        except Exception as exc:
            raise HubRuntimeError(
                HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                "A protocol node state could not be durably recorded.",
                details={
                    "protocol_invocation_id": protocol_invocation_id,
                    "node_id": node_id,
                    "status": status,
                },
            ) from exc

    def _append_journaled_step(
        self,
        steps: list[ProtocolRuntimeStep],
        protocol_invocation_id: str | None,
        step: ProtocolRuntimeStep,
    ) -> None:
        steps.append(step)
        self._record_node_event(
            protocol_invocation_id,
            node_id=step.node_id,
            status=step.outcome.value,
            receipt=step.child_receipt,
        )

    def _require_started(self) -> None:
        with self._lock:
            if not self._started:
                raise HubRuntimeError(
                    HUB_SEQUENCE_PROTOCOL_RUNTIME_NOT_RUNNING,
                    "The sequence protocol runtime is not running.",
                )


def _outgoing_bindings(
    protocol: AbilityProtocol,
) -> dict[str, tuple[ProtocolBinding, ...]]:
    outgoing: dict[str, list[ProtocolBinding]] = {}
    for binding in protocol.bindings:
        outgoing.setdefault(binding.from_node, []).append(binding)
    return {node_id: tuple(items) for node_id, items in outgoing.items()}


def _caller_binding(owner_context: Any) -> dict[str, Any]:
    if owner_context is None:
        return {"kind": "unbound_compatibility"}
    binding: dict[str, Any] = {"kind": "tool_execution_context"}
    for name in ("run_id", "invocation_id", "event_id", "work_mode_scope_key"):
        value = getattr(owner_context, name, None)
        if value is not None:
            binding[name] = str(value)
    return binding


def _select_next_binding(
    node: ProtocolNode,
    bindings: tuple[ProtocolBinding, ...],
    previous_output: dict[str, Any] | None = None,
) -> ProtocolBinding | None:
    if len(bindings) == 1:
        return bindings[0]
    if node.node_type == ProtocolNodeType.CONDITION and previous_output is not None:
        declared_route = next(
            (
                previous_output[field]
                for field in ("route", "backend", "decision", "branch", "mode")
                if isinstance(previous_output.get(field), str)
            ),
            None,
        )
        if declared_route is not None:
            matches = [
                binding
                for binding in bindings
                if not binding.is_default and binding.label == declared_route
            ]
            if len(matches) == 1:
                return matches[0]
    defaults = [binding for binding in bindings if binding.is_default]
    if len(defaults) == 1:
        return defaults[0]
    if node.node_type == ProtocolNodeType.CONDITION:
        return None
    return None


def _dispatch_step_outcome(
    status: ProtocolNodeDispatchStatus,
) -> ProtocolRuntimeStepOutcome:
    if status == ProtocolNodeDispatchStatus.UNCERTAIN:
        return ProtocolRuntimeStepOutcome.UNCERTAIN
    if status == ProtocolNodeDispatchStatus.FAILED:
        return ProtocolRuntimeStepOutcome.FAILED
    return ProtocolRuntimeStepOutcome.BLOCKED


def _manifest_hash(manifest: TrustedScriptManifest) -> str:
    summary = manifest.summary()
    value = summary.get("manifest_hash")
    if isinstance(value, str) and len(value) == 64:
        return value
    return sequence_canonical_hash(summary)


def _merge_response_attachments(
    current: list[AttachmentReference],
    value: Any,
) -> list[AttachmentReference]:
    if value is None:
        return current
    if not isinstance(value, list):
        raise ValueError("_response_attachments must be a list")
    by_id = {item.attachment_id: item for item in current}
    for raw in value:
        attachment = AttachmentReference.model_validate(raw)
        by_id[attachment.attachment_id] = attachment
    return list(by_id.values())


def _step(
    *,
    index: int,
    node: ProtocolNode,
    outcome: ProtocolRuntimeStepOutcome,
    reason_code: str,
    message: str,
    next_node_ids: list[str] | None = None,
    child_receipt: dict[str, Any] | None = None,
) -> ProtocolRuntimeStep:
    return ProtocolRuntimeStep(
        step_index=index,
        node_id=node.node_id,
        node_type=node.node_type,
        title=node.title,
        outcome=outcome,
        reason_code=reason_code,
        message=message,
        next_node_ids=next_node_ids or [],
        interface_ref=node.interface_ref,
        child_receipt=child_receipt,
    )


def verify_packaged_script_modules(
    protocols: tuple[AbilityProtocol, ...],
) -> dict[str, int]:
    """Verify every bundled SCRIPT against its published source hash."""
    manifest = TrustedScriptManifest.from_bundled_protocols(
        protocols,
        package_root=Path(__file__).resolve().parent,
    )
    script_nodes = 0
    imported_modules: set[str] = set()
    for protocol in protocols:
        for node in protocol.nodes:
            if node.node_type != ProtocolNodeType.SCRIPT:
                continue
            script_nodes += 1
            handler = manifest.resolve(protocol, node)
            if handler is None:
                raise ImportError(
                    f"Packaged SCRIPT node is absent from the trusted manifest: "
                    f"{protocol.protocol_id}:{node.node_id}"
                )
            handler.load_verified()
            imported_modules.add(handler.module_name)
    return {
        "protocols": len(protocols),
        "script_nodes": script_nodes,
        "script_modules": len(imported_modules),
    }
