"""Fixed SQLite I/O for the real Rust governance core.

There is no voting policy or Python GovernanceService here. The native caller
controls each short transaction; effects are unavailable until a real content
owner is bound by the authenticated host.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from typing import Any

from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, STRANGER_GROUP_ID, PermissionGroup, DefaultGroupKind, HardPermission
from core.beichen_hub.governance.content_apply import ContentApplyOwner, GovernanceApplyCommand, default_governance_candidate_root
from core.beichen_hub.information_control.contracts import SenderPersonProfile
from core.beichen_hub.runtime import BeichenHubRuntime
from mobile_identity import MobileIdentityError
from mobile_governance_schema import DDL
from xingshi_self_identity import BEICHEN_SELF_PERSON_ID, SELF_DISPLAY_NAME


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


class MobileGovernanceRepository:
    """One identity-bound native adapter over the existing formal connection."""

    def __init__(self, database, identity):
        if not getattr(identity, "governance_supported", False):
            raise MobileIdentityError("beichen.governance.native_unavailable")
        self.database, self.identity = database, identity
        self._transaction = self._db = None
        self._content_owner = self._app = None
        self._owner_receipts = {}
        self._effect_lock = threading.Lock()
        self._closed = False
        self._persona_page_collection = None
        with identity.authenticated_operation() as snapshot:
            self._scope = dict(snapshot)
            database.initialize_schema("android.beichen.governance", 1, DDL)

    def bind_content_owner(self, owner, app):
        """Trusted construction only; a bool or renderer payload is not an owner."""
        from mobile_persona import MobilePersonaBarrier
        with self.identity.authenticated_operation(self._scope):
            if self._closed or self._transaction is not None or self._content_owner is not None:
                raise MobileIdentityError("beichen.governance.content_owner_conflict")
            if (not isinstance(owner, ContentApplyOwner)
                or owner._persona_store is not app.persona_store
                or not isinstance(app.runtime, BeichenHubRuntime)
                or app.project_root.resolve() != self.database.path.parent.resolve()
                or owner._candidate_root != default_governance_candidate_root(app.project_root).resolve()):
                raise MobileIdentityError("beichen.governance.content_owner_binding_mismatch")
            barrier = owner._switch_barrier
            if isinstance(barrier, MobilePersonaBarrier):
                if not barrier.matches(self, app):
                    raise MobileIdentityError("beichen.governance.content_owner_binding_mismatch")
            elif barrier is app.runtime:
                owner._switch_barrier = MobilePersonaBarrier(self, app)
            else:
                raise MobileIdentityError("beichen.governance.content_owner_binding_mismatch")
            self._content_owner, self._app = owner, app

    def call(self, request: dict[str, Any]):
        if self._closed:
            raise MobileIdentityError("beichen.governance.repository_closed")
        with self.identity.authenticated_operation(self._scope):
            try:
                return self.identity.governance_call(request, self._dispatch)
            finally:
                self._rollback()

    def create_reflection(self, prepared):
        """Internal original Notebook outbox submission, never a renderer op."""
        required = {"governance_request_id", "document_sha256", "proposal_id", "kind", "reason", "candidate", "submitted"}
        if not isinstance(prepared, dict) or set(prepared) != required or type(prepared["submitted"]) is not bool:
            raise MobileIdentityError("beichen.governance.reflection_submission_invalid")
        candidate = prepared["candidate"]
        if not isinstance(candidate, dict) or set(candidate) != {
                "candidate_ref", "candidate_sha256", "candidate_byte_length", "base_revision"}:
            raise MobileIdentityError("beichen.governance.reflection_submission_invalid")
        if self._content_owner is None or not self._content_owner._switch_barrier.available():
            raise MobileIdentityError("beichen.governance.content_apply_unavailable")
        result = self.call({"op": "create_reflection", "kind": prepared["kind"], "reason": prepared["reason"],
            "governance_request_id": prepared["governance_request_id"], "document_sha256": prepared["document_sha256"],
            **candidate})
        if result["proposal_id"] != prepared["proposal_id"]:
            raise MobileIdentityError("beichen.governance.reflection_submission_mismatch")
        return result

    def persona_page(self, *, collection, limit, offset):
        """Filter the UI page before the original native reconciliation/paging.

        The authenticated identity lock serializes this temporary query scope.
        No proposal is deleted or moved to another store; Rust still validates
        every returned record and commits expiry/invalidation as usual.
        """
        if collection not in {"active", "history"}:
            raise ValueError("beichen.governance.request_invalid")
        with self.identity.authenticated_operation(self._scope):
            if self._persona_page_collection is not None:
                raise MobileIdentityError("beichen.governance.transaction_conflict")
            self._persona_page_collection = collection
            try:
                return self.call({"op": "page", "limit": limit, "offset": offset})
            finally:
                self._persona_page_collection = None

    def close(self):
        with self.identity._lock:
            # Cleanup failure must not leave this epoch authorized for a new effect.
            self._closed = True
            self._content_owner = self._app = None
            self._owner_receipts.clear()
            self._rollback()

    def apply(self, proposal_id, *, override_receipt=None):
        """Run the original effect owner, then record its actual receipt in Rust.

        Unknown effect/transport failures retain applying. Retrying prepares the
        same command and uses the original PersonaStore target/CAS readback.
        """
        from mobile_persona import require_unpinned_entry
        require_unpinned_entry(self.identity)
        if not self._effect_lock.acquire(blocking=False):
            raise MobileIdentityError("beichen.governance.content_apply_busy")
        try:
            if override_receipt is None:
                command_raw = self.call({"op": "prepare", "proposal_id": proposal_id})
            else:
                if not isinstance(override_receipt, dict) or override_receipt.get("proposal_id") != proposal_id:
                    raise MobileIdentityError("beichen.governance.content_command_mismatch")
                outcome = self.call({"op": "override_adopt", "receipt": override_receipt})
                command_raw = outcome["apply_command"]
                if command_raw["proposal_id"] != proposal_id:
                    raise MobileIdentityError("beichen.governance.content_command_mismatch")
            command = GovernanceApplyCommand.model_validate(command_raw)
            owner = self._content_owner
            with owner._switch_barrier.effect():
                receipt = owner.execute(command)
            binding = {"op": "record_receipt", "proposal_id": command.proposal_id,
                "candidate_sha256": command.candidate_sha256, "governance_revision": command.governance_revision,
                "applied": receipt.applied, "owner_receipt_sha256": receipt.owner_receipt_sha256,
                "failure_code": receipt.failure_code}
            if receipt.proposal_id != command.proposal_id or receipt.executor_kind != command.kind:
                raise MobileIdentityError("beichen.governance.content_receipt_mismatch")
            with self.identity.authenticated_operation(self._scope):
                self._owner_receipts[command.proposal_id] = binding
                result = self.call(binding)
                self._owner_receipts.pop(command.proposal_id, None)
            if receipt.applied and command.kind == "persona_update":
                reconcile = getattr(owner, "reconcile_applied_appearance", None)
                if reconcile is not None:
                    reconcile()
            return result
        finally:
            self._effect_lock.release()

    def _rollback(self):
        if self._transaction is not None:
            transaction, self._transaction = self._transaction, None
            self._db = None
            error = RuntimeError("beichen.governance.transaction_interrupted")
            transaction.__exit__(RuntimeError, error, None)

    def _dispatch(self, request):
        op = request["op"]
        if op == "begin":
            if self._closed or self._transaction is not None:
                raise RuntimeError("beichen.governance.transaction_conflict")
            transaction = self.database.transaction()
            self._db = transaction.__enter__()
            self._transaction = transaction
            return None
        if op == "rollback":
            self._rollback()
            return None
        if op == "commit":
            if self._transaction is None:
                raise RuntimeError("beichen.governance.transaction_missing")
            transaction = self._transaction
            # Retain cleanup ownership until COMMIT actually succeeds.
            transaction.__exit__(None, None, None)
            self._transaction = self._db = None
            return None
        if self._db is None:
            raise RuntimeError("beichen.governance.transaction_missing")
        db = self._db
        if op in {"social_page", "social_group", "social_person", "social_group_members", "save_group", "delete_group",
                "assign_group", "advance_revision", "consume_social_receipt", "save_core", "social_admin"}:
            return self._social_dispatch(db, request)
        if op == "snapshot":
            return self._snapshot(db)
        if op == "content_owner_available":
            return (self._content_owner is not None and self._app is not None and not self._closed
                and self._content_owner._switch_barrier.available())
        if op == "get":
            return self._proposal(db, request["proposal_id"])
        if op == "find":
            row = db.execute("SELECT 1 FROM governance_proposals WHERE proposal_id=?", (request["proposal_id"],)).fetchone()
            return None if row is None else self._proposal(db, request["proposal_id"])
        if op == "insert_proposal":
            proposal = request["proposal"]
            binding = {key: value for key, value in proposal.items() if key not in {"state", "voters", "votes"}}
            requested_by = request["requested_by"]
            binding["requested_by_kind"], binding["requested_by_id"] = (
                ("software", "beichen") if requested_by is None else ("person", requested_by))
            workspace = self._root(db)["workspace_id"]
            db.execute("INSERT INTO governance_proposals VALUES (?,?,?,?,?,?,?,?)", (
                proposal["proposal_id"], workspace, _json(binding), proposal["kind"], proposal["governance_revision"],
                proposal["created_at_unix_ms"], proposal["deadline_at_unix_ms"], proposal["state"]))
            self._ledger(db, "governance_proposals", proposal["proposal_id"], proposal)
            for voter in proposal["voters"]:
                db.execute("INSERT INTO governance_proposal_voters VALUES (?,?,?,?)", (
                    proposal["proposal_id"], voter["principal_kind"], voter["principal_id"], voter["ordinal"]))
                self._ledger(db, "governance_proposal_voters", json.dumps([
                    proposal["proposal_id"], voter["principal_kind"], voter["principal_id"]]),
                    {"proposal_id": proposal["proposal_id"], **voter})
            return 1
        if op == "set_state":
            count = db.execute("UPDATE governance_proposals SET state=? WHERE proposal_id=? AND state=?", (
                request["state"], request["proposal_id"], request["expected"])).rowcount
            if count == 1:
                self._ledger(db, "governance_proposals", request["proposal_id"], self._proposal(db, request["proposal_id"]), operation="update")
            return count
        if op == "page":
            where, parameters = "", ()
            if self._persona_page_collection is not None:
                revision = self._snapshot(db)["governance_revision"]
                # Match native reconcile: applying is recoverable even past its
                # deadline; pending/approved expire or invalidate before paging.
                active = "(state='applying' OR (state IN ('pending','approved') AND governance_revision=? AND deadline_at_unix_ms>?))"
                selected = active if self._persona_page_collection == "active" else "NOT " + active
                where = " WHERE proposal_kind IN ('persona_update','work_mode_update') AND " + selected
                parameters = (revision, max(1, int(time.time() * 1000)))
            total = db.execute("SELECT count(*) FROM governance_proposals" + where, parameters).fetchone()[0]
            ids = [row[0] for row in db.execute("SELECT proposal_id FROM governance_proposals" + where +
                " ORDER BY created_at_unix_ms DESC,proposal_id DESC LIMIT ? OFFSET ?", parameters + (request["limit"], request["offset"]))]
            return {"ids": ids, "total": total}
        if op == "recoverable":
            return [row[0] for row in db.execute("SELECT proposal_id FROM governance_proposals WHERE state IN ('approved','applying') AND proposal_kind IN ('persona_update','work_mode_update','canvas_replace') ORDER BY created_at_unix_ms,proposal_id LIMIT ?", (request["limit"],))]
        if op == "consume_receipt":
            db.execute("INSERT INTO consumed_reauth_receipts VALUES (?,?,?,?,?,?,?,?)", (
                request["receipt_id"], request["proposal_id"], request["person_id"], request["candidate_sha256"],
                request["decision"], request["credential_revision"], request["governance_revision"], request["now_unix_ms"]))
            self._ledger(db, "consumed_reauth_receipts", request["receipt_id"], request)
            return 1
        if op == "insert_vote":
            vote = request["vote"]
            db.execute("INSERT INTO governance_votes VALUES (?,?,?,?,?,?)", (request["proposal_id"],
                vote["principal_kind"], vote["principal_id"], vote["decision"], vote["reauth_receipt_id"], vote["cast_at_unix_ms"]))
            self._ledger(db, "governance_votes", json.dumps([request["proposal_id"], vote["principal_kind"], vote["principal_id"]]), {"proposal_id": request["proposal_id"], **vote})
            return 1
        if op == "read_receipt":
            row = db.execute("SELECT receipt_id,record_json FROM governance_apply_receipts WHERE proposal_id=?", (request["proposal_id"],)).fetchone()
            if row is None:
                return None
            record = json.loads(row["record_json"])
            if record["proposal_id"] != request["proposal_id"] or record["receipt_id"] != row["receipt_id"]:
                raise RuntimeError("beichen.governance.apply_receipt_integrity")
            return record
        if op == "authorize_apply_receipt":
            expected = self._owner_receipts.get(request["proposal_id"])
            return expected is not None and all(expected[key] == value for key, value in request.items() if key != "op")
        if op == "insert_apply_receipt":
            receipt = request["receipt"]
            db.execute("INSERT INTO governance_apply_receipts VALUES (?,?,?,?)", (
                receipt["proposal_id"], receipt["receipt_id"], _json(receipt), request["now_unix_ms"]))
            self._ledger(db, "governance_apply_receipts", receipt["proposal_id"], receipt)
            return 1
        raise RuntimeError("beichen.governance.repository_operation_invalid")

    def _root(self, db):
        row = db.execute("SELECT * FROM mobile_installation_root WHERE singleton=1").fetchone()
        if row is None:
            raise RuntimeError("beichen.governance.installation_root_missing")
        return row

    def _snapshot(self, db):
        root = self._root(db)
        state = db.execute("SELECT revision,beichen_core_enabled FROM mobile_governance_state WHERE singleton=1").fetchone()
        if state is None:
            raise RuntimeError("beichen.governance.state_missing")
        principal = root["native_principal_id"]
        key = "account_" + hashlib.sha256(("yichen_native\0beichen-global\0" + principal).encode()).hexdigest()[:32]
        account = db.execute("SELECT * FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?", (root["workspace_id"], key)).fetchone()
        if (account is None or account["account_value"] != principal or account["person_id"] != root["person_id"]):
            raise RuntimeError("beichen.governance.exact_native_binding_required")
        credential = json.loads(root["credential_json"])
        if credential.get("voter_person_id") != root["person_id"]:
            raise RuntimeError("beichen.governance.credential_binding_mismatch")
        members = []
        for member in db.execute("SELECT * FROM mobile_external_core_admins ORDER BY person_id"):
            person_id = member["person_id"]
            rows = db.execute("SELECT record_id,revision,record_json FROM relationship_records WHERE workspace_id=? AND json_extract(record_json,'$.person_id')=? LIMIT 2", (root["workspace_id"], person_id)).fetchall()
            if len(rows) != 1:
                raise RuntimeError("beichen.governance.relationship_integrity")
            raw = json.loads(rows[0]["record_json"])
            profile = SenderPersonProfile.model_validate({name: raw[name] for name in SenderPersonProfile.model_fields if name in raw})
            if (profile.person_id != person_id or profile.record_id != rows[0]["record_id"]
                or profile.revision != rows[0]["revision"]):
                raise RuntimeError("beichen.governance.relationship_integrity")
            if person_id == root["person_id"] and (profile.record_id != account["record_id"] or profile.channel_identity_index.get(key) != principal):
                raise RuntimeError("beichen.governance.exact_native_binding_required")
            active = db.execute("SELECT lifecycle_status FROM relationship_person_identity_registry WHERE workspace_id=? AND person_id=?", (root["workspace_id"], person_id)).fetchone()
            other = db.execute("SELECT identity_person_id,credential_json FROM mobile_external_core_credentials WHERE person_id=?", (person_id,)).fetchone()
            known = credential if person_id == root["person_id"] else None if other is None else json.loads(other["credential_json"])
            if known is not None and (known.get("credential_id") != member["credential_id"]
                or known.get("credential_revision") != member["credential_revision"]):
                raise RuntimeError("beichen.governance.credential_binding_mismatch")
            members.append({"person_id": person_id, "status": member["status"],
                "credential_state": None if known is None else known["status"],
                "credential_id": member["credential_id"], "credential_revision": member["credential_revision"],
                "in_core_group": profile.permission_group_id == CORE_ADMIN_GROUP_ID,
                "active_person": active is not None and active[0] == "active",
                "identity_person_id": root["native_principal_id"] if person_id == root["person_id"] else None if other is None else other["identity_person_id"]})
        return {"root": {name: root[name] for name in ("workspace_id", "formal_person_id", "native_principal_id", "person_id")},
            "governance_revision": state["revision"], "beichen_core_enabled": bool(state["beichen_core_enabled"]),
            "actor_account_person_id": account["person_id"], "members": members}

    def _social_group(self, db, group_id):
        row = db.execute("SELECT * FROM mobile_permission_groups WHERE group_id=?", (group_id,)).fetchone()
        if row is None:
            return None
        raw = json.loads(row["record_json"])
        if raw.get("group_id") != group_id or raw.get("group_revision") != row["group_revision"]:
            raise RuntimeError("beichen.governance.group_integrity")
        PermissionGroup(group_id=group_id, name=raw["display_name"], soft_prompt_description=raw["soft_prompt_description"],
            hard_permissions=frozenset(HardPermission(name) for name in raw["hard_permissions"]), revision=row["group_revision"],
            builtin_kind=None if raw["builtin_kind"] is None else DefaultGroupKind(raw["builtin_kind"]))
        return {**raw, "governance_revision": db.execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()[0]}

    def _social_person_row(self, db, person_id):
        root = self._root(db)
        rows = db.execute("SELECT * FROM relationship_records WHERE workspace_id=? AND json_extract(record_json,'$.person_id')=? LIMIT 2",
            (root["workspace_id"], person_id)).fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise RuntimeError("beichen.governance.relationship_integrity")
        row, raw = rows[0], json.loads(rows[0]["record_json"])
        profile = SenderPersonProfile.model_validate({key: raw[key] for key in SenderPersonProfile.model_fields if key in raw})
        if profile.person_id != person_id or profile.record_id != row["record_id"] or profile.revision != row["revision"]:
            raise RuntimeError("beichen.governance.relationship_integrity")
        return row, raw, profile

    def _social_person(self, db, person_id):
        item = self._social_person_row(db, person_id)
        if item is None:
            return None
        row, _raw, profile = item
        workspace = self._root(db)["workspace_id"]
        active = db.execute("SELECT lifecycle_status FROM relationship_person_identity_registry WHERE workspace_id=? AND person_id=?",
            (workspace, person_id)).fetchone()
        bindings = db.execute("SELECT * FROM relationship_account_bindings WHERE workspace_id=? AND person_id=? ORDER BY account_key LIMIT 257",
            (workspace, person_id)).fetchall()
        if len(bindings) > 256:
            raise RuntimeError("beichen.governance.native_binding_integrity")
        identities = []
        for binding in bindings:
            native = binding["account_value"]
            if len(native) != 64 or any(char not in "0123456789abcdef" for char in native):
                continue
            key = "account_" + hashlib.sha256(("yichen_native\0beichen-global\0" + native).encode()).hexdigest()[:32]
            if binding["account_key"] != key:
                continue
            if binding["record_id"] != profile.record_id or profile.channel_identity_index.get(key) != native:
                raise RuntimeError("beichen.governance.native_binding_integrity")
            identities.append(native)
        selected = db.execute("SELECT identity_person_id FROM mobile_external_core_credentials WHERE person_id=?", (person_id,)).fetchone()
        if selected is not None:
            if selected[0] not in identities:
                raise RuntimeError("beichen.governance.native_binding_integrity")
            native_identity = selected[0]
        else:
            native_identity = identities[0] if len(identities) == 1 else None
        return dict(person_id=person_id, record_id=row["record_id"], permission_group_id=profile.permission_group_id,
            relationship_revision=profile.revision, active_person=active is not None and active[0] == "active",
            native_identity_person_id=native_identity)

    def _assign_social_group(self, db, person_id, group_id, expected):
        if person_id == BEICHEN_SELF_PERSON_ID:
            return 0
        item = self._social_person_row(db, person_id)
        if item is None or item[0]["revision"] != expected:
            return 0
        row, raw, _profile = item
        now = max(1, int(time.time() * 1000))
        raw.update(permission_group_id=group_id, revision=max(expected + 1, raw.get("updated_at_unix_ms", 0) + 1, now))
        raw["updated_at_unix_ms"] = raw["revision"]
        count = db.execute("UPDATE relationship_records SET revision=?,record_json=? WHERE workspace_id=? AND record_id=? AND revision=?",
            (raw["revision"], _json(raw), row["workspace_id"], row["record_id"], expected)).rowcount
        if count == 1:
            db.execute("INSERT INTO backup_change_ledger(workspace_id,table_name,operation,row_key,row_json,changed_at_unix_ms) VALUES (?,?,?,?,?,?)",
                (row["workspace_id"], "relationship_records", "update", row["record_id"], _json(raw), now))
        return count

    def _social_admin(self, db, person_id):
        member = db.execute("SELECT * FROM mobile_external_core_admins WHERE person_id=?", (person_id,)).fetchone()
        if member is None:
            return None
        root = self._root(db)
        detail = db.execute("SELECT * FROM mobile_external_core_credentials WHERE person_id=?", (person_id,)).fetchone()
        credential = json.loads(root["credential_json"]) if person_id == root["person_id"] else None if detail is None else json.loads(detail["credential_json"])
        return dict(person_id=person_id, status=member["status"], credential_state=None if credential is None else credential["status"],
            identity_person_id=root["native_principal_id"] if person_id == root["person_id"] else None if detail is None else detail["identity_person_id"],
            credential_record_id=member["credential_id"], credential_revision=member["credential_revision"],
            record_revision=1 if detail is None else detail["record_revision"],
            governance_revision=db.execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()[0])

    def _social_dispatch(self, db, request):
        op = request["op"]
        if op == "social_group":
            return self._social_group(db, request["group_id"])
        if op == "social_person":
            return self._social_person(db, request["person_id"])
        if op == "social_admin":
            return self._social_admin(db, request["person_id"])
        if op == "social_group_members":
            return [row[0] for row in db.execute("SELECT json_extract(record_json,'$.person_id') FROM relationship_records WHERE workspace_id=? AND json_extract(record_json,'$.permission_group_id')=? ORDER BY record_id",
                (self._root(db)["workspace_id"], request["group_id"]))]
        if op == "social_page":
            dataset, limit, offset = request["dataset"], request["limit"], request["offset"]
            workspace = self._root(db)["workspace_id"]
            if dataset == "groups":
                total = db.execute("SELECT count(*) FROM mobile_permission_groups").fetchone()[0]
                records = [self._social_group(db, row[0]) for row in db.execute("SELECT group_id FROM mobile_permission_groups ORDER BY group_id LIMIT ? OFFSET ?", (limit, offset))]
            elif dataset == "admins":
                total = db.execute("SELECT count(*) FROM mobile_external_core_admins").fetchone()[0]
                records = [self._social_admin(db, row[0]) for row in db.execute("SELECT person_id FROM mobile_external_core_admins ORDER BY person_id LIMIT ? OFFSET ?", (limit, offset))]
            elif dataset == "persons":
                total = db.execute("SELECT count(*) FROM relationship_person_identity_registry WHERE workspace_id=? AND lifecycle_status='active'", (workspace,)).fetchone()[0]
                records = []
                for row in db.execute("SELECT person_id FROM relationship_person_identity_registry WHERE workspace_id=? AND lifecycle_status='active' ORDER BY person_id LIMIT ? OFFSET ?", (workspace, limit, offset)):
                    item = self._social_person(db, row[0])
                    if item is None:
                        raise RuntimeError("beichen.governance.relationship_integrity")
                    profile = self._social_person_row(db, row[0])[2]
                    names = [name for group in profile.channel_identities.values() for name in group.nicknames]
                    label = (profile.objective_identity_attributes.get("display_name", SELF_DISPLAY_NAME)
                        if row[0] == BEICHEN_SELF_PERSON_ID else names[0] if names else row[0])
                    records.append({**item, "display_name": label,
                        "protected": row[0] in {BEICHEN_SELF_PERSON_ID, self._root(db)["person_id"]} or db.execute("SELECT 1 FROM mobile_external_core_admins WHERE person_id=? AND status='active'", (row[0],)).fetchone() is not None})
            else:
                total = db.execute("SELECT count(*) FROM governance_proposals WHERE proposal_kind IN ('add_external_core_admin','remove_external_core_admin')").fetchone()[0]
                records = [self._proposal(db, row[0]) for row in db.execute("SELECT proposal_id FROM governance_proposals WHERE proposal_kind IN ('add_external_core_admin','remove_external_core_admin') ORDER BY created_at_unix_ms DESC,proposal_id DESC LIMIT ? OFFSET ?", (limit, offset))]
            return dict(records=records, total=total, offset=offset, limit=limit)
        if op == "save_group":
            group = dict(request["group"])
            group.pop("governance_revision")
            expected = request["expected_group_revision"]
            if expected is None:
                db.execute("INSERT INTO mobile_permission_groups VALUES (?,?,?)", (group["group_id"], group["group_revision"], _json(group)))
                return 1
            return db.execute("UPDATE mobile_permission_groups SET group_revision=?,record_json=? WHERE group_id=? AND group_revision=?",
                (group["group_revision"], _json(group), group["group_id"], expected)).rowcount
        if op == "delete_group":
            members = self._social_dispatch(db, {"op": "social_group_members", "group_id": request["group_id"]})
            for person_id in members:
                current = self._social_person_row(db, person_id)
                if self._assign_social_group(db, person_id, STRANGER_GROUP_ID, current[0]["revision"]) != 1:
                    raise RuntimeError("beichen.governance.relationship_revision_conflict")
            return db.execute("DELETE FROM mobile_permission_groups WHERE group_id=? AND group_revision=?", (request["group_id"], request["expected_group_revision"])).rowcount
        if op == "assign_group":
            return self._assign_social_group(db, request["person_id"], request["group_id"], request["expected_relationship_revision"])
        if op == "advance_revision":
            return db.execute("UPDATE mobile_governance_state SET revision=revision+1 WHERE singleton=1 AND revision=?", (request["expected_governance_revision"],)).rowcount
        if op == "consume_social_receipt":
            db.execute("INSERT INTO mobile_social_save_receipts VALUES (?,?,?)", (request["receipt_id"], _json(request["binding"]), max(1, int(time.time() * 1000))))
            return 1
        if op == "save_core":
            person_id, credential = request["person_id"], request["credential"]
            current = self._social_person(db, person_id)
            if current is None or not current["active_person"] or current["native_identity_person_id"] != request["identity_person_id"] or current["relationship_revision"] != request["expected_relationship_revision"]:
                return 0
            if credential["voter_person_id"] != person_id:
                raise RuntimeError("beichen.governance.credential_binding_mismatch")
            root = self._root(db)
            if person_id == root["person_id"]:
                return 0
            member = db.execute("SELECT * FROM mobile_external_core_admins WHERE person_id=?", (person_id,)).fetchone()
            expected = request["expected_status"]
            if (expected is None and member is not None) or (expected is not None and (member is None or member["status"] != expected)):
                return 0
            if expected is None:
                db.execute("INSERT OR IGNORE INTO mobile_person_registry VALUES (?,?,'current','active')", (person_id, root["workspace_id"]))
                projected = db.execute("SELECT * FROM mobile_person_registry WHERE person_id=?", (person_id,)).fetchone()
                if projected["workspace_id"] != root["workspace_id"] or projected["lifecycle_state"] != "active":
                    raise RuntimeError("beichen.governance.relationship_integrity")
                db.execute("INSERT INTO mobile_external_core_admins VALUES (?,?,?,?)", (person_id, request["status"], credential["credential_id"], credential["credential_revision"]))
                db.execute("INSERT INTO mobile_external_core_credentials VALUES (?,?,?,1)", (person_id, request["identity_person_id"], _json(credential)))
            else:
                if member["credential_id"] != credential["credential_id"]:
                    return 0
                count = db.execute("UPDATE mobile_external_core_admins SET status=?,credential_revision=? WHERE person_id=? AND status=?",
                    (request["status"], credential["credential_revision"], person_id, expected)).rowcount
                if count != 1:
                    return 0
                db.execute("UPDATE mobile_external_core_credentials SET credential_json=?,record_revision=record_revision+1 WHERE person_id=? AND identity_person_id=?",
                    (_json(credential), person_id, request["identity_person_id"]))
            if request["destination_group_id"] is not None:
                return self._assign_social_group(db, person_id, request["destination_group_id"], request["expected_relationship_revision"])
            return 1
        raise RuntimeError("beichen.governance.repository_operation_invalid")

    def _proposal(self, db, proposal_id):
        row = db.execute("SELECT * FROM governance_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if row is None:
            raise LookupError("beichen.governance.proposal_not_found")
        binding = json.loads(row["binding_json"])
        if (row["workspace_id"] != self._root(db)["workspace_id"]
            or binding["proposal_id"] != row["proposal_id"] or binding["kind"] != row["proposal_kind"]
            or binding["governance_revision"] != row["governance_revision"]
            or binding["created_at_unix_ms"] != row["created_at_unix_ms"]
            or binding["deadline_at_unix_ms"] != row["deadline_at_unix_ms"]):
            raise RuntimeError("beichen.governance.proposal_integrity")
        binding.pop("requested_by_kind"); binding.pop("requested_by_id")
        return {**binding, "state": row["state"],
            "voters": [dict(item) for item in db.execute("SELECT principal_kind,principal_id,ordinal FROM governance_proposal_voters WHERE proposal_id=? ORDER BY ordinal", (proposal_id,))],
            "votes": [dict(item) for item in db.execute("SELECT principal_kind,principal_id,decision,cast_at_unix_ms,reauth_receipt_id FROM governance_votes WHERE proposal_id=? ORDER BY cast_at_unix_ms,principal_kind,principal_id", (proposal_id,))]}

    def _ledger(self, db, table, key, row, *, operation="insert"):
        root = self._root(db)
        if table == "governance_proposals":
            binding = json.loads(db.execute("SELECT binding_json FROM governance_proposals WHERE proposal_id=?", (key,)).fetchone()[0])
            row = {**row, **{name: binding[name] for name in ("requested_by_kind", "requested_by_id")}}
        db.execute("INSERT INTO backup_change_ledger(workspace_id,table_name,operation,row_key,row_json,changed_at_unix_ms) VALUES (?,?,?,?,?,?)", (
            root["workspace_id"], "beichen_governance." + table, operation,
            key, _json(row), max(1, int(time.time() * 1000))))
