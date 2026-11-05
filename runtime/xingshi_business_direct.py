"""Typed direct mutations; no formal task, source settlement, or SQL tool.

Only the authenticated host may supply beichen_run_id. It has already resolved
that ID against the real Beichen run repository before this transaction.
"""
from __future__ import annotations

import copy
import hashlib
import json
import secrets
from datetime import date, datetime
from zoneinfo import ZoneInfo

from mobile_business_mutation_contract import normalize_business_mutation
from core.beichen_hub.identity_channels import channel_identity_group_key, validate_objective_attributes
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
_DISPOSITIONS = {"create": "created", "update": "updated", "delete": "deleted",
                 "retire": "retired", "membership_attach": "membership_attached",
                 "membership_update": "membership_updated", "membership_detach": "membership_detached"}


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

    def mutate_business(self, scope, request, *, beichen_run_id, now_unix_ms):
        request = normalize_business_mutation(normalize_reference_channels(request))
        identifier(beichen_run_id)
        now = checked_int(now_unix_ms, minimum=1)
        dataset, action = _DATASETS[request["dataset"]], request["action"]
        mutation_id = "business_" + secrets.token_hex(16)
        with self._transaction(scope, "mutate_business") as db:
            refs, sources = self._direct_sources(db, scope, request["source_refs"], require_process_eligible=True)
            current = None
            if action != "create":
                record_id = request.get("person_id") if dataset == "relationships" else request["record_id"]
                current = self._entity(db, scope, dataset, identifier(record_id))
                if current is None:
                    raise XingshiNotFound("xingshi.business.not_found")
                if timestamp_millis(request["expected_modified_at"]) != max(current["revision"], current["updated_at_unix_ms"]):
                    raise XingshiSourceConflict("xingshi.formal.business.modified_at_conflict")
            payload = request.get("payload") or {}
            provenance = {"origin_run_id": beichen_run_id, "origin_step_id": mutation_id,
                          "mutation_id": mutation_id}
            if dataset == "relationships":
                value = self._direct_relationship(db, scope, current, payload, refs, provenance, now)
            elif dataset == "cognitions":
                value = self._direct_cognition(db, scope, current, payload, refs,
                    request["reason"], action, provenance, now)
            elif action.startswith("membership_"):
                value = self._direct_membership(db, scope, current, payload, refs, action, provenance, now)
            elif action == "delete":
                if dataset == "organizations":
                    for row in db.execute("SELECT person_record_id,record_json FROM social_organization_memberships WHERE workspace_id=? AND organization_id=?",
                                          (scope.workspace_id, current["organization_id"])).fetchall():
                        self._ledger(db, scope, "social_organization_memberships",
                                     current["organization_id"] + ":" + row[0], json.loads(row[1]), now, "delete")
                    db.execute("DELETE FROM social_organization_memberships WHERE workspace_id=? AND organization_id=?",
                               (scope.workspace_id, current["organization_id"]))
                self._direct_delete(db, scope, dataset, current, now)
                value = current
            else:
                value = copy.deepcopy(current) if current else {}
                if dataset.endswith("_journals"):
                    self._direct_journal(value, payload, dataset, current)
                else:
                    for key in _FIELDS[dataset]:
                        if key in payload or current is None:
                            value[key] = copy.deepcopy(payload.get(key))
                    if dataset == "events":
                        year, week = (int(part) for part in payload["occurred_week"].split("-W"))
                        try:
                            date.fromisocalendar(year, week, 1)
                        except ValueError as error:
                            raise XingshiInvalidRequest("xingshi.business.invalid_occurred_week") from error
                        settings = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
                        local = datetime.fromtimestamp(sources[0][0] / 1000, ZoneInfo(settings[0]))
                        if current is None:
                            value["record_id"] = self._event_record_id(db, scope, local)
                        value.update(start_memory_ref=sources[0][1], experienced_start_unix_ms=sources[0][0],
                                     experienced_end_unix_ms=sources[-1][0],
                                     cutoff_date=datetime.fromtimestamp(now / 1000, ZoneInfo(settings[0])).strftime("%Y-%m-%d"))
                    elif current is None:
                        value[DATASETS[dataset][1]] = ("knowledge_" if dataset == "temporary_knowledge" else "organization_") + secrets.token_hex(16)
                    if dataset == "temporary_knowledge" and current is None:
                        value.update(recorded_at_unix_ms=now, write_lease_id=None)
                value["source_refs"] = refs
                self._business_provenance(value, current, run_id=beichen_run_id,
                    step_id=mutation_id, mutation_id=mutation_id)
                value = self._put_entity(db, scope, dataset, value, now,
                                         expected=current["revision"] if current else None)
            record_id = value[DATASETS[dataset][1]]
            removed = action in {"delete", "retire"}
            return {"dataset": request["dataset"], "action": action,
                    "disposition": _DISPOSITIONS[action], "record_id": record_id,
                    "person_id": value["person_id"] if dataset == "relationships" else None,
                    "modified_at": None if removed else public_timestamp(max(value["revision"], value["updated_at_unix_ms"])),
                    "mutation_id": mutation_id}

    def _direct_delete(self, db, scope, dataset, value, now):
        table, key = DATASETS[dataset]
        if db.execute(f"DELETE FROM {table} WHERE workspace_id=? AND {key}=? AND revision=?",
                      (scope.workspace_id, value[key], value["revision"])).rowcount != 1:
            raise XingshiSourceConflict("xingshi.formal.business_revision_conflict")
        self._ledger(db, scope, table, value[key], value, now, "delete")

    def _direct_cognition(self, db, scope, current, payload, refs, reason, action, provenance, now):
        cognition_id = current["cognition_id"] if current else "cognition_" + secrets.token_hex(16)
        value = copy.deepcopy(current) if current else {"cognition_id": cognition_id}
        for key in _FIELDS["cognitions"]:
            if key in payload or current is None:
                value[key] = copy.deepcopy(payload.get(key))
        cognition = {key: value.get(key) for key in original.XingshiCognitionPayload.model_fields}
        cognition["cognition_id"] = cognition_id
        if action != "retire":
            try:
                original.XingshiCognitionPayload.model_validate(cognition, strict=True)
            except ValueError as error:
                raise XingshiInvalidRequest("xingshi.business.invalid_payload") from error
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
                        "expected_revision": current["revision"] if current else None}],
                    "cognition_revisions": [revision]}
        self._write_cognitions(db, scope, {"run_id": provenance["origin_run_id"]}, envelope, mutation, now)
        return current if action == "retire" else self._entity(db, scope, "cognitions", cognition_id)

    def _direct_relationship(self, db, scope, current, payload, refs, provenance, now):
        if current is None:
            return self._direct_person_create(db, scope, payload, refs, provenance, now)
        if current["person_id"] != current["record_id"] or not current["person_id"].startswith("PID_"):
            raise XingshiIntegrityError("xingshi.formal.relationship_identity_mismatch")
        item = {**copy.deepcopy(payload), "person_id": current["person_id"],
                "expected_revision": current["revision"], "source_refs": refs,
                "occurred_week": payload.get("occurred_week", current.get("occurred_week"))}
        if "objective_identity_attributes" in payload:
            try:
                validate_objective_attributes(payload["objective_identity_attributes"])
            except ValueError as error:
                raise XingshiInvalidRequest("xingshi.business.invalid_identity_attributes") from error
            item["objective_identity_attributes"] = {**current["objective_identity_attributes"], **payload["objective_identity_attributes"]}
        if "occurred_week" in payload:
            try:
                year, week = (int(part) for part in payload["occurred_week"].split("-W"))
                date.fromisocalendar(year, week, 1)
            except ValueError as error:
                raise XingshiInvalidRequest("xingshi.business.invalid_occurred_week") from error
        item.pop("channel_identities", None)
        if "channel_identities" in payload:
            details = copy.deepcopy(current["channel_identities"])
            patches = []
            for patch in payload["channel_identities"]:
                domain, endpoint, account = (patch[key] for key in ("ingress_domain", "stable_endpoint", "channel_account_id"))
                if domain.casefold() == "yichen_native" or endpoint.casefold() == "beichen-global" or endpoint.casefold().startswith("yichen_framework:"):
                    raise XingshiInvalidRequest("xingshi.formal.native_binding_governance_only")
                key = "account_" + hashlib.sha256(f"{domain}\0{endpoint}\0{account}".encode()).hexdigest()[:32]
                group_key = channel_identity_group_key(domain, endpoint)
                patches.append({"operation": patch["action"], "channel_identity": {"key": key, "value": account}})
                group = details.setdefault(group_key, {"account_ids": [], "nicknames": [], "attributes": {}})
                group["account_ids"] = [entry for entry in group["account_ids"] if entry["account_key"] != key]
                if patch["action"] == "upsert":
                    group["account_ids"].append({"account_id": account, "account_key": key,
                                                "ingress_domain": domain, "stable_endpoint": endpoint})
                    if "nicknames" in patch:
                        group["nicknames"] = copy.deepcopy(patch["nicknames"])
                    if "attributes" in patch:
                        group["attributes"].update(copy.deepcopy(patch["attributes"]))
                if not group["account_ids"]:
                    del details[group_key]
            item.update(channel_identity_patches=patches, channel_identities=details)
        if "person_relationships" in payload:
            patches = []
            targets = set()
            for edge in payload["person_relationships"]:
                if edge["target_person_id"] in targets:
                    raise XingshiInvalidRequest("xingshi.business.duplicate_relationship_target")
                targets.add(edge["target_person_id"])
                edge_refs, _ = self._direct_sources(db, scope, edge["source_refs"], require_process_eligible=True)
                patches.append({"operation": "upsert", "target_person_id": edge["target_person_id"],
                                "relation_labels": edge["relation_labels"], "source_refs": edge_refs})
            item["person_relationship_patches"] = patches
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
        item = {"candidate_id": provenance["mutation_id"], "expected_revision": None,
            "objective_identity_attributes": copy.deepcopy(payload["objective_identity_attributes"]),
            "channel_identity_index": {}, "channel_identities": {},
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
        if person is None or person["person_id"] != payload["person_record_id"]:
            raise XingshiSourceConflict("xingshi.formal.relationship_target_missing")
        key = (scope.workspace_id, organization["organization_id"], person["record_id"])
        row = db.execute("SELECT record_json FROM social_organization_memberships WHERE workspace_id=? AND organization_id=? AND person_record_id=?", key).fetchone()
        previous = json.loads(row[0]) if row else None
        if (action == "membership_attach") != (previous is None):
            raise XingshiSourceConflict("xingshi.business.membership_state_changed")
        now = max(now, organization["revision"] + 1,
                  previous["updated_at_unix_ms"] + 1 if previous else now)
        item = {"organization_id": organization["organization_id"], "target_person_id": person["person_id"],
                "operation": "remove" if action == "membership_detach" else "upsert",
                "source_refs": refs, "relation_label": payload.get("relation_label", previous.get("relation_label") if previous else None),
                "notes": payload.get("notes", previous.get("notes") if previous else None)}
        self._write_memberships(db, scope, {"run_id": provenance["origin_run_id"]},
                                {"step_id": provenance["origin_step_id"], "business_mutation_id": provenance["mutation_id"],
                                 "organization_memberships": [item]}, now)
        value = copy.deepcopy(organization)
        value["source_refs"] = refs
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
            if payload["period_start"] != expected_start or payload["period_end"] != expected_end or (current and current["journal_id"] != journal_id):
                raise ValueError("journal period does not match its canonical identity")
        except (ValueError, OverflowError) as error:
            raise XingshiInvalidRequest("xingshi.business.invalid_period") from error
        for key in ("title", "content", "period_start", "period_end", "last_month_plan_review", "new_month_plan"):
            if key in payload or current is None:
                value[key] = copy.deepcopy(payload.get(key))
        prefix = {"weekly": "week", "monthly": "month", "yearly": "year"}[kind]
        value.update(journal_id=journal_id)
        value[prefix + "_start"], value[prefix + "_end"] = expected_start, expected_end
