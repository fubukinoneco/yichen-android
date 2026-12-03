"""Project the current Run's ledger into its ordinary native model request."""
from __future__ import annotations

import json

from core.beichen_hub.connectors.native import (
    NATIVE_CONNECTOR_ID, NATIVE_RUNTIME_ADAPTER, NATIVE_RUNTIME_INSTANCE_ID,
)
from core.beichen_hub.contracts import ActorKind, EventType, FrozenPromptContext, PromptModuleId, SessionScope
from core.beichen_hub.lifecycle_budget import BudgetSegment
from core.beichen_hub.processor import RunContext
from core.beichen_hub.responsibility.config import ResponsibilityConfig
from core.beichen_hub.responsibility.contracts import BudgetMeteringState, BudgetOwnerKind


SOURCE = "runtime:android.run_budget.v1"
_OPEN = "[android_run_budget]"
_CLOSE = "[/android_run_budget]"
_DEFAULT_INITIAL_GRANT = ResponsibilityConfig().initial_grant()
_COMPACT_GUIDANCE = (
    "Pre-reservation Run ledger. Account balance is not usable grant headroom or permission; "
    "the host checks reservation and renewal, and omitted dimensions do not prove zero use."
)
_GUIDANCE = (
    "This Run's host ledger before reserving this model request. Account balance is not usable "
    "grant headroom, a model context limit, or permission. Selected grant amounts are original "
    "amounts, not the remaining amount or the latest renewal decision. Missing hard limits are "
    "unset; missing metering dimensions do not prove zero usage. The host still checks reservation "
    "and renewal. When tight, reuse valid evidence and prioritize necessary work or a useful "
    "conclusion. Do not assume renewal or repeat calls to obtain it. Do not turn these internal "
    "figures into unsolicited status messages or monetary cost estimates."
)


def _is_native_input(event):
    return (event.source.adapter == NATIVE_RUNTIME_ADAPTER
            and event.source.instance_id == NATIVE_RUNTIME_INSTANCE_ID
            and event.source.module_id == NATIVE_CONNECTOR_ID
            and event.direct_user_interaction and event.actor.kind == ActorKind.USER
            and event.session.scope == SessionScope.DIRECT
            and event.source.metadata.get("mobile_workspace") is None
            and event.source.metadata.get("context_policy") != "formal_input_only"
            and event.source.metadata.get("tool_policy") != "formal_no_tools"
            and event.metadata.get("beichen_agent_task_feedback") is not True)


def project_run_budget(manager, frozen: FrozenPromptContext, context: RunContext,
                       segment: BudgetSegment | None, *, first_invocation: bool = False) -> FrozenPromptContext:
    if (segment is None or frozen.formal_input_only or frozen.formal_task_continuation
            or frozen.auxiliary_attention or any("runtime:authorized_self_repair" in module.sources
                for module in frozen.modules)):
        return frozen
    run_id = context.run_state.run_id
    account, grant = segment.account, segment.grant
    if (frozen.run_id != run_id or segment.run_id != run_id or grant.run_id != run_id
            or account.owner_kind != BudgetOwnerKind.RUN or account.owner_id != run_id
            or grant.account_id != account.account_id):
        return frozen
    root, trigger = context.root_event, context.trigger_event
    target = root.reply_target
    if (frozen.root_event_id != root.event_id or frozen.trigger_event_id != trigger.event_id
            or root.event_type != EventType.MESSAGE or not _is_native_input(root)
            or target is None or target.adapter != NATIVE_RUNTIME_ADAPTER
            or target.instance_id != NATIVE_RUNTIME_INSTANCE_ID
            or target.address.get("session_id") != root.session.session_id):
        return frozen
    if trigger.event_id != root.event_id and (
            trigger.event_type != EventType.INTERACTION_RESPONSE or not _is_native_input(trigger)
            or trigger.payload.run_id != run_id or trigger.actor.external_id != root.actor.external_id
            or trigger.session.session_id != root.session.session_id):
        return frozen

    for index, module in enumerate(frozen.modules):
        if module.module_id != PromptModuleId.TASK_CONTEXT or "event:trusted_fields" not in module.sources:
            continue
        if SOURCE in module.sources:
            return frozen
        balance = {dimension: max(0, amount - account.reserved.get(dimension, 0)
            - account.consumed.get(dimension, 0)) for dimension, amount in account.granted.items()}
        ledger = {"metering_state": account.metering_state.value, "account_balance": balance}
        # Only a clean initial grant at least as ample as the normal defaults
        # gets the short form; never infer remaining grant from account totals.
        compact = (first_invocation and trigger.event_id == root.event_id
            and root.source.metadata.get("reply_policy") not in {"no_reply", "silent_task"}
            and account.metering_state != BudgetMeteringState.NOT_METERED
            and grant.renewal_id is None and account.granted == grant.amounts
            and not account.hard_limits and account.no_progress_windows == 0
            and not any(account.reserved.values()) and not any(account.consumed.values())
            and not any(account.overrun.values())
            and all(balance.get(dimension, 0) >= baseline for dimension, baseline in _DEFAULT_INITIAL_GRANT.items()))
        if not compact:
            ledger.update(account_granted=account.granted, account_reserved=account.reserved,
                account_consumed=account.consumed, hard_limits=account.hard_limits,
                selected_grant_amounts=grant.amounts)
        payload = json.dumps(ledger, sort_keys=True, separators=(",", ":"))
        guidance = _COMPACT_GUIDANCE if compact else _GUIDANCE
        content = f"{module.rendered_content}\n\n{guidance}\n{_OPEN}\n{payload}\n{_CLOSE}"
        modules = list(frozen.modules)
        modules[index] = module.model_copy(update={"rendered_content": content,
            "rendered_block": manager._module_block(module.module_id, content),
            "content_hash": manager._hash_text(content), "sources": [*module.sources, SOURCE]})
        system, user = frozen.fixed_messages
        system = system.model_copy(update={"content": [system.content[0].model_copy(update={
            "text": "\n\n".join(item.rendered_block for item in modules)}), *system.content[1:]]})
        return manager._seal_frozen_context(FrozenPromptContext.model_validate(frozen.model_copy(update={
            "modules": modules, "fixed_messages": [system, user], "source_fingerprint": None})))
    return frozen
