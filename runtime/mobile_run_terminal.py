"""Bounded terminal outcome labels for Android's native conversation status."""
from __future__ import annotations

from pydantic import ValidationError

from core.beichen_hub.contracts import HubResponseKind, HubRunStatus, ModelFailureDiagnostic, ResponseErrorItem
from core.beichen_hub.errors import (
    HUB_AGENT_ACTIVE_TIME_EXCEEDED,
    HUB_AGENT_MODEL_BUDGET_EXCEEDED,
    HUB_AGENT_MODEL_FAILED,
    HUB_AGENT_MODEL_INVOCATION_UNCERTAIN,
    HUB_AGENT_TOOL_BUDGET_EXCEEDED,
    HUB_AGENT_TOOL_FAILURE_LIMIT,
    HUB_AGENT_TRANSCRIPT_LIMIT,
    HUB_CAPABILITY_EXECUTION_TIMEOUT,
    HUB_CAPABILITY_EXECUTION_UNCERTAIN,
    HUB_INTERACTION_EXPIRED,
    HUB_LLM_INVOCATION_TIMEOUT,
)
from core.beichen_hub.run_repository import RunRecord, is_native_default_run


_TIMEOUT_REASONS = {
    HUB_INTERACTION_EXPIRED: "interaction_expired",
    HUB_LLM_INVOCATION_TIMEOUT: "model_invocation_timeout",
    HUB_AGENT_MODEL_BUDGET_EXCEEDED: "budget_limit",
    HUB_AGENT_TOOL_BUDGET_EXCEEDED: "budget_limit",
    HUB_AGENT_ACTIVE_TIME_EXCEEDED: "active_time_limit",
    HUB_CAPABILITY_EXECUTION_TIMEOUT: "tool_timeout",
    HUB_AGENT_TOOL_FAILURE_LIMIT: "tool_failure_limit",
    HUB_AGENT_TRANSCRIPT_LIMIT: "transcript_limit",
}


def native_run_terminal_reason(record: RunRecord) -> str | None:
    status = record.state.status
    if status not in (HubRunStatus.TIMED_OUT, HubRunStatus.FAILED) or not is_native_default_run(record):
        return None
    # TIMED_OUT has no failure_code. Its original terminal intent is atomic
    # with the state and still available independently of outbox delivery.
    intent = record.terminal_response_intent
    if (intent is None or intent.kind != HubResponseKind.ERROR
            or len(intent.items) != 1 or not isinstance(intent.items[0], ResponseErrorItem)):
        return None
    code = intent.items[0].code
    if status == HubRunStatus.TIMED_OUT:
        return _TIMEOUT_REASONS.get(code)
    if code != record.state.failure_code:
        return None
    if code in (HUB_AGENT_MODEL_INVOCATION_UNCERTAIN, HUB_CAPABILITY_EXECUTION_UNCERTAIN):
        return "outcome_uncertain"
    if code != HUB_AGENT_MODEL_FAILED:
        return None

    try:
        diagnostic = ModelFailureDiagnostic.model_validate(intent.metadata.get("model_failure_diagnostic"))
    except ValidationError:
        return None
    if not diagnostic.task_failed_observed:
        return None
    if diagnostic.error_module == "REMOTE":
        return "model_channel_failure"
    if diagnostic.error_code == "QUEUE-003" and diagnostic.timeout_subtype is not None:
        if diagnostic.timeout_subtype in ("connect", "read", "write"):
            return "model_channel_timeout"
        return "model_invocation_timeout"
    return None
