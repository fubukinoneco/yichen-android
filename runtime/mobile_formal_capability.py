"""The original xingshi_run_formal contract bound to the Android formal host."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities.yichen_gateway import (
    XINGSHI_FORMAL_RUN_ONCE_OPERATION, _normalize_gateway_payload,
    _validate_formal_run_response,
)
from mobile_formal_scheduling import FormalTaskReference
from core.beichen_hub.governance.contracts import HardPermission
from xingshi_contracts import XingshiAccessDenied, XingshiInvalidRequest
from mobile_business_guidance import formal_run_description


_RECOVER_PLAN_SCHEMA = {
    "type": "object", "properties": {
        "action": {"const": "recover_plan"},
        "plan_id": {"type": "string", "minLength": 1, "maxLength": 160},
        "expected_error_code": {"type": "string", "minLength": 1, "maxLength": 160},
        "expected_updated_at_unix_ms": {"type": "integer", "minimum": 1},
    }, "required": ["action", "plan_id", "expected_error_code", "expected_updated_at_unix_ms"],
    "additionalProperties": False,
}
_RECOVER_PLAN_OUTPUT = {
    "type": "object", "properties": {
        "action": {"const": "recover_plan"}, "operation": {"const": "xingshi.organizer.plan.recover"},
        "plan": {"type": "object"}, "execution_reused": {"const": False}, "new_run_required": {"const": True},
    }, "required": ["action", "operation", "plan", "execution_reused", "new_run_required"],
    "additionalProperties": False,
}


def _organizer_projection(host):
    from mobile_formal_automatic import MobileOrganizerSqliteStore
    views = (host,) if host.namespace_registry is None else tuple(host.cognition_view(scope) for scope in host.cognition_scopes)
    stores = [MobileOrganizerSqliteStore(view) for view in views]
    plans = [plan for store in stores for plan in store.plans()]
    failed = [{**plan, "failure_evidence": store.failure_details(plan)}
              for store in stores for plan in store.plans() if plan["status"] == "failed"]
    current = MobileOrganizerSqliteStore(host.cognition_view())
    return {"enabled": current.settings()["enabled"], "driver_bound": host._formal_automatic is not None,
        "failed_plan_count": len(failed), "failed_plans": failed[:25],
        "running_plans": [plan for plan in plans if plan["status"] == "running"],
        "recovery_operation": "xingshi.organizer.plan.recover", "checkpoint_reuse_after_restart": False}


class _FormalRunHandler:
    def __init__(self, host):
        self.host = host

    def execute(self, arguments, context):
        if arguments.get("action") == "recover_plan":
            if next(Draft202012Validator(_RECOVER_PLAN_SCHEMA).iter_errors(arguments), None) is not None:
                raise XingshiInvalidRequest("xingshi.organizer_plan_recovery_invalid_request")
            self.host.validate_formal_caller(context)
            if not self.host.effect_authorizer.authorize_beichen_tool(HardPermission.SYSTEM_SETTINGS):
                raise XingshiAccessDenied("xingshi.formal.permission_denied")
            request = {key: value for key, value in arguments.items() if key != "action"}
            driver = self.host._formal_automatic
            if driver is None:
                from mobile_formal_automatic import MobileOrganizerSqliteStore
                views = ((self.host,) if self.host.namespace_registry is None else
                         tuple(self.host.cognition_view(scope) for scope in self.host.cognition_scopes))
                stores = [MobileOrganizerSqliteStore(view) for view in views]
                selected = [store for store in stores if any(plan["plan_id"] == request["plan_id"] for plan in store.plans())]
                if len(selected) != 1:
                    raise XingshiAccessDenied("mobile.xingshi_restore.plan_scope_not_owned")
                plan = selected[0].recover_failed_plan(**request)
            else:
                plan = driver.recover_failed_plan(**request)
            return {"action": "recover_plan", "operation": "xingshi.organizer.plan.recover",
                "plan": plan, "execution_reused": False, "new_run_required": True}
        payload = _normalize_gateway_payload(XINGSHI_FORMAL_RUN_ONCE_OPERATION, arguments)
        response = self.host.run_formal_from_tool(payload, context)
        resolved = _validate_formal_run_response(response, payload)
        if resolved.get("action") == "status":
            resolved = {**resolved, "automatic_plans": _organizer_projection(self.host)}
        receipt = resolved.get("run") if resolved.get("action") == "status" else resolved
        if isinstance(receipt, dict) and isinstance(receipt.get("run_id"), str) and isinstance(receipt.get("job_id"), str):
            # A real validated receipt is a scheduling fact, never authority.
            self.host.app.runtime.register_formal_task_dependency(context.run_id,
                FormalTaskReference(receipt["run_id"], receipt["job_id"]),
                generation=context.runtime_generation)
        return resolved


def formal_run_registrations(host, original_registrations):
    items = tuple(item for item in original_registrations
                  if item.definition.capability_id == "beichen.xingshi.run_formal")
    if len(items) != 1:
        raise RuntimeError("mobile.formal.gateway_definition_contract_changed")
    item = items[0]
    schema = deepcopy(item.definition.input_schema)
    schema["properties"]["source_selection"]["description"] = (
        "Use exact queried source IDs and the configured source-selection rules. "
        "Default month/year sources are weekly/monthly records; memory queries and existing "
        "period_reflection_v2 host rules remain available. Backup is unavailable.")
    description = formal_run_description(item.definition.description).replace(
        "月/年任务仍采用周记/月记来源而非原始记忆。",
        "默认月来源周记、年来源月记；可查询记忆，并沿当前宿主 period_reflection_v2 来源规则执行。")
    description += " Android 当前月备份未迁移，返回明确不可用；受理后原单一 Runner 会先运行子任务，再恢复父账本，不得重复提交。"
    description += (
        " Android adds action=recover_plan for explicit informed rescheduling only: first read action=status "
        "automatic_plans.failed_plans, inspect exact failure/effects and source progress, then supply plan_id, "
        "expected_error_code and expected_updated_at_unix_ms unchanged. It reopens that same dependency "
        "position; later native admission creates a new lease, generation, job and Run, never the old execution. "
        "A running/uncertain checkpoint cannot be recovered by this action. Android has no desktop default-repair "
        "port; use only currently registered tools, not repair instructions from a desktop notice.")
    output = deepcopy(item.definition.output_schema)
    output["oneOf"].append(_RECOVER_PLAN_OUTPUT)
    status_output = next(branch for branch in output["oneOf"] if "automatic_plans" not in branch.get("properties", {})
        and branch.get("properties", {}).get("action", {}).get("const") == "status")
    status_output["properties"]["automatic_plans"] = {"type": "object"}
    status_output["required"].append("automatic_plans")
    return (replace(item, definition=item.definition.model_copy(update={
        "description": description, "input_schema": {"type": "object", "oneOf": [schema, _RECOVER_PLAN_SCHEMA]},
        "output_schema": output}), handler=_FormalRunHandler(host)),)
