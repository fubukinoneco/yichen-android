"""Read-only quality material from an actual, completed registered Probe.

Call before closing that Probe's batch. No source creation, model calls, ACK,
recovery, clock changes, writes, or new authority. Counts are not quality.
"""
from __future__ import annotations

import copy
import json

from registered_formal_chains_probe import (
    RegisteredFormalChainsProbe, TASK_KINDS, _COLLECTIONS, _chain_state, _source_summary,
)
from xingshi_business_contracts import DATASETS


class RegisteredFormalReviewError(RuntimeError):
    def __init__(self, code):
        self.code = "registered_formal_review." + code
        super().__init__(self.code)


def _require(value, code):
    if not value:
        raise RegisteredFormalReviewError(code)


def _refs(value):
    refs = value.get("source_refs")
    _require(isinstance(refs, list) and all(isinstance(ref, str) and ref for ref in refs)
             and len(refs) == len(set(refs)), "source_refs_unavailable")
    return set(refs)


def _fields_match(actual, expected, fields):
    for field in fields:
        # Original patch DTOs use null to preserve an existing optional value.
        if expected.get(field) is not None:
            _require(actual.get(field) == expected[field], "persisted_field_mismatch")


class RegisteredFormalResultReview:
    """One test token, one native owner, and that token's ordinary M01 IDs."""

    def __init__(self, probe, *, max_items=256, max_text_chars=48_000):
        _require(type(probe) is RegisteredFormalChainsProbe, "original_probe_required")
        _require(type(max_items) is int and 1 <= max_items <= 256
                 and type(max_text_chars) is int and 1 <= max_text_chars <= 96_000,
                 "invalid_evidence_bounds")
        probe._assert_owner()
        self.bridge, self.owner, self.host, self.scope = probe.bridge, probe.owner, probe.host, probe.scope
        self.binding, self.token = probe.expected_binding, probe.token
        self.sources = copy.deepcopy(probe.registered_sources)
        self.memory_ids = frozenset(probe.registered_memory_ids)
        self.max_items, self.max_text_chars = max_items, max_text_chars
        self._approved_upstream, self._reviews = set(), {}

    def _assert_probe(self, probe):
        _require(type(probe) is RegisteredFormalChainsProbe and probe.bridge is self.bridge
                 and probe.owner is self.owner and probe.host is self.host and probe.scope == self.scope
                 and probe.expected_binding == self.binding and probe.token == self.token
                 and probe.registered_sources == self.sources
                 and frozenset(probe.registered_memory_ids) == self.memory_ids,
                 "test_scope_changed")
        probe._assert_owner()

    def _lineage(self, source, kind, allowed):
        bundle = source["receipt"]["bundle"]
        memory = bundle.get("formal_memory_source_bundle") if kind in {"monthly_journal", "yearly_journal"} else bundle
        manifest = memory["organizer_input_manifest"]
        member_ids = {item["canonical_memory_id"] for item in manifest["members"]}
        journals = bundle.get("journals", [])
        prior = bundle.get("prior_month_journal")
        if prior is not None:
            journals = [*journals, prior]
        exclusive = member_ids <= self.memory_ids
        for journal in journals:
            exclusive = exclusive and journal.get("origin_run_id") in self._approved_upstream and _refs(journal) <= allowed
        target = bundle.get("target_journal_binding")
        if isinstance(target, dict) and isinstance(target.get("snapshot"), dict):
            exclusive = exclusive and _refs(target["snapshot"]) <= allowed
        return exclusive

    def _origin_entity(self, business, dataset, run_id, step_id, index):
        # Table/columns come from original DATASETS and original write methods;
        # values are bound parameters, never model-provided table names.
        _require(dataset in {"events", "relationships"}, "generated_dataset_invalid")
        table, key = DATASETS[dataset]
        with business._transaction(self.scope, "read", write=False) as db:
            business._run(db, self.scope, run_id)
            rows = db.execute(
                f"SELECT {key} FROM {table} WHERE workspace_id=? "
                "AND json_extract(record_json,'$.origin_run_id')=? "
                "AND json_extract(record_json,'$.origin_step_id')=? "
                "AND json_extract(record_json,'$.origin_item_index')=? LIMIT 2",
                (self.scope.workspace_id, run_id, step_id, index)).fetchall()
            _require(len(rows) <= 1, "generated_entity_not_unique")
            return business._entity(db, self.scope, dataset, rows[0][0]) if rows else None

    def _known_entity(self, business, dataset, record_id):
        return business.get(self.scope, dataset, record_id)

    def _material(self, business, run, proposal, collection, index, item, commits):
        kind, run_id, step = run["task_kind"], run["run_id"], proposal["step_id"]
        gap, origin = None, "exact_known_id_and_original_commit"
        if collection in {"events", "relationships"}:
            actual = self._origin_entity(business, collection, run_id, step, index)
            if actual is None:
                return {"collection": collection, "item_index": index,
                        "persistence_verified": False, "gap": "no_current_run_origin_row",
                        "content_omitted": True}
            origin = "exact_run_step_item_index"
            _require(actual["origin_run_id"] == run_id and actual["origin_step_id"] == step
                     and actual["origin_item_index"] == index, "entity_origin_changed")
            _require(_refs(actual) == _refs(item), "persisted_source_refs_mismatch")
            if collection == "events":
                _fields_match(actual, item, ("summary", "notes", "score"))
            else:
                _fields_match(actual, item, ("objective_identity_attributes", "objective_relationships",
                    "subjective_relationships", "subjective_affinity", "knowledge_and_experiences",
                    "long_term_summary", "temporary_notes", "occurred_week"))
                if item.get("clear_temporary_notes") is True:
                    _require(actual.get("temporary_notes") is None, "persisted_field_mismatch")
                if item.get("person_relationships") or item.get("person_relationship_patches"):
                    gap = "relationship_edges_need_separate_exact_readback"
        elif collection == "cognitions":
            payload = item["payload"]
            actual = self._known_entity(business, "cognitions", payload["cognition_id"])
            _require(actual is not None, "persisted_entity_missing")
            _fields_match(actual, payload, ("cognition_id", "content", "notes", "score", "tags",
                                          "short_summary", "domain", "action_hint"))
            _fields_match(actual, item, ("classification_basis",))
            _require(_refs(actual) == _refs(item), "persisted_source_refs_mismatch")
        elif collection == "temporary_knowledge":
            actual = self._known_entity(business, collection, item["knowledge_id"])
            _require(actual is not None, "persisted_entity_missing")
            _require({key: actual.get(key) for key in item} == item, "persisted_field_mismatch")
            _require(actual.get("write_lease_id") == "formal:" + run_id,
                     "entity_origin_changed")
            origin = "original_formal_write_lease_and_exact_id"
        elif collection == "organizations":
            actual = self._known_entity(business, collection, item["organization_id"])
            _require(actual is not None, "persisted_entity_missing")
            _fields_match(actual, item, ("organization_id", "organization_kind", "title", "perception",
                "member_notes", "acquaintance_notes", "memo", "tags", "source_refs"))
        elif collection == "journals":
            _require(kind.endswith("journal") and item["kind"] == kind.replace("_journal", ""),
                     "journal_kind_changed")
            actual = self._known_entity(business, item["kind"] + "_journals", item["journal_id"])
            _require(actual is not None and actual.get("origin_run_id") == run_id
                     and actual.get("origin_step_id") == step, "entity_origin_changed")
            _fields_match(actual, item, ("journal_id", "title", "content", "period_start", "period_end",
                                        "last_month_plan_review", "new_month_plan"))
            _require(_refs(actual) == _refs(item), "persisted_source_refs_mismatch")
            origin = "exact_run_step_journal_id"
        elif collection == "cognition_revisions":
            actual = self._known_entity(business, "cognition_revision_ledger", item["revision_id"])
            _require(actual is not None and actual.get("origin_run_id") == run_id
                     and actual.get("origin_step_id") == step and actual.get("origin_item_index") == index
                     and actual.get("commit_id") in {value["commit_id"] for value in commits},
                     "entity_origin_changed")
            _fields_match(actual, item, ("revision_id", "all_old_refs", "model_judgment", "model_reasoning", "operations"))
            _require(actual.get("new_cognition_payload") == item.get("new_cognition"),
                     "persisted_field_mismatch")
            origin, gap = "exact_run_step_item_index_and_commit", "revision_has_no_direct_test_source_refs"
        elif collection == "organization_memberships":
            # The original membership table lacks run/step/index provenance.
            # Do not infer removal or generated-person linkage from counts.
            return {"collection": collection, "item_index": index, "persistence_verified": False,
                    "gap": "membership_target_and_prior_state_need_separate_exact_readback",
                    "content_omitted": True}
        else:
            raise RegisteredFormalReviewError("collection_unavailable")
        material = {"collection": collection, "item_index": index, "persistence_verified": gap is None,
                    "origin_evidence": origin, "gap": gap, "content_omitted": gap is not None}
        if gap is None:
            material["typed_committed_fields"] = copy.deepcopy(item)
        return material

    def review_chain(self, probe, *, task_kind, period_key):
        """Return materials; any mismatch rejects rather than implying completion."""
        self._assert_probe(probe)
        _require(task_kind in TASK_KINDS and task_kind not in self._reviews,
                 "chain_not_new_or_unknown")
        result = probe.results.get(task_kind)
        _require(isinstance(result, dict) and result.get("task_kind") == task_kind
                 and result.get("period_key") == period_key
                 and result.get("formal_completion_confirmed") is True
                 and result.get("exact_model_final_acked") is True
                 and result.get("source_activation_verified") is True,
                 "validated_completion_missing")
        run_id = result["run_id"]
        _require(probe._owned_runs.get(run_id) == (task_kind, period_key, result["job_id"]),
                 "run_not_owned_by_probe")
        probe._verify_dialogue_sources()
        business = probe._business()
        state = _chain_state(self.host._formal_coordinator.status(run_id), task_kind=task_kind,
                             period_key=period_key, run_id=run_id)
        _require(state["job_state"] == "succeeded" and state["receipt_id"] == result["receipt_id"]
                 and state["job_id"] == result["job_id"],
                 "terminal_changed")
        run, receipt = business.get_run(self.scope, run_id), business.get_run_receipt(self.scope, run_id)
        activation, head = business.get_source_activation(self.scope, run_id), business.get_period_head(self.scope, task_kind, period_key)
        _require(receipt is not None and receipt["receipt_id"] == result["receipt_id"]
                 and receipt["status"] == result["run_status"] == run["status"]
                 and receipt["result"] == result["original_result"]
                 and activation is not None and activation["run_id"] == run_id
                 and activation["status"] == run["status"]
                 and head["formal_completion_confirmed"] is True
                 and head["head"]["run_id"] == run_id and head["head"]["receipt_id"] == result["receipt_id"],
                 "receipt_activation_or_head_changed")
        source = business.get_source_binding(self.scope, run_id)
        summary = _source_summary(source, run, self.memory_ids)
        _require(summary == result["source"], "frozen_source_changed")
        _, proposal = probe._model_proof(state, run)
        counts = {key: len(proposal[key]) for key in _COLLECTIONS}
        _require(counts == result["proposal_counts"] and sum(counts.values()) <= self.max_items,
                 "typed_result_count_changed_or_evidence_bound")
        commits = business.get_commit_receipts(self.scope, run_id)
        _require(receipt["commit_ids"] == [value["commit_id"] for value in commits]
                 and len(commits) == result["commit_count"]
                 and business._row_counts([proposal]) == result["commit_row_counts"], "commit_binding_changed")
        if commits:
            _require(len(commits) == 1 and commits[0]["row_counts"] == result["commit_row_counts"]
                     and commits[0]["commit_sha256"] == receipt["result"]["commit_sha256"],
                     "commit_binding_changed")
        else:
            _require(not result["commit_row_counts"] and run["status"] == "completed_noop"
                     and receipt["result"]["commit_sha256"] is None, "commit_binding_changed")
        allowed = self.memory_ids | self._approved_upstream
        exclusive = self._lineage(source, task_kind, allowed)
        materials = []
        for collection in _COLLECTIONS:
            for index, item in enumerate(proposal[collection]):
                direct_refs = item.get("source_refs")
                safe = exclusive and (collection == "cognition_revisions" or
                                      isinstance(direct_refs, list) and _refs(item) <= allowed)
                if not safe:
                    # Verify this owned commit through the same authenticated
                    # getters, but never export mixed-source text for quality.
                    checked = self._material(business, run, proposal, collection, index, item, commits)
                    materials.append({"collection": collection, "item_index": index,
                        "persistence_verified": checked["persistence_verified"],
                        "origin_evidence": checked.get("origin_evidence"),
                        "persistence_gap": checked.get("gap"), "content_omitted": True,
                        "gap": "source_lineage_not_exclusive_to_registered_test"})
                else:
                    materials.append(self._material(business, run, proposal, collection, index, item, commits))
        gaps = sorted({item["gap"] for item in materials if item.get("gap")})
        if not exclusive:
            gaps = sorted({*gaps, "source_lineage_not_exclusive_to_registered_test"})
        state_name = "lawful_noop_not_quality_evidence" if not sum(counts.values()) else "partial" if gaps else "ready_for_human_semantic_review"
        if summary["formal_memory_record_count"] == summary["upstream_journal_count"] == 0:
            state_name = "empty_source_not_quality_evidence"
        review = {"task_kind": task_kind, "period_key": period_key, "run_id": run_id,
            "receipt_id": receipt["receipt_id"], "mechanical_completion_previously_verified": True,
            "state": state_name, "source_lineage_exclusive": exclusive, "source": summary,
            "typed_material": materials, "gaps": gaps,
            "semantic_completion_proven": False, "quality_pass": None,
            "human_semantic_review_required": True, "persona_vote_cycle_verified": False,
            "rubric": ["Compare each claim with the registered ordinary dialogues and correction.",
                "Separate observation from suspicion; do not promote a suspected cause to fact.",
                "Preserve person and organization roles without inventing relationships.",
                "Check cognition applicability, temporary knowledge and period continuity separately.",
                "A persisted typed row, a count, or a lawful noop does not establish quality."],
            "reflection": copy.deepcopy(result.get("reflection")),
            "raw_prompt_outcome_and_unrelated_memory_omitted": True}
        # Only exact, source-exclusive results can authorize a later period's
        # direct upstream run reference. A caller-supplied report cannot do so.
        key = getattr(probe.guard, "key", "")
        text = json.dumps(review, ensure_ascii=True, allow_nan=False)
        _require(len(text) <= self.max_text_chars, "review_text_evidence_bound")
        if isinstance(key, str) and key:
            text = text.replace(json.dumps(key, ensure_ascii=True)[1:-1], "[credential redacted]")
        review = json.loads(text)
        self._assert_probe(probe)
        if exclusive and not gaps and sum(counts.values()):
            self._approved_upstream.add(run_id)
        self._reviews[task_kind] = copy.deepcopy(review)
        return review

    def snapshot(self):
        return {"reviews": copy.deepcopy(self._reviews),
                "not_reviewed": [kind for kind in TASK_KINDS if kind not in self._reviews],
                "semantic_completion_proven": False, "quality_pass": None,
                "persona_vote_cycle_verified": False}
