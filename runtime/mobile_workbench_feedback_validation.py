"""Local feedback data checks, not source admission or execution authority.

The builder extracts the deterministic body of the immutable Android
``agent_tasks/workbench_delivery.py::deliver_workbench_feedback``. It follows
Desktop W01's ``build_workbench_feedback_from_task`` extraction, but does not
import its ACK fields, native proof types, or repository/submit extensions.

The caller must already hold the original Core owner's SQLite transaction;
these checks neither open a transaction nor issue a source seal, permission,
ACK, or executable basis. The separate Android-owned W01 purpose/registration
path owns pre-adapt and duplicate guards; this module remains pure data checks.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from core.beichen_hub.agent_tasks.contracts import AgentTask, feedback_event_id_for_task
from core.beichen_hub.agent_tasks.event_factory import build_agent_task_feedback_event
from core.beichen_hub.agent_tasks.repository import SQLiteAgentTaskRepository
from core.beichen_hub.agent_tasks.workbench_delivery import feedback_from_task
from core.beichen_hub.contracts import InboundEvent, RunId
from core.beichen_hub.information_control.adapters import LegacyInboundEventAdapter
from core.beichen_hub.information_control.contracts import ChannelNormalizedInformation, ChannelPath
from core.beichen_hub.run_repository import RunRecord
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository


def build_workbench_feedback_from_task(task: AgentTask, owner_event: InboundEvent) -> InboundEvent:
    """Reuse the original factory with one owner snapshot and no IO."""
    feedback = feedback_from_task(task)
    if feedback is None or feedback.feedback_event_id is None:
        raise ValueError("workbench feedback is not deliverable")
    feedback = feedback.model_copy(update={
        "conversation_context": {
            "source_adapter": owner_event.source.adapter[:128],
            "source_instance": (owner_event.source.instance_id or "")[:128],
            "source_module": (owner_event.source.module_id or "")[:128],
            "session_scope": owner_event.session.scope.value[:64],
            "session_external_id": (owner_event.session.external_id or "")[:256],
            "actor_display_name": (owner_event.actor.display_name or "")[:128],
            "actor_external_id": (owner_event.actor.external_id or "")[:256],
        }
    })
    return build_agent_task_feedback_event(
        feedback, session=owner_event.session, execution=owner_event.execution,
        context_event=owner_event,
    )


@dataclass(frozen=True, slots=True)
class WorkbenchFeedbackData:
    """Ordinary inspection data; constructing it confers no authority."""

    task: AgentTask
    owner: RunRecord
    event: InboundEvent
    owner_path: ChannelPath
    feedback_run_id: RunId | None


class WorkbenchFeedbackValidator:
    """Read actual Task/Run/inbound rows in the caller's existing transaction."""

    def __init__(self, runs: SQLiteRunRepository, tasks: SQLiteAgentTaskRepository) -> None:
        if runs._database is not tasks._database:
            raise ValueError("workbench feedback owners must share the original database")
        self._runs = runs
        self._tasks = tasks
        self._database = runs._database

    def validate_in_transaction(
        self,
        connection: sqlite3.Connection,
        event: InboundEvent,
        *,
        expected_task: AgentTask,
        expected_feedback_run_id: RunId | None = None,
        normalized_information: ChannelNormalizedInformation | None = None,
    ) -> WorkbenchFeedbackData:
        if connection is not self._database._require_connection() or not connection.in_transaction:
            raise ValueError("workbench feedback requires the original active transaction")
        rows = connection.execute(
            "SELECT * FROM agent_tasks WHERE feedback_event_id = ?", (event.event_id,),
        ).fetchall()
        if len(rows) != 1:
            raise ValueError("workbench feedback task is unavailable or ambiguous")
        task = self._tasks._decode(rows[0])
        if task.task_kind != "workbench_task" or not task.status.terminal or task.finished_at is None:
            raise ValueError("workbench feedback task is not terminal")
        if not isinstance(expected_task, AgentTask) or task != expected_task:
            raise ValueError("workbench feedback task snapshot changed")
        if task.feedback_event_id != feedback_event_id_for_task(task.task_id):
            raise ValueError("workbench feedback event id is not the original task id")

        owner = self._read_run(connection, task.owner_run_id)
        owner_rows = connection.execute(
            "SELECT * FROM inbound_events WHERE event_id = ?", (owner.root_event.event_id,),
        ).fetchall()
        if len(owner_rows) != 1 or str(owner_rows[0]["run_id"]) != str(task.owner_run_id):
            raise ValueError("workbench feedback owner inbound mapping changed")
        if self._read_event(owner_rows[0]) != owner.root_event:
            raise ValueError("workbench feedback owner event changed")

        expected_event = build_workbench_feedback_from_task(task, owner.root_event)
        self._verify_factory(expected_event, event)
        owner_path = LegacyInboundEventAdapter().channel_path(owner.root_event)
        if owner.scheduling_key != owner_path.path_key:
            raise ValueError("workbench feedback owner path changed")
        if normalized_information is not None and (
            normalized_information.path != owner_path
            or normalized_information.idempotency_key != event.deduplication_key
        ):
            raise ValueError("workbench feedback normalized path changed")

        feedback_rows = connection.execute(
            "SELECT * FROM inbound_events WHERE event_id = ? OR deduplication_key = ?",
            (event.event_id, event.deduplication_key),
        ).fetchall()
        if not feedback_rows:
            if expected_feedback_run_id is not None or task.feedback_accepted_at is not None:
                raise ValueError("workbench feedback inbound mapping is unavailable")
            return WorkbenchFeedbackData(task, owner, event, owner_path, None)
        if len(feedback_rows) != 1:
            raise ValueError("workbench feedback inbound mapping is ambiguous")
        row = feedback_rows[0]
        stored_event = self._read_event(row)
        self._verify_factory(expected_event, stored_event)
        feedback_run_id = str(row["run_id"])
        if expected_feedback_run_id is not None and feedback_run_id != str(expected_feedback_run_id):
            raise ValueError("workbench feedback run mapping changed")
        feedback_run = self._read_run(connection, feedback_run_id)
        if feedback_run.root_event != stored_event or feedback_run.scheduling_key != owner.scheduling_key:
            raise ValueError("workbench feedback run event or path changed")
        return WorkbenchFeedbackData(task, owner, stored_event, owner_path, feedback_run_id)

    @staticmethod
    def _verify_factory(expected: InboundEvent, event: InboundEvent) -> None:
        # Intake time is the only permitted nonbusiness drift. Stored bytes stay unchanged.
        if expected.model_copy(update={"received_at": event.received_at}) != event:
            raise ValueError("workbench feedback does not match the original factory")

    def _read_payload(self, row: sqlite3.Row):
        value = self._runs._codec.decode(
            codec=str(row["payload_codec"]), payload=bytes(row["payload"]),
            sha256=str(row["payload_sha256"]),
        )
        encoded = self._runs._codec.encode(value)
        if encoded.sha256 != str(row["payload_sha256"]) or encoded.uncompressed_bytes != row["payload_bytes"]:
            raise ValueError("workbench feedback stored payload integrity changed")
        return value

    def _read_event(self, row: sqlite3.Row) -> InboundEvent:
        event = InboundEvent.model_validate(self._read_payload(row))
        if event.event_id != row["event_id"] or event.deduplication_key != row["deduplication_key"]:
            raise ValueError("workbench feedback inbound event keys changed")
        return event

    def _read_run(self, connection: sqlite3.Connection, run_id: RunId) -> RunRecord:
        row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("workbench feedback run is unavailable")
        self._read_payload(row)
        record = self._runs._decode_available_record(row)
        if (
            str(record.state.run_id) != str(row["run_id"])
            or record.state.status.value != row["status"]
            or record.state.revision != row["revision"]
            or record.state.inbound_event_id != record.root_event.event_id
        ):
            raise ValueError("workbench feedback run keys changed")
        return record
