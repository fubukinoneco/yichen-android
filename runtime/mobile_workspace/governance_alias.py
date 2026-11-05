"""Native personal-peer channel registration using the existing social store."""
from __future__ import annotations

import copy
import hashlib
import time

from core.beichen_hub.information_control.contracts import SenderPersonProfile
from xingshi_business_mutations import _native_account

from .contracts import canonical, fail
from .identity_port import VerifiedWorkspaceSession, authorize_session


def account_binding(workspace_id, account_id):
    endpoint = "yichen_framework:" + workspace_id
    key = "account_" + hashlib.sha256(("external_channel\0" + endpoint + "\0" + account_id).encode()).hexdigest()[:32]
    return key, {"account_id": account_id, "account_key": key,
        "ingress_domain": "external_channel", "stable_endpoint": endpoint}


def _append(value, key, account):
    result = copy.deepcopy(value)
    if result["channel_identity_index"].get(key, account["account_id"]) != account["account_id"]:
        fail("owner_alias_conflict")
    result["channel_identity_index"][key] = account["account_id"]
    group = result["channel_identities"].setdefault("yichen",
        {"account_ids": [], "nicknames": [], "attributes": {}})
    matches = [item for details in result["channel_identities"].values() for item in details["account_ids"]
        if item["account_key"] == key]
    if matches and matches != [account]:
        fail("owner_alias_conflict")
    if not matches:
        group["account_ids"].append(account)
    SenderPersonProfile.model_validate({name: result[name] for name in SenderPersonProfile.model_fields if name in result})
    return result


def register_peer(governance, session, *, business, scope):
    identity = governance.identity
    if (type(session) is not VerifiedWorkspaceSession
            or authorize_session(identity, session.session_handle) is not session
            or business.database is not governance.database):
        fail("owner_alias_authority_required")
    with identity.authenticated_operation() as snapshot:
        if (session.transport != "personal" or session.same_owner is not True
                or session.source_person_id != session.local_person_id
                or session.local_person_id != snapshot["formal_person_id"]
                or session.local_device_id != snapshot["device_id"]
                or session.local_account_id != snapshot["native_principal_id"]
                or session.auth_generation != snapshot["generation"]
                or session.auth_session_id != snapshot["auth_session_id"]):
            fail("owner_alias_authority_required")
        for person, device, account_id in (
                (session.source_person_id, session.source_device_id, session.source_account_id),
                (session.local_person_id, session.local_device_id, session.local_account_id)):
            expected = hashlib.sha256(b"yichen.native-device-principal.v1\0"
                + person.encode() + b"\0" + device.encode()).hexdigest()
            if account_id != expected:
                fail("owner_alias_authority_required")
        accounts = [account_binding(session.source_workspace_id, value)
            for value in dict.fromkeys((session.source_account_id, session.local_account_id))]
        with business._transaction(scope, "sync_registered_person") as db:
            root, bootstrap = governance._root(db, snapshot)
            current = business._entity(db, scope, "relationships", root["person_id"])
            if (current is None or current.get("creation_provenance_kind") != "system_bootstrap"
                    or current.get("creation_bootstrap_ref") != root["bootstrap_ref"]
                    or current.get("person_id") != root["person_id"]
                    or current.get("record_id") != root["person_id"]
                    or current.get("permission_group_id") != bootstrap.permission_group_id):
                fail("owner_alias_root_changed")
            native = [(name, value) for name, value in current["channel_identity_index"].items() if _native_account(name, value)]
            if len(native) != 1 or native[0][1] != root["native_principal_id"]:
                fail("owner_alias_root_changed")
            business._check_accounts(db, scope, current)
            source_profile, social = bootstrap.model_dump(mode="json"), current
            for key, account in accounts:
                existing = db.execute("SELECT record_id,person_id,account_value FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?",
                    (scope.workspace_id, key)).fetchone()
                if existing is not None and tuple(existing) != (root["person_id"], root["person_id"], account["account_id"]):
                    fail("owner_alias_conflict")
                source_profile = _append(source_profile, key, account)
                social = _append(social, key, account)
            if source_profile != bootstrap.model_dump(mode="json") or social != current:
                now = max(1, int(time.time() * 1000))
                source_profile["revision"] = max(now, bootstrap.revision + 1)
                previous_json = db.execute("SELECT profile_json FROM mobile_relationship_records WHERE person_id=?", (root["person_id"],)).fetchone()[0]
                changed = db.execute("UPDATE mobile_relationship_records SET profile_json=? WHERE person_id=? AND profile_json=?",
                    (SenderPersonProfile.model_validate(source_profile).model_dump_json(), root["person_id"], previous_json)).rowcount
                if changed != 1:
                    fail("owner_alias_revision_conflict")
                if social != current:
                    social = business._put_entity(db, scope, "relationships", social, now, expected=current["revision"])
                    business._bind_accounts(db, scope, social, now)
                revision = db.execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()[0]
                if db.execute("UPDATE mobile_governance_state SET revision=revision+1 WHERE singleton=1 AND revision=?", (revision,)).rowcount != 1:
                    fail("owner_alias_revision_conflict")
                proof = {"kind": "native_verified_personal_peer", "source_workspace_id": session.source_workspace_id,
                    "source_device_id": session.source_device_id, "source_person_id": session.source_person_id,
                    "account_keys": [key for key, _ in accounts], "auth_generation": session.auth_generation}
                db.execute("INSERT INTO mobile_governance_audit VALUES (?,?,?,?,?,?)", (revision + 1, root["person_id"],
                    "register_workspace_peer", "native verified same-owner personal-device channel", canonical(proof), now))
                governance._root(db, snapshot)
            return {"registered": True, "person_id": root["person_id"], "account_key": accounts[0][0],
                "revision": social["revision"]}
