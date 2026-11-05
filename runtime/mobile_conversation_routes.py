"""Android-only proactive text, with the existing native outbox as its receipt."""
from __future__ import annotations

import json
import threading

from core.beichen_hub.capabilities.provider import CapabilityRegistration
from core.beichen_hub.contracts import (
    CapabilityDefinition, CapabilityFailurePolicy, CapabilitySideEffect, EventType,
    HubResponseKind, OutboundIntentStatus, OutboundSegmentReceipt,
    OutboundSegmentStatus, OutboundSendRequest, ResponseDeliveryStatus,
    ResponseTextItem, ScheduleOccurrence, ScheduleOwnership, SessionScope,
    response_id_for_emission,
)
from core.beichen_hub.errors import HUB_RESPONSE_DELIVERY_NOT_FOUND, HubRuntimeError
from core.beichen_hub.outbound import stable_outbound_route
from core.beichen_hub.scheduling.event_factory import event_for_occurrence, notification_event_for_occurrence
from core.beichen_hub.automation_event_policy import AUTOMATION_NOTIFICATION_EVENT


CONNECTOR = "native.interaction.mobile"
INSTANCE = "native-default"
INTENT_METADATA = "mobile_outbound_intent_id"
SCHEDULE_METADATA = "mobile_scheduled_origin"
TARGET_UNAVAILABLE = "mobile.conversation.target_unavailable"


def _fail(code=TARGET_UNAVAILABLE):
    raise HubRuntimeError(code, "The current Yichen mobile conversation is unavailable.", retryable=False)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate native target response field")
        value[key] = item
    return value


class _Handler:
    def __init__(self, router, send):
        self.router, self.send = router, send

    def execute(self, arguments, context):
        return self.router.execute(arguments, context, send=self.send)


class MobileConversationRouter:
    provider_id = "android_native_conversation"

    def __init__(self, owner, target_port=None):
        self.owner, self.host, self.target_port = owner, owner.formal_host, target_port
        self._pump_lock = threading.Lock()

    def load(self):
        schema = OutboundSendRequest.model_json_schema()
        schema["properties"].pop("expected_route_revision")
        schema["required"] = [key for key in schema["required"] if key != "expected_route_revision"]
        return (
            CapabilityRegistration(definition=CapabilityDefinition(
                capability_id="beichen.outbound.list_routes", llm_name="beichen_outbound_list_routes",
                description="List only the existing visible original conversation in this Yichen mobile app, including the verified creator conversation of an original scheduled task. No external channels.",
                input_schema={"type": "object", "properties": {"query": {"type": "string", "maxLength": 128}},
                              "additionalProperties": False}, side_effect=CapabilitySideEffect.READ),
                handler=_Handler(self, False)),
            CapabilityRegistration(definition=CapabilityDefinition(
                capability_id="beichen.outbound.send_text", llm_name="beichen_outbound_send_text",
                description="Queue proactive text to the verified original Yichen mobile conversation. queued is not delivery; only its durable UI receipt is acked. No external channels.",
                input_schema=schema, side_effect=CapabilitySideEffect.EXTERNAL,
                failure_policy=CapabilityFailurePolicy.CONTINUE), handler=_Handler(self, True)),
        )

    def _available(self, session_id):
        if self.target_port is None or not isinstance(session_id, str) or not 0 < len(session_id) <= 128:
            return False
        try:
            raw = self.target_port.resolve(session_id)
            if not isinstance(raw, str) or len(raw.encode("utf-8")) > 1024:
                return False
            value = json.loads(raw, object_pairs_hook=_unique_object)
            return (isinstance(value, dict) and set(value) == {"schema_version", "available"}
                    and value["schema_version"] == "1.0" and type(value["available"]) is bool
                    and value["available"])
        except Exception:
            return False

    def _target(self, run_id):
        self.host.governance.authorize(self.host.scope, action="formal_memory.read")
        record = self.owner.app.runtime_state.run_repository.get(run_id)
        if self.is_scheduled_run(record):
            target, scope = self._scheduled_target(record)
            return record, target, scope
        record = self.host.trusted_run(run_id, read_only=True)
        original = record
        if record.root_event.metadata.get("beichen_agent_task_feedback") is True:
            if self.owner.workbench_gateway is None:
                _fail("mobile.channels.workbench_parent_binding_required")
            owner_id = self.owner.workbench_gateway.registered_feedback_owner(run_id, record)
            if owner_id is None:
                _fail("mobile.conversation.run_binding_invalid")
            original = self.host.trusted_run(owner_id, read_only=True)
        event = original.root_event
        target = event.reply_target
        expected = self.host.governance.trusted_host_scope(event.session.session_id)
        if (target is None or target.adapter != "native_frontend" or target.instance_id != INSTANCE
                or event.source.adapter != "native_frontend" or event.source.instance_id != INSTANCE
                or target.address.get("session_id") != event.session.session_id
                or record.root_event.session.session_id != event.session.session_id
                or event.source.metadata.get("beichen_trusted_host_scope") != expected):
            _fail("mobile.conversation.run_binding_invalid")
        return record, target, expected

    @staticmethod
    def is_scheduled_run(record):
        event = record.root_event
        return (event.event_type == EventType.SCHEDULED_TASK_TRIGGER
                and event.source.adapter == "beichen_internal"
                and event.session.scope == SessionScope.INTERNAL
                and event.metadata.get("trusted_internal_event") is True
                and event.metadata.get("beichen_automation_task") is True)

    @staticmethod
    def is_schedule_review(record):
        event = record.root_event
        return (event.event_type == EventType.SYSTEM_EVENT
                and event.source.adapter == "beichen_internal"
                and event.payload.event_name == AUTOMATION_NOTIFICATION_EVENT
                and event.metadata.get("notification") is True)

    def _scheduled_target(self, record, _seen=None):
        seen = set(_seen or ())
        if record.state.run_id in seen:
            _fail("mobile.conversation.run_binding_invalid")
        seen.add(record.state.run_id)
        event = record.root_event
        repository = self.owner.app.runtime_state.schedules
        review = self.is_schedule_review(record)
        if review:
            key = event.payload.data.get("occurrence_key")
            schedule_id = event.payload.data.get("schedule_id")
        elif self.is_scheduled_run(record):
            key = event.payload.metadata.get("occurrence_key")
            schedule_id = event.payload.schedule_id
        else:
            _fail("mobile.conversation.run_binding_invalid")
        if not isinstance(key, str):
            _fail("mobile.conversation.run_binding_invalid")
        try:
            row = repository._database.read_one(
                "SELECT * FROM schedule_occurrences WHERE occurrence_key=? AND schedule_id=?",
                (key, schedule_id))
            if row is None:
                _fail("mobile.conversation.run_binding_invalid")
            occurrence = ScheduleOccurrence.model_validate(repository._decode_payload(row))
            task = repository.get(occurrence.schedule_id)
            if review and (not task.notify_beichen or not occurrence.notification_prompt
                           or occurrence.status.value not in {"completed", "failed"}):
                _fail("mobile.conversation.run_binding_invalid")
            expected = (notification_event_for_occurrence if review else event_for_occurrence)(task, occurrence)
            indexed = self.owner.app.runtime_state.run_repository.find_by_deduplication_key(expected.deduplication_key)
            creator = self.owner.app.runtime_state.run_repository.get(task.created_by_run_id) if task.created_by_run_id else None
        except (HubRuntimeError, ValueError):
            _fail("mobile.conversation.run_binding_invalid")
        # Original registration can precede mark_submitted; its indexed event is
        # the authority in that gap, not an invented occurrence/run association.
        if (task.ownership != ScheduleOwnership.FREE_PLAN or creator is None or indexed is None
                or indexed.state.run_id != record.state.run_id
                or (occurrence.notification_run_id if review else occurrence.run_id) not in {None, record.state.run_id}
                or (occurrence.notification_event_id if review else occurrence.trigger_event_id) not in {None, event.event_id}
                or event.event_id != expected.event_id or event.deduplication_key != expected.deduplication_key
                or event.source != expected.source or event.actor != expected.actor
                or event.session != expected.session or event.reply_target is not None
                or event.metadata != expected.metadata):
            _fail("mobile.conversation.run_binding_invalid")
        origin = creator.root_event
        target = task.reply_target
        if (origin.metadata.get("beichen_agent_task_feedback") is True
                or task.source != origin.source or task.actor != origin.actor
                or task.session != origin.session or target != origin.reply_target):
            _fail("mobile.conversation.run_binding_invalid")
        # A real autonomous follow-up retains its actual internal creator audit;
        # only the verified ancestor supplies the original human conversation.
        if self.is_scheduled_run(creator) or self.is_schedule_review(creator):
            if target is not None:
                _fail("mobile.conversation.run_binding_invalid")
            return self._scheduled_target(creator, seen)
        if (task.source.adapter != "native_frontend" or task.source.instance_id != INSTANCE
                or target is None or target.adapter != "native_frontend" or target.instance_id != INSTANCE
                or target.address.get("session_id") != task.session.session_id):
            _fail("mobile.conversation.run_binding_invalid")
        scope = self.host.governance.trusted_host_scope(task.session.session_id)
        saved = task.source.metadata.get("beichen_trusted_host_scope")
        generation = saved.get("desktop_worker_generation") if isinstance(saved, dict) else None
        # A durable plan keeps its original creation audit. Live authorization is
        # current; its owner/principal/workspace/target must still be the same.
        if (type(generation) is not int or generation < 1
                or saved != {**scope, "desktop_worker_generation": generation}):
            _fail("mobile.conversation.run_binding_invalid")
        return target, scope

    def _route(self, run_id):
        record, target, scope = self._target(run_id)
        session_id = target.address["session_id"]
        if not self._available(session_id):
            return None
        return stable_outbound_route(owner_id=scope["owner_id"], principal_id=scope["principal_id"],
            connector_id=CONNECTOR, connector_instance=INSTANCE,
            display_label="Current Yichen mobile conversation", channel_kind="mobile_conversation", route_revision=1,
            physical_target={"session_id": session_id, "workspace_id": scope["workspace_id"],
                             "origin_session_id": session_id})

    @staticmethod
    def _scheduled_metadata(record):
        return {"schedule_id": record.root_event.payload.schedule_id,
                "occurrence_key": record.root_event.payload.metadata["occurrence_key"]}

    def publish_scheduled_final(self, run_id, trigger_event, items, metadata,
                                emission_key, *, publish, blocking):
        with self.host.identity.authenticated_operation():
            self.host.governance.authorize(self.host.scope, action="mobile.conversation.publish")
            record, target, _ = self._target(run_id)
            if (not self.is_scheduled_run(record) or trigger_event.reply_target is not None
                    or record.state.status.value not in {"running", "completed"}):
                _fail("mobile.conversation.run_binding_invalid")
            if not self._available(target.address["session_id"]):
                self.owner.app.runtime._observe({"event": "response.scheduled_target_unavailable",
                    "run_id": run_id, "schedule_id": record.root_event.payload.schedule_id,
                    "error_code": TARGET_UNAVAILABLE})
                return None
            # Only the outward projection changes; the indexed internal event
            # and the original FINAL payload/emission identity stay untouched.
            projected = trigger_event.model_copy(update={"reply_target": target})
            return publish(run_id, projected, HubResponseKind.FINAL, items,
                {**dict(metadata or {}), SCHEDULE_METADATA: self._scheduled_metadata(record)},
                emission_key, blocking=blocking)

    def execute(self, arguments, context, *, send):
        with self.host.identity.authenticated_operation():
            self.host.governance.authorize(self.host.scope, action="mobile.conversation.send" if send else "mobile.conversation.routes")
            record, _, _ = self._target(str(context.run_id))
            if (context.current_execution_id is None or record.state.status.value != "running"
                    or context.root_event != record.root_event or context.is_cancelled()):
                _fail("mobile.conversation.run_binding_invalid")
            route = self._route(str(context.run_id))
            if not send:
                query = arguments.get("query")
                public = route.public_projection() if route is not None else None
                if public is not None:
                    public.pop("route_revision", None)
                return {"routes": [public] if public is not None and (not query or query in {
                    route.route_id, route.display_label, "mobile", "android"}) else []}
            if route is None or arguments["route_id"] != route.route_id:
                _fail()
            self.owner.app.outbound_routes.upsert((route,))
            intent = self.owner.app.outbound_messaging.request_send(owner_id=route.owner_id,
                principal_id=route.principal_id, origin_run_id=str(context.run_id),
                request=OutboundSendRequest(**arguments, expected_route_revision=route.route_revision))
            if intent.status in {OutboundIntentStatus.FAILED, OutboundIntentStatus.CANCELLED,
                                 OutboundIntentStatus.PUBLICATION_UNCERTAIN, OutboundIntentStatus.QUARANTINED}:
                _fail(intent.error_code or "mobile.conversation.delivery_failed")
            return {"accepted": True, "intent_id": intent.intent_id, "state": intent.status.value}

    @staticmethod
    def _emission(intent):
        return "android-outbound:" + intent.intent_id

    def _response(self, intent):
        try:
            return self.owner.app.runtime.inspect_response(response_id_for_emission(intent.origin_run_id, self._emission(intent)))
        except HubRuntimeError as error:
            if error.code != HUB_RESPONSE_DELIVERY_NOT_FOUND:
                raise
            return None

    def _validate_intent(self, intent):
        if intent.connector_id != CONNECTOR or intent.connector_instance != INSTANCE or not intent.origin_run_id:
            _fail("mobile.conversation.delivery_scope_invalid")
        record, target, scope = self._target(intent.origin_run_id)
        if (intent.owner_id != scope["owner_id"] or intent.principal_id != scope["principal_id"]
                or intent.physical_target != {"session_id": target.address["session_id"],
                    "workspace_id": scope["workspace_id"], "origin_session_id": target.address["session_id"]}):
            _fail("mobile.conversation.delivery_scope_invalid")
        return record, target

    def _validate_response(self, intent, response):
        record, target = self._validate_intent(intent)
        scheduled = (self._scheduled_metadata(record)
                     if self.is_scheduled_run(record) else None)
        if (response.run_id != intent.origin_run_id or response.reply_target != target
                or response.metadata.get(INTENT_METADATA) != intent.intent_id
                or response.metadata.get(SCHEDULE_METADATA) != scheduled
                or response.response_id != response_id_for_emission(intent.origin_run_id, self._emission(intent))
                or len(response.items) != 1 or not isinstance(response.items[0], ResponseTextItem)
                or response.items[0].text != intent.text):
            _fail("mobile.conversation.delivery_scope_invalid")

    def _settle(self, intent, result):
        if result is None or result.response is None:
            return False
        self._validate_response(intent, result.response)
        if result.status == ResponseDeliveryStatus.DELIVERED:
            status, segment, error = OutboundIntentStatus.ACKED, OutboundSegmentStatus.ACKED, None
        elif result.status == ResponseDeliveryStatus.DEAD_LETTER:
            status, segment, error = OutboundIntentStatus.FAILED, OutboundSegmentStatus.FAILED, result.error_code or "mobile.conversation.delivery_failed"
        elif result.status == ResponseDeliveryStatus.PUBLICATION_UNCERTAIN:
            status, segment, error = OutboundIntentStatus.PUBLICATION_UNCERTAIN, OutboundSegmentStatus.PUBLICATION_UNCERTAIN, "mobile.conversation.publication_uncertain"
        else:
            return False
        self.owner.app.outbound_messaging.mark_terminal(intent, expected_status=intent.status,
            status=status, error_code=error, segments=(OutboundSegmentReceipt(ordinal=0, status=segment,
                crossed_send_boundary=result.status != ResponseDeliveryStatus.DEAD_LETTER,
                platform_receipt_id=result.response_id if status == OutboundIntentStatus.ACKED else None,
                error_code=error),))
        return True

    def pump(self, *, limit=16):
        if not self._pump_lock.acquire(blocking=False):
            return
        try:
            with self.host.identity.authenticated_operation():
                self.host.governance.authorize(self.host.scope, action="mobile.conversation.publish")
                intents = self.owner.app.outbound_messaging.claim(connector_id=CONNECTOR,
                    connector_instance=INSTANCE, consumer_id="android-native-outbox", limit=limit)
                for intent in intents:
                    result = self._response(intent)
                    if self._settle(intent, result):
                        continue
                    if result is not None:
                        self.owner.runs.add(intent.origin_run_id)
                        self.owner.app.runtime_state.outbound_intents.transition(intent,
                            expected_status=OutboundIntentStatus.LEASED, next_status=OutboundIntentStatus.QUEUED)
                        continue
                    try:
                        record, target = self._validate_intent(intent)
                        if (record.state.status.value not in {"running", "completed"}
                                or not self._available(target.address["session_id"])):
                            _fail()
                    except HubRuntimeError as error:
                        self.owner.app.outbound_messaging.fail_before_sending(intent.intent_id,
                            consumer_id=intent.lease_consumer_id, lease_id=intent.lease_id, error_code=error.code)
                        continue
                    # Publication is an app-private queue write, not the UI delivery boundary.
                    trigger = record.root_event.model_copy(update={"reply_target": target})
                    metadata = {INTENT_METADATA: intent.intent_id}
                    if self.is_scheduled_run(record):
                        metadata[SCHEDULE_METADATA] = self._scheduled_metadata(record)
                    response = self.owner.app.runtime._publish_response(intent.origin_run_id, trigger,
                        HubResponseKind.PROGRESS, [ResponseTextItem(text=intent.text)],
                        metadata, self._emission(intent))
                    if response is None:
                        self.owner.app.outbound_messaging.fail_before_sending(intent.intent_id,
                            consumer_id=intent.lease_consumer_id, lease_id=intent.lease_id,
                            error_code="mobile.conversation.publication_closed")
                        continue
                    self.owner.runs.add(intent.origin_run_id)
                    self.owner.app.runtime_state.outbound_intents.transition(intent,
                        expected_status=OutboundIntentStatus.LEASED, next_status=OutboundIntentStatus.QUEUED)
        finally:
            self._pump_lock.release()

    def validate_delivery(self, response_id):
        result = self.owner.app.runtime.inspect_response(response_id)
        response = result.response
        if response is None:
            _fail("mobile.conversation.delivery_scope_invalid")
        if INTENT_METADATA not in response.metadata:
            record, target, _ = self._target(response.run_id)
            if (not self.is_scheduled_run(record) or response.kind != HubResponseKind.FINAL
                    or response.inbound_event_id != record.root_event.event_id
                    or response.reply_target != target
                    or response.metadata.get(SCHEDULE_METADATA) != self._scheduled_metadata(record)):
                _fail("mobile.conversation.delivery_scope_invalid")
            return None
        if not isinstance(response.metadata[INTENT_METADATA], str):
            _fail("mobile.conversation.delivery_scope_invalid")
        intent = self.owner.app.runtime_state.outbound_intents.inspect(response.metadata[INTENT_METADATA])
        if intent is None:
            _fail("mobile.conversation.delivery_scope_invalid")
        self._validate_response(intent, response)
        return intent

    def settle_delivery(self, response_id):
        with self.host.identity.authenticated_operation():
            intent = self.validate_delivery(response_id)
            if not intent.status.terminal:
                self._settle(intent, self.owner.app.runtime.inspect_response(response_id))
