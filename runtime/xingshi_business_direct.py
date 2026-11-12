"""Typed direct mutations; no formal task, source settlement, or SQL tool.

Only the authenticated host may supply beichen_run_id. It has already resolved
that ID against the real Beichen run repository before this transaction.
"""
from __future__ import annotations

import copy
import json
import re
import secrets
from datetime import date, datetime
from zoneinfo import ZoneInfo

from mobile_business_mutation_contract import ACTION_DISPOSITIONS, MUTATION_ID_PATTERN, normalize_business_mutation
from mobile_business_mutation_receipts import project_business_receipt
from mobile_business_channels import plan_reference_channels
from core.beichen_hub.governance.contracts import STRANGER_GROUP_ID
from core.beichen_hub.identity_channels import validate_objective_attributes
from core.beichen_hub.xingshi_graph import formal_analysis as original
from xingshi_business_contracts import DATASETS, identifier
from xingshi_contracts import (
    XingshiIntegrityError, XingshiInvalidRequest, XingshiNotFound,
    XingshiSourceConflict, checked_int, checked_text,
)
from xingshi_projection import public_timestamp, timestamp_millis


_DATASETS = {
    "event_records": "events", "cognition_records": "cognitions",
    "temporary_knowledge": "temporary_knowledge", "relationship_records": "relationships",
    "social_organizations": "organizations", "weekly_journals": "weekly_journals",
    "monthly_journals": "monthly_journals", "yearly_journals": "yearly_journals",
}
_FIELDS = {
    "events": ("summary", "notes", "score", "occurred_week"),
    "cognitions": ("content", "classification_basis", "notes", "score", "tags",
                   "short_summary", "domain", "action_hint"),
    "temporary_knowledge": ("content", "classification_basis", "notes", "tags"),
    "organizations": ("organization_kind", "title", "perception", "member_notes",
                      "acquaintance_notes", "memo", "tags"),
}
_JOURNAL_FIELDS = ("title", "content", "period_start", "period_end", "last_month_plan_review", "new_month_plan")
_PERSON_FIELDS = ("objective_relationships", "subjective_relationships", "subjective_affinity",
                  "knowledge_and_experiences", "long_term_summary", "temporary_notes", "occurred_week")


def _matches(current, value, fields):
    return all(current.get(field) == value.get(field) for field in fields)


def _apply_fields(value, payload, fields, *, creating=False):
    for key in fields:
        if key in payload or creating:
            value[key] = copy.deepcopy(payload.get(key))
        elif key in payload.get("clear_fields", ()):
            value[key] = None


def _validate_week(value):
    year, week = (int(part) for part in value.split("-W"))
    try:
        date.fromisocalendar(year, week, 1)
    except ValueError as error:
        raise XingshiInvalidRequest("xingshi.business.invalid_occurred_week") from error


def _content_token(value):
    return max(checked_int(value["revision"], minimum=1), checked_int(value["updated_at_unix_ms"], minimum=1))


def cognition_fast_map(value):
    projection = {key: value.get(key) for key in ("cognition_id", "short_summary", "tags", "domain", "action_hint")}
    return dict(projection, workspace_id=value["workspace_id"], cognition_revision=value["revision"],
                updated_at_unix_ms=value["updated_at_unix_ms"])


def normalize_reference_channels(request):
    """Contact knowledge is distinct from an authenticated connector's scope."""
    value = copy.deepcopy(request)
    if value.get("dataset") == "relationship_records":
        for patch in (value.get("payload") or {}).get("channel_identities", []):
            if "channel" not in patch:
                continue
            if "ingress_domain" in patch or "stable_endpoint" in patch:
                raise XingshiInvalidRequest("xingshi.business.ambiguous_channel_scope")
            channel = checked_text(patch.pop("channel"), max_bytes=128).strip().casefold()
            if "\0" in channel:
                raise XingshiInvalidRequest("xingshi.business.invalid_channel_reference")
            # This namespace cannot match an external_channel/native login claim.
            patch.update(ingress_domain="cognition_reference", stable_endpoint=channel)
    return value


class FormalBusinessDirectMutations:
    @staticmethod
    def _business_provenance(value, current, *, run_id, step_id, mutation_id=None, item_index=None):
        # A direct revision must not erase the formal receipt lineage of a row.
        if mutation_id is None or not current or not current.get("origin_run_id"):
            value.update(origin_run_id=run_id, origin_step_id=step_id)
            if mutation_id is not None:
                value["origin_kind"] = "direct_mutation"
            else:
                value.pop("origin_kind", None)
            if item_index is not None:
                value["origin_item_index"] = item_index
        if mutation_id is not None:
            value.update(mutation_id=mutation_id, mutation_origin_run_id=run_id,
                         mutation_origin_step_id=step_id)
        else:
            for key in ("mutation_id", "mutation_origin_run_id", "mutation_origin_step_id"):
                value.pop(key, None)

    def _direct_sources(self, db, scope, refs, *, require_process_eligible=False):
        result = {}
        eligibility = self.memory_store._process_eligibility(db, scope,
            verification_context=self._verification_context(db, scope)) if require_process_eligible else None
        for ref in refs:
            rows = db.execute("SELECT canonical_memory_id FROM formal_memory_identity_registry WHERE workspace_id=? AND canonical_memory_id=? UNION SELECT canonical_memory_id FROM formal_memory_identity_aliases WHERE workspace_id=? AND alias_id=? LIMIT 2",
                              (scope.workspace_id, ref, scope.workspace_id, ref)).fetchall()
            if not rows:
                raise XingshiSourceConflict("xingshi.business.source_not_found")
            if len(rows) != 1:
                raise XingshiIntegrityError("xingshi.business.source_alias_conflict")
            memory_id = rows[0][0]
            if eligibility is None:
                self.memory_store._read_verified(db, scope.workspace_id, memory_id)
            else:
                record = eligibility.read_verified(memory_id)
                if not eligibility.process_eligible(record):
                    raise XingshiSourceConflict("xingshi.business.source_formal_process_excluded")
            row = db.execute("SELECT experienced_at_unix_ms,is_model_visible FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?",
                             (scope.workspace_id, memory_id)).fetchone()
            if row is None or not row["is_model_visible"]:
                raise XingshiSourceConflict("xingshi.business.source_not_model_visible")
            result[memory_id] = row["experienced_at_unix_ms"]
        return sorted(result), sorted((timestamp, ref) for ref, timestamp in result.items())

    def get_business_mutation_receipt(self, scope, mutation_id):
        identifier(mutation_id)
        with self._transaction(scope, "read", write=False) as db:
            row = self._business_mutation_receipt_row(db, scope, mutation_id)
            return None if row is None else project_business_receipt(row)

    @staticmethod
    def _business_mutation_receipt_row(db, scope, mutation_id):
        return db.execute("SELECT * FROM business_mutation_receipts WHERE workspace_id=? AND mutation_id=?",
            (scope.workspace_id, mutation_id)).fetchone()

    def mutate_business(self, scope, request, *, beichen_run_id, now_unix_ms, mutation_id=None):
        request = normalize_reference_channels(normalize_business_mutation(request))
        identifier(beichen_run_id)
        now = checked_int(now_unix_ms, minimum=1)
        dataset, action = _DATASETS[request["dataset"]], request["action"]
        if mutation_id is None:
            mutation_id = "business_" + secrets.token_hex(16)
        elif not isinstance(mutation_id, str) or not re.fullmatch(MUTATION_ID_PATTERN, mutation_id):
            raise XingshiInvalidRequest("xingshi.business.invalid_mutation_id")
        request_sha256 = self._hash(request)
        with self._transaction(scope, "mutate_business") as db:
            receipt = self._business_mutation_receipt_row(db, scope, mutation_id)
            if receipt is not None:
                if receipt["request_sha256"] != request_sha256 or receipt["beichen_run_id"] != beichen_run_id:
                    raise XingshiSourceConflict("xingshi.business.mutation_id_conflict")
                return project_business_receipt(receipt)
            refs, sources = self._direct_sources(db, scope, request["source_refs"], require_process_eligible=True)
            current = None
            if action != "create":
                record_id = request.get("person_id") if dataset == "relationships" else request["record_id"]
                current = self._entity(db, scope, dataset, identifier(record_id))
                if current is None:
                    raise XingshiNotFound("xingshi.business.not_found")
                if timestamp_millis(request["expected_modified_at"]) != _content_token(current):
                    raise XingshiSourceConflict("xingshi.formal.business.modified_at_conflict")
            payload = request.get("payload") or {}
            provenance = {"origin_run_id": beichen_run_id, "origin_step_id": mutation_id,
                          "mutation_id": mutation_id}
            if dataset == "relationships":
                if action == "delete":
                    self._direct_delete_relationship(db, scope, current, now)
                    value = current
                else:
                    value = self._direct_relationship(db, scope, current, payload, refs, provenance, now)
            elif dataset == "cognitions":
                value = self._direct_cognition(db, scope, current, payload, refs,
                    request["reason"], action, provenance, now)
            elif action.startswith("membership_"):
                value = self._direct_membership(db, scope, current, payload, refs, action, provenance, now)
            elif action == "delete":
                if dataset == "organizations" and db.execute(
                    "SELECT 1 FROM social_organization_memberships WHERE workspace_id=? AND organization_id=? LIMIT 1",
                    (scope.workspace_id, current["organization_id"])).fetchone():
                    raise XingshiSourceConflict("xingshi.business.organization_has_members")
                self._direct_delete(db, scope, dataset, current, now)
                value = current
            else:
                value = self._direct_content(db, scope, dataset, current, payload, refs, sources, provenance, now)
            record_id = value[DATASETS[dataset][1]]
            removed = action in {"delete", "retire"}
            result = {"dataset": request["dataset"], "action": action,
                    "disposition": ACTION_DISPOSITIONS[action], "record_id": record_id,
                    "person_id": value["person_id"] if dataset == "relationships" else None,
                    "modified_at": None if removed else public_timestamp(_content_token(value)),
                    "mutation_id": mutation_id}
            db.execute("""INSERT INTO business_mutation_receipts
                (workspace_id,mutation_id,request_sha256,beichen_run_id,before_revision,result_revision,result_json,created_at_unix_ms)
                VALUES (?,?,?,?,?,?,?,?)""", (scope.workspace_id, mutation_id, request_sha256, beichen_run_id,
                    current["revision"] if current else None, None if removed else value["revision"],
                    json.dumps(result, ensure_ascii=False, separators=(",", ":")), now))
            return project_business_receipt(self._business_mutation_receipt_row(db, scope, mutation_id))

    def _direct_content(self, db, scope, dataset, current, payload, refs, sources, provenance, now):
        value = copy.deepcopy(current) if current else {}
        if dataset.endswith("_journals"):
            self._direct_journal(value, payload, dataset, current)
            fields = _JOURNAL_FIELDS
        else:
            fields = _FIELDS[dataset]
            _apply_fields(value, payload, fields, creating=current is None)
            if dataset == "events":
                _validate_week(payload["occurred_week"])
                if current is None:
                    settings = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                        (scope.workspace_id,)).fetchone()
                    timezone = ZoneInfo(settings[0])
                    value["record_id"] = self._event_record_id(db, scope, datetime.fromtimestamp(sources[0][0] / 1000, timezone))
                    value["cutoff_date"] = datetime.fromtimestamp(now / 1000, timezone).date().isoformat()
                fields += ("start_memory_ref", "experienced_start_unix_ms", "experienced_end_unix_ms")
                value.update(start_memory_ref=sources[0][1], experienced_start_unix_ms=sources[0][0],
                             experienced_end_unix_ms=sources[-1][0])
            elif current is None:
                value[DATASETS[dataset][1]] = ("knowledge_" if dataset == "temporary_knowledge"
                                               else "organization_") + secrets.token_hex(16)
                if dataset == "temporary_knowledge":
                    value.update(recorded_at_unix_ms=now, write_lease_id=None)
        value["source_refs"] = refs
        if current is not None and _matches(current, value, (*fields, "source_refs")):
            return current
        self._business_provenance(value, current, run_id=provenance["origin_run_id"],
            step_id=provenance["origin_step_id"], mutation_id=provenance["mutation_id"])
        return self._put_entity(db, scope, dataset, value, now, expected=current["revision"] if current else None)

    def _direct_delete(self, db, scope, dataset, value, now):
        table, key = DATASETS[dataset]
        if db.execute(f"DELETE FROM {table} WHERE workspace_id=? AND {key}=? AND revision=?",
                      (scope.workspace_id, value[key], value["revision"])).rowcount != 1:
            raise XingshiSourceConflict("xingshi.formal.business_revision_conflict")
        self._ledger(db, scope, table, value[key], value, now, "delete")

    def _direct_delete_relationship(self, db, scope, current, now):
        from xingshi_business_mutations import _native_account
        from xingshi_self_identity import BEICHEN_SELF_PERSON_ID

        workspace, person = scope.workspace_id, current.get("person_id")
        if person != current["record_id"]:
            raise XingshiIntegrityError("xingshi.formal.relationship_identity_mismatch")
        if (person == BEICHEN_SELF_PERSON_ID or current.get("creation_provenance_kind") == "system_bootstrap"
                or current.get("permission_group_id") != STRANGER_GROUP_ID):
            raise XingshiSourceConflict("xingshi.business.person_delete_protected")
        identity = db.execute("""SELECT identity_kind,lifecycle_status,tombstoned_at_unix_ms
            FROM relationship_person_identity_registry WHERE workspace_id=? AND person_id=?""",
            (workspace, person)).fetchone()
        if identity is None or tuple(identity) != ("current", "active", None):
            raise XingshiIntegrityError("xingshi.business.person_delete_registry_mismatch")

        # Governance tables are optional for a standalone store. They live in
        # the installation scope, which can differ from the current data scope.
        tables = {row[0] for row in db.execute("""SELECT name FROM sqlite_master
            WHERE type='table' AND name IN ('mobile_installation_root','mobile_external_core_admins',
                'governance_proposals','governance_proposal_voters')""")}
        root_tables = {"mobile_installation_root", "mobile_external_core_admins"}
        proposal_tables = {"governance_proposals", "governance_proposal_voters"}
        if (any(tables & pair and not pair <= tables for pair in (root_tables, proposal_tables))
                or (not proposal_tables <= tables and db.execute("""SELECT 1 FROM xingshi_schema_versions
                    WHERE component='android.beichen.governance'""").fetchone())):
            raise XingshiIntegrityError("xingshi.business.person_delete_governance_unavailable")
        if root_tables <= tables and db.execute("""SELECT 1 FROM mobile_installation_root WHERE person_id=?
            UNION ALL SELECT 1 FROM mobile_external_core_admins
                WHERE person_id=? AND status IN ('pending','active') LIMIT 1""", (person, person)).fetchone():
            raise XingshiSourceConflict("xingshi.business.person_delete_protected")
        if proposal_tables <= tables and db.execute("""SELECT 1 FROM governance_proposals AS proposal
            WHERE proposal.state IN ('pending','approved','applying','apply_failed') AND (
                json_extract(proposal.binding_json,'$.target_person_id')=?
                OR (json_extract(proposal.binding_json,'$.requested_by_kind')='person'
                    AND json_extract(proposal.binding_json,'$.requested_by_id')=?)
                OR EXISTS (SELECT 1 FROM governance_proposal_voters AS voter
                    WHERE voter.proposal_id=proposal.proposal_id AND voter.principal_kind='person'
                    AND voter.principal_id=?)) LIMIT 1""", (person, person, person)).fetchone():
            raise XingshiSourceConflict("xingshi.business.person_delete_governance_reference")

        if db.execute("""SELECT 1 FROM social_organization_memberships
            WHERE workspace_id=? AND person_record_id=? LIMIT 1""", (workspace, person)).fetchone():
            raise XingshiSourceConflict("xingshi.business.person_delete_organization_membership")
        edges = current.get("person_relationships")
        if not isinstance(edges, list):
            raise XingshiIntegrityError("xingshi.business.person_delete_projection_mismatch")
        if edges or db.execute("""SELECT 1 FROM relationship_person_edges
            WHERE workspace_id=? AND source_record_id=? LIMIT 1""", (workspace, person)).fetchone():
            raise XingshiSourceConflict("xingshi.business.person_delete_outgoing_relationship")
        if db.execute("""SELECT 1 FROM relationship_person_edges
            WHERE workspace_id=? AND target_record_id=?
            UNION ALL SELECT 1 FROM relationship_records AS source, json_each(source.record_json,'$.person_relationships') AS edge
            WHERE source.workspace_id=? AND source.record_id<>?
                AND CASE WHEN edge.type='object' THEN json_extract(edge.value,'$.target_person_id') END=? LIMIT 1""",
            (workspace, person, workspace, person, person)).fetchone():
            raise XingshiSourceConflict("xingshi.business.person_delete_incoming_relationship")

        accounts = current.get("channel_identity_index")
        if not isinstance(accounts, dict):
            raise XingshiIntegrityError("xingshi.business.person_delete_projection_mismatch")
        if any(_native_account(key, value) for key, value in accounts.items()):
            raise XingshiSourceConflict("xingshi.business.person_delete_native_identity")
        self._check_accounts(db, scope, current)
        if db.execute("""SELECT 1 FROM relationship_account_bindings
            WHERE workspace_id=? AND person_id=? AND record_id<>?
            UNION ALL SELECT 1 FROM relationship_records
            WHERE workspace_id=? AND record_id<>? AND json_extract(record_json,'$.person_id')=?
            LIMIT 1""", (workspace, person, person, workspace, person, person)).fetchone():
            raise XingshiIntegrityError("xingshi.business.person_delete_projection_mismatch")
        if accounts and db.execute("""SELECT 1 FROM relationship_records AS other
            JOIN json_each(other.record_json,'$.channel_identity_index') AS account
            JOIN json_each(?) AS owned ON owned.key=account.key
            WHERE other.workspace_id=? AND other.record_id<>? LIMIT 1""",
            (json.dumps(accounts), workspace, person)).fetchone():
            raise XingshiIntegrityError("xingshi.business.person_delete_projection_mismatch")

        # Only the current record, its exact account projection and its active
        # registry entry are removed. The existing receipt handles exact replay.
        if db.execute("""DELETE FROM relationship_account_bindings
            WHERE workspace_id=? AND record_id=? AND person_id=?""",
            (workspace, person, person)).rowcount != len(accounts):
            raise XingshiIntegrityError("xingshi.business.person_delete_projection_mismatch")
        self._direct_delete(db, scope, "relationships", current, now)
        if db.execute("""DELETE FROM relationship_person_identity_registry
            WHERE workspace_id=? AND person_id=? AND identity_kind='current' AND lifecycle_status='active'""",
            (workspace, person)).rowcount != 1:
            raise XingshiIntegrityError("xingshi.business.person_delete_registry_mismatch")

    def _direct_cognition(self, db, scope, current, payload, refs, reason, action, provenance, now):
        cognition_id = current["cognition_id"] if current else "cognition_" + secrets.token_hex(16)
        value = copy.deepcopy(current) if current else {"cognition_id": cognition_id}
        _apply_fields(value, payload, _FIELDS["cognitions"], creating=current is None)
        value["source_refs"] = refs
        cognition = {key: value.get(key) for key in original.XingshiCognitionPayload.model_fields}
        cognition["cognition_id"] = cognition_id
        if action != "retire":
            try:
                original.XingshiCognitionPayload.model_validate(cognition, strict=True)
            except ValueError as error:
                raise XingshiInvalidRequest("xingshi.business.invalid_payload") from error
        if action == "update" and _matches(current, value, (*_FIELDS["cognitions"], "source_refs")):
            row = db.execute("SELECT cognition_revision,record_json FROM cognition_fast_map WHERE workspace_id=? AND cognition_id=?",
                (scope.workspace_id, cognition_id)).fetchone()
            if (row is not None and row["cognition_revision"] == current["revision"]
                    and json.loads(row["record_json"]) == cognition_fast_map(current)):
                return current
        mutation = provenance["mutation_id"]
        revision = {"revision_id": mutation + ":revision", "new_cognition": None if action == "retire" else cognition,
                    "all_old_refs": [{"cognition_id": cognition_id, "revision": current["revision"]}] if current else [],
                    "model_judgment": "direct_tool:" + action, "model_reasoning": reason,
                    "operations": [{"operation_id": mutation + ":operation", "kind": {"create": "create", "update": "replace", "retire": "retire"}[action],
                                    "old_cognition_ids": [cognition_id] if current else [], "note": reason}]}
        db.execute("INSERT INTO cognition_workspace_epochs VALUES (?,0,?) ON CONFLICT(workspace_id) DO NOTHING", (scope.workspace_id, now))
        envelope = {"step_id": mutation, "business_mutation_id": mutation, "source_refs": refs,
                    "cognitions": [] if action == "retire" else [{"payload": cognition,
                        "classification_basis": value.get("classification_basis"), "source_refs": refs,
                        "clear_fields": payload.get("clear_fields", []),
                        "expected_revision": current["revision"] if current else None}],
                    "cognition_revisions": [revision]}
        self._write_cognitions(db, scope, {"run_id": provenance["origin_run_id"]}, envelope, mutation, now)
        return current if action == "retire" else self._entity(db, scope, "cognitions", cognition_id)

    def _direct_relationship(self, db, scope, current, payload, refs, provenance, now):
        if current is None:
            return self._direct_person_create(db, scope, payload, refs, provenance, now)
        if current["person_id"] != current["record_id"] or not current["person_id"].startswith("PID_"):
            raise XingshiIntegrityError("xingshi.formal.relationship_identity_mismatch")
        from xingshi_self_identity import BEICHEN_SELF_PERSON_ID, update_self_channels
        if current["person_id"] == BEICHEN_SELF_PERSON_ID:
            return update_self_channels(db, scope, current, payload, now)
        if current.get("creation_provenance_kind") == "system_bootstrap":
            refs = current["source_refs"]
        item = {**copy.deepcopy(payload), "person_id": current["person_id"],
                "expected_revision": current["revision"], "source_refs": refs,
                "occurred_week": payload.get("occurred_week", current.get("occurred_week"))}
        if "objective_identity_attributes" in payload or "remove_objective_identity_attribute_keys" in payload:
            patch = payload.get("objective_identity_attributes", {})
            try:
                validate_objective_attributes(patch)
            except ValueError as error:
                raise XingshiInvalidRequest("xingshi.business.invalid_identity_attributes") from error
            attributes = {**current["objective_identity_attributes"], **patch}
            for key in payload.get("remove_objective_identity_attribute_keys", ()):
                attributes.pop(key, None)
            if len(attributes) > 128:
                raise XingshiInvalidRequest("xingshi.business.invalid_identity_attributes")
            item["objective_identity_attributes"] = attributes
        if "occurred_week" in payload:
            _validate_week(payload["occurred_week"])
        item.pop("channel_identities", None)
        index = current["channel_identity_index"]
        if "channel_identities" in payload:
            index, details = plan_reference_channels(current, payload["channel_identities"])
            old_index = current["channel_identity_index"]
            patches = [{"operation": "remove", "channel_identity": {"key": key, "value": account}}
                for key, account in old_index.items() if key not in index]
            patches += [{"operation": "upsert", "channel_identity": {"key": key, "value": account}}
                for key, account in index.items() if old_index.get(key) != account]
            item.update(channel_identity_patches=patches, channel_identities=details)
        item.pop("person_relationships", None)
        edges_current = True
        if "person_relationships" in payload:
            patches = []
            targets = set()
            for edge in payload["person_relationships"]:
                if edge["target_person_id"] in targets:
                    raise XingshiInvalidRequest("xingshi.business.duplicate_relationship_target")
                if self._resolve_person(db, scope, edge) == current["record_id"]:
                    raise XingshiInvalidRequest("xingshi.formal.self_relationship_edge")
                if edge["target_person_id"] == BEICHEN_SELF_PERSON_ID:
                    from xingshi_self_identity import read_self_identity
                    read_self_identity(db, scope.workspace_id)
                targets.add(edge["target_person_id"])
                edge_refs, _ = self._direct_sources(db, scope, edge["source_refs"], require_process_eligible=True)
                patches.append({"operation": "upsert", "target_person_id": edge["target_person_id"],
                                "relation_labels": edge["relation_labels"], "source_refs": edge_refs})
            wanted = sorted(({key: patch[key] for key in ("target_person_id", "relation_labels", "source_refs")}
                for patch in patches), key=lambda edge: edge["target_person_id"])
            projected = []
            for row in db.execute("""SELECT target_record_id,record_json FROM relationship_person_edges
                WHERE workspace_id=? AND source_record_id=? ORDER BY target_record_id""",
                (scope.workspace_id, current["record_id"])):
                edge = json.loads(row["record_json"])
                projected.append({"target_person_id": row["target_record_id"],
                    "relation_labels": edge.get("relation_labels"), "source_refs": edge.get("source_refs")})
            edges_current = current["person_relationships"] == projected == wanted
            if not edges_current:
                item.update(person_relationships=[], person_relationship_patches=patches)
        comparable = {**current, **{key: item[key] for key in
            (*_PERSON_FIELDS, "objective_identity_attributes", "channel_identities", "source_refs") if key in item}}
        comparable["channel_identity_index"] = index
        if item.get("clear_temporary_notes"):
            comparable["temporary_notes"] = None
        if current == comparable and edges_current:
            self._validate_relationship_snapshot(db, scope, item, direct_mutation=True)
            return current
        self._write_relationships(db, scope, {"run_id": provenance["origin_run_id"]},
                                  {"step_id": provenance["origin_step_id"], "business_mutation_id": provenance["mutation_id"],
                                   "relationships": [item]}, now)
        return self._entity(db, scope, "relationships", current["record_id"])

    def _direct_person_create(self, db, scope, payload, refs, provenance, now):
        try:
            validate_objective_attributes(payload["objective_identity_attributes"])
        except ValueError as error:
            raise XingshiInvalidRequest("xingshi.business.invalid_identity_attributes") from error
        settings = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
        local = datetime.fromtimestamp(now / 1000, ZoneInfo(settings[0])).isocalendar()
        index, details = plan_reference_channels(None, payload.get("channel_identities", ()))
        item = {"candidate_id": provenance["mutation_id"], "expected_revision": None,
            "objective_identity_attributes": copy.deepcopy(payload["objective_identity_attributes"]),
            "channel_identity_index": index, "channel_identities": details,
            "objective_relationships": [], "subjective_relationships": [],
            "subjective_affinity": 0, "knowledge_and_experiences": [], "long_term_summary": "",
            "occurred_week": f"{local.year:04}-W{local.week:02}", "source_refs": refs}
        for key in ("objective_relationships", "subjective_relationships", "subjective_affinity",
                "knowledge_and_experiences", "long_term_summary", "temporary_notes", "occurred_week"):
            if key in payload:
                item[key] = copy.deepcopy(payload[key])
        if "occurred_week" in payload:
            try:
                year, week = (int(part) for part in payload["occurred_week"].split("-W"))
                date.fromisocalendar(year, week, 1)
            except ValueError as error:
                raise XingshiInvalidRequest("xingshi.business.invalid_occurred_week") from error
        if "person_relationships" in payload:
            item["person_relationships"] = []
            item["person_relationship_patches"] = []
            targets = set()
            for edge in payload["person_relationships"]:
                target = edge["target_person_id"]
                if target in targets:
                    raise XingshiInvalidRequest("xingshi.business.duplicate_relationship_target")
                targets.add(target)
                edge_refs, _ = self._direct_sources(db, scope, edge["source_refs"], require_process_eligible=True)
                item["person_relationship_patches"].append({"operation": "upsert", "target_person_id": target,
                    "relation_labels": copy.deepcopy(edge["relation_labels"]), "source_refs": edge_refs})
        ids = self._write_relationships(db, scope,
            {"run_id": provenance["origin_run_id"], "workspace_id": scope.workspace_id},
            {"step_id": provenance["origin_step_id"], "business_mutation_id": provenance["mutation_id"],
             "relationships": [item]}, now)
        return self._entity(db, scope, "relationships", ids[0])

    def _direct_membership(self, db, scope, organization, payload, refs, action, provenance, now):
        person = self._entity(db, scope, "relationships", payload["person_record_id"])
        if person is None:
            raise XingshiSourceConflict("xingshi.formal.relationship_target_missing")
        key = (scope.workspace_id, organization["organization_id"], person["record_id"])
        row = db.execute("SELECT record_json FROM social_organization_memberships WHERE workspace_id=? AND organization_id=? AND person_record_id=?", key).fetchone()
        previous = json.loads(row[0]) if row else None
        if (action == "membership_attach") != (previous is None):
            raise XingshiSourceConflict("xingshi.business.membership_state_changed")
        if previous is not None and any(previous.get(field) != indexed for field, indexed in
                zip(("workspace_id", "organization_id", "person_record_id"), key)):
            raise XingshiIntegrityError("xingshi.business.membership_index_mismatch")
        now = max(now, _content_token(organization) + 1, previous["updated_at_unix_ms"] + 1 if previous else now)
        item = {"organization_id": organization["organization_id"], "person_record_id": person["record_id"],
                "operation": "remove" if action == "membership_detach" else "upsert",
                "source_refs": refs, "relation_label": payload.get("relation_label", previous.get("relation_label") if previous else None),
                "notes": (None if "notes" in payload.get("clear_fields", ()) else
                    payload.get("notes", previous.get("notes") if previous else None))}
        if action == "membership_update" and _matches(previous, item, ("source_refs", "relation_label", "notes")):
            return organization
        self._write_memberships(db, scope, {"run_id": provenance["origin_run_id"]},
                                {"step_id": provenance["origin_step_id"], "business_mutation_id": provenance["mutation_id"],
                                 "organization_memberships": [item]}, now)
        value = copy.deepcopy(organization)
        self._business_provenance(value, organization, run_id=provenance["origin_run_id"],
            step_id=provenance["origin_step_id"], mutation_id=provenance["mutation_id"])
        return self._put_entity(db, scope, "organizations", value, now, expected=organization["revision"])

    @staticmethod
    def _direct_journal(value, payload, dataset, current):
        try:
            start = date.fromisoformat(payload["period_start"])
            kind = dataset.removesuffix("_journals")
            iso = start.isocalendar()
            period = f"{iso.year:04}-W{iso.week:02}" if kind == "weekly" else f"{start.year:04}-{start.month:02}" if kind == "monthly" else f"{start.year:04}"
            _, journal_id, expected_start, expected_end = original._expected_journal_binding(original.XingshiFormalTaskKind(kind + "_journal"), period)
            if (payload["period_start"] != expected_start or payload["period_end"] != expected_end
                    or (current and (current["journal_id"], current["period_start"], current["period_end"])
                        != (journal_id, expected_start, expected_end))):
                raise ValueError("journal period does not match its canonical identity")
        except (ValueError, OverflowError) as error:
            raise XingshiInvalidRequest("xingshi.business.invalid_period") from error
        _apply_fields(value, payload, _JOURNAL_FIELDS, creating=current is None)
        prefix = {"weekly": "week", "monthly": "month", "yearly": "year"}[kind]
        value.update(journal_id=journal_id)
        value[prefix + "_start"], value[prefix + "_end"] = expected_start, expected_end
