"""Atomic Android-only schema upgrades; retired data remains inert and recoverable."""

import json

from . import encode, fail
from .finance_categories import initialize_categories


SCHEMA_VERSION = "4"


def _object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        fail("storage_integrity")
    if not isinstance(value, dict):
        fail("storage_integrity")
    return value


def initialize_schema(tx):
    version = tx.execute("SELECT value FROM planning_meta WHERE key='schema_version'").fetchone()
    if version is not None and version[0] not in ("1", "2", "3", SCHEMA_VERSION):
        fail("storage_integrity")
    tx.execute("CREATE TABLE IF NOT EXISTS scope_state (singleton INTEGER PRIMARY KEY CHECK(singleton=1), change_cursor INTEGER NOT NULL CHECK(change_cursor>=0))")
    tx.execute("INSERT OR IGNORE INTO scope_state VALUES(1,0)")
    tx.execute("CREATE TABLE IF NOT EXISTS items (item_id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    tx.execute("CREATE TABLE IF NOT EXISTS operations (mutation_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, operation_group TEXT NOT NULL, receipt TEXT NOT NULL)")
    tx.execute("CREATE TABLE IF NOT EXISTS recurrence_series (series_id TEXT PRIMARY KEY, item_id TEXT NOT NULL UNIQUE REFERENCES items(item_id), data TEXT NOT NULL)")
    tx.execute("CREATE TABLE IF NOT EXISTS recurrence_segments (series_id TEXT NOT NULL REFERENCES recurrence_series(series_id), segment_id INTEGER NOT NULL, effective_from_ms INTEGER NOT NULL, effective_until_ms INTEGER, data TEXT NOT NULL, PRIMARY KEY(series_id,segment_id))")
    tx.execute("CREATE TABLE IF NOT EXISTS occurrences (occurrence_id TEXT PRIMARY KEY, series_id TEXT NOT NULL REFERENCES recurrence_series(series_id), original_start_ms INTEGER NOT NULL, actual_start_ms INTEGER NOT NULL, actual_end_ms INTEGER NOT NULL, data TEXT NOT NULL)")
    tx.execute("CREATE TABLE IF NOT EXISTS finance_budgets (budget_id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    tx.execute("CREATE TABLE IF NOT EXISTS finance_settings (singleton INTEGER PRIMARY KEY CHECK(singleton=1), data TEXT NOT NULL)")
    tx.execute("CREATE TABLE IF NOT EXISTS finance_budget_defaults (currency TEXT PRIMARY KEY, monthly_amount TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0), updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>0))")
    tx.execute("CREATE TABLE IF NOT EXISTS legacy_retired_rows (source_table TEXT NOT NULL, source_key TEXT NOT NULL, raw_row TEXT NOT NULL, retired_schema_version INTEGER NOT NULL, PRIMARY KEY(source_table,source_key))")
    if version is not None and version[0] == "1":
        _upgrade_v1(tx)
    tx.execute("CREATE TABLE IF NOT EXISTS finance_records (record_id TEXT PRIMARY KEY, data TEXT NOT NULL, archived INTEGER NOT NULL CHECK(archived IN (0,1)))")
    tx.execute("CREATE TABLE IF NOT EXISTS finance_categories (title TEXT PRIMARY KEY, color TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0))")
    if version is None or version[0] != SCHEMA_VERSION:
        initialize_categories(tx)
    tx.execute("CREATE TABLE IF NOT EXISTS task_completion_state (task_id TEXT PRIMARY KEY REFERENCES items(item_id) ON DELETE CASCADE, fingerprint TEXT NOT NULL, completed_since_unix_ms INTEGER CHECK(completed_since_unix_ms IS NULL OR completed_since_unix_ms>0))")
    tx.execute("CREATE TABLE IF NOT EXISTS task_sibling_order (task_id TEXT PRIMARY KEY REFERENCES items(item_id) ON DELETE CASCADE, sort_order INTEGER NOT NULL CHECK(sort_order>=0))")
    tx.execute("CREATE TABLE IF NOT EXISTS archive_maintenance (singleton INTEGER PRIMARY KEY CHECK(singleton=1), as_of_unix_ms INTEGER NOT NULL CHECK(as_of_unix_ms>0), local_date TEXT NOT NULL)")
    if list(tx.execute("PRAGMA foreign_key_check")):
        fail("storage_integrity")
    tx.execute("INSERT INTO planning_meta VALUES('schema_version',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (SCHEMA_VERSION,))


def _retire(tx, table, key, row):
    tx.execute("INSERT INTO legacy_retired_rows VALUES(?,?,?,2)", (table, key, encode(dict(row))))


def _upgrade_v1(tx):
    # Keep all tasks, even former dedicated scaffolding: users may have edited them.
    for row in list(tx.execute("SELECT item_id,data FROM items")):
        item = _object(row["data"])
        if item.get("item_id") != row["item_id"]:
            fail("storage_integrity")
        item.setdefault("body", "")
        tx.execute("UPDATE items SET data=? WHERE item_id=?", (encode(item), row["item_id"]))

    tables = {row[0] for row in tx.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "finance_purchases" in tables:
        for row in tx.execute("SELECT * FROM finance_purchases"):
            _object(row["data"])
            _retire(tx, "finance_purchases", row["purchase_id"], row)

    for row in list(tx.execute("SELECT * FROM operations")):
        receipt = _object(row["receipt"])
        item = receipt.get("item")
        if isinstance(item, dict):
            item.setdefault("body", "")
        purchase = receipt.get("purchase")
        record = receipt.get("record")
        related = purchase is not None or receipt.get("task_effect") is not None or (isinstance(record, dict) and record.get("purchase_id") is not None)
        if related or receipt.get("action") in ("purchase_create", "purchase_update", "purchase_settle"):
            _retire(tx, "operations", row["mutation_id"], row)
        if receipt.get("action") in ("purchase_create", "purchase_update", "purchase_settle") or (purchase is not None and record is None):
            tx.execute("DELETE FROM operations WHERE mutation_id=?", (row["mutation_id"],))
            continue
        receipt.pop("purchase", None)
        receipt.pop("task_effect", None)
        if isinstance(record, dict):
            record.pop("purchase_id", None)
        tx.execute("UPDATE operations SET receipt=? WHERE mutation_id=?", (encode(receipt), row["mutation_id"]))

    if "finance_records" in tables:
        tx.execute("CREATE TABLE finance_records_v2 (record_id TEXT PRIMARY KEY, data TEXT NOT NULL, archived INTEGER NOT NULL CHECK(archived IN (0,1)))")
        for row in tx.execute("SELECT * FROM finance_records"):
            record = _object(row["data"])
            if record.get("record_id") != row["record_id"]:
                fail("storage_integrity")
            if record.get("purchase_id") is not None:
                _retire(tx, "finance_records", row["record_id"], row)
            record.pop("purchase_id", None)
            tx.execute("INSERT INTO finance_records_v2 VALUES(?,?,?)", (row["record_id"], encode(record), row["archived"]))
        # The initializer enables deferred FK checks for this single atomic rebuild.
        if "finance_purchases" in tables:
            tx.execute("DROP TABLE finance_purchases")
        tx.execute("DROP TABLE finance_records")
        tx.execute("ALTER TABLE finance_records_v2 RENAME TO finance_records")
