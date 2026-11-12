"""Android SQLite projection of the existing installation-root contract.

Identity cryptography and password receipts stay in the original Rust host.
This adapter owns no passwords and grants no identity from UI-provided IDs.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass, field

from core.beichen_hub.governance.contracts import (
    CORE_ADMIN_GROUP_ID, STRANGER_GROUP_ID, HardPermission, PermissionGroup,
    DefaultGroupKind, default_permission_groups,
)
from core.beichen_hub.information_control.contracts import SenderPersonProfile
from xingshi_contracts import AuthenticatedXingshiScope, XingshiAccessDenied
from xingshi_self_identity import BEICHEN_SELF_PERSON_ID


class GovernanceIntegrityError(RuntimeError):
    pass


_WORKSPACE_PERSON_SEAL = object()


@dataclass(frozen=True)
class WorkspaceNativePersonProjection:
    """Internal root read result, never an exact-channel response or alias."""
    person_profile: SenderPersonProfile
    permission_group: PermissionGroup
    governance_revision: int
    source_binding_sha256: str
    kind: str = field(default="verified_workspace_native_person", init=False)
    _seal: object = field(default=None, repr=False, compare=False)

    def require_internal(self):
        if self._seal is not _WORKSPACE_PERSON_SEAL:
            raise XingshiAccessDenied("mobile.governance.native_person_basis_required")


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _person_id():
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    while True:
        value = int.from_bytes(secrets.token_bytes(16), "big")
        person_id = "PID_" + "".join(alphabet[(value >> shift) & 31] for shift in range(125, -1, -5))
        if person_id != BEICHEN_SELF_PERSON_ID:
            return person_id


def _account_key(principal):
    return "account_" + hashlib.sha256(
        ("yichen_native\0beichen-global\0" + principal).encode("utf-8")
    ).hexdigest()[:32]


class MobileGovernance:
    """A single authenticated installation root, with original group semantics."""

    def __init__(self, database, identity):
        self.database = database
        self.identity = identity
        with database.transaction() as db:
            for statement in (
                "CREATE TABLE IF NOT EXISTS mobile_installation_root (singleton INTEGER PRIMARY KEY CHECK(singleton=1), workspace_id TEXT NOT NULL, formal_person_id TEXT NOT NULL, native_principal_id TEXT NOT NULL UNIQUE, person_id TEXT NOT NULL UNIQUE, source_scope_id TEXT NOT NULL UNIQUE, credential_json TEXT NOT NULL, bootstrap_ref TEXT NOT NULL, created_at INTEGER NOT NULL)",
                "CREATE TABLE IF NOT EXISTS mobile_person_registry (person_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, identity_kind TEXT NOT NULL CHECK(identity_kind='current'), lifecycle_state TEXT NOT NULL CHECK(lifecycle_state='active'))",
                "CREATE TABLE IF NOT EXISTS mobile_relationship_records (person_id TEXT PRIMARY KEY REFERENCES mobile_person_registry(person_id), workspace_id TEXT NOT NULL, profile_json TEXT NOT NULL, provenance TEXT NOT NULL CHECK(provenance='system_bootstrap'), bootstrap_ref TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS mobile_account_bindings (account_key TEXT PRIMARY KEY, person_id TEXT NOT NULL REFERENCES mobile_person_registry(person_id), principal_id TEXT NOT NULL UNIQUE)",
                "CREATE TABLE IF NOT EXISTS mobile_external_core_admins (person_id TEXT PRIMARY KEY REFERENCES mobile_person_registry(person_id), status TEXT NOT NULL CHECK(status IN ('active','revoked')), credential_id TEXT NOT NULL, credential_revision INTEGER NOT NULL)",
                "CREATE TABLE IF NOT EXISTS mobile_governance_state (singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL CHECK(revision>0), beichen_core_enabled INTEGER NOT NULL CHECK(beichen_core_enabled IN (0,1)))",
                "CREATE TABLE IF NOT EXISTS mobile_governance_audit (revision INTEGER PRIMARY KEY, person_id TEXT NOT NULL, operation TEXT NOT NULL, reason TEXT NOT NULL, receipt_json TEXT NOT NULL, created_at INTEGER NOT NULL)",
            ):
                db.execute(statement)
            db.execute("INSERT OR IGNORE INTO mobile_governance_state VALUES (1,1,0)")
            # Administrator enrollment is deferred pending the PC credential
            # standard. Ordinary group settings never migrate membership states.
            had_groups = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_permission_groups'").fetchone() is not None
            db.execute("CREATE TABLE IF NOT EXISTS mobile_permission_groups (group_id TEXT PRIMARY KEY, group_revision INTEGER NOT NULL CHECK(group_revision>0), record_json TEXT NOT NULL CHECK(json_valid(record_json) AND json_type(record_json)='object'))")
            db.execute("CREATE TABLE IF NOT EXISTS mobile_external_core_credentials (person_id TEXT PRIMARY KEY REFERENCES mobile_external_core_admins(person_id), identity_person_id TEXT NOT NULL UNIQUE, credential_json TEXT NOT NULL CHECK(json_valid(credential_json) AND json_type(credential_json)='object'), record_revision INTEGER NOT NULL CHECK(record_revision>0))")
            db.execute("CREATE TABLE IF NOT EXISTS mobile_social_save_receipts (receipt_id TEXT PRIMARY KEY, binding_json TEXT NOT NULL CHECK(json_valid(binding_json) AND json_type(binding_json)='object'), recorded_at_unix_ms INTEGER NOT NULL CHECK(recorded_at_unix_ms>0))")
            for group in (() if had_groups else default_permission_groups()):
                record = dict(group_id=group.group_id, display_name=group.name,
                    soft_prompt_description=group.soft_prompt_description,
                    hard_permissions=sorted(permission.value for permission in group.hard_permissions),
                    builtin_kind=group.builtin_kind.value, group_revision=group.revision)
                db.execute("INSERT OR IGNORE INTO mobile_permission_groups VALUES (?,?,?)", (group.group_id, group.revision, _json(record)))

    def _prepare_deferred_core_schema(self, db, snapshot):
        """Uncalled migration draft; not a production capability or upgrade hook."""
        schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='mobile_external_core_admins'").fetchone()[0]
        if "'revoked'" not in schema:
            return
        root = db.execute("SELECT * FROM mobile_installation_root WHERE singleton=1").fetchone()
        members = db.execute("SELECT * FROM mobile_external_core_admins").fetchall()
        if members:
            if root is None or len(members) != 1:
                raise GovernanceIntegrityError("mobile.governance.legacy_membership_review_required")
            credential, member = json.loads(root["credential_json"]), members[0]
            if (member["person_id"] != root["person_id"] or member["status"] != "active" or credential.get("status") != "ready"
                    or member["credential_id"] != credential.get("credential_id") or member["credential_revision"] != credential.get("credential_revision")):
                raise GovernanceIntegrityError("mobile.governance.legacy_membership_review_required")
            self._root(db, snapshot)
        db.execute("ALTER TABLE mobile_external_core_admins RENAME TO mobile_external_core_admins_legacy")
        db.execute("CREATE TABLE mobile_external_core_admins (person_id TEXT PRIMARY KEY REFERENCES mobile_person_registry(person_id), status TEXT NOT NULL CHECK(status IN ('pending','active','removed')), credential_id TEXT NOT NULL, credential_revision INTEGER NOT NULL CHECK(credential_revision>0))")
        db.execute("INSERT INTO mobile_external_core_admins SELECT * FROM mobile_external_core_admins_legacy")
        db.execute("DROP TABLE mobile_external_core_admins_legacy")

    @property
    def groups(self):
        with self.database.transaction(write=False) as db:
            groups = {}
            for row in db.execute("SELECT * FROM mobile_permission_groups"):
                raw = json.loads(row["record_json"])
                if raw.get("group_id") != row["group_id"] or raw.get("group_revision") != row["group_revision"]:
                    raise GovernanceIntegrityError("mobile.governance.group_integrity")
                groups[row["group_id"]] = PermissionGroup(group_id=row["group_id"], name=raw["display_name"],
                    soft_prompt_description=raw["soft_prompt_description"],
                    hard_permissions=frozenset(HardPermission(name) for name in raw["hard_permissions"]),
                    revision=row["group_revision"], builtin_kind=None if raw["builtin_kind"] is None else DefaultGroupKind(raw["builtin_kind"]))
            return groups

    def _snapshot(self):
        value = self.identity.status()
        if value.get("state") != "authenticated" or value.get("authenticated") is not True:
            raise XingshiAccessDenied()
        for field in ("workspace_database_key", "formal_person_id", "native_principal_id", "auth_session_id"):
            if not isinstance(value.get(field), str) or not value[field]:
                raise XingshiAccessDenied()
        if type(value.get("generation")) is not int or value["generation"] < 1:
            raise XingshiAccessDenied()
        return value

    def _still_current(self, snapshot):
        now = self._snapshot()
        if any(now[key] != snapshot[key] for key in (
            "workspace_database_key", "formal_person_id", "native_principal_id", "auth_session_id", "generation",
        )):
            raise XingshiAccessDenied()

    def _root(self, db, snapshot):
        row = db.execute("SELECT * FROM mobile_installation_root WHERE singleton=1").fetchone()
        if row is None:
            raise GovernanceIntegrityError("mobile.governance.installation_root_missing")
        if (row["workspace_id"] != snapshot["workspace_database_key"]
                or row["formal_person_id"] != snapshot["formal_person_id"]
                or row["native_principal_id"] != snapshot["native_principal_id"]):
            raise XingshiAccessDenied("mobile.governance.exact_native_binding_required")
        profile = db.execute("SELECT profile_json,bootstrap_ref FROM mobile_relationship_records WHERE person_id=? AND workspace_id=?", (row["person_id"], row["workspace_id"])).fetchone()
        binding = db.execute("SELECT person_id,principal_id FROM mobile_account_bindings WHERE account_key=?", (_account_key(row["native_principal_id"]),)).fetchone()
        registry = db.execute("SELECT 1 FROM mobile_person_registry WHERE person_id=? AND workspace_id=? AND identity_kind='current' AND lifecycle_state='active'", (row["person_id"], row["workspace_id"])).fetchone()
        if profile is None or binding is None or registry is None:
            raise GovernanceIntegrityError("mobile.governance.bootstrap_incomplete")
        parsed = SenderPersonProfile.model_validate_json(profile["profile_json"])
        if (parsed.person_id != row["person_id"] or parsed.record_id != row["person_id"]
                or parsed.permission_group_id != CORE_ADMIN_GROUP_ID
                or profile["bootstrap_ref"] != row["bootstrap_ref"]
                or binding["person_id"] != row["person_id"]
                or binding["principal_id"] != row["native_principal_id"]
                or parsed.channel_identity_index.get(_account_key(row["native_principal_id"])) != row["native_principal_id"]):
            raise GovernanceIntegrityError("mobile.governance.bootstrap_binding_mismatch")
        credential = json.loads(row["credential_json"])
        admin = db.execute("SELECT * FROM mobile_external_core_admins WHERE person_id=?", (row["person_id"],)).fetchone()
        if (credential.get("voter_person_id") != row["person_id"]
                or credential.get("status") != "ready"
                or type(credential.get("credential_revision")) is not int
                or credential["credential_revision"] < 1 or admin is None
                or admin["status"] != "active" or admin["credential_id"] != credential.get("credential_id")
                or admin["credential_revision"] != credential["credential_revision"]):
            raise GovernanceIntegrityError("mobile.governance.root_credential_not_ready")
        return row, parsed

    def bootstrap(self):
        snapshot = self._snapshot()
        with self.database.transaction(write=False) as db:
            exists = db.execute("SELECT 1 FROM mobile_installation_root").fetchone()
            if exists:
                row, _ = self._root(db, snapshot)
                credential = json.loads(row["credential_json"])
                person_id = row["person_id"]
                other_credentials = [json.loads(record[0]) for record in db.execute("SELECT credential_json FROM mobile_external_core_credentials ORDER BY person_id")]
            else:
                person_id, credential = _person_id(), None
                other_credentials = []
        self.identity.credentials_load([] if credential is None else [credential, *other_credentials], bound_person_id=person_id)
        if credential is not None:
            self._still_current(snapshot)
            forget = getattr(self.identity, "forget_bootstrap_password", None)
            if forget is not None:
                forget()
            return self.status()

        def persist(previous, state):
            if previous is not None or state.get("voter_person_id") != person_id or state.get("status") != "ready":
                raise GovernanceIntegrityError("mobile.governance.invalid_initial_credential")
            now = max(1, int(time.time() * 1000))
            fields = ("beichen.installation-root.system-bootstrap.v1", snapshot["workspace_database_key"], person_id, snapshot["native_principal_id"], state["credential_id"])
            bootstrap_ref = hashlib.sha256(b"".join(value.encode() + b"\0" for value in fields)).hexdigest()
            key = _account_key(snapshot["native_principal_id"])
            nicknames = list(dict.fromkeys(name for name in (snapshot.get("account_name"), snapshot.get("display_name")) if name))
            profile = SenderPersonProfile(
                record_id=person_id, person_id=person_id,
                objective_identity_attributes={}, channel_identity_index={key: snapshot["native_principal_id"]},
                channel_identities={"yichen": {"account_ids": [{"account_id": snapshot["native_principal_id"], "account_key": key, "ingress_domain": "yichen_native", "stable_endpoint": "beichen-global"}], "nicknames": nicknames, "attributes": {}}},
                objective_relationships=(), subjective_relationships=(), subjective_affinity=0,
                knowledge_and_experiences=(), long_term_summary=f"{snapshot['display_name']}是本设备完成正式认证的安装根用户。",
                temporary_notes=None, person_relationships=(), permission_group_id=CORE_ADMIN_GROUP_ID,
                occurred_week="system_bootstrap", revision=now,
            )
            with self.database.transaction() as db:
                # Rust holds the authenticated host lock across this persistence callback.
                # Never reenter the native host while its credential operation is in flight.
                if db.execute("SELECT 1 FROM mobile_installation_root").fetchone():
                    raise GovernanceIntegrityError("mobile.governance.installation_root_conflict")
                db.execute("INSERT INTO mobile_person_registry VALUES (?,?,'current','active')", (person_id, snapshot["workspace_database_key"]))
                db.execute("INSERT INTO mobile_relationship_records VALUES (?,?,?,'system_bootstrap',?)", (person_id, snapshot["workspace_database_key"], profile.model_dump_json(), bootstrap_ref))
                db.execute("INSERT INTO mobile_account_bindings VALUES (?,?,?)", (key, person_id, snapshot["native_principal_id"]))
                db.execute("INSERT INTO mobile_external_core_admins VALUES (?,'active',?,?)", (person_id, state["credential_id"], state["credential_revision"]))
                db.execute("INSERT INTO mobile_installation_root VALUES (1,?,?,?,?,?,?,?,?)", (snapshot["workspace_database_key"], snapshot["formal_person_id"], snapshot["native_principal_id"], person_id, str(uuid.uuid4()), _json(state), bootstrap_ref, now))
                db.execute("UPDATE mobile_governance_state SET revision=revision+1 WHERE singleton=1")
                self._root(db, snapshot)
        self.identity.register_credential(person_id, persist=persist)
        self._still_current(snapshot)
        return self.status()

    def scope(self):
        snapshot = self._snapshot()
        with self.database.transaction(write=False) as db:
            row, _ = self._root(db, snapshot)
            return AuthenticatedXingshiScope(row["workspace_id"], row["formal_person_id"], row["source_scope_id"], snapshot["auth_session_id"], snapshot["generation"])

    def authorize(self, scope, *, action):
        scope.validate()
        if scope != self.scope():
            raise XingshiAccessDenied()

    def trusted_host_scope(self, session_id, *, connection=None, scope=None):
        if connection is None:
            self.scope()
            snapshot = self._snapshot()
        else:
            if (connection is not self.database._connection or not connection.in_transaction
                    or scope is None):
                raise XingshiAccessDenied("mobile.governance.transaction_scope_mismatch")
            snapshot = self._snapshot()
            row, _ = self._root(connection, snapshot)
            current = AuthenticatedXingshiScope(row["workspace_id"], row["formal_person_id"],
                row["source_scope_id"], snapshot["auth_session_id"], snapshot["generation"])
            if current != scope:
                raise XingshiAccessDenied("mobile.governance.transaction_scope_mismatch")
        return {"owner_id": snapshot["formal_person_id"], "principal_id": snapshot["native_principal_id"], "workspace_id": snapshot["workspace_database_key"], "desktop_session_id": session_id, "desktop_worker_generation": snapshot["generation"]}

    def status(self):
        snapshot = self._snapshot()
        with self.database.transaction(write=False) as db:
            row, _ = self._root(db, snapshot)
            state = db.execute("SELECT revision,beichen_core_enabled FROM mobile_governance_state WHERE singleton=1").fetchone()
            return {"person_id": row["person_id"], "governance_revision": state["revision"], "beichen_core_enabled": bool(state["beichen_core_enabled"]), "tool_auto_approve": False}

    def resolve_identity(self, ingress_domain, stable_endpoint, channel_account_id):
        from mobile_governance_identity import resolve_exact_identity
        snapshot = self._snapshot()
        with self.database.transaction(write=False) as db:
            row, profile = self._root(db, snapshot)
            if (ingress_domain, stable_endpoint, channel_account_id) == ("yichen_native", "beichen-global", row["native_principal_id"]):
                result = {"status": "resolved", "account_key": _account_key(row["native_principal_id"]), "record_id": row["person_id"], "person_id": row["person_id"], "permission_group_id": profile.permission_group_id, "revision": profile.revision, "person_profile": profile.model_dump(mode="json")}
            elif ingress_domain == "yichen_native":
                result = {"status": "unresolved"}
            else:
                result = resolve_exact_identity(db, row["workspace_id"], ingress_domain, stable_endpoint, channel_account_id)
                if result.get("person_id") == BEICHEN_SELF_PERSON_ID:
                    result = {"status": "unresolved"}
        self._still_current(snapshot)
        return result

    def workspace_native_person(self, source):
        """Read the existing root through an accepted, current native source."""
        from mobile_workspace.store import AcceptedWorkspaceSource
        from mobile_workspace.contracts import fail
        if (type(source) is not AcceptedWorkspaceSource or source._store is None
                or source._store.host.governance is not self or source._store.database is not self.database):
            fail("native_person_basis_required")
        with self.identity.authenticated_operation():
            snapshot = self._snapshot()
            proof = source.require_native_person(self.identity)
            return self._workspace_native_person_root(source, proof, snapshot)

    def _workspace_native_person_root(self, source, proof, snapshot):
        """Owner-only read shared by current execution and exact accepted reproof."""
        from mobile_governance_identity import exact_account_key, read_current_group, resolve_exact_identity, social_tables_available
        from mobile_workspace.contracts import fail
        endpoint, account = "yichen_framework:" + source.workspace_id, source.incoming["actor"]["account_id"]
        with self.database.transaction(write=False) as db:
            root, profile = self._root(db, snapshot)
            if (proof.person_id != root["formal_person_id"]
                    or source.authority["local_workspace_key"] != root["workspace_id"]):
                fail("native_person_root_mismatch")
            if not social_tables_available(db):
                fail("native_person_exact_lookup_unavailable")
            key = exact_account_key("external_channel", endpoint, account)
            exact = db.execute("SELECT person_id FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?",
                (root["workspace_id"], key)).fetchone()
            if exact is not None and exact["person_id"] != root["person_id"]:
                fail("native_person_identity_conflict")
            resolved = resolve_exact_identity(db, root["workspace_id"], "external_channel", endpoint, account)
            if resolved["status"] not in {"resolved", "unresolved"}:
                fail("native_person_exact_lookup_unavailable")
            if resolved["status"] == "resolved" and (resolved["person_id"] != root["person_id"]
                    or resolved["permission_group_id"] != profile.permission_group_id):
                fail("native_person_identity_conflict")
            group = read_current_group(db, profile.permission_group_id)
            revision = db.execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()[0]
        self._still_current(snapshot)
        return WorkspaceNativePersonProjection(profile, group, revision,
            source.binding["authority_sha256"], _seal=_WORKSPACE_PERSON_SEAL)

    def project_workspace_native_person(self, source, permission_group_id, canonical_subject_id):
        value = self.workspace_native_person(source)
        value.require_internal()
        if (canonical_subject_id != value.person_profile.person_id
                or permission_group_id != value.person_profile.permission_group_id):
            raise XingshiAccessDenied("mobile.governance.native_person_projection_mismatch")
        return {"status": "resolved", "group_id": value.permission_group.group_id,
            "group_name": value.permission_group.name,
            "soft_prompt_description": value.permission_group.soft_prompt_description,
            "administrative_identity": True, "governance_revision": value.governance_revision}

    def authorize_workspace_native_person(self, source, person_id, permission):
        permission = HardPermission(permission)
        value = self.workspace_native_person(source)
        value.require_internal()
        if person_id != value.person_profile.person_id:
            raise XingshiAccessDenied("mobile.governance.native_person_projection_mismatch")
        # There is no approved source-specific hard-effect projection for this
        # external channel. Recognizing a person is not granting remote tools.
        return {"allowed": False, "person_id": person_id, "permission": permission.value,
            "permission_group_id": value.permission_group.group_id,
            "group_revision": value.permission_group.revision, "governance_revision": value.governance_revision}

    def workspace_owner_alias(self, source):
        """Resolve a registered USER alias without lending it to a BOT."""
        from mobile_workspace.contracts import fail
        from mobile_workspace.governance_alias import account_binding
        from mobile_workspace.store import AcceptedWorkspaceSource
        if type(source) is not AcceptedWorkspaceSource:
            fail("owner_alias_authority_required")
        snapshot = self._snapshot()
        source.require_current(snapshot)
        authority, actor = source.authority, source.incoming["actor"]
        if (actor["kind"] != "user" or actor["account_id"] not in (
                    authority["source_account_id"], authority["local_account_id"])
                or authority["transport"] != "personal" or authority["same_owner"] is not True):
            return None
        if (authority["source_person_id"] != snapshot["formal_person_id"]
                or authority["local_person_id"] != snapshot["formal_person_id"]
                or authority["local_device_id"] != snapshot["device_id"]
                or authority["local_account_id"] != snapshot["native_principal_id"]):
            fail("owner_alias_authority_required")
        for prefix in ("source", "local"):
            expected = hashlib.sha256(b"yichen.native-device-principal.v1\0"
                + authority[prefix + "_person_id"].encode() + b"\0" + authority[prefix + "_device_id"].encode()).hexdigest()
            if authority[prefix + "_account_id"] != expected:
                fail("owner_alias_authority_required")
        key, account = account_binding(authority["source_workspace_id"], actor["account_id"])
        with self.database.transaction(write=False) as db:
            root, profile = self._root(db, snapshot)
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "relationship_account_bindings" in tables:
                conflict = db.execute("SELECT person_id,account_value FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?",
                    (root["workspace_id"], key)).fetchone()
                if conflict is not None and (conflict["person_id"] != root["person_id"] or conflict["account_value"] != actor["account_id"]):
                    fail("owner_alias_conflict")
            if profile.channel_identity_index.get(key) != actor["account_id"]:
                fail("owner_alias_not_registered")
            matches = [item.model_dump(mode="json", exclude_none=True)
                for details in profile.channel_identities.values() for item in details.account_ids if item.account_key == key]
            if matches != [account]:
                fail("owner_alias_conflict")
            return profile

    def register_workspace_peer(self, session, *, business, scope):
        from mobile_workspace.governance_alias import register_peer
        return register_peer(self, session, business=business, scope=scope)

    def project(self, permission_group_id, canonical_subject_id):
        if canonical_subject_id == BEICHEN_SELF_PERSON_ID:
            return {"status": "unresolved"}
        state = self.status()
        if canonical_subject_id != state["person_id"]:
            from mobile_governance_identity import read_current_group, read_current_person, social_tables_available
            snapshot = self._snapshot()
            with self.database.transaction(write=False) as db:
                root, _ = self._root(db, snapshot)
                if not social_tables_available(db):
                    result = {"status": "unavailable"}
                else:
                    profile = read_current_person(db, root["workspace_id"], canonical_subject_id)
                    if profile is None or profile.permission_group_id != permission_group_id or permission_group_id == CORE_ADMIN_GROUP_ID:
                        result = {"status": "unresolved"}
                    else:
                        group = read_current_group(db, permission_group_id)
                        revision = db.execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()[0]
                        result = {"status": "resolved", "group_id": group.group_id, "group_name": group.name,
                            "soft_prompt_description": group.soft_prompt_description, "administrative_identity": False,
                            "governance_revision": revision}
            self._still_current(snapshot)
            return result
        if permission_group_id != CORE_ADMIN_GROUP_ID:
            return {"status": "unresolved"}
        group = self.groups[CORE_ADMIN_GROUP_ID]
        # status() has validated the separate active external-core record.
        return {"status": "resolved", "group_id": group.group_id, "group_name": group.name, "soft_prompt_description": group.soft_prompt_description, "administrative_identity": True, "governance_revision": state["governance_revision"]}

    def authorize_current(self, person_id, permission):
        permission = HardPermission(permission)
        state = self.status()
        if person_id == BEICHEN_SELF_PERSON_ID:
            group = self.groups[STRANGER_GROUP_ID]
            return {"allowed": False, "person_id": person_id, "permission": permission.value,
                "permission_group_id": group.group_id, "group_revision": group.revision,
                "governance_revision": state["governance_revision"]}
        if person_id != state["person_id"]:
            from mobile_governance_identity import read_current_group, read_current_person, social_tables_available
            snapshot = self._snapshot()
            with self.database.transaction(write=False) as db:
                root, _ = self._root(db, snapshot)
                profile = read_current_person(db, root["workspace_id"], person_id) if social_tables_available(db) else None
                grouped = profile is not None and profile.permission_group_id != CORE_ADMIN_GROUP_ID
                group = read_current_group(db, profile.permission_group_id if grouped else STRANGER_GROUP_ID)
                revision = db.execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()[0]
                result = {"allowed": grouped and permission in group.hard_permissions, "person_id": person_id,
                    "permission": permission.value, "permission_group_id": group.group_id,
                    "group_revision": group.revision, "governance_revision": revision}
            self._still_current(snapshot)
            return result
        group = self.groups[CORE_ADMIN_GROUP_ID]
        return {"allowed": person_id == state["person_id"] and permission in group.hard_permissions, "person_id": person_id, "permission": permission.value, "permission_group_id": group.group_id if person_id == state["person_id"] else STRANGER_GROUP_ID, "group_revision": group.revision, "governance_revision": state["governance_revision"]}

    def authorize_beichen(self, permission):
        permission = HardPermission(permission)
        state = self.status()
        group = self.groups[CORE_ADMIN_GROUP_ID]
        return {"allowed": state["beichen_core_enabled"] and permission in group.hard_permissions, "principal_id": "beichen", "permission": permission.value, "permission_group_id": group.group_id, "group_revision": group.revision, "governance_revision": state["governance_revision"]}

    def set_beichen_core(self, enabled, *, password, reason, expected_revision):
        if type(enabled) is not bool or not isinstance(reason, str) or not reason.strip() or len(reason.encode()) > 4096:
            raise ValueError("mobile.governance.invalid_core_change")
        snapshot = self._snapshot()
        state = self.status()
        if type(expected_revision) is not int or state["governance_revision"] != expected_revision:
            raise GovernanceIntegrityError("mobile.governance.revision_conflict")
        now = int(time.time() * 1000)
        proposal = f"root-override-{now}"
        digest = hashlib.sha256(f"set-beichen-core:{str(enabled).lower()}:{reason}".encode()).hexdigest()
        args = dict(voter_person_id=state["person_id"], proposal_id=proposal, proposal_hash=digest, purpose="override_content_adopt", decision="yes")
        receipt = self.identity.issue_receipt(password, **args)
        self.identity.verify_receipt(receipt, **args)
        with self.database.transaction() as db:
            self._still_current(snapshot)
            self._root(db, snapshot)
            changed = db.execute("UPDATE mobile_governance_state SET revision=revision+1,beichen_core_enabled=? WHERE singleton=1 AND revision=?", (int(enabled), expected_revision)).rowcount
            if changed != 1:
                raise GovernanceIntegrityError("mobile.governance.revision_conflict")
            db.execute("INSERT INTO mobile_governance_audit VALUES (?,?,?,?,?,?)", (expected_revision + 1, state["person_id"], "set_beichen_core", reason, _json(receipt), now))
            self._still_current(snapshot)
        return self.status()
