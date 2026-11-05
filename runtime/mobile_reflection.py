"""Task-bound Android reflection owner over the original Notebook protocol.

The desktop flow is xingshi_formal.rs 9525-10180. Only its host coordination
and bounded evidence assembly live here; semantic drafts, preparation, results,
outbox, immutable candidates and governance remain their original owners.
"""
from __future__ import annotations

import copy
import hashlib
import json
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from core.beichen_hub.xingshi_graph import formal_analysis as original
from core.beichen_hub.xingshi_graph.notebook_v3 import _valid_reflection_evidence
from xingshi_business_contracts import DATASETS, normalize_selection
from xingshi_contracts import XingshiAccessDenied, XingshiInvalidRequest, checked_hash
from xingshi_projection import timezone_for_name


_TASK = "daily_cognition_and_temporary_knowledge"
_SUCCESS = {"completed", "completed_noop"}
_MAX_RECORDS = 1024
_MAX_PREFLIGHT_BYTES = 256 * 1024
_MAX_SNAPSHOT_BYTES = 1024 * 1024
_MAX_BUNDLE_BYTES = 768 * 1024
_BATCH_BYTES = 512 * 1024
_REJECTION_CODES = frozenset({
    "xingshi.formal.self_reflection_target_missing",
    "xingshi.formal.self_reflection_candidate_invalid",
    "notebook.reflection_score_not_allowed", "notebook.reflection_score_required",
    "notebook.reflection_governance_not_allowed",
    "notebook.reflection_governance_document_required",
})


class MobileReflectionError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class _EvidenceUnavailable(Exception):
    pass


def _fail(suffix):
    raise MobileReflectionError("xingshi.formal.reflection_" + suffix)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"))


def _bytes(value):
    return len(_json(value).encode("utf-8"))


def _stamp(milliseconds):
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat()


def _source_cutoff(run):
    end = run["window_end_exclusive_unix_ms"]
    selection = run.get("source_selection")
    if run.get("trigger_kind") == "manual" and isinstance(selection, dict) and "end_before" in selection:
        end = min(end, normalize_selection(selection, run)[2])
    return end


def _milliseconds(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        _fail("timestamp_invalid")
    return int(parsed.timestamp() * 1000)


def _hash(value):
    return original._sha256_json(value)


def _valid_hash(value):
    try:
        checked_hash(value)
        return True
    except XingshiInvalidRequest:
        return False


def _validate_target(request, value, *, preview=False):
    dto = (original.XingshiReflectionTaskPreviewReceipt if preview
           else original.XingshiReflectionTargetReceipt)
    result = dto.model_validate(value).model_dump(mode="json")
    field = "preview_receipt_sha256" if preview else "target_receipt_sha256"
    if (any(result.get(key) != item for key, item in request.items())
            or result["target"]["content_sha256"] != hashlib.sha256(
                result["target"]["content"].encode("utf-8")).hexdigest()
            or result["input_sha256"] != _hash(request)
            or result[field] != _hash({key: item for key, item in result.items() if key != field})):
        _fail("preview_response_invalid" if preview else "target_response_invalid")
    return result


def _validate_context(context, evidence):
    result = original.XingshiReflectionTaskContext.model_validate(context).model_dump(mode="json")
    preview = result["preview"]
    if evidence is None:
        if result["evidence_available"] or result["evidence_coverage_sha256"] is not None:
            _fail("context_invalid")
    elif (result["eligibility"] != "due" or not _valid_reflection_evidence(evidence,
            field_key=preview["target"]["field_key"], target_revision=preview["target"]["revision"],
            window_start=preview["target"]["modified_at"], window_end=preview["daily_cutoff"])
            or result["evidence_coverage_sha256"] != evidence["coverage_sha256"]
            or _bytes(evidence) > _MAX_BUNDLE_BYTES):
        _fail("context_invalid")
    return result


def _validate_prepare(request, evidence, value):
    result = original.XingshiReflectionPrepareReceipt.model_validate(value).model_dump(mode="json")
    expected = {key: item for key, item in request.items()
                if key not in {"target_receipt", "evidence_artifact"}}
    input_value = {**expected, "target_receipt": request["target_receipt"], "evidence_bundle": evidence}
    window = result["evidence_window"]
    window_valid = (window is None and not result["score_allowed"]) or (
        result["score_allowed"] and evidence is not None and window == {
            key: evidence[key] for key in ("window_start", "window_end_exclusive", "record_count",
                "source_fingerprint_sha256", "p0_batch_refs", "coverage_sha256")})
    if (any(result.get(key) != item for key, item in expected.items())
            or result["target"] != request["target_receipt"]["target"]
            or result["execution_id"] != "NRE_" + _hash([
                expected["formal_run_id"], expected["formal_step_id"]])[:40]
            or result["input_sha256"] != _hash(input_value)
            or result["receipt_sha256"] != _hash({key: item for key, item in result.items()
                                                  if key != "receipt_sha256"})
            or not window_valid):
        _fail("prepare_response_invalid")
    return result


def _validate_submit(prepare, draft, value):
    required = {"schema_version", "execution_id", "review_id", "score", "decision", "state",
        "governance_request_id", "result_artifact_ref", "result_artifact_sha256", "receipt_sha256"}
    score = None if prepare["eligibility"] == "already_reviewed" else draft["score"]
    if (not isinstance(value, dict) or set(value) != required or value["schema_version"] != 1
            or value["execution_id"] != prepare["execution_id"] or value["score"] != score
            or any(not isinstance(value[key], str) or not value[key].strip()
                   for key in ("decision", "state", "result_artifact_ref"))
            or not _valid_hash(value["result_artifact_sha256"])
            or value["receipt_sha256"] != _hash({key: item for key, item in value.items()
                                                 if key != "receipt_sha256"})):
        _fail("submit_response_invalid")
    return copy.deepcopy(value)


def _notebook_compatible(context, draft):
    disposition, score = draft["disposition"], draft["score"]
    if context["eligibility"] == "due":
        return ((score is not None and 1 <= score <= 8 and disposition in {"no_change", "update_reference"})
            or (score in {9, 10} and disposition in {"replace_persona_prompt", "replace_work_mode_prompt"}))
    return (context["eligibility"] == "empty" and score is None and disposition == "update_reference"
            and bool((draft["reference_content"] or "").strip()))


def build_evidence_bundle(snapshot, *, window_start, window_end):
    """Preserve desktop record identity and coverage; never return a prefix."""
    if (_bytes(snapshot) > _MAX_SNAPSHOT_BYTES
            or len(snapshot["records"]) + len(snapshot["supporting_records"]) > _MAX_RECORDS):
        raise _EvidenceUnavailable("android_evidence_budget")
    items = [("formal-memory:" + row["canonical_memory_id"] + ":r" + str(row["revision"]),
              _json({"evidence_kind": "formal_memory", "payload": row})) for row in snapshot["records"]]
    items += [(row["record_ref"], _json(row)) for row in snapshot["supporting_records"]]
    batches, refs, lines, size = [], [], [], 0

    def flush():
        if not lines:
            return
        content = "\n".join(lines)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        batches.append({"batch_ref": f"reflection-p0:{len(batches)}:{digest}",
            "record_refs": list(refs), "content": content, "batch_sha256": digest})

    for record_ref, encoded in items:
        length = len(encoded.encode("utf-8"))
        if length > _BATCH_BYTES:
            raise _EvidenceUnavailable("android_record_budget")
        if lines and size + 1 + length > _BATCH_BYTES:
            flush()
            refs, lines, size = [], [], 0
        size += length + bool(lines)
        refs.append(record_ref)
        lines.append(encoded)
    flush()
    bundle = {"schema_version": 1, "field_key": "self_reflection_reference",
        "target_revision": snapshot["target_revision"], "window_start": window_start,
        "window_end_exclusive": window_end, "record_count": len(items),
        "source_fingerprint_sha256": snapshot["source_fingerprint_sha256"],
        "p0_batch_refs": [batch["batch_ref"] for batch in batches], "p0_batches": batches,
        "coverage_complete": True}
    bundle["coverage_sha256"] = _hash(bundle)
    if _bytes(bundle) > _MAX_BUNDLE_BYTES:
        raise _EvidenceUnavailable("android_bundle_budget")
    return original.XingshiReflectionEvidenceBundle.model_validate(bundle).model_dump(mode="json")


class MobileReflection:
    def __init__(self, host, *, load_record, save_record):
        self.host, self.scope = host, host.scope
        self.business = host.ensure_business()
        self.kernel = host.ensure_formal_kernel()
        self._load, self._save = load_record, save_record

    def _ready(self, run, record, *, finalized=False):
        self.kernel.authorize()
        if (self.scope != self.host.scope or record.get("run_id") != run["run_id"]
                or record.get("job_id") != run["job_id"]
                or (record.get("auth_session_id"), record.get("auth_generation")) != (
                    self.scope.auth_session_id, self.scope.auth_generation)):
            raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
        current = self.business.get_run(self.scope, run["run_id"])
        if (current["status"] not in (_SUCCESS if finalized else {"running"})
                or current["task_kind"] != _TASK
                or any(current.get(key) != run.get(key) for key in ("job_id", "workspace_id",
                    "source_manifest_sha256", "window_end_exclusive_unix_ms", "period_key", "timezone_name",
                    "trigger_kind", "source_selection"))):
            _fail("binding_mismatch")
        return current

    def _owned(self, run, record, fence, *, finalized=False):
        self._ready(run, record, finalized=finalized)
        self.business.jobs.assert_owned_step_lease(self.scope, run["job_id"], record["worker_id"],
            fence["step_id"], fence["attempt"], self.host.now())

    def _persist(self, run, record, checkpoint, *, fence, context=None):
        self._owned(run, record, fence, finalized=fence["step_id"] == "05-finalize")
        value = dict(record, reflection_checkpoint=copy.deepcopy(checkpoint))
        if context is not None:
            value["reflection_context"] = context
        return self._save(value)

    def _freeze(self, run, preview):
        start = _milliseconds(preview["target"]["modified_at"])
        day = datetime.strptime(run["period_key"], "%Y-%m-%d").date()
        monday = day - timedelta(days=day.weekday())
        week_start = int(datetime.combine(monday, datetime.min.time(),
            tzinfo=timezone_for_name(run["timezone_name"])).timestamp() * 1000)
        end = _source_cutoff(run)
        if min(start, week_start) < 1 or max(start, week_start) >= end:
            raise _EvidenceUnavailable("evidence_window_unavailable")
        guard = getattr(self.business._access, "authenticated_operation", None)
        # Identity before SQLite; the lock bridges two short, non-nested reads.
        # It excludes a concurrent write between budget preflight and freezing.
        with guard() if guard is not None else nullcontext():
            with self.business.database.lock:
                with self.business._transaction(self.scope, "reflection_evidence_budget", write=False) as db:
                    self.business._run(db, self.scope, run["run_id"])
                    eligibility = self.business.memory_store._process_eligibility(db, self.scope,
                        verification_context=self.business._verification_context(db, self.scope))
                    rows = db.execute("""SELECT r.canonical_memory_id,
                        COALESCE(length(CAST(r.final_standard_information_json AS BLOB)),0) +
                        COALESCE(length(CAST(r.context_json AS BLOB)),0) +
                        COALESCE(length(CAST(r.source_refs_json AS BLOB)),0) +
                        COALESCE(length(CAST(r.content AS BLOB)),0) +
                        COALESCE(length(CAST(v.revision_json AS BLOB)),0) +
                        COALESCE(length(CAST(i.organizer_input_json AS BLOB)),0) +
                        COALESCE(length(CAST(s.receipt_json AS BLOB)),0)
                        FROM formal_memory_records r
                        JOIN formal_memory_revisions v ON v.workspace_id=r.workspace_id
                            AND v.canonical_memory_id=r.canonical_memory_id AND v.revision=r.revision
                        JOIN formal_memory_organizer_inputs i ON i.workspace_id=v.workspace_id
                            AND i.canonical_memory_id=v.canonical_memory_id AND i.input_revision=v.organizer_input_revision
                        JOIN formal_memory_source_receipts s ON s.workspace_id=r.workspace_id
                            AND s.canonical_memory_id=r.canonical_memory_id
                        WHERE r.workspace_id=? AND r.experienced_at_unix_ms>=?
                            AND r.experienced_at_unix_ms<? AND r.is_model_visible=1""",
                        (self.scope.workspace_id, start, end))
                    count = size = 0
                    for row in rows:
                        if not eligibility.source_eligible(row[0]):
                            continue
                        count += 1
                        size += row[1]
                        if count > _MAX_RECORDS or size > _MAX_PREFLIGHT_BYTES:
                            raise _EvidenceUnavailable("android_evidence_preflight_budget")
                    for dataset in ("events", "weekly_journals", "monthly_journals", "yearly_journals"):
                        table = DATASETS[dataset][0]
                        row = db.execute(f"SELECT count(*),COALESCE(sum(length(CAST(record_json AS BLOB))),0) FROM {table} WHERE workspace_id=?",
                                         (self.scope.workspace_id,)).fetchone()
                        count += row[0]
                        size += row[1]
                    if count > _MAX_RECORDS or size > _MAX_PREFLIGHT_BYTES:
                        raise _EvidenceUnavailable("android_evidence_preflight_budget")
                snapshot = self.business.freeze_daily_self_reflection_evidence(self.scope, run["run_id"],
                    preview["target"]["revision"], week_start, start, end)
        expected = {"schema_version": 2, "workspace_id": self.scope.workspace_id, "run_id": run["run_id"],
            "target_revision": preview["target"]["revision"], "evidence_week_start_unix_ms": week_start,
            "window_start_unix_ms": start, "window_end_exclusive_unix_ms": end}
        if (any(snapshot.get(key) != item for key, item in expected.items())
                or snapshot.get("source_fingerprint_sha256") != self.business._hash({
                    key: item for key, item in snapshot.items() if key != "source_fingerprint_sha256"})):
            _fail("evidence_snapshot_invalid")
        return build_evidence_bundle(snapshot, window_start=preview["target"]["modified_at"],
                                     window_end=preview["daily_cutoff"])

    def prepare_context(self, run, fence):
        record = self._load(run["run_id"])
        self._owned(run, record, fence)
        self.business.assert_model_step(self.scope, run["run_id"], fence["step_id"],
                                       run["source_manifest_sha256"], attempt=fence["attempt"])
        checkpoint = copy.deepcopy(record.get("reflection_checkpoint") or {})
        saved = checkpoint.get("preview")
        now = self.host.now()
        request = {"schema_version": 1, "formal_run_id": run["run_id"], "formal_step_id": fence["step_id"],
            "daily_source_manifest_sha256": run["source_manifest_sha256"],
            "checked_at": saved["checked_at"] if saved is not None else _stamp(now),
            "daily_cutoff": saved["daily_cutoff"] if saved is not None else _stamp(min(now, _source_cutoff(run)))}
        preview = _validate_target(request, saved if saved is not None else self.host.formal_request(
            "xingshi.formal.reflection.task_preview", request), preview=True)
        if saved is None:
            checkpoint["preview"] = preview
            record = self._persist(run, record, checkpoint, fence=fence)
        if record["dispatch_state"] != "not_submitted":
            context = _validate_context(record["reflection_context"], checkpoint.get("evidence_bundle"))
            if context["preview"] != preview:
                _fail("context_invalid")
            return context, record
        evidence = None
        should_freeze = not preview["blank"] and preview["mature_strictly_over_7d"] and not preview["already_reviewed"]
        if should_freeze:
            evidence = checkpoint.get("evidence_bundle")
            if evidence is None:
                try:
                    evidence = self._freeze(run, preview)
                    checkpoint.pop("evidence_unavailable_reason", None)
                except _EvidenceUnavailable as error:
                    checkpoint["evidence_unavailable_reason"] = str(error)
                except XingshiInvalidRequest:
                    checkpoint["evidence_unavailable_reason"] = "evidence_window_unavailable"
        eligibility = ("empty" if preview["blank"] else "not_mature" if not preview["mature_strictly_over_7d"]
            else "already_reviewed" if preview["already_reviewed"] else "due" if evidence is not None else "evidence_unavailable")
        context = _validate_context({"schema_version": 1, "eligibility": eligibility, "preview": preview,
            "evidence_available": evidence is not None,
            "evidence_coverage_sha256": None if evidence is None else evidence["coverage_sha256"]}, evidence)
        if checkpoint.get("evidence_bundle") != evidence or record.get("reflection_context") != context:
            checkpoint["evidence_bundle"] = evidence
            record = self._persist(run, record, checkpoint, fence=fence, context=context)
        return context, record

    def _application_inputs(self, run, record, commit_sha):
        current = self._ready(run, record, finalized=True)
        if (record.get("commit") or {}).get("output_sha256") != commit_sha or not _valid_hash(commit_sha):
            _fail("commit_checkpoint_missing")
        commit_step = self.business.get_step(self.scope, run["run_id"], "04-commit")
        final_step = self.business.get_step(self.scope, run["run_id"], "05-finalize")
        receipt = self.business.get_run_receipt(self.scope, run["run_id"])
        expected = {"schema_version": 1, "run_id": run["run_id"], "task_kind": _TASK,
            "period_key": run["period_key"], "status": current["status"],
            "source_manifest_sha256": run["source_manifest_sha256"],
            "commit_sha256": None if record["commit"].get("noop") is True else commit_sha}
        # The owner's final receipt proves its atomic data/watermark commit.
        # Postprocessing must never run against only the staged commit receipt.
        if (receipt is None or receipt.get("run_id") != run["run_id"]
                or receipt.get("status") != current["status"]
                or any(receipt["result"].get(key) != value for key, value in expected.items())
                or commit_step is None or commit_step["step_kind"] != "contribution_commit"
                or commit_step["status"] not in _SUCCESS or commit_step["output_sha256"] != commit_sha
                or final_step is None or final_step["step_kind"] != "finalize"
                or final_step["status"] not in _SUCCESS
                or final_step["output_sha256"] != receipt["result_sha256"]
                or final_step["output_artifact_ref"] != receipt["receipt_id"]):
            _fail("commit_binding_mismatch")
        job = self.business.jobs.get(self.scope, run["job_id"])
        step = next((item for item in (job or {}).get("steps", [])
                     if item["step_id"] == "05-finalize"), None)
        if (job is None or job["state"] != "running" or job["current_step_id"] != "05-finalize"
                or job["job_type"] != "xingshi.formal." + _TASK
                or step is None or step["state"] != "running"):
            _fail("commit_binding_mismatch")
        # Recovery may advance the queue attempt while the business step stays completed.
        fence = {"step_id": step["step_id"], "attempt": step["attempt"]}
        self._owned(run, record, fence, finalized=True)
        checkpoint = copy.deepcopy(record.get("reflection_checkpoint") or {})
        context = _validate_context(record.get("reflection_context"), checkpoint.get("evidence_bundle"))
        preview = context["preview"]
        ticket = original.XingshiFormalJobRef.model_validate(record["ticket"])
        raw = self.host.app.runtime_state.run_repository.get(ticket.beichen_run_id)
        original.validate_formal_run_record(raw, ticket)
        binding = self.kernel.trusted_execution(ticket.beichen_run_id, raw)
        if (raw.state.status.value != "completed" or record["dispatch_state"] != "terminal_acked"
                or binding["formal_run_id"] != run["run_id"] or binding["step_id"] != preview["formal_step_id"]
                or binding["source_manifest_sha256"] != run["source_manifest_sha256"]
                or preview["formal_run_id"] != run["run_id"]
                or preview["daily_source_manifest_sha256"] != run["source_manifest_sha256"]):
            _fail("task_run_binding_mismatch")
        view = self.kernel.artifacts.load_reading_view(binding["reading_view_sha256"])
        if view.get("reflection_task_context") != context or view.get("reflection_evidence_bundle") != checkpoint.get("evidence_bundle"):
            _fail("context_invalid")
        envelope = self.kernel.artifacts.load_proposal_artifact(record["output_ref"], record["output_sha256"])
        from xingshi_business_contracts import validate_proposal
        typed = validate_proposal(envelope)
        outcome = self.kernel.artifacts.load_outcome(ticket)
        task_state = self.kernel.artifacts.load_formal_task_state(ticket.beichen_run_id)
        finished = None if not isinstance(task_state, dict) else (task_state.get("finish") or {}).get("proposal")
        if (typed.run_id != run["run_id"] or typed.step_id != preview["formal_step_id"]
                or typed.source_manifest_sha256 != run["source_manifest_sha256"]
                or not isinstance(outcome, dict) or outcome.get("state") != "succeeded"
                or outcome.get("output_ref") != record["output_ref"]
                or outcome.get("output_sha256") != record["output_sha256"]
                or not isinstance(finished, dict)
                or validate_proposal(finished) != typed):
            _fail("draft_binding_mismatch")
        commits = self.business.get_commit_receipts(self.scope, run["run_id"])
        if record["commit"].get("noop") is True:
            expected = self.business._hash(sorted([[typed.step_id, record["output_sha256"], "", ""],
                [typed.step_id, record["output_sha256"], typed.step_id, record["output_sha256"]]]))
            if commits or commit_sha != expected or any(envelope[key] for key in (
                "events", "cognitions", "cognition_revisions", "relationships", "temporary_knowledge",
                "organizations", "organization_memberships", "journals")):
                _fail("commit_binding_mismatch")
        elif not any(receipt.get("commit_sha256") == commit_sha for receipt in commits):
            _fail("commit_binding_mismatch")
        draft = None if typed.self_reflection is None else original.validate_task_bound_reflection_draft(
            typed.self_reflection, context=context).model_dump(mode="json")
        return checkpoint, context, draft, fence, ticket.beichen_run_id

    def _governance(self, execution_id):
        from mobile_persona_commands import _binding
        gateway = self.host.governance_gateway
        if gateway is None:
            _fail("governance_owner_unavailable")
        host, repository, content = _binding(gateway.owner)
        if host is not self.host:
            _fail("governance_owner_unavailable")
        notebook = self.host.app.xingshi_graph.notebook_v3_repository

        def freeze(document):
            if document["target_kind"] == "persona_prompt":
                return content.freeze_candidate(kind="persona_update", personality=document["replacement_utf8"],
                    expected_prompt_sha256=document["expected_prompt_sha256"])
            return content.freeze_candidate(kind="work_mode_update", work_mode_id=int(document["target_id"]),
                work_mode_prompt=document["replacement_utf8"], expected_prompt_sha256=document["expected_prompt_sha256"])

        prepared = notebook.prepare_reflection_governance_submission(execution_id, freeze)
        _binding(gateway.owner)
        proposal = repository.create_reflection(prepared)
        if proposal["proposal_id"] != prepared["proposal_id"]:
            _fail("governance_invalid")
        submitted = notebook.record_reflection_governance_submission(execution_id,
            proposal["proposal_id"], prepared["candidate"]["candidate_sha256"])
        if submitted["proposal_id"] != proposal["proposal_id"] or submitted["submitted"] is not True:
            _fail("governance_submission_unconfirmed")
        _binding(gateway.owner)
        return submitted

    def apply_after_commit(self, run, record, commit_sha):
        checkpoint, context, draft, fence, beichen_run_id = self._application_inputs(run, record, commit_sha)
        base = {"schema_version": 1, "eligibility": context["eligibility"],
            "preview_receipt_sha256": context["preview"]["preview_receipt_sha256"],
            "daily_commit_receipt_sha256": commit_sha}

        def finish(state, **extra):
            receipt = {**base, "state": state, **extra}
            checkpoint["application_receipt"] = receipt
            self._persist(run, record, checkpoint, fence=fence)
            return receipt

        saved = checkpoint.get("application_receipt")
        if saved is not None:
            if any(saved.get(key) != item for key, item in base.items()):
                _fail("application_binding_mismatch")
            return saved
        if draft is None:
            if context["eligibility"] == "due":
                _fail("draft_required")
            return finish("skipped_not_due")
        if (context["eligibility"] in {"not_mature", "already_reviewed"}
                or context["eligibility"] == "empty" and draft["disposition"] == "no_change"):
            return finish("skipped_no_change", disposition=draft["disposition"])
        if not _notebook_compatible(context, draft):
            return finish("deferred_notebook_contract", disposition=draft["disposition"], score=draft["score"])
        preview = context["preview"]
        target_request = {"schema_version": 1, "formal_run_id": run["run_id"],
            "formal_step_id": preview["formal_step_id"], "daily_commit_receipt_sha256": commit_sha,
            "daily_source_manifest_sha256": run["source_manifest_sha256"],
            "checked_at": preview["checked_at"], "daily_cutoff": preview["daily_cutoff"]}
        target = checkpoint.get("target")
        if target is None:
            target = self.host.formal_request("xingshi.formal.reflection.target", target_request)
        target = _validate_target(target_request, target)
        if checkpoint.get("target") is None:
            checkpoint["target"] = target
            record = self._persist(run, record, checkpoint, fence=fence)
        if any(target[key] != preview[key] for key in ("target", "blank", "mature_strictly_over_7d")):
            return finish("deferred_target_drift", observed_target_revision=target["target"]["revision"])
        evidence = checkpoint.get("evidence_bundle") if context["eligibility"] == "due" else None
        descriptor = None if evidence is None else self.kernel.artifacts.save_transfer_json(
            "reflection_evidence_bundle", evidence).model_dump(mode="json")
        prepare_request = {**target_request, "target_receipt": target, "evidence_artifact": descriptor}
        prepare = checkpoint.get("prepare")
        if prepare is None:
            try:
                prepare = self.host.formal_request("xingshi.formal.reflection.prepare", prepare_request)
            except RuntimeError as error:
                if getattr(error, "code", None) == "notebook.reflection_target_drift":
                    return finish("deferred_target_drift")
                raise
        prepare = _validate_prepare(prepare_request, evidence, prepare)
        if checkpoint.get("prepare") is None:
            checkpoint["prepare"] = prepare
            record = self._persist(run, record, checkpoint, fence=fence)
        if ((context["eligibility"] == "due" and prepare["eligibility"] not in {"due", "already_reviewed"})
                or (context["eligibility"] == "empty" and prepare["eligibility"] != "empty")):
            return finish("deferred_prepare_state_changed", prepare_eligibility=prepare["eligibility"])
        response = checkpoint.get("submit")
        if response is None:
            try:
                response = self.host.formal_request("xingshi.formal.reflection.submit_draft", {
                    "schema_version": 1, "beichen_run_id": beichen_run_id,
                    "prepare_receipt": prepare, "draft": draft})
            except RuntimeError as error:
                if getattr(error, "code", None) in _REJECTION_CODES:
                    return finish("deferred_notebook_rejected", rejection_code=error.code)
                raise
        response = _validate_submit(prepare, draft, response)
        if checkpoint.get("submit") is None:
            checkpoint["submit"] = response
            record = self._persist(run, record, checkpoint, fence=fence)
        submission = checkpoint.get("governance_submission")
        if response["governance_request_id"] is not None and submission is None:
            submission = self._governance(prepare["execution_id"])
            if submission["governance_request_id"] != response["governance_request_id"]:
                _fail("governance_invalid")
            checkpoint["governance_submission"] = submission
            record = self._persist(run, record, checkpoint, fence=fence)
        return finish("applied", execution_id=prepare["execution_id"],
            prepare_receipt_sha256=prepare["receipt_sha256"], submit_receipt_sha256=response["receipt_sha256"],
            submit_state=response["state"], governance_submission=submission)
