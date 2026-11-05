"""One selected ordinary M01 source through the original Android formal host.

This test namespace never authors a model reply, clock, memory, permission or
current-entry intent. Only the original enqueue/arm ports mutate business data.
Successful receipts remain selected-only, including the real UI interval.
"""
from contextlib import closing
from datetime import datetime, timezone
import json
import re
import sqlite3
import uuid


_base = None
_extra = None
_case = {}
MAX_SOURCE_BYTES = 16 * 1024
MAX_METADATA_BYTES = 64 * 1024
_TERMINAL = {"succeeded", "failed", "cancelled"}
_BUSINESS_TERMINAL = {"completed", "completed_noop", "blocked", "failed", "cancelled"}


def initialize(original_probe, batches_source):
    global _base, _extra
    namespace = getattr(original_probe, "__globals__", None)
    if not isinstance(namespace, dict) or not all(key in namespace for key in
            ("_scope", "_begin_live", "_state", "check", "sha", "canonical")):
        raise RuntimeError("registered.maintenance.current_facade_required")
    _base = namespace
    check(isinstance(batches_source, str) and 0 < len(batches_source.encode("utf-8")) <= 512 * 1024,
        "selected_original_batches_missing")
    _extra = {}
    exec(batches_source, _extra)
    _extra["initialize"](original_probe)


def check(value, code):
    _base["check"](value, code)


def sha(value):
    return _base["sha"](value)


def _owner(bridge):
    owner = _base["_scope"](bridge)
    if _case:
        check(owner is _case["owner"] and owner.formal_host is _case["root"],
            "selected_original_owner_changed")
    return owner


def _source(owner, source_run, memory_id=None):
    root = owner.formal_host
    record = owner.app.runtime_state.run_repository.get(source_run)
    check(record is not None and record.state.status.value == "completed"
        and record.root_event.source.adapter != "xingshi_formal"
        and not record.root_event.metadata.get("beichen_agent_task_feedback")
        and record.root_event.source.metadata.get("beichen_trusted_host_scope")
            == root.governance.trusted_host_scope(record.root_event.session.session_id),
        "selected_ordinary_source_not_verified")
    outbox = owner.app.runtime_state._database.read_all(
        "SELECT status,payload_bytes,length(payload) AS stored_bytes FROM response_outbox WHERE run_id=? LIMIT 33",
        (source_run,))
    check(0 < len(outbox) <= 32 and all(row["status"] == "delivered"
        and type(row["payload_bytes"]) is int and 0 < row["payload_bytes"] <= MAX_METADATA_BYTES
        and 0 < row["stored_bytes"] <= MAX_METADATA_BYTES for row in outbox),
        "selected_ordinary_ack_budget_or_status_invalid")
    responses = owner.app.runtime.inspect_run_responses(source_run)
    check(any(item.response is not None and item.response.kind.value == "final"
        and str(item.response.run_id) == source_run and item.status.value == "delivered" for item in responses),
        "selected_ordinary_final_ack_missing")
    scopes = root.cognition_scopes
    workspaces = tuple(scope.workspace_id for scope in scopes)
    check(0 < len(workspaces) <= 32, "selected_owned_namespace_budget_invalid")
    condition = " AND memory.canonical_memory_id=?" if memory_id is not None else ""
    params = (*workspaces, source_run, *([memory_id] if memory_id is not None else []), MAX_SOURCE_BYTES)
    # Only scalar source metadata crosses this read. Do not fetch a large body
    # merely to discover that it cannot be the one bounded source.
    with root.database.transaction(write=False) as db:
        rows = db.execute("""SELECT memory.workspace_id,memory.canonical_memory_id,
            memory.experienced_at_unix_ms,memory.origin_m01_seq,memory.origin_m01_information_id,
            memory.origin_m01_final_hash,input.organizer_input_seq,input.organizer_input_sha256,
            length(CAST(input.organizer_input_json AS BLOB))
                +length(CAST(memory.final_standard_information_json AS BLOB)) AS source_input_bytes
            FROM formal_memory_records memory JOIN formal_memory_organizer_inputs input
                ON input.workspace_id=memory.workspace_id AND input.canonical_memory_id=memory.canonical_memory_id
                AND input.input_revision=memory.revision
            WHERE memory.workspace_id IN (""" + ",".join("?" for _ in workspaces) + """ )
            AND memory.source_run_id=? AND memory.memory_type='inbound.human_message'
            AND memory.memory_status IN ('complete','partial') AND memory.is_model_visible=1
            AND memory.revision=memory.created_at_unix_ms AND input.origin_kind='initial'
            AND NOT EXISTS(SELECT 1 FROM json_each(memory.body_parts_json) part
                WHERE json_extract(part.value,'$.kind')<>'text')
            AND EXISTS(SELECT 1 FROM json_each(memory.body_parts_json) part
                WHERE trim(coalesce(json_extract(part.value,'$.text'),''))<>'')
            AND NOT EXISTS(SELECT 1 FROM formal_run_input_consumptions consumed
                WHERE consumed.workspace_id=input.workspace_id AND consumed.period_kind='daily_event'
                AND consumed.organizer_input_seq=input.organizer_input_seq)""" + condition + """
            AND source_input_bytes BETWEEN 1 AND ? ORDER BY source_input_bytes,memory.canonical_memory_id LIMIT 1""",
            params).fetchall()
    check(len(rows) == 1, "selected_small_ordinary_source_unavailable")
    row = dict(rows[0])
    selected = [scope for scope in scopes if scope.workspace_id == row["workspace_id"]]
    check(len(selected) == 1, "selected_source_namespace_not_unique")
    view = root.cognition_view(selected[0])
    memory = view.memory.get_formal_memory(view.scope, row["canonical_memory_id"], model_recall=True)
    source = (memory.get("source_identity") or {}).get("source") if isinstance(memory, dict) else None
    check(isinstance(memory, dict) and memory.get("canonical_memory_id") == row["canonical_memory_id"]
        and memory.get("record_id") == row["canonical_memory_id"] and memory.get("memory_type") == "inbound.human_message"
        and isinstance(source, dict) and source.get("runtime", {}).get("run_id") == source_run
        and memory.get("origin_m01_seq") == row["origin_m01_seq"]
        and source.get("information_id") == row["origin_m01_information_id"]
        and source.get("final_hash") == row["origin_m01_final_hash"], "selected_model_recall_or_m01_binding_missing")
    with view.database.transaction(write=False) as db:
        zone = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
            (view.scope.workspace_id,)).fetchone()[0]
    return view, row, zone


def _begin(bridge, payload):
    from mobile_formal_manual_policy import manual_chains, manual_period, manual_cutoff
    from mobile_formal_policy import formal_job_id
    owner = _owner(bridge)
    check(not _case and set(payload) == {"token", "channel_id", "model_id", "catalog_sha256", "max_requests",
        "source_run_id", "source_memory_id", "accept_selected_receipt"}
        and payload["accept_selected_receipt"] is True and type(payload["max_requests"]) is int
        and 1 <= payload["max_requests"] <= 10, "selected_consent_or_total_request_cap_invalid")
    token = payload["token"]
    check(str(uuid.UUID(token)) == token and re.fullmatch(r"run_[a-f0-9]{32}", payload["source_run_id"]),
        "selected_source_or_token_invalid")
    check(payload["source_memory_id"] is None or isinstance(payload["source_memory_id"], str)
        and 0 < len(payload["source_memory_id"]) <= 160, "selected_memory_id_invalid")
    view, source, zone = _source(owner, payload["source_run_id"], payload["source_memory_id"])
    root, captured = owner.formal_host, owner.formal_host.now()
    period = manual_period("daily_event", captured, zone)
    cutoff = manual_cutoff("daily_event", period, captured, zone)
    check(source["experienced_at_unix_ms"] < cutoff, "selected_source_after_actual_cutoff")
    selection = {"source_ids": [source["canonical_memory_id"]], "end_before": datetime.fromtimestamp(
        cutoff / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")}
    invocation = "maintenance-selected-daily-event-" + token
    selected_view = root._manual_data_view("daily_event", period, selection, invocation)
    check(selected_view is view, "selected_original_namespace_admission_changed")
    eligibility = next(item for item in manual_chains(view, now=captured) if item["task_kind"] == "daily_event")
    check(eligibility["eligible"], eligibility.get("reason_code") or "selected_manual_policy_blocked")
    run_id = "manual_run_" + uuid.uuid5(uuid.NAMESPACE_URL, view.scope.workspace_id + "\0" + invocation).hex
    with view.database.transaction(write=False) as db:
        check(db.execute("SELECT 1 FROM formal_runs WHERE run_id=?", (run_id,)).fetchone() is None,
            "selected_invocation_already_owned_no_replay")
    _base["_begin_live"](bridge, {key: payload[key] for key in ("channel_id", "model_id", "catalog_sha256", "max_requests")})
    _case.update(owner=owner, root=root, view=view, source=source, source_run=payload["source_run_id"],
        expected=dict(payload), invocation=invocation, period=period, selection=selection, cutoff=cutoff,
        captured=captured, formal_run=run_id, job_id=formal_job_id(run_id), enqueue_attempted=False,
        cancel_attempted=False, cleanup_unknown=False, source_proof=None)
    _base["_state"]["formal_cleanup"] = _cleanup
    _base["_state"]["observer"].authorize = lambda request: _authorize(bridge, request)
    return {"task_kind": "daily_event", "invocation_id": invocation, "source_run_id": _case["source_run"],
        "source_memory_id": source["canonical_memory_id"], "source_input_bytes_preflight": source["source_input_bytes"],
        "source_model_recall_verified": True, "ordinary_final_delivered_verified": True,
        "period_key": period, "timezone_name": zone, "captured_at_unix_ms": captured,
        "cutoff_end_exclusive_unix_ms": cutoff, "source_selection": selection,
        "max_requests": payload["max_requests"], "coverage": "selected_only",
        "original_diagnostic_host_not_main_six_entry_acceptance": True,
        "selected_receipt_and_22_hour_ui_interval_will_be_retained": True}


def _owned(bridge):
    _owner(bridge)
    view = _case["root"]._manual_data_view("daily_event", _case["period"], _case["selection"], _case["invocation"])
    check(view is _case["view"], "selected_original_data_view_changed")
    with view.database.transaction(write=False) as db:
        rows = db.execute("SELECT workspace_id,run_id FROM mobile_formal_manual_invocations WHERE invocation_id=? LIMIT 2",
            (_case["invocation"],)).fetchall()
        partial = db.execute("SELECT run_id FROM formal_runs WHERE run_id=?", (_case["formal_run"],)).fetchone()
    if not rows:
        check(partial is None, "selected_enqueue_partial_effect_unknown")
        return None
    check(len(rows) == 1 and rows[0]["workspace_id"] == view.scope.workspace_id
        and rows[0]["run_id"] == _case["formal_run"], "selected_original_invocation_binding_changed")
    coordinator = view.ensure_manual_coordinator(execution=False)
    saved = coordinator._load(_case["formal_run"])
    check(saved["job_id"] == _case["job_id"] and saved["auth_session_id"] == view.scope.auth_session_id
        and saved["auth_generation"] == view.scope.auth_generation, "selected_original_job_or_auth_changed")
    return coordinator, saved, coordinator.status(_case["formal_run"])


def _frozen_source(coordinator, run):
    source = coordinator.business.get_source_binding(coordinator.scope, run["run_id"])
    bundle = source["receipt"]["bundle"]
    members = bundle["organizer_input_manifest"]["members"]
    memory_id = _case["source"]["canonical_memory_id"]
    check(source["source_kind"] == "formal_memory_bundle" and bundle["schema_version"] == 3
        and bundle["source_selection"] == _case["selection"] and 0 < len(members) <= 16
        and all(item["canonical_memory_id"] == memory_id for item in members),
        "selected_frozen_manifest_not_exact_single_source")
    size = sum(len(_base["canonical"](item["organizer_input"]).encode("utf-8")) for item in members)
    check(0 < size <= MAX_SOURCE_BYTES and all(item["origin_kind"] == "initial"
        and item["origin_m01_seq"] == _case["source"]["origin_m01_seq"]
        and item["organizer_input_seq"] == _case["source"]["organizer_input_seq"]
        and item["organizer_input_sha256"] == _case["source"]["organizer_input_sha256"] for item in members),
        "selected_actual_source_volume_or_origin_changed")
    proof = {"source_memory_id": memory_id, "manifest_member_count": len(members), "source_input_utf8_bytes": size,
        "source_manifest_sha256": run["source_manifest_sha256"], "source_bundle_sha256": sha(bundle),
        "coverage": "selected_only", "nonempty_manifest_exact_selected_source": True}
    check(_case["source_proof"] in (None, proof), "selected_frozen_source_changed")
    _case["source_proof"] = proof
    return proof


def _authorize(bridge, request):
    from mobile_formal_context import FORMAL_CONTEXT_POLICY_VERSION
    from mobile_formal_policy import CURRENT_FORMAL_POLICY_VERSION, require_current_policy
    from xingshi_business_contracts import normalize_selection
    owner = _owner(bridge)
    _extra["_same_catalog"](owner, _case["expected"])
    coordinator, saved, status = _owned(bridge)
    run = coordinator.business.get_run(coordinator.scope, _case["formal_run"])
    policy = require_current_policy(coordinator.business, coordinator.scope, run["run_id"])
    check(policy["managed_policy_version"] == CURRENT_FORMAL_POLICY_VERSION == 3
        and run["task_kind"] == "daily_event" and run["period_key"] == _case["period"]
        and run["source_selection"] == normalize_selection(_case["selection"], run)[0]
        and run["job_id"] == _case["job_id"], "selected_current_framework_or_policy_changed")
    record = owner.app.runtime_state.run_repository.get(request.trace_id)
    binding = coordinator.kernel.trusted_execution(request.trace_id, record)
    check(binding["formal_run_id"] == run["run_id"] and binding["job_id"] == run["job_id"]
        and binding["source_manifest_sha256"] == run["source_manifest_sha256"]
        and binding["auth_session_id"] == coordinator.scope.auth_session_id
        and binding["auth_generation"] == coordinator.scope.auth_generation
        and record.queue_sequence > _base["_state"]["queue_before"]
        and record.root_event.source.adapter == "xingshi_formal"
        and record.root_event.source.metadata.get("mobile_formal_context_policy") == FORMAL_CONTEXT_POLICY_VERSION,
        "selected_execution_not_exact_new_invocation")
    _frozen_source(coordinator, run)


def _enqueue(bridge):
    owner = _owner(bridge)
    check(not _case["enqueue_attempted"], "selected_enqueue_not_replayed")
    _case["enqueue_attempted"] = True
    reply = owner.formal_host.enqueue_manual("daily_event", _case["period"],
        invocation_id=_case["invocation"], source_selection=dict(_case["selection"]))
    coordinator, saved, current = _owned(bridge)
    check(reply["run_id"] == current["run_id"] == _case["formal_run"] and reply["job_id"] == _case["job_id"]
        and reply["job_state"] == "queued" and reply["completed_steps"] == 0,
        "selected_original_enqueue_receipt_changed")
    _extra["_batch"].update(kind="daily_event", formal_run=_case["formal_run"], job_id=_case["job_id"],
        cutoff_end_exclusive_unix_ms=_case["cutoff"])
    check(owner.formal_manual is not None and owner.formal_manual.host is owner.formal_host,
        "selected_original_native_driver_missing")
    owner.formal_manual.arm(_case["formal_run"])
    return {"run_id": reply["run_id"], "job_id": reply["job_id"], "period_key": reply["period_key"],
        "original_enqueue_count": 1, "original_native_driver_armed": True, "test_called_advance_or_recover": False}


def _cleanup(bridge, cancel):
    _owner(bridge)
    check(type(cancel) is bool, "selected_cleanup_mode_invalid")
    owned = _owned(bridge)
    if owned is None:
        return {"quiescent": True, "cleanup_unknown": _case["cleanup_unknown"], "run_ids": [], "formal_run_ids": []}
    coordinator, saved, current = owned
    needs_cancel = current["job_state"] not in _TERMINAL or current["run_status"] not in _BUSINESS_TERMINAL
    if cancel and needs_cancel and current["job_state"] != "succeeded" and not _case["cancel_attempted"]:
        _case["cancel_attempted"] = True
        try:
            check(current["dispatch_state"] not in {"uncertain", "dispatching"}, "selected_cancel_submission_unknown")
            _case["root"].cancel_manual(_case["formal_run"], expected_job_revision=current["job_revision"])
        except Exception:
            _case["cleanup_unknown"] = True
        coordinator, saved, current = _owned(bridge)
    ticket = saved.get("ticket")
    # Execution admission commits before submit returns its ticket. Read that
    # exact formal binding too, so an early physical call is never unowned.
    with coordinator.business._transaction(coordinator.scope, "read_execution", write=False) as db:
        rows = db.execute("SELECT beichen_run_id FROM xingshi_formal_executions "
            "WHERE workspace_id=? AND formal_run_id=? ORDER BY attempt LIMIT 2",
            (coordinator.scope.workspace_id, _case["formal_run"])).fetchall()
    runs = [row[0] for row in rows]
    check(len(runs) <= 1 and (ticket is None or runs == [ticket["beichen_run_id"]]),
        "selected_cleanup_execution_count_or_ticket_changed")
    statuses = []
    for run_id in runs:
        record = _case["owner"].app.runtime_state.run_repository.get(run_id)
        binding = coordinator.kernel.trusted_execution(run_id, record)
        check(binding["formal_run_id"] == _case["formal_run"], "selected_cleanup_execution_changed")
        statuses.append(record.state.status.value)
    terminal = current["job_state"] in _TERMINAL and current["run_status"] in _BUSINESS_TERMINAL
    return {"quiescent": terminal and all(status in {"completed", "failed", "cancelled", "timed_out"} for status in statuses)
        and not _case["cleanup_unknown"], "cleanup_unknown": _case["cleanup_unknown"], "run_ids": runs,
        "formal_run_ids": [_case["formal_run"]], "terminal_statuses": statuses, "job_state": current["job_state"],
        "formal_run_status": current["run_status"], "original_cancel_attempted": _case["cancel_attempted"],
        "original_retry_or_recovery_performed": False}


def _terminal(coordinator, saved, current):
    from core.beichen_hub.xingshi_graph import formal_analysis as original
    from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri
    check(saved.get("boundary_begin_state") == saved.get("boundary_complete_state") == "boundary_recorded"
        and saved.get("boundary_cleanup_state") == "released", "selected_original_boundary_or_release_pending")
    run_id = current["beichen_run_id"]
    kernel = coordinator.kernel
    record = _case["owner"].app.runtime_state.run_repository.get(run_id)
    binding = kernel.trusted_execution(run_id, record)
    path = kernel.contexts._path(run_id)
    check(path.is_file() and path.stat().st_size <= MAX_METADATA_BYTES, "selected_context_metadata_unavailable")
    state = json.loads(path.read_text(encoding="utf-8"))
    digest = state.pop("state_sha256")
    check(digest == original._sha256_json(state) and state.get("released") is True
        and state["binding"]["formal_run_id"] == _case["formal_run"] and state["binding"]["beichen_run_id"] == run_id
        and isinstance(state.get("last_write"), dict) and isinstance(state.get("clear"), dict),
        "selected_ledger_write_clear_or_context_release_missing")
    repository = _case["owner"].app.runtime_state.tool_executions
    metadata = repository._database.read_all("SELECT tool_call_id,status,effect_stage,request_bytes,result_bytes "
        "FROM tool_executions WHERE run_id=? ORDER BY rowid LIMIT 49", (run_id,))
    check(0 < len(metadata) <= 48 and all(row["status"] == "completed" and row["effect_stage"] == "result_recorded"
        and type(row["request_bytes"]) is int and 0 < row["request_bytes"] <= MAX_METADATA_BYTES
        and type(row["result_bytes"]) is int and 0 < row["result_bytes"] <= MAX_METADATA_BYTES for row in metadata),
        "selected_original_tool_settlement_or_budget_invalid")
    tools = []
    for item in metadata:
        row = repository._database.read_one("SELECT * FROM tool_executions WHERE run_id=? AND tool_call_id=?",
            (run_id, item["tool_call_id"]))
        request, result = repository._decode_request(row), repository._decode_result(row)
        check(request.run_id == result.run_id == run_id and request.execution_id == result.execution_id
            and request.llm_name == result.llm_name, "selected_original_tool_binding_changed")
        tools.append({"llm_name": request.llm_name, "execution_id": str(request.execution_id),
            "status": result.status.value, "result_sha256": sha(result.model_dump(mode="json"))})
    successful = {item["llm_name"] for item in tools if item["status"] == "succeeded"}
    check({"xsy_ledger_write", "xsy_ledger_clear", "xingshi_formal_review", "xingshi_formal_finish"} <= successful,
        "selected_ledger_review_finish_clear_tools_missing")
    check(any(item["llm_name"] == "xsy_ledger_write" and item["status"] == "succeeded"
        and item["execution_id"] == state["last_write"]["execution_id"] for item in tools)
        and any(item["llm_name"] == "xsy_ledger_clear" and item["status"] == "succeeded"
        and item["execution_id"] == state["clear"]["execution_id"] for item in tools)
        and state["last_write"]["task_id"] in state["clear"]["task_ids"],
        "selected_ledger_receipt_execution_binding_missing")
    proposal = kernel.artifacts.load_proposal_artifact(saved["output_ref"], saved["output_sha256"])
    collections = ("events", "cognitions", "cognition_revisions", "relationships", "temporary_knowledge",
        "organizations", "organization_memberships", "journals")
    counts = {key: len(proposal[key]) for key in collections}
    check(not sum(counts.values()) or "xingshi_formal_stage" in successful, "selected_actual_proposal_stage_missing")
    boundaries = []
    boundary_path = coordinator.host.database.path.parent / "formal_boundary_state.sqlite3"
    with closing(sqlite3.connect(sqlite_file_uri(boundary_path) + "?mode=ro", uri=True, timeout=5)) as db:
        rows = db.execute("SELECT phase,CASE WHEN length(CAST(record_json AS BLOB))<=? THEN record_json END "
            "FROM formal_boundary_records WHERE workspace_id=? AND formal_run_id=? ORDER BY phase LIMIT 3",
            (MAX_METADATA_BYTES, coordinator.scope.workspace_id, _case["formal_run"])).fetchall()
    check(len(rows) == 2 and {row[0] for row in rows} == {"started", "completed"}, "selected_boundary_pair_missing")
    for phase, raw in rows:
        check(raw is not None, "selected_boundary_metadata_budget_exceeded")
        boundary = json.loads(raw)
        memory = coordinator.host.memory.get_formal_memory(coordinator.scope, boundary["canonical_memory_id"], model_recall=True)
        check(boundary["state"] == "boundary_recorded" and boundary["formal_run_id"] == _case["formal_run"]
            and boundary["beichen_run_id"] == run_id and memory is not None
            and memory["origin_m01_seq"] == boundary["m01_sequence"]
            and memory["source_identity"]["source"]["final_hash"] == boundary["final_hash"]
            and (phase != "completed" or boundary["cleanup_state"] == "released"),
            "selected_boundary_ordinary_m01_or_release_changed")
        boundaries.append({"phase": phase, "canonical_memory_id": boundary["canonical_memory_id"],
            "m01_sequence": boundary["m01_sequence"], "original_record_sha256": sha(boundary),
            "ordinary_model_recall_verified": True})
    formal = coordinator.business.get_run(coordinator.scope, _case["formal_run"])
    return {"new_managed_policy_version": 3, "current_framework_version": formal["binding_version"],
        "original_tools": tools, "actual_proposal_counts": counts, "empty_proposal_forced": False,
        "original_ledger_metadata_sha256": digest, "original_ledger_write_clear_verified": True,
        "original_context_released": True, "ordinary_start_end_memories": boundaries,
        "coverage": "selected_only", "full_library_through_cutoff_claimed": False,
        "selected_receipt_and_22_hour_ui_interval_retained": True, "semantic_completion_proven": False}


def _progress(bridge, payload):
    coordinator, saved, current = _owned(bridge)
    check(set(payload) == {"reply"}, "selected_progress_inputs_invalid")
    safe = _extra["_daily_progress"](bridge, payload)
    if not safe["complete"]:
        return safe
    if not (saved.get("boundary_begin_state") == saved.get("boundary_complete_state") == "boundary_recorded"
            and saved.get("boundary_cleanup_state") == "released"):
        return {**safe, "complete": False, "business_receipt_complete": True, "original_boundary_or_release_pending": True}
    proof = _frozen_source(coordinator, coordinator.business.get_run(coordinator.scope, _case["formal_run"]))
    return {**safe, **_terminal(coordinator, saved, current), "selected_source": proof, "passed": True}


def probe_json(operation, raw="{}"):
    try:
        check(isinstance(raw, str) and len(raw.encode("utf-8")) <= MAX_METADATA_BYTES, "selected_input_budget_exceeded")
        payload = json.loads(raw)
        check(isinstance(payload, dict), "selected_inputs_invalid")
        import android_bridge as bridge
        with bridge._require_identity().authenticated_operation():
            if operation == "begin":
                result = _begin(bridge, payload)
            elif operation == "enqueue" and not payload:
                result = _enqueue(bridge)
            elif operation == "progress":
                result = _progress(bridge, payload)
            else:
                raise RuntimeError("registered.maintenance.selected_operation_unavailable")
        return _base["canonical"]({"ok": True, **result})
    except Exception as error:
        code = getattr(error, "code", "registered.maintenance.selected_formal_failed")
        if not isinstance(code, str) or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code) is None:
            code = "registered.maintenance.selected_formal_failed"
        return json.dumps({"ok": False, "error_code": code, "error_type": type(error).__name__})
