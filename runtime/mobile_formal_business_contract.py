"""Android-owned business forms; original source and identity contracts stay pinned."""
from __future__ import annotations

import copy
import json
import re
from dataclasses import replace
from types import FunctionType
from typing import Literal

from pydantic import Field, field_validator, model_validator

from core.beichen_hub.xingshi_graph import formal_analysis as original
from core.beichen_hub.xingshi_graph import formal_task_capabilities as task_tools
from core.beichen_hub.errors import HubRuntimeError, HUB_CAPABILITY_ARGUMENTS_INVALID
from xingshi_contracts import XingshiSourceConflict
from xingshi_projection import timestamp_millis
from mobile_formal_relationship_contract import (
    NEW_PERSON_ALIAS_PATTERN, membership_key, membership_state_for_proposal, normalize_channel_patches, normalize_relationship_patches,
    relationship_subjects, relationship_target_key, staged_new_people, staged_new_people_rows,
    validate_membership_dependencies,
)


BUSINESS_CONTRACT_VERSION = 1
_VERSION_FIELD = "android_business_contract_version"


def _sources(value):
    original._validate_source_refs(value, allow_empty=True)
    return value


class MobileCognitionProposal(original.XingshiCognitionProposal):
    source_refs: list[str] = Field(default_factory=list, max_length=128)

    @field_validator("source_refs")
    @classmethod
    def validate_source_refs(cls, value):
        return _sources(value)


class MobileRelationshipEdge(original.XingshiPersonRelationshipEdgeProposal):
    target_candidate_id: str | None = Field(default=None, pattern=NEW_PERSON_ALIAS_PATTERN)
    source_refs: list[str] = Field(default_factory=list, max_length=128)

    @model_validator(mode="after")
    def validate_selector(self):
        if sum(value is not None for value in (self.target_person_id, self.target_channel_identity, self.target_candidate_id)) != 1:
            raise ValueError("person relationship edge requires exactly one target")
        return self

    @field_validator("source_refs")
    @classmethod
    def validate_source_refs(cls, value):
        return _sources(value)


class MobileRelationshipEdgePatch(original.XingshiPersonRelationshipEdgePatchProposal):
    target_candidate_id: str | None = Field(default=None, pattern=NEW_PERSON_ALIAS_PATTERN)
    source_refs: list[str] | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_shape(self):
        if sum(value is not None for value in (self.target_person_id, self.target_channel_identity, self.target_candidate_id)) != 1:
            raise ValueError("person relationship edge patch requires exactly one target")
        if self.operation == "upsert":
            if self.relation_labels is None or self.source_refs is None:
                raise ValueError("relationship upsert requires labels and sources")
        elif self.relation_labels is not None or self.source_refs is not None:
            raise ValueError("relationship remove accepts only its target")
        return self

    @model_validator(mode="before")
    @classmethod
    def default_upsert_sources(cls, value):
        if isinstance(value, dict) and value.get("operation") == "upsert":
            value = {"source_refs": [], **value}
        return value

    @field_validator("source_refs")
    @classmethod
    def validate_source_refs(cls, value):
        return None if value is None else _sources(value)


class MobileRelationshipProposal(original.XingshiRelationshipProposal):
    channel_identity_index: dict[str, str] | None = Field(default=None, max_length=64)
    source_refs: list[str] = Field(default_factory=list, max_length=128)
    person_relationships: list[MobileRelationshipEdge] | None = Field(default=None, max_length=1024)
    person_relationship_patches: list[MobileRelationshipEdgePatch] | None = Field(default=None, min_length=1, max_length=1024)

    @field_validator("long_term_summary")
    @classmethod
    def validate_long_term_summary(cls, value, info):
        if (value == "" and info.data.get("person_id") is None
                and re.fullmatch(NEW_PERSON_ALIAS_PATTERN, str(info.data.get("candidate_id", "")))
                and info.data.get("channel_identity_index") == {}):
            return value
        return original.XingshiRelationshipProposal.validate_long_term_summary(value)

    @model_validator(mode="after")
    def validate_directed_edges(self):
        patches = self.person_relationship_patches
        legacy = None if patches is None else [item for item in patches if item.target_candidate_id is None]
        original.XingshiRelationshipProposal.validate_directed_edges(self.model_copy(update={"person_relationship_patches": legacy}))
        selectors = [relationship_target_key(item.model_dump(mode="json", exclude_none=True)) for item in patches or []]
        if len(selectors) != len(set(selectors)):
            raise ValueError("person relationship edges are duplicated")
        return self

    @field_validator("source_refs")
    @classmethod
    def validate_source_refs(cls, value):
        return _sources(value)


class MobileOrganizationProposal(original.XingshiOrganizationProposal):
    source_refs: list[str] = Field(default_factory=list, max_length=128)

    @field_validator("source_refs")
    @classmethod
    def validate_source_refs(cls, value):
        return _sources(value)


class MobileMembershipProposal(original.XingshiOrganizationMembershipProposal):
    person_channel_identity: original.XingshiChannelIdentitySelector | None = None
    target_person_id: str | None = None
    target_candidate_id: str | None = Field(default=None, pattern=NEW_PERSON_ALIAS_PATTERN)
    expected_person_revision: int | None = Field(default=None, ge=1)
    source_refs: list[str] = Field(default_factory=list, max_length=128)

    @field_validator("target_person_id")
    @classmethod
    def validate_target_person_id(cls, value):
        return original.XingshiPersonRelationshipEdgeProposal.validate_target_person_id(value)

    @model_validator(mode="after")
    def validate_person_selector(self):
        if sum(value is not None for value in (self.target_person_id, self.person_channel_identity, self.target_candidate_id)) != 1:
            raise ValueError("xingshi.formal.membership_person_selector_invalid")
        if (self.target_person_id is None) != (self.expected_person_revision is None):
            raise ValueError("xingshi.formal.membership_person_version_required")
        return self

    @field_validator("source_refs")
    @classmethod
    def validate_source_refs(cls, value):
        return _sources(value)


class MobileJournalProposal(original.XingshiJournalProposal):
    source_refs: list[str] = Field(default_factory=list, max_length=original.MAX_FORMAL_JOURNAL_SOURCE_REFS)


class MobileKnowledgeProposal(original.XingshiTemporaryKnowledgeProposal):
    knowledge_action: Literal["create", "update", "delete"] = "create"
    expected_revision: int | None = Field(default=None, ge=1)
    content: str | None = Field(default=None, min_length=1, max_length=original.MAX_FORMAL_BUSINESS_CONTENT_CHARACTERS)
    source_refs: list[str] = Field(default_factory=list, max_length=128)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value):
        return None if value is None else original.XingshiTemporaryKnowledgeProposal.validate_content(value)

    @field_validator("source_refs")
    @classmethod
    def validate_source_refs(cls, value):
        return _sources(value)

    @model_validator(mode="after")
    def validate_knowledge_action(self):
        if self.knowledge_action == "create":
            if self.expected_revision is not None or self.content is None:
                raise ValueError("xingshi.formal.knowledge_create_shape_invalid")
        elif self.expected_revision is None:
            raise ValueError("xingshi.formal.knowledge_expected_version_required")
        if self.knowledge_action == "update" and self.content is None:
            raise ValueError("xingshi.formal.knowledge_content_required")
        if self.knowledge_action == "delete" and any(value is not None for value in (
                self.content, self.classification_basis, self.notes, self.tags)):
            raise ValueError("xingshi.formal.knowledge_delete_accepts_selector_only")
        return self


class MobileFormalProposalEnvelope(original.XingshiFormalProposalEnvelope):
    android_business_contract_version: Literal[1] = BUSINESS_CONTRACT_VERSION
    cognitions: list[MobileCognitionProposal] = Field(max_length=10000)
    temporary_knowledge: list[MobileKnowledgeProposal] = Field(default_factory=list, max_length=10000)
    relationships: list[MobileRelationshipProposal] = Field(max_length=10000)
    organizations: list[MobileOrganizationProposal] = Field(default_factory=list, max_length=10000)
    organization_memberships: list[MobileMembershipProposal] = Field(default_factory=list, max_length=10000)
    journals: list[MobileJournalProposal] = Field(max_length=10000)

    @model_validator(mode="after")
    def validate_transaction(self):
        _validate_mobile_transaction(self)
        candidates = {item.candidate_id for item in self.relationships if item.expected_revision is None}
        for item in self.relationships:
            for patch in item.person_relationship_patches or []:
                if patch.target_candidate_id is not None and (
                        patch.target_candidate_id not in candidates or patch.target_candidate_id == item.candidate_id):
                    raise ValueError("xingshi.formal.relationship_candidate_missing")
        for item in self.organization_memberships:
            if item.target_candidate_id is not None and item.target_candidate_id not in candidates:
                raise ValueError("xingshi.formal.relationship_candidate_missing")
        return self


def proposal_model(value):
    if isinstance(value, dict) and _VERSION_FIELD in value:
        if type(value[_VERSION_FIELD]) is not int or value[_VERSION_FIELD] != BUSINESS_CONTRACT_VERSION:
            raise ValueError("xingshi.formal.business_contract_version_unsupported")
        return MobileFormalProposalEnvelope
    return original.XingshiFormalProposalEnvelope


def is_mobile_proposal(value):
    return (isinstance(value, dict) and type(value.get(_VERSION_FIELD)) is int
        and value[_VERSION_FIELD] == BUSINESS_CONTRACT_VERSION)


def _bind(function, **updates):
    bound = FunctionType(function.__code__, {**function.__globals__, **updates}, function.__name__, function.__defaults__)
    bound.__kwdefaults__ = function.__kwdefaults__
    return bound


def _mobile_unique_ids(values, identifier, label):
    if label == "relationship candidate":
        identifier = lambda item: ("person", item.person_id) if item.person_id is not None else ("candidate", item.candidate_id)
    elif label == "organization membership":
        identifier = lambda item: membership_key(item.model_dump(mode="json", exclude_none=True))
    return original._validate_unique_model_ids(values, identifier, label)


_validate_mobile_transaction = _bind(original.XingshiFormalProposalEnvelope.validate_transaction,
    _validate_unique_model_ids=_mobile_unique_ids)


_MODELS = {**task_tools._COLLECTION_MODELS,
    "cognitions": MobileCognitionProposal, "temporary_knowledge": MobileKnowledgeProposal,
    "relationships": MobileRelationshipProposal, "organizations": MobileOrganizationProposal,
    "organization_memberships": MobileMembershipProposal, "journals": MobileJournalProposal}
_normalize_item = _bind(task_tools.XingshiFormalTaskCapabilityProvider._normalize_item, _COLLECTION_MODELS=_MODELS)
_normalize_cognition = _bind(task_tools.XingshiFormalTaskCapabilityProvider._normalize_cognition_operation,
    XingshiCognitionProposal=MobileCognitionProposal)
_build_proposal = _bind(task_tools.XingshiFormalTaskCapabilityProvider._proposal,
    XingshiCognitionProposal=MobileCognitionProposal, XingshiFormalProposalEnvelope=MobileFormalProposalEnvelope,
    _normalize_target_journal_source_refs=lambda envelope, target: envelope)


class _ProposalSelector:
    @staticmethod
    def model_validate(value):
        return proposal_model(value).model_validate(value)


class MobileFormalArtifactStore(original.XingshiFormalArtifactStore):
    _validate_formal_task_state = staticmethod(_bind(
        original.XingshiFormalArtifactStore._validate_formal_task_state,
        XingshiFormalProposalEnvelope=_ProposalSelector))

    @classmethod
    def _read_formal_task_state(cls, path):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("xingshi.formal.task_state_invalid") from None
        return cls._validate_formal_task_state(value)


def bind_mobile_formal_handler(handler):
    """Keep admission and ACK logic original; select only the owned proposal DTO."""
    if handler.__name__ == "_handle_xingshi_formal_poll":
        finished = handler.__globals__["_formal_long_task_finished_proposal"]
        return _bind(handler, _formal_long_task_finished_proposal=_bind(finished,
            XingshiFormalProposalEnvelope=_ProposalSelector))
    if handler.__name__ == "_handle_xingshi_formal_reflection_submit_draft":
        return _bind(handler, XingshiFormalProposalEnvelope=_ProposalSelector)
    return handler


class MobileFormalBusinessMixin:
    @classmethod
    def _item_key(cls, collection, item):
        if collection == "organization_memberships" and (item.get("target_person_id") is not None or item.get("target_candidate_id") is not None):
            return ":".join(membership_key(item))
        return super()._item_key(collection, item)

    @classmethod
    def _validate_membership_dependencies(cls, state, reading_view):
        try:
            return validate_membership_dependencies(cls, state, reading_view)
        except ValueError as error:
            if str(error) != "xingshi.formal.relationship_candidate_missing":
                raise
            raise HubRuntimeError(HUB_CAPABILITY_ARGUMENTS_INVALID,
                "xingshi.formal.relationship_candidate_missing: 人物草案已移除，但仍有边或成员引用它；修正引用或恢复本任务人物草案后再完成。",
                details={"reason": str(error), "field_path": "subject_alias"}) from error

    def _source(self, arguments, context):
        value = super()._source(arguments, context)
        if arguments.get("action") == "table" and arguments.get("collection") == "relationships":
            _, _, _, state = self._bound(context)
            value = {**value, "staged_new_people": staged_new_people_rows(state)}
        return value

    def _stage(self, arguments, context):
        if arguments.get("collection") != "temporary_knowledge" or arguments.get("action") != "upsert":
            result = super()._stage(arguments, context)
            if (arguments.get("collection") == "relationships" and arguments.get("action") == "upsert"
                    and re.fullmatch(NEW_PERSON_ALIAS_PATTERN, str(result.get("item_key", "")))):
                result = {**result, "subject_alias": result["item_key"], "existing_person": False}
            return result
        store, run_id, metadata, state = self._bound(context)
        if "temporary_knowledge" not in task_tools._TASK_COLLECTIONS.get(
                original.XingshiFormalTaskKind(state["binding"]["formal_task_kind"]), ()):
            raise ValueError("xingshi.formal.stage_collection_not_allowed")
        raw = {key: value for key, value in arguments.items() if key not in {"action", "collection"}}
        reading_view = self._reading_workset(store, state)["reading_view"]
        aliases, _ = self._aliases(reading_view)
        item = self._normalize_item("temporary_knowledge", raw, alias_to_ref=aliases,
            state=state, reading_view=reading_view)
        validation = getattr(self._bridge, "validate_formal_knowledge", None)
        if callable(validation):
            try:
                disposition = validation(str(context.run_id), item)
            except XingshiSourceConflict as error:
                code = str(error)
                messages = {
                    "xingshi.formal.knowledge_id_collision_use_update": "该知识ID已有不同内容。精读当前条目后，用update和最新expected_modified_at表达修正；不要换随机ID掩盖冲突。",
                    "xingshi.formal.knowledge_revision_changed": "该知识版本已变化。重新查询当前条目，重新判断后使用最新expected_modified_at，不原样重试。",
                    "xingshi.formal.knowledge_target_missing": "该知识目标已不存在。查询确认真实条目，不猜测旧ID或把删除改成新增。",
                }
                if code not in messages:
                    raise
                raise HubRuntimeError(HUB_CAPABILITY_ARGUMENTS_INVALID, f"{code}: {messages[code]}",
                    details={"reason": code, "dependency_code": code, "collection": "temporary_knowledge",
                        "field_path": "expected_modified_at" if code.endswith("knowledge_revision_changed") else "knowledge_id"}) from error
        elif item["knowledge_action"] != "create":
            raise ValueError("xingshi.formal.task_host_bridge_unavailable")
        else:
            disposition = "created"
        key = self._item_key("temporary_knowledge", item)

        def change(current):
            current["staged"]["temporary_knowledge"][key] = item
            return current

        current = store.mutate_formal_task_state(run_id, metadata, change)
        return {"staged": True, "removed": False, "collection": "temporary_knowledge",
            "item_key": key, "counts": self._staged_counts(current), "knowledge_disposition": disposition}

    def _normalize_item(self, collection, item, *, alias_to_ref, state, reading_view):
        item = copy.deepcopy(item)
        if collection != "events":
            item.setdefault("source_refs", [])
        if collection == "cognitions":
            item.pop("source_refs", None)
            for output in item.get("outputs") or []:
                output.setdefault("source_refs", [])
        if collection == "relationships":
            return self._normalize_relationship_item(item, alias_to_ref, state, reading_view)
        if collection == "organization_memberships":
            subject = relationship_subjects(self, state, reading_view).get(str(item.get("person_subject_alias", "")))
            if subject is not None and not subject.get("channel_identity_index"):
                if any(field in item for field in ("target_person_id", "target_candidate_id", "expected_person_revision", "person_channel_identity")):
                    raise ValueError("xingshi.formal.membership_selector_host_owned")
                item = self._expand_aliases(item, alias_to_ref)
                item.pop("person_subject_alias", None)
                if subject.get("person_id") is not None:
                    item.update(target_person_id=subject["person_id"], expected_person_revision=subject["expected_revision"])
                else:
                    item["target_candidate_id"] = subject["candidate_id"]
                normalized = MobileMembershipProposal.model_validate(item).model_dump(mode="json", exclude_none=True)
                validation_state = {**state, "staged": {**state["staged"], "organization_memberships": {"selected": normalized}}}
                self._validate_membership_dependencies(validation_state, reading_view)
                return normalized
        if collection == "temporary_knowledge":
            operation = item.get("knowledge_action", "create")
            stamp = item.pop("expected_modified_at", None)
            if "expected_revision" in item:
                raise ValueError("xingshi.formal.knowledge_use_modified_at")
            if operation != "create":
                if not item.get("knowledge_id") or stamp is None:
                    raise ValueError("xingshi.formal.knowledge_expected_version_required")
                item["expected_revision"] = timestamp_millis(stamp)
            elif stamp is not None:
                raise ValueError("xingshi.formal.knowledge_create_shape_invalid")
            # Match legacy generated IDs: the new action is not business content.
            item.pop("knowledge_action", None)
            if not item.get("knowledge_id"):
                item["knowledge_id"] = "knowledge_" + self._semantic_digest(item)[:32]
            item["knowledge_action"] = operation
        return _normalize_item(self, collection, item, alias_to_ref=alias_to_ref, state=state, reading_view=reading_view)

    def _normalize_relationship_item(self, item, aliases, state, reading_view):
        subjects = relationship_subjects(self, state, reading_view)
        action = item.pop("person_action", None)
        alias = str(item.get("subject_alias", ""))
        is_new = action is not None
        if is_new:
            if action != "create" or alias or not isinstance(item.get("objective_identity_attributes"), dict):
                raise ValueError("xingshi.formal.relationship_create_shape_invalid")
            digest_fields = {key: value for key, value in item.items() if key not in {"source_refs", "person_relationship_patches", "person_relationships"}}
            alias = "N" + self._semantic_digest({"formal_run_id": state["binding"]["formal_run_id"], "person": digest_fields})[:32]
        unlinked = is_new or re.fullmatch(NEW_PERSON_ALIAS_PATTERN, alias) is not None
        if unlinked and any(field in item for field in ("candidate_id", "person_id", "expected_revision", "channel_identity_index", "channel_identities", "channel_identity_patches")):
            raise ValueError("xingshi.formal.relationship_selector_host_owned")
        current = staged_new_people(state).get(alias)
        if unlinked:
            if not is_new and current is None:
                raise HubRuntimeError(HUB_CAPABILITY_ARGUMENTS_INVALID,
                    "xingshi.formal.relationship_candidate_missing: 仅使用本任务成功暂存返回的新人物别名；已移除草案须重新暂存，不能猜别名。",
                    details={"reason": "xingshi.formal.relationship_candidate_missing", "field_path": "subject_alias"})
            subject = {"candidate_id": alias, "person_id": None, "channel_identity_index": {}, "expected_revision": None}
        else:
            subject = subjects.get(alias)
            if subject is None:
                raise ValueError("xingshi.formal.relationship_subject_unknown")
        item = self._expand_aliases(item, aliases)
        edge_patches = item.pop("person_relationship_patches", None)
        if edge_patches is not None:
            for patch in edge_patches:
                if isinstance(patch, dict) and patch.get("operation") == "upsert":
                    patch.setdefault("source_refs", [])
            edge_patches = normalize_relationship_patches(self, subject, subjects, edge_patches)
        channel_patches = item.pop("channel_identity_patches", None)
        if channel_patches is not None:
            channel_patches = normalize_channel_patches(subject, subjects, channel_patches)
        if unlinked:
            item.pop("subject_alias", None)
            normalized = copy.deepcopy(current) if current is not None else {"candidate_id": alias,
                "objective_identity_attributes": {}, "channel_identity_index": {}, "channel_identities": {},
                "objective_relationships": [], "subjective_relationships": [], "subjective_affinity": 0,
                "knowledge_and_experiences": [], "long_term_summary": "",
                "occurred_week": task_tools._daily_period_iso_week(state["binding"]["formal_period_key"])}
            if "person_relationships" in item:
                normalized.pop("person_relationship_patches", None)
            if edge_patches is not None:
                normalized.pop("person_relationships", None)
            normalized.update(item)
        else:
            normalized = _normalize_item(self, "relationships", item, alias_to_ref={ref: ref for ref in aliases.values()},
                state=state, reading_view=reading_view)
        if edge_patches is not None:
            normalized["person_relationship_patches"] = edge_patches
        if channel_patches is not None:
            normalized["channel_identity_patches"] = channel_patches
        normalized = MobileRelationshipProposal.model_validate(normalized).model_dump(mode="json", exclude_none=True)
        return copy.deepcopy(current) if is_new and current is not None else normalized

    def _normalize_cognition_operation(self, item, state):
        return _normalize_cognition(self, item, state)

    def _proposal(self, state, store):
        if state["staged"]["organization_memberships"]:
            reading_view = self._reading_workset(store, state)["reading_view"]
            state = membership_state_for_proposal(self, state, reading_view)
        return _build_proposal(self, state, store)

    def _cognition_workspace(self, arguments, context):
        if arguments.get("action") != "upsert":
            return super()._cognition_workspace(arguments, context)
        store, run_id, metadata, state = self._bound(context)
        if state["binding"]["formal_task_kind"] != original.XingshiFormalTaskKind.DAILY_COGNITION_AND_TEMPORARY_KNOWLEDGE.value:
            raise ValueError("xingshi.formal.cognition_workspace_not_allowed")
        required = {"action", "candidate_statement", "synonym_terms", "near_synonym_terms", "antonym_or_reverse_terms", "tags"}
        if not required <= set(arguments) or set(arguments) - required - {"candidate_alias", "source_refs"}:
            raise ValueError("xingshi.formal.cognition_workspace_arguments_invalid")
        candidates = state.get("cognition_candidates") or {}
        requested = arguments.get("candidate_alias")
        if requested is not None and requested not in candidates:
            raise ValueError("xingshi.formal.cognition_candidate_unknown")
        statement = arguments["candidate_statement"]
        if not isinstance(statement, str) or not statement.strip() or len(statement.strip().encode("utf-8")) > 32768:
            raise ValueError("xingshi.formal.cognition_candidate_invalid")
        semantic = {"candidate_statement": statement.strip(), **{
            field: self._normalize_search_terms(arguments[field]) for field in (
                "synonym_terms", "near_synonym_terms", "antonym_or_reverse_terms", "tags")}}
        reading_view = self._reading_workset(store, state)["reading_view"]
        aliases, _ = self._aliases(reading_view)
        refs = _sources(arguments.get("source_refs", []))
        expanded = self._expand_aliases({"source_refs": refs}, aliases)
        request = {"schema_version": 1, "formal_run_id": state["binding"]["formal_run_id"],
            "formal_step_id": state["binding"]["formal_step_id"],
            "source_manifest_sha256": state["binding"]["formal_source_manifest_sha256"],
            **semantic, "source_refs": expanded["source_refs"]}
        for alias in ([requested] if requested is not None else sorted(candidates)):
            stored = candidates[alias]
            if stored.get("request") == request and isinstance(stored.get("result"), dict):
                return self._visible_cognition_candidate(alias, stored, reading_view)
        if self._bridge is None:
            raise ValueError("xingshi.formal.task_host_bridge_unavailable")
        prepared = self._normalize_cognition_prepare_result(dict(self._bridge.request(
            str(context.run_id), task_tools._COGNITION_PREPARE_OPERATION, request)), request)
        chosen = []

        def persist(current):
            rows = current.setdefault("cognition_candidates", {})
            alias = requested
            if alias is None:
                alias = next(f"C{index:06d}" for index in range(1, 1000000) if f"C{index:06d}" not in rows)
            rows[alias] = {"request": request, "result": prepared}
            chosen.append(alias)
            return current

        current = store.mutate_formal_task_state(run_id, metadata, persist)
        alias = chosen[0]
        return self._visible_cognition_candidate(alias, current["cognition_candidates"][alias], reading_view)


def _optional_sources(schema):
    if isinstance(schema, dict):
        properties = schema.get("properties", {})
        if "source_refs" in properties:
            properties["source_refs"].pop("minItems", None)
            properties["source_refs"]["description"] = "Optional exact supporting aliases; omit or pass [] when not needed. Do not invent or search only to fill references."
            if "required" in schema:
                schema["required"] = [field for field in schema["required"] if field != "source_refs"]
        for value in schema.values():
            _optional_sources(value)
    elif isinstance(schema, list):
        for value in schema:
            _optional_sources(value)


def _adapt_stage_schema(schema):
    def aliases(value):
        if isinstance(value, dict):
            for field, definition in value.get("properties", {}).items():
                if field in {"subject_alias", "target_subject_alias", "person_subject_alias"}:
                    definition["pattern"] = r"^(?:P[0-9]{6}|N[0-9a-f]{32})$"
                    definition["description"] = "Use only a frozen P selector or the N alias returned by successful new-person staging in this task."
            for nested in value.values():
                aliases(nested)
        elif isinstance(value, list):
            for nested in value:
                aliases(nested)
    aliases(schema)
    forms = []
    for form in schema["oneOf"]:
        collection = form.get("properties", {}).get("collection", {}).get("const")
        if collection != "events":
            _optional_sources(form)
        if collection == "relationships":
            create = copy.deepcopy(form)
            create["title"] = "stage a new person without a channel account"
            for field in ("subject_alias", "channel_identity_patches", "clear_temporary_notes"):
                create["properties"].pop(field, None)
            create["properties"]["person_action"] = {"const": "create",
                "description": "Stage a genuinely new person mentioned in the supplied content. The host returns a task-local N alias; no PID or account is required or accepted."}
            create["required"] = ["action", "collection", "person_action", "objective_identity_attributes"]
            forms.extend((form, create))
            continue
        if collection != "temporary_knowledge":
            forms.append(form)
            continue
        for operation in ("create", "update", "delete"):
            branch = copy.deepcopy(form)
            branch["title"] = operation + " temporary knowledge"
            branch["properties"]["knowledge_action"] = {"const": operation}
            required = ["action", "collection"]
            if operation != "delete":
                required.append("content")
            if operation != "create":
                required.extend(("knowledge_action", "knowledge_id", "expected_modified_at"))
                branch["properties"]["expected_modified_at"] = {"type": "string", "minLength": 1,
                    "description": "Copy the exact modified_at from this knowledge record's current query/get result."}
            if operation == "delete":
                branch["properties"] = {field: value for field, value in branch["properties"].items()
                    if field in {*required, "source_refs"}}
            branch["required"] = required
            forms.append(branch)
    schema["oneOf"] = forms
    return schema


def adapt_formal_table_result(value, *, task_kind=None):
    if not isinstance(value, dict) or "form" not in value or "collection" not in value:
        return value
    value = copy.deepcopy(value)
    collection = value["collection"]
    forms = _adapt_stage_schema(copy.deepcopy(task_tools._stage_input_schema()))["oneOf"]
    selected = []
    for form in forms:
        if form.get("properties", {}).get("collection", {}).get("const") != collection:
            continue
        form["properties"].pop("action", None)
        form["properties"].pop("collection", None)
        form["required"] = [key for key in form["required"] if key not in {"action", "collection"}]
        selected.append(form)
    value["form"] = selected[0] if len(selected) == 1 else {"oneOf": selected}
    if collection == "journals" and task_kind in {"weekly_journal", "yearly_journal"}:
        for form in selected:
            for field in ("last_month_plan_review", "new_month_plan"):
                form["properties"].pop(field, None)
                value["field_help"].pop(field, None)
    if collection != "events":
        for field in value["field_help"]:
            if field == "source_refs" or field.endswith(".source_refs"):
                value["field_help"][field] = "optional: exact supporting aliases, or omit/pass []"
    if collection == "temporary_knowledge":
        value["field_help"].update(knowledge_action="create (default), update or delete; does not write until finalization",
            content="required for create/update; omit for delete",
            expected_modified_at="required for update/delete: exact current query/get modified_at",
            knowledge_id="required for update/delete; create may omit; identical creates are idempotent, collisions require update",
            classification_basis="optional: nonpersonal knowledge, its scope and uncertainty; different supported viewpoints may coexist")
    if collection == "relationships":
        value["field_help"].update(
            subject_alias="frozen P selector, or a successful staged N alias when revising that same new-person draft",
            person_action="create only for a genuinely new person from the supplied content; omit subject_alias, PID and account fields; successful staging returns subject_alias",
            new_subject_core_fields="new no-account person: objective_identity_attributes required, unknown values stay {}; other known semantic fields optional; no invented identity or account",
            staged_new_people="task-local successful drafts, not persisted people; reuse their N alias for corrections, directed edges and organization memberships")
    if collection == "organization_memberships":
        value["field_help"]["person_subject_alias"] = "frozen P selector or successful staged N alias in this task; no channel account is required; stage a new person's relationship draft first"
    return value


def adapt_formal_business_registrations(registrations):
    adapted = []
    for registration in registrations:
        definition = registration.definition
        if definition.llm_name not in {"xingshi_formal_stage", "xingshi_formal_cognition"}:
            adapted.append(registration)
            continue
        schema = copy.deepcopy(definition.input_schema)
        if definition.llm_name == "xingshi_formal_cognition":
            _optional_sources(schema)
            schema["description"] = ("Only list/read/remove/upsert. New candidates need candidate_statement and four independent nonempty search groups; "
                "omit candidate_alias when creating. source_refs is optional. old_refs must come from this task's successful candidate results.")
        else:
            schema = _adapt_stage_schema(schema)
        description = ("管理本任务认知候选，仅支持list/read/remove/upsert。upsert提供candidate_statement与同义、近义、反向、标签四组独立非空检索线索，"
            "新候选不传candidate_alias，由成功结果分配。工具自动返回相关旧认知完整正文，供自主比较、修订、合并、拆分或维持原状；"
            "不直接写认知表。old_refs仅取本任务成功候选结果，不能用普通查询、快速映射或记忆中的ID替代。"
            "source_refs可省略或[]，有引用时用真实来源别名，不为补引用而回查。查询过宽时改写或缩窄检索线索。")
        if definition.llm_name == "xingshi_formal_stage":
            description = ("按真实schema暂存、替换或移除本任务业务草案，action/collection与业务字段放同一层，数组直接用JSON数组。"
                "事件保留少量关键精确source_refs；其他成果source_refs可省略或[]，提供时用真实来源别名，不编造引用。"
                "认知old_refs须来自本任务成功候选。已有/来源账号人物用宿主P别名；正文提及的新无账号人物用person_action=create、已知objective_identity_attributes（未知可{}）及可选认识字段，不填subject_alias/PID/账号。"
                "成功暂存返回本任务N别名，修改同一草案或作为边/成员目标时复用该别名；不反复create或猜别名。新人物仅最终同事务分配PID，不授予权限；保留原身份、账号与版本边界。"
                "临时知识knowledge_action默认create；update/delete必填knowledge_id与现有query/get返回的精确expected_modified_at。"
                "同内容重复create幂等，ID内容碰撞须明确update，不能换随机ID掩盖。remove只删草案，不删已保存记录。"
                "全部正式变更在最终同一事务提交，暂存不等于已落库。")
        adapted.append(replace(registration, definition=definition.model_copy(update={
            "input_schema": schema, "description": description})))
    return tuple(adapted)
