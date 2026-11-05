from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import secrets
import threading
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageOps

from .connectors.framework import (
    FRAMEWORK_ADAPTER, FRAMEWORK_CONNECTOR_ID, FrameworkConnector,
    FrameworkMessage, FrameworkSettingsStore,
)
from .contracts import (
    ActorKind, ActorReference, EventType, HubResponseKind, InboundEvent,
    ResponseDeliveryStatus, ResponseTextItem, ResponseErrorItem,
    ResponseInputRequestItem, ResponseConfirmationRequestItem,
    ResponseStatusItem,
    HubRunStatus, InteractionKind, InteractionDecision, InteractionResponsePayload,
    SessionContext, SessionScope, SourceContext, SystemEventPayload, TextContentPart,
    OutboundIntentStatus, OutboundSegmentReceipt, OutboundSegmentStatus,
    utc_now,
)
from .conversation_history import ConversationHistoryStore, HISTORY_PAGE_SIZE
from .contracts.common import response_id_for_emission
from .outbound import stable_outbound_route


FRAMEWORK_OPERATIONS = frozenset({
    "framework.profile.read", "framework.settings.read", "framework.settings.update",
    "framework.message.submit", "framework.responses.claim", "framework.responses.settle",
    "framework.history.messages",
    "framework.runs.observe", "framework.interaction.respond", "framework.run.cancel",
})
FRAMEWORK_FEEDBACK_EVENT = "framework.delivery_failed"


def is_framework_delivery_feedback(event: InboundEvent) -> bool:
    return (
        event.event_type == EventType.SYSTEM_EVENT
        and isinstance(event.payload, SystemEventPayload)
        and event.payload.event_name == FRAMEWORK_FEEDBACK_EVENT
        and event.source.adapter == "beichen_internal"
        and event.source.module_id == FRAMEWORK_CONNECTOR_ID
        and event.actor.kind == ActorKind.SERVICE
        and event.actor.external_id == FRAMEWORK_CONNECTOR_ID
        and event.session.scope == SessionScope.INTERNAL
        and event.reply_target is None
        and event.metadata.get("trusted_internal_event") is True
        and event.payload.data.get("status") in {"dead_letter", "publication_uncertain"}
        and event.deduplication_key == f"framework-feedback:{event.payload.data.get('response_id')}"
    )


class FrameworkChannelService:
    """Host-authenticated framework ingress and an existing-outbox consumer."""

    def __init__(self, application: Any, *, data_root: Path,
                 submit_connector_event: Callable | None) -> None:
        self.application = application
        self.connector = FrameworkConnector()
        self.settings = FrameworkSettingsStore(
            data_root / "runtime_state" / "beichen_hub" / "framework_settings.json"
        )
        self._submit = submit_connector_event
        self._data_root = data_root
        self._history: ConversationHistoryStore | None = None
        self._profile_lock = threading.RLock()
        self._profile: dict | None = None
        self._profile_source: tuple | None = None
        self._mutation_lock = threading.RLock()
        self._handle_key = secrets.token_bytes(32)

    @property
    def history(self) -> ConversationHistoryStore:
        with self._profile_lock:
            if self._history is None:
                self._history = ConversationHistoryStore(
                    self._data_root, filename="framework_conversation_history.sqlite3"
                )
            return self._history

    def profile(self, known_revision: str | None = None) -> dict:
        if known_revision is not None and not isinstance(known_revision, str):
            raise ValueError("framework.profile_revision_invalid")
        persona, revision = self.application.persona_store.snapshot_with_static_revision()
        appearance = (persona.appearance.model_dump() if persona.appearance is not None
                      else self.application.hub_settings.load_legacy_appearance())
        source = (appearance["ai_name"], appearance.get("avatar_data_url"), revision)
        with self._profile_lock:
            if source != self._profile_source:
                self._profile = {
                    "display_name": source[0], "avatar_data_url": _compressed_avatar(source[1]),
                    "revision": revision,
                }
                self._profile_source = source
            # Legacy settings are not covered by the governed persona revision.
            if persona.appearance is not None and known_revision == revision:
                return {"not_modified": True}
            return dict(self._profile)

    def handle(self, operation: str, payload: dict) -> dict:
        if operation == "framework.profile.read":
            _keys(payload, {"known_revision"})
            return self.profile(payload.get("known_revision"))
        if operation == "framework.settings.read":
            _keys(payload, set())
            return self.settings.load().model_dump()
        if operation == "framework.settings.update":
            return self.settings.update(payload)
        if operation == "framework.message.submit":
            return self.submit(FrameworkMessage.model_validate(payload))
        if operation == "framework.responses.claim":
            _keys(payload, {"workspace_id", "limit"})
            return self.claim(_hex(payload.get("workspace_id"), 32), payload.get("limit", 32))
        if operation == "framework.responses.settle":
            _keys(payload, {"response_id", "lease_token", "status", "error_code", "segments"},
                  required={"response_id", "lease_token", "status"})
            return self.settle(**payload)
        if operation == "framework.history.messages":
            _keys(payload, {"workspace_id", "account_id", "conversation_id", "cursor", "legacy_account_id", "run_cursor", "run_request_ids"},
                  required={"workspace_id", "account_id", "conversation_id"})
            return self.messages(**payload)
        if operation == "framework.runs.observe":
            _keys(payload, {"workspace_id", "account_id", "conversation_id", "transport", "message_ids", "include_runs", "request_ids", "run_cursor", "reserve_bytes"},
                  required={"workspace_id", "account_id", "conversation_id", "transport"})
            return self.observe(**payload)
        if operation in {"framework.interaction.respond", "framework.run.cancel"}:
            return self.mutate(operation, payload)
        raise ValueError("framework.operation_unknown")

    def submit(self, message: FrameworkMessage) -> dict:
        if self._submit is None:
            raise ValueError("framework.host_authority_unavailable")
        information = self.connector.information(
            message, display_name=self.profile()["display_name"], settings=self.settings.load(),
        )
        event = self.connector.bridge.to_inbound_event(information)
        submission = self._submit(event)
        if submission.accepted:
            accepted_record = self.application.runtime.get_run_record(submission.run_id)
            self._remember_run(accepted_record)
            group = message.conversation_kind == "group"
            self.history.remember_framework_target(
                workspace_id=message.workspace_id, transport=message.transport,
                conversation_kind=message.conversation_kind, conversation_id=message.conversation_id,
                account_id=None if group else message.account_id,
                display_label=(f"易辰群聊 {message.conversation_id[:8]}" if group else message.account_name),
                observed_at_unix_ms=message.timestamp_ms,
            )
        if message.transport == "personal" and submission.accepted:
            accepted_event = self.application.runtime.get_run_record(submission.run_id).root_event
            self.history.record_message(
                workspace_id=message.workspace_id, actor_id=message.account_id,
                session_id=message.conversation_id, message_id=f"user-{accepted_event.event_id}",
                request_id=str(accepted_event.event_id), role="user",
                text=accepted_event.payload.content[0].text,
                attachments=[], created_at_unix_ms=int(accepted_event.occurred_at.timestamp() * 1000),
            )
        return submission.model_dump(mode="json")

    def _remember_run(self, record) -> None:
        event = record.root_event
        target = event.reply_target
        if target is None or target.adapter != FRAMEWORK_ADAPTER:
            return
        address = target.address
        external_id = str(event.source.external_event_id or "")
        prefix = f"{target.instance_id}:{event.actor.external_id}:"
        self.history.remember_framework_run(
            run_id=str(record.state.run_id), workspace_id=target.instance_id,
            account_id=event.actor.external_id, conversation_id=address["conversation_id"],
            transport=address["transport"],
            request_id=(external_id.removeprefix(prefix) if address["transport"] == "server"
                        else str(event.event_id)),
            created_at_unix_ms=int(event.occurred_at.timestamp() * 1000),
        )

    def claim(self, workspace_id: str, limit: int = 32) -> dict:
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("framework.claim_limit_invalid")
        deliveries = []
        part_budget = limit
        runtime = self.application.runtime
        for delivery in runtime.claim_responses(
            adapter=FRAMEWORK_ADAPTER, instance_id=workspace_id,
            consumer_id=_consumer(workspace_id), limit=limit, lease_seconds=30,
        ):
            response = delivery.response
            if part_budget == 0:
                runtime.nack_response(response.response_id, consumer_id=delivery.consumer_id,
                                      lease_id=delivery.lease_id, retryable=True)
                continue
            try:
                target = _response_target(response, workspace_id)
                record = runtime.get_run_record(response.run_id)
                self._remember_run(record)
                self.history.invalidate_framework_run(str(response.run_id))
                if record.state.status == HubRunStatus.CANCELLED:
                    runtime.nack_response(response.response_id, consumer_id=delivery.consumer_id,
                                          lease_id=delivery.lease_id, retryable=False,
                                          error_code="framework.run_cancelled")
                    continue
                progress = [item for item in response.items if isinstance(item, ResponseStatusItem)]
                if progress:
                    self.history.framework_progress(str(response.run_id), progress[-1].model_dump(mode="json"))
                if response.kind == HubResponseKind.PROGRESS and all(isinstance(item, ResponseStatusItem) for item in response.items):
                    runtime.ack_response(response.response_id, consumer_id=delivery.consumer_id,
                                         lease_id=delivery.lease_id)
                    continue
                text = _response_text(response)
                if not text and response.kind == HubResponseKind.INTERACTION:
                    # Waiting state is delivered through the scoped observer, not as an ordinary message.
                    runtime.ack_response(response.response_id, consumer_id=delivery.consumer_id,
                                         lease_id=delivery.lease_id)
                    continue
                parts = _text_parts(text)
                frontier = (delivery.prepared_delivery or {}).get("framework_next_ordinal", 0)
                completed = {part["ordinal"] for part in self.history.framework_response_parts(response.response_id)} | set(range(frontier))
                remaining_parts = [part for part in parts if part["ordinal"] not in completed]
                if not remaining_parts:
                    runtime.ack_response(response.response_id, consumer_id=delivery.consumer_id,
                                         lease_id=delivery.lease_id)
                    continue
                batch_size = (delivery.prepared_delivery or {}).get("framework_batch_size", min(part_budget, len(remaining_parts)))
                if min(batch_size, len(remaining_parts)) > part_budget:
                    runtime.nack_response(response.response_id, consumer_id=delivery.consumer_id,
                                          lease_id=delivery.lease_id, retryable=True)
                    continue
                if len(parts) > 1 and delivery.prepared_delivery is None:
                    runtime.save_response_preparation(response.response_id,
                        consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
                        prepared_delivery={"framework_next_ordinal": 0, "framework_segment_count": len(parts),
                                           "framework_batch_size": batch_size})
                remaining_parts = remaining_parts[:batch_size]
            except ValueError as error:
                self.settle(response_id=response.response_id, lease_token=delivery.lease_id,
                            status="failed", error_code=str(error))
                continue
            self.application.response_delivery.mark_publication_started(
                response.response_id, consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
            )
            if target["transport"] == "personal":
                try:
                    for part in remaining_parts:
                        part_id = _part_id(response.response_id, part["ordinal"], len(parts))
                        self._record_personal_response(response, target, part["text"], part_id)
                        self.history.record_framework_part(
                            part_id=part_id, response_id=response.response_id, run_id=str(response.run_id),
                            ordinal=part["ordinal"], segment_count=len(parts), platform_message_id=part_id,
                        )
                except Exception:
                    self.settle(response_id=response.response_id, lease_token=delivery.lease_id,
                                status="publication_uncertain", error_code="framework.history_write_failed")
                    continue
                self.settle(response_id=response.response_id, lease_token=delivery.lease_id,
                            status="delivered", segments=[])
            else:
                deliveries.append({"response_id": response.response_id,
                                   "lease_token": delivery.lease_id,
                                   "conversation_id": target["conversation_id"],
                                   "text": remaining_parts[0]["text"] if len(parts) == 1 else "",
                                   "segments": [{**part, "publication_id": _part_id(response.response_id, part["ordinal"], len(parts)),
                                                  "segment_count": len(parts)} for part in remaining_parts]})
            part_budget -= len(remaining_parts)
        remaining = part_budget
        if remaining:
            for intent in self.application.outbound_messaging.claim(
                connector_id=FRAMEWORK_CONNECTOR_ID, connector_instance=workspace_id,
                consumer_id=_consumer(workspace_id), limit=remaining, lease_seconds=30,
            ):
                target = intent.physical_target
                try:
                    _delivery_target(target, workspace_id)
                    parts = _text_parts(intent.text)
                except ValueError as error:
                    self.application.outbound_messaging.fail_before_sending(
                        intent.intent_id, consumer_id=_consumer(workspace_id),
                        lease_id=intent.lease_id, error_code=str(error),
                    )
                    continue
                sending = self.application.outbound_messaging.begin_sending(
                    intent.intent_id, consumer_id=_consumer(workspace_id), lease_id=intent.lease_id,
                )
                if sending.origin_run_id is not None:
                    self.history.invalidate_framework_run(sending.origin_run_id)
                publication_id = f"intent:{sending.intent_id}"
                token = str(sending.revision)
                if target.get("transport") == "personal":
                    account = _hex(target.get("account_id"), 64)
                    if target.get("conversation_id") != account:
                        raise ValueError("framework.history_scope_invalid")
                    try:
                        receipts = []
                        for part in parts:
                            part_id = _part_id(sending.intent_id, part["ordinal"], len(parts))
                            self.history.record_message(
                                workspace_id=workspace_id, actor_id=account, session_id=account,
                                message_id=part_id, request_id=sending.intent_id,
                                role="assistant", text=part["text"], attachments=[],
                            )
                            self.history.record_framework_part(part_id=part_id, response_id=publication_id,
                                run_id=sending.origin_run_id or publication_id, ordinal=part["ordinal"],
                                segment_count=len(parts), platform_message_id=part_id)
                            receipts.append({"ordinal": part["ordinal"], "platform_message_id": part_id})
                    except Exception:
                        self._settle_intent(publication_id, token, "publication_uncertain",
                                            "framework.history_write_failed", receipts)
                        continue
                    self._settle_intent(publication_id, token, "delivered", None, receipts)
                else:
                    deliveries.append({"response_id": publication_id, "lease_token": token,
                                       "conversation_id": target["conversation_id"], "text": sending.text if len(parts) == 1 else "",
                                       "segments": [{**part, "publication_id": _part_id(publication_id, part["ordinal"], len(parts)),
                                                      "segment_count": len(parts)} for part in parts]})
        return {"deliveries": deliveries}

    def outbound_routes(self, context, owner_id: str, principal_id: str):
        routes = []
        for item in self.history.list_framework_targets():
            workspace = _hex(item["workspace_id"], 32)
            kind = item["conversation_kind"]
            if kind not in {"group", "direct"} or item["transport"] not in {"server", "personal"}:
                raise ValueError("framework.target_invalid")
            conversation = _hex(item["conversation_id"], 64 if item["transport"] == "personal" else 32)
            target = {
                "workspace_id": workspace, "transport": item["transport"], "scope": kind,
                "conversation_id": conversation,
                "session_id": f"framework:{workspace}:{kind}:{conversation}",
                "origin_session_id": context.session.session_id,
            }
            if kind == "direct":
                target["account_id"] = item["account_id"]
            routes.append(stable_outbound_route(
                owner_id=owner_id, principal_id=principal_id,
                connector_id=FRAMEWORK_CONNECTOR_ID, connector_instance=workspace,
                display_label=item["display_label"][:128], channel_kind=f"framework_{kind}",
                route_revision=1, physical_target=target,
            ))
        return tuple(routes)

    def _settle_intent(self, publication_id: str, token: str, status: str, error_code: str | None,
                       segments: list[dict] | None = None) -> dict:
        intent_id = publication_id.removeprefix("intent:")
        intent = self.application.runtime_state.outbound_intents.inspect(intent_id)
        if intent is None or intent.connector_id != FRAMEWORK_CONNECTOR_ID:
            raise ValueError("framework.delivery_scope_invalid")
        if intent.status != OutboundIntentStatus.SENDING or token != str(intent.revision):
            raise ValueError("framework.delivery_lease_invalid")
        parts = _text_parts(intent.text)
        receipts = {}
        if segments is not None:
            if not isinstance(segments, list):
                raise ValueError("framework.delivery_segments_invalid")
            for segment in segments:
                _keys(segment, {"ordinal", "platform_message_id"}, required={"ordinal", "platform_message_id"})
                ordinal, message_id = segment["ordinal"], segment["platform_message_id"]
                if (type(ordinal) is not int or not 0 <= ordinal < len(parts) or ordinal in receipts
                        or not isinstance(message_id, str) or not message_id or len(message_id) > 256):
                    raise ValueError("framework.delivery_segments_invalid")
                receipts[ordinal] = message_id
                if intent.physical_target.get("transport") != "personal":
                    self.history.record_framework_part(part_id=_part_id(publication_id, ordinal, len(parts)),
                        response_id=publication_id, run_id=intent.origin_run_id or publication_id,
                        ordinal=ordinal, segment_count=len(parts), platform_message_id=message_id)
        elif len(parts) == 1 and status == "delivered":
            receipts[0] = publication_id
        if status == "delivered" and set(receipts) != set(range(len(parts))):
            raise ValueError("framework.delivery_segments_invalid")
        mapped = {"delivered": OutboundIntentStatus.ACKED, "failed": OutboundIntentStatus.FAILED,
                  "publication_uncertain": OutboundIntentStatus.PUBLICATION_UNCERTAIN}[status]
        receipt_status = {"delivered": OutboundSegmentStatus.ACKED, "failed": OutboundSegmentStatus.FAILED,
                          "publication_uncertain": OutboundSegmentStatus.PUBLICATION_UNCERTAIN}[status]
        error = None if status == "delivered" else (error_code or "framework.delivery_failed")
        result = self.application.outbound_messaging.settle_sending(
            intent_id, status=mapped, error_code=error,
            partial_delivery=bool(receipts) and status != "delivered",
            segments=tuple(OutboundSegmentReceipt(
                ordinal=part["ordinal"], status=(OutboundSegmentStatus.ACKED if part["ordinal"] in receipts else receipt_status),
                crossed_send_boundary=part["ordinal"] <= len(receipts),
                platform_receipt_id=receipts.get(part["ordinal"]),
                error_code=None if part["ordinal"] in receipts else error,
            ) for part in parts),
        )
        self.history.framework_publication_status(publication_id, status,
            _public_delivery_error(error) if error is not None else None)
        if intent.origin_run_id is not None:
            if status == "delivered":
                self.history.invalidate_framework_run(intent.origin_run_id)
            else:
                self.history.framework_delivery_error(intent.origin_run_id, error, status)
        return {"response_id": publication_id, "status": result.status.value}

    def settle(self, *, response_id: str, lease_token: str, status: str,
               error_code: str | None = None, segments: list[dict] | None = None) -> dict:
        if not isinstance(response_id, str) or not response_id or len(response_id) > 256:
            raise ValueError("framework.delivery_id_invalid")
        if status not in {"delivered", "failed", "publication_uncertain"}:
            raise ValueError("framework.delivery_status_invalid")
        if not isinstance(lease_token, str) or not lease_token or len(lease_token) > 128:
            raise ValueError("framework.delivery_lease_invalid")
        if error_code is not None and (not isinstance(error_code, str) or len(error_code) > 256):
            raise ValueError("framework.delivery_error_invalid")
        if response_id.startswith("intent:"):
            return self._settle_intent(response_id, lease_token, status, error_code, segments)
        runtime = self.application.runtime
        inspected = runtime.inspect_response(response_id)
        response = inspected.response
        if response is None or response.reply_target.adapter != FRAMEWORK_ADAPTER:
            raise ValueError("framework.delivery_scope_invalid")
        kwargs = {"consumer_id": _consumer(response.reply_target.instance_id), "lease_id": lease_token}
        self.history.invalidate_framework_run(str(response.run_id))
        # Validate the live lease before accepting any platform receipts.
        if segments is not None:
            self.application.response_delivery.mark_publication_started(response_id, **kwargs)
            if not isinstance(segments, list):
                raise ValueError("framework.delivery_segments_invalid")
            parts = _text_parts(_response_text(response))
            frontier = (inspected.prepared_delivery or {}).get("framework_next_ordinal", 0)
            batch_end = min(frontier + (inspected.prepared_delivery or {}).get("framework_batch_size", len(parts)), len(parts))
            receipt_ordinals = set()
            for segment in segments:
                _keys(segment, {"ordinal", "platform_message_id"}, required={"ordinal", "platform_message_id"})
                ordinal = segment["ordinal"]
                message_id = segment["platform_message_id"]
                if (type(ordinal) is not int or not frontier <= ordinal < batch_end or ordinal in receipt_ordinals
                        or not isinstance(message_id, str) or not message_id or len(message_id) > 256):
                    raise ValueError("framework.delivery_segments_invalid")
                receipt_ordinals.add(ordinal)
                self.history.record_framework_part(
                    part_id=_part_id(response_id, ordinal, len(parts)), response_id=response_id,
                    run_id=str(response.run_id), ordinal=ordinal, segment_count=len(parts),
                    platform_message_id=message_id,
                )
        if status == "delivered":
            parts = _text_parts(_response_text(response))
            if segments is None and len(parts) == 1:
                # Older hosts can still acknowledge a single ordinary text response.
                pass
            elif len(self.history.framework_response_parts(response_id)) < len(parts):
                confirmed = {part["ordinal"] for part in self.history.framework_response_parts(response_id)}
                frontier = (inspected.prepared_delivery or {}).get("framework_next_ordinal", 0)
                batch_end = min(frontier + (inspected.prepared_delivery or {}).get("framework_batch_size", len(parts)), len(parts))
                if not set(range(frontier, batch_end)).issubset(confirmed):
                    raise ValueError("framework.delivery_segments_invalid")
                while frontier in confirmed:
                    frontier += 1
                result = self.application.response_delivery.checkpoint_framework_publication(response_id,
                    **kwargs, next_ordinal=frontier, segment_count=len(parts))
                return {"response_id": response_id, "status": result.status.value}
            result = runtime.ack_response(response_id, **kwargs)
        elif status == "failed":
            result = runtime.nack_response(response_id, **kwargs, retryable=False,
                                           error_code=error_code or "framework.delivery_failed")
        else:
            result = self.application.response_delivery.mark_publication_uncertain(
                response_id, **kwargs, error_code=error_code or "framework.publication_uncertain",
            )
        if result.status in {ResponseDeliveryStatus.DEAD_LETTER, ResponseDeliveryStatus.PUBLICATION_UNCERTAIN}:
            self.history.framework_delivery_error(str(response.run_id), error_code or "framework.delivery_failed",
                                                 "publication_uncertain" if result.status == ResponseDeliveryStatus.PUBLICATION_UNCERTAIN else "failed")
            self._feedback(result)
        self.history.framework_publication_status(response_id, status,
            _public_delivery_error(error_code or "framework.delivery_failed") if status != "delivered" else None)
        return {"response_id": response_id, "status": result.status.value}

    def messages(self, *, workspace_id: str, account_id: str, conversation_id: str,
                 cursor: int | None = None, legacy_account_id: str | None = None, run_cursor: int | None = None,
                 run_request_ids: list[str] | None = None) -> dict:
        _hex(workspace_id, 32)
        _hex(account_id, 64)
        if account_id != conversation_id or (cursor is not None and (type(cursor) is not int or cursor < 1)):
            raise ValueError("framework.history_scope_invalid")
        if legacy_account_id is not None:
            _hex(legacy_account_id, 64)
        if run_cursor is None:
            self.claim(workspace_id)
        result = self.history.list_messages(workspace_id=workspace_id, actor_id=account_id,
                                           session_id=conversation_id, cursor=cursor,
                                           legacy_actor_id=legacy_account_id,
                                           max_payload_bytes=176 * 1024 - 4096) if run_cursor is None else {"messages": [], "next_cursor": None}
        latest_bytes = (len(json.dumps(result["messages"][-1], ensure_ascii=False).encode("utf-8"))
                        if result["messages"] else 0)
        observed = self.observe(workspace_id=workspace_id, account_id=account_id,
            conversation_id=conversation_id, transport="personal", run_cursor=run_cursor,
            message_ids=[item["message_id"] for item in result["messages"]],
            request_ids=run_request_ids if run_cursor is not None else list({item["request_id"] for item in result["messages"]}),
            payload_budget=(176 * 1024 - latest_bytes - 4096
                            if run_cursor is None else 176 * 1024 - 4096)) if cursor is None else {}
        if run_cursor is not None:
            result = {"messages": [], "next_cursor": None}
        parts = self.history.framework_message_parts([item["message_id"] for item in result["messages"]])
        for item in result["messages"]:
            item.update(parts.get(item["message_id"], {}))
        trimmed = False
        while len(result["messages"]) > 1 and len(json.dumps({**result, **observed}, ensure_ascii=False).encode("utf-8")) > 176 * 1024:
            result["messages"].pop(0)
            trimmed = True
        if trimmed:
            result["next_cursor"] = self.history.framework_message_cursor(result["messages"][0]["message_id"])
        return {**result, **observed}

    def _record_personal_response(self, response, target: dict, text: str, message_id: str) -> None:
        account_id = _hex(target.get("account_id"), 64)
        if target["conversation_id"] != account_id:
            raise ValueError("framework.history_scope_invalid")
        self.history.record_message(
            workspace_id=target["workspace_id"], actor_id=account_id,
            session_id=target["conversation_id"], message_id=message_id,
            request_id=response.inbound_event_id, role="assistant", text=text,
            attachments=[], created_at_unix_ms=int(response.created_at.timestamp() * 1000),
        )

    def _scoped_record(self, *, run_id: str, workspace_id: str, account_id: str,
                       conversation_id: str, transport: str):
        _hex(workspace_id, 32)
        _hex(account_id, 64 if transport == "personal" else 32)
        _delivery_target({"workspace_id": workspace_id, "account_id": account_id,
                          "conversation_id": conversation_id, "transport": transport}, workspace_id)
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("framework.run_scope_invalid")
        try:
            record = self.application.runtime.get_run_record(run_id)
        except Exception as error:
            raise ValueError("framework.run_scope_invalid") from error
        event = record.root_event
        target = event.reply_target
        if (target is None or target.adapter != FRAMEWORK_ADAPTER
                or target.instance_id != workspace_id or event.actor.external_id != account_id
                or target.address.get("conversation_id") != conversation_id
                or target.address.get("transport") != transport):
            raise ValueError("framework.run_scope_invalid")
        return record

    def _run_handle(self, record) -> str:
        target = record.root_event.reply_target
        return self._handle_for_scope(str(record.state.run_id), target.instance_id,
            record.root_event.actor.external_id, target.address["conversation_id"], target.address["transport"])

    def _handle_for_scope(self, run_id: str, workspace_id: str, account_id: str,
                          conversation_id: str, transport: str) -> str:
        payload = [run_id, workspace_id, account_id, conversation_id, transport]
        return hmac.new(self._handle_key, json.dumps(payload, sort_keys=True).encode("utf-8"), hashlib.sha256).hexdigest()

    def observe(self, *, workspace_id: str, account_id: str, conversation_id: str,
                transport: str, message_ids: list[str] | None = None, include_runs: bool = True,
                request_ids: list[str] | None = None, run_cursor: int | None = None,
                payload_budget: int = 176 * 1024 - 4096, reserve_bytes: int = 0) -> dict:
        _delivery_target({"workspace_id": workspace_id, "account_id": account_id,
                          "conversation_id": conversation_id, "transport": transport}, _hex(workspace_id, 32))
        _hex(account_id, 64 if transport == "personal" else 32)
        if message_ids is not None and (not isinstance(message_ids, list)
                or any(not isinstance(item, str) or not item or len(item) > 256 for item in message_ids)):
            raise ValueError("framework.request_invalid")
        if type(include_runs) is not bool:
            raise ValueError("framework.request_invalid")
        if run_cursor is not None and (type(run_cursor) is not int or run_cursor < 1):
            raise ValueError("framework.request_invalid")
        if request_ids is not None and (not isinstance(request_ids, list) or any(not isinstance(item, str) for item in request_ids)):
            raise ValueError("framework.request_invalid")
        if type(reserve_bytes) is not int or not 0 <= reserve_bytes < 176 * 1024 - 4096:
            raise ValueError("framework.request_invalid")
        payload_budget -= reserve_bytes
        request_ids = sorted(set(request_ids or []) | set(self.history.framework_part_request_ids(message_ids or [])))
        if not include_runs:
            return {"message_parts": self.history.framework_message_parts(message_ids or [])}
        runs = []
        next_cursor = None
        consumed = 0
        scan_cursor = run_cursor
        links = self.history.framework_runs(workspace_id=workspace_id, account_id=account_id,
            conversation_id=conversation_id, request_ids=request_ids, cursor=scan_cursor)
        for link in links[:HISTORY_PAGE_SIZE]:
            projection = (json.loads(link["cached_projection_json"]) if not link["active"]
                          and link["cached_projection_json"] else self._project_run(link, workspace_id,
                              account_id, conversation_id, transport))
            projection["run_handle"] = self._handle_for_scope(link["run_id"], workspace_id, account_id,
                                                             conversation_id, transport)
            size = len(json.dumps(projection, ensure_ascii=False).encode("utf-8"))
            if size > 176 * 1024 - 4096:
                # A legal but oversized prompt must not hide peer runs or expose a partial approval.
                projection = {**projection, "interaction": None, "progress": None,
                              "error_code": "framework.state_projection_too_large"}
                size = len(json.dumps(projection, ensure_ascii=False).encode("utf-8"))
            if runs and consumed + size > payload_budget:
                next_cursor = scan_cursor
                break
            if not runs and size > payload_budget:
                if size <= 176 * 1024 - 4096:
                    next_cursor = link["run_sequence"] + 1
                    break
                raise ValueError("framework.state_projection_too_large")
            runs.append(projection)
            consumed += size
            scan_cursor = link["run_sequence"]
        if next_cursor is None and len(links) > HISTORY_PAGE_SIZE:
            next_cursor = scan_cursor
        return {"framework_runs": runs, "runs_next_cursor": next_cursor, "run_request_ids": request_ids,
                "message_parts": self.history.framework_message_parts(message_ids or [])}

    def _project_run(self, link: dict, workspace_id: str, account_id: str,
                     conversation_id: str, transport: str) -> dict:
        record = self._scoped_record(run_id=link["run_id"], workspace_id=workspace_id,
                                     account_id=account_id, conversation_id=conversation_id, transport=transport)
        state = record.state
        pending = state.pending_interaction
        responses = self.application.runtime.inspect_run_responses(state.run_id)
        failure = next((item for item in reversed(responses) if item.status in {
            ResponseDeliveryStatus.DEAD_LETTER, ResponseDeliveryStatus.PUBLICATION_UNCERTAIN,
        } and item.error_code != "framework.run_cancelled"), None)
        unsettled = any(item.status not in {ResponseDeliveryStatus.DELIVERED,
                        ResponseDeliveryStatus.DEAD_LETTER, ResponseDeliveryStatus.PUBLICATION_UNCERTAIN}
                        for item in responses)
        # Failed state and its durable error intent commit before outbox publication.
        intent = record.terminal_response_intent
        if intent is not None and response_id_for_emission(state.run_id, intent.emission_key) not in {item.response_id for item in responses}:
            unsettled = True
        delivery_failure = failure is not None or link["delivery_error"] is not None
        delivery_status = ("publication_uncertain" if link.get("delivery_failure_status") == "publication_uncertain"
                           or (failure is not None and failure.status == ResponseDeliveryStatus.PUBLICATION_UNCERTAIN)
                           else "failed" if delivery_failure else "pending" if unsettled else "delivered")
        from .sidecar_application import _public_conversation_run_failure, _public_conversation_response_failure
        response_error = next((item.response for item in reversed(responses) if item.response is not None
                               and item.response.kind == HubResponseKind.ERROR), None)
        error_code = (_public_delivery_error(link["delivery_error"] or failure.error_code) if delivery_failure
                      else _public_conversation_response_failure(response_error)[0] if response_error is not None
                      else _public_conversation_run_failure(state)[0] if state.status in {HubRunStatus.FAILED, HubRunStatus.TIMED_OUT}
                      else None)
        terminal = state.status in {HubRunStatus.COMPLETED, HubRunStatus.FAILED, HubRunStatus.CANCELLED, HubRunStatus.TIMED_OUT}
        projection = {
            "run_id": str(state.run_id), "request_id": link["request_id"],
            "status": "failed" if delivery_failure or response_error is not None else state.status.value,
            "phase": state.phase.value if state.phase else None, "revision": state.revision,
            "terminal": (terminal and not unsettled) or delivery_failure,
            "run_handle": self._run_handle(record), "delivery_status": delivery_status,
            "error_code": error_code,
            "progress": json.loads(link["progress_json"]) if link["progress_json"] else None,
            "interaction": None if pending is None else {
                "interaction_id": str(pending.interaction_id), "kind": pending.kind.value,
                "prompt": pending.prompt, "subject": pending.subject,
                "expected_format": pending.expected_format,
                "expires_at": pending.expires_at.isoformat() if pending.expires_at else None,
            },
        }
        if terminal and not unsettled:
            self.history.cache_framework_run(link["run_id"], projection)
        return projection

    def mutate(self, operation: str, payload: dict) -> dict:
        common = {"workspace_id", "account_id", "conversation_id", "transport", "mutation_id", "run_id", "run_handle"}
        respond = operation == "framework.interaction.respond"
        _keys(payload, common | ({"interaction_id", "kind", "text", "decision"} if respond else set()), required=common)
        mutation_id = _hex(payload["mutation_id"], 32)
        fingerprint = hashlib.sha256(json.dumps({"operation": operation, **payload}, sort_keys=True).encode("utf-8")).hexdigest()
        with self._mutation_lock:
            record = self._scoped_record(**{key: payload[key] for key in (
                "run_id", "workspace_id", "account_id", "conversation_id", "transport")})
            receipt_scope = {key: payload[key] for key in ("workspace_id", "account_id", "mutation_id")}
            replay = self.history.framework_mutation(**receipt_scope)
            if replay is not None:
                if replay["fingerprint"] != fingerprint:
                    raise ValueError("framework.mutation_conflict")
                return {**replay["result"], "duplicate": True}
            deduplication_key = f"framework-interaction:{payload['workspace_id']}:{payload['account_id']}:{mutation_id}"
            if respond:
                committed = next((event for event in record.interaction_events
                                  if event.deduplication_key == deduplication_key), None)
                if committed is not None:
                    if committed.metadata.get("framework_mutation_fingerprint") != fingerprint:
                        raise ValueError("framework.mutation_conflict")
                    if self._submit is None:
                        raise ValueError("framework.host_authority_unavailable")
                    result = self._submit(committed).model_dump(mode="json")
                    self.history.record_framework_mutation(**receipt_scope, fingerprint=fingerprint, result=result)
                    return result
            handle = payload["run_handle"]
            if not isinstance(handle, str) or not hmac.compare_digest(handle, self._run_handle(record)):
                raise ValueError("framework.run_handle_stale")
            if respond:
                if self._submit is None:
                    raise ValueError("framework.host_authority_unavailable")
                pending = record.state.pending_interaction
                if (pending is None or pending.interaction_id != payload.get("interaction_id")
                        or pending.kind.value != payload.get("kind")
                        or (pending.expires_at is not None and pending.expires_at <= utc_now())):
                    raise ValueError("framework.interaction_stale")
                if pending.kind == InteractionKind.INPUT:
                    if set(payload) != common | {"interaction_id", "kind", "text"}:
                        raise ValueError("framework.interaction_response_invalid")
                    text = payload["text"]
                    if not isinstance(text, str) or not text.strip() or len(text) > 4000 or len(text.encode("utf-8")) > 16000:
                        raise ValueError("framework.message_text_invalid")
                    content, decision = [TextContentPart(text=text)], None
                else:
                    if set(payload) != common | {"interaction_id", "kind", "decision"} or payload["decision"] not in {"approve", "reject"}:
                        raise ValueError("framework.interaction_response_invalid")
                    content = []
                    decision = InteractionDecision.ACCEPTED if payload["decision"] == "approve" else InteractionDecision.REJECTED
                root = record.root_event
                event = InboundEvent(
                    deduplication_key=deduplication_key,
                    occurred_at=utc_now(), event_type=EventType.INTERACTION_RESPONSE,
                    source=root.source, actor=root.actor, session=root.session,
                    direct_user_interaction=True, reply_target=root.reply_target,
                    payload=InteractionResponsePayload(run_id=record.state.run_id,
                        interaction_id=pending.interaction_id, interaction_kind=pending.kind,
                        content=content, decision=decision),
                    metadata={"framework_mutation_fingerprint": fingerprint},
                )
                submitted = self._submit(event)
                result = submitted.model_dump(mode="json")
                if not submitted.accepted:
                    return result
                if submitted.confirmation_authorization is not None and submitted.confirmation_authorization.value == "denied":
                    raise ValueError("framework.interaction_forbidden")
            else:
                state = self.application.runtime.cancel_run(record.state.run_id, reason="framework_user_cancelled")
                result = {"run_id": str(state.run_id), "status": state.status.value, "accepted": True}
            self.history.record_framework_mutation(**receipt_scope, fingerprint=fingerprint, result=result)
            return result

    def _feedback(self, result) -> None:
        response = result.response
        address = response.reply_target.address
        self.application.runtime.submit_event(InboundEvent(
            deduplication_key=f"framework-feedback:{response.response_id}",
            occurred_at=utc_now(),
            event_type=EventType.SYSTEM_EVENT,
            source=SourceContext(adapter="beichen_internal", instance_id=response.reply_target.instance_id,
                                 module_id=FRAMEWORK_CONNECTOR_ID),
            actor=ActorReference(kind=ActorKind.SERVICE, external_id=FRAMEWORK_CONNECTOR_ID,
                                 display_name="Framework delivery"),
            session=SessionContext(session_id=address["session_id"], scope=SessionScope.INTERNAL),
            payload=SystemEventPayload(
                event_name=FRAMEWORK_FEEDBACK_EVENT,
                content=[TextContentPart(text="易辰框架消息未确认送达。这是系统投递反馈，不是用户消息。"
                                             "可能已送达时不要自动重发；必要时联系核心管理员报修。")],
                data={"response_id": response.response_id, "run_id": response.run_id,
                      "status": result.status.value, "error_code": result.error_code,
                      "workspace_id": response.reply_target.instance_id,
                      "conversation_id": address["conversation_id"]},
            ),
            metadata={"trusted_internal_event": True},
        ))


def _consumer(workspace_id: str) -> str:
    return f"framework:{workspace_id}"


def _keys(payload: dict, allowed: set[str], *, required: set[str] = frozenset()) -> None:
    if not isinstance(payload, dict) or set(payload) - allowed or required - set(payload):
        raise ValueError("framework.request_invalid")


def _hex(value: Any, length: int) -> str:
    if not isinstance(value, str) or len(value) != length or any(char not in "0123456789abcdef" for char in value):
        raise ValueError("framework.scope_invalid")
    return value


def _response_target(response, workspace_id: str) -> dict:
    target = response.reply_target.address
    _delivery_target(target, workspace_id)
    return target


def _delivery_target(target: dict, workspace_id: str) -> None:
    if (target.get("workspace_id") != workspace_id
            or target.get("transport") not in {"server", "personal"}):
        raise ValueError("framework.delivery_scope_invalid")
    _hex(target.get("conversation_id"), 64 if target["transport"] == "personal" else 32)
    if target["transport"] == "personal":
        account = _hex(target.get("account_id"), 64)
        if account != target["conversation_id"]:
            raise ValueError("framework.history_scope_invalid")


def _response_text(response) -> str:
    parts = []
    for item in response.items:
        if isinstance(item, ResponseTextItem):
            parts.append(item.text)
        elif isinstance(item, ResponseErrorItem):
            from .sidecar_application import _public_conversation_error_failure
            code, _ = _public_conversation_error_failure(item)
            parts.append(f"本次对话失败（{code}）")
        elif isinstance(item, (ResponseInputRequestItem, ResponseConfirmationRequestItem)):
            continue
        elif isinstance(item, ResponseStatusItem):
            continue
        else:
            raise ValueError("framework.response_type_unsupported")
    text = "\n".join(parts)
    if not text and response.kind != HubResponseKind.INTERACTION:
        raise ValueError("framework.response_text_invalid")
    return text


def _text_parts(text: str) -> list[dict]:
    if not isinstance(text, str) or not text:
        raise ValueError("framework.response_text_invalid")
    # These are the established server-message bounds, not a limit on the logical response.
    parts = []
    start = 0
    while start < len(text):
        end = min(start + 4000, len(text))
        while len(text[start:end].encode("utf-8")) > 16000:
            end -= 1
        parts.append({"ordinal": len(parts), "text": text[start:end]})
        start = end
    return parts


def _part_id(response_id: str, ordinal: int, count: int) -> str:
    return response_id if count == 1 else f"{response_id}:part:{ordinal}"


def _public_delivery_error(code: str | None) -> str:
    if code in {
        "framework.response_type_unsupported", "framework.response_text_invalid",
        "framework.history_write_failed", "framework.delivery_failed", "framework.publication_uncertain",
        "beichen.framework_publish_rejected", "beichen.framework_publish_failed",
        "response_lease_expired_after_publication_started", "response_retry_disallowed_after_publication_started",
    }:
        return code
    return "framework.delivery_failed"


def _compressed_avatar(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) > 2_000_000 or not value.startswith("data:image/") or ";base64," not in value:
        raise ValueError("framework.avatar_invalid")
    data = base64.b64decode(value.split(";base64,", 1)[1], validate=True)
    with Image.open(io.BytesIO(data)) as source:
        if source.width * source.height > 16_000_000:
            raise ValueError("framework.avatar_too_large")
        avatar = ImageOps.exif_transpose(source).convert("RGBA")
        avatar.thumbnail((128, 128))
        background = Image.new("RGB", avatar.size, "white")
        background.paste(avatar, mask=avatar.getchannel("A"))
        output = io.BytesIO()
        background.save(output, format="JPEG", quality=75, optimize=True)
    result = "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    if len(result) > 32768:
        raise ValueError("framework.avatar_too_large")
    return result
