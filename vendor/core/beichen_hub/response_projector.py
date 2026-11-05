from __future__ import annotations

import hashlib
from datetime import datetime

from core.llm_core import MediaAsset, MediaSourceType

from .contracts.content import (
    AttachmentLocator,
    AttachmentLocatorKind,
    AttachmentMediaType,
    AttachmentReference,
)
from .contracts.common import EventId, RunId
from .contracts.event import ReplyTarget
from .contracts.model_output import (
    AssistantMessageItem,
    AssistantMessagePresentation,
    ConfirmationRequestItem,
    InputRequestItem,
    ModelNextAction,
    ModelOutput,
    OutputVisibility,
    StatusKind,
    StatusMessageItem,
    ToolCallItem,
)
from .contracts.capability import ToolExecutionResult, ToolExecutionStatus
from .contracts.response import (
    HubResponse,
    HubResponseItem,
    HubResponseKind,
    ResponseConfirmationRequestItem,
    ResponseAttachmentItem,
    ResponseInputRequestItem,
    ResponseStatusItem,
    ResponseTextItem,
)


RESPONSE_KIND_BY_ACTION = {
    ModelNextAction.FINAL: HubResponseKind.FINAL,
    ModelNextAction.EXECUTE_TOOLS: HubResponseKind.PROGRESS,
    ModelNextAction.WAIT_FOR_INPUT: HubResponseKind.INTERACTION,
    ModelNextAction.WAIT_FOR_CONFIRMATION: HubResponseKind.INTERACTION,
}


def has_internal_final_message(output: ModelOutput) -> bool:
    """Return whether a final output contains a nonempty internal completion."""

    if output.next_action != ModelNextAction.FINAL:
        return False
    return any(
        isinstance(item, AssistantMessageItem)
        and item.visibility == OutputVisibility.INTERNAL
        and item.presentation == AssistantMessagePresentation.FINAL
        and bool(item.content.strip())
        for item in output.items
    )


def project_model_output(
    output: ModelOutput,
    *,
    run_id: RunId,
    inbound_event_id: EventId,
    reply_target: ReplyTarget | None,
    sequence: int,
    created_at: datetime | None = None,
) -> HubResponse | None:
    if reply_target is None:
        return None

    kind, items = project_model_output_items(output)
    if not items:
        return None

    values = {
        "run_id": run_id,
        "inbound_event_id": inbound_event_id,
        "sequence": sequence,
        "kind": kind,
        "reply_target": reply_target,
        "items": items,
    }
    if created_at is not None:
        values["created_at"] = created_at
    return HubResponse.model_validate(values)


def project_model_output_items(
    output: ModelOutput,
    *,
    publish_progress_candidates: bool = False,
) -> tuple[HubResponseKind, list[HubResponseItem]]:
    items: list[HubResponseItem] = []
    for item in output.items:
        if isinstance(item, AssistantMessageItem):
            if item.visibility == OutputVisibility.PUBLIC:
                items.append(ResponseTextItem(text=item.content))
            elif (
                publish_progress_candidates
                and item.presentation
                == AssistantMessagePresentation.PROGRESS_CANDIDATE
            ):
                items.append(
                    ResponseStatusItem(
                        text=item.content,
                        status=StatusKind.PROGRESS,
                    )
                )
        elif isinstance(item, StatusMessageItem):
            if item.visibility == OutputVisibility.PUBLIC:
                items.append(
                    ResponseStatusItem(
                        text=item.content,
                        status=item.status,
                    )
                )
        elif isinstance(item, InputRequestItem):
            items.append(
                ResponseInputRequestItem(
                    interaction_id=item.interaction_id,
                    prompt=item.prompt,
                    expected_format=item.expected_format,
                    metadata=item.metadata,
                )
            )
        elif isinstance(item, ConfirmationRequestItem):
            items.append(
                ResponseConfirmationRequestItem(
                    interaction_id=item.interaction_id,
                    prompt=item.prompt,
                    subject=item.subject,
                    metadata=item.metadata,
                )
            )
        elif isinstance(item, ToolCallItem):
            continue

    if not items:
        return RESPONSE_KIND_BY_ACTION[output.next_action], []
    return RESPONSE_KIND_BY_ACTION[output.next_action], items


def project_llm_artifacts(
    artifacts: list[MediaAsset],
) -> list[ResponseAttachmentItem]:
    items: list[ResponseAttachmentItem] = []
    for artifact in artifacts:
        locators = [
            AttachmentLocator(
                kind={
                    MediaSourceType.LOCAL_PATH: AttachmentLocatorKind.LOCAL_PATH,
                    MediaSourceType.URL: AttachmentLocatorKind.URL,
                    MediaSourceType.PROVIDER_FILE: AttachmentLocatorKind.PROVIDER,
                    MediaSourceType.BASE64: AttachmentLocatorKind.BASE64,
                }[source.kind],
                value=source.value,
                provider=(
                    source.provider or "llm_core"
                    if source.kind == MediaSourceType.PROVIDER_FILE
                    else None
                ),
                temporary=source.temporary,
            )
            for source in artifact.sources
        ]
        size_value = artifact.metadata.get("size_bytes")
        size_bytes = (
            size_value
            if isinstance(size_value, int)
            and not isinstance(size_value, bool)
            and size_value >= 0
            else None
        )
        mime_type = next(
            (source.mime_type for source in artifact.sources if source.mime_type),
            None,
        )
        items.append(
            ResponseAttachmentItem(
                attachment=AttachmentReference(
                    attachment_id=(
                        artifact.asset_id
                        if artifact.asset_id.startswith("att_")
                        and len(artifact.asset_id) == 36
                        and all(
                            character in "0123456789abcdef"
                            for character in artifact.asset_id[4:]
                        )
                        else "att_"
                        + hashlib.sha256(
                            artifact.asset_id.encode("utf-8")
                        ).hexdigest()[:32]
                    ),
                    media_type=AttachmentMediaType(artifact.media_type),
                    filename=artifact.filename,
                    mime_type=mime_type,
                    size_bytes=size_bytes,
                    locators=locators,
                    metadata={
                        "llm_core_asset_id": artifact.asset_id,
                        **artifact.metadata,
                    },
                )
            )
        )
    return items


def project_tool_result_attachments(
    results: list[ToolExecutionResult],
) -> list[ResponseAttachmentItem]:
    by_id: dict[str, ResponseAttachmentItem] = {}
    for result in results:
        if result.status != ToolExecutionStatus.SUCCEEDED:
            continue
        for attachment in result.response_attachments:
            by_id[attachment.attachment_id] = ResponseAttachmentItem(
                attachment=attachment
            )
    return list(by_id.values())
