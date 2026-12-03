"""Read-only admission of M01 sources to ordinary recall and new formal work.

This is not a new projection version. Old memory flags, source closures and
frozen manifests keep their original meaning. A process exclusion requires
the immutable M01 marker, source kind, real formal job and exact reply ancestry.
Display zones and adapter names alone cannot establish that exclusion.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass

from xingshi_contracts import XingshiIntegrityError, XingshiInvalidRequest, canonical_hash
from xingshi_projection import validate_canonical_memory_id


@dataclass(frozen=True)
class _AuditSource:
    job_id: str
    parent: tuple[str, str] | None
    step_id: str | None = None
    attempt: int | None = None


def _audit_source(snapshot):
    path = snapshot.get("path")
    if (not isinstance(path, dict) or path.get("ingress_domain") != "system_internal"
            or path.get("stable_endpoint") != "module:xingshi_graph"):
        return None
    activity = path.get("activity_scope")
    if not isinstance(activity, str) or not activity.startswith("activity:"):
        return None
    job = activity[len("activity:"):]
    if (not 1 <= len(job) <= 128 or not job.isascii()
            or any(char.isspace() or char == ":" for char in job)):
        return None
    extensions = snapshot.get("extensions")
    if not isinstance(extensions, list):
        return None
    markers = [item for item in extensions if isinstance(item, dict)
        and item.get("namespace") == "beichen.xingshi"
        and item.get("type_name") == "formal_audit"]
    if (len(markers) != 1 or markers[0] != {"namespace": "beichen.xingshi",
            "type_name": "formal_audit", "version": "1", "visibility": "fact_only",
            "value": {"job_id": job}}):
        return None
    proof = snapshot.get("source_proof")
    if not isinstance(proof, dict):
        return None
    kind = (snapshot.get("direction"), snapshot.get("category"), proof.get("adapter"),
        proof.get("connector_id"), proof.get("protocol"))
    if kind == ("inbound", "automation_wakeup", "xingshi_formal", "xingshi_graph", "xingshi_formal"):
        external = proof.get("external_message_id")
        parts = external.split(":") if isinstance(external, str) else []
        if (len(parts) != 5 or parts[:2] != ["xsf", job]
                or not 1 <= len(parts[2]) <= 128 or not parts[2].isascii()
                or any(char.isspace() for char in parts[2])
                or not 2 <= len(parts[3]) <= 11 or re.fullmatch(r"a[0-9]+", parts[3]) is None
                or not 1 <= int(parts[3][1:]) <= (1 << 32) - 1
                or re.fullmatch(r"[0-9a-f]{64}", parts[4]) is None):
            return None
        return _AuditSource(job, None, parts[2], int(parts[3][1:]))
    if kind not in {
        ("outbound", "beichen_expression", "xingshi_formal", "xingshi_formal", "xingshi_formal"),
        ("internal", "system_notification", "beichen.runtime", "beichen.runtime.lifecycle", "runtime-lifecycle-v1"),
        ("internal", "beichen_thought", "beichen.model_output_adapter", "beichen.llm_gateway", "provider-reasoning-output-v1"),
        ("internal", "system_notification", "beichen.runtime.outbox", "beichen.response_delivery", "response-outbox-v1"),
    }:
        return None
    relations = snapshot.get("relations")
    parents = [item for item in relations if isinstance(item, dict) and item.get("kind") == "reply"] if isinstance(relations, list) else []
    if len(parents) != 1:
        return None
    parent_id, final_hash = parents[0].get("reference_id"), parents[0].get("reference_revision")
    if (not isinstance(parent_id, str) or not 1 <= len(parent_id.encode("utf-8")) <= 512
            or not isinstance(final_hash, str) or re.fullmatch(r"[0-9a-f]{64}", final_hash) is None):
        return None
    return _AuditSource(job, (parent_id, final_hash))


class FormalProcessEligibility:
    """A host-owned transaction proof cache; never a model-visible credential.

``process_eligible`` accepts an already closure-verified record or organizer
zones plus its original source snapshot. ``source_eligible`` performs the
needed closure verification itself for a possible process record, allowing a
bounded key-page lookahead without reading every ordinary record's full zones.
Both return bool; damaged admitted source/closure/job evidence raises integrity.
Model lifecycle visibility remains a separate, unchanged projection rule.
"""
    def __init__(self, memory_store, connection, scope, *, verification_context=None):
        self.memory_store, self.connection, self.scope = memory_store, connection, scope
        self._context = verification_context
        self._token = getattr(memory_store.database, "_transaction_token", None)
        self._epoch = None
        self._records, self._sources, self._proven, self._jobs = {}, {}, {}, {}
        self._tables = None
        self._refresh()

    def _refresh(self):
        database = self.memory_store.database
        if (self.connection is not database._connection or not self.connection.in_transaction
                or self._token is None or self._token is not database._transaction_token):
            raise XingshiIntegrityError("xingshi.formal.process_authority_mismatch")
        self.memory_store._binding(self.connection, self.scope)
        epoch = (self.connection.total_changes,
            self.connection.execute("PRAGMA schema_version").fetchone()[0])
        if epoch != self._epoch:
            self._records.clear()
            self._sources.clear()
            self._proven.clear()
            self._jobs.clear()
            self._tables = None
            self._page_heads = None
            self._epoch = epoch

    def verify_page_heads(self):
        """Pin the workspace proof for this read-only recall page."""
        self._page_heads = self.memory_store._verified_heads(self.connection, self.scope.workspace_id)

    def read_verified(self, memory_id):
        self._refresh()
        validate_canonical_memory_id(memory_id)
        if memory_id not in self._records:
            self._records[memory_id] = self.memory_store._read_verified(
                self.connection, self.scope.workspace_id, memory_id,
                **({"verified_heads": self._page_heads} if self._page_heads is not None else {}))
        return copy.deepcopy(self._records[memory_id])

    def _source(self, memory_id, supplied=None):
        self._refresh()
        validate_canonical_memory_id(memory_id)
        if memory_id not in self._sources:
            row = self.connection.execute("""SELECT canonical_memory_id,origin_m01_seq,
                origin_m01_information_id,origin_m01_final_hash,
                origin_m01_journal_content_hash,final_standard_information_json
                FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?""",
                (self.scope.workspace_id, memory_id)).fetchone()
            if row is None:
                raise XingshiIntegrityError("xingshi.formal.process_source_missing")
            origin = self.connection.execute("SELECT * FROM formal_memory_m01_origins WHERE workspace_id=? AND origin_m01_seq=?",
                (self.scope.workspace_id, row["origin_m01_seq"])).fetchone()
            try:
                snapshot = json.loads(self.memory_store._storage_snapshot(self.connection, self.scope.workspace_id,
                    memory_id, row["origin_m01_seq"], row["final_standard_information_json"]))
                if (origin is None or not isinstance(snapshot, dict)
                        or origin["destination_kind"] != "formal_memory"
                        or origin["memory_id"] != memory_id or origin["destination_id"] != memory_id
                        or origin["audit_job_id"] is not None
                        or origin["information_id"] != row["origin_m01_information_id"]
                        or origin["final_hash"] != row["origin_m01_final_hash"]
                        or origin["journal_content_hash"] != row["origin_m01_journal_content_hash"]
                        or snapshot.get("information_id") != origin["information_id"]
                        or snapshot.get("final_hash") != origin["final_hash"]
                        or canonical_hash(snapshot, self.memory_store._canonical) != origin["snapshot_sha256"]):
                    raise XingshiIntegrityError("xingshi.formal.process_source_corrupt")
            except (ValueError, TypeError, XingshiInvalidRequest) as error:
                raise XingshiIntegrityError("xingshi.formal.process_source_corrupt") from error
            self._sources[memory_id] = (snapshot, dict(origin))
        snapshot, origin = self._sources[memory_id]
        if supplied is not None and supplied != snapshot:
            raise XingshiIntegrityError("xingshi.formal.process_source_changed")
        return snapshot, origin

    def _formal_job(self, source):
        job_id = source.job_id
        if job_id in self._jobs:
            return self._job_source_bound(source)
        if self._tables is None:
            self._tables = {row[0] for row in self.connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"xingshi_job_queue", "formal_runs"} <= self._tables:
            self._jobs[job_id] = None
            return False
        queue = self.connection.execute("SELECT * FROM xingshi_job_queue WHERE workspace_id=? AND job_id=?",
            (self.scope.workspace_id, job_id)).fetchone()
        rows = self.connection.execute("SELECT * FROM formal_runs WHERE workspace_id=? AND job_id=? LIMIT 2",
            (self.scope.workspace_id, job_id)).fetchall()
        if queue is None or not rows:
            self._jobs[job_id] = None
            return False
        if len(rows) != 1:
            raise XingshiIntegrityError("xingshi.formal.process_job_binding_corrupt")
        from xingshi_business_contracts import MODEL_KINDS
        from xingshi_jobs import XingshiJobQueue, XingshiJobQueueError
        try:
            job = XingshiJobQueue._parse(queue)
            row = rows[0]
            run = json.loads(row["record_json"])
            if (not isinstance(run, dict) or any(run.get(key) != row[key] for key in (
                    "run_id", "workspace_id", "job_id", "task_kind", "period_key", "generation", "status", "revision"))):
                raise XingshiIntegrityError("xingshi.formal.process_job_binding_corrupt")
            result = (run["task_kind"] in (*MODEL_KINDS, "monthly_backup")
                and job["job_type"] == "xingshi.formal." + run["task_kind"])
        except (ValueError, TypeError, KeyError, XingshiJobQueueError) as error:
            raise XingshiIntegrityError("xingshi.formal.process_job_binding_corrupt") from error
        self._jobs[job_id] = (job, run["task_kind"]) if result else None
        return self._job_source_bound(source)

    def _job_source_bound(self, source):
        binding = self._jobs[source.job_id]
        if binding is None:
            return False
        if source.step_id is None:
            return True
        from xingshi_business_contracts import BUSINESS_STEP
        job, task_kind = binding
        kind = BUSINESS_STEP.get(task_kind)
        step = next((item for item in job["steps"] if item["step_id"] == source.step_id), None)
        return (kind is not None and step is not None
            and step["operation"] == "xingshi.formal." + kind
            and 1 <= source.attempt <= step["attempt"] <= step["max_attempts"])

    def _audit_proven(self, memory_id):
        trail = []
        current = memory_id
        while current not in self._proven:
            snapshot, origin = self._source(current)
            candidate = _audit_source(snapshot)
            if candidate is None or not self._formal_job(candidate):
                result = False
                break
            trail.append(current)
            if candidate.parent is None:
                result = True
                break
            parent_id, final_hash = candidate.parent
            parent = self.connection.execute("SELECT * FROM formal_memory_m01_origins WHERE workspace_id=? AND information_id=? AND final_hash=?",
                (self.scope.workspace_id, parent_id, final_hash)).fetchone()
            if (parent is None or parent["origin_m01_seq"] >= origin["origin_m01_seq"]):
                result = False
                break
            if parent["destination_kind"] == "audit_only":
                # Original xjob audit-only admission is already a host proof;
                # it has no ordinary memory snapshot to reproject or rewrite.
                result = (parent["audit_job_id"] == candidate.job_id
                    and parent["memory_id"] is None and parent["destination_id"] == parent_id)
                break
            parent_memory = parent["memory_id"]
            self.read_verified(parent_memory)
            parent_snapshot, _ = self._source(parent_memory)
            parent_candidate = _audit_source(parent_snapshot)
            if parent_candidate is None or parent_candidate.job_id != candidate.job_id:
                result = False
                break
            current = parent_memory
        else:
            result = self._proven[current]
        for item in trail:
            self._proven[item] = result
        self._proven[memory_id] = result
        return result

    def process_eligible(self, verified_record, source_snapshot=None):
        self._refresh()
        memory_id = verified_record.get("canonical_memory_id")
        if (verified_record.get("record_id", memory_id) != memory_id):
            raise XingshiIntegrityError("xingshi.formal.process_record_mismatch")
        self._source(memory_id, source_snapshot)
        if memory_id not in self._records:
            # Reuse the original source DTO's proof in this exact owned epoch.
            # A write/DDL invalidation must not bless an earlier caller record.
            from mobile_maintained_source import _OrganizerAuthority
            context = self._context
            proven = context is not None and any(
                isinstance(authority, _OrganizerAuthority)
                and authority.business.memory_store is self.memory_store
                and authority.connection is self.connection and authority.scope == self.scope
                and authority._context is context and authority._epoch == self._epoch
                and memory_id in authority.verified_memories
                for authority in context["authorities"].values())
            if not proven:
                self.read_verified(memory_id)
        return not self._audit_proven(memory_id)

    def source_eligible(self, memory_id, source_snapshot=None):
        snapshot, _ = self._source(memory_id, source_snapshot)
        if _audit_source(snapshot) is None:
            return True
        record = self.read_verified(memory_id)
        return self.process_eligible(record, source_snapshot)
