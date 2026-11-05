from __future__ import annotations

import sqlite3
import threading
from dataclasses import replace
from typing import Any

from ..confirmation_policy import ConfirmationPolicy
from ..contracts import (
    ConfirmationAuthorization,
    EventType,
    HubRunPhase,
    HubRunState,
    HubRunStatus,
    InboundEvent,
    InteractionKind,
    InteractionResponsePayload,
    InvocationId,
    RunId,
    SubmissionResult,
    utc_now,
)
from ..errors import (
    HUB_INTERACTION_MISMATCH,
    HUB_INVALID_TRANSITION,
    HUB_RUN_NOT_FOUND,
    HUB_RUN_QUARANTINED,
    HUB_STATE_DATABASE_FAILED,
    HubRuntimeError,
)
from ..information_control import (
    ChannelNormalizedInformation,
    LegacyInboundEventAdapter,
)
from ..information_control.repository import SQLiteInformationControlRepository
from ..run_repository import (
    RunRecord,
    NATIVE_RESPONSE_CLOSURE_REASONS,
    TerminalResponseIntent,
    close_native_response_record,
    is_native_default_run,
)
from ..xingshi_graph.codec import EncodedPayload, PayloadCodec
from ..xingshi_graph.sqlite_database import SQLiteDatabase


class SQLiteRunRepository:
    def __init__(
        self,
        database: SQLiteDatabase,
        codec: PayloadCodec,
        *,
        crash_recovery_limit: int = 3,
        information_control: SQLiteInformationControlRepository | None = None,
        information_adapter: LegacyInboundEventAdapter | None = None,
    ) -> None:
        if isinstance(crash_recovery_limit, bool) or crash_recovery_limit < 1:
            raise ValueError("crash recovery limit must be positive")
        self._database = database
        self._codec = codec
        self._config_lock = threading.RLock()
        self._crash_recovery_limit = crash_recovery_limit
        self._information_control = information_control
        self._information_adapter = information_adapter or LegacyInboundEventAdapter()

    def replace_crash_recovery_limit(self, crash_recovery_limit: int) -> None:
        with self._config_lock:
            self._crash_recovery_limit = crash_recovery_limit

    def find_by_deduplication_key(self, key: str) -> RunRecord | None:
        row = self._database.read_one(
            """
            SELECT r.* FROM inbound_events e
            JOIN runs r ON r.run_id = e.run_id
            WHERE e.deduplication_key = ?
            """,
            (key,),
        )
        return self._decode_available_record(row) if row is not None else None

    def register_event(
        self,
        event: InboundEvent,
        *,
        scheduling_key: str,
        confirmation_policy: ConfirmationPolicy,
    ) -> SubmissionResult:
        return self._register_event(
            event,
            scheduling_key=scheduling_key,
            confirmation_policy=confirmation_policy,
            normalized_information=None,
        )

    def register_normalized_event(
        self,
        event: InboundEvent,
        *,
        normalized_information: ChannelNormalizedInformation,
        scheduling_key: str,
        confirmation_policy: ConfirmationPolicy,
    ) -> SubmissionResult:
        if normalized_information.path.path_key != scheduling_key:
            raise ValueError("normalized information scheduling key mismatch")
        return self._register_event(
            event,
            scheduling_key=scheduling_key,
            confirmation_policy=confirmation_policy,
            normalized_information=normalized_information,
        )

    def _register_event(
        self,
        event: InboundEvent,
        *,
        scheduling_key: str,
        confirmation_policy: ConfirmationPolicy,
        normalized_information: ChannelNormalizedInformation | None,
    ) -> SubmissionResult:
        with self._database.transaction() as connection:
            duplicate = connection.execute(
                """
                SELECT r.* FROM inbound_events e
                JOIN runs r ON r.run_id = e.run_id
                WHERE e.deduplication_key = ?
                """,
                (event.deduplication_key,),
            ).fetchone()
            if duplicate is not None:
                record = self._decode_available_record(duplicate)
                return SubmissionResult(
                    event_id=event.event_id,
                    run_id=record.state.run_id,
                    accepted=True,
                    duplicate=True,
                    current_status=record.state.status,
                )
            if event.event_type == EventType.INTERACTION_RESPONSE:
                return self._register_interaction(
                    connection,
                    event,
                    confirmation_policy,
                )
            queue_sequence = self._next_queue_sequence(connection)
            state = HubRunState.create(event.event_id)
            record = RunRecord(
                state=state,
                root_event=event,
                trigger_event=event,
                scheduling_key=scheduling_key,
                queue_sequence=queue_sequence,
            )
            self._insert_record(connection, record)
            self._insert_event(connection, event, state.run_id)
            self._register_information(
                connection,
                event,
                state.run_id,
                normalized_information=normalized_information,
            )
            return SubmissionResult(
                event_id=event.event_id,
                run_id=state.run_id,
                accepted=True,
                scheduled=True,
                current_status=state.status,
            )

    def get(self, run_id: RunId) -> RunRecord:
        row = self._database.read_one(
            "SELECT * FROM runs WHERE run_id = ?",
            (run_id,),
        )
        if row is None:
            raise HubRuntimeError(
                HUB_RUN_NOT_FOUND,
                "Run was not found.",
                details={"run_id": run_id},
            )
        return self._decode_available_record(row)

    def recover_runnable(self) -> list[RunRecord]:
        with self._config_lock:
            crash_recovery_limit = self._crash_recovery_limit
        with self._database.transaction() as connection:
            rows = connection.execute(
                """
                SELECT * FROM runs
                WHERE status IN (?, ?)
                ORDER BY scheduling_key, queue_sequence
                """,
                (
                    HubRunStatus.QUEUED.value,
                    HubRunStatus.RUNNING.value,
                ),
            ).fetchall()
            recovered: list[RunRecord] = []
            for row in rows:
                try:
                    record = self._decode_record(row)
                except Exception as exc:
                    self._quarantine_recovery_record(connection, row, exc)
                    continue
                if record.state.status == HubRunStatus.RUNNING:
                    recovery_count = record.crash_recovery_count + 1
                    record = replace(
                        record,
                        state=(
                            record.state.transition(
                                HubRunStatus.CANCELLED,
                                cancellation_reason=(
                                    "run.crash_recovery_budget_exhausted"
                                ),
                            )
                            if recovery_count > crash_recovery_limit
                            else record.state.recover_after_crash()
                        ),
                        execution_lease_id=None,
                        execution_generation=None,
                        recovered_from_crash=(
                            recovery_count <= crash_recovery_limit
                        ),
                        crash_recovery_count=recovery_count,
                    )
                    self._update_record(connection, record)
                if record.state.status == HubRunStatus.QUEUED:
                    recovered.append(record)
            return recovered

    def list_waiting(self) -> tuple[RunRecord, ...]:
        rows = self._database.read_all(
            """
            SELECT * FROM runs
            WHERE status IN (?, ?)
            ORDER BY scheduling_key, queue_sequence
            """,
            (
                HubRunStatus.WAITING_FOR_INPUT.value,
                HubRunStatus.WAITING_FOR_CONFIRMATION.value,
            ),
        )
        return tuple(self._decode_available_record(row) for row in rows)

    def list_terminal_response_intents(self) -> tuple[RunRecord, ...]:
        rows = self._database.read_all(
            """
            SELECT * FROM runs
            WHERE status IN (?, ?)
            ORDER BY scheduling_key, queue_sequence
            """,
            (
                HubRunStatus.FAILED.value,
                HubRunStatus.TIMED_OUT.value,
            ),
        )
        records = tuple(self._decode_available_record(row) for row in rows)
        return tuple(
            record
            for record in records
            if record.terminal_response_intent is not None
        )

    @staticmethod
    def _quarantine_recovery_record(
        connection: sqlite3.Connection,
        row: Any,
        exc: Exception,
    ) -> None:
        run_id = str(row["run_id"])
        timestamp = utc_now().isoformat()
        connection.execute(
            """
            INSERT OR IGNORE INTO run_recovery_quarantine(
                run_id, original_status, reason_code, error_type,
                payload_sha256, quarantined_at
            ) VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                str(row["status"]),
                "run.recovery_record_invalid",
                type(exc).__name__,
                str(row["payload_sha256"]),
                timestamp,
            ),
        )
        connection.execute(
            """
            UPDATE runs
            SET status = ?, lease_id = NULL, lease_generation = NULL,
                updated_at = ?
            WHERE run_id = ?
            """,
            ("quarantined", timestamp, run_id),
        )

    def claim_for_execution(
        self,
        run_id: RunId,
        *,
        generation: int,
        lease_id: str,
    ) -> RunRecord:
        with self._database.transaction() as connection:
            record = self._get_in_transaction(connection, run_id)
            if record.state.status != HubRunStatus.QUEUED:
                raise HubRuntimeError(
                    HUB_INVALID_TRANSITION,
                    "Only a queued run can be claimed.",
                )
            claimed = replace(
                record,
                state=record.state.transition(HubRunStatus.RUNNING),
                execution_lease_id=lease_id,
                execution_generation=generation,
                recovered_from_crash=False,
            )
            self._update_record(connection, claimed)
            if (
                self._information_control is not None
                and claimed.trigger_event.event_type != EventType.SYSTEM_EVENT
            ):
                self._information_control.claim_inbound_in_transaction(
                    connection,
                    claimed.trigger_event.event_id,
                    claimed.state.run_id,
                    claimed.state.started_at or utc_now(),
                )
            return claimed

    def replace_state(
        self,
        run_id: RunId,
        *,
        expected_revision: int,
        state: HubRunState,
        generation: int | None = None,
        lease_id: str | None = None,
    ) -> RunRecord:
        return self._replace_state(
            run_id,
            expected_revision=expected_revision,
            state=state,
            terminal_response_intent=None,
            generation=generation,
            lease_id=lease_id,
        )

    def replace_state_with_terminal_intent(
        self,
        run_id: RunId,
        *,
        expected_revision: int,
        state: HubRunState,
        terminal_response_intent: TerminalResponseIntent,
        generation: int | None = None,
        lease_id: str | None = None,
    ) -> RunRecord:
        return self._replace_state(
            run_id,
            expected_revision=expected_revision,
            state=state,
            terminal_response_intent=terminal_response_intent,
            generation=generation,
            lease_id=lease_id,
        )

    def _replace_state(
        self,
        run_id: RunId,
        *,
        expected_revision: int,
        state: HubRunState,
        terminal_response_intent: TerminalResponseIntent | None,
        generation: int | None,
        lease_id: str | None,
    ) -> RunRecord:
        with self._database.transaction() as connection:
            record = self._get_in_transaction(connection, run_id)
            self._validate_revision(record, expected_revision, state)
            if terminal_response_intent is not None and state.status not in {
                HubRunStatus.FAILED,
                HubRunStatus.TIMED_OUT,
            }:
                raise HubRuntimeError(
                    HUB_INVALID_TRANSITION,
                    "Terminal response intent requires a failed or timed-out run.",
                )
            self._validate_lease(record, generation, lease_id)
            updated = replace(
                record,
                state=state,
                terminal_response_intent=terminal_response_intent,
                execution_lease_id=(
                    record.execution_lease_id
                    if state.status == HubRunStatus.RUNNING
                    else None
                ),
                execution_generation=(
                    record.execution_generation
                    if state.status == HubRunStatus.RUNNING
                    else None
                ),
            )
            self._update_record(connection, updated)
            return updated

    def advance_phase(
        self,
        run_id: RunId,
        phase: HubRunPhase,
        *,
        current_invocation_id: InvocationId | None = None,
        generation: int | None = None,
        lease_id: str | None = None,
    ) -> RunRecord:
        with self._database.transaction() as connection:
            record = self._get_in_transaction(connection, run_id)
            self._validate_lease(record, generation, lease_id)
            updated = replace(
                record,
                state=record.state.advance_phase(
                    phase,
                    current_invocation_id=current_invocation_id,
                ),
            )
            self._update_record(connection, updated)
            return updated

    def allocate_response_sequence(self, run_id: RunId) -> int:
        with self._database.transaction() as connection:
            record = self._get_in_transaction(connection, run_id)
            sequence = record.next_response_sequence
            self._update_record(
                connection,
                replace(
                    record,
                    next_response_sequence=sequence + 1,
                ),
            )
            return sequence

    def cancel_if_active(self, run_id: RunId, reason: str) -> RunRecord:
        with self._database.transaction() as connection:
            record = self._get_in_transaction(connection, run_id)
            if record.state.status not in {
                HubRunStatus.QUEUED,
                HubRunStatus.RUNNING,
                HubRunStatus.WAITING_FOR_INPUT,
                HubRunStatus.WAITING_FOR_CONFIRMATION,
            }:
                return record
            updated = replace(
                record,
                state=record.state.transition(
                    HubRunStatus.CANCELLED,
                    cancellation_reason=reason,
                ),
                execution_lease_id=None,
                execution_generation=None,
            )
            self._update_record(connection, updated)
            return updated

    def status_counts(self) -> dict[str, int]:
        counts = {status.value: 0 for status in HubRunStatus}
        for row in self._database.read_all(
            "SELECT status, COUNT(*) AS count FROM runs GROUP BY status"
        ):
            counts[str(row["status"])] = int(row["count"])
        return counts

    def close_native_response_delivery(
        self, run_id: RunId, *, reason_code: str
    ) -> RunRecord:
        with self._database.transaction() as connection:
            return self.close_native_response_delivery_in_transaction(
                connection, run_id, reason_code=reason_code
            )

    def close_native_response_delivery_in_transaction(
        self, connection: sqlite3.Connection, run_id: RunId, *, reason_code: str
    ) -> RunRecord:
        record = self._get_in_transaction(connection, run_id)
        updated = close_native_response_record(record, reason_code=reason_code)
        if updated is not record:
            self._update_record(connection, updated)
        return updated

    def close_native_conversations_for_reload_in_transaction(
        self, connection: sqlite3.Connection, *, owner_id: str
    ) -> tuple[str, ...]:
        rows = connection.execute(
            """
            SELECT r.* FROM runs r
            WHERE r.status IN (?, ?, ?, ?, ?, ?)
               OR EXISTS (
                    SELECT 1 FROM response_outbox o
                    WHERE o.run_id = r.run_id AND o.adapter = ?
                      AND o.instance_id = ? AND o.status IN (?, ?)
               )
            ORDER BY r.queue_sequence
            """,
            (
                HubRunStatus.QUEUED.value,
                HubRunStatus.RUNNING.value,
                HubRunStatus.WAITING_FOR_INPUT.value,
                HubRunStatus.WAITING_FOR_CONFIRMATION.value,
                HubRunStatus.FAILED.value,
                HubRunStatus.TIMED_OUT.value,
                "native_frontend",
                "native-default",
                "pending",
                "leased",
            ),
        ).fetchall()
        closed: list[str] = []
        for row in rows:
            record = self._decode_available_record(row)
            if not is_native_default_run(record, owner_id=owner_id):
                continue
            updated = close_native_response_record(
                record, reason_code="native_conversation_reloaded"
            )
            if updated is not record:
                self._update_record(connection, updated)
            closed.append(record.state.run_id)
        return tuple(closed)

    def _register_interaction(
        self,
        connection: sqlite3.Connection,
        event: InboundEvent,
        confirmation_policy: ConfirmationPolicy,
    ) -> SubmissionResult:
        payload = event.payload
        if not isinstance(payload, InteractionResponsePayload):
            raise AssertionError("interaction event has incompatible payload")
        record = self._get_in_transaction(connection, payload.run_id)
        pending = record.state.pending_interaction
        expected_status = {
            InteractionKind.INPUT: HubRunStatus.WAITING_FOR_INPUT,
            InteractionKind.CONFIRMATION: HubRunStatus.WAITING_FOR_CONFIRMATION,
        }[payload.interaction_kind]
        if (
            event.session.session_id != record.root_event.session.session_id
            or record.state.status != expected_status
            or pending is None
            or pending.interaction_id != payload.interaction_id
            or pending.kind != payload.interaction_kind
            or (
                pending.expires_at is not None
                and pending.expires_at <= utc_now()
            )
        ):
            raise HubRuntimeError(
                HUB_INTERACTION_MISMATCH,
                "Interaction response does not match the pending interaction.",
            )
        authorization = ConfirmationAuthorization.NOT_REQUIRED
        if payload.interaction_kind == InteractionKind.CONFIRMATION:
            decision = confirmation_policy.authorize(
                root_event=record.root_event,
                response_event=event,
                pending_interaction=pending,
            )
            authorization = (
                ConfirmationAuthorization.AUTHORIZED
                if decision.authorized
                else ConfirmationAuthorization.DENIED
            )
            if not decision.authorized:
                updated = replace(
                    record,
                    interaction_events=(*record.interaction_events, event),
                )
                self._update_record(connection, updated)
                self._insert_event(connection, event, payload.run_id)
                self._register_information(connection, event, payload.run_id)
                return SubmissionResult(
                    event_id=event.event_id,
                    run_id=payload.run_id,
                    accepted=True,
                    scheduled=False,
                    confirmation_authorization=authorization,
                    current_status=record.state.status,
                )
        updated = replace(
            record,
            state=record.state.transition(HubRunStatus.QUEUED),
            trigger_event=event,
            interaction_events=(*record.interaction_events, event),
            queue_sequence=self._next_queue_sequence(connection),
            execution_lease_id=None,
            execution_generation=None,
        )
        self._update_record(connection, updated)
        self._insert_event(connection, event, payload.run_id)
        self._register_information(connection, event, payload.run_id)
        return SubmissionResult(
            event_id=event.event_id,
            run_id=payload.run_id,
            accepted=True,
            scheduled=True,
            resumed=True,
            confirmation_authorization=authorization,
            current_status=updated.state.status,
        )

    def _register_information(
        self,
        connection: sqlite3.Connection,
        event: InboundEvent,
        run_id: RunId,
        *,
        normalized_information: ChannelNormalizedInformation | None = None,
    ) -> None:
        if (
            self._information_control is None
            or event.event_type == EventType.SYSTEM_EVENT
        ):
            return
        information = normalized_information or self._information_adapter.adapt(event)
        self._information_control.register_admission_in_transaction(
            connection,
            information,
            event_id=event.event_id,
            run_id=run_id,
        )

    def _get_in_transaction(
        self,
        connection: sqlite3.Connection,
        run_id: RunId,
    ) -> RunRecord:
        row = connection.execute(
            "SELECT * FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise HubRuntimeError(HUB_RUN_NOT_FOUND, "Run was not found.")
        return self._decode_available_record(row)

    def _decode_available_record(self, row: Any) -> RunRecord:
        if str(row["status"]) == "quarantined":
            raise HubRuntimeError(
                HUB_RUN_QUARANTINED,
                "The run was quarantined because its persisted record is invalid.",
                details={"run_id": str(row["run_id"])},
            )
        return self._decode_record(row)

    def _insert_record(
        self,
        connection: sqlite3.Connection,
        record: RunRecord,
    ) -> None:
        encoded = self._encode_record(record)
        connection.execute(
            """
            INSERT INTO runs(
                run_id, status, revision, scheduling_key, queue_sequence,
                next_response_sequence, lease_id, lease_generation,
                payload_codec, payload, payload_sha256, payload_bytes,
                updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            self._record_parameters(record, encoded),
        )

    def _update_record(
        self,
        connection: sqlite3.Connection,
        record: RunRecord,
    ) -> None:
        encoded = self._encode_record(record)
        cursor = connection.execute(
            """
            UPDATE runs SET
                status = ?, revision = ?, scheduling_key = ?,
                queue_sequence = ?, next_response_sequence = ?,
                lease_id = ?, lease_generation = ?, payload_codec = ?,
                payload = ?, payload_sha256 = ?, payload_bytes = ?,
                updated_at = ?
            WHERE run_id = ?
            """,
            (*self._record_parameters(record, encoded)[1:], record.state.run_id),
        )
        if cursor.rowcount != 1:
            raise HubRuntimeError(
                HUB_STATE_DATABASE_FAILED,
                "Run state update did not affect one record.",
            )

    def _record_parameters(
        self,
        record: RunRecord,
        encoded: EncodedPayload,
    ) -> tuple[Any, ...]:
        return (
            record.state.run_id,
            record.state.status.value,
            record.state.revision,
            record.scheduling_key,
            record.queue_sequence,
            record.next_response_sequence,
            record.execution_lease_id,
            record.execution_generation,
            encoded.codec,
            encoded.payload,
            encoded.sha256,
            encoded.uncompressed_bytes,
            record.state.updated_at.isoformat(),
        )

    def _encode_record(self, record: RunRecord) -> EncodedPayload:
        return self._codec.encode(
            {
                "state": record.state.model_dump(mode="json"),
                "root_event": record.root_event.model_dump(mode="json"),
                "trigger_event": record.trigger_event.model_dump(mode="json"),
                "interaction_events": [
                    event.model_dump(mode="json")
                    for event in record.interaction_events
                ],
                "recovered_from_crash": record.recovered_from_crash,
                "crash_recovery_count": record.crash_recovery_count,
                "terminal_response_intent": (
                    record.terminal_response_intent.model_dump(mode="json")
                    if record.terminal_response_intent is not None
                    else None
                ),
                "native_response_closed_reason": record.native_response_closed_reason,
            }
        )

    def _decode_record(self, row: Any) -> RunRecord:
        payload = self._codec.decode(
            codec=str(row["payload_codec"]),
            payload=bytes(row["payload"]),
            sha256=str(row["payload_sha256"]),
        )
        closed_reason = payload.get("native_response_closed_reason")
        if closed_reason is not None and closed_reason not in NATIVE_RESPONSE_CLOSURE_REASONS:
            raise ValueError("stored native response closure reason is invalid")
        return RunRecord(
            state=HubRunState.model_validate(payload["state"]),
            root_event=InboundEvent.model_validate(payload["root_event"]),
            trigger_event=InboundEvent.model_validate(
                payload["trigger_event"]
            ),
            scheduling_key=str(row["scheduling_key"]),
            queue_sequence=int(row["queue_sequence"]),
            interaction_events=tuple(
                InboundEvent.model_validate(item)
                for item in payload["interaction_events"]
            ),
            next_response_sequence=int(row["next_response_sequence"]),
            execution_lease_id=row["lease_id"],
            execution_generation=row["lease_generation"],
            recovered_from_crash=bool(
                payload.get("recovered_from_crash", False)
            ),
            crash_recovery_count=int(payload.get("crash_recovery_count", 0)),
            terminal_response_intent=(
                TerminalResponseIntent.model_validate(
                    payload["terminal_response_intent"]
                )
                if payload.get("terminal_response_intent") is not None
                else None
            ),
            native_response_closed_reason=closed_reason,
        )

    def _insert_event(
        self,
        connection: sqlite3.Connection,
        event: InboundEvent,
        run_id: RunId,
    ) -> None:
        encoded = self._codec.encode(event.model_dump(mode="json"))
        connection.execute(
            """
            INSERT INTO inbound_events(
                event_id, deduplication_key, run_id, payload_codec,
                payload, payload_sha256, payload_bytes
            ) VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.deduplication_key,
                run_id,
                encoded.codec,
                encoded.payload,
                encoded.sha256,
                encoded.uncompressed_bytes,
            ),
        )

    @staticmethod
    def _next_queue_sequence(connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT COALESCE(MAX(queue_sequence), 0) + 1 FROM runs"
        ).fetchone()
        return int(row[0])

    @staticmethod
    def _validate_revision(
        record: RunRecord,
        expected_revision: int,
        state: HubRunState,
    ) -> None:
        if record.state.revision != expected_revision:
            raise HubRuntimeError(
                HUB_INVALID_TRANSITION,
                "Run state changed concurrently.",
                retryable=True,
            )
        if state.run_id != record.state.run_id:
            raise HubRuntimeError(
                HUB_INVALID_TRANSITION,
                "Replacement state belonged to another run.",
            )
        if state.revision != expected_revision + 1:
            raise HubRuntimeError(
                HUB_INVALID_TRANSITION,
                "Replacement state does not follow the current revision.",
            )

    @staticmethod
    def _validate_lease(
        record: RunRecord,
        generation: int | None,
        lease_id: str | None,
    ) -> None:
        if generation is None and lease_id is None:
            return
        if (
            generation is None
            or lease_id is None
            or record.execution_generation != generation
            or record.execution_lease_id != lease_id
        ):
            raise HubRuntimeError(
                HUB_INVALID_TRANSITION,
                "Run execution lease is stale.",
                retryable=True,
            )
