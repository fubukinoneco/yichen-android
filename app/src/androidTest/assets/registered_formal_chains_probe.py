"""Test-only, single-step evidence for six chains in an existing native owner.

The caller unlocks, connects and supplies already verified ordinary-dialogue M01
IDs. This driver never opens an owner, creates identity/channel/source data,
changes a clock, acknowledges ordinary replies, or automatically recovers work.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping

from core.beichen_hub.contracts.delivery import ResponseDeliveryResult, ResponseDeliveryStatus
from core.beichen_hub.xingshi_graph import formal_analysis as original
from mobile_identity import RustCanonicalJson
from xingshi_business_contracts import BUSINESS_STEP, MODEL_KINDS


TASK_KINDS = (
    "daily_event", "daily_cognition_and_temporary_knowledge",
    "daily_relationship_and_organization", "weekly_journal", "monthly_journal", "yearly_journal",
)
_MODEL_STEPS = {
    "daily_event": "03-daily-event",
    "daily_cognition_and_temporary_knowledge": "03-daily-cognition-and-temporary-knowledge",
    "daily_relationship_and_organization": "03-daily-relationship-and-organization",
    "weekly_journal": "03-weekly-journal-write",
    "monthly_journal": "03-monthly-journal-write",
    "yearly_journal": "03-yearly-journal-write",
}
_BINDING_FIELDS = (
    "identity_directory", "formal_person_id", "workspace_database_key", "native_principal_id",
    "auth_session_id", "generation", "device_id",
)
_COLLECTIONS = (
    "events", "cognitions", "cognition_revisions", "relationships", "temporary_knowledge",
    "organizations", "organization_memberships", "journals",
)
_SUCCESS = {"completed", "completed_noop"}
_QUEUE_TERMINAL = {"succeeded", "failed", "cancelled"}
_CODE = re.compile(r"[a-z][a-z0-9_.]{1,160}\Z")


class RegisteredFormalProbeError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _check(value, suffix):
    if not value:
        raise RegisteredFormalProbeError("registered_formal." + suffix)


def _integer(value, minimum=0, maximum=1_000_000):
    return type(value) is int and minimum <= value <= maximum


def _binding(snapshot):
    _check(isinstance(snapshot, Mapping) and snapshot.get("authenticated") is True,
           "authenticated_identity_required")
    _check(all(name in snapshot for name in _BINDING_FIELDS), "identity_binding_unavailable")
    return tuple(snapshot[name] for name in _BINDING_FIELDS)


def _memory_origin(memory, run_id, memory_id):
    _check(isinstance(memory, dict) and memory.get("canonical_memory_id") == memory_id
           and memory.get("record_id") == memory_id, "registered_memory_identity_mismatch")
    source = (memory.get("source_identity") or {}).get("source")
    _check(isinstance(source, dict) and isinstance(source.get("runtime"), dict)
           and source["runtime"].get("run_id") == run_id
           and _integer(memory.get("origin_m01_seq"), minimum=1)
           and isinstance(source.get("information_id"), str) and source["information_id"]
           and isinstance(source.get("final_hash"), str)
           and re.fullmatch(r"[0-9a-f]{64}", source["final_hash"]) is not None,
           "registered_memory_m01_link_missing")


def _chain_state(value, *, task_kind, period_key, run_id=None):
    _check(isinstance(value, dict), "state_unavailable")
    _check(value.get("task_kind") == task_kind and value.get("period_key") == period_key,
           "state_binding_mismatch")
    _check(isinstance(value.get("run_id"), str) and value["run_id"]
           and (run_id is None or value["run_id"] == run_id), "run_binding_mismatch")
    _check(isinstance(value.get("job_id"), str) and value["job_id"], "job_binding_unavailable")
    _check(value.get("total_steps") == 5 and _integer(value.get("completed_steps"), maximum=5)
           and _integer(value.get("job_revision"), minimum=1)
           and _integer(value.get("checkpoint_revision"), minimum=1), "state_revision_invalid")
    _check(type(value.get("recovery_required")) is bool, "recovery_state_unavailable")
    _check(value["recovery_required"] is False and value.get("failure_code") is None
           and value.get("dispatch_state") not in {"uncertain", "dispatching"}, "unknown_or_failed_dispatch")
    if value.get("job_state") in _QUEUE_TERMINAL:
        _check(value["job_state"] == "succeeded" and value.get("run_status") in _SUCCESS
               and value["completed_steps"] == 5 and value.get("dispatch_state") == "terminal_acked"
               and isinstance(value.get("receipt_id"), str) and value["receipt_id"], "terminal_incomplete")
    else:
        _check(value.get("job_state") in {"queued", "running"}
               and value.get("run_status") in {"pending", "running"}, "state_unknown")
    return value


def _source_summary(source, run, registered_memory_ids):
    _check(isinstance(source, dict) and isinstance(source.get("receipt"), dict), "source_readback_missing")
    receipt, kind = source["receipt"], run["task_kind"]
    bundle = receipt.get("bundle")
    _check(isinstance(bundle, dict), "source_bundle_missing")
    if kind in {"monthly_journal", "yearly_journal"}:
        _check(source.get("source_kind") == "host_business_bundle" and bundle.get("schema_version") == 2,
               "period_source_kind_mismatch")
        memory = bundle.get("formal_memory_source_bundle")
        view = receipt.get("reading_view")
        period_fields = ("source_period_keys", "source_monthly_period_keys")
        _check(all(isinstance(bundle.get(key), list) for key in (*period_fields, "journals", "run_receipts", "commit_receipts")),
               "period_source_readback_missing")
    else:
        _check(source.get("source_kind") == "formal_memory_bundle" and bundle.get("schema_version") == 3,
               "memory_source_kind_mismatch")
        memory = bundle
        view = (receipt.get("manifest") or {}).get("reading_view")
    _check(isinstance(memory, dict) and isinstance(memory.get("organizer_input_manifest"), dict),
           "organizer_manifest_missing")
    manifest = memory["organizer_input_manifest"]
    members = manifest.get("members")
    _check(isinstance(members, list) and isinstance(view, dict), "source_projection_missing")
    _check(bundle.get("run_id") == run["run_id"] and bundle.get("task_kind") == kind
           and bundle.get("period_key") == run["period_key"]
           and view.get("projection_sha256") == run.get("source_manifest_sha256"), "source_projection_binding_mismatch")
    ids = {member["canonical_memory_id"] for member in members}
    _check(all(isinstance(value, str) and value for value in ids), "source_identity_invalid")
    return {
        "source_kind": source["source_kind"], "bundle_schema_version": bundle["schema_version"],
        "formal_memory_record_count": len(members), "distinct_memory_count": len(ids),
        "registered_dialogue_memory_count": len(ids.intersection(registered_memory_ids)),
        "m01_cutoff_seq": manifest["m01_cutoff_seq"],
        "organizer_input_cutoff_seq": manifest["organizer_input_cutoff_seq"],
        "source_manifest_sha256": run["source_manifest_sha256"],
        "source_period_keys": list(bundle.get("source_period_keys", [])),
        "source_monthly_period_keys": list(bundle.get("source_monthly_period_keys", [])),
        "upstream_journal_count": len(bundle.get("journals", [])),
        "upstream_run_receipt_count": len(bundle.get("run_receipts", [])),
        "upstream_commit_receipt_count": len(bundle.get("commit_receipts", [])),
        "prior_month_journal_present": bundle.get("prior_month_journal") is not None,
        "automatic_organizer_progress_claimed": False,
    }


def _semantic_status(source, proposal_count):
    if source["formal_memory_record_count"] == 0 and source["upstream_journal_count"] == 0:
        return "empty_source_not_semantic_evidence"
    if proposal_count == 0:
        return "lawful_noop_not_semantic_success"
    if source["registered_dialogue_memory_count"] == 0:
        return "registered_dialogue_not_in_frozen_source"
    return "typed_results_require_semantic_review"


def _prepared_outcome_matches(prepared, outcome, ack_raw):
    result = prepared.get("result") if isinstance(prepared, dict) else None
    # Original prepare includes a null slot; finalization replaces that slot,
    # rather than deleting it or accepting a subset of the result fields.
    return (isinstance(result, dict) and "response_outbox" in result and result["response_outbox"] is None
            and outcome == {**result, "response_outbox": ack_raw})


class RegisteredFormalChainsProbe:
    """A caller-scheduled adapter, not a coordinator, scheduler or test owner."""

    def __init__(self, bridge, guard, *, expected_binding, registered_sources, token,
                 max_advances=128, deadline_seconds=600):
        _check(tuple(MODEL_KINDS) == TASK_KINDS, "original_kind_contract_changed")
        _check(isinstance(token, str) and re.fullmatch(r"[a-f0-9-]{36}", token) is not None,
               "invalid_test_token")
        _check(_integer(max_advances, minimum=5, maximum=512)
               and _integer(deadline_seconds, minimum=1, maximum=1800), "invalid_resource_bounds")
        _check(isinstance(registered_sources, dict) and 1 <= len(registered_sources) <= 16,
               "registered_m01_sources_required")
        self.bridge, self.guard = bridge, guard
        self.expected_binding = tuple(expected_binding)
        self.token, self.max_advances, self.deadline_seconds = token, max_advances, deadline_seconds
        self.owner = bridge._require_owner()
        self.host = self.owner.formal_host
        self.scope = self.host.scope
        self.core_enabled = self.host.governance.status()["beichen_core_enabled"]
        self.registered_sources = {key: tuple(values) for key, values in registered_sources.items()}
        self.registered_memory_ids = set()
        self._registered_source_binding = None
        self._registered_memory_id_binding = None
        self._registered_memory_origin_binding = None
        self.current, self.results, self.stopped = None, {}, None
        self._owned_runs = {}
        self._assert_owner()
        self._counter()
        self._verify_dialogue_sources()

    def _assert_owner(self):
        owner = self.bridge._require_owner()
        _check(owner is self.owner and owner.formal_host is self.host
               and self.bridge._formal_host is self.host and self.host.scope == self.scope,
               "native_owner_changed")
        _check(_binding(self.bridge._require_identity().status()) == self.expected_binding,
               "authentication_binding_changed")
        _check(self.host.governance.status()["beichen_core_enabled"] == self.core_enabled,
               "core_eligibility_changed")
        self.host.governance.authorize(self.scope, action="formal_memory.read")
        return owner

    def _counter(self):
        with self.guard.lock:
            count, maximum, blocked, frozen = (self.guard.count, self.guard.max_requests,
                                              self.guard.blocked, self.guard.no_live)
        _check(type(count) is int and count >= 0
               and (maximum is None or _integer(maximum, minimum=1, maximum=16) and count <= maximum)
               and _integer(blocked) and type(frozen) is bool,
               "transport_budget_unavailable")
        _check(blocked == 0 and not frozen, "transport_guard_already_stopped")
        _check(count >= getattr(self, "_last_request_count", 0)
               and maximum == getattr(self, "_total_request_limit", maximum), "transport_budget_changed")
        self._last_request_count, self._total_request_limit = count, maximum
        return count, maximum

    def _verify_dialogue_sources(self):
        self._assert_owner()
        _check(isinstance(self.registered_sources, dict) and 1 <= len(self.registered_sources) <= 16,
               "registered_m01_sources_required")
        sources = dict(self.registered_sources)
        for run_id, memory_ids in sources.items():
            _check(isinstance(run_id, str) and run_id and isinstance(memory_ids, tuple)
                   and 1 <= len(memory_ids) <= 50,
                   "registered_source_shape_invalid")
            _check(all(isinstance(memory_id, str) and memory_id for memory_id in memory_ids),
                   "registered_memory_id_invalid")
        source_binding = tuple(sorted(sources.items()))
        first_verification = self._registered_source_binding is None
        expected_ids = frozenset() if first_verification else self._registered_memory_id_binding
        _check(self.registered_memory_ids == expected_ids and (first_verification
               or source_binding == self._registered_source_binding), "registered_source_binding_changed")
        # Re-read every original proof; the frozen set is a binding, not a cache.
        seen, origins = set(), []
        for run_id, memory_ids in sources.items():
            run = self.owner.app.runtime_state.run_repository.get(run_id)
            _check(run is not None and run.state.status.value == "completed"
                   and run.root_event.source.metadata.get("beichen_trusted_host_scope")
                       == self.host.governance.trusted_host_scope(run.root_event.session.session_id)
                   and run.root_event.source.adapter != original.XINGSHI_FORMAL_ADAPTER
                   and not run.root_event.metadata.get("beichen_agent_task_feedback"),
                   "ordinary_dialogue_source_not_verified")
            responses = self.owner.app.runtime.inspect_run_responses(run_id)
            _check(responses and all(item.status == ResponseDeliveryStatus.DELIVERED for item in responses)
                   and any(item.response is not None and item.response.kind.value == "final"
                           and str(item.response.run_id) == run_id for item in responses),
                   "ordinary_dialogue_reply_not_acked")
            for memory_id in memory_ids:
                _check(memory_id not in seen, "registered_memory_id_invalid")
                memory = self.host.memory.get_formal_memory(self.scope, memory_id)
                _memory_origin(memory, run_id, memory_id)
                source = memory["source_identity"]["source"]
                origins.append((memory_id, run_id, memory["origin_m01_seq"],
                                source["information_id"], source["final_hash"]))
                seen.add(memory_id)
        self._assert_owner()
        memory_id_binding, origin_binding = frozenset(seen), tuple(sorted(origins))
        _check(self.registered_sources == sources and self.registered_memory_ids == expected_ids,
               "registered_source_binding_changed")
        if first_verification:
            self._registered_source_binding = source_binding
            self._registered_memory_id_binding = memory_id_binding
            self._registered_memory_origin_binding = origin_binding
            self.registered_memory_ids = seen
        else:
            _check(memory_id_binding == self._registered_memory_id_binding
                   and origin_binding == self._registered_memory_origin_binding,
                   "registered_source_binding_changed")

    def _invoke(self, operation, payload):
        self._assert_owner()
        value = json.loads(self.bridge.component_invoke("formal_memory", operation,
                          json.dumps(payload, ensure_ascii=True)))
        _check(isinstance(value, dict) and "_host_error" not in value, "formal_interface_rejected")
        self._assert_owner()
        return value

    def _idle(self):
        with self.owner.call_queue._condition:
            _check(not self.owner.call_queue._channels, "physical_model_call_not_quiescent")
        health = self.owner.app.runtime.health()
        _check(health.active_runs == health.queued_runs == health.waiting_runs == health.response_queue_size == 0,
               "unknown_existing_run_activity")

    def _halt(self, error, stage, *, effect_may_exist=False):
        with self.guard.lock:
            self.guard.no_live = True
            count = self.guard.count
        code = getattr(error, "code", None)
        self.stopped = {"ok": False, "state": "stopped", "stage": stage,
            "error_code": code if isinstance(code, str) and _CODE.fullmatch(code) else "registered_formal.contract_failed",
            "request_count": count, "transport_fail_closed": True,
            "effect_may_exist": effect_may_exist, "operator_review_required": True,
            "automatic_recovery_attempted": False, "automatic_cancellation_attempted": False}
        trace = error.__traceback__
        sites = []
        while trace is not None:
            if trace.tb_frame.f_code is RustCanonicalJson.serialize.__code__:
                # The original serializer's finally zeroes this buffer without resizing it.
                raw = trace.tb_frame.f_locals.get("raw")
                if type(raw) is bytearray:
                    size = len(raw)
                    self.stopped["canonical_input_metadata"] = {
                        "input_utf8_bytes": size,
                        "above_native_6mib": size > 6_291_456,
                        "above_request_reference_10mib": size > 10_485_760,
                    }
            basename = trace.tb_frame.f_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", basename):
                sites.append({"source_basename": basename, "line": trace.tb_lineno})
            trace = trace.tb_next
        self.stopped["error_sites"] = sites[-6:]
        if self.current is not None:
            self.stopped.update(task_kind=self.current["task_kind"], period_key=self.current["period_key"],
                                run_id=self.current.get("run_id"), last_state=self.current.get("state"))
        return dict(self.stopped)

    def begin_chain(self, task_kind, period_key):
        if self.stopped is not None:
            return dict(self.stopped)
        stage, effect = "admission", False
        try:
            _check(task_kind in TASK_KINDS and task_kind not in self.results, "task_kind_unavailable_or_repeated")
            _check(self.current is None, "previous_chain_not_settled")
            _check(isinstance(period_key, str) and 1 <= len(period_key) <= 256, "period_key_invalid")
            self._assert_owner()
            self._idle()
            count, maximum = self._counter()
            _check(maximum is None or count < maximum, "total_request_budget_exhausted")
            self.current = {"task_kind": task_kind, "period_key": period_key, "request_count_before": count,
                            "started_at": time.monotonic(), "advance_count": 0, "source": None, "state": None}
            stage, effect = "enqueue", True
            value = self._invoke("enqueue", {"task_kind": task_kind, "period_key": period_key,
                "invocation_id": "registered-formal-" + self.token + ":" + task_kind})
            state = _chain_state(value, task_kind=task_kind, period_key=period_key)
            self.current["run_id"], self.current["state"] = state["run_id"], state
            _check(state["job_state"] == "queued" and state["completed_steps"] == 0
                   and state["dispatch_state"] == "not_submitted" and state.get("beichen_run_id") is None,
                   "unexpected_existing_invocation")
            self._owned_runs[state["run_id"]] = (task_kind, period_key, state["job_id"])
            return self._progress()
        except BaseException as error:
            return self._halt(error, stage, effect_may_exist=effect)

    def advance_once(self):
        if self.stopped is not None:
            return dict(self.stopped)
        stage = "advance_admission"
        try:
            _check(self.current is not None, "chain_not_started")
            self._assert_owner()
            count, maximum = self._counter()
            _check(time.monotonic() - self.current["started_at"] < self.deadline_seconds,
                   "chain_deadline_exceeded")
            _check(self.current["advance_count"] < self.max_advances, "advance_budget_exhausted")
            before = self.current["state"]
            _check(maximum is None or count < maximum or before["dispatch_state"] == "terminal_acked",
                   "total_request_budget_exhausted")
            stage = "advance"
            self.current["advance_count"] += 1
            state = _chain_state(self._invoke("advance", {"run_id": self.current["run_id"]}),
                task_kind=self.current["task_kind"], period_key=self.current["period_key"], run_id=self.current["run_id"])
            _check(state["job_id"] == before["job_id"] and state["completed_steps"] >= before["completed_steps"],
                   "state_regressed_or_job_changed")
            self.current["state"] = state
            if state["completed_steps"] >= 2 and self.current["source"] is None:
                stage = "frozen_source_readback"
                business = self._business()
                run = business.get_run(self.scope, state["run_id"])
                self.current["source"] = _source_summary(business.get_source_binding(self.scope, state["run_id"]),
                                                         run, self.registered_memory_ids)
            if state["job_state"] == "succeeded":
                stage = "terminal_readback"
                result = self._terminal_readback()
                self.results[state["task_kind"]] = result
                self.current = None
                return {"ok": True, "state": "completed", "chain": result}
            return self._progress()
        except BaseException as error:
            return self._halt(error, stage, effect_may_exist=self.current is not None)

    def _business(self):
        business = self.host._business_store
        _check(business is not None and self.host._formal_coordinator is not None
               and self.host._formal_kernel is not None, "trusted_readback_port_missing")
        return business

    def _model_proof(self, state, run):
        _check(self._owned_runs.get(state["run_id"]) == (state["task_kind"], state["period_key"], state["job_id"]),
               "artifact_run_not_registered_by_driver")
        business, kernel = self._business(), self.host._formal_kernel
        saved = self.host._formal_coordinator._load(state["run_id"])
        _check(saved["run_id"] == state["run_id"] and saved["job_id"] == state["job_id"]
               and saved["auth_session_id"] == self.scope.auth_session_id
               and saved["auth_generation"] == self.scope.auth_generation
               and saved["dispatch_state"] == "terminal_acked" and saved["failure_code"] is None,
               "checkpoint_binding_mismatch")
        ticket = original.XingshiFormalJobRef.model_validate(saved["ticket"])
        _check(ticket.run_id == state["run_id"] and ticket.job_id == state["job_id"]
               and ticket.step_id == _MODEL_STEPS[state["task_kind"]]
               and ticket.beichen_run_id == state["beichen_run_id"]
               and all(getattr(ticket, key) == run.get(key) for key in (
                   "timezone_name", "window_start_unix_ms", "window_end_exclusive_unix_ms", "generation",
                   "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256")),
               "model_ticket_binding_mismatch")
        binding = business.get_execution(self.scope, beichen_run_id=ticket.beichen_run_id)
        _check(binding["formal_run_id"] == state["run_id"] and binding["step_id"] == ticket.step_id
               and binding["job_id"] == ticket.job_id and binding["attempt"] == ticket.attempt
               and binding["input_sha256"] == ticket.input_sha256
               and binding["beichen_run_id"] == ticket.beichen_run_id
               and binding["auth_session_id"] == self.scope.auth_session_id
               and binding["auth_generation"] == self.scope.auth_generation
               and binding["source_manifest_sha256"] == run["source_manifest_sha256"], "execution_binding_mismatch")
        raw_run = self.owner.app.runtime_state.run_repository.get(ticket.beichen_run_id)
        original.validate_formal_run_record(raw_run, ticket)
        _check(raw_run.state.status.value == "completed" and binding["root_event_id"] == str(raw_run.root_event.event_id)
               and binding["session_id"] == raw_run.root_event.session.session_id, "model_run_not_terminal")
        outcome = kernel.artifacts.load_outcome(ticket)
        prepared = kernel.artifacts.load_prepared_outcome(ticket)
        ack_raw = kernel.artifacts.load_ack_receipt(ticket)
        _check(isinstance(outcome, dict) and isinstance(prepared, dict) and isinstance(ack_raw, dict)
               and outcome.get("state") == "succeeded" and outcome.get("output_kind") == "proposal"
               and outcome.get("output_contract_version") == "xingshi.proposal.v1"
               and prepared.get("job_ref") == ticket.model_dump(mode="json")
               and all(outcome.get(key) == value for key, value in ticket.model_dump(mode="json").items())
               and _prepared_outcome_matches(prepared, outcome, ack_raw)
               and outcome.get("response_outbox") == ack_raw
               and (prepared.get("ack_intent") or {}).get("response_id") == outcome.get("response_id"),
               "exact_model_outcome_or_ack_missing")
        ack = ResponseDeliveryResult.model_validate(ack_raw)
        inspected = self.owner.app.runtime.inspect_response(outcome["response_id"])
        delivered = inspected.response
        _check(ack.response_id == outcome["response_id"] and ack.status == ResponseDeliveryStatus.DELIVERED
               and inspected.status == ResponseDeliveryStatus.DELIVERED and inspected.sent_at is not None
               and delivered is not None and ack.response == delivered and delivered.kind.value == "final"
               and str(delivered.run_id) == ticket.beichen_run_id
               and delivered.inbound_event_id == raw_run.root_event.event_id
               and delivered.reply_target == raw_run.root_event.reply_target, "exact_final_delivery_not_verified")
        _check(outcome.get("output_ref") == saved["output_ref"]
               and outcome.get("output_sha256") == saved["output_sha256"], "proposal_artifact_binding_mismatch")
        proposal = kernel.artifacts.load_proposal_artifact(saved["output_ref"], saved["output_sha256"])
        _check(proposal.get("run_id") == state["run_id"] and proposal.get("step_id") == ticket.step_id
               and proposal.get("schema_version") == 1 and proposal.get("proposal_mode") == "task_bound_direct"
               and proposal.get("source_manifest_sha256") == run["source_manifest_sha256"]
               and all(isinstance(proposal.get(key), list) for key in _COLLECTIONS), "proposal_readback_mismatch")
        envelope = original.XingshiFormalProposalEnvelope.model_validate(proposal)
        return saved, original.proposal_payload(envelope)[0]

    def _terminal_readback(self):
        state, source = self.current["state"], self.current["source"]
        _check(source is not None, "frozen_source_readback_missing")
        business = self._business()
        run = business.get_run(self.scope, state["run_id"])
        steps = business.list_steps(self.scope, state["run_id"])
        expected_steps = {"preflight", "source_manifest", BUSINESS_STEP[state["task_kind"]], "contribution_commit", "finalize"}
        _check(len(steps) == 5 and {step["step_kind"] for step in steps} == expected_steps
               and all(step["status"] in _SUCCESS for step in steps), "original_steps_not_complete")
        receipt = business.get_run_receipt(self.scope, state["run_id"])
        activation = business.get_source_activation(self.scope, state["run_id"])
        head = business.get_period_head(self.scope, state["task_kind"], state["period_key"])
        _check(receipt is not None and receipt["receipt_id"] == state["receipt_id"]
               and receipt["status"] == state["run_status"] == run["status"]
               and receipt["result"]["source_manifest_sha256"] == source["source_manifest_sha256"]
               and activation is not None and activation["run_id"] == state["run_id"]
               and activation["status"] == state["run_status"]
               and head["formal_completion_confirmed"] is True and head["head"]["run_id"] == state["run_id"]
               and head["head"]["receipt_id"] == state["receipt_id"]
               and head["head"]["job"]["state"] == "succeeded", "run_receipt_activation_or_head_missing")
        saved, proposal = self._model_proof(state, run)
        counts = {key: len(proposal[key]) for key in _COLLECTIONS}
        commits = business.get_commit_receipts(self.scope, state["run_id"])
        expected_counts = business._row_counts([proposal])
        _check(receipt["commit_ids"] == [item["commit_id"] for item in commits]
               and (len(commits) == 1 and commits[0]["row_counts"] == expected_counts
                    and receipt["result"]["commit_sha256"] == commits[0]["commit_sha256"]
                    if state["run_status"] == "completed" else not commits and not expected_counts
                        and receipt["result"]["commit_sha256"] is None), "commit_receipt_result_mismatch")
        if state["task_kind"].endswith("journal"):
            _check(counts["journals"] == 1, "journal_result_missing")
            journal = proposal["journals"][0]
            persisted = business.get(self.scope, state["task_kind"].replace("_journal", "_journals"), journal["journal_id"])
            _check(persisted is not None and persisted["origin_run_id"] == state["run_id"]
                   and all(persisted.get(key) == journal.get(key) for key in ("title", "content", "period_start", "period_end", "source_refs")),
                   "journal_entity_readback_mismatch")
        self._assert_owner()
        self._idle()
        count, maximum = self._counter()
        result = {"task_kind": state["task_kind"], "period_key": state["period_key"],
            "run_id": state["run_id"], "job_id": state["job_id"], "beichen_run_id": state["beichen_run_id"],
            "run_status": state["run_status"], "receipt_id": state["receipt_id"],
            "formal_completion_confirmed": True, "exact_model_final_acked": True,
            "source_activation_verified": True, "commit_count": len(commits), "proposal_counts": counts,
            "commit_row_counts": expected_counts, "source": dict(source), "original_result": dict(receipt["result"]),
            "request_count_before": self.current["request_count_before"], "request_count_after": count,
            "request_count_delta": count - self.current["request_count_before"], "total_request_limit": maximum,
            "request_delta_evidence": "shared_guard_observed_interval_not_per_run_attribution",
            "advance_count": self.current["advance_count"],
            "semantic_status": _semantic_status(source, sum(counts.values())),
            "semantic_completion_proven": False, "human_semantic_review_required": True,
            "raw_source_and_model_text_omitted": True, "automatic_organizer_progress_claimed": False,
            "persona_vote_cycle_verified": False}
        if state["task_kind"] == "daily_cognition_and_temporary_knowledge":
            result["reflection"] = self._reflection_readback(saved, state)
        return result

    def _reflection_readback(self, saved, state):
        context = original.XingshiReflectionTaskContext.model_validate(saved["reflection_context"]).model_dump(mode="json")
        checkpoint = saved.get("reflection_checkpoint")
        _check(isinstance(checkpoint, dict) and isinstance(checkpoint.get("application_receipt"), dict),
               "reflection_application_receipt_missing")
        preview, application = context["preview"], checkpoint["application_receipt"]
        _check(preview["formal_run_id"] == state["run_id"]
               and preview["formal_step_id"] == _MODEL_STEPS[state["task_kind"]]
               and application["eligibility"] == context["eligibility"]
               and application["preview_receipt_sha256"] == preview["preview_receipt_sha256"],
               "reflection_task_binding_mismatch")
        if context["eligibility"] == "due":
            _check(preview["mature_strictly_over_7d"] is True and context["evidence_available"] is True,
                   "reflection_maturity_or_evidence_missing")
        submission = checkpoint.get("governance_submission")
        return {"eligibility": context["eligibility"], "mature_strictly_over_7d": preview["mature_strictly_over_7d"],
            "evidence_available": context["evidence_available"], "application_state": application["state"],
            "proposal_id": submission.get("proposal_id") if isinstance(submission, dict) else None,
            "full_vote_and_persona_adoption_verified": False,
            "remaining_evidence": "real_mature_reflection_vote_adoption_and_next_prompt"}

    def _progress(self):
        count, maximum = self._counter()
        return {"ok": True, "state": "in_progress", "chain": {
            "task_kind": self.current["task_kind"], "period_key": self.current["period_key"],
            "run_id": self.current["run_id"], "formal_state": dict(self.current["state"]),
            "source": self.current["source"], "advance_count": self.current["advance_count"],
            "request_count_before": self.current["request_count_before"], "request_count_after": count,
            "request_count_delta": count - self.current["request_count_before"], "total_request_limit": maximum}}

    def snapshot(self):
        """Return driver-owned evidence only; never poll, reopen or replay work."""
        return {"chain_order": list(TASK_KINDS), "completed_chains": dict(self.results),
                "current_chain": self.current["task_kind"] if self.current else None,
                "not_completed": [kind for kind in TASK_KINDS if kind not in self.results],
                "stopped": dict(self.stopped) if self.stopped else None,
                "ordinary_dialogue_sources_verified": len(self.registered_sources),
                "registered_memory_count": len(self.registered_memory_ids),
                "automatic_recovery_attempted": False, "persona_vote_cycle_verified": False}

    def request_json(self, operation, payload_json="{}"):
        try:
            payload = json.loads(payload_json)
            _check(isinstance(payload, dict), "request_invalid")
            if operation == "begin" and set(payload) == {"task_kind", "period_key"}:
                result = self.begin_chain(**payload)
            elif operation == "advance" and not payload:
                result = self.advance_once()
            elif operation == "snapshot" and not payload:
                result = self.snapshot()
            else:
                raise RegisteredFormalProbeError("registered_formal.operation_unavailable")
            return json.dumps(result, ensure_ascii=True, allow_nan=False)
        except BaseException as error:
            return json.dumps(self._halt(error, "request_validation", effect_may_exist=self.current is not None),
                              ensure_ascii=True, allow_nan=False)
