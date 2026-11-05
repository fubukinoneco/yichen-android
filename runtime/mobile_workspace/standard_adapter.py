"""Retain the real connector trigger, normalization and actor contracts."""
from __future__ import annotations

from dataclasses import dataclass

from core.beichen_hub.connectors.framework import FrameworkConnector
from core.beichen_hub.contracts import PayloadPart, PayloadPartType, StandardActor, StandardActorKind
from core.beichen_hub.information_control.contracts import (
    CompletenessStatus, InformationCompleteness,
    ExtensionVisibility, INBOUND_HANDLING_EXTENSION_NAMESPACE,
    INBOUND_HANDLING_EXTENSION_TYPE_NAME, INBOUND_HANDLING_EXTENSION_VERSION,
    InboundHandlingExtensionValue, InformationExtension,
)

from .contracts import digest
from .origin_contracts import FrameworkPdiMessageV2, PersonalOriginV1, freeze_framework_route


@dataclass(frozen=True)
class _FrameworkTriggerInput:
    # FrameworkConnector.information uses this structural input for its original
    # mention/regex decision. Legacy FrameworkMessage's personal routing rule is
    # deliberately not reused: PDI conversations are not account identifiers.
    workspace_id: str
    transport: str
    account_id: str
    account_name: str
    conversation_id: str
    conversation_kind: str
    message_id: str
    text: str
    timestamp_ms: int


def inbound_event(incoming, session, *, framework, binding, trusted_host_scope, framework_message=None, media_parts=()):
    workspace_id, transport, device_id = session.source_workspace_id, session.transport, session.source_device_id
    actor_metadata = {"channel_role": "ai"} if incoming.actor.kind == "bot" else {}
    route = None
    if framework_message is not None:
        frame = FrameworkPdiMessageV2.model_validate(framework_message)
        if frame.event_data() != incoming:
            from .contracts import fail
            fail("framework_message_mismatch")
        workspace_id, transport = frame.workspace_id, frame.origin.kind
        native = frame.origin.native_author if isinstance(frame.origin, PersonalOriginV1) else frame.origin.verified_native_owner
        device_id = native.device_id if native is not None else frame.origin.source_ref.device_id if frame.origin.source_ref is not None else None
        if incoming.actor.kind == "bot":
            actor_metadata["source_ref"] = frame.origin.source_ref.model_dump(mode="json")
        route = freeze_framework_route(frame).model_dump(mode="json")
    message = _FrameworkTriggerInput(workspace_id, transport,
        incoming.actor.account_id, incoming.actor.display_name, incoming.conversation.id,
        incoming.conversation.kind, incoming.event_id, incoming.text, incoming.timestamp_ms)
    connector = FrameworkConnector()
    information = connector.information(message, display_name=framework.profile()["display_name"],
        settings=framework.settings.load())
    if media_parts:
        if any(not isinstance(part, PayloadPart) or part.part_type != PayloadPartType.IMAGE for part in media_parts):
            from .contracts import fail
            fail("media_source_invalid")
        information = information.model_copy(update={"payload_parts": [*information.payload_parts, *media_parts]})
    key = digest([binding["source_key"], incoming.event_id])
    information = information.model_copy(update={
        "information_id": "sinfo_" + key,
        "direct_user_interaction": incoming.actor.kind == "user" and information.direct_user_interaction,
        "actor": StandardActor(kind=StandardActorKind(incoming.actor.kind),
            external_id=incoming.actor.account_id, display_name=incoming.actor.display_name,
            metadata=actor_metadata),
        "source": information.source.model_copy(update={
            "device_id": device_id,
            "external_event_id": key,
        }),
    })
    event = connector.bridge.to_inbound_event(information)
    return event.model_copy(update={
        "event_id": "evt_" + key[:32],
        "source": event.source.model_copy(update={"metadata": {
            **event.source.metadata, "beichen_trusted_host_scope": trusted_host_scope,
            "mobile_workspace": binding,
            **({"mobile_workspace_route": route} if route is not None else {}),
        }}),
    })


class WorkspaceInformationAdapter:
    def __init__(self, original, store=None, *, feedback=None):
        self.original, self.store, self.feedback = original, store, feedback

    @classmethod
    def bind(cls, application, *, store=None, feedback=None):
        adapter = cls(application.runtime_state.information_adapter, store, feedback=feedback)
        application.runtime_state.information_adapter = adapter
        application.runtime_state.run_repository._information_adapter = adapter
        application.information_control._adapter = adapter
        runtime = getattr(application, "runtime", None)
        if runtime is not None:
            runtime._information_adapter = adapter
        return adapter

    def __getattr__(self, name):
        return getattr(self.original, name)

    def __call__(self, event):
        return self.adapt(event)

    def _normalized(self, event):
        normalized = self.original.adapt(event)
        if (normalized.completeness.status == CompletenessStatus.DEGRADED
                and normalized.completeness.reasons == (
                    "adapted_from_legacy_inbound_event", "raw_evidence_not_durable")):
            normalized = normalized.model_copy(update={"completeness":
                InformationCompleteness(status=CompletenessStatus.COMPLETE)})
        return normalized

    def adapt_workspace_feedback(self, event, purpose):
        if self.feedback is None:
            raise ValueError("workspace feedback owner is unavailable")
        data = self.feedback.require(purpose, event=event)
        normalized = self._normalized(event)
        return normalized.model_copy(update={"path": data.owner_path})

    def adapt(self, event):
        normalized = self._normalized(event)
        if self.store is None or self.store.source_for_event(event) is None:
            return normalized
        standard = event.metadata["standard_information"]
        decision = standard["reply_decision"]
        # The immutable upstream adapter recognizes USER-only framework handling.
        # A verified PDI BOT keeps SERVICE identity and the same connector decision.
        handling = InformationExtension(namespace=INBOUND_HANDLING_EXTENSION_NAMESPACE,
            type_name=INBOUND_HANDLING_EXTENSION_TYPE_NAME,
            version=INBOUND_HANDLING_EXTENSION_VERSION,
            visibility=ExtensionVisibility.MODEL_ELIGIBLE,
            value=InboundHandlingExtensionValue(main_prompt_eligible=decision["should_reply"]).model_dump(mode="json"))
        extensions = tuple(item for item in normalized.extensions
            if (item.namespace, item.type_name) != (handling.namespace, handling.type_name))
        return normalized.model_copy(update={"extensions": (*extensions, handling)})
