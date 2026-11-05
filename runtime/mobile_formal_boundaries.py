"""Receipt-gated formal task boundaries and independent stopped-attempt exits."""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from core.beichen_hub.contracts.delivery import ResponseDeliveryResult, ResponseDeliveryStatus
from core.beichen_hub.information_control.contracts import (
    ChannelActor, ChannelNormalizedInformation, CompletenessStatus,
    GovernanceProjection, IdentityProjection, InformationActorKind,
    InformationCategory, InformationCompleteness, InformationDirection,
    InformationRelation, ProjectionEvidence, ProjectionStatus, RawEvidence,
    RawEvidenceStatus, RelationKind, RuntimeCorrelation, SourceProof,
    StructuredInformationPart, TextInformationPart, build_final_internal, canonical_json_hash,
)
from core.beichen_hub.information_control.service import InformationControlService
from core.beichen_hub.information_control.state import InformationRecordStatus
from core.beichen_hub.xingshi_graph import formal_analysis as original
from mobile_formal_context import FORMAL_CONTEXT_POLICY_VERSION
from mobile_formal_policy import CURRENT_FORMAL_POLICY_VERSION, require_current_policy, require_terminal_policy
from mobile_formal_projection import _mobile_formal_task_rules
from xingshi_business_contracts import BUSINESS_STEP, MODEL_KINDS, SUCCESS, identifier, normalize_selection
from xingshi_contracts import XingshiAccessDenied, XingshiSourceConflict
from xingshi_sqlite import XingshiSqliteDatabase


_PHASES = {"started", "completed"}
# These labels match the Android formal-memory resource names.
_CHAIN_LABELS = {
    "daily_event": "\u4e8b\u4ef6\u6574\u7406",
    "daily_cognition_and_temporary_knowledge": "\u8ba4\u77e5\u4e0e\u4e34\u65f6\u77e5\u8bc6",
    "daily_relationship_and_organization": "\u5173\u7cfb\u4e0e\u7ec4\u7ec7",
    "weekly_journal": "\u5468\u8bb0", "monthly_journal": "\u6708\u8bb0", "yearly_journal": "\u5e74\u8bb0",
}
_DDL = ("""CREATE TABLE formal_boundary_records (
    workspace_id TEXT NOT NULL, formal_run_id TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('started','completed')),
    record_json TEXT NOT NULL CHECK(json_valid(record_json)),
    PRIMARY KEY(workspace_id,formal_run_id,phase))""",)


class MobileFormalBoundaryError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _boundary_text(phase, data):
    chain = data["chain_display_name"]
    source_range = data["source_range_label"]
    selection = data["range"].get("source_selection")
    selected_count = selection.get("source_id_count", 0) if selection else 0
    selected_notice = (
        f"\n本次仅整理选定的{selected_count}条记忆，不代表整个记忆库均已整理。"
        if selected_count else "")
    if phase == "started":
        return (f"已发起{chain}。来源时间范围：{source_range}。"
            f"\n所属周期：{data['period_key']}。\n任务目标与注意事项：{data['standard_goal']}"
            + selected_notice)
    if phase in {"failed", "cancelled", "abandoned"}:
        ending = {"failed": "\u5931\u8d25", "cancelled": "\u53d6\u6d88", "abandoned": "\u653e\u5f03"}[phase]
        return (f"\u672c\u6b21{chain}\u4efb\u52a1\u5df2{ending}\u3002\u6765\u6e90\u65f6\u95f4\u8303\u56f4\uff1a{source_range}\u3002"
            "\n\u6574\u7406\u672a\u6210\u529f\u5b8c\u6210\uff0c\u6574\u7406\u622a\u6b62\u65f6\u95f4\u672a\u63a8\u8fdb\u3002"
            "\u539f\u8bb0\u5f55\u3001\u6765\u6e90\u4e0e\u4efb\u52a1\u8d26\u672c\u4fdd\u7559\u4f9b\u6838\u5bf9\uff0c\u4e0d\u8868\u793a\u5df2\u6e05\u8d26\u3002" + selected_notice)
    if phase != "completed":
        raise MobileFormalBoundaryError("xingshi.formal.boundary_phase_invalid")
    cutoff = data["completion"]["organized_through_unix_ms"]
    through = datetime.fromtimestamp(cutoff / 1000, timezone.utc).astimezone(
        ZoneInfo(data["timezone_name"])).isoformat(sep=" ", timespec="milliseconds")
    return (f"已完成{chain}。来源时间范围：{source_range}。"
        f"\n上次整理时间截至{through}。业务完成回执已确认。" + selected_notice)


class _BoundaryPublisher:
    """Narrow Android adapter over the original information-control owner.

    Unlike its generic lifecycle helper, a task boundary does not inherit the
    source's audit-only disposition. The source itself is never changed.
    """

    def __init__(self, service):
        if type(service) is not InformationControlService:
            raise MobileFormalBoundaryError("xingshi.formal.boundary_information_owner_invalid")
        self.service = service

    @staticmethod
    def channel(source, *, information_id, key, phase, data, observed_at, run_id):
        return ChannelNormalizedInformation(
            information_id=information_id, idempotency_key=key,
            category=InformationCategory.SYSTEM_NOTIFICATION,
            direction=InformationDirection.INTERNAL, external_time=None,
            queued_at=observed_at, path=source.path,
            actor=ChannelActor(kind=InformationActorKind.SYSTEM_COMPONENT,
                channel_account_id="beichen.runtime.lifecycle",
                display_name_snapshot="\u5317\u8fb0\u8fd0\u884c\u5185\u6838", channel_role="runtime"),
            target=source.target, audience=source.audience,
            content=(StructuredInformationPart(part_id=information_id + ":part:0",
                content_type="beichen.runtime.lifecycle.formal_boundary_" + phase,
                data={"event_name": "formal_boundary_" + phase, **data}),
                TextInformationPart(part_id=information_id + ":part:1", text=_boundary_text(phase, data))),
            relations=(InformationRelation(kind=RelationKind.CAUSED_BY, reference_id=run_id),
                InformationRelation(kind=RelationKind.REPLY, reference_id=source.information_id,
                    reference_revision=source.final_hash)),
            source_proof=SourceProof(connector_id="beichen.runtime.lifecycle",
                adapter="beichen.runtime", protocol="runtime-lifecycle-v1",
                normalization_version="runtime-lifecycle-v1"),
            raw_evidence=RawEvidence(status=RawEvidenceStatus.UNAVAILABLE),
            completeness=InformationCompleteness(status=CompletenessStatus.COMPLETE))

    def publish(self, channel, *, run_id, step_id):
        service = self.service
        observed_at = channel.queued_at
        record = service._repository.register_internal_boundary(
            channel, observed_at=observed_at, run_id=run_id)
        if record.final_information is None:
            evidence = (ProjectionEvidence(provider="beichen.runtime.lifecycle",
                evidence_id=channel.idempotency_key, revision="runtime-lifecycle-v1"),)
            final = build_final_internal(channel,
                observed_at=record.boundary_at or observed_at,
                experience_order=record.experience_order or 1,
                standardized_at=datetime.now(timezone.utc),
                identity=IdentityProjection(status=ProjectionStatus.RESOLVED,
                    revision="beichen.runtime.lifecycle:v1", evidence=evidence,
                    canonical_subject_id="system:beichen.runtime.lifecycle",
                    canonical_display_name="\u5317\u8fb0\u8fd0\u884c\u5185\u6838"),
                governance=GovernanceProjection(status=ProjectionStatus.RESOLVED,
                    revision="beichen.runtime.lifecycle:v1", evidence=evidence,
                    administrative_identity=False, allowed_scopes=("runtime.lifecycle.observe",),
                    denied_scopes=("system.admin",)),
                source_revision=canonical_json_hash({"event_name": channel.content[0].data["event_name"],
                    "data": channel.content[0].data, "protocol": "runtime-lifecycle-v1"}),
                runtime=RuntimeCorrelation(run_id=run_id, step_id=step_id))
            record = service._repository.finalize(record.information_id, final,
                expected_revision=record.revision, _current=record)
        record = service._ensure_journaled(record)
        if record.final_information is None:
            raise MobileFormalBoundaryError("xingshi.formal.boundary_not_journaled")
        service._observe_final_information(record.final_information, event_id=record.information_id)

    def receipt(self, saved):
        """Read-only recovery, including append-success/mark-journaled-unknown."""
        service = self.service
        record = service._repository.query(saved["information_id"])
        if record is None or record.final_information is None:
            return None
        if (record.status in {InformationRecordStatus.CONFLICT, InformationRecordStatus.FAILED}
                or record.channel_information.model_dump(mode="json") != saved["channel"]
                or record.run_id != saved["beichen_run_id"]):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_publication_conflict")
        final = record.final_information
        request = service._append_request(final)
        receipt = service._journal.find_receipt(producer_id=request.producer_id,
            idempotency_key=request.idempotency_key)
        if receipt is None:
            return None
        entry = service._journal.get(str(receipt.entry_id))
        if (getattr(entry, "content_hash", None) != receipt.content_hash
                or getattr(entry, "sequence", None) != receipt.sequence):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_m01_receipt_invalid")
        snapshot = entry.envelope.content.inline_snapshot
        if snapshot is None:
            resolver = getattr(service._journal, "snapshot_for_entry", None)
            if not callable(resolver):
                raise MobileFormalBoundaryError("xingshi.formal.boundary_m01_receipt_invalid")
            snapshot = resolver(entry, final)
        if snapshot != final.model_dump(mode="json"):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_m01_receipt_invalid")
        return final, receipt


class MobileFormalBoundaryRecorder:
    def __init__(self, host, business, scope, *, kernel=None):
        self.host, self.business, self.scope = host, business, scope
        self.kernel = kernel if kernel is not None else host._formal_kernel
        self._lock = threading.RLock()
        self._path = host.database.path.parent / "formal_boundary_state.sqlite3"
        self._authorize()
        self._publisher = _BoundaryPublisher(host.app.information_control)

    def _authorize(self):
        if (self.host.scope != self.scope or self.business.database is not self.host.database
                or self.business.memory_store is not self.host.memory
                or self.kernel is None or self.kernel.host is not self.host
                or self.kernel.scope != self.scope or self.kernel.business is not self.business
                or self.host.app is None or getattr(self.host, "_closed", False)):
            raise XingshiAccessDenied("xingshi.formal.boundary_scope_invalid")
        self.kernel.authorize()

    def _notification_memory_binding(self):
        """Resolve the real M01 destination, independently of the task DATA scope."""
        from mobile_xingshi_namespace import NamespaceFormalHostView, MobileXingshiNamespaceRegistry
        root = self.host.original_host if isinstance(self.host, NamespaceFormalHostView) else self.host
        self._authorize()
        with root.identity.authenticated_operation():
            if (root._closed or root.memory is not self.host.memory or root.database is not self.host.database
                    or root.app is not self.host.app):
                raise XingshiAccessDenied("xingshi.formal.boundary_notification_scope_invalid")
            root.governance.authorize(root.scope, action="formal_memory.read")
            registry = root.namespace_registry
            if registry is None:
                if root.scope != self.scope:
                    raise XingshiAccessDenied("xingshi.formal.boundary_notification_scope_invalid")
                scope, namespace_hash = root.scope, None
            else:
                if (type(registry) is not MobileXingshiNamespaceRegistry or registry is not self.host.namespace_registry
                        or registry.identity is not root.identity or registry.target_scope != root.scope):
                    raise XingshiAccessDenied("xingshi.formal.boundary_notification_scope_invalid")
                registry.require_active()
                scope = registry.write_scope
                if (root.cognition_scope != scope or root.cognition_scopes != registry.scopes or scope not in registry.scopes):
                    raise XingshiAccessDenied("xingshi.formal.boundary_notification_scope_invalid")
                registry.storage_authority(scope).authorize(scope, action="formal_memory.read")
                namespace_hash = canonical_json_hash(registry.certificate)
            root.memory._authorize(scope, "formal_memory.read")
            with root.database.transaction(write=False) as db:
                root.memory._binding(db, scope)
            self._authorize()
            proof = {"schema_version": 1, "workspace_id": scope.workspace_id,
                "person_id": scope.person_id, "source_scope_id": scope.source_scope_id,
                "namespace_certificate_sha256": namespace_hash}
            return scope, proof

    def _notification_readback(self, saved, final, journal, *, catch_up=False):
        scope, proof = self._notification_memory_binding()
        expected = saved.get("notice_memory_binding")
        if expected is None and proof["namespace_certificate_sha256"] is not None:
            # Old namespace intents did not prove the M01 destination. Never
            # fill that missing authority from today's write scope.
            return None
        if expected is not None and expected != proof:
            raise XingshiAccessDenied("xingshi.formal.boundary_notification_scope_changed")
        readback = self.host.memory.formal_memory_recovery_readback(scope, final.information_id, final.final_hash)
        if readback is None and catch_up:
            self.host.catch_up()
            if self._notification_memory_binding() != (scope, proof):
                raise XingshiAccessDenied("xingshi.formal.boundary_notification_scope_changed")
            readback = self.host.memory.formal_memory_recovery_readback(scope, final.information_id, final.final_hash)
        recalled = None if readback is None else self.host.memory.get_formal_memory(scope, readback["canonical_memory_id"])
        if self._notification_memory_binding() != (scope, proof):
            raise XingshiAccessDenied("xingshi.formal.boundary_notification_scope_changed")
        if readback is not None and (recalled is None or readback["origin_m01_seq"] != journal.sequence
                or readback["journal_content_hash"] != journal.content_hash or readback["workspace_id"] != scope.workspace_id):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_not_ordinary_memory")
        return readback

    @contextmanager
    def _state(self):
        self._authorize()
        database = XingshiSqliteDatabase(self._path)
        try:
            database.initialize_schema("xingshi.formal.boundaries", 1, _DDL)
            yield database
        finally:
            database.close()

    def _load(self, database, run_id, phase):
        with database.transaction(write=False) as db:
            row = db.execute("SELECT record_json FROM formal_boundary_records "
                "WHERE workspace_id=? AND formal_run_id=? AND phase=?",
                (self.scope.workspace_id, run_id, phase)).fetchone()
        if row is None:
            return None
        value = json.loads(row[0])
        if any(value.get(key) != expected for key, expected in (
                ("workspace_id", self.scope.workspace_id), ("formal_run_id", run_id),
                ("person_id", self.scope.person_id), ("source_scope_id", self.scope.source_scope_id),
                ("phase", phase))):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_state_corrupt")
        return value

    def _save(self, database, saved):
        self._authorize()
        with database.transaction() as db:
            db.execute("UPDATE formal_boundary_records SET record_json=? "
                "WHERE workspace_id=? AND formal_run_id=? AND phase=?",
                (json.dumps(saved, ensure_ascii=False, separators=(",", ":")),
                    self.scope.workspace_id, saved["formal_run_id"], saved["phase"]))

    def _run(self, run_id, *, terminal=False):
        self._authorize()
        run = self.business.get_run(self.scope, identifier(run_id))
        policy = require_terminal_policy if terminal else require_current_policy
        policy(self.business, self.scope, run_id)
        if run["task_kind"] not in MODEL_KINDS:
            raise MobileFormalBoundaryError("xingshi.formal.boundary_task_invalid")
        return run

    def _execution(self, run):
        steps = [step for step in self.business.list_steps(self.scope, run["run_id"])
            if step["step_kind"] == BUSINESS_STEP[run["task_kind"]]]
        if not steps:
            return None
        if len(steps) != 1:
            raise MobileFormalBoundaryError("xingshi.formal.boundary_execution_ambiguous")
        step = steps[0]
        try:
            binding = self.business.get_execution(self.scope, formal_run_id=run["run_id"],
                step_id=step["step_id"], attempt=step["attempt"])
        except XingshiSourceConflict as error:
            if error.args != ("xingshi.formal.execution_not_registered",):
                raise
            return None
        record = self.host.app.runtime_state.run_repository.get(binding["beichen_run_id"])
        if self.kernel.trusted_execution(binding["beichen_run_id"], record) != binding:
            raise MobileFormalBoundaryError("xingshi.formal.boundary_execution_invalid")
        if record.root_event.source.metadata.get("mobile_formal_context_policy") != FORMAL_CONTEXT_POLICY_VERSION:
            raise MobileFormalBoundaryError("xingshi.formal.boundary_legacy_policy_unsupported")
        source_record = self.host.app.information_control._repository.query(event_id=binding["root_event_id"])
        if (source_record is None or source_record.status != InformationRecordStatus.JOURNALED
                or source_record.final_information is None or source_record.journal_receipt is None):
            return None
        source = source_record.final_information
        if (source_record.run_id != binding["beichen_run_id"]
                or source.path.stable_endpoint != "module:xingshi_graph"
                or source.path.activity_scope != "activity:" + run["job_id"]):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_source_scope_invalid")
        return step, binding, record, source

    def _task_data(self, run):
        selection, start, end = normalize_selection(run.get("source_selection"), run)
        selection_metadata = None if selection is None else {
            "selection_sha256": canonical_json_hash(selection),
            "start_at": selection.get("start_at"), "end_before": selection.get("end_before"),
            "source_id_count": len(selection["source_ids"]),
            "source_ids_sha256": canonical_json_hash(selection["source_ids"])}
        zone = ZoneInfo(run["timezone_name"])

        def display_range(first, last, *, open_start=False):
            first_text = ("\u672a\u6307\u5b9a\u8d77\u59cb\u65f6\u95f4" if open_start else
                datetime.fromtimestamp(first / 1000, timezone.utc).astimezone(zone).isoformat(
                    sep=" ", timespec="milliseconds"))
            last_text = datetime.fromtimestamp(last / 1000, timezone.utc).astimezone(zone).isoformat(
                sep=" ", timespec="milliseconds")
            return first_text + " - " + last_text + " (\u7ed3\u675f\u65f6\u95f4\u4e0d\u542b)"

        return {"schema_version": 1, "workspace_id": self.scope.workspace_id,
            "formal_run_id": run["run_id"], "job_id": run["job_id"],
            "chain_name": run["task_kind"], "chain_display_name": _CHAIN_LABELS[run["task_kind"]],
            "period_key": run["period_key"],
            "timezone_name": run["timezone_name"],
            "period_range_label": display_range(run["window_start_unix_ms"], run["window_end_exclusive_unix_ms"]),
            "source_range_label": display_range(start, end, open_start=start == 0),
            "range": {"window_start_unix_ms": start, "window_end_exclusive_unix_ms": end,
                "source_selection": selection_metadata},
            "standard_goal": _mobile_formal_task_rules(
                original.XingshiFormalTaskKind(run["task_kind"]))}

    @staticmethod
    def _result(saved):
        return {key: _copy(saved.get(key)) for key in ("schema_version", "workspace_id",
            "formal_run_id", "phase", "state", "information_id", "m01_sequence",
            "canonical_memory_id", "cleanup_state")}

    def _empty(self, run_id, phase, state):
        return self._result({"schema_version": 1, "workspace_id": self.scope.workspace_id,
            "formal_run_id": run_id, "phase": phase, "state": state})

    def _recover(self, database, saved):
        published = self._publisher.receipt(saved)
        if published is None:
            return saved
        final, receipt = published
        readback = self._notification_readback(saved, final, receipt, catch_up=True)
        if readback is None:
            return saved
        changed = {**saved, "state": "boundary_recorded", "m01_sequence": receipt.sequence,
            "final_hash": final.final_hash, "canonical_memory_id": readback["canonical_memory_id"],
            "memory_readback_sha256": readback["readback_sha256"]}
        if changed["phase"] == "completed" and changed.get("cleanup_state") == "pending_publication":
            changed["cleanup_state"] = "pending_cleanup"
        if changed != saved:
            self._save(database, changed)
        return changed

    def _once(self, database, run, execution, phase, data):
        _, binding, _, source = execution
        _, notice_memory_binding = self._notification_memory_binding()
        key = "formal-boundary:" + canonical_json_hash({"workspace_id": self.scope.workspace_id,
            "formal_run_id": run["run_id"], "phase": phase})
        information_id = key[:56]
        observed_at = datetime.fromtimestamp(self.host.now() / 1000, timezone.utc)
        channel = self._publisher.channel(source, information_id=information_id, key=key,
            phase=phase, data=data, observed_at=observed_at, run_id=binding["beichen_run_id"])
        saved = {"schema_version": 1, "workspace_id": self.scope.workspace_id,
            "person_id": self.scope.person_id, "source_scope_id": self.scope.source_scope_id,
            "formal_run_id": run["run_id"], "phase": phase, "state": "pending_unknown",
            "information_id": information_id, "beichen_run_id": binding["beichen_run_id"],
            "step_id": binding["step_id"], "channel": channel.model_dump(mode="json"),
            "notice_memory_binding": notice_memory_binding,
            "cleanup_state": "pending_publication" if phase == "completed" else "not_applicable"}
        self._authorize()
        # Persist the effect intent before entering the original publisher. A
        # crash or exception can only read its receipt; it cannot emit again.
        with database.transaction() as db:
            row = db.execute("SELECT record_json FROM formal_boundary_records "
                "WHERE workspace_id=? AND formal_run_id=? AND phase=?",
                (self.scope.workspace_id, run["run_id"], phase)).fetchone()
            if row is None:
                db.execute("INSERT INTO formal_boundary_records VALUES (?,?,?,?)",
                    (self.scope.workspace_id, run["run_id"], phase,
                        json.dumps(saved, ensure_ascii=False, separators=(",", ":"))))
        if row is not None:
            return self._recover(database, self._load(database, run["run_id"], phase))
        try:
            with self.host.identity.authenticated_operation():
                self._authorize()
                self._publisher.publish(channel, run_id=binding["beichen_run_id"], step_id=binding["step_id"])
        except Exception as error:
            # The service may have committed M01 before an observer failed.
            # Recovery must not invoke publish/register/append a second time.
            saved = {**saved, "publication_error_code": getattr(error, "code",
                "xingshi.formal.boundary_publication_unknown")}
            self._save(database, saved)
        return self._recover(database, saved)

    def begin(self, formal_run_id):
        with self._lock:
            run = self._run(formal_run_id)
            # A stored start may recover its receipt after an attempt ended;
            # never manufacture a new start for a legacy or terminal run.
            if self._path.is_file():
                with self._state() as database:
                    saved = self._load(database, formal_run_id, "started")
                    if saved is not None:
                        return self._result(self._recover(database, saved))
            if run["status"] not in {"queued", "running"}:
                raise MobileFormalBoundaryError("xingshi.formal.boundary_start_not_active")
            execution = self._execution(run)
            if execution is None:
                return self._empty(formal_run_id, "started", "pending_source")
            data = {**self._task_data(run), "ledger_requirement": {
                "activation": "model_decides_if_needed",
                "purpose": "current_task_plan_progress_results_and_recovery",
                "update_when": "meaningful_progress_phase_or_result_changes",
                "completion": "stage_and_review_model_results_then_clear_own_existing_ledger_before_model_final; "
                    "host_verifies_commit_watermark_and_ack_afterwards"},
                "context_policy": {
                    "internal_organizing_history": "process_slot_only",
                    "organizing_readouts": "not_ordinary_memory",
                    "memory_queries": "query_directly_for_questions_verification_or_research",
                    "repeated_queries": "not_recommended_without_a_new_reason"}}
            with self._state() as database:
                saved = self._once(database, run, execution, "started", data)
            return self._result(saved)

    def retire(self, formal_run_id, phase, *, ticket=None):
        from mobile_formal_terminal_exit import record_terminal_exit
        with self._lock:
            return record_terminal_exit(self, formal_run_id, phase, ticket=ticket)

    def _completion_evidence(self, run, execution):
        step, binding, record, _ = execution
        receipt = self.business.get_run_receipt(self.scope, run["run_id"])
        job = self.business.jobs.get(self.scope, run["job_id"])
        if (run["status"] not in SUCCESS or receipt is None
                or receipt.get("run_id") != run["run_id"] or receipt.get("status") != run["status"]
                or step["status"] not in SUCCESS or step.get("beichen_run_id") != binding["beichen_run_id"]
                or job is None or job["state"] != "succeeded"
                or job["workspace_id"] != self.scope.workspace_id or job["created_by"] != self.scope.person_id
                or record.state.status.value != "completed"):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_completion_unconfirmed")
        projection = self.business.get_completed_projection(self.scope, run["run_id"])
        if (projection["run_id"] != run["run_id"] or projection["period_key"] != run["period_key"]
                or projection["last_completed_at_unix_ms"] != receipt["completed_at_unix_ms"]
                or projection["organized_through_unix_ms"] != normalize_selection(run.get("source_selection"), run)[2] - 1):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_progress_unconfirmed")
        metadata = record.root_event.source.metadata
        ticket = original.XingshiFormalJobRef.model_validate({
            **{key: run.get(key) for key in ("run_id", "job_id", "timezone_name",
                "window_start_unix_ms", "window_end_exclusive_unix_ms", "generation",
                "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256")},
            **{key: binding[key] for key in ("step_id", "attempt", "beichen_run_id", "input_sha256")},
            "target_journal_binding_sha256": metadata["formal_target_journal_binding_sha256"]})
        original.validate_formal_run_record(record, ticket)
        outcome = self.kernel.artifacts.load_outcome(ticket)
        prepared = self.kernel.artifacts.load_prepared_outcome(ticket)
        ack_raw = self.kernel.artifacts.load_ack_receipt(ticket)
        prepared_result = prepared.get("result") if isinstance(prepared, dict) else None
        if (not isinstance(outcome, dict) or not isinstance(prepared, dict) or not isinstance(ack_raw, dict)
                or outcome.get("state") != "succeeded" or outcome.get("output_kind") != "proposal"
                or outcome.get("output_contract_version") != "xingshi.proposal.v1"
                or outcome.get("output_sha256") != step.get("output_sha256")
                or any(outcome.get(key) != value for key, value in ticket.model_dump(mode="json").items())
                or prepared.get("job_ref") != ticket.model_dump(mode="json")
                or prepared.get("phase") != "prepared"
                or (prepared.get("ack_intent") or {}).get("response_id") != outcome.get("response_id")
                or not isinstance(outcome.get("response_outbox"), dict)
                or outcome["response_outbox"].get("response_id") != ack_raw.get("response_id")
                or not isinstance(prepared_result, dict) or prepared_result.get("response_outbox") is not None
                or any(prepared_result.get(key) != outcome.get(key) for key in (
                    "state", "output_kind", "output_contract_version", "output_sha256", "response_id"))):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_ack_unconfirmed")
        ack = ResponseDeliveryResult.model_validate(ack_raw)
        inspected = self.host.app.runtime.inspect_response(outcome["response_id"])
        response = inspected.response
        if (ack.status != ResponseDeliveryStatus.DELIVERED or ack.response_id != outcome["response_id"]
                or inspected.status != ResponseDeliveryStatus.DELIVERED or response is None
                or ack.response is None or ack.response.response_id != response.response_id
                or ack.response.kind.value != "final" or str(ack.response.run_id) != binding["beichen_run_id"]
                or ack.response.inbound_event_id != record.root_event.event_id
                or ack.response.reply_target != record.root_event.reply_target
                or response.kind.value != "final"
                or str(response.run_id) != binding["beichen_run_id"]
                or response.inbound_event_id != record.root_event.event_id
                or response.reply_target != record.root_event.reply_target):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_ack_unconfirmed")
        context = self.kernel.formal_context_evidence(binding["beichen_run_id"])
        if (not isinstance(context, dict) or context.get("schema_version") != 1
                or context.get("managed_policy_version") != CURRENT_FORMAL_POLICY_VERSION
                or context.get("context_policy") != FORMAL_CONTEXT_POLICY_VERSION
                or context.get("terminal_state") != "completed"
                or not context.get("finish_execution_id")
                or context.get("finish_decision") not in {"completed", "noop"}
                or not context.get("logical_work_thread_id")
                or type(context.get("thread_work_generation")) is not int or context["thread_work_generation"] < 1
                or any(context.get(key) != binding[key] for key in ("formal_run_id", "job_id", "step_id",
                    "attempt", "beichen_run_id", "input_sha256", "source_manifest_sha256"))):
            raise MobileFormalBoundaryError("xingshi.formal.boundary_context_unconfirmed")
        return {"receipt": receipt, "projection": projection, "ack": ack_raw, "context": context}

    def complete(self, formal_run_id):
        with self._lock:
            run = self._run(formal_run_id)
            if run["status"] not in SUCCESS:
                raise MobileFormalBoundaryError("xingshi.formal.boundary_completion_unconfirmed")
            execution = self._execution(run)
            if execution is None:
                raise MobileFormalBoundaryError("xingshi.formal.boundary_completion_unconfirmed")
            evidence = self._completion_evidence(run, execution)
            with self._state() as database:
                started = self._load(database, formal_run_id, "started")
                if started is None:
                    raise MobileFormalBoundaryError("xingshi.formal.boundary_start_missing")
                started = self._recover(database, started)
                if started["state"] != "boundary_recorded":
                    return self._empty(formal_run_id, "completed", "pending_unknown")
                receipt = evidence["receipt"]
                summary = self._task_data(run)
                summary.pop("standard_goal")
                data = {**summary, "completion": {
                    **{key: receipt[key] for key in ("receipt_id", "status", "result_sha256", "completed_at_unix_ms")},
                    "organized_through_unix_ms": evidence["projection"]["organized_through_unix_ms"],
                    "terminal_response_id": evidence["ack"]["response_id"],
                    "terminal_ack_sha256": canonical_json_hash(evidence["ack"]),
                    "context_terminal_evidence_sha256": evidence["context"]["evidence_sha256"]}}
                saved = self._once(database, run, execution, "completed", data)
                if saved["state"] == "boundary_recorded" and saved["cleanup_state"] != "released":
                    try:
                        released = self.kernel.release_formal_context(execution[1]["beichen_run_id"])
                        if not isinstance(released, dict) or released.get("state") != "released":
                            raise MobileFormalBoundaryError("xingshi.formal.boundary_cleanup_receipt_unavailable")
                        saved = {**saved, "cleanup_state": "released"}
                    except Exception:
                        saved = {**saved, "cleanup_state": "pending_cleanup"}
                    self._save(database, saved)
            return self._result(saved)

    def status(self, formal_run_id, phase):
        if phase not in _PHASES:
            raise MobileFormalBoundaryError("xingshi.formal.boundary_phase_invalid")
        with self._lock:
            self._run(formal_run_id)
            if not self._path.is_file():
                return self._empty(formal_run_id, phase, "not_recorded")
            with self._state() as database:
                saved = self._load(database, formal_run_id, phase)
                return self._result(self._recover(database, saved)) if saved is not None else self._empty(
                    formal_run_id, phase, "not_recorded")
