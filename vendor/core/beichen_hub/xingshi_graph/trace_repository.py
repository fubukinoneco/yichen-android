from __future__ import annotations

import sqlite3
from typing import Any

from ..contracts import TraceRecord, TraceRecordId
from ..errors import HUB_XINGSHI_TRACE_WRITE_FAILED, HubRuntimeError
from .codec import PayloadCodec
from .sqlite_database import SQLiteDatabase
from ..system_event_journal import SystemEventJournal


class SQLiteTraceRepository:
    def __init__(
        self,
        database: SQLiteDatabase,
        codec: PayloadCodec,
        system_event_journal: SystemEventJournal | None = None,
    ) -> None:
        self._database = database
        self._codec = codec
        self._system_event_journal = system_event_journal

    def save(self, record: TraceRecord) -> None:
        try:
            with self._database.transaction() as connection:
                self.insert(connection, record)
        except Exception as exc:
            raise HubRuntimeError(
                HUB_XINGSHI_TRACE_WRITE_FAILED,
                "The full trace record could not be saved.",
            ) from exc

    def insert(
        self,
        connection: sqlite3.Connection,
        record: TraceRecord,
    ) -> None:
        encoded = self._codec.encode(record.payload)
        connection.execute(
            """
            INSERT INTO trace_records(
                trace_record_id, category, name, severity,
                source_component, run_id, invocation_id, event_id,
                snapshot_id, tool_call_id, generation,
                occurred_at, recorded_at, payload_codec, payload,
                payload_sha256, payload_bytes
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.trace_record_id,
                record.category.value,
                record.name,
                record.severity.value,
                record.source_component,
                record.run_id,
                record.invocation_id,
                record.event_id,
                record.snapshot_id,
                record.tool_call_id,
                record.generation,
                record.occurred_at.isoformat(),
                record.recorded_at.isoformat(),
                encoded.codec,
                encoded.payload,
                encoded.sha256,
                encoded.uncompressed_bytes,
            ),
        )
        if self._system_event_journal is not None:
            self._system_event_journal.record_trace(record)

    def get(self, trace_record_id: TraceRecordId) -> TraceRecord:
        row = self._database.read_one(
            """
            SELECT * FROM trace_records
            WHERE trace_record_id = ?
            """,
            (trace_record_id,),
        )
        if row is None:
            raise KeyError(f"trace record not found: {trace_record_id}")
        return self._decode_row(row)

    def latest_for_run(
        self,
        run_id: str,
        *,
        limit: int = 100,
    ) -> tuple[TraceRecord, ...]:
        rows = self._database.read_all(
            """
            SELECT * FROM trace_records
            WHERE run_id = ?
            ORDER BY row_number DESC
            LIMIT ?
            """,
            (run_id, limit),
        )
        return tuple(self._decode_row(row) for row in rows)

    def latest(self, *, limit: int = 100) -> tuple[TraceRecord, ...]:
        rows = self._database.read_all(
            """
            SELECT * FROM trace_records
            ORDER BY row_number DESC
            LIMIT ?
            """,
            (limit,),
        )
        return tuple(self._decode_row(row) for row in rows)

    def latest_for_event(
        self,
        event_id: str,
        *,
        limit: int = 100,
    ) -> tuple[TraceRecord, ...]:
        rows = self._database.read_all(
            """
            SELECT * FROM trace_records
            WHERE event_id = ?
            ORDER BY row_number DESC
            LIMIT ?
            """,
            (event_id, limit),
        )
        return tuple(self._decode_row(row) for row in rows)

    def _decode_row(self, row: sqlite3.Row) -> TraceRecord:
        payload = self._codec.decode(
            codec=row["payload_codec"],
            payload=bytes(row["payload"]),
            sha256=row["payload_sha256"],
        )
        return TraceRecord.model_validate(
            {
                "trace_record_id": row["trace_record_id"],
                "category": row["category"],
                "name": row["name"],
                "severity": row["severity"],
                "source_component": row["source_component"],
                "run_id": row["run_id"],
                "invocation_id": row["invocation_id"],
                "event_id": row["event_id"],
                "snapshot_id": row["snapshot_id"],
                "tool_call_id": row["tool_call_id"],
                "generation": row["generation"],
                "occurred_at": row["occurred_at"],
                "recorded_at": row["recorded_at"],
                "payload": payload,
            }
        )

    def health(self) -> dict[str, Any]:
        return self._database.health(table_counts=("trace_records", "prompt_snapshots"))
