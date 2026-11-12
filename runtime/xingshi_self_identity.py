"""The fixed Beichen relationship identity in Android's formal SQLite owner."""
from __future__ import annotations

import copy
import json
import re
import unicodedata
from dataclasses import dataclass

from core.beichen_hub.governance.contracts import STRANGER_GROUP_ID
from core.beichen_hub.identity_channels import ChannelIdentityDetails, channel_identity_group_key, validate_channel_identity_groups
from core.beichen_hub.information_control.contracts import SenderPersonProfile
from mobile_governance_identity import exact_account_key
from xingshi_business_contracts import identifier, sha_parts
from xingshi_contracts import MAX_I64, XingshiInvalidRequest, XingshiSourceConflict, checked_int


BEICHEN_SELF_PERSON_ID = "PID_00000000000000000000000000"
SELF_CHANNEL = ("system_internal", "module:beichen", "beichen:self")
SELF_ACCOUNT_KEY = exact_account_key(*SELF_CHANNEL)
SELF_GROUP_KEY = channel_identity_group_key(*SELF_CHANNEL[:2])
SELF_DISPLAY_NAME = "\u6211\u81ea\u5df1"
SELF_IDENTITY_GUIDANCE = (
    "\u8fd9\u662f\u6211\u81ea\u5df1\u7684\u901a\u4fe1\u8eab\u4efd\uff0c\u4ec5\u7528\u4e8e\u5728\u901a\u8baf\u65f6\u8fa8\u522b\u81ea\u5df1\u3002"
    "\u8bb0\u5f55\u522b\u4eba\u79f0\u547c\u6211\u7684\u6635\u79f0\uff1b\u4e2a\u4eba\u8d44\u6599\u653e\u5728\u8ba4\u77e5\u3001\u77e5\u8bc6\u6216\u7b14\u8bb0\u4e2d\u3002"
    "\u6211\u4e0e\u4ed6\u4eba\u7684\u5173\u7cfb\u8bb0\u5728\u5bf9\u65b9\u6761\u76ee\uff0c\u4e0d\u5728\u81ea\u5df1\u7684\u6761\u76ee\u5199\u51fa\u5411\u5173\u7cfb\u3002"
)


class SelfIdentityConflict(XingshiSourceConflict):
    code = "xingshi.formal.beichen_self_identity_conflict"


class ProtectedSelfIdentity(XingshiInvalidRequest):
    code = "xingshi.formal.beichen_self_identity_protected"


def require_ordinary_person(person_id):
    if person_id == BEICHEN_SELF_PERSON_ID:
        raise ProtectedSelfIdentity()


def validate_account_ownership(person_id, index):
    is_self = person_id == BEICHEN_SELF_PERSON_ID
    if (is_self != (index.get(SELF_ACCOUNT_KEY) == SELF_CHANNEL[2])
            or any((key == SELF_ACCOUNT_KEY or account == SELF_CHANNEL[2])
                   and (not is_self or (key, account) != (SELF_ACCOUNT_KEY, SELF_CHANNEL[2]))
                   for key, account in index.items())):
        raise ProtectedSelfIdentity()


def _name_valid(name):
    return (isinstance(name, str) and 0 < len(name) <= 32 and name.strip() == name
            and all(unicodedata.category(char) not in {"Cc", "Cs"} for char in name))


def bootstrap_reference(workspace_id):
    return sha_parts("beichen.relationship-self.v1", workspace_id)


def _profile_channels(value):
    groups = {key: ChannelIdentityDetails.model_validate(details)
              for key, details in value["channel_identities"].items()}
    validate_channel_identity_groups(groups, value["channel_identity_index"])
    return groups


def _validate_row(workspace_id, value):
    pid = BEICHEN_SELF_PERSON_ID
    reference = bootstrap_reference(workspace_id)
    fixed = {
        "workspace_id": workspace_id, "record_id": pid, "person_id": pid,
        "creation_provenance_kind": "system_bootstrap", "creation_bootstrap_ref": reference,
        "source_refs": ["system_bootstrap:" + reference], "occurred_week": "system_bootstrap",
        "permission_group_id": STRANGER_GROUP_ID, "temporary_notes": SELF_DISPLAY_NAME, "long_term_summary": SELF_IDENTITY_GUIDANCE,
        "origin_run_id": None, "origin_step_id": None, "origin_item_index": None,
        "objective_relationships": [], "subjective_relationships": [],
        "knowledge_and_experiences": [], "person_relationships": [],
    }
    if (any(field not in value or value[field] != expected for field, expected in fixed.items())
            or type(value.get("subjective_affinity")) is not int or value["subjective_affinity"] != 0
            or any(value.get(field) is not None for field in (
                "origin_kind", "mutation_id", "mutation_origin_run_id", "mutation_origin_step_id"))):
        raise SelfIdentityConflict()
    attrs = value.get("objective_identity_attributes")
    if type(attrs) is not dict or set(attrs) != {"display_name"} or not _name_valid(attrs["display_name"]):
        raise SelfIdentityConflict()
    try:
        validate_account_ownership(pid, value["channel_identity_index"])
        groups = _profile_channels(value)
        created, updated, revision = (checked_int(value[key], minimum=1)
            for key in ("created_at_unix_ms", "updated_at_unix_ms", "revision"))
    except (XingshiInvalidRequest, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise SelfIdentityConflict() from exc
    if created > updated or created > revision:
        raise SelfIdentityConflict()
    fixed_account_found = False
    for key, details in groups.items():
        if details.attributes:
            raise SelfIdentityConflict()
        for account in details.account_ids:
            channel = account.ingress_domain, account.stable_endpoint, account.account_id
            if channel == SELF_CHANNEL:
                if key != SELF_GROUP_KEY:
                    raise SelfIdentityConflict()
                fixed_account_found = True
            elif not _editable_channel_allowed(*channel):
                raise SelfIdentityConflict()
    if not fixed_account_found:
        raise SelfIdentityConflict()


def _editable_channel_allowed(domain, endpoint, account):
    # A native-person binding is never a communication nickname. Workspace v3
    # uses account32 for BOTs and proves the actor branch again at ingress.
    return (domain in {"external_channel", "cognition_reference"} and account != SELF_CHANNEL[2]
            and endpoint.casefold() not in {"beichen-global", SELF_CHANNEL[1]}
            and (not endpoint.casefold().startswith("yichen_framework:")
                 or (domain == "external_channel" and endpoint.startswith("yichen_framework:")
                     and re.fullmatch("[0-9a-f]{32}", account) is not None)))


@dataclass(frozen=True)
class StoredSelfIdentity:
    record: dict
    issued_at: int


def read_self_identity(db, workspace_id, *, require_bindings=True):
    """Absent means wholly absent; partial rows or reserved-key reuse are conflicts."""
    pid = BEICHEN_SELF_PERSON_ID
    registry = db.execute(
        "SELECT identity_kind,lifecycle_status,created_at_unix_ms,tombstoned_at_unix_ms "
        "FROM relationship_person_identity_registry WHERE workspace_id=? AND person_id=?",
        (workspace_id, pid)).fetchone()
    rows = db.execute(
        """SELECT record_id,revision,record_json FROM relationship_records AS relation
           WHERE workspace_id=? AND (record_id=? OR json_extract(record_json,'$.person_id')=?
             OR json_type(record_json,?) IS NOT NULL OR EXISTS (
                 SELECT 1 FROM json_each(relation.record_json,'$.channel_identity_index') AS account
                 WHERE account.value=?)) LIMIT 2""",
        (workspace_id, pid, pid, '$.channel_identity_index."' + SELF_ACCOUNT_KEY + '"', SELF_CHANNEL[2])).fetchall()
    bindings = db.execute(
        "SELECT account_key,account_value,record_id,person_id FROM relationship_account_bindings "
        "WHERE workspace_id=? AND (record_id=? OR person_id=? OR account_key=? OR account_value=?)",
        (workspace_id, pid, pid, SELF_ACCOUNT_KEY, SELF_CHANNEL[2])).fetchall() if require_bindings else ()
    if require_bindings and db.execute("SELECT 1 FROM relationship_person_edges "
            "WHERE workspace_id=? AND source_record_id=? LIMIT 1", (workspace_id, pid)).fetchone() is not None:
        raise SelfIdentityConflict()
    if not rows and registry is None and not bindings:
        return None
    if (len(rows) != 1 or registry is None or registry["identity_kind"] != "current"
            or registry["lifecycle_status"] != "active" or registry["tombstoned_at_unix_ms"] is not None
            or type(registry["created_at_unix_ms"]) is not int or registry["created_at_unix_ms"] < 1
            or rows[0]["record_id"] != pid):
        raise SelfIdentityConflict()
    value = json.loads(rows[0]["record_json"])
    if type(value) is not dict or value.get("revision") != rows[0]["revision"]:
        raise SelfIdentityConflict()
    _validate_row(workspace_id, value)
    if require_bindings:
        index = value["channel_identity_index"]
        if len(bindings) != len(index) or any(
                row["record_id"] != pid or row["person_id"] != pid
                or index.get(row["account_key"]) != row["account_value"] for row in bindings):
            raise SelfIdentityConflict()
    return StoredSelfIdentity(value, registry["created_at_unix_ms"])


def self_profile(value):
    return SenderPersonProfile.model_validate({name: value[name]
        for name in SenderPersonProfile.model_fields if name in value})


def _initial_record(workspace_id, name, now):
    pid = BEICHEN_SELF_PERSON_ID
    domain, endpoint, account = SELF_CHANNEL
    reference = bootstrap_reference(workspace_id)
    return {"workspace_id": workspace_id, "record_id": pid, "person_id": pid,
        "objective_identity_attributes": {"display_name": name},
        "channel_identity_index": {SELF_ACCOUNT_KEY: account},
        "channel_identities": {SELF_GROUP_KEY: {"account_ids": [{"account_id": account,
            "account_key": SELF_ACCOUNT_KEY, "ingress_domain": domain, "stable_endpoint": endpoint}],
            "nicknames": [], "attributes": {}}},
        "objective_relationships": [], "subjective_relationships": [], "subjective_affinity": 0,
        "knowledge_and_experiences": [], "person_relationships": [],
        "long_term_summary": SELF_IDENTITY_GUIDANCE, "temporary_notes": SELF_DISPLAY_NAME,
        "permission_group_id": STRANGER_GROUP_ID, "occurred_week": "system_bootstrap",
        "creation_provenance_kind": "system_bootstrap", "creation_bootstrap_ref": reference,
        "source_refs": ["system_bootstrap:" + reference],
        "origin_run_id": None, "origin_step_id": None, "origin_item_index": None,
        "created_at_unix_ms": now, "updated_at_unix_ms": now, "revision": now}


def _put_self_record(db, workspace_id, value, now, *, expected=None):
    pid = BEICHEN_SELF_PERSON_ID
    _validate_row(workspace_id, value)
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    operation = "insert" if expected is None else "update"
    if expected is None:
        db.execute("INSERT INTO relationship_records(workspace_id,record_id,revision,record_json) VALUES (?,?,?,?)",
            (workspace_id, pid, value["revision"], encoded))
    elif db.execute("UPDATE relationship_records SET revision=?,record_json=? "
            "WHERE workspace_id=? AND record_id=? AND revision=?",
            (value["revision"], encoded, workspace_id, pid, expected)).rowcount != 1:
        raise SelfIdentityConflict()
    db.execute("INSERT INTO backup_change_ledger "
        "(workspace_id,table_name,operation,row_key,row_json,changed_at_unix_ms) VALUES (?,?,?,?,?,?)",
        (workspace_id, "relationship_records", operation, pid, encoded, now))


def _insert_self(db, workspace_id, value, issued_at, now):
    pid = BEICHEN_SELF_PERSON_ID
    db.execute("INSERT INTO relationship_person_identity_registry "
        "(workspace_id,person_id,identity_kind,lifecycle_status,created_at_unix_ms,tombstoned_at_unix_ms) "
        "VALUES (?,?,'current','active',?,NULL)", (workspace_id, pid, issued_at))
    _put_self_record(db, workspace_id, value, now)
    db.executemany("INSERT INTO relationship_account_bindings VALUES (?,?,?,?,?,?,?)",
        ((workspace_id, key, account, pid, pid, issued_at, now)
         for key, account in value["channel_identity_index"].items()))


def _advance(value, now):
    token = max(now, value["revision"] + 1, value["updated_at_unix_ms"] + 1)
    if token > MAX_I64:
        raise SelfIdentityConflict()
    value.update(revision=token, updated_at_unix_ms=token)


def reconcile_self_identity(db, workspace_id, name, now):
    """Run inside the live owner's write transaction, never as a model operation."""
    identifier(workspace_id)
    checked_int(now, minimum=1)
    if not _name_valid(name):
        raise XingshiInvalidRequest("xingshi.formal.beichen_self_identity_name_invalid")
    current = read_self_identity(db, workspace_id)
    if current is None:
        _insert_self(db, workspace_id, _initial_record(workspace_id, name, now), now, now)
        return "created"
    value = current.record
    if value["objective_identity_attributes"]["display_name"] == name:
        return "unchanged"
    expected = value["revision"]
    value["objective_identity_attributes"]["display_name"] = name
    _advance(value, now)
    _put_self_record(db, workspace_id, value, now, expected=expected)
    return "updated"


def update_self_channels(db, scope, current, payload, now):
    """Use the same locked/CAS-checked row as ordinary relationship mutations."""
    from mobile_business_channels import plan_reference_channels

    if set(payload) != {"channel_identities"}:
        raise ProtectedSelfIdentity()
    stored = read_self_identity(db, scope.workspace_id)
    if stored is None or stored.record != current:
        raise SelfIdentityConflict()
    value = copy.deepcopy(current)
    external = []
    for patch in payload["channel_identities"]:
        channel = tuple(patch[key] for key in ("ingress_domain", "stable_endpoint", "channel_account_id"))
        if patch.get("attributes", {}) != {}:
            raise ProtectedSelfIdentity()
        if channel == SELF_CHANNEL:
            if patch["action"] != "upsert":
                raise ProtectedSelfIdentity()
            if "nicknames" in patch:
                value["channel_identities"][SELF_GROUP_KEY]["nicknames"] = list(dict.fromkeys(patch["nicknames"]))
        elif _editable_channel_allowed(*channel):
            external.append(patch)
        else:
            raise ProtectedSelfIdentity()
    index, details = plan_reference_channels(value, external, allow_workspace_self=True, replace_nicknames=True)
    before_index = current["channel_identity_index"]
    value.update(channel_identity_index=index, channel_identities=details)
    _validate_row(scope.workspace_id, value)
    if value == current:
        return current
    pid, workspace = BEICHEN_SELF_PERSON_ID, scope.workspace_id
    for key in before_index.keys() - index.keys():
        if db.execute("DELETE FROM relationship_account_bindings "
                "WHERE workspace_id=? AND account_key=? AND account_value=? AND record_id=? AND person_id=?",
                (workspace, key, before_index[key], pid, pid)).rowcount != 1:
            raise SelfIdentityConflict()
    for key in index.keys() - before_index.keys():
        if db.execute("SELECT 1 FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?",
                      (workspace, key)).fetchone() is not None:
            raise XingshiSourceConflict("xingshi.formal.channel_account_already_bound")
        db.execute("INSERT INTO relationship_account_bindings VALUES (?,?,?,?,?,?,?)",
                   (workspace, key, index[key], pid, pid, now, now))
    if any(index[key] != before_index[key] for key in before_index.keys() & index.keys()):
        raise SelfIdentityConflict()
    _advance(value, now)
    _put_self_record(db, workspace, value, now, expected=current["revision"])
    return value
