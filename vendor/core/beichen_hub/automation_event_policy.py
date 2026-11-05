from __future__ import annotations

import hashlib
import re

from .contracts import (
    ActorKind,
    EventType,
    InboundEvent,
    SessionScope,
    SystemEventPayload,
)


AUTOMATION_SOURCE_MODULE = "beichen.automation"
AUTOMATION_SOURCE_INSTANCE = "automation_scheduler"
AUTOMATION_ACTOR = "beichen-automation-scheduler"
AUTOMATION_REGISTRY_INSTANCE = "automation_registry"
AUTOMATION_REGISTRY_ACTOR = "beichen-automation-registry"
AUTOMATION_NOTIFICATION_EVENT = "beichen.automation.result_notification"
AUTOMATION_FAILURE_EVENT = "beichen.automation.consecutive_failure"

_ALERT_ID = re.compile(r"^autofail_[0-9a-f]{32}$")


def is_trusted_automation_system_event(event: InboundEvent) -> bool:
    """Admit only the two internal automation wakeups built by their owners."""

    payload = event.payload
    if (
        event.event_type != EventType.SYSTEM_EVENT
        or not isinstance(payload, SystemEventPayload)
        or event.reply_target is not None
        or event.execution is None
        or event.source.adapter != "beichen_internal"
        or event.source.module_id != AUTOMATION_SOURCE_MODULE
        or event.actor.kind != ActorKind.SERVICE
        or event.session.scope != SessionScope.INTERNAL
        or event.metadata.get("trusted_internal_event") is not True
        or event.metadata.get("beichen_automation_task") is not True
    ):
        return False
    if payload.event_name == AUTOMATION_NOTIFICATION_EVENT:
        return _is_result_notification(event, payload)
    if payload.event_name == AUTOMATION_FAILURE_EVENT:
        return _is_failure_alert(event, payload)
    return False


def _is_result_notification(
    event: InboundEvent,
    payload: SystemEventPayload,
) -> bool:
    schedule_id = payload.data.get("schedule_id")
    occurrence_key = payload.data.get("occurrence_key")
    if (
        event.source.instance_id != AUTOMATION_SOURCE_INSTANCE
        or event.actor.external_id != AUTOMATION_ACTOR
        or event.metadata.get("notification") is not True
        or event.source.metadata.get("notification") is not True
        or not isinstance(schedule_id, str)
        or not schedule_id
        or not isinstance(occurrence_key, str)
        or not occurrence_key
        or event.metadata.get("schedule_id") != schedule_id
        or event.source.external_event_id != occurrence_key
        or event.session.session_id != f"automation:{schedule_id}"
        or event.session.thread_id != f"notification:{occurrence_key}"
        or event.deduplication_key
        != f"schedule-notification:{occurrence_key}"
    ):
        return False
    digest = hashlib.sha256(
        f"notification:{occurrence_key}".encode("utf-8")
    ).hexdigest()[:32]
    return event.event_id == f"evt_{digest}"


def _is_failure_alert(
    event: InboundEvent,
    payload: SystemEventPayload,
) -> bool:
    alert_id = payload.data.get("alert_id")
    task_id = payload.data.get("task_id")
    consecutive_failures = payload.data.get("consecutive_failures")
    if (
        event.source.instance_id != AUTOMATION_REGISTRY_INSTANCE
        or event.actor.external_id != AUTOMATION_REGISTRY_ACTOR
        or event.metadata.get("automation_failure_alert") is not True
        or not isinstance(alert_id, str)
        or _ALERT_ID.fullmatch(alert_id) is None
        or not isinstance(task_id, str)
        or not task_id
        or payload.data.get("reason") != "sixth_consecutive_failure"
        or not isinstance(consecutive_failures, int)
        or isinstance(consecutive_failures, bool)
        or consecutive_failures < 6
        or event.metadata.get("task_id") != task_id
        or event.source.external_event_id != alert_id
        or event.session.session_id != "automation:maintenance-alerts"
        or event.session.thread_id != task_id
        or event.deduplication_key != f"automation-failure:{task_id}:{alert_id}"
    ):
        return False
    digest = hashlib.sha256(alert_id.encode("ascii")).hexdigest()[:32]
    return event.event_id == f"evt_{digest}"
