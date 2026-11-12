"""Original proposal mutations executed only inside the finalization transaction."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from core.beichen_hub.governance.contracts import STRANGER_GROUP_ID
from core.beichen_hub.identity_channels import ChannelIdentityDetails, validate_channel_identity_groups
from core.beichen_hub.information_control.contracts import SenderPersonProfile
from xingshi_business_contracts import DATASETS, sha_parts
from xingshi_business_direct import FormalBusinessDirectMutations, cognition_fast_map
from xingshi_contracts import XingshiAccessDenied, XingshiIntegrityError, XingshiInvalidRequest, XingshiSourceConflict
from xingshi_self_identity import require_ordinary_person, validate_account_ownership


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _native_account(key, value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        return False
    expected = "account_" + hashlib.sha256(("yichen_native\0beichen-global\0" + value).encode()).hexdigest()[:32]
    return key == expected


def _channel_details(value, index, *, hydrate):
    details = copy.deepcopy(value or {})
    if hydrate:
        retained = set()
        for key in sorted(details):
            accounts = []
            for account in details[key]["account_ids"]:
                account_key = account["account_key"]
                if index.get(account_key) == account["account_id"] and account_key not in retained:
                    accounts.append(account)
                    retained.add(account_key)
            details[key]["account_ids"] = accounts
        details = {key: group for key, group in details.items() if group["account_ids"]}
        for key, value in sorted(index.items()):
            if key not in retained:
                details.setdefault("unclassified", {"account_ids": [], "nicknames": [], "attributes": {}})["account_ids"].append({"account_id": value, "account_key": key})
    try:
        parsed = {key: ChannelIdentityDetails.model_validate(group) for key, group in details.items()}
        validate_channel_identity_groups(parsed, index)
        return {key: group.model_dump(mode="json", exclude_none=True) for key, group in parsed.items()}
    except (ValueError, TypeError) as exc:
        raise XingshiInvalidRequest("xingshi.formal.invalid_channel_identities") from exc


class FormalBusinessMutations(FormalBusinessDirectMutations):
    def sync_registered_person(self, scope, *, registration_scope=None):
        """Once-only projection from existing verified registration, never a reset."""
        root_scope = scope if registration_scope is None else registration_scope
        if registration_scope is not None:
            from mobile_xingshi_namespace import NamespaceStorageAuthority
            if (type(self._access) is not NamespaceStorageAuthority or self._access.scope != scope
                    or root_scope != self._access.registry.target_scope
                    or scope != self._access.registry.write_scope):
                raise XingshiAccessDenied("mobile.xingshi_restore.registration_scope_invalid")
        with self._transaction(scope, "sync_registered_person") as db:
            root = db.execute("SELECT * FROM mobile_installation_root WHERE workspace_id=? AND formal_person_id=? AND source_scope_id=?", (root_scope.workspace_id, root_scope.person_id, root_scope.source_scope_id)).fetchone()
            if root is None:
                raise XingshiSourceConflict("xingshi.formal.registered_root_missing")
            require_ordinary_person(root["person_id"])
            source = db.execute("SELECT * FROM mobile_relationship_records WHERE workspace_id=? AND person_id=?", (root_scope.workspace_id, root["person_id"])).fetchone()
            if source is None or source["provenance"] != "system_bootstrap" or source["bootstrap_ref"] != root["bootstrap_ref"]:
                raise XingshiIntegrityError("xingshi.formal.registered_root_proof_mismatch")
            try:
                profile = SenderPersonProfile.model_validate_json(source["profile_json"])
            except ValueError as exc:
                raise XingshiIntegrityError("xingshi.formal.registered_root_profile_invalid") from exc
            native_bindings = [(key, value) for key, value in profile.channel_identity_index.items() if _native_account(key, value)]
            if len(native_bindings) != 1 or native_bindings[0][1] != root["native_principal_id"] or profile.person_id != root["person_id"] or profile.record_id != root["person_id"]:
                raise XingshiIntegrityError("xingshi.formal.registered_root_binding_mismatch")
            account = db.execute("SELECT * FROM mobile_account_bindings WHERE account_key=?", (native_bindings[0][0],)).fetchone()
            if account is None or account["person_id"] != root["person_id"] or account["principal_id"] != root["native_principal_id"]:
                raise XingshiIntegrityError("xingshi.formal.registered_root_binding_mismatch")
            current = self._entity(db, scope, "relationships", root["person_id"])
            if current is not None:
                if (current.get("creation_provenance_kind") != "system_bootstrap" or current.get("creation_bootstrap_ref") != root["bootstrap_ref"] or current.get("person_id") != root["person_id"] or current.get("permission_group_id") != profile.permission_group_id or current["channel_identity_index"].get(native_bindings[0][0]) != root["native_principal_id"]):
                    raise XingshiIntegrityError("xingshi.formal.registered_root_authority_changed")
                self._check_accounts(db, scope, current)
                return current
            now = root["created_at"]
            value = profile.model_dump(mode="json")
            value.update(workspace_id=scope.workspace_id, source_refs=[], origin_run_id=None,
                         origin_step_id=None, origin_item_index=None,
                         creation_provenance_kind="system_bootstrap", creation_bootstrap_ref=root["bootstrap_ref"])
            db.execute("INSERT INTO relationship_person_identity_registry VALUES (?,?,'current','active',?,NULL)", (scope.workspace_id, profile.person_id, now))
            value = self._put_entity(db, scope, "relationships", value, now)
            self._bind_accounts(db, scope, value, now)
            return value

    def _check_accounts(self, db, scope, person):
        rows = db.execute("SELECT account_key,account_value,record_id,person_id FROM relationship_account_bindings WHERE workspace_id=? AND record_id=? ORDER BY account_key", (scope.workspace_id, person["record_id"])).fetchall()
        if len(rows) != len(person["channel_identity_index"]) or any(row["person_id"] != person["person_id"] or person["channel_identity_index"].get(row["account_key"]) != row["account_value"] for row in rows):
            raise XingshiIntegrityError("xingshi.formal.relationship_account_projection_mismatch")

    def _bind_accounts(self, db, scope, person, now):
        validate_account_ownership(person["person_id"], person["channel_identity_index"])
        for key, value in person["channel_identity_index"].items():
            current = db.execute("SELECT record_id,person_id,account_value FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?", (scope.workspace_id, key)).fetchone()
            if current is not None and tuple(current) != (person["record_id"], person["person_id"], value):
                raise XingshiSourceConflict("xingshi.formal.channel_account_already_bound")
            db.execute("INSERT INTO relationship_account_bindings VALUES (?,?,?,?,?,?,?) ON CONFLICT(workspace_id,account_key) DO NOTHING", (scope.workspace_id, key, value, person["record_id"], person["person_id"], now, now))
        self._check_accounts(db, scope, person)

    def _validate_relationship_snapshot(self, db, scope, item, *, direct_mutation=False):
        require_ordinary_person(item.get("person_id"))
        if item.get("expected_revision") is None:
            index = item["channel_identity_index"]
            validate_account_ownership(None, index)
            if any(_native_account(key, value) for key, value in index.items()):
                raise XingshiInvalidRequest("xingshi.formal.native_binding_governance_only")
            for key in index:
                if db.execute("SELECT 1 FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?", (scope.workspace_id, key)).fetchone():
                    raise XingshiSourceConflict("xingshi.formal.channel_account_already_bound")
            _channel_details(item.get("channel_identities"), index, hydrate=True)
            return None
        current = self._entity(db, scope, "relationships", item["person_id"])
        if current is None or current["person_id"] != item["person_id"] or current["revision"] != item["expected_revision"]:
            raise XingshiSourceConflict("xingshi.formal.relationship_revision_changed")
        require_ordinary_person(current["record_id"])
        self._check_accounts(db, scope, current)
        index = copy.deepcopy(current["channel_identity_index"])
        for patch in item.get("channel_identity_patches") or []:
            key, value = patch["channel_identity"]["key"], patch["channel_identity"]["value"]
            validate_account_ownership(None, {key: value})
            if _native_account(key, value):
                raise XingshiInvalidRequest("xingshi.formal.native_binding_governance_only")
            if patch["operation"] == "upsert":
                if key in index and index[key] != value:
                    raise XingshiSourceConflict("xingshi.formal.channel_account_value_conflict")
                existing = db.execute("SELECT record_id,person_id,account_value FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?", (scope.workspace_id, key)).fetchone()
                if existing is not None and tuple(existing) != (current["record_id"], current["person_id"], value):
                    raise XingshiSourceConflict("xingshi.formal.channel_account_already_bound")
                index[key] = value
            elif index.get(key) != value:
                raise XingshiSourceConflict("xingshi.formal.channel_account_value_conflict")
            else:
                del index[key]
        details = item.get("channel_identities")
        _channel_details(current["channel_identities"] if details is None else details, index, hydrate=details is None)
        return current

    def _apply_envelope(self, db, scope, run, envelope, commit_id, now):
        self._write_events(db, scope, run, envelope, now)
        self._write_cognitions(db, scope, run, envelope, commit_id, now)
        relationship_ids = self._write_relationships(db, scope, run, envelope, now)
        candidates = {item["candidate_id"]: person_id for item, person_id in zip(envelope["relationships"], relationship_ids)
            if item.get("candidate_id") is not None}
        for item in envelope["temporary_knowledge"]:
            current = self._validate_knowledge_operation(db, scope, item)
            operation = item.get("knowledge_action", "create")
            if operation == "create" and current is not None:
                continue
            if operation == "delete":
                self._direct_delete(db, scope, "temporary_knowledge", current, now)
                continue
            value = copy.deepcopy(current) if current is not None else {
                "knowledge_id": item["knowledge_id"], "recorded_at_unix_ms": now,
                "write_lease_id": "formal:" + run["run_id"]}
            for field in ("content", "classification_basis", "notes", "tags", "source_refs"):
                if field in item or current is None:
                    value[field] = copy.deepcopy(item.get(field))
            self._business_provenance(value, current, run_id=run["run_id"], step_id=envelope["step_id"])
            self._put_entity(db, scope, "temporary_knowledge", value, now,
                expected=current["revision"] if current is not None else None)
        for item in envelope["organizations"]:
            current = self._entity(db, scope, "organizations", item["organization_id"])
            value = copy.deepcopy(current) if current else {"organization_id": item["organization_id"]}
            for key in ("organization_kind", "title", "perception", "member_notes", "acquaintance_notes", "memo", "tags", "source_refs"):
                if item.get(key) is not None:
                    value[key] = copy.deepcopy(item[key])
                elif current is None:
                    value[key] = None
            self._business_provenance(value, current, run_id=run["run_id"], step_id=envelope["step_id"])
            self._put_entity(db, scope, "organizations", value, now, expected=item.get("expected_revision"))
        self._write_memberships(db, scope, run, envelope, now, candidates=candidates)
        for item in envelope["journals"]:
            dataset = item["kind"] + "_journals"
            current = self._entity(db, scope, dataset, item["journal_id"])
            value = copy.deepcopy(current) if current else {}
            for key in ("journal_id", "title", "content", "period_start", "period_end", "source_refs", "last_month_plan_review", "new_month_plan"):
                if item.get(key) is not None:
                    value[key] = copy.deepcopy(item[key])
                elif current is None:
                    value[key] = None
            prefix = {"weekly": "week", "monthly": "month", "yearly": "year"}[item["kind"]]
            value[prefix + "_start"], value[prefix + "_end"] = item["period_start"], item["period_end"]
            self._business_provenance(value, current, run_id=run["run_id"], step_id=envelope["step_id"])
            self._put_entity(db, scope, dataset, value, now, expected=item.get("expected_revision"))

    def _write_events(self, db, scope, run, envelope, now):
        for index, item in enumerate(envelope["events"]):
            refs = sorted(item["source_refs"])
            source = []
            for ref in refs:
                row = db.execute("SELECT experienced_at_unix_ms FROM formal_memory_identity_registry WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, ref)).fetchone()
                if row is None:
                    raise XingshiSourceConflict("xingshi.formal.event_source_not_memory")
                source.append((row[0], ref))
            source.sort()
            if not source:
                raise XingshiInvalidRequest()
            local = datetime.fromtimestamp(source[0][0] / 1000, ZoneInfo(run["timezone_name"]))
            iso = local.isocalendar()
            metadata = {"source_refs": refs, "occurred_week": f"{iso.year:04}-W{iso.week:02}",
                        "start_memory_ref": source[0][1], "experienced_start_unix_ms": source[0][0],
                        "experienced_end_unix_ms": source[-1][0],
                        "cutoff_date": datetime.fromtimestamp((run["window_end_exclusive_unix_ms"] - 1) / 1000, ZoneInfo(run["timezone_name"])).strftime("%Y-%m-%d")}
            record_id = item.get("existing_event_id")
            current = self._entity(db, scope, "events", record_id) if record_id else None
            if record_id is None:
                duplicate = None
                for row in db.execute("SELECT record_id FROM event_records WHERE workspace_id=?", (scope.workspace_id,)):
                    candidate = self._entity(db, scope, "events", row[0])
                    if all(candidate.get(key) == value for key, value in {**metadata, "summary": item["summary"], "notes": item.get("notes"), "score": item.get("score")}.items()):
                        duplicate = candidate
                        break
                if duplicate:
                    continue
                record_id = self._event_record_id(db, scope, local)
            value = copy.deepcopy(current) if current else {"record_id": record_id}
            value.update(metadata)
            value["summary"] = item["summary"]
            for key in ("notes", "score"):
                if item.get(key) is not None or current is None:
                    value[key] = item.get(key)
            self._business_provenance(value, current, run_id=run["run_id"], step_id=envelope["step_id"], item_index=index)
            self._put_entity(db, scope, "events", value, now, expected=item.get("expected_revision"))

    @staticmethod
    def _event_record_id(db, scope, local):
        prefix = local.strftime("E-%Y%m%d-%H%M%S")
        ordinals = []
        for row in db.execute("SELECT record_id FROM event_records WHERE workspace_id=? AND record_id LIKE ?", (scope.workspace_id, prefix + "-%")):
            suffix = row[0][len(prefix) + 1:]
            if suffix.isascii() and suffix.isdigit():
                ordinals.append(int(suffix))
        return f"{prefix}-{max(ordinals, default=0) + 1:02}"

    def _write_cognitions(self, db, scope, run, envelope, commit_id, now):
        for item in envelope["cognitions"]:
            payload = item["payload"]
            current = self._entity(db, scope, "cognitions", payload["cognition_id"])
            value = copy.deepcopy(current) if current else {"cognition_id": payload["cognition_id"]}
            clears = item.get("clear_fields", ()) if envelope.get("business_mutation_id") else ()
            for key in ("content", "notes", "score", "tags", "short_summary", "domain", "action_hint"):
                if payload.get(key) is not None or current is None or key in clears:
                    value[key] = payload.get(key)
            value["source_refs"] = copy.deepcopy(item["source_refs"])
            if item.get("classification_basis") is not None or current is None or "classification_basis" in clears:
                value["classification_basis"] = item.get("classification_basis")
            self._business_provenance(value, current, run_id=run["run_id"], step_id=envelope["step_id"],
                                      mutation_id=envelope.get("business_mutation_id"))
            value = self._put_entity(db, scope, "cognitions", value, now, expected=item.get("expected_revision"))
            fast_map = cognition_fast_map(value)
            db.execute("INSERT INTO cognition_fast_map VALUES (?,?,?,?) ON CONFLICT(workspace_id,cognition_id) DO UPDATE SET cognition_revision=excluded.cognition_revision,record_json=excluded.record_json", (scope.workspace_id, payload["cognition_id"], value["revision"], _json(fast_map)))
        new_ids = {item["payload"]["cognition_id"] for item in envelope["cognitions"]}
        retired = set()
        for index, item in enumerate(envelope["cognition_revisions"]):
            value = {"revision_id": item["revision_id"], "new_cognition_id": item.get("new_cognition", {}).get("cognition_id") if item.get("new_cognition") else None,
                     "new_cognition_payload": item.get("new_cognition"), "all_old_refs": item["all_old_refs"],
                     "model_judgment": item["model_judgment"], "model_reasoning": item.get("model_reasoning"),
                     "operations": item["operations"], "origin_run_id": run["run_id"], "origin_step_id": envelope["step_id"],
                     "origin_item_index": index, "commit_id": commit_id}
            if envelope.get("business_mutation_id") is not None:
                value.update(mutation_id=envelope["business_mutation_id"], source_refs=envelope["source_refs"])
            self._put_entity(db, scope, "cognition_revision_ledger", value, now)
            for operation in item["operations"]:
                if operation["kind"] in {"replace", "merge", "split", "retire"}:
                    retired.update(set(operation["old_cognition_ids"]) - new_ids)
        for record_id in sorted(retired):
            current = self._entity(db, scope, "cognitions", record_id)
            if current is None:
                raise XingshiIntegrityError("xingshi.formal.retired_cognition_missing")
            db.execute("DELETE FROM cognition_fast_map WHERE workspace_id=? AND cognition_id=?", (scope.workspace_id, record_id))
            if db.execute("DELETE FROM cognition_records WHERE workspace_id=? AND cognition_id=?", (scope.workspace_id, record_id)).rowcount != 1:
                raise XingshiIntegrityError()
            self._ledger(db, scope, "cognition_records", record_id, current, now, "delete")
        if envelope["cognitions"] or retired:
            if db.execute("UPDATE cognition_workspace_epochs SET current_set_epoch=current_set_epoch+1,updated_at_unix_ms=? WHERE workspace_id=?", (now, scope.workspace_id)).rowcount != 1:
                raise XingshiIntegrityError()

    def _issue_person_id(self, run, item, index):
        digest = sha_parts("xingshi.person-id.v1", run["workspace_id"], run["run_id"], item["candidate_id"], str(index), str(time.time_ns()), str(os.getpid()), secrets.token_hex(8))
        number = int(digest, 16) >> (256 - 130)
        alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
        person_id = "PID_" + "".join(alphabet[(number >> shift) & 31] for shift in range(125, -1, -5))
        require_ordinary_person(person_id)
        return person_id

    def _write_relationships(self, db, scope, run, envelope, now):
        ids = []
        for index, item in enumerate(envelope["relationships"]):
            current = self._validate_relationship_snapshot(db, scope, item,
                direct_mutation=envelope.get("business_mutation_id") is not None)
            if current is None:
                person_id = self._issue_person_id(run, item, index)
                value = {"record_id": person_id, "person_id": person_id,
                         "permission_group_id": STRANGER_GROUP_ID,
                         "creation_provenance_kind": "direct_mutation" if envelope.get("business_mutation_id") else "formal_run",
                         "creation_bootstrap_ref": None, "person_relationships": []}
                db.execute("INSERT INTO relationship_person_identity_registry VALUES (?,?,'current','active',?,NULL)", (scope.workspace_id, person_id, now))
            else:
                value = copy.deepcopy(current)
                person_id = value["person_id"]
            for key in ("objective_identity_attributes", "objective_relationships", "subjective_relationships", "subjective_affinity", "knowledge_and_experiences", "long_term_summary", "temporary_notes"):
                if item.get(key) is not None or current is None:
                    value[key] = copy.deepcopy(item.get(key))
            if item.get("clear_temporary_notes") is True:
                value["temporary_notes"] = None
            identity_index = copy.deepcopy(current["channel_identity_index"] if current else item["channel_identity_index"])
            for patch in item.get("channel_identity_patches") or []:
                key, account = patch["channel_identity"]["key"], patch["channel_identity"]["value"]
                if patch["operation"] == "upsert":
                    identity_index[key] = account
                else:
                    del identity_index[key]
                    changed = db.execute("DELETE FROM relationship_account_bindings WHERE workspace_id=? AND account_key=? AND account_value=? AND record_id=? AND person_id=?", (scope.workspace_id, key, account, value["record_id"], person_id)).rowcount
                    if changed != 1:
                        raise XingshiSourceConflict("xingshi.formal.channel_account_value_conflict")
            supplied = item.get("channel_identities")
            value["channel_identity_index"] = identity_index
            value["channel_identities"] = _channel_details(supplied if supplied is not None else (current["channel_identities"] if current else None), identity_index, hydrate=supplied is None)
            value.update(occurred_week=item["occurred_week"], source_refs=copy.deepcopy(item["source_refs"]))
            self._business_provenance(value, current, run_id=run["run_id"], step_id=envelope["step_id"],
                                      mutation_id=envelope.get("business_mutation_id"), item_index=index)
            value = self._put_entity(db, scope, "relationships", value, now, expected=item.get("expected_revision"))
            self._bind_accounts(db, scope, value, now)
            ids.append(value["record_id"])
        candidates = {item["candidate_id"]: person_id for item, person_id in zip(envelope["relationships"], ids)
            if item.get("candidate_id") is not None}
        for index, (item, source_id) in enumerate(zip(envelope["relationships"], ids)):
            # A direct patch that omits edges must not rebuild them from the projection.
            if (envelope.get("business_mutation_id") is not None
                    and item.get("person_relationships") is None
                    and not item.get("person_relationship_patches")):
                continue
            if item.get("person_relationships") is not None:
                for removed in db.execute("SELECT target_record_id,record_json FROM relationship_person_edges WHERE workspace_id=? AND source_record_id=?", (scope.workspace_id, source_id)).fetchall():
                    self._ledger(db, scope, "relationship_person_edges", source_id + ":" + removed[0], json.loads(removed[1]), now, "delete")
                db.execute("DELETE FROM relationship_person_edges WHERE workspace_id=? AND source_record_id=?", (scope.workspace_id, source_id))
            for patch_index, patch in enumerate(item.get("person_relationship_patches") or []):
                target_id = self._resolve_person(db, scope, patch, candidates=candidates)
                if target_id == source_id:
                    raise XingshiInvalidRequest("xingshi.formal.self_relationship_edge")
                if patch["operation"] == "remove":
                    removed = db.execute("SELECT record_json FROM relationship_person_edges WHERE workspace_id=? AND source_record_id=? AND target_record_id=?", (scope.workspace_id, source_id, target_id)).fetchone()
                    db.execute("DELETE FROM relationship_person_edges WHERE workspace_id=? AND source_record_id=? AND target_record_id=?", (scope.workspace_id, source_id, target_id))
                    if removed:
                        self._ledger(db, scope, "relationship_person_edges", source_id + ":" + target_id, json.loads(removed[0]), now, "delete")
                else:
                    existing = db.execute("SELECT record_json FROM relationship_person_edges WHERE workspace_id=? AND source_record_id=? AND target_record_id=?", (scope.workspace_id, source_id, target_id)).fetchone()
                    previous = json.loads(existing[0]) if existing else None
                    token = max(now, previous["revision"] + 1 if previous else now, previous["updated_at_unix_ms"] + 1 if previous else now)
                    edge = {"workspace_id": scope.workspace_id, "source_record_id": source_id, "target_record_id": target_id,
                            "relation_labels": patch["relation_labels"], "source_refs": patch["source_refs"],
                            "revision": token, "created_at_unix_ms": previous["created_at_unix_ms"] if previous else now, "updated_at_unix_ms": token}
                    if previous and previous.get("origin_run_id"):
                        edge.update({key: previous[key] for key in ("origin_run_id", "origin_step_id", "origin_item_index") if key in previous})
                    self._business_provenance(edge, previous, run_id=run["run_id"], step_id=envelope["step_id"],
                        mutation_id=envelope.get("business_mutation_id"), item_index=index * 128 + patch_index)
                    db.execute("INSERT INTO relationship_person_edges VALUES (?,?,?,?) ON CONFLICT(workspace_id,source_record_id,target_record_id) DO UPDATE SET record_json=excluded.record_json", (scope.workspace_id, source_id, target_id, _json(edge)))
                    self._ledger(db, scope, "relationship_person_edges", source_id + ":" + target_id, edge, now, "insert" if previous is None else "update")
            person = self._entity(db, scope, "relationships", source_id)
            edges = []
            for row in db.execute("SELECT target_record_id,record_json FROM relationship_person_edges WHERE workspace_id=? AND source_record_id=? ORDER BY target_record_id", (scope.workspace_id, source_id)):
                target = self._entity(db, scope, "relationships", row[0])
                if target is None:
                    raise XingshiIntegrityError("xingshi.formal.relationship_edge_target_missing")
                edge = json.loads(row[1])
                edges.append({"target_person_id": target["person_id"], "relation_labels": edge["relation_labels"], "source_refs": edge["source_refs"]})
            person["person_relationships"] = sorted(edges, key=lambda item: item["target_person_id"])
            db.execute("UPDATE relationship_records SET record_json=? WHERE workspace_id=? AND record_id=?", (_json(person), scope.workspace_id, source_id))
            self._ledger(db, scope, "relationship_records", source_id, person, now, "update")
        return ids

    def _resolve_person(self, db, scope, selector, *, candidates=None):
        if selector.get("target_candidate_id") is not None:
            person_id = (candidates or {}).get(selector["target_candidate_id"])
            if person_id is None:
                raise XingshiSourceConflict("xingshi.formal.relationship_candidate_missing")
            person = self._entity(db, scope, "relationships", person_id)
            if person is None or person["person_id"] != person_id:
                raise XingshiSourceConflict("xingshi.formal.relationship_target_missing")
            return person["record_id"]
        if selector.get("target_person_id") is not None:
            person = self._entity(db, scope, "relationships", selector["target_person_id"])
            if person is None or person["person_id"] != selector["target_person_id"]:
                raise XingshiSourceConflict("xingshi.formal.relationship_target_missing")
            return person["record_id"]
        identity = selector.get("target_channel_identity") or selector.get("person_channel_identity")
        if identity is None:
            raise XingshiInvalidRequest()
        row = db.execute("SELECT record_id,person_id FROM relationship_account_bindings WHERE workspace_id=? AND account_key=? AND account_value=?", (scope.workspace_id, identity["key"], identity["value"])).fetchone()
        if row is None:
            raise XingshiSourceConflict("xingshi.formal.relationship_target_missing")
        person = self._entity(db, scope, "relationships", row[0])
        if person is None or person["person_id"] != row[1]:
            raise XingshiIntegrityError("xingshi.formal.relationship_account_projection_mismatch")
        return row[0]

    def _write_memberships(self, db, scope, run, envelope, now, *, candidates=None):
        direct = envelope.get("business_mutation_id") is not None
        for item in envelope["organization_memberships"]:
            person_id = item["person_record_id"] if direct else self._resolve_person(db, scope, item, candidates=candidates)
            if self._entity(db, scope, "organizations", item["organization_id"]) is None:
                raise XingshiSourceConflict("xingshi.formal.organization_missing")
            key = (scope.workspace_id, item["organization_id"], person_id)
            previous_row = db.execute("SELECT record_json FROM social_organization_memberships WHERE workspace_id=? AND organization_id=? AND person_record_id=?", key).fetchone()
            previous = json.loads(previous_row[0]) if previous_row else None
            if item["operation"] == "remove":
                db.execute("DELETE FROM social_organization_memberships WHERE workspace_id=? AND organization_id=? AND person_record_id=?", key)
                if previous:
                    self._ledger(db, scope, "social_organization_memberships", item["organization_id"] + ":" + person_id, previous, now, "delete")
                continue
            value = {"workspace_id": scope.workspace_id, "organization_id": item["organization_id"], "person_record_id": person_id,
                     "relation_label": item["relation_label"], "notes": item.get("notes") if direct or item.get("notes") is not None else (previous.get("notes") if previous else None),
                     "source_refs": item["source_refs"], "created_at_unix_ms": previous["created_at_unix_ms"] if previous else now, "updated_at_unix_ms": now}
            if previous and previous.get("origin_run_id"):
                value.update({key: previous[key] for key in ("origin_run_id", "origin_step_id") if key in previous})
            self._business_provenance(value, previous, run_id=run["run_id"], step_id=envelope["step_id"],
                                      mutation_id=envelope.get("business_mutation_id"))
            db.execute("INSERT INTO social_organization_memberships VALUES (?,?,?,?) ON CONFLICT(workspace_id,organization_id,person_record_id) DO UPDATE SET record_json=excluded.record_json", (*key, _json(value)))
            self._ledger(db, scope, "social_organization_memberships", item["organization_id"] + ":" + person_id, value, now, "insert" if previous is None else "update")
