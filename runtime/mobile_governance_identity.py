"""Read-only current installation governance, never restored DATA authority.

Uses the existing formal relationship/profile/account codecs. Callers supply
only the workspace from their authenticated installation root, not wire input.
"""
from __future__ import annotations

import hashlib
import json

from core.beichen_hub.governance.contracts import DefaultGroupKind, HardPermission, PermissionGroup
from core.beichen_hub.information_control.contracts import SenderPersonProfile
from xingshi_contracts import XingshiIntegrityError


_SOCIAL_TABLES = frozenset(("relationship_records", "relationship_account_bindings",
    "relationship_person_identity_registry"))


def social_tables_available(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return _SOCIAL_TABLES <= tables


def exact_account_key(domain, endpoint, account):
    if any(not isinstance(value, str) or not value.strip() or "\0" in value
            for value in (domain, endpoint, account)):
        raise ValueError("mobile.governance.invalid_channel_identity")
    return "account_" + hashlib.sha256((domain + "\0" + endpoint + "\0" + account).encode()).hexdigest()[:32]


def read_current_person(db, workspace, person_id):
    registry = db.execute("SELECT identity_kind,lifecycle_status FROM relationship_person_identity_registry "
        "WHERE workspace_id=? AND person_id=?", (workspace, person_id)).fetchone()
    if registry is None:
        orphan = db.execute("SELECT 1 FROM relationship_account_bindings WHERE workspace_id=? AND person_id=? LIMIT 1",
            (workspace, person_id)).fetchone()
        record = db.execute("SELECT 1 FROM relationship_records WHERE workspace_id=? "
            "AND json_extract(record_json,'$.person_id')=? LIMIT 1", (workspace, person_id)).fetchone()
        if orphan is not None or record is not None:
            raise XingshiIntegrityError("mobile.governance.relationship_registry_integrity")
        return None
    if registry["lifecycle_status"] == "tombstoned":
        return None
    if registry["identity_kind"] != "current" or registry["lifecycle_status"] != "active":
        raise XingshiIntegrityError("mobile.governance.relationship_registry_integrity")
    rows = db.execute("SELECT record_id,revision,record_json FROM relationship_records "
        "WHERE workspace_id=? AND json_extract(record_json,'$.person_id')=? LIMIT 2",
        (workspace, person_id)).fetchall()
    if len(rows) != 1:
        raise XingshiIntegrityError("mobile.governance.relationship_integrity")
    row = rows[0]
    try:
        raw = json.loads(row["record_json"])
        profile = SenderPersonProfile.model_validate({key: raw[key]
            for key in SenderPersonProfile.model_fields if key in raw})
    except (ValueError, TypeError, KeyError) as exc:
        raise XingshiIntegrityError("mobile.governance.relationship_integrity") from exc
    if (raw.get("workspace_id") != workspace or profile.person_id != person_id
            or profile.record_id != row["record_id"] or profile.revision != row["revision"]):
        raise XingshiIntegrityError("mobile.governance.relationship_integrity")
    # Same complete account projection invariant as FormalBusinessMutations.
    bindings = db.execute("SELECT account_key,account_value,record_id,person_id "
        "FROM relationship_account_bindings WHERE workspace_id=? AND record_id=? ORDER BY account_key LIMIT ?",
        (workspace, profile.record_id, len(profile.channel_identity_index) + 1)).fetchall()
    if len(bindings) != len(profile.channel_identity_index) or any(
            item["person_id"] != person_id
            or profile.channel_identity_index.get(item["account_key"]) != item["account_value"]
            for item in bindings):
        raise XingshiIntegrityError("mobile.governance.relationship_account_projection_mismatch")
    return profile


def resolve_exact_identity(db, workspace, domain, endpoint, account):
    key = exact_account_key(domain, endpoint, account)
    if not social_tables_available(db):
        return {"status": "unavailable"}
    binding = db.execute("SELECT record_id,person_id,account_value FROM relationship_account_bindings "
        "WHERE workspace_id=? AND account_key=?", (workspace, key)).fetchone()
    if binding is None:
        return {"status": "unresolved"}
    if binding["account_value"] != account:
        raise XingshiIntegrityError("mobile.governance.exact_account_binding_integrity")
    profile = read_current_person(db, workspace, binding["person_id"])
    if profile is None:
        return {"status": "unresolved"}
    if (profile.record_id != binding["record_id"] or profile.channel_identity_index.get(key) != account):
        raise XingshiIntegrityError("mobile.governance.exact_account_binding_integrity")
    exact = [item for details in profile.channel_identities.values() for item in details.account_ids
        if item.account_key == key and item.account_id == account
        and item.ingress_domain == domain and item.stable_endpoint == endpoint]
    if len(exact) != 1:
        raise XingshiIntegrityError("mobile.governance.exact_account_binding_integrity")
    return {"status": "resolved", "account_key": key, "record_id": profile.record_id,
        "person_id": profile.person_id, "permission_group_id": profile.permission_group_id,
        "revision": profile.revision, "person_profile": profile.model_dump(mode="json")}


def read_current_group(db, group_id):
    row = db.execute("SELECT group_revision,record_json FROM mobile_permission_groups WHERE group_id=?",
        (group_id,)).fetchone()
    if row is None:
        raise XingshiIntegrityError("mobile.governance.group_integrity")
    try:
        raw = json.loads(row["record_json"])
        if raw.get("group_id") != group_id or raw.get("group_revision") != row["group_revision"]:
            raise ValueError("group mismatch")
        return PermissionGroup(group_id=group_id, name=raw["display_name"],
            soft_prompt_description=raw["soft_prompt_description"],
            hard_permissions=frozenset(HardPermission(name) for name in raw["hard_permissions"]),
            revision=row["group_revision"],
            builtin_kind=None if raw["builtin_kind"] is None else DefaultGroupKind(raw["builtin_kind"]))
    except (ValueError, TypeError, KeyError) as exc:
        raise XingshiIntegrityError("mobile.governance.group_integrity") from exc
