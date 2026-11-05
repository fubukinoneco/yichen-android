from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .contracts import (
    CapabilityDefinition,
    CapabilityPolicyDecision,
    CapabilityPolicyOutcome,
    ToolExecutionRequest,
)
from .capabilities.policy import CapabilityPolicy
from .capabilities.provider import GovernanceCallerBinding, ToolExecutionContext
from .governance.contracts import HardPermission
from .recovery.self_repair_policy import (
    RecoveryStateProvider,
    SELF_REPAIR_PROBE,
    active_self_repair_state,
    is_self_repair_capability,
    self_repair_event_activation,
)


# Free plans are authored and executed by Beichen.  The human who suggested a
# plan remains audit context, never an authority that can be borrowed later.
# This is used only to select the correct hard-effect authorizer for an
# internally scheduled action; it is not a speaker-role capability allowlist.
BEICHEN_OWNED_AUTOMATION_CAPABILITIES = {
    "beichen.schedule.create",
    "beichen.schedule.cancel",
    "beichen.schedule.update",
    "beichen.schedule.delete",
}


class BeichenAuthorizationCapabilityPolicy:
    def __init__(
        self,
        *,
        delegate: CapabilityPolicy | None = None,
        effect_authorizer: Callable[
            [GovernanceCallerBinding, HardPermission], Any
        ]
        | None = None,
        beichen_effect_authorizer: Callable[[HardPermission], Any]
        | None = None,
        recovery_state_provider: RecoveryStateProvider | None = None,
    ) -> None:
        self._delegate = delegate
        self._effect_authorizer = effect_authorizer
        self._beichen_effect_authorizer = beichen_effect_authorizer
        self._recovery_state_provider = recovery_state_provider

    def evaluate(
        self,
        request: ToolExecutionRequest,
        definition: CapabilityDefinition,
        context: ToolExecutionContext,
    ) -> CapabilityPolicyDecision:
        self_repair = active_self_repair_state(self._recovery_state_provider)
        event_activation = self_repair_event_activation(
            getattr(context, "root_event", None)
        )
        if event_activation is not None and (
            self_repair is None or event_activation != self_repair["activation_id"]
        ):
            return _deny(
                "beichen_self_repair_activation_expired",
                "This self-repair activation is no longer current.",
            )
        if self_repair is not None:
            if (
                not is_self_repair_capability(definition)
                or request.capability_id != definition.capability_id
                or request.llm_name != definition.llm_name
                or (
                    request.arguments != {}
                    if definition.capability_id == SELF_REPAIR_PROBE
                    else (
                        set(request.arguments) != {"effect_confirmed"}
                        or request.arguments.get("effect_confirmed") is not True
                    )
                )
            ):
                return _deny(
                    "beichen_self_repair_capability_denied",
                    "Active self-repair permits only the fixed basic-store probe and recovery.",
                )
            # Entering the owner-controlled recovery state already authorizes
            # this fixed operation. It never confers a governance/admin role.
            if self._delegate is not None:
                return self._delegate.evaluate(request, definition, context)
            return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.ALLOW)
        if definition.capability_id == "beichen.personality.update":
            return _deny(
                "beichen_personality_governance_required",
                "Personality changes require the immutable proposal and vote workflow.",
            )
        hard_permission = _hard_permission(definition)
        if hard_permission is not None:
            beichen_owned = _uses_beichen_automation_authority(
                context,
                definition,
            )
            binding = getattr(context, "governance_caller_binding", None)
            authorizer_unavailable = (
                self._beichen_effect_authorizer is None
                if beichen_owned
                else binding is None or self._effect_authorizer is None
            )
            if authorizer_unavailable:
                return _deny(
                    "beichen_governance_authorization_unavailable",
                    "Current governance authority could not be verified.",
                )
            else:
                try:
                    if beichen_owned:
                        assert self._beichen_effect_authorizer is not None
                        effect_decision = self._beichen_effect_authorizer(
                            hard_permission
                        )
                    else:
                        assert binding is not None
                        assert self._effect_authorizer is not None
                        effect_decision = self._effect_authorizer(
                            binding,
                            hard_permission,
                        )
                except Exception:
                    return _deny(
                        "beichen_governance_authorization_unavailable",
                        "Current governance authority could not be verified.",
                    )
                if not _effect_decision_allowed(effect_decision):
                    return _deny(
                        _effect_decision_text(
                            effect_decision,
                            "code",
                            "beichen_governance_effect_denied",
                        ),
                        _effect_decision_text(
                            effect_decision,
                            "reason",
                            "Current governance authority denied this effect.",
                        ),
                    )
        # The current speaker is not the owner of this capability surface.
        # Connector reply_policy may suppress a reply, but it must not hide
        # Beichen's tools or block ordinary tool/protocol execution. Genuine
        # side effects were checked above through their canonical action.
        if self._delegate is None:
            return CapabilityPolicyDecision(
                outcome=CapabilityPolicyOutcome.ALLOW
            )
        return self._delegate.evaluate(request, definition, context)

def _hard_permission(
    definition: CapabilityDefinition,
) -> HardPermission | None:
    action_ref = definition.canonical_action_ref
    if action_ref is None:
        return None
    try:
        return HardPermission(action_ref)
    except ValueError:
        return None


def _uses_beichen_automation_authority(
    context: ToolExecutionContext,
    definition: CapabilityDefinition,
) -> bool:
    if definition.capability_id in BEICHEN_OWNED_AUTOMATION_CAPABILITIES:
        return True
    return _trusted_beichen_automation_context(context)


def _trusted_beichen_automation_context(context: ToolExecutionContext) -> bool:
    event = getattr(context, "root_event", None)
    if event is None:
        return False
    metadata = getattr(event, "metadata", None)
    source = getattr(event, "source", None)
    actor = getattr(event, "actor", None)
    session = getattr(event, "session", None)
    return (
        isinstance(metadata, dict)
        and metadata.get("trusted_internal_event") is True
        and metadata.get("beichen_automation_task") is True
        and getattr(source, "adapter", None) == "beichen_internal"
        and getattr(source, "module_id", None) == "beichen.automation"
        and getattr(getattr(actor, "kind", None), "value", None) == "service"
        and getattr(getattr(session, "scope", None), "value", None) == "internal"
    )


def _effect_decision_allowed(decision: Any) -> bool:
    if isinstance(decision, bool):
        return decision
    return getattr(decision, "allowed", False) is True


def _effect_decision_text(
    decision: Any,
    field: str,
    fallback: str,
) -> str:
    value = getattr(decision, field, None)
    return value if isinstance(value, str) and value.strip() else fallback


def _deny(code: str, message: str) -> CapabilityPolicyDecision:
    return CapabilityPolicyDecision(
        outcome=CapabilityPolicyOutcome.DENY,
        code=code,
        message=message,
    )
