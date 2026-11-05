"""Direct registered Workbench tasks on the real Beichen executor and waits."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from functools import wraps
import threading
import time

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities import registry
from core.beichen_hub.capabilities.provider import CapabilityRegistration, ToolExecutionContext
from core.beichen_hub.contracts import (CapabilityAccessProfile, CapabilityDefinition,
    CapabilityExposureMode, CapabilityPackage, CapabilityPolicyDecision,
    CapabilityPolicyOutcome, CapabilitySideEffect, ToolExecutionRequest, canonical_json_hash)
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from core.beichen_hub.sidecar_protocol import SidecarHostGatewayError
from workbench_beichen_gateway import CANCEL, SUBMIT, _definitions


PACKAGE_ID = "beichen.behavior.creation.workbench"
PREFIX = "beichen.workbench.task_"
_LOCAL = {"type": "string", "pattern": "^batk_[0-9a-f]{32}$"}
SCHEMAS = {"submit": _definitions()[SUBMIT]["input_schema"],
    "status": {"type": "object", "additionalProperties": False, "required": ["local_task_id"],
        "properties": {"local_task_id": _LOCAL}},
    "cancel": _definitions()[CANCEL]["input_schema"]}
DESCRIPTIONS = {
    "submit": "Delegate one complete independent Workbench task with an explicit goal, acceptance criteria and isolated business context. Returns a real local_task_id; terminal feedback returns asynchronously to the original conversation. Admission is not completion. After an unknown outcome query the original task; never submit a replacement to hide uncertainty. No file/asset ingress or child agents.",
    "status": "Read the real local AgentTask, submission uncertainty and recorded feedback/ACK state by its exact local_task_id. This bounded read does not submit, retry, cancel or pump a task. Only the original conversation may read its bound tasks.",
    "cancel": "Request cancellation of the exact submitted local_task_id. A cancellation receipt is not terminal completion and does not locally settle the task. Continue to use its original status and eventual terminal feedback.",
}


def install_workbench_task_metadata():
    original = registry.metadata_for_capability
    if getattr(original, "android_direct_workbench_tasks", False):
        return

    @wraps(original)
    def metadata(definition):
        operation = definition.capability_id.removeprefix(PREFIX)
        if definition.capability_id != PREFIX + operation or operation not in SCHEMAS:
            return original(definition)
        if (definition.llm_name != "android_workbench_task_" + operation
                or definition.input_schema != SCHEMAS[operation]
                or definition.side_effect != (CapabilitySideEffect.READ if operation == "status" else CapabilitySideEffect.WRITE)
                or definition.canonical_action_ref is not None):
            raise ValueError("Direct Workbench task definition changed")
        return {"package_id": PACKAGE_ID, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
            "access_profile": CapabilityAccessProfile.SENSITIVE_READ if operation == "status" else CapabilityAccessProfile.EFFECTFUL,
            "behavior_path": ("Workbench task", operation), "canonical_action_ref": None,
            "prerequisite_kind": None, "foundational": False, "side_effect": definition.side_effect,
            "enabled": definition.enabled, "llm_callable": definition.llm_callable}

    metadata.android_direct_workbench_tasks = True
    if not any(item.package_id == PACKAGE_ID for item in registry.BECHEN_CAPABILITY_PACKAGES):
        registry.BECHEN_CAPABILITY_PACKAGES = (*registry.BECHEN_CAPABILITY_PACKAGES,
            CapabilityPackage(package_id=PACKAGE_ID, display_name="工作台任务调派",
                parent_package_id="beichen.behavior.creation",
                description="通过真实北辰工具直接调派独立工作台任务、查询原任务和请求取消；异步结果回送原对话，不经易辰旧能力目录。"))
    registry.metadata_for_capability = metadata


@dataclass(frozen=True)
class _Admission:
    request: ToolExecutionRequest
    root: object
    thread: object
    runtime_generation: int
    caller: object
    governance: object
    confirmation: object
    epoch: str | None
    issued: float


class _Tool:
    def __init__(self, provider, operation):
        self.provider, self.operation = provider, operation

    def evaluate(self, request, definition, context):
        return self.provider.authorize(self.operation, request, definition, context)

    def execute(self, arguments, context):
        try:
            return self.provider.execute(self.operation, arguments, context)
        except SidecarHostGatewayError as error:
            raise HubRuntimeError(error.code, error.code) from error


class MobileWorkbenchTaskProvider:
    provider_id = "android_direct_workbench_tasks"

    def __init__(self, gateway):
        self.gateway, self.host, self.scope = gateway, gateway.formal_host, gateway.formal_host.scope
        self._lock, self._admissions = threading.RLock(), OrderedDict()
        self.definitions = {operation: CapabilityDefinition(capability_id=PREFIX + operation,
            llm_name="android_workbench_task_" + operation, description=DESCRIPTIONS[operation],
            input_schema=schema, side_effect=CapabilitySideEffect.READ if operation == "status" else CapabilitySideEffect.WRITE)
            for operation, schema in SCHEMAS.items()}

    def load(self):
        return tuple(CapabilityRegistration(definition=definition,
            handler=_Tool(self, operation), guard=_Tool(self, operation))
            for operation, definition in self.definitions.items())

    def _check(self, context, *, operation):
        if (not isinstance(context, ToolExecutionContext) or context.is_cancelled()
                or self.host.scope != self.scope or self.host.app is not self.gateway.application
                or self.host.app.runtime.lifecycle_status.value != "running"
                or context.runtime_generation != self.host.app.runtime.generation):
            raise SidecarHostGatewayError("beichen.workbench_task_binding_invalid")
        authority = self.gateway._metadata_authority if operation == "status" else self.gateway._authority
        with authority(str(context.run_id)) as record:
            if (record.root_event != context.root_event or record.state.status.value != "running"
                    or context.root_event is None or context.event_id != context.root_event.event_id
                    or context.source != context.root_event.source or context.actor != context.root_event.actor
                    or context.session != context.root_event.session
                    or context.logical_work_thread is None
                    or self.gateway.application.runtime_state.logical_work_threads.thread_for_run(str(context.run_id)).ref
                        != context.logical_work_thread):
                raise SidecarHostGatewayError("beichen.workbench_task_binding_invalid")
            return None if operation == "status" else self.gateway._host_epoch()

    def authorize(self, operation, request, definition, context):
        try:
            expected = self.definitions[operation]
            projected = CapabilityDefinition.model_validate({**expected.model_dump(mode="python"),
                **registry.metadata_for_capability(expected)})
            if (not isinstance(request, ToolExecutionRequest) or not isinstance(context, ToolExecutionContext)
                    or definition not in (expected, projected) or request.capability_id != expected.capability_id
                    or request.llm_name != expected.llm_name or request.run_id != context.run_id
                    or request.invocation_id != context.invocation_id
                    or request.catalog_generation != context.catalog_snapshot.generation
                    or request.catalog_hash != context.catalog_snapshot.catalog_hash
                    or request.arguments_hash != canonical_json_hash(request.arguments)
                    or not Draft202012Validator(SCHEMAS[operation]).is_valid(request.arguments)):
                raise SidecarHostGatewayError("beichen.workbench_task_binding_invalid")
            epoch = self._check(context, operation=operation)
            if operation == "submit":
                self.gateway._submit_request(str(request.tool_call_id), request.arguments)
            now = time.monotonic()
            with self._lock:
                while self._admissions and (len(self._admissions) >= 128
                        or now - next(iter(self._admissions.values())).issued > 90):
                    self._admissions.popitem(last=False)
                self._admissions[str(request.execution_id)] = _Admission(request.model_copy(deep=True),
                    context.root_event.model_copy(deep=True), context.logical_work_thread,
                    context.runtime_generation, context.caller_binding, context.governance_caller_binding,
                    context.confirmation_grant, epoch, now)
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
        except Exception as error:
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
                code=getattr(error, "code", "mobile.workbench.authorization_unavailable"),
                message="The current Run, original conversation, frozen tool or Workbench authority is unavailable.")

    def execute(self, operation, arguments, context):
        if not isinstance(context, ToolExecutionContext) or context.current_execution_id is None:
            raise SidecarHostGatewayError("beichen.workbench_task_binding_invalid")
        with self._lock:
            admission = self._admissions.pop(str(context.current_execution_id), None)
        if (admission is None or time.monotonic() - admission.issued > 90
                or admission.request.capability_id != PREFIX + operation
                or admission.request.arguments != arguments or admission.request.run_id != context.run_id
                or admission.request.invocation_id != context.invocation_id or admission.root != context.root_event
                or admission.thread != context.logical_work_thread or admission.runtime_generation != context.runtime_generation
                or admission.caller != context.caller_binding or admission.governance != context.governance_caller_binding
                or admission.confirmation != context.confirmation_grant):
            raise SidecarHostGatewayError("beichen.workbench_task_binding_invalid")
        if self._check(context, operation=operation) != admission.epoch:
            raise SidecarHostGatewayError("yichen.tool_gateway_unavailable")
        run_id, call_id = str(context.run_id), str(admission.request.tool_call_id)
        if operation == "status":
            return self.gateway.direct_status(run_id, arguments["local_task_id"])
        if operation == "cancel":
            return self.gateway.direct_cancel(run_id, call_id, arguments)
        try:
            return self.gateway.direct_submit(run_id, call_id, arguments, logical_work_thread=context.logical_work_thread)
        except Exception as error:
            local = "batk_" + call_id[5:]
            row = self.gateway._store.get(local)
            if row is not None and row["request_json"] is not None and row["submission_json"] is None:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "Workbench admission outcome is unknown. Inspect the original local_task_id=" + local
                    + "; do not submit another task or change its idempotency identity.") from error
            raise
