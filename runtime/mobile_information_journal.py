"""Android instance journal port using M01's original durable evidence contract."""
from __future__ import annotations

import copy
import hashlib
import json

from core.beichen_hub.experience_journal.contracts import (
    EvidenceDurability, ExperienceContent, ExperienceEntry, ExperienceEvidenceReference,
)
from core.beichen_hub.experience_journal.normalization import ExperienceEnvelopeCodec, ExperienceNormalizerRegistry
from core.beichen_hub.information_control.contracts import FinalStandardInformation, canonical_json_hash
from core.beichen_hub.information_control.service import InformationControlService
from mobile_memory_segments import LogicalMemoryMaterialBudgetError, read_segmented_snapshot, store_field
from xingshi_contracts import XingshiIntegrityError, canonical_bytes


_POLICY = "android_memory_storage"
_OWNER = "beichen.information_control"
_READER = "xingshi.formal_memory.read"


def _reject():
    raise XingshiIntegrityError("mobile.memory.m01_evidence_integrity_failed")


def _final(snapshot):
    try:
        final = FinalStandardInformation.model_validate(snapshot)
        if canonical_json_hash(final.model_dump(mode="json")) != canonical_json_hash(snapshot):
            _reject()
        body = final.model_dump(mode="python")
        body.pop("final_hash")
        if canonical_json_hash(body) != final.final_hash:
            _reject()
        return final
    except (ValueError, TypeError, KeyError) as error:
        raise XingshiIntegrityError("mobile.memory.m01_evidence_integrity_failed") from error


def user_response_error_indexes(snapshot):
    """Only native response errors delivered explicitly to a human audience."""
    if (snapshot.get("target", {}).get("kind") not in {"direct_session", "group_session", "channel", "thread"}
            or snapshot.get("audience", {}).get("visibility") not in {"direct", "group", "channel", "public"}
            or snapshot.get("path", {}).get("ingress_domain") not in {"yichen_native", "external_channel"}):
        return ()
    proof = snapshot.get("source_proof", {})
    response = (snapshot.get("direction") == "outbound" and snapshot.get("category") == "beichen_expression"
        and snapshot.get("actor", {}).get("kind") == "beichen"
        and proof.get("normalization_version") == "legacy-hub-response-v1"
        and proof.get("external_message_id") == snapshot.get("information_id"))
    lifecycle = (snapshot.get("direction") == "internal" and snapshot.get("category") == "system_notification"
        and snapshot.get("actor", {}).get("kind") == "system_component"
        and snapshot.get("actor", {}).get("channel_account_id") == "beichen.runtime.lifecycle"
        and tuple(proof.get(key) for key in ("connector_id", "adapter", "protocol", "normalization_version"))
            == ("beichen.runtime.lifecycle", "beichen.runtime", "runtime-lifecycle-v1", "runtime-lifecycle-v1"))
    if not response and not lifecycle:
        return ()
    parts = snapshot.get("content")
    return tuple(index for index, part in enumerate(parts or ()) if isinstance(part, dict)
        and part.get("kind") == "structured" and part.get("content_type") ==
            ("beichen.response.error" if response else "beichen.runtime.lifecycle.failed"))


def diagnostic_only(snapshot):
    indexes = user_response_error_indexes(snapshot)
    return bool(indexes) and len(indexes) == len(snapshot.get("content", ()))


def _policy(snapshot, digest):
    return {"schema_version": 1, "content_sha256": digest,
        "diagnostic_only": diagnostic_only(snapshot), "tool_summary": typed_tool(snapshot),
        "filtered_response_errors": list(user_response_error_indexes(snapshot))}


def typed_tool(snapshot):
    return (snapshot.get("category") == "tool_event"
        and snapshot.get("actor", {}).get("kind") in {"tool", "system_component"})


def storage_policy(source_evidence):
    if not isinstance(source_evidence, dict):
        return {}
    envelope = source_evidence.get("envelope")
    extensions = envelope.get("extensions") if isinstance(envelope, dict) else None
    policy = extensions.get(_POLICY) if isinstance(extensions, dict) else None
    return policy if isinstance(policy, dict) else {}


def _reference(snapshot, workspace, *, size, digest):
    return ExperienceEvidenceReference(owner_module=_OWNER, evidence_id="android-final:" + digest,
        version_id=snapshot["final_hash"], content_sha256=digest, byte_size=size,
        media_type="application/json", durability=EvidenceDurability.JOURNAL_LIFETIME,
        reader_capability=_READER, locator="android-memory-snapshot:" + workspace + ":" + digest)


def verify_m01_source(connection, canonical_port, workspace, source_evidence, *,
                      expected_sequence, expected_information_id, expected_final_hash, expected_journal_hash):
    snapshot, _ = verify_m01_source_proof(connection, canonical_port, workspace, source_evidence,
        expected_sequence=expected_sequence, expected_information_id=expected_information_id,
        expected_final_hash=expected_final_hash, expected_journal_hash=expected_journal_hash)
    return snapshot


def verify_m01_source_proof(connection, canonical_port, workspace, source_evidence, *,
                            expected_sequence, expected_information_id, expected_final_hash, expected_journal_hash):
    """Verify the original envelope and return the snapshot and its verified reference digest, if present."""
    try:
        if not isinstance(source_evidence, dict) or type(source_evidence.get("sequence")) is not int:
            _reject()
        source = ExperienceEntry.model_validate(source_evidence)
        normal = ExperienceNormalizerRegistry().normalize(version=source.normalization_version,
            algorithm=source.hash_algorithm, producer_id=source.producer_id, envelope=source.envelope)
        if (source.sequence != expected_sequence or source.content_hash != expected_journal_hash
                or normal.content_hash != source.content_hash or source.producer_id != _OWNER
                or source.idempotency_key != "final-information:" + expected_information_id + ":" + expected_final_hash):
            _reject()
        content = source.envelope.content
        snapshot_sha256 = None
        if content.inline_snapshot is not None:
            snapshot = content.inline_snapshot
        else:
            if len(content.evidence_references) != 1:
                _reject()
            row = connection.execute("SELECT manifest_json FROM formal_memory_segment_manifests WHERE workspace_id=? AND object_id=? AND version_id=? AND field_name='m01_snapshot_json'",
                (workspace, expected_information_id, expected_final_hash)).fetchone()
            if row is None:
                _reject()
            snapshot, size, snapshot_sha256 = read_segmented_snapshot(connection, canonical_port, json.loads(row[0]))
            reference = _reference(snapshot, workspace, size=size, digest=snapshot_sha256)
            if content != ExperienceContent(evidence_references=(reference,)):
                _reject()
        final = _final(snapshot)
        if final.information_id != expected_information_id or final.final_hash != expected_final_hash:
            _reject()
        original = InformationControlService._append_request(final)
        if content.inline_snapshot is None:
            policy = storage_policy(source_evidence)
            if (type(policy.get("schema_version")) is not int or type(policy.get("diagnostic_only")) is not bool
                    or type(policy.get("tool_summary")) is not bool or type(policy.get("filtered_response_errors")) is not list
                    or any(type(index) is not int for index in policy["filtered_response_errors"])):
                _reject()
            expected_policy = _policy(snapshot, snapshot_sha256)
            if policy != expected_policy:
                _reject()
            original = original.model_copy(update={"envelope": original.envelope.model_copy(update={
                "content": content, "extensions": {**original.envelope.extensions, _POLICY: expected_policy}})})
        if source.envelope != original.envelope:
            _reject()
        return snapshot, snapshot_sha256
    except (ValueError, TypeError, KeyError) as error:
        raise XingshiIntegrityError("mobile.memory.m01_evidence_integrity_failed") from error


class MobileInformationJournalPort:
    def __init__(self, original, host):
        self.original, self.host = original, host

    def find_receipt(self, *, producer_id, idempotency_key):
        return self.original.find_receipt(producer_id=producer_id, idempotency_key=idempotency_key)

    def get(self, entry_id):
        return self.original.get(entry_id)

    def snapshot_for_entry(self, entry, expected_final):
        if not isinstance(entry, ExperienceEntry) or not isinstance(expected_final, FinalStandardInformation):
            _reject()
        with self.host.identity.authenticated_operation():
            snapshot, _ = self.resolve(entry.model_dump(mode="json"), self.host.cognition_scope)
            if snapshot != expected_final.model_dump(mode="json"):
                _reject()
            return snapshot

    def append(self, request):
        snapshot = request.envelope.content.inline_snapshot
        if not isinstance(snapshot, dict) or snapshot.get("schema_name") != "beichen.final_standard_information":
            return self.original.append(request)
        receipt = self.original.find_receipt(producer_id=request.producer_id, idempotency_key=request.idempotency_key)
        if receipt is not None:
            old = self.original.get(receipt.entry_id)
            if not isinstance(old, ExperienceEntry):
                _reject()
            if old.envelope.content.inline_snapshot is not None:
                # An already committed legacy envelope must not be rewritten.
                return self.original.append(request)
            with self.host.identity.authenticated_operation():
                scope = self.host.cognition_scope
                self.host.memory._authorize(scope, "formal_memory.ingest")
                with self.host.database.transaction(write=False) as connection:
                    self.host.memory._binding(connection, scope)
                    restored = verify_m01_source(connection, self.host.memory._canonical, scope.workspace_id,
                        old.model_dump(mode="json"), expected_sequence=old.sequence,
                        expected_information_id=snapshot["information_id"], expected_final_hash=snapshot["final_hash"],
                        expected_journal_hash=old.content_hash)
                    if restored != snapshot:
                        _reject()
            return self.original.append(request.model_copy(update={"envelope": old.envelope}))
        cap = self.original.repository._config.max_inline_payload_bytes
        diagnostic, tool = diagnostic_only(snapshot), typed_tool(snapshot)
        if not (diagnostic or tool or user_response_error_indexes(snapshot)
                or ExperienceEnvelopeCodec(0).encode(request.envelope).uncompressed_bytes > cap):
            return self.original.append(request)
        _final(snapshot)
        with self.host.identity.authenticated_operation():
            scope, store = self.host.cognition_scope, self.host.memory
            store._authorize(scope, "formal_memory.ingest")
            raw = canonical_bytes(snapshot, store._canonical)
            source = {"origin_m01_seq": None, "information_id": snapshot["information_id"],
                "final_hash": snapshot["final_hash"], "journal_content_hash": None,
                "snapshot_sha256": hashlib.sha256(raw).hexdigest()}
            try:
                with store.database.transaction() as connection:
                    store._binding(connection, scope)
                    store_field(connection, store._canonical, workspace=scope.workspace_id,
                        object_id=snapshot["information_id"], version=snapshot["final_hash"], field="m01_snapshot_json",
                        text=raw.decode("utf-8"), representation="object", force=True, budget_source=source)
            except LogicalMemoryMaterialBudgetError as error:
                self.host._record_memory_material_failure(error, scope, stage="m01_append")
                raise
            reference = _reference(snapshot, scope.workspace_id, size=len(raw), digest=source["snapshot_sha256"])
            content = ExperienceContent(evidence_references=(reference,))
            policy = _policy(snapshot, reference.content_sha256)
            external = request.model_copy(update={"envelope": request.envelope.model_copy(update={
                "content": content, "extensions": {**request.envelope.extensions, _POLICY: policy}})})
            return self.original.append(external)

    def resolve(self, item, scope):
        self.host.memory._authorize(scope, "formal_memory.ingest")
        content = item.get("envelope", {}).get("content", {})
        refs = item.get("envelope", {}).get("source_references", [])
        if content.get("inline_snapshot") is not None or len(refs) != 1:
            _reject()
        source_ref = refs[0]
        if source_ref.get("owner_module") != _OWNER or source_ref.get("reference_kind") != "final_standard_information":
            _reject()
        with self.host.database.transaction(write=False) as connection:
            self.host.memory._binding(connection, scope)
            snapshot = verify_m01_source(connection, self.host.memory._canonical, scope.workspace_id, item,
                expected_sequence=item.get("sequence"), expected_information_id=source_ref.get("reference_id"),
                expected_final_hash=source_ref.get("version_id"), expected_journal_hash=item.get("content_hash"))
        return copy.deepcopy(snapshot), copy.deepcopy(item)


def install_mobile_information_journal(application, host):
    service = application.information_control
    current = service._journal
    if isinstance(current, MobileInformationJournalPort):
        if current.host is not host or current.original is not application.experience_journal:
            _reject()
        return current
    if current is not application.experience_journal or service._started:
        _reject()
    port = MobileInformationJournalPort(current, host)
    # Bind only this already constructed Android instance's original port.
    service._journal = port
    return port
