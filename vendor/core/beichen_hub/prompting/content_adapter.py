from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Protocol

from core.llm_core import (
    ChatMessage,
    ContentPart as CoreContentPart,
    MediaAsset,
    MediaSource,
    MediaSourceType,
)

from ..contracts import (
    AttachmentContentPart,
    AttachmentLocatorKind,
    AttachmentReference,
    ContentPart,
    InboundEvent,
    InteractionResponsePayload,
    MentionContentPart,
    MessagePayload,
    ReferenceContentPart,
    ScheduledTaskTriggerPayload,
    StructuredContentPart,
    SystemEventPayload,
    TextContentPart,
)
from ..errors import (
    HUB_PROMPT_ATTACHMENT_MATERIALIZE_FAILED,
    HubRuntimeError,
)
from ..information_control.contracts import (
    AttachmentInformationPart,
    MentionInformationPart,
    ModelVisibleInformation,
    ReferenceInformationPart,
    StructuredInformationPart,
    TextInformationPart,
)


class AttachmentMaterializer(Protocol):
    def materialize(self, attachment: AttachmentReference) -> MediaAsset:
        ...


class DefaultAttachmentMaterializer:
    def materialize(self, attachment: AttachmentReference) -> MediaAsset:
        sources: list[MediaSource] = []
        for locator in attachment.locators:
            source_type = {
                AttachmentLocatorKind.LOCAL_PATH: MediaSourceType.LOCAL_PATH,
                AttachmentLocatorKind.URL: MediaSourceType.URL,
                AttachmentLocatorKind.PROVIDER: (
                    MediaSourceType.PROVIDER_FILE
                ),
                AttachmentLocatorKind.BASE64: MediaSourceType.BASE64,
            }.get(locator.kind)
            if source_type is None:
                continue
            sources.append(
                MediaSource(
                    kind=source_type,
                    value=locator.value,
                    mime_type=attachment.mime_type,
                    temporary=locator.temporary,
                    provider=locator.provider,
                )
            )
        if not sources:
            raise HubRuntimeError(
                HUB_PROMPT_ATTACHMENT_MATERIALIZE_FAILED,
                "The attachment could not be materialized for the model.",
                details={"attachment_id": attachment.attachment_id},
            )
        return MediaAsset(
            asset_id=attachment.attachment_id,
            media_type=attachment.media_type.value,
            sources=sources,
            filename=attachment.filename,
            metadata={"beichen_attachment_id": attachment.attachment_id},
        )


class CurrentContentAdapter:
    def __init__(
        self,
        materializer: AttachmentMaterializer | None = None,
    ) -> None:
        self._materializer = (
            materializer or DefaultAttachmentMaterializer()
        )

    def to_user_message(self, event: InboundEvent) -> ChatMessage:
        content = self._payload_content(event)
        parts = [self._convert_part(part) for part in content]
        parts.extend(self._payload_descriptors(event))
        if not parts:
            raise ValueError("current event produced no model content")
        return ChatMessage(role="user", content=parts)

    def to_projected_user_message(
        self,
        information: ModelVisibleInformation,
        *,
        source_event: InboundEvent,
    ) -> ChatMessage:
        """Render only the parts selected by the frozen information projection."""

        parts = [
            self._convert_projected_part(part, source_event=source_event)
            for part in information.content
        ]
        if not parts:
            raise ValueError("model-visible information produced no model content")
        return ChatMessage(
            role=information.role.value,
            content=parts,
            context_source_information_id=information.source_information_id,
        )

    def query_text(self, event: InboundEvent) -> str | None:
        texts = [
            part.text
            for part in self._payload_content(event)
            if isinstance(part, TextContentPart)
        ]
        return "\n".join(texts) or None

    @staticmethod
    def projected_query_text(
        information: ModelVisibleInformation,
    ) -> str | None:
        texts = [
            part.text
            for part in information.content
            if isinstance(part, TextInformationPart)
        ]
        return "\n".join(texts) or None

    def _convert_projected_part(
        self,
        part: object,
        *,
        source_event: InboundEvent,
    ) -> CoreContentPart:
        if isinstance(part, TextInformationPart):
            return CoreContentPart(type="text", text=part.text)
        if isinstance(part, AttachmentInformationPart):
            legacy_part = self._legacy_part_for_projection(part.part_id, source_event)
            if isinstance(legacy_part, AttachmentContentPart):
                return CoreContentPart(
                    type=legacy_part.attachment.media_type.value,
                    media=self._materializer.materialize(legacy_part.attachment),
                )
            return self._canonical_text(
                "BEICHEN_ATTACHMENT_REFERENCE",
                {
                    "media_type": part.media_type,
                    "durable_reference": part.durable_reference,
                    "filename": part.filename,
                    "mime_type": part.mime_type,
                    "size_bytes": part.size_bytes,
                },
            )
        if isinstance(part, MentionInformationPart):
            return self._canonical_text(
                "BEICHEN_MENTION",
                {
                    "kind": "mention",
                    "target_kind": part.target_kind,
                    "external_id": part.channel_account_id,
                    "display_name": part.display_name_snapshot,
                },
            )
        if isinstance(part, ReferenceInformationPart):
            return self._canonical_text(
                "BEICHEN_REFERENCE",
                {
                    "kind": "reference",
                    "reference_kind": part.reference_kind,
                    "reference_id": part.reference_id,
                    "excerpt": part.excerpt,
                },
            )
        if isinstance(part, StructuredInformationPart):
            return self._canonical_text(
                "BEICHEN_STRUCTURED_CONTENT",
                {
                    "kind": "structured",
                    "content_type": part.content_type,
                    "data": part.data,
                },
            )
        raise TypeError(f"unsupported projected content part: {type(part).__name__}")

    @classmethod
    def _legacy_part_for_projection(
        cls,
        part_id: str,
        source_event: InboundEvent,
    ) -> ContentPart | None:
        prefix = f"{source_event.event_id}:part:"
        if not part_id.startswith(prefix):
            return None
        try:
            index = int(part_id[len(prefix) :])
        except ValueError:
            return None
        content = cls._payload_content(source_event)
        if index < 0 or index >= len(content):
            return None
        return content[index]

    def _convert_part(self, part: ContentPart) -> CoreContentPart:
        if isinstance(part, TextContentPart):
            return CoreContentPart(type="text", text=part.text)
        if isinstance(part, AttachmentContentPart):
            try:
                media = self._materializer.materialize(part.attachment)
            except HubRuntimeError:
                raise
            except Exception as exc:
                raise HubRuntimeError(
                    HUB_PROMPT_ATTACHMENT_MATERIALIZE_FAILED,
                    "The attachment could not be materialized for the model.",
                    details={
                        "attachment_id": part.attachment.attachment_id
                    },
                ) from exc
            return CoreContentPart(
                type=part.attachment.media_type.value,
                media=media,
            )
        if isinstance(part, MentionContentPart):
            mention_payload: Mapping[str, object] = {
                "kind": "mention",
                "target_kind": part.target_kind.value,
                "external_id": part.external_id,
                "display_name": part.display_name,
            }
            return self._canonical_text(
                "BEICHEN_MENTION",
                mention_payload,
            )
        if isinstance(part, ReferenceContentPart):
            reference_payload: Mapping[str, object] = {
                "kind": "reference",
                "reference_kind": part.reference_kind.value,
                "reference_id": part.reference_id,
                "excerpt": part.excerpt,
            }
            return self._canonical_text(
                "BEICHEN_REFERENCE",
                reference_payload,
            )
        if isinstance(part, StructuredContentPart):
            structured_payload: Mapping[str, object] = {
                "kind": "structured",
                "content_type": part.content_type,
                "data": part.data,
            }
            return self._canonical_text(
                "BEICHEN_STRUCTURED_CONTENT",
                structured_payload,
            )
        raise TypeError(f"unsupported content part: {type(part).__name__}")

    @staticmethod
    def _payload_content(event: InboundEvent) -> list[ContentPart]:
        payload = event.payload
        if isinstance(
            payload,
            (
                MessagePayload,
                ScheduledTaskTriggerPayload,
                SystemEventPayload,
                InteractionResponsePayload,
            ),
        ):
            return list(payload.content)
        raise TypeError(f"unsupported payload: {type(payload).__name__}")

    def _payload_descriptors(
        self,
        event: InboundEvent,
    ) -> list[CoreContentPart]:
        payload = event.payload
        if isinstance(payload, SystemEventPayload):
            descriptors = [
                self._canonical_text(
                    "BEICHEN_SYSTEM_EVENT",
                    {
                        "event_name": payload.event_name,
                        "data": payload.data,
                    },
                )
            ]
            return descriptors
        if isinstance(payload, ScheduledTaskTriggerPayload):
            descriptor: dict[str, object] = {
                "schedule_id": payload.schedule_id,
                "scheduled_for": payload.scheduled_for.isoformat(),
            }
            if _is_trusted_automation_trigger(event):
                # Only this approved subset of scheduler metadata enters the
                # prompt. Arbitrary metadata remains audit-only.
                for key in (
                    "execution_mode",
                    "goal",
                    "make_up",
                    "make_up_instructions",
                    "missed_scheduled_for",
                    "missed_count",
                ):
                    if key in payload.metadata:
                        descriptor[key] = payload.metadata[key]
            return [
                self._canonical_text(
                    "BEICHEN_SCHEDULE_TRIGGER",
                    descriptor,
                )
            ]
        if isinstance(payload, InteractionResponsePayload):
            return [
                self._canonical_text(
                    "BEICHEN_INTERACTION_RESPONSE",
                    {
                        "interaction_id": payload.interaction_id,
                        "interaction_kind": payload.interaction_kind.value,
                        "decision": (
                            payload.decision.value
                            if payload.decision is not None
                            else None
                        ),
                    },
                )
            ]
        return []

    @staticmethod
    def _canonical_text(
        marker: str,
        payload: Mapping[str, object],
    ) -> CoreContentPart:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return CoreContentPart(
            type="text",
            text=f"[{marker}]{encoded}",
        )


def _is_trusted_automation_trigger(event: InboundEvent) -> bool:
    return (
        event.metadata.get("trusted_internal_event") is True
        and event.metadata.get("beichen_automation_task") is True
        and event.source.adapter == "beichen_internal"
        and event.source.module_id == "beichen.automation"
        and event.source.metadata.get("trusted_internal_event") is True
        and event.source.metadata.get("beichen_automation_task") is True
        and event.actor.kind.value == "service"
        and event.session.scope.value == "internal"
    )
