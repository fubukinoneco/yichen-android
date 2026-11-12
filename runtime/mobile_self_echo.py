"""Project only the host-resolved Beichen software identity."""
from __future__ import annotations

from contextvars import ContextVar
from functools import wraps
import json

from core.beichen_hub.command_router import CommandRoutingProcessor
from core.beichen_hub.governance.contracts import STRANGER_GROUP_ID
from core.beichen_hub.information_control.contracts import (
    GovernanceProjection, ProjectionEvidence, ProjectionStatus,
)
from core.beichen_hub.information_control.host_projection import (
    HostGovernanceProjectionPort, HostIdentityProjectionPort,
)
from xingshi_self_identity import BEICHEN_SELF_PERSON_ID, SELF_DISPLAY_NAME, SELF_IDENTITY_GUIDANCE


_SELF_PROMPT_IDENTITY = ContextVar("android_self_prompt_identity", default=None)


def is_beichen_self_identity(identity):
    profile = identity.person_profile
    return (identity.status == ProjectionStatus.RESOLVED
            and identity.canonical_subject_id == BEICHEN_SELF_PERSON_ID
            and identity.permission_group_id == STRANGER_GROUP_ID
            and profile is not None and profile.record_id == BEICHEN_SELF_PERSON_ID
            and profile.person_id == BEICHEN_SELF_PERSON_ID)


class MobileIdentityProjectionPort(HostIdentityProjectionPort):
    def resolve_identity(self, request):
        identity = super().resolve_identity(request)
        if is_beichen_self_identity(identity):
            return identity.model_copy(update={"canonical_display_name": SELF_DISPLAY_NAME})
        return identity


class MobileGovernanceProjectionPort(HostGovernanceProjectionPort):
    def project_governance(self, request):
        if request.identity.canonical_subject_id == BEICHEN_SELF_PERSON_ID:
            return GovernanceProjection(status=ProjectionStatus.NOT_REQUESTED,
                revision="android.beichen-self:not-human:v1", evidence=(ProjectionEvidence(
                    provider="android.beichen-self", evidence_id="self-not-governance-eligible"),))
        return super().project_governance(request)


def install_self_prompt_context(manager):
    original = manager.freeze

    @wraps(original)
    def freeze(**kwargs):
        information = kwargs.get("current_information")
        identity = information.identity if information is not None else None
        token = _SELF_PROMPT_IDENTITY.set(identity if identity is not None
            and is_beichen_self_identity(identity) else None)
        try:
            return original(**kwargs)
        finally:
            _SELF_PROMPT_IDENTITY.reset(token)

    manager.freeze = freeze


def project_self_task_context(content):
    identity = _SELF_PROMPT_IDENTITY.get()
    if identity is None:
        return content
    # The original task context ends with a single JSON line of trusted runtime facts.
    speaker, separator, runtime_facts = content.rpartition("\n")
    if not separator or not speaker or not runtime_facts.startswith("{"):
        return content
    profile = identity.person_profile
    aliases = list(dict.fromkeys(alias for details in profile.channel_identities.values()
        for alias in details.nicknames))
    details = json.dumps({"person_id": profile.person_id,
        "\u8bbe\u7f6e\u540d\u79f0": profile.objective_identity_attributes.get("display_name", SELF_DISPLAY_NAME),
        "\u522b\u4eba\u558a\u6211\u7684\u6635\u79f0": aliases}, ensure_ascii=False, separators=(",", ":"))
    return "\n".join(("\u5bf9\u8bdd\u8005\u8eab\u4efd\uff1a" + SELF_DISPLAY_NAME
        + "\uff08\u8f6f\u4ef6\u901a\u4fe1\u8eab\u4efd\uff09", details, SELF_IDENTITY_GUIDANCE, runtime_facts))


class MobileCommandRoutingProcessor(CommandRoutingProcessor):
    @staticmethod
    def _is_silent_event(context):
        information = context.model_visible_information
        return ((information is not None and is_beichen_self_identity(information.identity))
                or CommandRoutingProcessor._is_silent_event(context))
