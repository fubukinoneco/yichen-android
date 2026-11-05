from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ProtocolInvocationPin:
    invocation_id: str
    protocol_id: str
    protocol_version: str
    caller_binding: Mapping[str, Any]
    registry_generation: int = 0
    input_hash: str | None = None
    script_manifest_hash: str | None = None
    parent_operation_id: str | None = None


class ProtocolInvocationJournal(Protocol):
    def start(self) -> int: ...

    def begin(self, pin: ProtocolInvocationPin) -> None: ...

    def record_node(
        self,
        invocation_id: str,
        *,
        node_id: str,
        status: str,
        receipt: Mapping[str, Any] | None,
    ) -> None: ...

    def finish(
        self,
        invocation_id: str,
        *,
        status: str,
        output_hash: str | None = None,
    ) -> None: ...

    def health(self) -> Mapping[str, Any]: ...


class InMemoryProtocolInvocationJournal:
    def __init__(self) -> None:
        self._records: dict[str, dict[str, Any]] = {}

    def start(self) -> int:
        recovered = 0
        for record in self._records.values():
            if record["status"] == "running":
                record["status"] = "recovery_blocked"
                recovered += 1
        return recovered

    def begin(self, pin: ProtocolInvocationPin) -> None:
        if pin.invocation_id in self._records:
            raise ValueError("protocol invocation already exists")
        self._records[pin.invocation_id] = {
            "pin": pin,
            "status": "running",
            "nodes": [],
            "output_hash": None,
        }

    def record_node(
        self,
        invocation_id: str,
        *,
        node_id: str,
        status: str,
        receipt: Mapping[str, Any] | None,
    ) -> None:
        self._records[invocation_id]["nodes"].append(
            {
                "node_id": node_id,
                "status": status,
                "receipt": dict(receipt) if receipt is not None else None,
            }
        )

    def finish(
        self,
        invocation_id: str,
        *,
        status: str,
        output_hash: str | None = None,
    ) -> None:
        self._records[invocation_id]["status"] = status
        self._records[invocation_id]["output_hash"] = output_hash

    def health(self) -> Mapping[str, Any]:
        return {
            "kind": "memory",
            "records": len(self._records),
            "recovery_blocked": sum(
                record["status"] == "recovery_blocked"
                for record in self._records.values()
            ),
        }


class SQLiteProtocolInvocationJournal:
    """Small durable journal for pins and node receipts, not a second runtime."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._legacy_protocol_hash_column = False

    def start(self) -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS protocol_invocations (
                    invocation_id TEXT PRIMARY KEY,
                    protocol_id TEXT NOT NULL,
                    protocol_version TEXT NOT NULL,
                    registry_generation INTEGER NOT NULL DEFAULT 0,
                    input_hash TEXT,
                    script_manifest_hash TEXT,
                    parent_operation_id TEXT,
                    caller_binding_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_node_id TEXT,
                    node_receipts_json TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    output_hash TEXT
                )
                """
            )
            self._ensure_columns(connection)
            self._legacy_protocol_hash_column = any(
                str(row[1]) == "protocol_hash"
                for row in connection.execute(
                    "PRAGMA table_info(protocol_invocations)"
                ).fetchall()
            )
            cursor = connection.execute(
                """
                UPDATE protocol_invocations
                SET status = 'recovery_blocked', finished_at = ?
                WHERE status = 'running'
                """,
                (_utc_text(),),
            )
            return max(0, cursor.rowcount)

    def begin(self, pin: ProtocolInvocationPin) -> None:
        with self._lock, self._connect() as connection:
            if self._legacy_protocol_hash_column:
                # Existing journals may still have the former NOT NULL column.
                # Keep them writable without computing or restoring that field.
                connection.execute(
                    """
                    INSERT INTO protocol_invocations (
                        invocation_id, protocol_id, protocol_version, protocol_hash,
                        registry_generation, input_hash, script_manifest_hash,
                        parent_operation_id, caller_binding_json, status,
                        current_node_id, node_receipts_json, started_at, finished_at,
                        output_hash
                    ) VALUES (?, ?, ?, '', ?, ?, ?, ?, ?, 'running', NULL, '[]', ?, NULL, NULL)
                    """,
                    (
                        pin.invocation_id,
                        pin.protocol_id,
                        pin.protocol_version,
                        pin.registry_generation,
                        pin.input_hash,
                        pin.script_manifest_hash,
                        pin.parent_operation_id,
                        _json(pin.caller_binding),
                        _utc_text(),
                    ),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO protocol_invocations (
                        invocation_id, protocol_id, protocol_version,
                        registry_generation, input_hash, script_manifest_hash,
                        parent_operation_id, caller_binding_json, status,
                        current_node_id, node_receipts_json, started_at, finished_at,
                        output_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'running', NULL, '[]', ?, NULL, NULL)
                    """,
                    (
                        pin.invocation_id,
                        pin.protocol_id,
                        pin.protocol_version,
                        pin.registry_generation,
                        pin.input_hash,
                        pin.script_manifest_hash,
                        pin.parent_operation_id,
                        _json(pin.caller_binding),
                        _utc_text(),
                    ),
                )

    def record_node(
        self,
        invocation_id: str,
        *,
        node_id: str,
        status: str,
        receipt: Mapping[str, Any] | None,
    ) -> None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT node_receipts_json FROM protocol_invocations WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if row is None:
                raise ValueError("protocol invocation is not journaled")
            receipts = json.loads(str(row[0]))
            receipts.append(
                {
                    "node_id": node_id,
                    "status": status,
                    "receipt": dict(receipt) if receipt is not None else None,
                }
            )
            connection.execute(
                """
                UPDATE protocol_invocations
                SET current_node_id = ?, node_receipts_json = ?
                WHERE invocation_id = ?
                """,
                (node_id, _json(receipts), invocation_id),
            )

    def finish(
        self,
        invocation_id: str,
        *,
        status: str,
        output_hash: str | None = None,
    ) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE protocol_invocations
                SET status = ?, finished_at = ?, output_hash = ?
                WHERE invocation_id = ?
                """,
                (status, _utc_text(), output_hash, invocation_id),
            )

    def health(self) -> Mapping[str, Any]:
        if not self.path.exists():
            return {"kind": "sqlite", "records": 0, "recovery_blocked": 0}
        with self._connect() as connection:
            records = int(
                connection.execute(
                    "SELECT COUNT(*) FROM protocol_invocations"
                ).fetchone()[0]
            )
            blocked = int(
                connection.execute(
                    "SELECT COUNT(*) FROM protocol_invocations WHERE status = 'recovery_blocked'"
                ).fetchone()[0]
            )
        return {"kind": "sqlite", "records": records, "recovery_blocked": blocked}

    def read(self, invocation_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM protocol_invocations WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        if row is None:
            return None
        return dict(row)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _ensure_columns(connection: sqlite3.Connection) -> None:
        existing = {
            str(row[1])
            for row in connection.execute(
                "PRAGMA table_info(protocol_invocations)"
            ).fetchall()
        }
        additions = {
            "registry_generation": "INTEGER NOT NULL DEFAULT 0",
            "input_hash": "TEXT",
            "script_manifest_hash": "TEXT",
            "parent_operation_id": "TEXT",
            "output_hash": "TEXT",
        }
        for name, declaration in additions.items():
            if name not in existing:
                connection.execute(
                    f"ALTER TABLE protocol_invocations ADD COLUMN {name} {declaration}"
                )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _utc_text() -> str:
    return datetime.now(timezone.utc).isoformat()
