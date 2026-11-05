"""Manual management of the original system tasks and durable free plans."""

from __future__ import annotations

import json

from core.beichen_hub.governance.contracts import HardPermission
from mobile_identity import MobileIdentityError
from mobile_persona_commands import MobilePersonaCommandError, _binding
from xingshi_contracts import XingshiAccessDenied


OPERATIONS = frozenset({"snapshot", "detail", "system_update", "policy_update", "free_disable", "free_delete"})


class MobileAutomationError(RuntimeError):
    def __init__(self, code, *, outcome_unknown=False):
        self.code, self.outcome_unknown = code, outcome_unknown
        super().__init__(code)


def _invalid():
    raise MobileAutomationError("mobile.automation.request_invalid")


def _keys(payload, required=(), optional=()):
    if not isinstance(payload, dict) or not set(required) <= set(payload) or set(payload) - set(required) - set(optional):
        _invalid()


def _identifier(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 200 or value.strip() != value or any(ord(ch) < 32 for ch in value):
        _invalid()
    return value


def _same(left, right):
    return json.dumps(left, sort_keys=True, ensure_ascii=False, allow_nan=False) == json.dumps(
        right, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _request(operation, payload):
    if operation not in OPERATIONS:
        raise MobileAutomationError("mobile.automation.operation_unavailable")
    if not isinstance(payload, dict):
        _invalid()
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    if len(raw.encode("utf-8")) > 4 * 1024 * 1024:
        _invalid()
    payload = json.loads(raw)
    if operation == "snapshot":
        _keys(payload, optional=("board", "page", "page_size"))
        payload = {"board": "system", "page": 1, "page_size": 20, **payload}
        if payload["board"] not in {"system", "free"} or any(type(payload[k]) is not int or payload[k] < 1
                                                             for k in ("page", "page_size")):
            _invalid()
        if payload["page_size"] > 100:
            _invalid()
    elif operation == "detail":
        _keys(payload, ("board", "id"))
        if payload["board"] not in {"system", "free"}:
            _invalid()
        _identifier(payload["id"])
    elif operation == "system_update":
        _keys(payload, ("task_id", "expected_settings", "settings"))
        _identifier(payload["task_id"])
        if not isinstance(payload["expected_settings"], dict) or not isinstance(payload["settings"], dict):
            _invalid()
    elif operation == "policy_update":
        _keys(payload, ("expected_policy", "allow_non_core_admin_requests"))
        if type(payload["allow_non_core_admin_requests"]) is not bool or not isinstance(payload["expected_policy"], dict):
            _invalid()
    else:
        _keys(payload, ("schedule_id", "expected_definition"))
        _identifier(payload["schedule_id"])
        if not isinstance(payload["expected_definition"], dict):
            _invalid()
    return payload


def _system(app, task_id):
    item = next((item for item in app._system_automation_tasks() if item["task_id"] == task_id), None)
    if item is None:
        raise MobileAutomationError("mobile.automation.task_unavailable")
    return item


def _free(app, schedule_id):
    task = app.schedule_service._repository.get(schedule_id)
    occurrence = app.schedule_service.latest_occurrences([schedule_id]).get(schedule_id)
    item = app._scheduled_task_payload(task, occurrence)
    if item["is_free_plan"] is not True:
        raise MobileAutomationError("mobile.automation.not_free_plan")
    return task, item


def _detail(app, board, task_id):
    if board == "system":
        return {"board": board, "item": _system(app, task_id)}
    task, item = _free(app, task_id)
    return {"board": board, "item": item, "definition": task.model_dump(mode="json")}


def _authorize(host, content, permission):
    content._mobile_barrier._validate()
    host.governance.authorize(host.scope, action="governance.persona")
    if permission is not None:
        allowed = host.governance.authorize_current(host.governance.status()["person_id"], permission)
        if allowed.get("allowed") is not True:
            raise XingshiAccessDenied()


def _idle(owner):
    if not owner._managed_mutation_allowed() or owner._automatic_activity_count() != 0:
        raise MobileAutomationError("mobile.automation.execution_busy")


def invoke_automation(owner, operation, payload):
    effect_started = False
    try:
        payload = _request(operation, payload)
        host, repository, content = _binding(owner)
        permission = (HardPermission.SYSTEM_SETTINGS if operation in {"system_update", "policy_update"} else
                      HardPermission.AUTOMATION_MANAGE if operation in {"free_disable", "free_delete"} else None)
        rearm = False
        with host.identity.authenticated_operation(repository._scope):
            _authorize(host, content, permission)
            app = owner.app
            with app._automation_settings_lock:
                if operation == "snapshot":
                    result = app.automation_payload(**payload)
                elif operation == "detail":
                    result = _detail(app, payload["board"], payload["id"])
                else:
                    _idle(owner)
                    if operation == "system_update":
                        task_id = payload["task_id"]
                        before = _system(app, task_id).get("editable_settings", {})
                        if not _same(before, payload["expected_settings"]):
                            raise MobileAutomationError("mobile.automation.snapshot_conflict")
                        settings = app._validated_automation_settings(task_id, payload["settings"])
                        previous = app._load_automation_settings(strict=True)
                        effect_started = True
                        app._write_automation_settings({**previous, task_id: settings})
                        try:
                            app._set_automation_task_config(task_id, settings, restart=False)
                        except Exception as activation_error:
                            try:
                                app._write_automation_settings(previous)
                                app._set_automation_task_config(task_id, before, restart=False)
                            except Exception as rollback_error:
                                raise MobileAutomationError("mobile.automation.settings_recovery_unknown",
                                                            outcome_unknown=True) from rollback_error
                            effect_started = False
                            raise MobileAutomationError("mobile.automation.settings_restored") from activation_error
                        app.automation_registry.reset_failures(task_id)
                        result = {"applied": True, "operation": operation,
                                  "detail": _detail(app, "system", task_id)}
                        if not _same(result["detail"]["item"].get("editable_settings", {}), settings):
                            raise MobileAutomationError("mobile.automation.readback_unknown", outcome_unknown=True)
                        rearm = True
                    elif operation == "policy_update":
                        if not _same(app.free_plan_request_policy(), payload["expected_policy"]):
                            raise MobileAutomationError("mobile.automation.snapshot_conflict")
                        effect_started = True
                        policy = app.set_free_plan_request_policy(payload["allow_non_core_admin_requests"])
                        if policy["allow_non_core_admin_requests"] is not payload["allow_non_core_admin_requests"]:
                            raise MobileAutomationError("mobile.automation.readback_unknown", outcome_unknown=True)
                        result = {"applied": True, "operation": operation, "policy": policy}
                        rearm = True
                    else:
                        schedule_id = payload["schedule_id"]
                        task, _item = _free(app, schedule_id)
                        if not _same(task.model_dump(mode="json"), payload["expected_definition"]):
                            raise MobileAutomationError("mobile.automation.snapshot_conflict")
                        effect_started = True
                        if operation == "free_disable":
                            app.disable_schedule(schedule_id)
                        else:
                            app.delete_schedule(schedule_id)
                        result = {"applied": True, "operation": operation,
                                  "detail": _detail(app, "free", schedule_id),
                                  "alarm_error": app.schedule_service.last_alarm_error}
                        before_status = task.status.value
                        expected_status = ("cancelled" if before_status == "active" else before_status) if operation == "free_disable" else "deleted"
                        if result["detail"]["item"]["status"] != expected_status:
                            raise MobileAutomationError("mobile.automation.readback_unknown", outcome_unknown=True)
                        result["changed"] = not _same(task.model_dump(mode="json"), result["detail"]["definition"])
                _authorize(host, content, permission)
        if rearm:
            # Service cancel/delete already rearm once; no callback wait under SQL/content locks.
            try:
                owner.automatic_tasks_rearm()
                result["alarm_error"] = None
            except Exception as error:
                result["alarm_error"] = type(error).__name__
        with host.identity.authenticated_operation(repository._scope):
            _authorize(host, content, permission)
        return result
    except MobileAutomationError:
        raise
    except (MobileIdentityError, MobilePersonaCommandError, XingshiAccessDenied) as error:
        raise MobileAutomationError("mobile.automation.authorization_failed", outcome_unknown=effect_started) from error
    except (ValueError, TypeError, KeyError) as error:
        raise MobileAutomationError("mobile.automation.request_invalid", outcome_unknown=effect_started) from error
    except Exception as error:
        raise MobileAutomationError("mobile.automation.operation_unknown", outcome_unknown=effect_started) from error
