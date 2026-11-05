from __future__ import annotations

import hashlib
import json
import copy
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from ..capabilities.provider import CapabilityRegistration, ToolExecutionContext
from ..contracts import CapabilityDefinition, CapabilitySideEffect, ControlMode
from ..errors import HUB_CAPABILITY_ARGUMENTS_INVALID, HubRuntimeError
from .formal_analysis import (
    MAX_FORMAL_BUSINESS_CONTENT_CHARACTERS,
    MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES,
    XingshiCognitionOldRef,
    XingshiCognitionOperation,
    XingshiCognitionPayload,
    XingshiCognitionProposal,
    XingshiCognitionRevisionProposal,
    XingshiRelatedCognitionSnapshot,
    XingshiEventProposal,
    XingshiFormalProposalEnvelope,
    XingshiFormalTaskKind,
    XingshiJournalProposal,
    XingshiOrganizationMembershipProposal,
    XingshiOrganizationProposal,
    XingshiRelationshipProposal,
    XingshiTemporaryKnowledgeProposal,
    XingshiTargetJournalBinding,
    _daily_period_iso_week,
    _expected_journal_binding,
    _normalize_target_journal_source_refs,
    _model_visible_formal_reading_view,
    _sha256_json,
    _source_ref_alias_maps,
)

_COGNITION_PREPARE_OPERATION = "xingshi.formal.task_bound.cognition.prepare"
_COGNITION_CHANNELS = (
    "tag",
    "synonym",
    "near_synonym",
    "antonym_or_reverse",
)

_REFLECTION_DISPOSITIONS = (
    "no_change",
    "update_reference",
    "replace_persona_prompt",
    "replace_work_mode_prompt",
)
_REFLECTION_ELIGIBILITIES = (
    "empty",
    "not_mature",
    "already_reviewed",
    "evidence_unavailable",
    "due",
)
_REFLECTION_CONTEXT_KEYS = (
    "reflection_context",
    "reflection_task_context",
    "reflection",
)
_REFLECTION_TECHNICAL_KEYS = frozenset(
    {
        "preview_receipt_sha256",
        "evidence_coverage_sha256",
        "coverage_sha256",
        "source_fingerprint_sha256",
        "content_sha256",
        "target_receipt_sha256",
        "input_sha256",
        "daily_source_manifest_sha256",
        "daily_commit_receipt_sha256",
        "formal_run_id",
        "formal_step_id",
        "execution_id",
        "target_revision",
        "revision",
        "run_id",
        "step_id",
    }
)


class _FormalHostBridge(Protocol):
    def request(
        self,
        run_id: str,
        operation: str,
        payload: dict[str, object],
    ) -> dict[str, object]: ...


_COLLECTION_MODELS = {
    "events": XingshiEventProposal,
    "cognitions": XingshiCognitionProposal,
    "relationships": XingshiRelationshipProposal,
    "temporary_knowledge": XingshiTemporaryKnowledgeProposal,
    "organizations": XingshiOrganizationProposal,
    "organization_memberships": XingshiOrganizationMembershipProposal,
    "journals": XingshiJournalProposal,
}

_TASK_COLLECTIONS = {
    XingshiFormalTaskKind.DAILY_EVENT: frozenset({"events"}),
    XingshiFormalTaskKind.DAILY_COGNITION_AND_TEMPORARY_KNOWLEDGE: frozenset(
        {"cognitions", "temporary_knowledge"}
    ),
    XingshiFormalTaskKind.DAILY_RELATIONSHIP_AND_ORGANIZATION: frozenset(
        {"relationships", "organizations", "organization_memberships"}
    ),
    XingshiFormalTaskKind.WEEKLY_JOURNAL: frozenset({"journals"}),
    XingshiFormalTaskKind.MONTHLY_JOURNAL: frozenset({"journals"}),
    XingshiFormalTaskKind.YEARLY_JOURNAL: frozenset({"journals"}),
}

_FORM_FIELD_HELP = {
    "events": {
        "summary": "required: the smallest meaningful event statement",
        "source_refs": "required: frozen source aliases supporting this row",
        "notes": "optional: useful context or interpretation",
        "score": "optional: importance score; omit it when there is no supported value",
        "existing_event_id": "optional: stable selector for an existing row",
    },
    "cognitions": {
        "operation": (
            "required: create/replace/merge/split/retag/reweight/retire/no_change; "
            "no_change is a decision about an old cognition returned by this task's "
            "candidate search and requires its old_ref, not a task-level empty result"
        ),
        "old_refs": (
            "required: stable existing cognition selectors returned by a successful "
            "xingshi_formal_cognition candidate result in this task; never use a direct "
            "query, fast map, or remembered ID here"
        ),
        "outputs": (
            "required: create accepts exactly one output; submit multiple new "
            "cognitions as separate create operations; other output counts follow "
            "the selected operation"
        ),
        "judgment": "required: concise autonomous decision",
        "reasoning": "optional: supporting comparison or boundary notes",
        "outputs[].content": "required for each output",
        "outputs[].source_refs": "required for each output: frozen source aliases",
        "outputs[].other_fields": "optional: retrieval and interpretation attributes",
    },
    "temporary_knowledge": {
        "content": "required: knowledge worth retaining temporarily",
        "source_refs": "required: frozen source aliases",
        "classification_basis": "optional: why this remains temporary rather than self cognition",
        "notes": "optional: nonempty supporting context",
        "tags": "optional: one or more concise retrieval tags",
    },
    "relationships": {
        "subject_alias": (
            "required: host-provided writable subject selector after checking the real person; "
            "never a QQ number, channel account ID, or invented PID. If existing_person=false, "
            "create the complete relationship row before referring to this new person"
        ),
        "source_refs": "required: frozen source aliases supporting the changed row",
        "new_subject_core_fields": (
            "required when creating a person: objective_identity_attributes, "
            "objective_relationships, subjective_relationships, subjective_affinity, "
            "knowledge_and_experiences, and long_term_summary; later updates may omit "
            "unchanged fields. The host adds the confirmed channel identity selected "
            "by subject_alias"
        ),
        "person_relationship_patches": (
            "optional: upsert/remove only the directed edges that changed; "
            "use host-provided target selectors for real people, never channel account IDs; "
            "inside each patch, relation_labels and source_refs are direct JSON "
            "arrays, never objects such as {item: [...]}"
        ),
        "person_relationship_patches[].relation_labels": (
            "required for an upsert patch: direct JSON string array"
        ),
        "person_relationship_patches[].source_refs": (
            "required for an upsert patch: direct JSON source-alias array"
        ),
        "person_relationships": "optional: only [] is accepted to explicitly clear every outgoing edge",
        "channel_identity_patches": "optional on an existing person: attach or remove only a frozen channel alias",
        "temporary_notes": "optional: short-lived person notes",
        "clear_temporary_notes": (
            "optional update-only true flag: remove expired temporary notes; "
            "do not send it with temporary_notes"
        ),
    },
    "organizations": {
        "organization_kind": "required: organization type",
        "title": "required: stable organization name",
        "source_refs": "required: frozen source aliases",
        "other_fields": "optional: interpretation and notes",
    },
    "organization_memberships": {
        "operation": "required: upsert a supported membership or remove a former one",
        "organization_id": "required: selected organization",
        "person_subject_alias": (
            "required: host-provided person selector; when its relationship row says "
            "existing_person=false, stage that person's complete relationship row first; "
            "never substitute QQ numbers or channel account IDs for real people"
        ),
        "relation_label": "required only for upsert: explicitly supported membership relation",
        "source_refs": "required: frozen source aliases",
        "notes": "optional: supporting context",
    },
    "journals": {
        "title": "required: journal title",
        "content": "required: journal body",
        "source_refs": (
            "required field: always include it; when the final journal uses content from "
            "a newly supplied page/read record, include that record's short alias; pass [] "
            "only when the final journal uses no newly supplied record; never guess or reuse "
            "historical aliases from the target snapshot/table"
        ),
        "last_month_plan_review": "optional monthly field",
        "new_month_plan": "optional monthly field",
    },
}


def _source_refs_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string", "minLength": 1, "maxLength": 1024},
        "uniqueItems": True,
        "maxItems": 128,
    }


def _required_source_refs_schema() -> dict[str, Any]:
    return {**_source_refs_schema(), "minItems": 1}


def _search_terms_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string", "minLength": 1, "maxLength": 512},
        "minItems": 1,
        "uniqueItems": True,
        "maxItems": 64,
    }


def _reflection_form_schema() -> dict[str, Any]:
    """Expose only the semantic reflection form; bindings stay host-owned."""
    return {
        "action": {
            "type": "string",
            "enum": ["overview", "read", "submit", "remove"],
        },
        "page": {"type": "integer", "minimum": 0},
        "disposition": {
            "type": "string",
            "enum": list(_REFLECTION_DISPOSITIONS),
        },
        "score": {"type": "integer", "minimum": 1, "maximum": 10},
        "rationale": {"type": "string", "minLength": 1, "maxLength": 16384},
        "thought": {"type": "string", "maxLength": 16384},
        "reference_content": {"type": "string", "minLength": 1, "maxLength": 16384},
        "reference_reason": {"type": "string", "maxLength": 4096},
        "work_mode_id": {"type": "integer", "minimum": 1, "maximum": 65535},
        "replacement_utf8": {
            "type": "string",
            "minLength": 1,
            "maxLength": 262144,
        },
    }


def _row_schema(
    title: str,
    properties: dict[str, Any],
    required: tuple[str, ...],
) -> dict[str, Any]:
    return {
        "title": title,
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def _stage_item_schema() -> dict[str, Any]:
    text = {"type": "string", "minLength": 1, "maxLength": 262144}
    content = {**text, "maxLength": MAX_FORMAL_BUSINESS_CONTENT_CHARACTERS}
    short_text = {"type": "string", "minLength": 1, "maxLength": 8192}
    tags = {
        "type": "array",
        "items": {"type": "string", "minLength": 1, "maxLength": 160},
        "minItems": 1,
        "maxItems": 32,
        "uniqueItems": True,
    }
    cognition_row = _row_schema(
        "cognition output row",
        {
            "cognition_id": {"type": "string", "maxLength": 160},
            "content": content,
            "notes": text,
            "score": {"type": "integer", "minimum": 1, "maximum": 100},
            "tags": tags,
            "short_summary": short_text,
            "domain": {"type": "string", "maxLength": 512},
            "action_hint": short_text,
            "classification_basis": short_text,
            "source_refs": _required_source_refs_schema(),
        },
        (
            "content",
            "source_refs",
        ),
    )
    cognition_operation = _row_schema(
        "cognition operation form",
        {
            "operation": {
                "type": "string",
                "enum": [
                    "create",
                    "replace",
                    "merge",
                    "split",
                    "retag",
                    "reweight",
                    "retire",
                    "no_change",
                ],
            },
            "old_refs": {
                "type": "array",
                "description": (
                    "仅使用本任务成功的 xingshi_formal_cognition 候选结果返回的完整认知行；直接查询、快速映射或记忆中的认知 ID 不能作为 old_ref。"
                ),
                "items": _row_schema(
                    "existing cognition selector",
                    {
                        "cognition_id": {"type": "string", "maxLength": 160},
                    },
                    ("cognition_id",),
                ),
                "maxItems": 10000,
            },
            "outputs": {"type": "array", "items": cognition_row, "maxItems": 128},
            "judgment": short_text,
            "reasoning": text,
        },
        ("operation", "old_refs", "outputs", "judgment"),
    )
    channel_selector = _row_schema(
        "channel selector",
        {
            "key": {"type": "string", "maxLength": 160},
            "value": {"type": "string", "maxLength": 2048},
        },
        ("key", "value"),
    )
    relation_labels = {
        "type": "array",
        "items": {"type": "string", "minLength": 1, "maxLength": 2048},
        "minItems": 1,
        "maxItems": 32,
        "uniqueItems": True,
    }

    def relationship_target_forms(
        title: str,
        properties: dict[str, Any],
        required: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        selectors = (
            (
                "target_subject_alias",
                {"type": "string", "pattern": "^P[0-9]{6}$"},
            ),
            (
                "target_person_id",
                {"type": "string", "minLength": 1, "maxLength": 160},
            ),
            ("target_channel_identity", channel_selector),
        )
        return [
            _row_schema(
                title,
                {selector: schema, **properties},
                (selector, *required),
            )
            for selector, schema in selectors
        ]

    relationship_patch = {
        "oneOf": [
            *relationship_target_forms(
                "upsert directed relation A --[R]--> B",
                {
                    "operation": {"const": "upsert"},
                    "relation_labels": relation_labels,
                    "source_refs": _required_source_refs_schema(),
                },
                ("operation", "relation_labels", "source_refs"),
            ),
            *relationship_target_forms(
                "remove directed relation A --[R]--> B",
                {"operation": {"const": "remove"}},
                ("operation",),
            ),
        ]
    }
    channel_identity_patch = _row_schema(
        "change one confirmed channel identity",
        {
            "operation": {"type": "string", "enum": ["upsert", "remove"]},
            "channel_alias": {"type": "string", "pattern": "^C[0-9]{6}$"},
        },
        ("operation", "channel_alias"),
    )
    return {
        "oneOf": [
            _row_schema(
                "event row",
                {
                    "existing_event_id": {"type": "string", "maxLength": 160},
                    "summary": short_text,
                    "notes": text,
                    "score": {"type": "integer", "minimum": 1, "maximum": 100},
                    "source_refs": _required_source_refs_schema(),
                },
                ("summary", "source_refs"),
            ),
            cognition_operation,
            _row_schema(
                "temporary knowledge row",
                {
                    "knowledge_id": {"type": "string", "maxLength": 160},
                    "content": content,
                    "classification_basis": short_text,
                    "notes": text,
                    "tags": tags,
                    "source_refs": _required_source_refs_schema(),
                },
                ("content", "source_refs"),
            ),
            {
                **_row_schema(
                    "relationship row",
                    {
                        "subject_alias": {"type": "string", "pattern": "^P[0-9]{6}$"},
                        "objective_identity_attributes": {
                            "type": "object",
                            "description": "姓名、性别、身份证、住址等客观身份，不包含QQ号或微信号；渠道账号使用宿主冻结的渠道身份选择器。",
                        },
                        "objective_relationships": {
                            "type": "array",
                            "items": short_text,
                        },
                        "subjective_relationships": {
                            "type": "array",
                            "items": short_text,
                        },
                        "subjective_affinity": {
                            "type": "integer",
                            "minimum": -100,
                            "maximum": 200,
                        },
                        "knowledge_and_experiences": {
                            "type": "array",
                            "items": short_text,
                        },
                        "long_term_summary": {"type": "string", "maxLength": 1024},
                        "temporary_notes": {**text, "minLength": 1},
                        "clear_temporary_notes": {"const": True},
                        "person_relationships": {
                            "type": "array",
                            "maxItems": 0,
                        },
                        "person_relationship_patches": {
                            "type": "array",
                            "items": relationship_patch,
                            "minItems": 1,
                            "maxItems": 1024,
                        },
                        "channel_identity_patches": {
                            "type": "array",
                            "items": channel_identity_patch,
                            "minItems": 1,
                            "maxItems": 64,
                        },
                        "source_refs": _required_source_refs_schema(),
                    },
                    ("subject_alias", "source_refs"),
                ),
                "not": {
                    "required": [
                        "person_relationships",
                        "person_relationship_patches",
                    ]
                },
            },
            _row_schema(
                "organization row",
                {
                    "organization_id": {"type": "string", "maxLength": 160},
                    "organization_kind": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 160,
                    },
                    "title": {"type": "string", "maxLength": 2048},
                    "perception": text,
                    "member_notes": text,
                    "acquaintance_notes": text,
                    "memo": text,
                    "tags": tags,
                    "source_refs": _required_source_refs_schema(),
                },
                ("organization_kind", "title", "source_refs"),
            ),
            {
                "oneOf": [
                    _row_schema(
                        "upsert organization membership",
                        {
                            "operation": {"const": "upsert"},
                            "organization_id": {"type": "string", "maxLength": 160},
                            "person_subject_alias": {"type": "string", "pattern": "^P[0-9]{6}$"},
                            "relation_label": {"type": "string", "minLength": 1, "maxLength": 2048},
                            "notes": text,
                            "source_refs": _required_source_refs_schema(),
                        },
                        ("operation", "organization_id", "person_subject_alias", "relation_label", "source_refs"),
                    ),
                    _row_schema(
                        "remove organization membership",
                        {
                            "operation": {"const": "remove"},
                            "organization_id": {"type": "string", "maxLength": 160},
                            "person_subject_alias": {"type": "string", "pattern": "^P[0-9]{6}$"},
                            "source_refs": _required_source_refs_schema(),
                        },
                        ("operation", "organization_id", "person_subject_alias", "source_refs"),
                    ),
                ]
            },
            _row_schema(
                "journal row",
                {
                    "title": {"type": "string", "maxLength": 2048},
                    "content": content,
                    "last_month_plan_review": text,
                    "new_month_plan": text,
                    "source_refs": _source_refs_schema(),
                },
                ("title", "content", "source_refs"),
            ),
        ]
    }


def _action_form(
    title: str,
    action: str,
    properties: dict[str, Any] | None = None,
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    return _row_schema(
        title,
        {"action": {"const": action}, **(properties or {})},
        ("action", *required),
    )


def _source_input_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "oneOf": [
            _action_form("source overview", "overview"),
            _action_form(
                "read current table form",
                "table",
                {
                    "collection": {
                        "type": "string",
                        "enum": list(_COLLECTION_MODELS),
                    },
                    "offset": {"type": "integer", "minimum": 0, "maximum": 10000},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                ("collection",),
            ),
            _action_form(
                "read frozen source page",
                "page",
                {"page": {"type": "integer", "minimum": 0}},
                ("page",),
            ),
            _action_form(
                "reread one frozen source",
                "read",
                {
                    "source_alias": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 1024,
                    },
                    "page": {"type": "integer", "minimum": 0},
                },
                ("source_alias",),
            ),
        ],
    }


def _cognition_input_schema() -> dict[str, Any]:
    candidate_alias = {
        "type": "string",
        "pattern": "^C[0-9]{6}$",
        "description": (
            "仅复用本工具在当前正式任务返回的别名。新建候选省略 candidate_alias，由宿主分配；不得编造 C000001。"
        ),
    }
    return {
        "type": "object",
        "description": (
            "仅支持 list/read/remove/upsert，无 overview 或独立 describe 工具。仅有必要认知候选时才 upsert；新候选需 candidate_statement、四组非空搜索词和冻结来源别名，并省略 candidate_alias。暂存 old_refs 只能选本任务成功候选结果返回的认知。"
        ),
        "oneOf": [
            _action_form(
                "list task-local cognition candidates (not overview)", "list"
            ),
            _action_form(
                "read one task-local cognition candidate returned earlier",
                "read",
                {"candidate_alias": candidate_alias},
                ("candidate_alias",),
            ),
            _action_form(
                "remove one task-local cognition candidate returned earlier",
                "remove",
                {"candidate_alias": candidate_alias},
                ("candidate_alias",),
            ),
            _action_form(
                "create a new cognition candidate or refresh a returned candidate",
                "upsert",
                {
                    "candidate_alias": candidate_alias,
                    "candidate_statement": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 32768,
                        "description": (
                            "稳定候选陈述，upsert 时必填。"
                        ),
                    },
                    "synonym_terms": {
                        **_search_terms_schema(),
                        "description": (
                            "必填的非空直接同义搜索词。"
                        ),
                    },
                    "near_synonym_terms": {
                        **_search_terms_schema(),
                        "description": (
                            "必填的非空邻近或相关搜索词，独立于直接同义词。"
                        ),
                    },
                    "antonym_or_reverse_terms": {
                        **_search_terms_schema(),
                        "description": (
                            "必填的非空反例、逆向或对立搜索词。"
                        ),
                    },
                    "tags": {
                        **_search_terms_schema(),
                        "description": (
                            "必填的非空宽泛主题、领域或方法线索，不只复述候选句。"
                        ),
                    },
                    "source_refs": {
                        **_required_source_refs_schema(),
                        "description": (
                            "支持此候选的冻结来源别名，必填。"
                        ),
                    },
                },
                (
                    "candidate_statement",
                    "synonym_terms",
                    "near_synonym_terms",
                    "antonym_or_reverse_terms",
                    "tags",
                    "source_refs",
                ),
            ),
        ],
    }


def _flat_stage_upsert_forms(
    collection: str,
    form: dict[str, Any],
) -> list[dict[str, Any]]:
    variants = form.get("oneOf")
    if variants is None:
        variants = [form]
    if not isinstance(variants, list) or not variants:
        raise ValueError("xingshi.formal.stage_schema_invalid")

    flattened: list[dict[str, Any]] = []
    for variant in variants:
        if not isinstance(variant, dict):
            raise ValueError("xingshi.formal.stage_schema_invalid")
        properties = variant.get("properties")
        required = variant.get("required")
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise ValueError("xingshi.formal.stage_schema_invalid")
        if {"action", "collection"}.intersection(properties):
            raise ValueError("xingshi.formal.stage_schema_invalid")
        flattened.append(
            {
                **variant,
                "title": f"upsert {collection}: {variant.get('title', 'row')}",
                "properties": {
                    "action": {"const": "upsert"},
                    "collection": {"const": collection},
                    **properties,
                },
                "required": ["action", "collection", *required],
            }
        )
    return flattened


def _stage_input_schema() -> dict[str, Any]:
    forms = _stage_item_schema()["oneOf"]
    collections = (
        "events",
        "cognitions",
        "temporary_knowledge",
        "relationships",
        "organizations",
        "organization_memberships",
        "journals",
    )
    if len(forms) != len(collections):
        raise ValueError("xingshi.formal.stage_schema_invalid")
    upsert_forms = [
        upsert_form
        for collection, form in zip(collections, forms, strict=True)
        for upsert_form in _flat_stage_upsert_forms(collection, form)
    ]
    return {
        "type": "object",
        "oneOf": [
            *upsert_forms,
            _action_form(
                "remove one staged item",
                "remove",
                {
                    "collection": {
                        "type": "string",
                        "enum": list(collections),
                    },
                    "item_key": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                ("collection", "item_key"),
            ),
        ],
    }


def _reflection_input_schema() -> dict[str, Any]:
    form = _reflection_form_schema()
    submit_fields = {
        key: value for key, value in form.items() if key not in {"action", "page"}
    }
    return {
        "type": "object",
        "oneOf": [
            _action_form("reflection overview", "overview"),
            _action_form(
                "read reflection context or one evidence page",
                "read",
                {"page": form["page"]},
            ),
            _action_form("remove reflection draft", "remove"),
            _action_form(
                "submit reflection draft",
                "submit",
                submit_fields,
                ("disposition", "rationale"),
            ),
        ],
    }


class _FormalArtifactStore(Protocol):
    def ensure_formal_task_state(
        self, beichen_run_id: str, source_metadata: dict[str, Any]
    ) -> dict[str, Any]: ...

    def load_reading_view(self, view_sha256: str) -> dict[str, Any]: ...

    def mutate_formal_task_state(
        self,
        beichen_run_id: str,
        source_metadata: dict[str, Any],
        mutate: Any,
    ) -> dict[str, Any]: ...

    def finish_formal_task_state(
        self,
        beichen_run_id: str,
        source_metadata: dict[str, Any],
        mutate: Any,
    ) -> dict[str, Any]: ...


class _Handler:
    def __init__(
        self, callback: Callable[[dict[str, Any], ToolExecutionContext], Any]
    ) -> None:
        self._callback = callback

    def execute(self, arguments: dict[str, Any], context: ToolExecutionContext) -> Any:
        return self._callback(arguments, context)


class XingshiFormalTaskCapabilityProvider:
    """Task-local tools for one autonomous formal cognition Run."""

    provider_id = "xingshi.formal_task"
    _READING_WORKSET_CACHE_LIMIT = 8

    def __init__(
        self,
        artifact_store_provider: Callable[[], _FormalArtifactStore | None],
        bridge: _FormalHostBridge | None = None,
    ) -> None:
        self._artifact_store_provider = artifact_store_provider
        self._bridge = bridge
        self._reading_worksets: OrderedDict[
            tuple[_FormalArtifactStore, str], dict[str, Any]
        ] = OrderedDict()

    def load(self) -> tuple[CapabilityRegistration, ...]:
        return (
            self._cap(
                "beichen.xingshi.formal_task.source",
                "xingshi_formal_source",
                (
                    "读取本次正式任务冻结的来源：overview 列来源部分，page 读有序批次，read 按短别名读有界片段页，table 返回允许集合的可填表单和冻结业务行。多页来源沿 read.next_page 读到 null。fragment_index/count 是展示顺序，source_fragment_index/count 保留原始冻结顺序；content_serialized_json=true 表示有序文本是序列化 JSON。周期任务用 action=table、collection=journals 读同周期目标基线；该行不是本次增量，也不列上游周/月记或当前具体记忆，仍须读冻结来源页并综合真实输入。下级周期记录可缺失：月任务可提示“没有周记，可根据具体记忆书写”，年任务可提示“没有月记，可根据具体记忆书写”；两类来源都空时如实写空记录反思与展望，不编造事件或别名。单行基线不表示无新来源，按周期键的普通查询不能替代冻结来源。read/stage 仅使用本工具 page/read 返回的短 source_alias；source_selection 摘要不是别名。任务身份与产物绑定均来自当前 Run。"
                ),
                {},
                self._source,
                strict=False,
                input_schema=_source_input_schema(),
            ),
            self._cap(
                "beichen.xingshi.formal_task.cognition",
                "xingshi_formal_cognition",
                (
                    "管理本次正式任务的临时认知候选，仅支持 list/read/remove/upsert，无 overview 或另一个 describe 工具。upsert 向可信宿主提交候选和模型选择的四组独立非空搜索词；tags 应为更宽的主题、领域或方法，不只是复述候选句。宿主保存去重后的完整旧认知及命中渠道；复用本次返回的 candidate_alias 可更新搜索词并刷新候选。list/read 查看任务内工作区，read 返回完整候选，remove 丢弃候选。本工具不决定最终认知操作，也不写认知表。task_bound_cognition_query_too_broad 时在同任务内缩窄或改写四组词再试。创建候选需 candidate_statement、四组非空词及 source_refs，并省略 candidate_alias，由宿主返回别名；不得猜测 C000001。暂存 old_refs 只能选择本任务成功候选结果返回的完整旧认知行；普通业务读取或记忆中的 ID 仅供判断，不能充当 old_refs。"
                ),
                {},
                self._cognition_workspace,
                side_effect=CapabilitySideEffect.WRITE,
                strict=False,
                input_schema=_cognition_input_schema(),
            ),
            self._cap(
                "beichen.xingshi.formal_task.stage",
                "xingshi_formal_stage",
                (
                    "使用表单显示的业务字段，在本次正式任务中暂存、替换或删除一项业务表变更。社会关系写入前先用宿主选择器查询真实人物；人物、有向关系目标和组织成员必须关联真实 PID_，QQ 号及渠道账号不是人物 ID。人物不存在且宿主返回 existing_person=false 时，用对应 subject_alias 暂存完整新关系行，正式提交时由宿主分配人物 ID；不得编造 ID 或选择器，成功后查询真实 PID_ 再直接更新。upsert 的 action、collection 和业务字段都放顶层，不包装 item。所有数组均直接传 JSON 数组，包括 person_relationship_patches 内的 relation_labels/source_refs，不用 {item:[...]} 包装。来源仅用 xingshi_formal_source 返回的短别名。周期记录的 source_refs 必填，包含实际支持正文的 page/read 记录别名；仅未使用任何新记录（如 page_count=0，依赖目标基线）时传 []，不猜别名或复用目标表中的历史别名。关系行省略有向边字段即保留旧边，局部变更用 person_relationship_patches，只有确需清空所有出向边才用 person_relationships=[]。既有人物的 channel_identity_patches 只改来源证实的冻结渠道别名。暂存组织成员前先暂存组织；成员 existing_person=false 时还须先暂存完整人物关系行。"
                ),
                {},
                self._stage,
                side_effect=CapabilitySideEffect.WRITE,
                strict=False,
                input_schema=_stage_input_schema(),
            ),
            self._cap(
                "beichen.xingshi.formal_task.review",
                "xingshi_formal_review",
                (
                    "读取本任务已暂存的业务内容及是否已完成。开始、恢复任务及判断是否需修订时调用。动态注入的账本已表示当前工作，正常执行不必先查账本。"
                ),
                {},
                self._review,
                side_effect=CapabilitySideEffect.READ,
            ),
            self._cap(
                "beichen.xingshi.formal_task.reflection",
                "xingshi_formal_reflection",
                (
                    "处理本次正式任务附带的自我反思表单。按需用 overview/read 读取宿主反思上下文和冻结证据页，再提交表单要求的语义决定或删除草稿。需要反思时，必须留下有效草稿才可完成任务；无需修改时也应提交 no_change。"
                ),
                {},
                self._reflection,
                side_effect=CapabilitySideEffect.WRITE,
                strict=False,
                input_schema=_reflection_input_schema(),
            ),
            self._cap(
                "beichen.xingshi.formal_task.finish",
                "xingshi_formal_finish",
                (
                    "业务表工作完成后结束本次正式任务。有活动账本时，仅当成功结果带来新信息才用 xsy_ledger_write 更新，不为复述完成而强制补写。随后遵守动态账本页脚，调用 xsy_ledger_clear 清空；清空成功后用简短自然语言报告业务结果。不在报告中暴露工具名、来源别名、内部 ID、账本活动或提交机制，也不讨论覆盖缺口、来源/材料可用性及后续扩展补录。"
                ),
                {},
                self._finish,
                side_effect=CapabilitySideEffect.WRITE,
            ),
        )

    @staticmethod
    def _search_terms_schema() -> dict[str, Any]:
        return _search_terms_schema()

    def _bound(
        self, context: ToolExecutionContext
    ) -> tuple[_FormalArtifactStore, str, dict[str, Any], dict[str, Any]]:
        root_event = context.root_event
        if root_event is None:
            raise ValueError("xingshi.formal.task_context_missing")
        metadata = dict(root_event.source.metadata)
        if (
            root_event.source.adapter != "xingshi_formal"
            or metadata.get("tool_policy") != "formal_long_task"
        ):
            raise ValueError("xingshi.formal.task_context_invalid")
        store = self._artifact_store_provider()
        if store is None:
            raise ValueError("xingshi.formal.task_store_unavailable")
        beichen_run_id = str(context.run_id)
        state = store.ensure_formal_task_state(beichen_run_id, metadata)
        return store, beichen_run_id, metadata, state

    def _reading_workset(
        self,
        store: _FormalArtifactStore,
        state: Mapping[str, Any],
    ) -> dict[str, Any]:
        view_sha256 = str(state["binding"]["formal_reading_view_sha256"])
        cache_key = (store, view_sha256)
        cached = self._reading_worksets.get(cache_key)
        if cached is not None:
            self._reading_worksets.move_to_end(cache_key)
            return cached
        reading_view = store.load_reading_view(view_sha256)
        projected_view = _model_visible_formal_reading_view(reading_view)
        alias_to_ref, ref_to_alias = self._aliases(reading_view)
        batches = list(projected_view.get("selected_evidence_batches") or [])
        alias_records: dict[str, list[dict[str, Any]]] = {
            alias: [] for alias in alias_to_ref
        }
        for source_page, batch in enumerate(batches):
            for record in batch.get("records") or []:
                if not isinstance(record, Mapping):
                    continue
                visible = self._visible_source_record(record)
                visible["source_page"] = source_page
                for alias in visible["source_aliases"]:
                    if alias in alias_records:
                        alias_records[alias].append(visible)
        alias_pages = {
            alias: self._source_read_pages(alias, records)
            for alias, records in alias_records.items()
            if records
        }
        workset = {
            "reading_view": reading_view,
            "projected_view": projected_view,
            "batches": batches,
            "alias_to_ref": alias_to_ref,
            "ref_to_alias": ref_to_alias,
            "alias_pages": alias_pages,
        }
        self._reading_worksets[cache_key] = workset
        self._reading_worksets.move_to_end(cache_key)
        while len(self._reading_worksets) > self._READING_WORKSET_CACHE_LIMIT:
            self._reading_worksets.popitem(last=False)
        return workset

    @staticmethod
    def _aliases(
        reading_view: Mapping[str, Any],
    ) -> tuple[dict[str, str], dict[str, str]]:
        refs = sorted(
            {str(value) for value in reading_view.get("allowed_source_refs") or []}
        )
        ref_to_alias, alias_to_ref = _source_ref_alias_maps(refs)
        return alias_to_ref, ref_to_alias

    @staticmethod
    def _visible_batch(
        batch: Mapping[str, Any],
        ref_to_alias: Mapping[str, str],
        *,
        page: int,
        page_count: int,
    ) -> dict[str, Any]:
        del ref_to_alias
        records = [
            XingshiFormalTaskCapabilityProvider._visible_source_record(record)
            for record in batch.get("records") or []
            if isinstance(record, Mapping)
        ]
        return {
            "page": page,
            "page_count": page_count,
            "next_page": page + 1 if page + 1 < page_count else None,
            "has_more": page + 1 < page_count,
            "records": records,
        }

    @staticmethod
    def _visible_source_record(record: Mapping[str, Any]) -> dict[str, Any]:
        source_aliases = [
            str(value) for value in record.get("allowed_source_refs") or []
        ]
        value: dict[str, Any] = {"source_aliases": source_aliases}
        if "content" in record:
            value["content"] = record["content"]
        else:
            value.update(
                fragment_index=record.get("fragment_index"),
                fragment_count=record.get("fragment_count"),
                text=record.get("text", ""),
            )
            for field in (
                "source_fragment_index",
                "source_fragment_count",
                "content_serialized_json",
            ):
                if field in record:
                    value[field] = record[field]
        if not source_aliases:
            value["structural_context"] = True
        return value

    @staticmethod
    def _source_read_pages(
        alias: str,
        records: list[dict[str, Any]],
    ) -> list[list[dict[str, Any]]]:
        pages: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        for record in records:
            candidate = {
                "source_alias": alias,
                "page": 999999,
                "page_count": 999999,
                "next_page": 999999,
                "has_more": True,
                "records": [*current, record],
            }
            candidate_bytes = len(
                json.dumps(
                    candidate,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            )
            if not current and candidate_bytes > MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES:
                raise ValueError("xingshi.formal.model_source_read_page_too_large")
            if current and candidate_bytes > MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES:
                pages.append(current)
                current = [record]
            else:
                current.append(record)
        if current:
            pages.append(current)
        return pages

    def _source(
        self, arguments: dict[str, Any], context: ToolExecutionContext
    ) -> dict[str, Any]:
        store, _, _, state = self._bound(context)
        workset = self._reading_workset(store, state)
        reading_view = workset["reading_view"]
        projected_view = workset["projected_view"]
        batches = workset["batches"]
        alias_to_ref = workset["alias_to_ref"]
        ref_to_alias = workset["ref_to_alias"]
        action = str(arguments["action"])
        if action == "overview":
            if set(arguments) != {"action"}:
                raise ValueError("xingshi.formal.source_arguments_invalid")
            return copy.deepcopy(self._source_overview(state, projected_view))
        if action == "table":
            if (
                set(arguments) - {"action", "collection", "offset", "limit"}
                or "collection" not in arguments
            ):
                raise ValueError("xingshi.formal.source_arguments_invalid")
            collection = str(arguments["collection"])
            task_kind = XingshiFormalTaskKind(str(state["binding"]["formal_task_kind"]))
            if collection not in _TASK_COLLECTIONS.get(task_kind, frozenset()):
                raise ValueError("xingshi.formal.stage_collection_not_allowed")
            return copy.deepcopy(
                self._table_view(
                    collection,
                    reading_view,
                    offset=int(arguments.get("offset", 0)),
                    limit=int(arguments.get("limit", 50)),
                )
            )
        if action == "page":
            if set(arguments) - {"action", "page"} or "page" not in arguments:
                raise ValueError("xingshi.formal.source_arguments_invalid")
            page = int(arguments["page"])
            page_count = len(batches)
            if page < 0:
                raise ValueError("xingshi.formal.source_page_invalid")
            if page >= page_count:
                payload = {
                    "page": page,
                    "page_count": page_count,
                    "next_page": None,
                    "has_more": False,
                    "records": [],
                }
            else:
                payload = self._visible_batch(
                    batches[page],
                    ref_to_alias,
                    page=page,
                    page_count=page_count,
                )
        elif action == "read":
            if (
                set(arguments) - {"action", "source_alias", "page"}
                or "source_alias" not in arguments
            ):
                raise ValueError("xingshi.formal.source_arguments_invalid")
            alias = str(arguments["source_alias"])
            source_ref = alias_to_ref.get(alias)
            if source_ref is None:
                raise ValueError("xingshi.formal.source_alias_unknown")
            pages = workset["alias_pages"].get(alias)
            if pages is None:
                raise ValueError("xingshi.formal.source_alias_not_in_frozen_pages")
            page = int(arguments.get("page", 0))
            if page < 0:
                raise ValueError("xingshi.formal.source_page_invalid")
            page_count = len(pages)
            payload = {
                "source_alias": alias,
                "page": page,
                "page_count": page_count,
                "next_page": page + 1 if page + 1 < page_count else None,
                "has_more": page + 1 < page_count,
                "records": pages[page] if page < page_count else [],
            }
        else:
            raise ValueError("xingshi.formal.source_action_invalid")

        return copy.deepcopy(payload)

    def _source_overview(
        self, state: Mapping[str, Any], reading_view: Mapping[str, Any]
    ) -> dict[str, Any]:
        batches = reading_view.get("selected_evidence_batches") or []
        task_kind = XingshiFormalTaskKind(str(state["binding"]["formal_task_kind"]))
        return {
            "task_kind": task_kind.value,
            "period_key": state["binding"]["formal_period_key"],
            "source_kind": reading_view.get("source_kind"),
            "fillable_tables": sorted(_TASK_COLLECTIONS.get(task_kind, frozenset())),
            "page_count": len(batches),
            "initial_pages": [0] if batches else [],
            "record_fragments": sum(
                len(batch.get("records") or []) for batch in batches
            ),
        }

    def _table_view(
        self,
        collection: str,
        reading_view: Mapping[str, Any],
        *,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        if offset < 0 or offset > 10_000 or limit < 1 or limit > 50:
            raise ValueError("xingshi.formal.table_page_invalid")
        forms = _stage_item_schema()["oneOf"]
        form_index = {
            "events": 0,
            "cognitions": 1,
            "temporary_knowledge": 2,
            "relationships": 3,
            "organizations": 4,
            "organization_memberships": 5,
            "journals": 6,
        }[collection]
        rows: list[dict[str, Any]] = []
        supplied = reading_view.get("formal_table_views")
        if isinstance(supplied, dict) and isinstance(supplied.get(collection), list):
            rows = [dict(row) for row in supplied[collection] if isinstance(row, dict)]
        elif collection == "relationships":
            rows = [
                entry["visible"]
                for entry in self._relationship_subjects(reading_view).values()
            ]
        elif collection == "journals":
            target = reading_view.get("target_journal_binding")
            if isinstance(target, dict) and isinstance(target.get("snapshot"), dict):
                rows = [dict(target["snapshot"])]
        if collection == "cognitions":
            rows = [
                self._visible_cognition_record(row)
                for row in rows
                if isinstance(row, Mapping)
            ]
        elif collection == "journals":
            rows = [
                {
                    key: row[key]
                    for key in (
                        "title",
                        "content",
                        "last_month_plan_review",
                        "new_month_plan",
                        "source_refs",
                    )
                    if key in row and row[key] is not None
                }
                for row in rows
            ]
        _, ref_to_alias = self._aliases(reading_view)
        rows = self._alias_source_refs(rows, ref_to_alias)
        row_count = len(rows)
        page_rows = rows[offset : offset + limit]
        next_offset = offset + len(page_rows) if offset + len(page_rows) < row_count else None
        return {
            "collection": collection,
            "form": forms[form_index],
            "field_help": _FORM_FIELD_HELP[collection],
            "current_rows": page_rows,
            "row_count": row_count,
            "offset": offset,
            "next_offset": next_offset,
            "frozen_selector_set_complete": bool(
                isinstance(supplied, dict) and collection in supplied
            ),
            "query_guidance": (
                "Use xingshi_query and the exact record readers when the frozen rows "
                "are incomplete or a possible existing row needs verification."
            ),
        }

    @staticmethod
    def _relationship_subjects(
        reading_view: Mapping[str, Any],
    ) -> dict[str, dict[str, Any]]:
        tables = reading_view.get("formal_table_views")
        visible_rows = (
            tables.get("relationships") if isinstance(tables, Mapping) else None
        )
        bindings = reading_view.get("relationship_subject_bindings")
        if not isinstance(visible_rows, list) or not isinstance(bindings, Mapping):
            return {}
        result: dict[str, dict[str, Any]] = {}
        for visible in visible_rows:
            if not isinstance(visible, dict):
                raise ValueError("xingshi.formal.relationship_subjects_invalid")
            alias = visible.get("subject_alias")
            binding = bindings.get(alias) if isinstance(alias, str) else None
            if not isinstance(alias, str) or not isinstance(binding, Mapping):
                raise ValueError("xingshi.formal.relationship_subjects_invalid")
            result[alias] = {
                "candidate_id": binding.get("candidate_id"),
                "person_id": binding.get("person_id"),
                "expected_revision": binding.get("expected_revision"),
                "channel_identity_index": dict(
                    binding.get("channel_identity_index") or {}
                ),
                "channel_identities": dict(binding.get("channel_identities") or {}),
                "current_channel_identity_index": dict(
                    binding.get("current_channel_identity_index") or {}
                ),
                "channel_identity_aliases": {
                    str(channel_alias): dict(channel)
                    for channel_alias, channel in (
                        binding.get("channel_identity_aliases") or {}
                    ).items()
                    if isinstance(channel, Mapping)
                },
                "relationship_writable": bool(
                    visible.get("can_stage_relationship")
                ),
                "names": set(visible.get("names") or []),
                "visible": dict(visible),
            }
        if set(result) != set(bindings):
            raise ValueError("xingshi.formal.relationship_subjects_invalid")
        return result

    @staticmethod
    def _membership_identity(
        subject: Mapping[str, Any],
        state: Mapping[str, Any],
    ) -> tuple[str, str]:
        current = subject.get("current_channel_identity_index")
        if isinstance(current, Mapping) and current:
            key, value = sorted(current.items())[0]
            return str(key), str(value)
        candidate_id = subject.get("candidate_id")
        staged = state.get("staged")
        relationships = staged.get("relationships") if isinstance(staged, Mapping) else None
        if isinstance(relationships, Mapping):
            for relationship in relationships.values():
                if not isinstance(relationship, Mapping):
                    continue
                if relationship.get("candidate_id") != candidate_id:
                    continue
                channels = relationship.get("channel_identity_index")
                if isinstance(channels, Mapping) and channels:
                    key, value = sorted(channels.items())[0]
                    return str(key), str(value)
        raise ValueError("xingshi.formal.membership_person_requires_relationship")

    @classmethod
    def _validate_membership_dependencies(
        cls,
        state: Mapping[str, Any],
        reading_view: Mapping[str, Any],
    ) -> None:
        staged = state.get("staged")
        if not isinstance(staged, Mapping):
            raise ValueError("xingshi.formal.task_state_invalid")
        memberships = staged.get("organization_memberships")
        if not isinstance(memberships, Mapping) or not memberships:
            return
        organizations = staged.get("organizations")
        known_organizations = {
            str(row.get("organization_id"))
            for row in (
                (reading_view.get("formal_table_views") or {}).get("organizations")
                or []
            )
            if isinstance(row, Mapping) and row.get("organization_id")
        }
        if isinstance(organizations, Mapping):
            known_organizations.update(
                str(row.get("organization_id"))
                for row in organizations.values()
                if isinstance(row, Mapping) and row.get("organization_id")
            )
        subjects = cls._relationship_subjects(reading_view)
        known_identities: set[tuple[str, str]] = set()
        for subject in subjects.values():
            try:
                known_identities.add(cls._membership_identity(subject, state))
            except ValueError as error:
                if str(error) != "xingshi.formal.membership_person_requires_relationship":
                    raise
        for membership in memberships.values():
            if not isinstance(membership, Mapping):
                raise ValueError("xingshi.formal.task_state_invalid")
            if str(membership.get("organization_id")) not in known_organizations:
                raise ValueError("xingshi.formal.membership_organization_unknown")
            identity = membership.get("person_channel_identity")
            if not isinstance(identity, Mapping):
                raise ValueError("xingshi.formal.task_state_invalid")
            pair = (str(identity.get("key")), str(identity.get("value")))
            if pair not in known_identities:
                raise ValueError("xingshi.formal.membership_person_requires_relationship")

    def _cognition_workspace(
        self, arguments: dict[str, Any], context: ToolExecutionContext
    ) -> dict[str, Any]:
        store, beichen_run_id, metadata, state = self._bound(context)
        if (
            state["binding"]["formal_task_kind"]
            != XingshiFormalTaskKind.DAILY_COGNITION_AND_TEMPORARY_KNOWLEDGE.value
        ):
            raise ValueError("xingshi.formal.cognition_workspace_not_allowed")
        candidates = state.get("cognition_candidates") or {}
        action = str(arguments["action"])
        if action == "list":
            if set(arguments) != {"action"}:
                raise ValueError("xingshi.formal.cognition_workspace_arguments_invalid")
            return {
                "candidates": [
                    {
                        "candidate_alias": alias,
                        "candidate_statement": item["result"]["candidate"][
                            "candidate_statement"
                        ],
                        "related_cognition_count": len(
                            item["result"].get("cognitions") or []
                        ),
                        "channels": item["result"].get("channel_counts") or {},
                    }
                    for alias, item in sorted(candidates.items())
                ]
            }
        if action in {"read", "remove"}:
            if set(arguments) != {"action", "candidate_alias"}:
                raise ValueError("xingshi.formal.cognition_workspace_arguments_invalid")
            alias = str(arguments["candidate_alias"])
            if alias not in candidates:
                raise ValueError("xingshi.formal.cognition_candidate_unknown")
            if action == "read":
                return self._visible_cognition_candidate(
                    alias,
                    candidates[alias],
                    self._reading_workset(store, state)["reading_view"],
                )

            def remove(current: dict[str, Any]) -> dict[str, Any]:
                current.setdefault("cognition_candidates", {}).pop(alias, None)
                return current

            store.mutate_formal_task_state(beichen_run_id, metadata, remove)
            return {"removed": True, "candidate_alias": alias}
        if action != "upsert":
            raise ValueError("xingshi.formal.cognition_workspace_action_invalid")
        allowed = {
            "action",
            "candidate_alias",
            "candidate_statement",
            "synonym_terms",
            "near_synonym_terms",
            "antonym_or_reverse_terms",
            "tags",
            "source_refs",
        }
        if (
            set(arguments) - allowed
            or "candidate_statement" not in arguments
            or not arguments.get("source_refs")
        ):
            raise ValueError("xingshi.formal.cognition_workspace_arguments_invalid")
        if any(
            field not in arguments
            for field in (
                "synonym_terms",
                "near_synonym_terms",
                "antonym_or_reverse_terms",
                "tags",
            )
        ):
            raise ValueError("xingshi.formal.cognition_workspace_arguments_invalid")
        requested_alias = arguments.get("candidate_alias")
        if requested_alias is not None and str(requested_alias) not in candidates:
            raise ValueError("xingshi.formal.cognition_candidate_unknown")
        statement = str(arguments["candidate_statement"]).strip()
        if not statement or len(statement.encode("utf-8")) > 32_768:
            raise ValueError("xingshi.formal.cognition_candidate_invalid")
        semantic = {
            "candidate_statement": statement,
            "synonym_terms": self._normalize_search_terms(
                arguments.get("synonym_terms")
            ),
            "near_synonym_terms": self._normalize_search_terms(
                arguments.get("near_synonym_terms")
            ),
            "antonym_or_reverse_terms": self._normalize_search_terms(
                arguments.get("antonym_or_reverse_terms")
            ),
            "tags": self._normalize_search_terms(arguments.get("tags")),
        }
        reading_view = self._reading_workset(store, state)["reading_view"]
        alias_to_ref, _ = self._aliases(reading_view)
        expanded = self._expand_aliases(
            {"source_refs": list(arguments.get("source_refs") or [])},
            alias_to_ref,
        )
        request = {
            "schema_version": 1,
            "formal_run_id": state["binding"]["formal_run_id"],
            "formal_step_id": state["binding"]["formal_step_id"],
            "source_manifest_sha256": state["binding"]["formal_source_manifest_sha256"],
            **semantic,
            "source_refs": expanded["source_refs"],
        }
        candidate_aliases = (
            [str(requested_alias)]
            if requested_alias is not None
            else sorted(candidates)
        )
        for alias in candidate_aliases:
            stored = candidates.get(alias)
            if not isinstance(stored, dict) or stored.get("request") != request:
                continue
            cached_result = stored.get("result")
            if not isinstance(cached_result, dict):
                continue
            return self._visible_cognition_candidate(
                alias,
                stored,
                reading_view,
            )
        if self._bridge is None:
            raise ValueError("xingshi.formal.task_host_bridge_unavailable")
        result = dict(
            self._bridge.request(
                str(context.run_id),
                _COGNITION_PREPARE_OPERATION,
                request,
            )
        )
        prepared = self._normalize_cognition_prepare_result(result, request)
        chosen: dict[str, str] = {}

        def persist(current: dict[str, Any]) -> dict[str, Any]:
            rows = current.setdefault("cognition_candidates", {})
            if requested_alias is None:
                used = {
                    int(alias[1:])
                    for alias in rows
                    if len(alias) == 7 and alias.startswith("C") and alias[1:].isdigit()
                }
                ordinal = next(
                    value for value in range(1, 1_000_000) if value not in used
                )
                alias = f"C{ordinal:06d}"
            else:
                alias = str(requested_alias)
            rows[alias] = {
                "request": request,
                "result": prepared,
            }
            chosen["alias"] = alias
            return current

        next_state = store.mutate_formal_task_state(
            beichen_run_id,
            metadata,
            persist,
        )
        alias = chosen["alias"]
        return self._visible_cognition_candidate(
            alias,
            next_state["cognition_candidates"][alias],
            reading_view,
        )

    @staticmethod
    def _normalize_search_terms(value: Any) -> list[str]:
        terms = [str(item).strip() for item in (value or [])]
        normalized_terms = {item.casefold() for item in terms}
        if (
            not terms
            or any(not item or len(item.encode("utf-8")) > 512 for item in terms)
            or len(terms) > 64
            or len(terms) != len(normalized_terms)
        ):
            raise ValueError("xingshi.formal.cognition_search_terms_invalid")
        return terms

    @staticmethod
    def _normalize_cognition_prepare_result(
        result: Mapping[str, Any], request: Mapping[str, Any]
    ) -> dict[str, Any]:
        if (
            result.get("schema_version") != 1
            or result.get("formal_run_id") != request["formal_run_id"]
            or result.get("formal_step_id") != request["formal_step_id"]
            or result.get("source_manifest_sha256") != request["source_manifest_sha256"]
            or result.get("source_refs") != request["source_refs"]
            or result.get("candidate")
            != {
                key: request[key]
                for key in (
                    "candidate_statement",
                    "synonym_terms",
                    "near_synonym_terms",
                    "antonym_or_reverse_terms",
                    "tags",
                )
            }
        ):
            raise ValueError("xingshi.formal.cognition_prepare_result_invalid")
        rows = result.get("cognitions")
        if not isinstance(rows, list):
            raise ValueError("xingshi.formal.cognition_prepare_result_invalid")
        counts = {channel: 0 for channel in _COGNITION_CHANNELS}
        cognition_ids: list[str] = []
        visible_rows: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("xingshi.formal.cognition_prepare_result_invalid")
            cognition = XingshiRelatedCognitionSnapshot.model_validate(
                row.get("cognition")
            )
            cognition_ids.append(cognition.cognition_id)
            channels = row.get("channels")
            if (
                not isinstance(channels, list)
                or any(channel not in _COGNITION_CHANNELS for channel in channels)
                or channels != sorted(set(channels), key=_COGNITION_CHANNELS.index)
            ):
                raise ValueError("xingshi.formal.cognition_prepare_result_invalid")
            for channel in channels:
                counts[channel] += 1
            for score_key in (
                "synonym_score_micros",
                "near_synonym_score_micros",
                "antonym_or_reverse_score_micros",
            ):
                score = row.get(score_key)
                if score is not None and (
                    not isinstance(score, int)
                    or isinstance(score, bool)
                    or not 0 <= score <= 1_000_000
                ):
                    raise ValueError("xingshi.formal.cognition_prepare_result_invalid")
            visible_row = {
                "cognition": cognition.model_dump(mode="json"),
                "channels": list(channels),
            }
            for score_key in (
                "synonym_score_micros",
                "near_synonym_score_micros",
                "antonym_or_reverse_score_micros",
            ):
                if row.get(score_key) is not None:
                    visible_row[score_key] = row[score_key]
            visible_rows.append(visible_row)
        if (
            cognition_ids != sorted(set(cognition_ids))
            or result.get("channel_counts") != counts
        ):
            raise ValueError("xingshi.formal.cognition_prepare_result_invalid")
        return {
            "candidate": {
                key: request[key]
                for key in (
                    "candidate_statement",
                    "synonym_terms",
                    "near_synonym_terms",
                    "antonym_or_reverse_terms",
                    "tags",
                )
            },
            "source_refs": list(request["source_refs"]),
            "channel_counts": dict(counts),
            "cognitions": visible_rows,
        }

    def _visible_cognition_candidate(
        self,
        alias: str,
        stored: Mapping[str, Any],
        reading_view: Mapping[str, Any],
    ) -> dict[str, Any]:
        prepared = stored["result"]
        _, ref_to_alias = self._aliases(reading_view)
        source_refs = [
            ref_to_alias[source_ref]
            for source_ref in prepared.get("source_refs") or []
            if source_ref in ref_to_alias
        ]
        return {
            "candidate_alias": alias,
            "candidate": json.loads(
                json.dumps(prepared["candidate"], ensure_ascii=False)
            ),
            "source_refs": source_refs,
            "channel_counts": dict(prepared.get("channel_counts") or {}),
            "cognitions": [
                {
                    **{
                        key: value
                        for key, value in row.items()
                        if key != "cognition"
                    },
                    "cognition": self._visible_cognition_record(
                        row.get("cognition") or {}
                    ),
                }
                for row in prepared.get("cognitions") or []
                if isinstance(row, Mapping)
            ],
        }

    @staticmethod
    def _visible_cognition_record(value: Mapping[str, Any]) -> dict[str, Any]:
        return {
            key: value[key]
            for key in (
                "cognition_id",
                "content",
                "notes",
                "score",
                "tags",
                "short_summary",
                "domain",
                "action_hint",
            )
            if key in value and value[key] is not None
        }

    def _stage(
        self, arguments: dict[str, Any], context: ToolExecutionContext
    ) -> dict[str, Any]:
        store, beichen_run_id, metadata, state = self._bound(context)
        collection = str(arguments["collection"])
        task_kind = XingshiFormalTaskKind(str(state["binding"]["formal_task_kind"]))
        if collection not in _TASK_COLLECTIONS.get(task_kind, frozenset()):
            raise ValueError("xingshi.formal.stage_collection_not_allowed")
        action = str(arguments["action"])
        if action == "upsert":
            if "item" in arguments:
                if set(arguments) != {"action", "collection", "item"} or not isinstance(
                    arguments["item"], Mapping
                ):
                    raise ValueError("xingshi.formal.stage_arguments_invalid")
                raw_item = dict(arguments["item"])
            else:
                raw_item = {
                    key: value
                    for key, value in arguments.items()
                    if key not in {"action", "collection"}
                }
            reading_view = self._reading_workset(store, state)["reading_view"]
            alias_to_ref, _ = self._aliases(reading_view)
            item = self._normalize_item(
                collection,
                raw_item,
                alias_to_ref=alias_to_ref,
                state=state,
                reading_view=reading_view,
            )
            item_key = self._item_key(collection, item)
        elif action == "remove":
            if set(arguments) != {"action", "collection", "item_key"}:
                raise ValueError("xingshi.formal.stage_arguments_invalid")
            item_key = str(arguments["item_key"])
            if not item_key:
                raise ValueError("xingshi.formal.stage_item_key_invalid")
            item = None
        else:
            raise ValueError("xingshi.formal.stage_action_invalid")

        def change(current: dict[str, Any]) -> dict[str, Any]:
            collection_state = current["staged"][collection]
            if item is None:
                collection_state.pop(item_key, None)
            else:
                collection_state[item_key] = item
            return current

        next_state = store.mutate_formal_task_state(beichen_run_id, metadata, change)
        return {
            "staged": item is not None,
            "removed": item is None,
            "collection": collection,
            "item_key": item_key,
            "counts": self._staged_counts(next_state),
        }

    @staticmethod
    def _relationship_edge_key(edge: Mapping[str, Any]) -> tuple[str, ...]:
        person_id = edge.get("target_person_id")
        channel = edge.get("target_channel_identity")
        if (person_id is None) == (channel is None):
            raise ValueError("xingshi.formal.relationship_target_invalid")
        if person_id is not None:
            value = str(person_id).strip()
            if not value:
                raise ValueError("xingshi.formal.relationship_target_invalid")
            return ("person", value)
        if not isinstance(channel, Mapping):
            raise ValueError("xingshi.formal.relationship_target_invalid")
        key = str(channel.get("key", "")).strip()
        value = str(channel.get("value", "")).strip()
        if not key or not value or set(channel) != {"key", "value"}:
            raise ValueError("xingshi.formal.relationship_target_invalid")
        return ("channel", key, value)

    @classmethod
    def _resolve_relationship_target(
        cls,
        value: Mapping[str, Any],
        subjects: Mapping[str, Mapping[str, Any]],
    ) -> tuple[dict[str, Any], bool]:
        edge = dict(value)
        target_alias = edge.pop("target_subject_alias", None)
        has_person = edge.get("target_person_id") is not None
        has_channel = edge.get("target_channel_identity") is not None
        if target_alias is not None:
            if has_person or has_channel:
                raise ValueError("xingshi.formal.relationship_target_invalid")
            target = subjects.get(str(target_alias))
            if target is None:
                raise ValueError("xingshi.formal.relationship_target_unknown")
            if target.get("person_id"):
                edge["target_person_id"] = target["person_id"]
            else:
                channel_index = target.get("channel_identity_index") or {}
                if not isinstance(channel_index, Mapping) or not channel_index:
                    raise ValueError("xingshi.formal.relationship_target_unknown")
                if len(channel_index) != 1:
                    raise ValueError("xingshi.formal.relationship_target_ambiguous")
                key, channel_value = sorted(channel_index.items())[0]
                edge["target_channel_identity"] = {
                    "key": key,
                    "value": channel_value,
                }
            cls._relationship_edge_key(edge)
            return edge, True
        cls._relationship_edge_key(edge)
        return edge, False

    def _normalize_item(
        self,
        collection: str,
        item: dict[str, Any],
        *,
        alias_to_ref: Mapping[str, str],
        state: Mapping[str, Any],
        reading_view: Mapping[str, Any],
    ) -> dict[str, Any]:
        item = self._expand_aliases(item, alias_to_ref)
        task_kind = XingshiFormalTaskKind(str(state["binding"]["formal_task_kind"]))
        period_key = str(state["binding"]["formal_period_key"])
        if collection == "events":
            existing_id = item.get("existing_event_id")
            if existing_id is not None:
                current = self._frozen_table_row(
                    reading_view, "events", "event_id", str(existing_id)
                )
                revision = current.get("revision") if current is not None else None
                if not isinstance(revision, int) or revision < 1:
                    raise ValueError("xingshi.formal.event_selector_unknown")
                item["expected_revision"] = revision
        elif collection == "cognitions":
            return self._normalize_cognition_operation(item, state)
        elif collection == "temporary_knowledge":
            if not item.get("knowledge_id"):
                item["knowledge_id"] = "knowledge_" + self._semantic_digest(item)[:32]
        elif collection == "organizations":
            if item.get("organization_id"):
                current = self._frozen_table_row(
                    reading_view,
                    "organizations",
                    "organization_id",
                    str(item["organization_id"]),
                )
                if current is not None:
                    revision = current.get("revision")
                    if not isinstance(revision, int) or revision < 1:
                        raise ValueError(
                            "xingshi.formal.organization_selector_unknown"
                        )
                    item["expected_revision"] = revision
            else:
                item["organization_id"] = (
                    "organization_" + self._semantic_digest(item)[:32]
                )
        elif collection == "relationships":
            subjects = self._relationship_subjects(reading_view)
            subject_alias = str(item.pop("subject_alias", ""))
            subject = subjects.get(subject_alias)
            if subject is None or not subject.get("relationship_writable"):
                raise ValueError("xingshi.formal.relationship_subject_unknown")
            raw_channel_patches = item.pop("channel_identity_patches", None)
            if raw_channel_patches is not None:
                if subject.get("expected_revision") is None:
                    raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                if not isinstance(raw_channel_patches, list) or not raw_channel_patches:
                    raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                all_channel_aliases = {
                    alias: dict(channel)
                    for candidate in subjects.values()
                    for alias, channel in candidate.get(
                        "channel_identity_aliases", {}
                    ).items()
                }
                current_channels = dict(
                    subject.get("current_channel_identity_index") or {}
                )
                final_channels = dict(current_channels)
                changed_keys: set[str] = set()
                normalized_channel_patches: list[dict[str, Any]] = []
                for raw_patch in raw_channel_patches:
                    if not isinstance(raw_patch, Mapping) or set(raw_patch) != {
                        "operation",
                        "channel_alias",
                    }:
                        raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                    operation = raw_patch.get("operation")
                    channel = all_channel_aliases.get(raw_patch.get("channel_alias"))
                    if operation not in {"upsert", "remove"} or channel is None:
                        raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                    key = channel.get("key")
                    value = channel.get("value")
                    if (
                        not isinstance(key, str)
                        or not key
                        or not isinstance(value, str)
                        or not value
                        or key in changed_keys
                    ):
                        raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                    changed_keys.add(key)
                    if operation == "remove":
                        if current_channels.get(key) != value:
                            raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                        final_channels.pop(key, None)
                    else:
                        if bool(channel.get("attached")) and current_channels.get(key) != value:
                            raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                        final_channels[key] = value
                    normalized_channel_patches.append(
                        {
                            "operation": operation,
                            "channel_identity": {"key": key, "value": value},
                        }
                    )
                if not final_channels:
                    raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
                item["channel_identity_patches"] = normalized_channel_patches
            if subject.get("expected_revision") is None:
                required_create_fields = {
                    "objective_identity_attributes",
                    "objective_relationships",
                    "subjective_relationships",
                    "subjective_affinity",
                    "knowledge_and_experiences",
                    "long_term_summary",
                }
                if not required_create_fields <= set(item) or not isinstance(item.get(
                    "objective_identity_attributes"
                ), dict):
                    raise ValueError(
                        "xingshi.formal.relationship_create_core_fields_required"
                    )
                if subject.get("channel_identities"):
                    item["channel_identities"] = dict(subject["channel_identities"])
            has_full_edges = "person_relationships" in item
            patches = item.get("person_relationship_patches")
            if has_full_edges and patches is not None:
                raise ValueError("xingshi.formal.relationship_edge_mode_conflict")
            if has_full_edges:
                if item["person_relationships"] != []:
                    raise ValueError("xingshi.formal.relationship_full_edges_forbidden")
            elif patches is not None:
                if not isinstance(patches, list) or not patches:
                    raise ValueError("xingshi.formal.relationship_patch_invalid")
                known_targets = {
                    self._relationship_edge_key(edge)
                    for candidate in subjects.values()
                    for edge in (
                        ([{"target_person_id": candidate["person_id"]}]
                         if candidate.get("person_id") else [])
                        + [
                            {
                                "target_channel_identity": {
                                    "key": key,
                                    "value": value,
                                }
                            }
                            for key, value in (
                                candidate.get("channel_identity_index") or {}
                            ).items()
                        ]
                    )
                }
                self_targets = {
                    target
                    for target in known_targets
                    if (
                        (target[0] == "person" and target[1] == subject.get("person_id"))
                        or (
                            target[0] == "channel"
                            and (subject.get("channel_identity_index") or {}).get(
                                target[1]
                            )
                            == target[2]
                        )
                    )
                }
                normalized_patches: list[dict[str, Any]] = []
                changed_targets: set[tuple[str, ...]] = set()
                for raw_patch in patches:
                    if not isinstance(raw_patch, Mapping):
                        raise ValueError("xingshi.formal.relationship_patch_invalid")
                    patch, _ = self._resolve_relationship_target(
                        dict(raw_patch), subjects
                    )
                    operation = patch.get("operation")
                    target = self._relationship_edge_key(patch)
                    if (
                        operation not in {"upsert", "remove"}
                        or target not in known_targets
                        or target in self_targets
                        or target in changed_targets
                    ):
                        raise ValueError("xingshi.formal.relationship_patch_invalid")
                    changed_targets.add(target)
                    target_fields = {
                        "target_person_id"
                        if patch.get("target_person_id") is not None
                        else "target_channel_identity"
                    }
                    if operation == "upsert":
                        expected_fields = target_fields | {
                            "operation",
                            "relation_labels",
                            "source_refs",
                        }
                    else:
                        expected_fields = target_fields | {"operation"}
                    if set(patch) != expected_fields:
                        raise ValueError("xingshi.formal.relationship_patch_invalid")
                    normalized_patches.append(patch)
                item["person_relationship_patches"] = normalized_patches
            if subject.get("expected_revision") is None:
                item["candidate_id"] = subject["candidate_id"]
                channel_index = subject.get("channel_identity_index")
                if not isinstance(channel_index, Mapping) or not channel_index:
                    raise ValueError(
                        "xingshi.formal.relationship_create_channel_required"
                    )
                item["channel_identity_index"] = dict(channel_index)
            else:
                person_id = subject.get("person_id")
                if not isinstance(person_id, str) or not person_id:
                    raise ValueError("xingshi.formal.relationship_subject_unknown")
                item["person_id"] = person_id
            item["expected_revision"] = subject["expected_revision"]
            item.setdefault("occurred_week", _daily_period_iso_week(period_key))
        elif collection == "organization_memberships":
            subjects = self._relationship_subjects(reading_view)
            subject_alias = str(item.pop("person_subject_alias", ""))
            subject = subjects.get(subject_alias)
            if subject is None or not subject.get("channel_identity_index"):
                raise ValueError("xingshi.formal.relationship_subject_unknown")
            staged = state.get("staged")
            organizations = staged.get("organizations") if isinstance(staged, Mapping) else None
            existing_organizations = (
                (reading_view.get("formal_table_views") or {}).get("organizations") or []
            )
            organization_id = str(item.get("organization_id", ""))
            if not any(
                isinstance(row, Mapping)
                and str(row.get("organization_id")) == organization_id
                for row in existing_organizations
            ) and not (
                isinstance(organizations, Mapping)
                and any(
                    isinstance(row, Mapping)
                    and str(row.get("organization_id")) == organization_id
                    for row in organizations.values()
                )
            ):
                raise ValueError("xingshi.formal.membership_organization_unknown")
            key, value = self._membership_identity(subject, state)
            item["person_channel_identity"] = {"key": key, "value": value}
        elif collection == "journals":
            kind, journal_id, period_start, period_end = _expected_journal_binding(
                task_kind, period_key
            )
            target = reading_view.get("target_journal_binding") or {}
            item.update(
                kind=kind,
                journal_id=journal_id,
                period_start=period_start,
                period_end=period_end,
                expected_revision=target.get("expected_revision"),
            )
        model = _COLLECTION_MODELS[collection].model_validate(item)
        return model.model_dump(mode="json", exclude_none=True)

    @staticmethod
    def _frozen_table_row(
        reading_view: Mapping[str, Any],
        collection: str,
        id_field: str,
        identifier: str,
    ) -> dict[str, Any] | None:
        tables = reading_view.get("formal_table_views")
        if not isinstance(tables, Mapping):
            return None
        rows = tables.get(collection)
        if not isinstance(rows, list):
            return None
        matches = [
            row
            for row in rows
            if isinstance(row, dict) and row.get(id_field) == identifier
        ]
        if len(matches) > 1:
            raise ValueError("xingshi.formal.table_selector_ambiguous")
        if not matches:
            return None
        row = dict(matches[0])
        bindings = reading_view.get("formal_table_bindings")
        collection_bindings = (
            bindings.get(collection) if isinstance(bindings, Mapping) else None
        )
        revision = (
            collection_bindings.get(identifier)
            if isinstance(collection_bindings, Mapping)
            else None
        )
        if isinstance(revision, int):
            row["revision"] = revision
        return row

    def _normalize_cognition_operation(
        self,
        item: dict[str, Any],
        state: Mapping[str, Any],
    ) -> dict[str, Any]:
        operation = str(item.get("operation", ""))
        if operation not in {
            "create",
            "replace",
            "merge",
            "split",
            "retag",
            "reweight",
            "retire",
            "no_change",
        }:
            raise ValueError("xingshi.formal.cognition_operation_invalid")
        recalled: dict[str, dict[str, Any]] = {}
        for candidate in (state.get("cognition_candidates") or {}).values():
            result = candidate.get("result") if isinstance(candidate, dict) else None
            if not isinstance(result, dict):
                continue
            for match in result.get("cognitions") or []:
                cognition = match.get("cognition") if isinstance(match, dict) else None
                if isinstance(cognition, dict) and cognition.get("cognition_id"):
                    recalled[str(cognition["cognition_id"])] = cognition
        old_ids = [
            str(value.get("cognition_id", ""))
            for value in item.get("old_refs") or []
            if isinstance(value, Mapping)
        ]
        if any(
            not isinstance(value, Mapping) or set(value) != {"cognition_id"}
            for value in item.get("old_refs") or []
        ):
            raise ValueError("xingshi.formal.cognition_selector_invalid")
        if old_ids != sorted(set(old_ids)) or any(
            cognition_id not in recalled for cognition_id in old_ids
        ):
            raise ValueError("xingshi.formal.cognition_revision_mismatch")
        old_refs = [
            XingshiCognitionOldRef(
                cognition_id=cognition_id,
                revision=int(recalled[cognition_id]["revision"]),
            )
            for cognition_id in old_ids
        ]
        old_by_id = {value.cognition_id: value.revision for value in old_refs}
        raw_outputs = item.get("outputs") or []
        outputs: list[XingshiCognitionProposal] = []
        for raw in raw_outputs:
            value = dict(raw)
            selected_id = str(value.get("cognition_id", ""))
            if selected_id and selected_id not in old_by_id:
                raise ValueError("xingshi.formal.cognition_selector_unknown")
            cognition_id = str(
                value.pop("cognition_id", "")
                or "cognition_" + self._semantic_digest(value)[:32]
            )
            expected_revision = old_by_id.get(cognition_id)
            classification_basis = value.pop("classification_basis", None)
            source_refs = value.pop("source_refs")
            outputs.append(
                XingshiCognitionProposal.model_validate(
                    {
                        "expected_revision": expected_revision,
                        "payload": {"cognition_id": cognition_id, **value},
                        "classification_basis": classification_basis,
                        "source_refs": source_refs,
                    }
                )
            )
        old_count = len(old_refs)
        output_count = len(outputs)
        shape_valid = {
            "create": old_count == 0 and output_count == 1,
            "replace": old_count == 1 and output_count == 1,
            "retag": old_count == 1 and output_count == 1,
            "reweight": old_count == 1 and output_count == 1,
            "merge": old_count >= 2 and output_count == 1,
            "split": old_count == 1 and output_count >= 2,
            "retire": old_count == 1 and output_count == 0,
            "no_change": old_count == 1 and output_count == 0,
        }[operation]
        if not shape_valid:
            expected_counts = {
                "create": "0 old_refs and exactly 1 output",
                "replace": "exactly 1 old_ref and exactly 1 output",
                "retag": "exactly 1 old_ref and exactly 1 output",
                "reweight": "exactly 1 old_ref and exactly 1 output",
                "merge": "at least 2 old_refs and exactly 1 output",
                "split": "exactly 1 old_ref and at least 2 outputs",
                "retire": "exactly 1 old_ref and 0 outputs",
                "no_change": "exactly 1 old_ref and 0 outputs",
            }[operation]
            raise HubRuntimeError(
                HUB_CAPABILITY_ARGUMENTS_INVALID,
                (
                    f"Cognition operation '{operation}' received {old_count} "
                    f"old_refs and {output_count} outputs; it requires "
                    f"{expected_counts}."
                ),
                details={
                    "reason": "cognition_operation_shape_invalid",
                    "operation": operation,
                    "old_ref_count": old_count,
                    "output_count": output_count,
                },
            )
        if operation in {"replace", "retag", "reweight"}:
            output = outputs[0]
            expected = old_by_id.get(output.payload.cognition_id)
            if expected is None or output.expected_revision != expected:
                raise ValueError("xingshi.formal.cognition_revision_mismatch")
        elif operation == "merge":
            output = outputs[0]
            expected = old_by_id.get(output.payload.cognition_id)
            if expected is None:
                if output.expected_revision is not None:
                    raise ValueError("xingshi.formal.cognition_revision_mismatch")
            elif output.expected_revision != expected:
                raise ValueError("xingshi.formal.cognition_revision_mismatch")
        elif operation == "split":
            old_id = old_refs[0].cognition_id
            for output in outputs:
                expected = old_by_id.get(output.payload.cognition_id)
                if output.payload.cognition_id == old_id:
                    if output.expected_revision != expected:
                        raise ValueError("xingshi.formal.cognition_revision_mismatch")
                elif output.expected_revision is not None:
                    raise ValueError("xingshi.formal.cognition_revision_mismatch")
        return {
            "operation": operation,
            "old_refs": [value.model_dump(mode="json") for value in old_refs],
            "outputs": [
                value.model_dump(mode="json", exclude_none=True) for value in outputs
            ],
            "judgment": str(item.get("judgment", "")).strip(),
            **(
                {"reasoning": str(item["reasoning"]).strip()}
                if item.get("reasoning") is not None
                else {}
            ),
        }

    @classmethod
    def _expand_aliases(
        cls, value: Any, alias_to_ref: Mapping[str, str], *, key: str | None = None
    ) -> Any:
        if isinstance(value, dict):
            return {
                item_key: cls._expand_aliases(item, alias_to_ref, key=item_key)
                for item_key, item in value.items()
            }
        if isinstance(value, list):
            if key == "source_refs":
                refs = []
                for alias in value:
                    source_ref = alias_to_ref.get(str(alias))
                    if source_ref is None:
                        raise ValueError("xingshi.formal.stage_source_alias_unknown")
                    refs.append(source_ref)
                return refs
            return [cls._expand_aliases(item, alias_to_ref) for item in value]
        return value

    @classmethod
    def _alias_source_refs(
        cls,
        value: Any,
        ref_to_alias: Mapping[str, str],
        *,
        key: str | None = None,
    ) -> Any:
        if isinstance(value, dict):
            return {
                item_key: cls._alias_source_refs(
                    item,
                    ref_to_alias,
                    key=item_key,
                )
                for item_key, item in value.items()
            }
        if isinstance(value, list):
            if key == "source_refs":
                return [ref_to_alias.get(str(item), str(item)) for item in value]
            return [cls._alias_source_refs(item, ref_to_alias) for item in value]
        return value

    @staticmethod
    def _semantic_digest(value: Any) -> str:
        raw = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    @classmethod
    def _item_key(cls, collection: str, item: Mapping[str, Any]) -> str:
        if collection == "events":
            return str(
                item.get("existing_event_id")
                or "new_" + cls._semantic_digest(item)[:32]
            )
        if collection == "cognitions":
            old_ids = ",".join(value["cognition_id"] for value in item["old_refs"])
            new_ids = ",".join(
                value["payload"]["cognition_id"] for value in item["outputs"]
            )
            return f"{item['operation']}:{old_ids}:{new_ids}"
        if collection == "relationships":
            return str(item.get("person_id") or item["candidate_id"])
        if collection == "temporary_knowledge":
            return str(item["knowledge_id"])
        if collection == "organizations":
            return str(item["organization_id"])
        if collection == "organization_memberships":
            identity = item["person_channel_identity"]
            return f"{item['organization_id']}:{identity['key']}:{identity['value']}"
        if collection == "journals":
            return str(item["journal_id"])
        raise ValueError("xingshi.formal.stage_collection_invalid")

    def _reflection(
        self, arguments: dict[str, Any], context: ToolExecutionContext
    ) -> dict[str, Any]:
        action = arguments.get("action")
        if action not in {"overview", "read", "submit", "remove"}:
            raise ValueError("xingshi.formal.reflection_action_invalid")
        store, beichen_run_id, metadata, state = self._bound(context)
        if action == "overview":
            if set(arguments) != {"action"}:
                raise ValueError("xingshi.formal.reflection_arguments_invalid")
            return self._reflection_overview(state)
        if action == "read":
            if set(arguments) - {"action", "page"}:
                raise ValueError("xingshi.formal.reflection_arguments_invalid")
            page = arguments.get("page")
            if page is None:
                return self._reflection_read_context(state)
            if isinstance(page, bool) or not isinstance(page, int) or page < 0:
                raise ValueError("xingshi.formal.reflection_page_invalid")
            pages = self._reflection_pages(state)
            if page >= len(pages):
                raise ValueError("xingshi.formal.reflection_page_invalid")
            return {
                "page": page,
                "content": self._visible_reflection_value(pages[page]),
            }
        if action == "remove":
            if set(arguments) != {"action"}:
                raise ValueError("xingshi.formal.reflection_arguments_invalid")

            reflection_context = self._reflection_context(state)

            def remove(current: dict[str, Any]) -> dict[str, Any]:
                self._carry_reflection_context(current, reflection_context)
                current["reflection_draft"] = None
                return current

            store.mutate_formal_task_state(beichen_run_id, metadata, remove)
            return {"removed": True, "draft": None}

        if "page" in arguments:
            raise ValueError("xingshi.formal.reflection_arguments_invalid")
        draft = self._validate_reflection_draft(arguments, state)
        reflection_context = self._reflection_context(state)

        def submit(current: dict[str, Any]) -> dict[str, Any]:
            self._carry_reflection_context(current, reflection_context)
            current["reflection_draft"] = draft
            return current

        next_state = store.mutate_formal_task_state(beichen_run_id, metadata, submit)
        return {
            "submitted": True,
            "eligibility": self._reflection_eligibility(
                self._reflection_context(next_state)
            ),
            "draft": self._visible_draft(next_state.get("reflection_draft")),
        }

    @staticmethod
    def _reflection_context(state: Mapping[str, Any]) -> Mapping[str, Any] | None:
        for key in _REFLECTION_CONTEXT_KEYS:
            value = state.get(key)
            if isinstance(value, Mapping):
                return value
        return None

    @classmethod
    def _carry_reflection_context(
        cls,
        state: dict[str, Any],
        context: Mapping[str, Any] | None,
    ) -> None:
        if cls._reflection_context(state) is None and isinstance(context, Mapping):
            state["reflection_context"] = json.loads(
                json.dumps(context, ensure_ascii=False)
            )

    @classmethod
    def _reflection_eligibility(cls, context: Mapping[str, Any] | None) -> str:
        if not isinstance(context, Mapping):
            return "evidence_unavailable"
        for key in ("eligibility", "status"):
            value = context.get(key)
            if isinstance(value, str):
                normalized = value.strip().lower()
                aliases = {
                    "blank": "empty",
                    "empty_target": "empty",
                    "not_due": "not_mature",
                    "not_matured": "not_mature",
                    "reviewed": "already_reviewed",
                    "unavailable": "evidence_unavailable",
                    "eligible": "due",
                    "mature": "due",
                }
                normalized = aliases.get(normalized, normalized)
                if normalized in _REFLECTION_ELIGIBILITIES:
                    return normalized
        preview = context.get("preview")
        if isinstance(preview, Mapping):
            nested = cls._reflection_eligibility(preview)
            if nested != "evidence_unavailable":
                return nested
        if context.get("evidence_available") is False:
            return "evidence_unavailable"
        if context.get("already_reviewed") is True:
            return "already_reviewed"
        if context.get("blank") is True:
            return "empty"
        if context.get("due") is True or context.get("mature_strictly_over_7d") is True:
            return "due"
        if context:
            return "not_mature"
        return "evidence_unavailable"

    @classmethod
    def _visible_reflection_value(cls, value: Any, key: str | None = None) -> Any:
        del key
        if isinstance(value, Mapping):
            visible: dict[str, Any] = {}
            for item_key, item in value.items():
                normalized = str(item_key).lower()
                if (
                    normalized in _REFLECTION_TECHNICAL_KEYS
                    or normalized.endswith("_sha256")
                    or normalized.endswith("_revision")
                    or normalized
                    in {
                        "beichen_run_id",
                        "formal_job_id",
                        "formal_run_id",
                        "formal_step_id",
                        "execution_id",
                        "target_revision",
                        "revision",
                    }
                ):
                    continue
                visible[str(item_key)] = cls._visible_reflection_value(item)
            return visible
        if isinstance(value, list):
            return [cls._visible_reflection_value(item) for item in value]
        return value

    @classmethod
    def _reflection_pages(cls, state: Mapping[str, Any]) -> list[Any]:
        context = cls._reflection_context(state) or {}
        candidates: list[Any] = []
        for key in ("evidence_pages", "pages", "read_pages"):
            value = context.get(key)
            if isinstance(value, list):
                candidates = value
                break
        if not candidates:
            for key in ("reflection_evidence_pages", "reflection_pages"):
                value = state.get(key)
                if isinstance(value, list):
                    candidates = value
                    break
        evidence = context.get("evidence")
        if not candidates and isinstance(evidence, Mapping):
            for key in ("pages", "batches", "records"):
                value = evidence.get(key)
                if isinstance(value, list):
                    candidates = value
                    break
        return list(candidates)

    @classmethod
    def _reflection_target(
        cls, context: Mapping[str, Any] | None
    ) -> dict[str, Any] | None:
        if not isinstance(context, Mapping):
            return None
        target = context.get("target")
        if not isinstance(target, Mapping):
            preview = context.get("preview")
            target = preview.get("target") if isinstance(preview, Mapping) else None
        if not isinstance(target, Mapping):
            return None
        return cls._visible_reflection_value(target)

    @classmethod
    def _visible_draft(cls, draft: Any) -> dict[str, Any] | None:
        if not isinstance(draft, Mapping):
            return None
        return cls._visible_reflection_value(draft)

    @classmethod
    def _reflection_overview(cls, state: Mapping[str, Any]) -> dict[str, Any]:
        context = cls._reflection_context(state)
        eligibility = cls._reflection_eligibility(context)
        return {
            "available": eligibility != "evidence_unavailable",
            "eligibility": eligibility,
            "target": cls._reflection_target(context),
            "draft": cls._visible_draft(state.get("reflection_draft")),
        }

    @classmethod
    def _reflection_read_context(cls, state: Mapping[str, Any]) -> dict[str, Any]:
        context = cls._reflection_context(state)
        return {
            "eligibility": cls._reflection_eligibility(context),
            "target": cls._reflection_target(context),
            "draft": cls._visible_draft(state.get("reflection_draft")),
        }

    @classmethod
    def _validate_reflection_draft(
        cls, arguments: Mapping[str, Any], state: Mapping[str, Any]
    ) -> dict[str, Any]:
        allowed = {
            "action",
            "disposition",
            "score",
            "rationale",
            "thought",
            "reference_content",
            "reference_reason",
            "work_mode_id",
            "replacement_utf8",
        }
        if set(arguments) - allowed:
            raise ValueError("xingshi.formal.reflection_arguments_invalid")
        disposition = arguments.get("disposition")
        if (
            not isinstance(disposition, str)
            or disposition not in _REFLECTION_DISPOSITIONS
        ):
            raise ValueError("xingshi.formal.reflection_disposition_invalid")

        def text_field(
            key: str, *, required: bool = False, max_length: int
        ) -> str | None:
            raw = arguments.get(key)
            if raw is None:
                if required:
                    raise ValueError(f"xingshi.formal.reflection_{key}_required")
                return None
            if not isinstance(raw, str):
                raise ValueError(f"xingshi.formal.reflection_{key}_invalid")
            value = raw.strip()
            if not value or len(value.encode("utf-8")) > max_length:
                if required:
                    raise ValueError(f"xingshi.formal.reflection_{key}_required")
                raise ValueError(f"xingshi.formal.reflection_{key}_invalid")
            return value

        rationale = text_field("rationale", required=True, max_length=16_384)
        thought = text_field("thought", max_length=16_384)
        reference_content = text_field(
            "reference_content",
            required=disposition == "update_reference",
            max_length=16_384,
        )
        reference_reason = text_field("reference_reason", max_length=4_096)
        raw_work_mode_id = arguments.get("work_mode_id")
        if raw_work_mode_id is None:
            work_mode_id = None
            if disposition == "replace_work_mode_prompt":
                raise ValueError("xingshi.formal.reflection_work_mode_id_required")
        elif (
            isinstance(raw_work_mode_id, bool)
            or not isinstance(raw_work_mode_id, int)
            or not 1 <= raw_work_mode_id <= 65_535
        ):
            raise ValueError("xingshi.formal.reflection_work_mode_id_invalid")
        else:
            work_mode_id = raw_work_mode_id
        replacement_utf8 = text_field(
            "replacement_utf8",
            required=disposition
            in {
                "replace_persona_prompt",
                "replace_work_mode_prompt",
            },
            max_length=262_144,
        )
        score = arguments.get("score")
        if score is not None and (
            isinstance(score, bool)
            or not isinstance(score, int)
            or not 1 <= score <= 10
        ):
            raise ValueError("xingshi.formal.reflection_score_invalid")

        fields = {
            "reference_content": reference_content,
            "reference_reason": reference_reason,
            "work_mode_id": work_mode_id,
            "replacement_utf8": replacement_utf8,
        }
        if disposition == "no_change" and any(
            value is not None for value in fields.values()
        ):
            raise ValueError("xingshi.formal.reflection_fields_invalid")
        if disposition == "update_reference" and any(
            fields[key] is not None for key in ("work_mode_id", "replacement_utf8")
        ):
            raise ValueError("xingshi.formal.reflection_fields_invalid")
        if disposition == "replace_persona_prompt" and any(
            fields[key] is not None
            for key in ("reference_content", "reference_reason", "work_mode_id")
        ):
            raise ValueError("xingshi.formal.reflection_fields_invalid")
        if disposition == "replace_work_mode_prompt" and any(
            fields[key] is not None for key in ("reference_content", "reference_reason")
        ):
            raise ValueError("xingshi.formal.reflection_fields_invalid")

        draft: dict[str, Any] = {
            "schema_version": 1,
            "disposition": disposition,
            "rationale": rationale,
        }
        if score is not None:
            draft["score"] = score
        for key, value in fields.items():
            if value is not None:
                draft[key] = value
        if thought is not None:
            draft["thought"] = thought
        return draft

    @classmethod
    def _validate_stored_reflection_draft(
        cls, state: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        draft = state.get("reflection_draft")
        if draft is None:
            return None
        if not isinstance(draft, Mapping):
            raise ValueError("xingshi.formal.reflection_draft_invalid")
        form = dict(draft)
        if form.pop("schema_version", None) != 1 or "action" in form:
            raise ValueError("xingshi.formal.reflection_draft_invalid")
        form = {"action": "submit", **form}
        try:
            return cls._validate_reflection_draft(form, state)
        except ValueError as exc:
            raise ValueError("xingshi.formal.reflection_draft_invalid") from exc

    @classmethod
    def _validate_reflection_for_finish(cls, state: Mapping[str, Any]) -> None:
        context = cls._reflection_context(state)
        if context is None:
            return
        eligibility = cls._reflection_eligibility(context)
        draft = cls._validate_stored_reflection_draft(state)
        if eligibility == "evidence_unavailable":
            raise ValueError("xingshi.formal.reflection_context_unavailable")
        if eligibility == "due" and draft is None:
            raise ValueError("xingshi.formal.required_reflection_missing")

    @classmethod
    def _bound_reflection_draft(cls, state: Mapping[str, Any]) -> dict[str, Any] | None:
        draft = cls._validate_stored_reflection_draft(state)
        if draft is None:
            return None
        context = cls._reflection_context(state)
        if not isinstance(context, Mapping):
            raise ValueError("xingshi.formal.reflection_context_unavailable")
        preview = context.get("preview")
        if not isinstance(preview, Mapping):
            raise ValueError("xingshi.formal.reflection_context_unavailable")
        preview_receipt = preview.get("preview_receipt_sha256")
        if not isinstance(preview_receipt, str) or not preview_receipt:
            raise ValueError("xingshi.formal.reflection_context_unavailable")
        bound = dict(draft)
        bound["preview_receipt_sha256"] = preview_receipt
        evidence_coverage = context.get("evidence_coverage_sha256")
        if evidence_coverage is not None:
            bound["evidence_coverage_sha256"] = evidence_coverage
        return bound

    def _review(
        self, arguments: dict[str, Any], context: ToolExecutionContext
    ) -> dict[str, Any]:
        if arguments:
            raise ValueError("xingshi.formal.review_arguments_invalid")
        store, _, _, state = self._bound(context)
        reading_view = self._reading_workset(store, state)["reading_view"]
        self._validate_membership_dependencies(state, reading_view)
        _, ref_to_alias = self._aliases(reading_view)
        finish = state.get("finish")
        result: dict[str, Any] = {
            "finished": isinstance(finish, Mapping),
            "counts": self._staged_counts(state),
            "staged": self._alias_source_refs(
                self._staged_lists(state),
                ref_to_alias,
            ),
        }
        if isinstance(finish, Mapping):
            result["decision"] = finish.get("decision")
        return result

    def _finish(
        self, arguments: dict[str, Any], context: ToolExecutionContext
    ) -> dict[str, Any]:
        if arguments:
            raise ValueError("xingshi.formal.finish_arguments_invalid")
        store, beichen_run_id, metadata, bound_state = self._bound(context)
        reflection_context = self._reflection_context(bound_state)

        def finish(current: dict[str, Any]) -> dict[str, Any]:
            self._carry_reflection_context(current, reflection_context)
            self._validate_reflection_for_finish(current)
            reading_view = self._reading_workset(store, current)["reading_view"]
            self._validate_membership_dependencies(current, reading_view)
            task_kind = XingshiFormalTaskKind(
                str(current["binding"]["formal_task_kind"])
            )
            if (
                task_kind
                in {
                    XingshiFormalTaskKind.WEEKLY_JOURNAL,
                    XingshiFormalTaskKind.MONTHLY_JOURNAL,
                    XingshiFormalTaskKind.YEARLY_JOURNAL,
                }
                and len(current["staged"]["journals"]) != 1
            ):
                raise ValueError("xingshi.formal.required_journal_missing")
            count = sum(self._staged_counts(current).values())
            decision = "noop" if count == 0 else "completed"
            proposal = self._proposal(current, store)
            current["finish"] = {
                "decision": decision,
                "proposal": proposal,
            }
            return current

        state = store.finish_formal_task_state(beichen_run_id, metadata, finish)
        return {
            "finished": True,
            "decision": state["finish"]["decision"],
            "counts": self._staged_counts(state),
        }

    def _proposal(
        self,
        state: Mapping[str, Any],
        store: _FormalArtifactStore,
    ) -> dict[str, Any]:
        staged = self._staged_lists(state)
        cognitions: list[XingshiCognitionProposal] = []
        revisions: list[XingshiCognitionRevisionProposal] = []
        for staged_operation in staged["cognitions"]:
            kind = staged_operation["operation"]
            old_refs = [
                XingshiCognitionOldRef.model_validate(value)
                for value in staged_operation["old_refs"]
            ]
            outputs = [
                XingshiCognitionProposal.model_validate(value)
                for value in staged_operation["outputs"]
            ]
            operation_digest = _sha256_json(staged_operation)
            candidate_id = f"direct_{operation_digest[:32]}"
            judgment = staged_operation["judgment"]
            reasoning = staged_operation.get("reasoning")
            old_ids = [value.cognition_id for value in old_refs]
            if not outputs:
                revisions.append(
                    XingshiCognitionRevisionProposal(
                        revision_id=f"revision_{operation_digest[:32]}",
                        candidate_id=candidate_id,
                        new_cognition=None,
                        all_old_refs=old_refs,
                        model_judgment=judgment,
                        model_reasoning=reasoning,
                        operations=[
                            XingshiCognitionOperation(
                                operation_id=f"operation_{operation_digest[:32]}",
                                kind=kind,
                                old_cognition_ids=old_ids,
                                note=judgment,
                            )
                        ],
                    )
                )
                continue
            for ordinal, cognition in enumerate(outputs):
                payload = cognition.payload
                digest = _sha256_json(
                    {
                        "operation": staged_operation,
                        "output_ordinal": ordinal,
                    }
                )
                cognitions.append(cognition)
                revisions.append(
                    XingshiCognitionRevisionProposal(
                        revision_id=f"revision_{digest[:32]}",
                        candidate_id=candidate_id,
                        new_cognition=XingshiCognitionPayload.model_validate(payload),
                        all_old_refs=old_refs,
                        model_judgment=judgment,
                        model_reasoning=reasoning,
                        operations=[
                            XingshiCognitionOperation(
                                operation_id=f"operation_{digest[:32]}",
                                kind=kind,
                                old_cognition_ids=old_ids,
                                note=judgment,
                            )
                        ],
                    )
                )
        binding = state["binding"]
        envelope_payload = {
            "schema_version": 1,
            "proposal_mode": "task_bound_direct",
            "run_id": binding["formal_run_id"],
            "step_id": binding["formal_step_id"],
            "source_manifest_sha256": binding["formal_source_manifest_sha256"],
            "events": staged["events"],
            "cognitions": [
                item.model_dump(mode="json", exclude_none=True) for item in cognitions
            ],
            "cognition_revisions": [
                item.model_dump(mode="json", exclude_none=True) for item in revisions
            ],
            "relationships": staged["relationships"],
            "temporary_knowledge": staged["temporary_knowledge"],
            "organizations": staged["organizations"],
            "organization_memberships": staged["organization_memberships"],
            "journals": staged["journals"],
            "self_reflection": self._bound_reflection_draft(state),
        }
        envelope = XingshiFormalProposalEnvelope.model_validate(envelope_payload)
        reading_view = self._reading_workset(store, state)["reading_view"]
        target = reading_view.get("target_journal_binding")
        if envelope.journals and isinstance(target, dict):
            envelope = _normalize_target_journal_source_refs(
                envelope,
                XingshiTargetJournalBinding.model_validate(target),
            )
        proposal = envelope.model_dump(mode="json", exclude_none=True)
        reflection = proposal.get("self_reflection")
        if isinstance(reflection, dict):
            # The current wire form omits semantic fields the model did not fill.
            proposal["self_reflection"] = {
                key: value for key, value in reflection.items() if value is not None
            }
        else:
            # The host wire contract deliberately requires an explicit null so
            # missing reflection data cannot be confused with an older schema.
            proposal["self_reflection"] = None
        return proposal

    @staticmethod
    def _staged_counts(state: Mapping[str, Any]) -> dict[str, int]:
        return {collection: len(items) for collection, items in state["staged"].items()}

    @staticmethod
    def _staged_lists(state: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
        return {
            collection: [items[key] for key in sorted(items)]
            for collection, items in state["staged"].items()
        }

    @staticmethod
    def _cap(
        capability_id: str,
        llm_name: str,
        description: str,
        properties: dict[str, Any],
        callback: Callable[[dict[str, Any], ToolExecutionContext], Any],
        *,
        required: tuple[str, ...] = (),
        side_effect: CapabilitySideEffect = CapabilitySideEffect.READ,
        strict: bool = True,
        input_schema: dict[str, Any] | None = None,
    ) -> CapabilityRegistration:
        return CapabilityRegistration(
            definition=CapabilityDefinition(
                capability_id=capability_id,
                llm_name=llm_name,
                description=description,
                input_schema=input_schema
                or {
                    "type": "object",
                    "properties": properties,
                    "required": list(required),
                    "additionalProperties": False,
                },
                output_schema={"type": "object"},
                strict=strict,
                side_effect=side_effect,
                allowed_control_modes=(ControlMode.WORKSPACE, ControlMode.PROJECT),
            ),
            handler=_Handler(callback),
        )


__all__ = ["XingshiFormalTaskCapabilityProvider"]
