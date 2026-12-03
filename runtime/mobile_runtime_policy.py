"""Manual projection of the original Module01 runtime policy, not persona content."""
from __future__ import annotations

import json
from uuid import uuid4

from pydantic import ValidationError

from core.beichen_hub.application import Module01RuntimeRevisionConflict
from core.beichen_hub.governance.contracts import HardPermission
from mobile_identity import MobileIdentityError
from mobile_persona_commands import MobilePersonaCommandError, _binding
from xingshi_contracts import XingshiAccessDenied


DIMENSIONS = ("model_invocations", "model_input_tokens", "model_output_tokens",
              "tool_calls", "tool_active_milliseconds", "active_milliseconds",
              "retries", "proactive_contacts")
CONTEXT = frozenset({"max_context_tokens", "reserved_output_tokens",
                     "max_transcript_bytes", "compaction_target_ratio"})
EMERGENCY = frozenset({"max_active_seconds", "interaction_timeout_seconds",
                      "max_consecutive_failed_tool_batches", "crash_loop_fuse_count",
                      "default_hard_limits", "default_wait_review_milliseconds"})
UPDATE_FIELDS = {"expected_revision", "context_limits", "soft_budget",
                 "emergency_boundaries", "conversation_debug", "reset_defaults"}


class MobileRuntimePolicyError(RuntimeError):
    def __init__(self, code, *, outcome_unknown=False):
        self.code, self.outcome_unknown = code, outcome_unknown
        super().__init__(code)


def _object(value, allowed):
    if not isinstance(value, dict) or set(value) - allowed:
        raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
    return value


def _updates(payload):
    _object(payload, UPDATE_FIELDS)
    if type(payload.get("expected_revision")) is not int or payload["expected_revision"] < 0:
        raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
    if "reset_defaults" in payload:
        if payload["reset_defaults"] is not True or set(payload) != {"expected_revision", "reset_defaults"}:
            raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
        from core.beichen_hub.agent import AgentConfig
        from core.beichen_hub.responsibility import ResponsibilityConfig
        from mobile_runtime_settings import DEFAULT_ANDROID_CONTEXT_TOKENS, MobileRuntimeHubSettingsStore
        agent = AgentConfig(max_context_tokens=DEFAULT_ANDROID_CONTEXT_TOKENS)
        budget = ResponsibilityConfig()
        return ({key: getattr(agent, key) for key in MobileRuntimeHubSettingsStore.MODULE01_AGENT_FIELDS},
                {key: getattr(budget, key) for key in MobileRuntimeHubSettingsStore.MODULE01_RESPONSIBILITY_FIELDS},
                {"cot_enabled": False})
    context = _object(payload.get("context_limits", {}), CONTEXT)
    soft = _object(payload.get("soft_budget", {}), {"initial", "renewal", "no_progress_review_windows"})
    emergency = _object(payload.get("emergency_boundaries", {}), EMERGENCY)
    debug = _object(payload.get("conversation_debug", {}), {"cot_enabled"})
    if "cot_enabled" in debug and type(debug["cot_enabled"]) is not bool:
        raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
    initial = _object(soft.get("initial", {}), set(DIMENSIONS))
    renewal = _object(soft.get("renewal", {}), set(DIMENSIONS))
    hard = emergency.get("default_hard_limits")
    if hard is not None:
        _object(hard, set(DIMENSIONS))
    agent = {**context, **{key: emergency[key] for key in (
        "max_active_seconds", "interaction_timeout_seconds", "max_consecutive_failed_tool_batches")
        if key in emergency}}
    responsibility = {**{"initial_" + key: value for key, value in initial.items()},
                      **{"renewal_" + key: value for key, value in renewal.items()}}
    if "no_progress_review_windows" in soft:
        responsibility["no_progress_review_windows"] = soft["no_progress_review_windows"]
    for key in ("crash_loop_fuse_count", "default_hard_limits", "default_wait_review_milliseconds"):
        if key in emergency:
            responsibility[key] = emergency[key]
    for key, value in agent.items():
        if key in {"compaction_target_ratio", "max_active_seconds", "interaction_timeout_seconds"}:
            valid = type(value) in {int, float}
        else:
            valid = type(value) is int
        if not valid:
            raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
    for key, value in responsibility.items():
        if key == "default_hard_limits":
            valid = isinstance(value, dict) and all(type(item) is int for item in value.values())
        else:
            valid = type(value) is int or (key == "default_wait_review_milliseconds" and value is None)
        if not valid:
            raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
    if not agent and not responsibility and not debug:
        raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
    return agent, responsibility, debug


def project_runtime_policy(value):
    agent, budget = value.agent, value.responsibility
    return {"schema_version": value.schema_version, "revision": value.revision,
        "conversation_debug": value.conversation_debug.model_dump(mode="json"),
        "effective_boundary": {"agent": "next_safe_boundary",
            "responsibility": "new_authorizations_and_renewals",
            "existing_accounts_rewritten": False, "existing_reservations_rewritten": False},
        "context_limits": {**{key: getattr(agent, key) for key in CONTEXT},
            "max_input_tokens": agent.max_context_tokens - agent.reserved_output_tokens,
            "dynamic_history_limit": None},
        "soft_budget": {"initial": budget.initial_grant(), "renewal": budget.renewal_grant(),
            "no_progress_review_windows": budget.no_progress_review_windows},
        "emergency_boundaries": {"max_active_seconds": agent.max_active_seconds,
            "interaction_timeout_seconds": agent.interaction_timeout_seconds,
            "max_consecutive_failed_tool_batches": agent.max_consecutive_failed_tool_batches,
            "crash_loop_fuse_count": budget.crash_loop_fuse_count,
            "default_hard_limits": {str(key): item for key, item in budget.default_hard_limits.items()},
            "default_wait_review_milliseconds": budget.default_wait_review_milliseconds}}


def invoke_runtime_policy(owner, operation, payload):
    effect_started = False
    try:
        if operation not in {"snapshot", "update", "conversation_debug"}:
            raise MobileRuntimePolicyError("mobile.runtime_policy.operation_unavailable")
        allowed = ({"session_id", "run_ids"} if operation == "conversation_debug" else
            set() if operation == "snapshot" else UPDATE_FIELDS)
        _object(payload, allowed)
        raw = json.dumps(payload, allow_nan=False, ensure_ascii=False)
        if len(raw.encode("utf-8")) > 16384:
            raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid")
        payload = json.loads(raw)
        if operation == "conversation_debug":
            from mobile_conversation_debug import read_conversation_debug
            return read_conversation_debug(owner, payload)
        updates = _updates(payload) if operation == "update" else None
        host, repository, content = _binding(owner)
        with host.identity.authenticated_operation(repository._scope):
            content._mobile_barrier._validate()
            host.governance.authorize(host.scope, action="system.settings")
            permission = host.governance.authorize_current(
                host.governance.status()["person_id"], HardPermission.SYSTEM_SETTINGS)
            if permission.get("allowed") is not True:
                raise XingshiAccessDenied()
            if operation == "snapshot":
                return project_runtime_policy(owner.app.module01_runtime_settings())
            effect_started = True
            if updates[2]:
                from mobile_runtime_settings import update_mobile_runtime_policy
                value = update_mobile_runtime_policy(owner.app, expected_revision=payload["expected_revision"],
                    agent_updates=updates[0], responsibility_updates=updates[1], conversation_debug_updates=updates[2])
            else:
                value = owner.app.update_module01_runtime_policy(expected_revision=payload["expected_revision"],
                    agent_updates=updates[0], responsibility_updates=updates[1])
            content._mobile_barrier._validate()
            return {"receipt": {"receipt_id": "module01-setting-" + uuid4().hex,
                "action": "update_runtime_policy", "accepted": True,
                "expected_revision": payload["expected_revision"], "actual_revision": value.revision},
                "settings": project_runtime_policy(value)}
    except MobileRuntimePolicyError:
        raise
    except Module01RuntimeRevisionConflict as error:
        raise MobileRuntimePolicyError("mobile.runtime_policy.revision_conflict") from error
    except (MobileIdentityError, MobilePersonaCommandError, XingshiAccessDenied) as error:
        raise MobileRuntimePolicyError("mobile.runtime_policy.authorization_failed",
                                       outcome_unknown=effect_started) from error
    except ValidationError as error:
        raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid") from error
    except (ValueError, TypeError) as error:
        raise MobileRuntimePolicyError("mobile.runtime_policy.request_invalid",
                                       outcome_unknown=effect_started) from error
    except Exception as error:
        raise MobileRuntimePolicyError("mobile.runtime_policy.operation_unknown",
                                       outcome_unknown=effect_started) from error
