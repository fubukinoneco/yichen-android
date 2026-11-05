"""Android-only admission of original, privileged organizer revisions.

Rust formal_memory_maintenance.rs retains the immutable M01 final snapshot
while replacing zones. Python's original OrganizerInput validator assumes an
initial projection. These local types preserve the exact wire representation;
only that initial-only comparison has a revision-aware alternative. Every
alternative is checked against the real SQLite ancestry inside a host-owned
authenticated transaction. No caller flag, vendor patch or global replacement
can authorize a different organizer input.
"""
from __future__ import annotations

import hashlib
import json
import re
from types import FunctionType

from pydantic import Field, ValidationError, ValidationInfo, model_validator

from core.beichen_hub.xingshi_graph import formal_analysis as original
from xingshi_contracts import (
    XingshiError, XingshiIntegrityError, XingshiInvalidRequest, canonical_bytes,
    hash_without_field,
)
from mobile_memory_presentation import PRESENTATION_VERSION, present_memory, response_error_indexes
from mobile_memory_excerpt import (
    COMPRESSED_MEMORY_PRESENTATION_VERSION, excerpt_metadata,
    presentation_text as _preview_text,
)
from xingshi_projection import public_timestamp
from mobile_formal_diagnostics import emit_formal_diagnostic, xingshi_detail_debug_enabled
from mobile_formal_relationship_contract import freeze_relationship_subjects


_CAPACITY_ERRORS = frozenset(("xingshi.formal.memory_source_record_too_large",
    "xingshi.formal.version_exceeds_batch_budget"))


def _complete_item_fits(item):
    from mobile_evidence_batches import build_evidence_batches
    if original._formal_memory_p0_item_bytes(item) > original.MAX_FORMAL_MEMORY_P0_PROJECTION_BYTES:
        return False
    batches = build_evidence_batches([item], tier="p0")
    return (len(batches) == 1 and original._stored_evidence_batch_bytes(batches[0])
        <= original.MAX_FORMAL_EVIDENCE_BATCH_STORED_BYTES)


def _capacity_presentation(item, member):
    """Compress only a verified policy-filtered presentation, never stored M01."""
    if _complete_item_fits(item):
        return item
    value = item["value"]
    body_key, text, text_format = _preview_text(value)
    locator = original._formal_memory_v3_locator(member)
    base = {key: value[key] for key in ("sequence", "revision", "time", "channel", "memory_type",
        "status", "subject", "presentation") if key in value}
    # Large relations/context remain in the immutable source, not the preview.
    locator_visible = {"origin_m01_seq": locator["origin_m01_seq"],
        "information_id": locator["origin_m01_information_id"], "path": locator["path"]}
    omitted_fields = sorted(set(value) - set(base) - {body_key})
    proof = {"version": COMPRESSED_MEMORY_PRESENTATION_VERSION, "original_locator": locator,
        "input_revision": member.organizer_input.input_revision,
        "filtered_item_sha256": original._sha256_json(item), "filtered_text_format": text_format,
        "span_domain": "policy_filtered_model_text", "filtered_text_chars": len(text),
        "filtered_text_utf8_bytes": len(text.encode("utf-8")), "omitted_fields": omitted_fields}
    budget = 4096
    while True:
        excerpt, metadata, spans = excerpt_metadata(text, budget)
        compressed = {**base, body_key or "summary": excerpt,
            "compression": {**metadata,
                "lookup": {"dataset": "formal_memory", "record_id": member.canonical_memory_id,
                    "modified_at": public_timestamp(member.organizer_input.input_revision)},
                "source_position": locator_visible},
            "_validation_compression": {**proof, "presented_spans": spans}}
        candidate = {**item, "value": compressed}
        if _complete_item_fits(candidate):
            return candidate
        if budget == 0:
            raise ValueError("xingshi.formal.memory_source_record_too_large")
        budget //= 2


class _OrganizerAuthority:
    """A transaction-local proof reader, never an RPC/renderer credential."""
    def __init__(self, business, connection, scope):
        self.business, self.connection, self.scope = business, connection, scope
        self._context = business._verification_context(connection, scope)
        self._epoch = None if self._context is None else self._context["epoch"]
        self.verified_memories = set()
        self.inputs = {}

    def verify(self, value):
        if (self.connection is not self.business.database._connection or not self.connection.in_transaction):
            raise XingshiIntegrityError("xingshi.formal.maintained_authority_mismatch")
        context = self.business._verification_context(self.connection, self.scope)
        if self._context is not None and context is not self._context:
            raise XingshiIntegrityError("xingshi.formal.maintained_authority_mismatch")
        # Only an owned transaction is reusable. Writes and DDL invalidate all
        # lineage proofs; raw connection callers retain full per-use validation.
        epoch = None if context is None else context["epoch"]
        if context is None or epoch != self._epoch:
            self.verified_memories.clear()
            self.inputs.clear()
            self._epoch = epoch
        memory_id, revision = value["canonical_memory_id"], value["input_revision"]
        key = (memory_id, revision)
        if key not in self.inputs:
            if memory_id not in self.verified_memories:
                self.business.memory_store._read_verified(
                    self.connection, self.scope.workspace_id, memory_id)
                self.verified_memories.add(memory_id)
            row = self.connection.execute("""SELECT input.*,
                memory.final_standard_information_json,
                memory.origin_m01_seq AS memory_origin_m01_seq
                FROM formal_memory_organizer_inputs input
                JOIN formal_memory_records memory ON memory.workspace_id=input.workspace_id
                    AND memory.canonical_memory_id=input.canonical_memory_id
                WHERE input.workspace_id=? AND input.canonical_memory_id=?
                    AND input.input_revision=?""",
                (self.scope.workspace_id, memory_id, revision)).fetchone()
            if row is None:
                raise XingshiIntegrityError("xingshi.formal.maintained_input_missing")
            stored_input = self.business.memory_store._storage_input(self.connection,
                self.scope.workspace_id, memory_id, revision, row["organizer_input_json"])
            stored_snapshot = self.business.memory_store._storage_snapshot(self.connection,
                self.scope.workspace_id, memory_id, row["memory_origin_m01_seq"],
                row["final_standard_information_json"])
            expected = {**json.loads(stored_input),
                "final_standard_information": json.loads(stored_snapshot)}
            if (row["origin_kind"] not in {"initial", "human_revision", "error_replacement"}
                    or row["memory_revision"] != revision
                    or (row["origin_kind"] == "initial") != (row["origin_m01_seq"] is not None)
                    or row["organizer_input_sha256"] != expected.get("input_sha256")
                    or hash_without_field(expected, "input_sha256", self.business._canonical)
                        != row["organizer_input_sha256"]):
                raise XingshiIntegrityError("xingshi.formal.maintained_input_index_mismatch")
            member = {field: row[field] for field in ("organizer_input_seq", "canonical_memory_id",
                "memory_revision", "origin_kind", "origin_m01_seq", "organizer_input_sha256")}
            self.inputs[key] = (expected, row["origin_kind"], member)
        expected, origin_kind, _ = self.inputs[key]
        if value != expected:
            raise XingshiIntegrityError("xingshi.formal.maintained_input_changed")
        return origin_kind

    def verify_member(self, value):
        self.verify(value["organizer_input"])
        key = (value["canonical_memory_id"], value["organizer_input"]["input_revision"])
        expected = self.inputs[key][2]
        if any(value[field] != expected[field] for field in expected):
            raise XingshiIntegrityError("xingshi.formal.maintained_member_changed")

    def has_initial_storage_body_view(self, value):
        """Only a verified original M01 policy can transform an initial body."""
        if self.verify(value) != "initial":
            return False
        key = (value["canonical_memory_id"], value["input_revision"])
        expected = self.inputs[key][0]
        if expected["final_standard_information"].get("content") == expected["zones"]["body_parts"]:
            return False
        # verify() has already proved the real source envelope, raw snapshot,
        # derived zones and input SHA under this same owned transaction.
        row = self.connection.execute("SELECT evidence_json FROM formal_memory_m01_segment_sources WHERE workspace_id=? AND origin_m01_seq=?",
            (self.scope.workspace_id, expected["origin_m01_seq"])).fetchone()
        if row is None:
            return False
        from mobile_information_journal import storage_policy
        policy = storage_policy(json.loads(row["evidence_json"]))
        return policy.get("tool_summary") is True or bool(policy.get("filtered_response_errors"))

    def verify_yearly_sources(self, value):
        if self.connection is not self.business.database._connection or not self.connection.in_transaction:
            raise XingshiIntegrityError("xingshi.formal.maintained_authority_mismatch")
        self.business._authorize(self.scope, "read")
        self.business.memory_store._binding(self.connection, self.scope)
        run = self.business._run(self.connection, self.scope, value["run_id"])
        if (value["workspace_id"] != self.scope.workspace_id or run["task_kind"] != "yearly_journal"
                or value["task_kind"] != run["task_kind"] or value["period_key"] != run["period_key"]):
            raise XingshiIntegrityError("xingshi.formal.yearly_source_authority_mismatch")
        frozen = self.connection.execute("SELECT bundle_json FROM formal_run_input_manifests WHERE workspace_id=? AND run_id=?",
            (self.scope.workspace_id, run["run_id"])).fetchone()
        if frozen is not None:
            if json.loads(frozen["bundle_json"]) != value:
                raise XingshiIntegrityError("xingshi.formal.yearly_frozen_source_changed")
            return "frozen"
        if not _previous_year_source_periods(value["period_key"], value["source_monthly_period_keys"]):
            raise XingshiIntegrityError("xingshi.formal.yearly_new_source_not_previous_year")
        from xingshi_business_contracts import normalize_selection
        selection, _, _ = normalize_selection(run.get("source_selection"), run)
        if value.get("source_selection") != selection:
            raise XingshiIntegrityError("xingshi.formal.yearly_source_selection_changed")
        if value["target_journal_binding"] != self.business._target(self.connection, self.scope, run):
            raise XingshiIntegrityError("xingshi.formal.yearly_target_changed")
        journals, commits, receipts = [], [], []
        for period in value["source_monthly_period_keys"]:
            proven = self.business._receipted_period(self.connection, self.scope, period, "monthly")
            if proven is None:
                raise XingshiIntegrityError("xingshi.formal.yearly_monthly_source_missing")
            _, (journal, commit, receipt) = proven
            if journal is not None:
                journals.append(journal)
            if commit is not None:
                commits.append(commit)
            receipts.append(receipt)
        if (value["journals"] != sorted(journals, key=lambda item: (item["kind"], item["period_start"], item["journal_id"]))
                or value["commit_receipts"] != sorted(commits, key=lambda item: item["commit_id"])
                or value["run_receipts"] != sorted(receipts, key=lambda item: item["run_id"])):
            raise XingshiIntegrityError("xingshi.formal.yearly_source_receipt_changed")
        return "current"


def organizer_authority(business, connection, scope):
    context = business._verification_context(connection, scope)
    if context is None:
        return _OrganizerAuthority(business, connection, scope)
    authority = context["authorities"].get(scope)
    if authority is None:
        authority = _OrganizerAuthority(business, connection, scope)
        context["authorities"][scope] = authority
    return authority


class MobileOrganizerInput(original.XingshiFormalMemoryOrganizerInput):
    @model_validator(mode="after")
    def validate_integrity(self, info: ValidationInfo):
        authority = info.context.get("organizer_authority") if isinstance(info.context, dict) else None
        value = self.model_dump(mode="json")
        origin_kind = authority.verify(value) if isinstance(authority, _OrganizerAuthority) else None
        if origin_kind == "initial" and authority.has_initial_storage_body_view(value):
            # The original body equality is the only changed initial invariant.
            final_path, final_actor = self.final_standard_information.get("path"), self.final_standard_information.get("actor")
            if (self.zones.canonical_memory_id != self.canonical_memory_id
                    or self.final_standard_information.get("schema_name") != "beichen.final_standard_information"
                    or not isinstance(final_path, dict) or final_path != self.zones.path.model_dump(mode="json")
                    or not isinstance(final_actor, dict) or final_actor != self.zones.source_identity.actor):
                raise ValueError("formal-memory organizer input is invalid")
            return self
        if origin_kind not in {"human_revision", "error_replacement"}:
            return super().validate_integrity()
        if (self.zones.canonical_memory_id != self.canonical_memory_id
                or self.final_standard_information.get("schema_name")
                    != "beichen.final_standard_information"):
            raise ValueError("formal-memory organizer input is invalid")
        return self


class MobileManifestMember(original.XingshiFormalOrganizerInputManifestMember):
    organizer_input: MobileOrganizerInput

    @model_validator(mode="after")
    def validate_integrity(self, info: ValidationInfo):
        super().validate_integrity()
        authority = info.context.get("organizer_authority") if isinstance(info.context, dict) else None
        if isinstance(authority, _OrganizerAuthority):
            authority.verify_member(self.model_dump(mode="json"))
        return self


class MobileManifest(original.XingshiFormalOrganizerInputManifest):
    members: list[MobileManifestMember] = Field(max_length=100_000)


class MobileMemoryBundle(original.XingshiFormalMemorySourceBundle):
    organizer_input_manifest: MobileManifest

    @model_validator(mode="after")
    def validate_integrity(self, info: ValidationInfo):
        super().validate_integrity()
        authority = info.context.get("organizer_authority") if isinstance(info.context, dict) else None
        if isinstance(authority, _OrganizerAuthority) and self.workspace_id != authority.scope.workspace_id:
            raise XingshiIntegrityError("xingshi.formal.maintained_workspace_mismatch")
        return self


class MobilePrepareMemoryBundle(original.XingshiFormalPrepareMemoryBundle):
    frozen_bundle: MobileMemoryBundle


def _previous_year_source_periods(target_year, periods):
    try:
        year = int(target_year)
    except (TypeError, ValueError):
        return False
    return year > 1 and original._valid_yearly_source_periods(f"{year - 1:04d}", periods)


def _yearly_source_function(function, *, coverage=None):
    if function.__globals__.get("_valid_yearly_source_periods") is not original._valid_yearly_source_periods:
        raise RuntimeError("xingshi.formal.yearly_validator_binding_changed")
    namespace = {**function.__globals__, "_valid_yearly_source_periods": _previous_year_source_periods}
    if coverage is not None:
        if function.__globals__.get("host_business_source_coverage_sha256") is not original.host_business_source_coverage_sha256:
            raise RuntimeError("xingshi.formal.yearly_coverage_binding_changed")
        namespace["host_business_source_coverage_sha256"] = coverage
    cloned = FunctionType(function.__code__, namespace, function.__name__, function.__defaults__, function.__closure__)
    cloned.__kwdefaults__ = function.__kwdefaults__
    return cloned


_PREVIOUS_YEAR_COVERAGE = _yearly_source_function(original.host_business_source_coverage_sha256)
_VALIDATE_PREVIOUS_YEAR_BUNDLE = _yearly_source_function(
    original.XingshiHostBusinessBundleReceipt.validate_integrity, coverage=_PREVIOUS_YEAR_COVERAGE)


def host_source_coverage_sha256(**fields):
    """Original hash code and fields; only the Android source-year shape differs."""
    if (fields.get("task_kind") == "yearly_journal"
            and _previous_year_source_periods(fields.get("period_key"), fields.get("source_monthly_period_keys", []))):
        return _PREVIOUS_YEAR_COVERAGE(**fields)
    return original.host_business_source_coverage_sha256(**fields)


class MobileHostBundle(original.XingshiHostBusinessBundleReceipt):
    formal_memory_source_bundle: MobileMemoryBundle | None = None

    @model_validator(mode="after")
    def validate_integrity(self, info: ValidationInfo):
        if self.task_kind == "yearly_journal":
            authority = info.context.get("organizer_authority") if isinstance(info.context, dict) else None
            if not isinstance(authority, _OrganizerAuthority):
                raise XingshiIntegrityError("xingshi.formal.yearly_source_authority_required")
            authority.verify_yearly_sources(self.model_dump(mode="json"))
            if self.source_monthly_period_keys and _previous_year_source_periods(self.period_key, self.source_monthly_period_keys):
                return _VALIDATE_PREVIOUS_YEAR_BUNDLE(self)
        return super().validate_integrity()


class MobilePrepareHostBundle(original.XingshiFormalPrepareHostBundle):
    frozen_bundle: MobileHostBundle


class MobilePreparePayload(original.XingshiFormalPreparePayload):
    host_business_bundle: MobilePrepareHostBundle | None = None
    formal_memory_source_bundle: MobilePrepareMemoryBundle | None = None


class MobileSubmitPayload(original.XingshiFormalSubmitPayload):
    # A submit binds the full reading-view receipt, not one model source page.
    source_batch_refs: list[str] = Field(default_factory=list, max_length=100_000)
    business_source_bundle: MobileHostBundle | None = None


_MODELS = {
    original.XingshiFormalMemoryOrganizerInput: MobileOrganizerInput,
    original.XingshiFormalOrganizerInputManifestMember: MobileManifestMember,
    original.XingshiFormalOrganizerInputManifest: MobileManifest,
    original.XingshiFormalMemorySourceBundle: MobileMemoryBundle,
    original.XingshiFormalPrepareMemoryBundle: MobilePrepareMemoryBundle,
    original.XingshiHostBusinessBundleReceipt: MobileHostBundle,
    original.XingshiFormalPrepareHostBundle: MobilePrepareHostBundle,
    original.XingshiFormalPreparePayload: MobilePreparePayload,
    original.XingshiFormalSubmitPayload: MobileSubmitPayload,
}


def validate_source_model(model, value, *, business, scope, connection=None, authority=None):
    """Validate using only a host transaction's original ancestry proof."""
    if connection is None:
        with business._transaction(scope, "read", write=False) as db:
            return validate_source_model(model, value, business=business, scope=scope, connection=db)
    authority = authority or organizer_authority(business, connection, scope)
    if (authority.business is not business or authority.connection is not connection
            or authority.scope != scope):
        raise XingshiIntegrityError("xingshi.formal.maintained_authority_mismatch")
    return _MODELS.get(model, model).model_validate_json(
        canonical_bytes(value, business._canonical), strict=True,
        context={"organizer_authority": authority})


def source_dto(model, value, *, business, scope, connection=None, authority=None):
    try:
        return validate_source_model(model, value, business=business, scope=scope,
            connection=connection, authority=authority).model_dump(mode="json")
    except (ValueError, TypeError) as error:
        raise XingshiInvalidRequest("xingshi.formal.invalid_dto") from error


class _InternalOrganizerInput(original.XingshiFormalMemoryOrganizerInput):
    @model_validator(mode="after")
    def validate_integrity(self):
        if (self.zones.canonical_memory_id != self.canonical_memory_id
                or self.final_standard_information.get("schema_name") != "beichen.final_standard_information"):
            raise ValueError("formal-memory organizer input is invalid")
        return self


class _InternalManifestMember(original.XingshiFormalOrganizerInputManifestMember):
    organizer_input: _InternalOrganizerInput


class _InternalManifest(original.XingshiFormalOrganizerInputManifest):
    members: list[_InternalManifestMember] = Field(max_length=100_000)


class _InternalMemoryBundle(original.XingshiFormalMemorySourceBundle):
    organizer_input_manifest: _InternalManifest


class _InternalHostBundle(original.XingshiHostBusinessBundleReceipt):
    formal_memory_source_bundle: _InternalMemoryBundle | None = None

    @model_validator(mode="after")
    def validate_integrity(self):
        if self.task_kind == "yearly_journal" and _previous_year_source_periods(self.period_key, self.source_monthly_period_keys):
            return _VALIDATE_PREVIOUS_YEAR_BUNDLE(self)
        return super().validate_integrity()


class _InternalPrepareMemory(original.XingshiFormalPrepareMemoryBundle):
    frozen_bundle: _InternalMemoryBundle


class _InternalPrepareHost(original.XingshiFormalPrepareHostBundle):
    frozen_bundle: _InternalHostBundle


class _InternalPreparePayload(original.XingshiFormalPreparePayload):
    host_business_bundle: _InternalPrepareHost | None = None
    formal_memory_source_bundle: _InternalPrepareMemory | None = None


class _InternalSubmitPayload(MobileSubmitPayload):
    business_source_bundle: _InternalHostBundle | None = None


def validate_internal_source_model(model, value, *, business, scope, connection=None):
    """Strict DTO fields for the owned frozen transfer, without lineage replay.

    This entry is used only by the authenticated prepare/submit pipeline.
    External source admission and independent maintenance keep source_dto.
    """
    if connection is None:
        with business._transaction(scope, "read", write=False) as db:
            return validate_internal_source_model(model, value, business=business, scope=scope, connection=db)
    if connection is not business.database._connection or not connection.in_transaction:
        raise XingshiIntegrityError("xingshi.formal.maintained_authority_mismatch")
    business._authorize(scope, "read")
    business.memory_store._binding(connection, scope)
    if not isinstance(value, dict):
        raise XingshiInvalidRequest("xingshi.formal.invalid_dto")
    run = business._run(connection, scope, value.get("run_id"))
    for key in ("workspace_id", "task_kind", "period_key", "generation", "source_fingerprint_sha256"):
        if value.get(key) != run.get(key):
            raise XingshiIntegrityError("xingshi.formal.source_transfer_identity_mismatch")
    models = {original.XingshiFormalPreparePayload: _InternalPreparePayload,
        original.XingshiFormalSubmitPayload: _InternalSubmitPayload}
    if model not in models:
        raise XingshiInvalidRequest("xingshi.formal.invalid_dto")
    return models[model].model_validate_json(canonical_bytes(value, business._canonical), strict=True)


def internal_source_dto(model, value, *, business, scope, connection=None):
    try:
        return validate_internal_source_model(model, value, business=business, scope=scope,
            connection=connection).model_dump(mode="json")
    except (ValueError, TypeError) as error:
        raise XingshiInvalidRequest("xingshi.formal.invalid_dto") from error


def frozen_memory_alias(frozen_bundle, reading_view, record, *, source_workspace_id):
    """Match a complete authorized get to one exact already-bound member.

    This is not a read authority. Callers supply an original verified bound
    bundle/view and the real source owner from the host or namespace query.
    Listing previews cannot prove the complete version and deliberately do not
    match. A successful match only returns an alias already in this same view.
    """
    if not all(isinstance(value, dict) for value in (frozen_bundle, reading_view, record)):
        return None
    memory = frozen_bundle if frozen_bundle.get("schema_version") == 3 else frozen_bundle.get("formal_memory_source_bundle")
    if (not isinstance(memory, dict) or source_workspace_id != frozen_bundle.get("workspace_id")
            or source_workspace_id != memory.get("workspace_id")
            or record.get("source_workspace_id", source_workspace_id) != source_workspace_id):
        return None
    record_id = record.get("canonical_memory_id")
    if not isinstance(record_id, str) or record.get("record_id") != record_id:
        return None
    refs = reading_view.get("allowed_source_refs")
    if not isinstance(refs, list) or record_id not in refs:
        return None
    manifest = memory.get("organizer_input_manifest")
    members = manifest.get("members") if isinstance(manifest, dict) else None
    if not isinstance(members, list):
        return None
    matches = []
    for member in members:
        if not isinstance(member, dict) or member.get("canonical_memory_id") != record_id:
            continue
        item = member.get("organizer_input")
        if not isinstance(item, dict) or not isinstance(item.get("zones"), dict):
            continue
        revision = item.get("input_revision")
        if type(revision) is not int or revision != member.get("memory_revision"):
            continue
        if record.get("modified_at") != public_timestamp(revision):
            continue
        expected_origin = {"origin_m01_seq": item.get("origin_m01_seq"),
            "origin_m01_information_id": item.get("information_id"), "origin_m01_final_hash": item.get("final_hash"),
            "origin_m01_journal_content_hash": item.get("journal_content_hash")}
        if any(record.get(key) != value for key, value in expected_origin.items()):
            continue
        zones = item["zones"]
        if (any(record.get(key) != value for key, value in zones.items())
                or record.get("final_standard_information") != item.get("final_standard_information")):
            continue
        matches.append(member)
    if len(matches) != 1:
        return None
    aliases, _ = original._source_ref_alias_maps(refs)
    return aliases.get(record_id)


class _ProjectionReceiptCollector:
    """Original content-addressed descriptor calculation without file writes."""
    def save_evidence_batch(self, batch):
        raw = original._canonical_json(batch).encode("utf-8")
        if len(raw) > original.MAX_FORMAL_EVIDENCE_BATCH_STORED_BYTES:
            raise ValueError("xingshi.formal.evidence_batch_too_large")
        digest = hashlib.sha256(raw).hexdigest()
        return {"batch_ref": "xingshi-formal-batch:" + digest, "batch_sha256": digest,
            "tier": batch["tier"], "ordinal": batch["ordinal"], "stored_bytes": len(raw),
            "record_count": batch["record_count"], "char_count": batch["char_count"],
            "fragments": [{key: fragment[key] for key in (
                "record_id", "fragment_index", "fragment_count", "char_start", "char_end_exclusive", "utf8_bytes")}
                for fragment in batch["fragments"]],
            "memory_refs": list(batch["memory_refs"]), "evidence_refs": list(batch["evidence_refs"])}

    def save_source_manifest(self, manifest):
        return "xingshi-formal-manifest:" + manifest["source_manifest_sha256"], False


def _whole_version_batches(items, batches):
    """Validate each ordered original item, not all revisions of its ID.

    Every item's full JSON, citations, offsets and UTF-8 sizes are proven
    against the fragments before persistence. One version must still fit
    wholly in one batch; a different complete version may use another batch.
    """
    fragments = [(batch["ordinal"], fragment) for batch in batches for fragment in batch["fragments"]]
    offset = 0
    for item in items:
        if offset >= len(fragments):
            raise ValueError("xingshi.formal.incomplete_record_coverage")
        count = fragments[offset][1]["fragment_count"]
        if type(count) is not int or count < 1:
            raise ValueError("xingshi.formal.incomplete_record_coverage")
        selected = fragments[offset:offset + count]
        text = original._canonical_json({"section": item["section"], "value": item["value"]})
        start, parts, ordinals = 0, [], set()
        for index, (ordinal, fragment) in enumerate(selected, 1):
            part = fragment.get("text")
            if (not isinstance(part, str) or fragment["record_id"] != str(item["record_id"])
                    or fragment["fragment_index"] != index or fragment["fragment_count"] != count
                    or fragment["char_start"] != start or fragment["char_end_exclusive"] != start + len(part)
                    or fragment["utf8_bytes"] != len(part.encode("utf-8"))
                    or fragment["memory_refs"] != sorted(set(str(ref) for ref in item["memory_refs"]))
                    or fragment["evidence_refs"] != sorted(set(str(ref) for ref in item["evidence_refs"]))):
                raise ValueError("xingshi.formal.incomplete_record_coverage")
            start += len(part)
            parts.append(part)
            ordinals.add(ordinal)
        if len(selected) != count or "".join(parts) != text:
            raise ValueError("xingshi.formal.incomplete_record_coverage")
        if len(ordinals) != 1:
            raise ValueError("xingshi.formal.memory_source_record_too_large")
        offset += count
    if offset != len(fragments):
        raise ValueError("xingshi.formal.incomplete_record_coverage")


def _build_whole_version_batches(items, *, tier):
    """Keep accepted original packing; repack split versions without larger caps."""
    from mobile_evidence_batches import build_evidence_batches
    batches = build_evidence_batches(items, tier=tier)
    try:
        _whole_version_batches(items, batches)
        return batches
    except ValueError as error:
        if str(error) != "xingshi.formal.memory_source_record_too_large":
            raise
    # A record may fit an empty batch but not the previous record's remainder.
    # Reuse the original fragments, grouping each complete version atomically.
    packed, current = [], []
    for item in items:
        singleton = build_evidence_batches([item], tier=tier)
        if len(singleton) != 1:
            raise ValueError("xingshi.formal.memory_source_record_too_large")
        fragments = singleton[0]["fragments"]
        candidate = original._evidence_batch(tier=tier, ordinal=len(packed) + 1,
            fragments=[*current, *fragments])
        if current and original._stored_evidence_batch_bytes(candidate) > original.MAX_FORMAL_EVIDENCE_BATCH_STORED_BYTES:
            packed.append(original._evidence_batch(tier=tier, ordinal=len(packed) + 1, fragments=current))
            current = []
        candidate = original._evidence_batch(tier=tier, ordinal=len(packed) + 1,
            fragments=[*current, *fragments])
        if original._stored_evidence_batch_bytes(candidate) > original.MAX_FORMAL_EVIDENCE_BATCH_STORED_BYTES:
            raise ValueError("xingshi.formal.memory_source_record_too_large")
        current.extend(fragments)
    if current:
        packed.append(original._evidence_batch(tier=tier, ordinal=len(packed) + 1, fragments=current))
    _whole_version_batches(items, packed)
    return packed


def _response_error_part_indexes(member):
    return response_error_indexes(member.organizer_input.zones.model_dump(mode="json"))


def _primary_presentation_items(members, *, response_errors_as_system, decisions=None, compress_large=False):
    items = []
    for member in members:
        if decisions is not None:
            decision = decisions[member.member_sha256]
            value = original._formal_memory_v3_model_record(member)
            if decision.body_parts:
                value["thought" if decision.reasoning_scope == "reply" else "content"] = original._safe_complete_primary_value(list(decision.body_parts))
            if decision.reasoning_scope or decision.omission_reason or decision.proof:
                value["presentation"] = {"version": PRESENTATION_VERSION,
                    **({"reasoning_scope": decision.reasoning_scope} if decision.reasoning_scope else {}),
                    **({"omission_reason": decision.omission_reason} if decision.omission_reason else {})}
            if decision.reasoning_scope == "unknown":
                value["summary"] = "CoT\u81ea\u52a8\u672a\u5c55\u5f00\uff1b\u8303\u56f4\u672a\u786e\u8ba4\uff0c\u4e0d\u4ee3\u8868\u6b63\u6587\u4e3a\u7a7a\u6216\u5df2\u8bfb\u7406\u89e3\u3002"
            if decision.omission_reason == "typed_response_error":
                value["system_activity"] = {
                    "summary": "\u56de\u590d\u9519\u8bef\u9644\u968f\u4fe1\u606f\u5df2\u8bb0\u5f55\uff1b\u8be6\u60c5\u672a\u5c55\u5f00\u3002",
                    "response_error_part_count": len(_response_error_part_indexes(member))}
            if decision.omission_reason or decision.proof:
                value["_validation_presentation"] = {"version": PRESENTATION_VERSION,
                    "scope": decision.reasoning_scope, "omission_reason": decision.omission_reason, "proof": decision.proof}
            if decision.category == "tool":
                value["tools"] = list(decision.tools)
            item = {"section": "tool_activity" if decision.category == "tool" else "formal_memory_organizer_input",
                "record_id": member.canonical_memory_id, "memory_refs": [member.canonical_memory_id], "evidence_refs": [], "value": value}
            if compress_large:
                item = _capacity_presentation(item, member)
            elif original._formal_memory_p0_item_bytes(item) > original.MAX_FORMAL_MEMORY_P0_PROJECTION_BYTES:
                raise ValueError("xingshi.formal.memory_source_record_too_large")
            items.append(item)
            continue
        errors = _response_error_part_indexes(member) if response_errors_as_system else frozenset()
        if not errors:
            items.extend(original._formal_memory_v3_primary_p0_items([member]))
            continue
        # Only the model presentation changes. The original member, hashes and
        # exact locator remain bound to the complete frozen organizer input.
        value = original._formal_memory_v3_model_record(member)
        value["content"] = original._safe_complete_primary_value([
            part for index, part in enumerate(member.organizer_input.zones.body_parts) if index not in errors])
        value["system_activity"] = {
            "summary": "\u56de\u590d\u9519\u8bef\u9644\u968f\u4fe1\u606f\u5df2\u8bb0\u5f55\uff1b\u8be6\u60c5\u672a\u5c55\u5f00\u3002",
            "response_error_part_count": len(errors)}
        item = {"section": "formal_memory_organizer_input", "record_id": member.canonical_memory_id,
            "memory_refs": [member.canonical_memory_id], "evidence_refs": [], "value": value}
        if original._formal_memory_p0_item_bytes(item) > original.MAX_FORMAL_MEMORY_P0_PROJECTION_BYTES:
            raise ValueError("xingshi.formal.memory_source_record_too_large")
        items.append(item)
    return items


def _classified_members(bundle, *, response_errors_as_system=True, presentation_context=None):
    groups = {"primary": [], "system": [], "tool": []}
    decisions = {} if presentation_context is not None else None
    for member in bundle.organizer_input_manifest.members:
        if decisions is not None:
            decision = present_memory(member.organizer_input.zones.model_dump(mode="json"), **presentation_context)
            decisions[member.member_sha256] = decision
            kind = "primary" if decision.category == "unknown" else decision.category
        else:
            kind = original._formal_memory_v3_projection_class(member)
        errors = _response_error_part_indexes(member) if response_errors_as_system and kind == "primary" else frozenset()
        if errors and len(errors) == len(member.organizer_input.zones.body_parts):
            kind = "system"
        groups[kind].append(member)
    return groups, decisions


def _bounded_presentation(primary, groups, decisions, *, compress_large=False):
    if decisions is None:
        return original._bounded_p0_projection(primary, original._formal_memory_v3_tool_chains(groups["tool"]), activity_hint_is_metadata=True)
    activity = _primary_presentation_items(groups["tool"], response_errors_as_system=True,
        decisions=decisions, compress_large=compress_large)
    items, stats = original._bounded_p0_projection(primary, original._formal_memory_v3_tool_chains(groups["tool"]), activity_hint_is_metadata=True)
    items = [item for item in items if item["record_id"] != "p0tool_activity"] + activity
    # These are bounded action/result metadata, not the omitted CoT, arguments
    # or result payload. Recount the actual deterministic presentation.
    chars = sum(len(original._canonical_json({"section": item["section"], "value": item["value"]})) for item in items)
    stats.update(non_tool_chars=chars, total_chars=chars, tool_chars=0, tool_ratio_micros=0)
    return items, stats


def _prepare_memory_versions(artifacts, payload, *, response_errors_as_system=True, presentation_context=None, compress_large=False):
    """Original bounded projection with checked versions and error summaries."""
    bundle = payload.formal_memory_source_bundle.frozen_bundle
    source_ref = f"xingshi-formal-memory-source:{bundle.bundle_id}:{bundle.bundle_sha256}"
    groups, decisions = _classified_members(bundle, response_errors_as_system=response_errors_as_system, presentation_context=presentation_context)
    indexes = {kind: original._formal_memory_v3_locator_index(members,
        category=kind, source_bundle_ref=source_ref) for kind, members in groups.items()}
    primary = _primary_presentation_items(groups["primary"], response_errors_as_system=response_errors_as_system,
        decisions=decisions, compress_large=compress_large)
    if groups["system"]:
        primary.append({"section": "system_activity", "record_id": "p0system_activity",
            "memory_refs": [], "evidence_refs": [indexes["system"]["index_ref"]],
            "value": {"summary": "\u7cfb\u7edf\u6d3b\u52a8\u5df2\u8bb0\u5f55\uff1b\u6b63\u6587\u548c\u5927\u8f7d\u8377\u672a\u5c55\u5f00\u3002",
                "record_count": len(groups["system"]), "exact_locator_ref": indexes["system"]["index_ref"]}})
    items, stats = _bounded_presentation(primary, groups, decisions, compress_large=compress_large)
    for item in items:
        if item["section"] == "tool_activity" and not item["memory_refs"]:
            item["evidence_refs"] = [indexes["tool"]["index_ref"]]
    batches = _build_whole_version_batches(items, tier="p0")
    descriptors = [artifacts.save_evidence_batch(batch) for batch in batches]
    coverage = [{"organizer_input_seq": member.organizer_input_seq,
        "canonical_memory_id": member.canonical_memory_id, "memory_revision": member.memory_revision,
        "member_sha256": member.member_sha256} for member in bundle.organizer_input_manifest.members]
    manifest = {"version": original.XINGSHI_SOURCE_MANIFEST_VERSION,
        **{key: getattr(payload, key) for key in ("run_id", "workspace_id", "period_key",
            "source_fingerprint_sha256", "timezone_name", "window_start_unix_ms", "window_end_exclusive_unix_ms",
            "graph_id", "graph_hash", "binding_version", "prompt_bundle_hash", "output_contract_version", "route")},
        "task_kind": payload.task_kind.value, "target_journal_binding": payload.target_journal_binding.model_dump(mode="json"),
        "formal_memory_source_bundle_id": bundle.bundle_id, "formal_memory_source_bundle_sha256": bundle.bundle_sha256,
        "organizer_input_manifest_sha256": bundle.organizer_input_manifest.manifest_sha256,
        "organizer_input_cutoffs": {key: getattr(bundle.organizer_input_manifest, key) for key in (
            "m01_cutoff_seq", "organizer_input_cutoff_seq", "selection_rule_version")},
        "record_coverage_count": len(coverage), "record_coverage_sha256": original._sha256_json(coverage),
        "source_record_locators": {"source_bundle_ref": source_ref, **indexes, "suppressed_primary_record_count": 0},
        "batches": sorted(descriptors, key=lambda item: (str(item["tier"]), int(item["ordinal"]))),
        "p0_projection": stats}
    if bundle.source_selection is not None:
        manifest["source_selection"] = bundle.source_selection.model_dump(mode="json")
    manifest["source_manifest_sha256"] = original._sha256_json(manifest)
    manifest_ref, _ = artifacts.save_source_manifest(manifest)
    receipt = {"schema_version": 1, **{key: getattr(payload, key) for key in (
        "run_id", "period_key", "source_fingerprint_sha256")},
        "target_journal_binding": payload.target_journal_binding.model_dump(mode="json"),
        "manifest_ref": manifest_ref, "manifest_sha256": manifest["source_manifest_sha256"],
        "reading_view": original._restricted_reading_view_receipt(manifest_ref=manifest_ref,
            manifest_sha256=manifest["source_manifest_sha256"], manifest=manifest)}
    receipt["receipt_sha256"] = original._sha256_json([receipt[key] for key in (
        "schema_version", "run_id", "period_key", "source_fingerprint_sha256",
        "target_journal_binding", "manifest_ref", "manifest_sha256", "reading_view")])
    return {"receipt_kind": "sidecar_manifest", "receipt": receipt}


def _prepare_host_versions(artifacts, payload, *, response_errors_as_system=True, presentation_context=None, compress_large=False):
    """Original host projection with checked versions and error summaries."""
    bundle = payload.host_business_bundle.frozen_bundle
    groups, decisions = _classified_members(bundle.formal_memory_source_bundle, response_errors_as_system=response_errors_as_system, presentation_context=presentation_context)
    upstream_kind = "\u5468\u8bb0" if bundle.task_kind == "monthly_journal" else "\u6708\u8bb0"
    upstream_notice = f"\u6ca1\u6709{upstream_kind}\uff0c\u53ef\u6839\u636e\u5177\u4f53\u8bb0\u5fc6\u4e66\u5199" if not bundle.journals else None
    empty_notice = None
    if not bundle.journals and not groups["primary"]:
        empty_notice = ("\u672c\u5468\u671f\u6ca1\u6709\u53ef\u7528\u8bb0\u5f55\uff1b\u4ecd\u987b\u586b\u5199\u672c\u671f\u65e5\u8bb0\uff0c\u53ef\u56f4\u7ed5\u5f53\u524d\u8ba4\u8bc6\u548c\u672a\u6765\u5c55\u671b\u81ea\u9009\u5c11\u91cf"
            "\u4e3b\u9898\uff0c\u4f46\u8fc7\u53bb\u90e8\u5206\u5fc5\u987b\u660e\u786e\u8bb0\u5f55\u4e3a\u7a7a\uff0c\u4e0d\u5f97\u7f16\u9020\u7ecf\u5386\u3001\u4e8b\u5b9e\u6216\u6765\u6e90\uff0c\u4e5f\u4e0d\u5f97\u58f0\u79f0"
            "\u5df2\u7ecf\u8bfb\u8fc7\u4e0d\u5b58\u5728\u7684\u5468\u8bb0\u3001\u6708\u8bb0\u6216\u5177\u4f53\u8bb0\u5fc6\u3002")
    header = {"task_kind": bundle.task_kind, "period_key": bundle.period_key,
        "source_fingerprint_sha256": payload.source_fingerprint_sha256,
        "target_journal_binding": payload.target_journal_binding.model_dump(mode="json"),
        **{key: getattr(bundle, key) for key in ("source_period_keys", "source_weekly_period_keys",
            "source_monthly_period_keys", "prior_month_period_key")},
        "upstream_journal_kind": upstream_kind, "upstream_journal_count": len(bundle.journals),
        "upstream_journal_notice": upstream_notice, "concrete_memory_record_count": len(groups["primary"]),
        "empty_record_notice": empty_notice}
    items = [{"section": "business_header", "record_id": f"business-header-{bundle.bundle_id}",
        "memory_refs": [], "evidence_refs": [], "value": header}]
    for journal in ([bundle.prior_month_journal] if bundle.prior_month_journal is not None else []) + bundle.journals:
        items.append({"section": "business_journal", "record_id": journal.origin_run_id,
            "memory_refs": [journal.origin_run_id], "evidence_refs": [], "value": journal.model_dump(mode="json")})
    for section, collection, key in (("commit_receipt", bundle.commit_receipts, "commit_id"),
                                     ("run_receipt", bundle.run_receipts, "receipt_id")):
        for receipt in collection:
            items.append({"section": section, "record_id": getattr(receipt, key),
                "memory_refs": [], "evidence_refs": [], "value": receipt.model_dump(mode="json")})
    items.extend(_primary_presentation_items(groups["primary"], response_errors_as_system=response_errors_as_system,
        decisions=decisions, compress_large=compress_large))
    if groups["system"]:
        items.append({"section": "system_activity", "record_id": "p0system_activity",
            "memory_refs": [], "evidence_refs": [], "value": {
                "summary": "\u7cfb\u7edf\u6d3b\u52a8\u5df2\u8bb0\u5f55\uff1b\u6b63\u6587\u548c\u5927\u8f7d\u8377\u672a\u5c55\u5f00\u3002",
                "record_count": len(groups["system"])}})
    items, stats = _bounded_presentation(items, groups, decisions, compress_large=compress_large)
    batches = _build_whole_version_batches(items, tier="p0")
    descriptors = [artifacts.save_evidence_batch(batch) for batch in batches]
    refs = sorted({ref for descriptor in descriptors for ref in descriptor["memory_refs"]})
    projection = {"version": original.XINGSHI_FORMAL_READING_VIEW_VERSION,
        "projection_policy_id": original.XINGSHI_P0_POLICY_ID, "input_ref": bundle.bundle_id,
        "input_sha256": bundle.bundle_sha256, **{key: getattr(payload, key) for key in (
            "generation", "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256")},
        "target_journal_binding_sha256": original.target_journal_binding_sha256(payload.target_journal_binding),
        "batch_refs": [item["batch_ref"] for item in descriptors], "allowed_source_refs": refs}
    digest = original._sha256_json(projection)
    body = {"schema_version": 2, "projection_policy_id": original.XINGSHI_P0_POLICY_ID,
        "input_ref": bundle.bundle_id, "input_sha256": bundle.bundle_sha256,
        "projection_ref": "xingshi-formal-p0:" + digest, "projection_sha256": digest,
        "fragment_max_bytes": original.MAX_FORMAL_EVIDENCE_FRAGMENT_BYTES,
        "batches": [{"ordinal": index, **{key: descriptor[key] for key in (
            "batch_ref", "batch_sha256", "record_count", "char_count", "stored_bytes", "fragments")}, "tier": "p0"}
            for index, descriptor in enumerate(descriptors, 1)], "allowed_source_refs": refs,
        **{key: stats[key] for key in ("total_chars", "non_tool_chars", "tool_chars", "tool_activity_present",
            "tool_chain_count", "suppressed_chain_count", "tool_record_count", "suppressed_tool_record_count", "tool_ratio_micros")},
        "target_ratio_micros": original.P0_TOOL_RATIO_TARGET_MICROS,
        "hard_limit_ratio_micros": original.P0_TOOL_RATIO_HARD_LIMIT_MICROS}
    return {"receipt_kind": "host_business_projection", "receipt": {**body, "receipt_sha256": original._sha256_json(body)}}


def source_presentation_context(payload, *, business=None, scope=None, connection=None):
    if business is None or scope is None:
        return {"authority": None, "scope": None, "cutoff_unix_ms": None, "connection": None}
    if connection is None:
        with business._transaction(scope, "read", write=False) as db:
            context = source_presentation_context(payload, business=business, scope=scope, connection=db)
        return {**context, "connection": None}
    business._authorize(scope, "read")
    business.memory_store._binding(connection, scope)
    row = connection.execute("SELECT bundle_sha256,created_at_unix_ms FROM formal_run_input_manifests WHERE workspace_id=? AND run_id=?",
        (scope.workspace_id, payload.run_id)).fetchone()
    frozen = (payload.formal_memory_source_bundle if payload.task_kind in original._MANIFEST_SOURCE_TASK_KINDS else payload.host_business_bundle).frozen_bundle
    if (row is None or row["bundle_sha256"] != frozen.bundle_sha256
            or type(row["created_at_unix_ms"]) is not int or row["created_at_unix_ms"] < 1):
        raise XingshiIntegrityError("xingshi.formal.presentation_frozen_source_mismatch")
    return {"authority": getattr(business.memory_store, "_presentation_authority", None),
        "scope": scope, "cutoff_unix_ms": row["created_at_unix_ms"], "connection": connection}


def prepare_source_projection(artifacts, payload, *, business=None, scope=None):
    """Prepare the current Android presentation; original inputs stay intact."""
    return _prepare_source_projection(artifacts, payload, response_errors_as_system=True,
        presentation_context=source_presentation_context(payload, business=business, scope=scope), compress_large=True)


def _prepare_source_projection(artifacts, payload, *, response_errors_as_system, presentation_context=None, compress_large=False):
    memory = (payload.formal_memory_source_bundle.frozen_bundle if payload.task_kind in original._MANIFEST_SOURCE_TASK_KINDS
        else payload.host_business_bundle.frozen_bundle.formal_memory_source_bundle)
    if memory is None or memory.schema_version != 3:
        return original.prepare_formal_source(None, artifacts, payload)
    return (_prepare_memory_versions if payload.task_kind in original._MANIFEST_SOURCE_TASK_KINDS
        else _prepare_host_versions)(artifacts, payload, response_errors_as_system=response_errors_as_system,
            presentation_context=presentation_context, compress_large=compress_large)


class _FrozenProjectionCoverage:
    def __init__(self, expected, business, connection, scope):
        self.expected, self.business, self.connection, self.scope = expected, business, connection, scope

    def __call__(self, value):
        if (self.connection is not self.business.database._connection
                or not self.connection.in_transaction):
            raise XingshiIntegrityError("xingshi.formal.projection_authority_expired")
        self.business._authorize(self.scope, "bind_source")
        self.business.memory_store._binding(self.connection, self.scope)
        # Each original content-addressed batch binds full payload, sequence,
        # revision and ordered fragments. Counts or stable memory IDs alone
        # cannot prove coverage of a separately maintained version.
        if value != self.expected:
            raise XingshiIntegrityError("xingshi.formal.frozen_projection_coverage_mismatch")


def trusted_projection_coverage(run, frozen_bundle, *, business, scope, connection):
    """Return a transaction-bound validator, never a DTO/RPC capability.

    The original projection is recomputed from the actual frozen input and
    verified SQLite revision ancestry. An in-memory sink calculates only the
    original descriptor representation; no alternate source is persisted.
    """
    if connection is not business.database._connection or not connection.in_transaction:
        raise XingshiIntegrityError("xingshi.formal.projection_authority_mismatch")
    business._authorize(scope, "read")
    business.memory_store._binding(connection, scope)
    if (run["workspace_id"] != scope.workspace_id
            or frozen_bundle != business._frozen_bundle(connection, scope, run)):
        raise XingshiIntegrityError("xingshi.formal.projection_authority_mismatch")
    fields = ("run_id", "workspace_id", "task_kind", "period_key", "generation", "supersedes_run_id",
        "supersession_kind", "source_fingerprint_sha256", "timezone_name", "window_start_unix_ms",
        "window_end_exclusive_unix_ms", "graph_id", "graph_hash", "binding_version", "prompt_bundle_hash",
        "output_contract_version", "route")
    wrapper = "formal_memory_source_bundle" if frozen_bundle["schema_version"] == 3 else "host_business_bundle"
    payload = validate_source_model(original.XingshiFormalPreparePayload,
        {"schema_version": 1, **{key: run[key] for key in fields},
            "target_journal_binding": frozen_bundle["target_journal_binding"],
            wrapper: {"bundle_id": frozen_bundle["bundle_id"], "bundle_sha256": frozen_bundle["bundle_sha256"],
                "frozen_bundle": frozen_bundle}}, business=business, scope=scope, connection=connection)
    bound = connection.execute("SELECT receipt_json,source_sha256 FROM formal_source_bindings WHERE workspace_id=? AND run_id=?",
        (scope.workspace_id, run["run_id"])).fetchone()
    if bound is not None and bound["source_sha256"] == run["source_manifest_sha256"]:
        persisted = json.loads(bound["receipt_json"])
        stored = persisted["receipt"]
        previous = stored["manifest"]["reading_view"] if wrapper == "formal_memory_source_bundle" else stored["reading_view"]
        if stored["bundle"] == frozen_bundle:
            # Verify an old bound view against its own exact presentation first.
            # Neither the pre-error-fix view nor the error-only view needs live
            # reasoning evidence or migration into the new policy.
            for errors_as_system in (False, True):
                try:
                    legacy_response = _prepare_source_projection(_ProjectionReceiptCollector(), payload,
                        response_errors_as_system=errors_as_system)
                except ValueError as error:
                    if str(error) not in _CAPACITY_ERRORS:
                        raise
                    continue
                legacy = legacy_response["receipt"]
                legacy_view = legacy["reading_view"] if legacy_response["receipt_kind"] == "sidecar_manifest" else legacy
                if previous == legacy_view and legacy_view["projection_sha256"] == bound["source_sha256"]:
                    return _FrozenProjectionCoverage(legacy_view, business, connection, scope)
    response = _prepare_source_projection(_ProjectionReceiptCollector(), payload, response_errors_as_system=True,
        presentation_context=source_presentation_context(payload, business=business, scope=scope, connection=connection),
        compress_large=True)
    receipt = response["receipt"]
    expected = receipt["reading_view"] if response["receipt_kind"] == "sidecar_manifest" else receipt
    return _FrozenProjectionCoverage(expected, business, connection, scope)


def materialize_prepare(raw, artifacts, *, business, scope):
    value = dict(raw)
    for field, kind in (("host_business_bundle", "prepare_host_business_bundle"),
                        ("formal_memory_source_bundle", "prepare_formal_memory_source_bundle")):
        if value.pop(field, None) is not None:
            raise ValueError("xingshi.formal.inline_transfer_forbidden")
        descriptor = value.pop(field + "_artifact", None)
        if descriptor is not None:
            ref = original.XingshiFormalTransferArtifactRef.model_validate(descriptor)
            value[field] = artifacts.load_transfer_json(ref, expected_kind=kind)
    return validate_internal_source_model(original.XingshiFormalPreparePayload, value,
        business=business, scope=scope)


def materialize_submit(raw, artifacts, *, business, scope):
    value = dict(raw)
    for field, kind in original._FORMAL_SUBMIT_TRANSFER_FIELDS.items():
        if value.pop(field, None) is not None:
            raise ValueError("xingshi.formal.inline_transfer_forbidden")
        descriptor = value.pop(field + "_artifact", None)
        if descriptor is None:
            value[field] = None
        else:
            ref = original.XingshiFormalTransferArtifactRef.model_validate(descriptor)
            value[field] = artifacts.load_transfer_json(ref, expected_kind=kind)
    return validate_internal_source_model(original.XingshiFormalSubmitPayload, value,
        business=business, scope=scope)


_MANIFEST_READING_VIEW = FunctionType(original.build_frozen_reading_view.__code__,
    {**original.build_frozen_reading_view.__globals__, "_freeze_relationship_subjects": freeze_relationship_subjects},
    original.build_frozen_reading_view.__name__, original.build_frozen_reading_view.__defaults__,
    original.build_frozen_reading_view.__closure__)
_MANIFEST_READING_VIEW.__kwdefaults__ = original.build_frozen_reading_view.__kwdefaults__


def build_reading_view(payload, artifacts, *, business, scope, reflection_prompt_state=None):
    """Keep the original builder except its hard-coded monthly/yearly parser.

The business branch below mirrors formal_analysis.build_frozen_reading_view;
typed reconstruction is replaced and the already validated bound receipt is
read without regenerating an old run's projection. Daily/weekly retain the
original builder with scoped PID-aware relationship freezing.
"""
    if payload.task_kind in original._MANIFEST_SOURCE_TASK_KINDS:
        return _MANIFEST_READING_VIEW(payload, artifacts,
            reflection_prompt_state=reflection_prompt_state)
    bundle = payload.business_source_bundle
    if bundle is None:
        raise ValueError("xingshi.formal.business_source_missing")
    bound = business.get_source_binding(scope, payload.run_id)
    if (bound["source_kind"] != "host_business_bundle"
            or bound["receipt"]["bundle"]["bundle_id"] != bundle.bundle_id
            or bound["receipt"]["bundle"]["bundle_sha256"] != bundle.bundle_sha256):
        raise XingshiIntegrityError("xingshi.formal.bound_source_identity_changed")
    receipt = bound["receipt"]["reading_view"]
    if (receipt["projection_policy_id"] != payload.p0_policy_id
            or receipt["receipt_sha256"] != payload.p0_receipt_sha256
            or receipt["projection_sha256"] != payload.source_manifest_sha256):
        raise ValueError("xingshi.formal.p0_receipt_mismatch")
    descriptors = {str(item["batch_ref"]): item for item in receipt["batches"]}
    selected, allowed_refs, evidence_refs = [], set(), set()
    for batch_ref in payload.source_batch_refs:
        descriptor = descriptors.get(batch_ref)
        if descriptor is None:
            raise ValueError("xingshi.formal.source_batch_unknown")
        batch = artifacts.load_evidence_batch(batch_ref)
        if (batch["batch_sha256"] != descriptor["batch_sha256"] or batch["tier"] != "p0"
                or original._stored_evidence_batch_bytes(batch) != descriptor["stored_bytes"]):
            raise ValueError("xingshi.formal.source_batch_mismatch")
        selected.append(original._model_visible_evidence_batch(batch))
        allowed_refs.update(str(ref) for ref in batch["memory_refs"])
    view = {"version": original.XINGSHI_FORMAL_READING_VIEW_VERSION,
        "source_kind": "business_source_bundle", "source_manifest_sha256": payload.source_manifest_sha256,
        "business_bundle_id": bundle.bundle_id, "business_bundle_sha256": bundle.bundle_sha256,
        "p0_projection_ref": receipt["projection_ref"], "p0_projection_sha256": receipt["projection_sha256"],
        "p0_receipt_sha256": receipt["receipt_sha256"], "selected_evidence_batches": selected}
    if bundle.source_selection is not None:
        view["source_selection"] = bundle.source_selection.model_dump(mode="json")
    view["formal_generation_binding"] = {key: getattr(payload, key) for key in (
        "generation", "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256")}
    view["target_journal_binding"] = payload.target_journal_binding.model_dump(mode="json")
    if payload.target_journal_binding.snapshot is not None:
        allowed_refs.update(payload.target_journal_binding.snapshot.source_refs)
    if payload.reflection_task_context is not None:
        view["reflection_task_context"] = payload.reflection_task_context.model_dump(mode="json")
    if payload.reflection_evidence_bundle is not None:
        view["reflection_evidence_bundle"] = payload.reflection_evidence_bundle.model_dump(mode="json")
    if payload.relationship_subjects is not None:
        if payload.task_kind != original.XingshiFormalTaskKind.DAILY_RELATIONSHIP_AND_ORGANIZATION:
            raise ValueError("xingshi.formal.relationship_subjects_not_allowed")
        visible, bindings = freeze_relationship_subjects(payload.relationship_subjects)
        view.setdefault("formal_table_views", {})["relationships"] = visible
        view["relationship_subject_bindings"] = bindings
    if payload.formal_table_rows is not None:
        tables, bindings = original._freeze_formal_table_rows(payload.formal_table_rows,
            relationship_subject_bindings=view.get("relationship_subject_bindings"),
            relationship_rows=view.get("formal_table_views", {}).get("relationships"))
        view.setdefault("formal_table_views", {}).update(tables)
        view["formal_table_bindings"] = bindings
    view["allowed_source_refs"], view["available_evidence_refs"] = sorted(allowed_refs), sorted(evidence_refs)
    if reflection_prompt_state is not None:
        view["reflection_prompt_state"] = reflection_prompt_state
    view["view_sha256"] = original._sha256_json(view)
    return view, allowed_refs, evidence_refs


class MaintainedSourceHandlers:
    """Per-kernel static boundary; no vendor namespace is replaced.

Prepare/submit bodies retain sidecar_application's admission, route,
continuation and bridge cleanup. Only materializers/reading-view construction
are local; polling, ACK and AgentRunner remain the original implementation.
"""
    def __init__(self, business, scope, *, prompt_builder=None):
        self.business, self.scope = business, scope
        self._prompt_builder = original.build_formal_prompt if prompt_builder is None else prompt_builder
        if not callable(self._prompt_builder):
            raise TypeError("xingshi.formal.prompt_builder_invalid")

    @staticmethod
    def _prepare_failure(request, responder, error, stage, *, retryable=False):
        code = "xingshi.formal.prepare_failed" if retryable else "xingshi.formal.prepare_request_invalid"
        if isinstance(error, (ValueError, XingshiError)) and not isinstance(error, ValidationError):
            value = str(error)
            if (re.fullmatch(r"[a-z][a-z0-9_.]{1,99}", value)
                    and (value.startswith(("xingshi.formal.", "mobile.memory.presentation."))
                         or value == "beichen.model_route_unavailable")):
                code = value
        fields = {"formal_run_id": request.payload.get("run_id"), "request_id": request.request_id,
            "step_id": "02-source-manifest", "reject_point": stage, "failure_code": code,
            "exception_type": type(error).__name__, "error_module": "mobile_maintained_source"}
        if isinstance(error, ValidationError) and xingshi_detail_debug_enabled():
            fields["validation_error_count"] = error.error_count()
            first = next(iter(error.errors(include_input=False, include_context=False, include_url=False)), None)
            if first is not None:
                fields["validation_error_type"] = first["type"]
                location = first["loc"]
                # Only schema-owned field names; arbitrary extra keys can contain private text.
                if location and location[0] in original.XingshiFormalPreparePayload.model_fields:
                    fields["validation_field"] = location[0]
        emit_formal_diagnostic("prepare.failed", **fields)
        responder.fail(code, **({"retryable": True} if retryable else {}))

    def prepare(self, runtime, request, responder):
        from core.beichen_hub.sidecar_application import _validate_xingshi_formal_prepare_binding
        app, artifacts = runtime.application, runtime.xingshi_formal_artifacts
        if app is None or artifacts is None:
            responder.fail("beichen.runtime_not_started", retryable=True)
            return
        stage = "prepare.materialize"
        try:
            payload = materialize_prepare(request.payload, artifacts, business=self.business, scope=self.scope)
            stage = "prepare.binding"
            _validate_xingshi_formal_prepare_binding(app, payload)
            stage = "prepare.projection"
            responder.complete(prepare_source_projection(artifacts, payload, business=self.business, scope=self.scope))
        except ValidationError as error:
            self._prepare_failure(request, responder, error, stage)
        except (ValueError, XingshiError) as error:
            self._prepare_failure(request, responder, error, stage)
        except Exception as error:
            self._prepare_failure(request, responder, error, stage, retryable=True)

    def submit(self, runtime, request, responder):
        from core.beichen_hub.sidecar_application import (
            SidecarHostGatewayError, _validate_xingshi_formal_route,
            _validate_xingshi_formal_continuation,
        )
        app, artifacts = runtime.application, runtime.xingshi_formal_artifacts
        if app is None or artifacts is None:
            responder.fail("beichen.runtime_not_started", retryable=True)
            return
        bridge = runtime.yichen_bridge
        if bridge is not None:
            try:
                bridge.begin(request.request_id)
            except SidecarHostGatewayError:
                responder.fail("beichen.tool_gateway_busy", retryable=True)
                return
        keep_run_authority = False
        try:
            payload = materialize_submit(request.payload, artifacts, business=self.business, scope=self.scope)
            _validate_xingshi_formal_route(app, payload)
            reflection_snapshot = app.persona_store.snapshot() if (
                payload.reflection_task_context is not None
                and payload.reflection_task_context.eligibility == "due") else None
            prompt_state = {"personality": reflection_snapshot.personality,
                "work_modes": [{"mode_id": mode.mode_id, "title": mode.title, "prompt": mode.prompt}
                    for mode in reflection_snapshot.work_modes]} if reflection_snapshot is not None else None
            view, _, _ = build_reading_view(payload, artifacts, business=self.business, scope=self.scope,
                reflection_prompt_state=prompt_state)
            reading_ref = artifacts.save_reading_view(view)
            prompt = self._prompt_builder(payload, view)
            input_hash = original.formal_input_sha256(payload, view)
            continuation_hash = original.formal_continuation_binding_sha256(payload, view)
            continuation_run = _validate_xingshi_formal_continuation(app, payload,
                continuation_binding_sha256=continuation_hash)
            event = original.build_formal_inbound_event(payload, prompt=prompt, input_sha256=input_hash,
                reading_view_sha256=str(view["view_sha256"]), continuation_source_beichen_run_id=continuation_run)

            def prepare_continuation_state(submission):
                artifacts.ensure_formal_task_state(str(submission.run_id), event.source.metadata)

            submission = app.runtime.submit_event_with_acceptance(event,
                on_accepted=prepare_continuation_state if continuation_run is not None else None,
                continuation_source_run_id=continuation_run)
            if bridge is not None:
                bridge.bind_run(str(submission.run_id), request.request_id)
                keep_run_authority = True
            keys = ("run_id", "job_id", "step_id", "attempt", "timezone_name", "window_start_unix_ms",
                "window_end_exclusive_unix_ms", "generation", "supersedes_run_id", "supersession_kind",
                "source_fingerprint_sha256", "source_manifest_sha256", "p0_policy_id", "p0_receipt_sha256",
                "output_contract_version")
            responder.complete({**{key: getattr(payload, key) for key in keys},
                "target_journal_binding_sha256": original.target_journal_binding_sha256(payload.target_journal_binding),
                "beichen_run_id": submission.run_id, "input_sha256": input_hash,
                "reading_view_ref": reading_ref, "state": submission.current_status.value,
                "duplicate": submission.duplicate, "route": {"channel_id": payload.channel_id,
                    "model_id": payload.model_id, "generation": payload.route_generation, "frozen": True}})
        except ValidationError:
            responder.fail("xingshi.formal.submit_request_invalid")
        except (ValueError, XingshiError) as error:
            code = str(error)
            responder.fail(code if code.startswith("xingshi.formal.") else "xingshi.formal.submit_request_invalid")
        except Exception:
            responder.fail("xingshi.formal.submit_failed", retryable=True)
        finally:
            if bridge is not None and not keep_run_authority:
                bridge.end(request.request_id)
