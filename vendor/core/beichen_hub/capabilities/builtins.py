from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Protocol, cast

from ..contracts import (
    CapabilityDefinition,
    CapabilityExposureMode,
    CapabilityFailurePolicy,
    CapabilitySideEffect,
    CapabilityTargetKind,
    ProtocolRuntimeStatus,
    ScheduleId,
    WorkModeSelectionSource,
    canonical_json_hash,
    utc_now,
)
from ..errors import (
    HUB_CAPABILITY_EXECUTION_UNCERTAIN,
    HUB_CAPABILITY_UNKNOWN,
    HUB_SEQUENCE_PROTOCOL_RUNTIME_INVALID,
    HubRuntimeError,
)
from ..prompting.persona_store import PersonaStateStore
from .provider import (
    CapabilityHandlerResult,
    CapabilityRegistration,
    ToolExecutionContext,
)
from .execution_evidence import ToolEffectReceipt
from .disclosure_repository import CapabilityDisclosureRepository
from .packages import capability_operation_guide, package_operation_guide
from .labels import capability_display_name

if TYPE_CHECKING:
    from ..contracts import ScheduledTask


class ScheduleCapabilityService(Protocol):
    def creation_policy_prompt(self) -> str:
        ...

    def create(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> "ScheduledTask":
        ...

    def list(self, *, limit: int = 100) -> list["ScheduledTask"]:
        ...

    def cancel(self, schedule_id: ScheduleId) -> "ScheduledTask":
        ...

    def update(
        self,
        schedule_id: ScheduleId,
        arguments: dict[str, Any],
    ) -> "ScheduledTask":
        ...

    def delete(self, schedule_id: ScheduleId) -> "ScheduledTask":
        ...


class AgentTaskCapabilityService(Protocol):
    """The small local M06 wait-control surface, never a Workbench client."""

    def list_waiting_tasks(self, *, limit: int = 128) -> tuple[Any, ...]:
        ...

    def get_task(self, task_id_or_correlation: str) -> Any | None:
        ...

    def set_wait(
        self,
        task_id_or_correlation: str,
        *,
        seconds: int,
    ) -> Any:
        ...

    def extend_wait(
        self,
        task_id_or_correlation: str,
        *,
        seconds: int,
    ) -> Any:
        ...

    def cancel_task(
        self,
        task_id_or_correlation: str,
    ) -> Any:
        ...


class AbilityProtocolService(Protocol):
    def snapshot(
        self,
        *,
        include_on_request: bool = False,
    ) -> Any:
        ...

    def get(self, protocol_id: str) -> Any:
        ...


class AbilityProtocolRuntimeService(Protocol):
    def run(
        self,
        protocol_id: str,
        initial_context: dict[str, Any] | None = None,
        *,
        cancellation_check: Any = None,
        owner_context: Any = None,
        caller_binding: dict[str, Any] | None = None,
    ) -> Any:
        ...


def _protocol_model_dump(protocol: Any) -> dict[str, Any]:
    """Return only the protocol instructions needed to choose and run it."""

    return {
        "protocol_id": protocol.protocol_id,
        "protocol_name": protocol.protocol_name,
        "description": protocol.description,
        "when_to_use": protocol.when_to_use,
        "when_not_to_use": protocol.when_not_to_use,
        "output_contract": protocol.output_contract,
        "repair_notes": protocol.repair_notes,
        "tags": list(protocol.tags),
        "entry_node": protocol.entry_node,
        "nodes": [
            {
                "node_id": node.node_id,
                "kind": node.node_type.value,
                "title": node.title,
                "description": node.description,
                "instruction": node.instruction,
                **(
                    {
                        "interface": {
                            "kind": node.interface_ref.kind.value,
                            "ref_id": node.interface_ref.ref_id,
                            "display_name": node.interface_ref.display_name,
                        }
                    }
                    if node.interface_ref is not None
                    else {}
                ),
            }
            for node in protocol.nodes
        ],
        "flow": [
            {
                "from": binding.from_node,
                "to": binding.to_node,
                "label": binding.label,
                "condition": binding.condition,
                "default": binding.is_default,
            }
            for binding in protocol.bindings
        ],
    }


def _protocol_snapshot_model_dump(snapshot: Any) -> dict[str, Any]:
    return {
        "protocols": [
            {
                "protocol_id": protocol.protocol_id,
                "protocol_name": protocol.protocol_name,
                "description": protocol.description,
                "group_id": protocol.group_id,
                "tags": list(protocol.tags),
            }
            for protocol in snapshot.protocols
        ],
        "groups": [
            {
                "group_id": group.group_id,
                "group_name": group.group_name,
                "description": group.description,
                "protocol_ids": list(group.protocol_ids),
            }
            for group in snapshot.groups
        ],
    }


_PROTOCOL_RUNTIME_PRIVATE_KEYS = {
    "_node_receipt",
    "caller_binding",
    "catalog_generation",
    "catalog_hash",
    "child_receipt",
    "execution_id",
    "invocation_id",
    "node_receipts",
    "protocol_invocation_id",
    "receipt",
    "receipt_id",
    "run_id",
    "tool_call_id",
}


def _protocol_business_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _protocol_business_value(item)
            for key, item in value.items()
            if key not in _PROTOCOL_RUNTIME_PRIVATE_KEYS
            and not key.endswith(("_sha256", "_hash", "_generation", "_receipt"))
        }
    if isinstance(value, list):
        return [_protocol_business_value(item) for item in value]
    return value


def _protocol_step_model_dump(step: Any) -> dict[str, Any]:
    projected: dict[str, Any] = {
        "title": step.title,
        "status": step.outcome.value,
    }
    try:
        decoded = json.loads(step.message)
    except (TypeError, ValueError):
        decoded = None
    if decoded is not None:
        business_output = _protocol_business_value(decoded)
        if business_output not in ({}, [], None, ""):
            projected["output"] = business_output
    elif step.message.strip():
        projected["message"] = step.message
    return projected


def _protocol_runtime_model_dump(result: Any) -> dict[str, Any]:
    return {
        "protocol_id": result.protocol_id,
        "protocol_name": result.protocol_name,
        "status": result.status.value,
        "message": result.message,
        "steps": [_protocol_step_model_dump(step) for step in result.steps],
    }


class _SwitchWorkModeHandler:
    def __init__(self, persona_store: PersonaStateStore) -> None:
        self._persona_store = persona_store

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        previous = context.work_mode.definition
        selected = self._persona_store.switch_work_mode(
            context.work_mode_scope_key,
            int(arguments["mode_id"]),
            source=WorkModeSelectionSource.LLM_ACTION,
        )
        return {
            "previous_mode": {
                "mode_id": previous.mode_id,
                "title": previous.title,
            },
            "current_mode": {
                "mode_id": selected.definition.mode_id,
                "title": selected.definition.title,
            },
            "effective_next_invocation": True,
        }


class _ListCapabilitiesHandler:
    def __init__(self, protocol_service: AbilityProtocolService | None = None) -> None:
        self._protocol_service = protocol_service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        query = str(arguments.get("query", "")).strip().casefold()
        limit = min(8, max(1, int(arguments.get("limit", 8))))
        if not query:
            return {
                "cards": [
                    {
                        "target_kind": "behavior_node",
                        "target_id": item.package_id,
                        "display_name": item.display_name,
                        "description": item.description,
                        "guide": package_operation_guide(item.package_id),
                    }
                    for item in context.catalog_snapshot.packages
                    if item.parent_package_id is None
                ][:limit],
                "truncated": False,
            }
        cards: list[tuple[int, str, dict[str, Any]]] = []
        for item in context.catalog_snapshot.capabilities:
            if item.exposure_mode != CapabilityExposureMode.DISCOVERABLE:
                continue
            if item.foundational:
                continue
            haystack = " ".join(
                (
                    item.capability_id,
                    item.llm_name,
                    item.description,
                    *item.behavior_path,
                )
            ).casefold()
            score = 3 if query in haystack else sum(
                1 for token in query.split() if token in haystack
            )
            if score:
                cards.append(
                    (
                        -score,
                        item.capability_id,
                        {
                            "target_kind": CapabilityTargetKind.TOOL.value,
                            "target_id": item.capability_id,
                            "display_name": capability_display_name(item),
                            "description": " ".join(item.description.split())[:512],
                            "behavior_path": list(item.behavior_path),
                            "side_effect": item.side_effect.value,
                            "guide": capability_operation_guide(item.capability_id),
                        },
                    )
                )
        service = self._protocol_service
        if service is not None:
            snapshot = service.snapshot(include_on_request=True)
            for item in snapshot.protocols:
                haystack = " ".join(
                    (
                        item.protocol_id,
                        item.protocol_name,
                        item.description,
                        "ability protocol sequence protocol 能力协议 序轨协议",
                    )
                ).casefold()
                score = 3 if query in haystack else sum(
                    1 for token in query.split() if token in haystack
                )
                if score:
                    cards.append(
                        (
                            -score,
                            item.protocol_id,
                            {
                                "target_kind": CapabilityTargetKind.ABILITY_PROTOCOL.value,
                                "target_id": item.protocol_id,
                                "display_name": item.protocol_name,
                                "description": " ".join(item.description.split())[:512],
                                "guide": (
                                    "这是北辰序轨协议注册表中的能力协议，不是易辰框架工具；"
                                    "需要完整定义时，用 beichen_describe_capability 并指定 "
                                    "target_kind=ability_protocol。"
                                ),
                                "side_effect": "external",
                            },
                        )
                    )
        cards.sort(key=lambda item: (item[0], item[1]))
        selected = [item[2] for item in cards[:limit]]
        return {
            "cards": selected,
            "truncated": len(cards) > len(selected),
        }


class _DescribeCapabilityHandler:
    def __init__(
        self,
        protocol_service: AbilityProtocolService | None = None,
        disclosure_repository: CapabilityDisclosureRepository | None = None,
    ) -> None:
        self._protocol_service = protocol_service
        self._disclosure_repository = disclosure_repository

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        name = str(arguments["name"])
        target_kind = CapabilityTargetKind(
            arguments.get("target_kind", CapabilityTargetKind.TOOL.value)
        )
        if target_kind == CapabilityTargetKind.ABILITY_PROTOCOL:
            service = self._protocol_service
            if service is None:
                raise HubRuntimeError(
                    HUB_CAPABILITY_UNKNOWN,
                    "The ability protocol registry is not available.",
                )
            protocol = service.get(name)
            protocol_definition = _protocol_model_dump(protocol)
            repository = self._disclosure_repository
            if repository is not None:
                repository.issue_protocol_receipt(
                    protocol_id=protocol.protocol_id,
                    catalog_generation=context.catalog_snapshot.generation,
                    catalog_hash=context.catalog_snapshot.catalog_hash,
                    work_mode=context.work_mode,
                    control_mode=context.control_mode,
                    run_id=context.run_id,
                    invocation_id=context.invocation_id,
                    logical_work_thread=context.logical_work_thread,
                )
            return {
                "target_kind": target_kind.value,
                "target_id": protocol.protocol_id,
                "definition": protocol_definition,
                "operation_guide": (
                    "这是易辰能力协议；先阅读协议定义，再按协议入口调用，"
                    "不要把它当作北辰内部工具。"
                ),
                "effect_summary": "unknown_or_effectful",
                "authorization": "required_fail_closed",
            }
        definition = next(
            (
                item
                for item in context.catalog_snapshot.capabilities
                if item.capability_id == name or item.llm_name == name
            ),
            None,
        )
        if definition is None:
            raise HubRuntimeError(
                HUB_CAPABILITY_UNKNOWN,
                "The capability is not visible in the current work mode.",
            )
        if definition.exposure_mode != CapabilityExposureMode.DISCOVERABLE:
            raise HubRuntimeError(
                HUB_CAPABILITY_UNKNOWN,
                "The capability is not discoverable in the current context.",
            )
        repository = self._disclosure_repository
        if repository is not None:
            repository.issue_definition_receipt(
                definition=definition,
                catalog_generation=context.catalog_snapshot.generation,
                catalog_hash=context.catalog_snapshot.catalog_hash,
                work_mode=context.work_mode,
                control_mode=context.control_mode,
                run_id=context.run_id,
                invocation_id=context.invocation_id,
                logical_work_thread=context.logical_work_thread,
            )
        return {
            "target_kind": target_kind.value,
            "target_id": definition.capability_id,
            "definition": definition.model_dump(mode="json"),
            "operation_guide": capability_operation_guide(
                definition.capability_id
            ),
        }


class _RequestInputHandler:
    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        del context
        return {
            "outcome": "input_requested",
            "prompt": str(arguments["prompt"]),
            "expected_format": arguments.get("expected_format"),
        }


class _ListAbilityProtocolsHandler:
    def __init__(self, service: AbilityProtocolService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        include_on_request = bool(
            arguments.get("include_on_request", False)
        )
        snapshot = self._service.snapshot(
            include_on_request=include_on_request
        )
        return _protocol_snapshot_model_dump(snapshot)


class _DescribeAbilityProtocolHandler:
    def __init__(self, service: AbilityProtocolService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        protocol = self._service.get(str(arguments["protocol_id"]))
        return _protocol_model_dump(protocol)


class _RunAbilityProtocolHandler:
    def __init__(
        self,
        service: AbilityProtocolRuntimeService,
    ) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        protocol_id = str(arguments["protocol_id"])
        initial_context = arguments.get("input")
        caller_binding: dict[str, Any] = {
            "kind": "capability_execution",
            "run_id": str(context.run_id),
            "invocation_id": str(context.invocation_id),
            "event_id": str(context.event_id),
            "runtime_generation": context.runtime_generation,
        }
        if context.logical_work_thread is not None:
            caller_binding.update(
                {
                    "logical_work_thread_id": str(
                        context.logical_work_thread.thread_id
                    ),
                    "logical_work_thread_generation": (
                        context.logical_work_thread.generation
                    ),
                }
            )
        result = self._service.run(
            protocol_id,
            initial_context=(
                dict(initial_context)
                if isinstance(initial_context, dict)
                else None
            ),
            cancellation_check=context.is_cancelled,
            owner_context=context,
            caller_binding=caller_binding,
        )
        full_payload = result.model_dump(mode="json")
        payload = _protocol_runtime_model_dump(result)
        if result.status in {
            ProtocolRuntimeStatus.UNCERTAIN,
            ProtocolRuntimeStatus.CANCELLED_PARTIAL,
        }:
            raise HubRuntimeError(
                HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                result.message,
                details={"protocol_result": payload},
            )
        if result.status != ProtocolRuntimeStatus.COMPLETED:
            raise HubRuntimeError(
                HUB_SEQUENCE_PROTOCOL_RUNTIME_INVALID,
                result.message,
                details={"protocol_result": payload},
            )
        if result.invocation_id is None:
            raise HubRuntimeError(
                HUB_SEQUENCE_PROTOCOL_RUNTIME_INVALID,
                "The completed ability protocol lacks its invocation identity.",
                details={"protocol_result": payload},
            )
        effect_receipt = ToolEffectReceipt(
            receipt_id=f"sequence_protocol:{result.invocation_id}",
            owner_id="beichen.sequence_protocol",
            effect_identity=(
                f"protocol:{result.protocol_id}:invocation:{result.invocation_id}"
            ),
            committed_at=utc_now(),
            result_ref=f"sequence_journal.invocation:{result.invocation_id}",
            result_hash=canonical_json_hash(full_payload),
        )
        response_attachments = full_payload.get("response_attachments", [])
        if response_attachments:
            payload["_response_attachments"] = response_attachments
        return CapabilityHandlerResult(
            output=payload,
            effect_receipt=effect_receipt,
        )


class _CreateScheduleHandler:
    def __init__(self, service: ScheduleCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        return _schedule_summary(self._service.create(arguments, context))


class _ListSchedulesHandler:
    def __init__(self, service: ScheduleCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        return {
            "schedules": [
                _schedule_summary(task)
                for task in self._service.list(
                    limit=int(arguments.get("limit", 100))
                )
            ]
        }


class _CancelScheduleHandler:
    def __init__(self, service: ScheduleCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        return _schedule_summary(
            self._service.cancel(
                cast(ScheduleId, str(arguments["schedule_id"]))
            )
        )


class _UpdateScheduleHandler:
    def __init__(self, service: ScheduleCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        schedule_id = cast(ScheduleId, str(arguments["schedule_id"]))
        updates = dict(arguments)
        updates.pop("schedule_id", None)
        return _schedule_summary(self._service.update(schedule_id, updates))


class _DeleteScheduleHandler:
    def __init__(self, service: ScheduleCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        return _schedule_summary(
            self._service.delete(
                cast(ScheduleId, str(arguments["schedule_id"]))
            )
        )


class _ListWaitingAgentTasksHandler:
    def __init__(self, service: AgentTaskCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        return {
            "tasks": [
                _agent_task_summary(task)
                for task in self._service.list_waiting_tasks(
                    limit=int(arguments.get("limit", 64))
                )
            ]
        }


class _AdjustAgentTaskWaitHandler:
    def __init__(self, service: AgentTaskCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        task_id = str(arguments["task_id"])
        seconds = int(arguments["seconds"])
        if arguments["mode"] == "set":
            change = self._service.set_wait(task_id, seconds=seconds)
        else:
            change = self._service.extend_wait(task_id, seconds=seconds)
        return {
            "task": _agent_task_summary(change.task),
            "previous_deadline_at": change.previous_deadline_at.isoformat(),
            "deadline_at": change.deadline_at.isoformat(),
        }


class _CancelAgentTaskWaitHandler:
    def __init__(self, service: AgentTaskCapabilityService) -> None:
        self._service = service

    def execute(self, arguments, context) -> Any:
        del context
        task_id = str(arguments["task_id"])
        task = self._service.get_task(task_id)
        if task is not None and getattr(task, "task_kind", None) == "workbench_task":
            raise HubRuntimeError(
                "beichen.workbench_task_cancel_requires_gateway",
                "Cancel this task through the disclosed YiChen Workbench task-cancel tool.",
            )
        return _agent_task_summary(
            self._service.cancel_task(task_id)
        )


def _agent_task_summary(task: Any) -> dict[str, Any]:
    status = getattr(task, "status", None)
    return {
        "task_id": str(task.task_id),
        "task_name": str(task.task_name),
        "status": str(getattr(status, "value", status)),
        "created_at": task.created_at.isoformat(),
        "deadline_at": task.deadline_at.isoformat(),
        "deadline_updated_at": task.deadline_updated_at.isoformat(),
        "finished_at": (
            task.finished_at.isoformat()
            if getattr(task, "finished_at", None) is not None
            else None
        ),
    }


def _schedule_summary(task: "ScheduledTask") -> dict[str, Any]:
    calendar_rule = task.calendar_rule
    if hasattr(calendar_rule, "model_dump"):
        calendar_rule = calendar_rule.model_dump(mode="json")
    return {
        "schedule_id": task.schedule_id,
        "title": task.title,
        "name_zh": task.name_zh or task.title,
        "name_en": task.name_en,
        "kind": task.kind.value,
        "status": task.status.value,
        "next_fire_at": task.next_fire_at.isoformat(),
        "run_at": task.run_at.isoformat() if task.run_at is not None else None,
        "interval_seconds": task.interval_seconds,
        "calendar_rule": calendar_rule,
        "execution_mode": task.execution_mode.value,
        "make_up": task.make_up,
        "make_up_instructions": task.make_up_instructions,
        "planner": {
            "id": task.planner,
            "display_name": task.planner_display_name,
        },
        "goal": task.goal,
        "notify_beichen": task.notify_beichen,
        "notification_prompt": task.notification_prompt,
        "last_run_id": task.last_run_id,
        "pending_coalesced": task.pending_coalesced,
    }


class _ExplorePackageHandler:
    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        snapshot = context.catalog_snapshot
        requested = arguments.get("package_id")
        if requested is None:
            return {
                "direct_tools": [
                    {
                        "llm_name": item.llm_name,
                        "capability_id": item.capability_id,
                        "description": item.description,
                        "guide": capability_operation_guide(item.capability_id),
                    }
                    for item in snapshot.capabilities
                    if item.package_id is None
                    and item.exposure_mode == CapabilityExposureMode.DISCOVERABLE
                ],
                "packages": [
                    {
                        "package_id": package.package_id,
                        "display_name": package.display_name,
                        "description": package.description,
                        "guide": package_operation_guide(package.package_id),
                    }
                    for package in snapshot.packages
                    if package.parent_package_id is None
                ][:8],
            }
        package = next(
            (
                item
                for item in snapshot.packages
                if item.package_id == requested
            ),
            None,
        )
        if package is None:
            raise HubRuntimeError(
                HUB_CAPABILITY_UNKNOWN,
                f"Unknown capability package: {requested}",
            )
        return {
            "package_id": package.package_id,
            "display_name": package.display_name,
            "description": package.description,
            "guide": package_operation_guide(package.package_id),
            "parent_package_id": package.parent_package_id,
            "packages": [
                {
                    "package_id": child.package_id,
                    "display_name": child.display_name,
                    "description": child.description,
                    "guide": package_operation_guide(child.package_id),
                }
                for child in snapshot.packages
                if child.parent_package_id == requested
            ][:8],
            "tools": [
                {
                    "llm_name": item.llm_name,
                    "capability_id": item.capability_id,
                    "display_name": capability_display_name(item),
                    "description": item.description,
                    "behavior_path": list(item.behavior_path),
                    "side_effect": item.side_effect.value,
                    "guide": capability_operation_guide(item.capability_id),
                }
                for item in snapshot.capabilities
                if item.package_id == requested
                and item.exposure_mode == CapabilityExposureMode.DISCOVERABLE
            ][:8],
        }


class FoundationCapabilityProvider:
    provider_id = "beichen.foundation"

    def __init__(
        self,
        persona_store: PersonaStateStore,
        schedule_service: ScheduleCapabilityService | None = None,
        ability_protocol_service: AbilityProtocolService | None = None,
        ability_protocol_runtime: AbilityProtocolRuntimeService | None = None,
        disclosure_repository: CapabilityDisclosureRepository | None = None,
        agent_task_service: AgentTaskCapabilityService | None = None,
    ) -> None:
        self._persona_store = persona_store
        self._schedule_service = schedule_service
        self._ability_protocol_service = ability_protocol_service
        self._ability_protocol_runtime = ability_protocol_runtime
        self._disclosure_repository = disclosure_repository
        self._agent_task_service = agent_task_service

    def load(self) -> tuple[CapabilityRegistration, ...]:
        registrations = [
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.explore.package",
                    llm_name="beichen_explore_package",
                    description=(
                        "展开我的能力树中的一个精确节点。只返回最多八张 D1 短卡，"
                        "不返回成员 JSON Schema；不传 package_id 返回八个行为域。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "package_id": {
                                "type": ["string", "null"],
                            },
                        },
                        "required": [],
                        "additionalProperties": False,
                    },
                    side_effect=CapabilitySideEffect.READ,
                    foundational=True,
                ),
                handler=_ExplorePackageHandler(),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.request_input",
                    llm_name="beichen_request_input",
                    description=(
                        "仅在完成能力/记忆/状态检索后仍缺少用户才能提供的必要信息时，"
                        "暂停当前 Run 并请求补充输入；不要让用户重复系统本可检索的内容。"
                        "若当前短期任务已有记账，先在前一模型轮次更新并保留记账，再在"
                        "下一模型轮次单独调用本工具；它会在补充后沿同一 Run 和逻辑线程"
                        "恢复。不得用普通回复结束 Run，再期待同 session 的新 Run 接管旧"
                        "记账。本工具必须是该次模型输出唯一的工具调用，且不得索取密码、"
                        "token 或认证秘密。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "prompt": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 8192,
                            },
                            "expected_format": {
                                "type": ["object", "null"],
                            },
                        },
                        "required": ["prompt"],
                        "additionalProperties": False,
                    },
                    output_schema={
                        "type": "object",
                        "properties": {
                            "outcome": {
                                "type": "string",
                                "const": "input_requested",
                            },
                            "prompt": {"type": "string"},
                            "expected_format": {
                                "type": ["object", "null"],
                            },
                        },
                        "required": [
                            "outcome",
                            "prompt",
                            "expected_format",
                        ],
                        "additionalProperties": False,
                    },
                    foundational=True,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_RequestInputHandler(),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.switch_work_mode",
                    llm_name="beichen_switch_work_mode",
                    description=(
                        "切换同一主人格下的工作模式。切换在下一次模型调用"
                        "重新装配提示词和能力目录时完全生效。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "mode_id": {
                                "type": "integer",
                                "minimum": 1,
                            }
                        },
                        "required": ["mode_id"],
                        "additionalProperties": False,
                    },
                    output_schema={
                        "type": "object",
                        "properties": {
                            "previous_mode": {"type": "object"},
                            "current_mode": {"type": "object"},
                            "effective_next_invocation": {
                                "type": "boolean"
                            },
                        },
                        "required": [
                            "previous_mode",
                            "current_mode",
                            "effective_next_invocation",
                        ],
                        "additionalProperties": False,
                    },
                    foundational=True,
                    side_effect=CapabilitySideEffect.WRITE,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_SwitchWorkModeHandler(self._persona_store),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.list_capabilities",
                    llm_name="beichen_list_capabilities",
                    description=(
                        "按行为意图搜索我的工具与能力协议，最多返回八张 D1 短卡；"
                        "用于记忆、当前工作、工具证据、治理、系统状态及其对账。"
                        "不传 query 时返回八个行为域，不返回全量 ID 或 Schema。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "maxLength": 256,
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 8,
                            },
                        },
                        "additionalProperties": False,
                    },
                    output_schema={
                        "type": "object",
                        "properties": {
                            "cards": {
                                "type": "array",
                                "items": {"type": "object"},
                                "maxItems": 8,
                            },
                            "truncated": {"type": "boolean"},
                        },
                        "required": [
                            "cards",
                            "truncated",
                        ],
                        "additionalProperties": False,
                    },
                    foundational=True,
                ),
                handler=_ListCapabilitiesHandler(self._ability_protocol_service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.describe_capability",
                    llm_name="beichen_describe_capability",
                    description=(
                        "精确读取我的一个工具或能力协议的当前完整定义；"
                        "不展开相邻条目。宿主会自行绑定该定义。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "minLength": 1,
                            },
                            "target_kind": {
                                "type": "string",
                                "enum": ["tool", "ability_protocol"],
                            },
                        },
                        "required": ["name"],
                        "additionalProperties": False,
                    },
                    output_schema={
                        "type": "object",
                    },
                    foundational=True,
                ),
                handler=_DescribeCapabilityHandler(
                    self._ability_protocol_service,
                    self._disclosure_repository,
                ),
            ),
        ]
        if self._ability_protocol_service is not None:
            registrations.extend(self._sequence_registrations())
        if self._schedule_service is not None:
            registrations.extend(self._schedule_registrations())
        if self._agent_task_service is not None:
            registrations.extend(self._agent_task_registrations())
        return tuple(registrations)

    def _sequence_registrations(
        self,
    ) -> list[CapabilityRegistration]:
        service = self._ability_protocol_service
        if service is None:
            return []
        object_output = {"type": "object"}
        return [
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.sequence.list_protocols",
                    llm_name="beichen_sequence_list_protocols",
                    description=(
                        "列出已注册的序轨能力协议；默认仅核心协议，"
                        "include_on_request=true 时包含按需协议。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "include_on_request": {"type": "boolean"}
                        },
                        "additionalProperties": False,
                    },
                    output_schema=object_output,
                    strict=False,
                    foundational=True,
                    side_effect=CapabilitySideEffect.READ,
                ),
                handler=_ListAbilityProtocolsHandler(service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.sequence.describe_protocol",
                    llm_name="beichen_sequence_describe_protocol",
                    description=(
                        "读取一个已注册序轨能力协议的完整静态定义。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "protocol_id": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 256,
                            }
                        },
                        "required": ["protocol_id"],
                        "additionalProperties": False,
                    },
                    output_schema=object_output,
                    strict=False,
                    foundational=True,
                    side_effect=CapabilitySideEffect.READ,
                ),
                handler=_DescribeAbilityProtocolHandler(service),
            ),
            *(
                [
                    CapabilityRegistration(
                        definition=CapabilityDefinition(
                            capability_id="beichen.sequence.run_protocol",
                            llm_name="beichen_sequence_run_protocol",
                            description=(
                                "通过当前协议运行时执行已注册的序轨能力协议，返回"
                                " completed、blocked 或 failed；不绕过工具注册，也不创建虚构接口。"
                            ),
                            input_schema={
                                "type": "object",
                                "properties": {
                                    "protocol_id": {
                                        "type": "string",
                                        "minLength": 1,
                                        "maxLength": 256,
                                    },
                                    "input": {
                                        "type": "object",
                                        "description": (
                                            "协议输入，如提示词、后端 URL 和生成参数。"
                                        ),
                                    },
                                },
                                "required": ["protocol_id"],
                                "additionalProperties": False,
                            },
                            output_schema=object_output,
                            strict=False,
                            foundational=True,
                            side_effect=CapabilitySideEffect.READ,
                            # SCRIPT nodes may use the published 180s ceiling;
                            # keep the parent effect journal alive through the
                            # child deadline and protocol finalization.
                            timeout_seconds=195.0,
                        ),
                        handler=_RunAbilityProtocolHandler(
                            self._ability_protocol_runtime,
                        ),
                    )
                ]
                if self._ability_protocol_runtime is not None
                else []
            ),
        ]

    def _agent_task_registrations(
        self,
    ) -> list[CapabilityRegistration]:
        service = self._agent_task_service
        if service is None:
            return []
        task_schema = {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "task_name": {"type": "string", "minLength": 1, "maxLength": 10},
                "status": {"type": "string"},
                "created_at": {"type": "string"},
                "deadline_at": {"type": "string"},
                "deadline_updated_at": {"type": "string"},
                "finished_at": {"type": ["string", "null"]},
            },
            "required": [
                "task_id",
                "task_name",
                "status",
                "created_at",
                "deadline_at",
                "deadline_updated_at",
                "finished_at",
            ],
            "additionalProperties": False,
        }
        deadline_change_schema = {
            "type": "object",
            "properties": {
                "task": task_schema,
                "previous_deadline_at": {"type": "string"},
                "deadline_at": {"type": "string"},
            },
            "required": ["task", "previous_deadline_at", "deadline_at"],
            "additionalProperties": False,
        }
        task_id_schema = {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
        }
        return [
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.agent_tasks.list_waiting",
                    llm_name="beichen_agent_tasks_list_waiting",
                    description=(
                        "列出北辰本地仍在等待回复的智能体任务，只返回任务 ID、"
                        "短名称和等待期限。它不是 Workbench、模型或真实智能体"
                        "状态查询。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 128,
                            }
                        },
                        "additionalProperties": False,
                    },
                    output_schema={
                        "type": "object",
                        "properties": {
                            "tasks": {"type": "array", "items": task_schema}
                        },
                        "required": ["tasks"],
                        "additionalProperties": False,
                    },
                    side_effect=CapabilitySideEffect.READ,
                ),
                handler=_ListWaitingAgentTasksHandler(service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.agent_tasks.adjust_wait",
                    llm_name="beichen_agent_tasks_adjust_wait",
                    description=(
                        "调整一项北辰本地等待任务的期限。mode=set 从现在重新设置"
                        "等待秒数；mode=extend 在当前截止时间上追加秒数。只能操作"
                        "waiting 任务，不会取消、查询或修改 Workbench 的真实任务。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "task_id": task_id_schema,
                            "mode": {"type": "string", "enum": ["set", "extend"]},
                            "seconds": {"type": "integer", "minimum": 1},
                        },
                        "required": ["task_id", "mode", "seconds"],
                        "additionalProperties": False,
                    },
                    output_schema=deadline_change_schema,
                    side_effect=CapabilitySideEffect.ADMINISTRATIVE,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_AdjustAgentTaskWaitHandler(service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.agent_tasks.cancel_wait",
                    llm_name="beichen_agent_tasks_cancel_wait",
                    description=(
                        "停止北辰继续等待一项本地智能体任务的反馈，并解除本地等待"
                        "状态。Workbench V2 任务不能在此提前终止，必须使用易辰注册表"
                        "披露的 task_cancel 工具请求取消并等待真实 cancelled 终态。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {"task_id": task_id_schema},
                        "required": ["task_id"],
                        "additionalProperties": False,
                    },
                    output_schema=task_schema,
                    side_effect=CapabilitySideEffect.ADMINISTRATIVE,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_CancelAgentTaskWaitHandler(service),
            ),
        ]

    def _schedule_registrations(
        self,
    ) -> list[CapabilityRegistration]:
        service = self._schedule_service
        if service is None:
            return []
        calendar_rule_schema = {
            "type": ["object", "null"],
            "properties": {
                "frequency": {
                    "type": "string",
                    "enum": ["daily", "weekly", "monthly", "yearly"],
                },
                "timezone": {"type": "string"},
                "local_time": {"type": "string"},
                "weekdays": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 0, "maximum": 6},
                    "maxItems": 7,
                },
                "weekday": {"type": ["integer", "null"], "minimum": 0, "maximum": 6},
                "day": {"type": ["integer", "null"], "minimum": 1, "maximum": 31},
                "month": {"type": ["integer", "null"], "minimum": 1, "maximum": 12},
            },
            "required": ["frequency"],
            "additionalProperties": False,
        }
        planner_schema = {
            "oneOf": [
                {"type": "string", "minLength": 1, "maxLength": 256},
                {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "minLength": 1, "maxLength": 256},
                        "display_name": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 256,
                        },
                    },
                    "required": ["id", "display_name"],
                    "additionalProperties": False,
                },
            ]
        }
        frozen_capability_call_schema = {
            "oneOf": [
                {"type": "null"},
                {
                    "type": "object",
                    "properties": {
                        "capability_id": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 256,
                        },
                        "arguments": {"type": "object"},
                    },
                    "required": ["capability_id", "arguments"],
                    "additionalProperties": False,
                },
            ]
        }
        mutation_properties = {
            "name_zh": {"type": "string", "minLength": 1, "maxLength": 256},
            "name_en": {"type": "string", "minLength": 1, "maxLength": 256},
            # Compatibility for persisted callers; new calls use name_zh/name_en.
            "title": {"type": ["string", "null"], "minLength": 1, "maxLength": 256},
            "content": {"type": "string", "minLength": 1},
            "goal": {"type": "string", "maxLength": 8192},
            "kind": {
                "type": "string",
                "enum": ["once", "interval", "calendar"],
            },
            "execution_mode": {
                "type": "string",
                "enum": ["automation_script", "non_automation_script"],
            },
            "run_at": {"type": ["string", "null"]},
            "interval_seconds": {"type": ["integer", "null"], "minimum": 1},
            "first_run_at": {"type": ["string", "null"]},
            "calendar_rule": calendar_rule_schema,
            "make_up": {"type": "boolean"},
            "make_up_instructions": {"type": ["string", "null"], "maxLength": 8192},
            "planner": planner_schema,
            "notify_beichen": {"type": "boolean"},
            "notification_prompt": {"type": ["string", "null"], "maxLength": 8192},
            "script": frozen_capability_call_schema,
        }
        summary_schema = {
            "type": "object",
            "properties": {
                "schedule_id": {"type": "string"},
                "title": {"type": "string"},
                "name_zh": {"type": "string"},
                "name_en": {"type": "string"},
                "kind": {"type": "string"},
                "status": {"type": "string"},
                "next_fire_at": {"type": "string"},
                "run_at": {"type": ["string", "null"]},
                "interval_seconds": {"type": ["integer", "null"]},
                "calendar_rule": {"type": ["object", "null"]},
                "execution_mode": {"type": "string"},
                "make_up": {"type": "boolean"},
                "make_up_instructions": {"type": ["string", "null"]},
                "planner": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "display_name": {"type": "string"},
                    },
                    "required": ["id", "display_name"],
                    "additionalProperties": False,
                },
                "goal": {"type": "string"},
                "notify_beichen": {"type": "boolean"},
                "notification_prompt": {"type": ["string", "null"]},
                "last_run_id": {"type": ["string", "null"]},
                "pending_coalesced": {"type": "boolean"},
            },
            "required": [
                "schedule_id",
                "title",
                "name_zh",
                "name_en",
                "kind",
                "status",
                "next_fire_at",
                "run_at",
                "interval_seconds",
                "calendar_rule",
                "execution_mode",
                "make_up",
                "make_up_instructions",
                "planner",
                "goal",
                "notify_beichen",
                "notification_prompt",
                "last_run_id",
                "pending_coalesced",
            ],
            "additionalProperties": False,
        }
        return [
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.schedule.create",
                    llm_name="beichen_schedule_create",
                    canonical_action_ref="automation.manage",
                    description=(
                        "创建一个脱离当前工作的未来独立自由计划。当前工作内部的临时计时、"
                        "等待或临时脚本不要登记。自动化脚本会冻结一个已注册能力及其精确"
                        "参数，并在到期时不经过模型直接执行；非自动化"
                        "脚本会在到期时向北辰提交普通系统内部任务。显式日期必须真实存在并"
                        "带时区；循环规则也必须能产生真实日期。选择补做或通知时必须分别"
                        "填写本计划自己的补做说明或通知提示词。通知会形成第二次普通内部"
                        "复核，避免与任务正文设计成重复审核。申请规则："
                        + service.creation_policy_prompt()
                    ),
                    input_schema={
                        "type": "object",
                        "properties": mutation_properties,
                        "required": [
                            "name_zh",
                            "name_en",
                            "content",
                            "goal",
                            "kind",
                            "execution_mode",
                            "make_up",
                            "planner",
                            "notify_beichen",
                        ],
                        "additionalProperties": False,
                    },
                    output_schema=summary_schema,
                    foundational=True,
                    side_effect=CapabilitySideEffect.WRITE,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_CreateScheduleHandler(service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.schedule.list",
                    llm_name="beichen_schedule_list",
                    description="列出已保存的自由计划。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 500,
                            }
                        },
                        "additionalProperties": False,
                    },
                    output_schema={
                        "type": "object",
                        "properties": {
                            "schedules": {
                                "type": "array",
                                "items": summary_schema,
                            }
                        },
                        "required": ["schedules"],
                        "additionalProperties": False,
                    },
                    foundational=True,
                ),
                handler=_ListSchedulesHandler(service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.schedule.cancel",
                    llm_name="beichen_schedule_cancel",
                    canonical_action_ref="automation.manage",
                    description="取消一个已保存的自由计划。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "schedule_id": {
                                "type": "string",
                                "pattern": "^sched_[0-9a-f]{32}$",
                            }
                        },
                        "required": ["schedule_id"],
                        "additionalProperties": False,
                    },
                    output_schema=summary_schema,
                    foundational=True,
                    side_effect=CapabilitySideEffect.WRITE,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_CancelScheduleHandler(service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.schedule.update",
                    llm_name="beichen_schedule_update",
                    canonical_action_ref="automation.manage",
                    description=(
                        "修改一个既有自由计划。已经产生的到期记录"
                        "仍保留创建时冻结的执行内容。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "schedule_id": {
                                "type": "string",
                                "pattern": "^sched_[0-9a-f]{32}$",
                            },
                            **mutation_properties,
                        },
                        "required": ["schedule_id"],
                        "additionalProperties": False,
                    },
                    output_schema=summary_schema,
                    foundational=True,
                    side_effect=CapabilitySideEffect.WRITE,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_UpdateScheduleHandler(service),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="beichen.schedule.delete",
                    llm_name="beichen_schedule_delete",
                    canonical_action_ref="automation.manage",
                    description=(
                        "删除一个自由计划，使其不再出现在普通列表且不再产生新到期项。"
                        "已经发生的执行记录作为审计事实保留。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "schedule_id": {
                                "type": "string",
                                "pattern": "^sched_[0-9a-f]{32}$",
                            }
                        },
                        "required": ["schedule_id"],
                        "additionalProperties": False,
                    },
                    output_schema=summary_schema,
                    foundational=True,
                    side_effect=CapabilitySideEffect.WRITE,
                    failure_policy=CapabilityFailurePolicy.STOP,
                ),
                handler=_DeleteScheduleHandler(service),
            ),
        ]
