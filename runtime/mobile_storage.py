"""Local settings statistics over the existing authenticated formal owner.

Android supplement to the PC port. No model capability, new database, maintenance
pass, content projection or growth predictor is installed by this read.
"""
from __future__ import annotations

import sqlite3
import time


class MobileStorageError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


# Primary row counts are distinct from allocated table/index pages and replicas.
_GROUPS = (
    ("formal_memory", "formal_memory_records", "content", (
        "formal_memory_records", "formal_memory_identity_registry", "formal_memory_identity_aliases",
        "formal_memory_m01_origins", "formal_memory_source_receipts", "formal_memory_organizer_inputs",
        "formal_memory_revisions")),
    ("cognitions", "cognition_records", "record_json", ("cognition_records", "cognition_fast_map")),
    ("cognition_revisions", "cognition_revision_ledger", "record_json", ("cognition_revision_ledger",)),
    ("weekly_journals", "weekly_journals", "record_json", ("weekly_journals",)),
    ("monthly_journals", "monthly_journals", "record_json", ("monthly_journals",)),
    ("yearly_journals", "yearly_journals", "record_json", ("yearly_journals",)),
)
QUERY_SECONDS = 0.5


def storage_snapshot(formal_host, operation, payload):
    if operation != "snapshot" or type(payload) is not dict or payload:
        raise MobileStorageError("mobile.storage.request_invalid")
    if formal_host is None or formal_host._closed:
        raise MobileStorageError("mobile.storage.owner_unavailable")
    database = formal_host.database
    with formal_host.identity.authenticated_operation():
        formal_host.governance.authorize(formal_host.scope, action="formal_memory.read")
        if not database.lock.acquire(timeout=0.25):
            raise MobileStorageError("mobile.storage.statistics_busy")
        try:
            with database.transaction(write=False) as db:
                deadline = time.monotonic() + QUERY_SECONDS
                db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
                try:
                    return _snapshot(db, formal_host.scope.workspace_id, database.path)
                except sqlite3.OperationalError:
                    raise MobileStorageError("mobile.storage.statistics_unavailable") from None
                finally:
                    db.set_progress_handler(None, 0)
        finally:
            database.lock.release()


def _snapshot(db, workspace_id, path):
    allowed_tables = tuple(table for _kind, _primary, _column, tables in _GROUPS for table in tables)
    placeholders = ",".join("?" for _ in allowed_tables)
    objects = db.execute(
        f"SELECT name,tbl_name,type FROM sqlite_master WHERE tbl_name IN ({placeholders}) "
        "AND type IN ('table','index')", allowed_tables).fetchall()
    tables = {row["name"] for row in objects if row["type"] == "table"}
    allocated = None
    try:
        names = tuple(row["name"] for row in objects)
        if names:
            allocated = {row["name"]: int(row["size"]) for row in db.execute(
                f"SELECT name,SUM(pgsize) AS size FROM dbstat WHERE name IN ({','.join('?' for _ in names)}) GROUP BY name",
                names)}
    except sqlite3.OperationalError as error:
        if "no such table: dbstat" not in str(error) and "no such module: dbstat" not in str(error):
            raise
    categories = []
    for kind, primary, column, members in _GROUPS:
        if primary not in tables:
            categories.append({"kind": kind, "available": False, "reason_code": "not_initialized"})
            continue
        row = db.execute(
            f"SELECT COUNT(*) AS count,COALESCE(SUM(LENGTH(CAST({column} AS BLOB))),0) AS bytes "
            f"FROM {primary} WHERE workspace_id=?", (workspace_id,)).fetchone()
        object_names = [item["name"] for item in objects if item["tbl_name"] in members]
        categories.append({"kind": kind, "available": True, "count": int(row["count"]),
            "payload_bytes": int(row["bytes"]),
            "allocated_bytes": None if allocated is None else sum(allocated.get(name, 0) for name in object_names),
            "allocation_scope": "database_tables_and_indexes" if allocated is not None else "unavailable"})
    # File metadata only. WAL/SHM are not additional cognition records or a cache.
    try:
        database_bytes = sum(candidate.stat().st_size for candidate in (path, path.with_name(path.name + "-wal"),
            path.with_name(path.name + "-shm")) if candidate.is_file())
    except OSError:
        database_bytes = None
    return {"schema_version": 1, "measured_at_unix_ms": max(1, int(time.time() * 1000)),
        "categories": categories, "database_bytes": database_bytes,
        "allocation_method": "dbstat" if allocated is not None else "whole_database_only",
        "payload_scope": "authenticated_workspace", "allocation_scope": "whole_database",
        "history_boundary": "formal_memory_revisions_included;cognition_change_ledger_and_other_business_tables_in_database_total_only",
        "query_budget_ms": int(QUERY_SECONDS * 1000)}
