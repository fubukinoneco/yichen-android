"""Idempotent entity-format upgrade; frozen task evidence is never rewritten."""
from __future__ import annotations

import copy
import json
import time

from xingshi_contracts import XingshiIntegrityError


COMPONENT = "xingshi.formal.mobile_business_contract"
VERSION = 1
_TABLES = {
    "cognition_records": ("cognition_id",),
    "temporary_knowledge_records": ("knowledge_id",),
    "relationship_records": ("record_id",),
    "social_organizations": ("organization_id",),
    "social_organization_memberships": ("organization_id", "person_record_id"),
    "relationship_person_edges": ("source_record_id", "target_record_id"),
    "weekly_journals": ("journal_id",),
    "monthly_journals": ("journal_id",),
    "yearly_journals": ("journal_id",),
}


def migrate_business_contract_rows(connection, *, workspace_ids=None, force=False, now_unix_ms=None):
    """Run inside the caller's write transaction; force after importing old rows."""
    if not connection.in_transaction:
        raise XingshiIntegrityError("xingshi.formal.business_migration_transaction_required")
    version = connection.execute("SELECT version FROM xingshi_schema_versions WHERE component=?", (COMPONENT,)).fetchone()
    if version is not None and version[0] != VERSION:
        raise XingshiIntegrityError("xingshi.formal.business_contract_version_unsupported")
    if version is not None and not force:
        return 0
    now = int(time.time() * 1000) if now_unix_ms is None else now_unix_ms
    scopes = None if workspace_ids is None else tuple(sorted(set(workspace_ids)))
    changed = 0
    for table, keys in _TABLES.items():
        clause, parameters = "", ()
        if scopes is not None:
            if not scopes:
                continue
            clause = " WHERE workspace_id IN (" + ",".join("?" for _ in scopes) + ")"
            parameters = scopes
        rows = connection.execute("SELECT rowid,workspace_id,record_json FROM " + table + clause, parameters).fetchall()
        for row in rows:
            value = json.loads(row[2])
            original = copy.deepcopy(value)
            if value.get("source_refs") is None:
                value["source_refs"] = []
            if table == "relationship_records":
                for edge in value.get("person_relationships") or []:
                    if edge.get("source_refs") is None:
                        edge["source_refs"] = []
            if table == "temporary_knowledge_records":
                for field in ("knowledge_action", "expected_revision", "expected_modified_at"):
                    value.pop(field, None)
            if value == original:
                continue
            if any(key not in value for key in keys):
                raise XingshiIntegrityError("xingshi.formal.business_migration_identity_missing")
            rendered = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            connection.execute("UPDATE " + table + " SET record_json=? WHERE rowid=? AND workspace_id=?",
                (rendered, row[0], row[1]))
            connection.execute("INSERT INTO backup_change_ledger(workspace_id,table_name,operation,row_key,row_json,changed_at_unix_ms) VALUES (?,?,'update',?,?,?)",
                (row[1], table, ":".join(str(value[key]) for key in keys), rendered, now))
            changed += 1
    connection.execute("INSERT INTO xingshi_schema_versions(component,version) VALUES (?,?) ON CONFLICT(component) DO NOTHING", (COMPONENT, VERSION))
    return changed
