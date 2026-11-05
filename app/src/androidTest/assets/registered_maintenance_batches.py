"""Additional test APK batches, using the current registered facade namespace.

Normal batches mutate through MainActivity. An explicitly accepted full-source
reproduction uses the original enqueue/arm ports, not the UI current intent.
No batch repairs data, replays an uncertain effect or grants a permission.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import re
import uuid
import zlib


_base = None
_batch = {}
MAX_EFFECT_BYTES = 4 * 1024 * 1024
MAX_TOOL_RECORDS = 192
_FULL_OPTIONS = {"allow_full_source_reproduction", "allow_unbounded_model_requests", "observe_until_terminal"}
_JOB_TERMINAL = {"succeeded", "failed", "cancelled"}


def initialize(original_probe):
    global _base
    namespace = getattr(original_probe, "__globals__", None)
    if not isinstance(namespace, dict) or not all(key in namespace for key in
            ("_scope", "_state", "catalog_digest", "_protected_digest", "RegisteredObserver", "check", "sha")):
        raise RuntimeError("registered.maintenance.current_facade_required")
    _base = namespace


def check(value, code):
    _base["check"](value, code)


def sha(value):
    return _base["sha"](value)


def _owner(bridge):
    check(_base is not None, "current_facade_required")
    return _base["_scope"](bridge)


def _same_catalog(owner, expected):
    actual = owner.channel_catalog.snapshot()
    check(_base["catalog_digest"](actual) == expected["catalog_sha256"], "expected_source_catalog_changed")
    selected = actual["bindings"]["beichen"]["primary_chat"]
    check(selected == {key: expected[key] for key in ("channel_id", "model_id")}, "expected_primary_binding_changed")
    return actual


def _without_revision(snapshot):
    value = deepcopy(snapshot)
    value["catalog_revision"] = 0
    return _base["catalog_digest"](value)


def _channel_command(definition, revision, token, suffix):
    return {"schema_version": "2.0", "operation": "llm.management.providers.apply",
        "caller_idempotency_key": "maintenance-" + token + "-" + suffix,
        "expected_revision": revision, "mutation": {"mutation_kind": "put_channel",
            "channel": deepcopy(definition), "credential_action": "keep"}}


def _channel_begin(bridge, payload):
    owner = _owner(bridge)
    check(not _batch and set(payload) == {"channel_id", "model_id", "catalog_sha256", "token"}, "channel_batch_inputs_invalid")
    token = payload["token"]
    check(str(uuid.UUID(token)) == token, "channel_batch_token_invalid")
    snapshot = _same_catalog(owner, payload)
    row = next(item for item in snapshot["channels"] if item["channel"]["channel_id"] == payload["channel_id"])
    check(row["credential"] is not None and row["credential"]["remembered"]
        and row["credential"]["storage"] == "android_keystore", "registered_keystore_route_required")
    original = row["channel"]
    titled = deepcopy(original)
    titled["options"]["android_display_name"] = "Maintenance " + token[:8]
    check(original != titled, "channel_title_collision")
    definitions = [deepcopy(original), titled, deepcopy(original)]
    names = ["model_definition_noop_save", "display_title_change", "display_title_restore"]
    if original["adapter"] == "deepseek":
        switched = deepcopy(original)
        prior = switched["options"].get("android_deepseek_thinking_mode", "default")
        switched["options"]["android_deepseek_thinking_mode"] = "enabled" if prior == "disabled" else "disabled"
        definitions.extend([switched, deepcopy(original)])
        names.extend(["deepseek_mode_change", "deepseek_mode_restore"])
    _batch.update(kind="channel_title", token=token, channel_id=payload["channel_id"],
        model_id=payload["model_id"], original=deepcopy(snapshot), definitions=definitions, names=names,
        index=0, revision=snapshot["catalog_revision"], command=None, effects=[],
        protected=_base["_protected_digest"](owner.channel_catalog),
        persona_binding=deepcopy(_persona_binding(owner.app)))
    return {"planned_commands": names, "model_fields_saved_unchanged": True,
        "physical_model_or_route_change": False, "credential_action": "keep", "model_requests": 0}


def _channel_next(bridge):
    owner = _owner(bridge)
    check(_batch.get("kind") == "channel_title" and _batch["command"] is None, "channel_batch_order_invalid")
    index = _batch["index"]
    if index == len(_batch["definitions"]):
        return {"done": True}
    snapshot = owner.channel_catalog.snapshot()
    check(snapshot["catalog_revision"] == _batch["revision"], "channel_cleanup_cas_changed")
    expected = _batch["original"] if index == 0 else _expected_after(_batch["definitions"][index - 1], _batch["revision"])
    check(_base["catalog_digest"](snapshot) == _base["catalog_digest"](expected), "unrelated_channel_change_detected")
    command = _channel_command(_batch["definitions"][index], _batch["revision"], _batch["token"], _batch["names"][index])
    _batch["command"] = command
    return {"done": False, "stage": _batch["names"][index], "command": command}


def _expected_after(definition, revision):
    expected = deepcopy(_batch["original"])
    expected["catalog_revision"] = revision
    for row in expected["channels"]:
        if row["channel"]["channel_id"] == _batch["channel_id"]:
            row["channel"] = deepcopy(definition)
    return expected


def _persona_binding(app):
    snapshot = app.personality_model.snapshot()
    # The original snapshot contract, not an independently derived UI selection.
    return None if snapshot.binding is None else snapshot.binding.model_dump(mode="json")


def _channel_ack(bridge, reply):
    owner = _owner(bridge)
    command = _batch.get("command")
    check(_batch.get("kind") == "channel_title" and command is not None, "channel_batch_order_invalid")
    index = _batch["index"]
    before = _batch["original"] if index == 0 else _expected_after(_batch["definitions"][index - 1], _batch["revision"])
    old_definition = next(row["channel"] for row in before["channels"] if row["channel"]["channel_id"] == _batch["channel_id"])
    changed = old_definition != command["mutation"]["channel"]
    generation = next(row["credential"]["generation"] for row in before["channels"]
        if row["channel"]["channel_id"] == _batch["channel_id"])
    check(reply.get("channel_id") == _batch["channel_id"] and reply.get("changed") is changed
        and reply.get("replayed") is False and reply.get("credential_generation") == generation
        and reply.get("catalog_revision") == _batch["revision"] + int(changed), "original_channel_receipt_changed")
    expected = _expected_after(command["mutation"]["channel"], reply["catalog_revision"])
    check(_base["catalog_digest"](owner.channel_catalog.snapshot()) == _base["catalog_digest"](expected)
        and _base["_protected_digest"](owner.channel_catalog) == _batch["protected"]
        and _persona_binding(owner.app) == _batch["persona_binding"], "channel_or_credential_or_personality_binding_changed")
    safe = {"stage": _batch["names"][index], "catalog_revision": reply["catalog_revision"],
        "changed": changed, "credential_generation": generation,
        "all_models_options_bindings_and_physical_routes_match_expected": True,
        "opaque_vault_references_unchanged": True}
    _batch["effects"].append(safe)
    _batch.update(command=None, revision=reply["catalog_revision"], index=index + 1)
    return safe


def _channel_finish(bridge):
    owner = _owner(bridge)
    check(_batch.get("kind") == "channel_title" and _batch["index"] == len(_batch["definitions"])
        and _batch["command"] is None, "channel_restore_pending_no_replay")
    current = owner.channel_catalog.snapshot()
    check(_without_revision(current) == _without_revision(_batch["original"])
        and _base["_protected_digest"](owner.channel_catalog) == _batch["protected"]
        and _persona_binding(owner.app) == _batch["persona_binding"], "original_channel_configuration_not_restored")
    return {"commands": _batch["effects"], "original_configuration_restored": True,
        "original_credential_generations_and_vault_references_preserved": True,
        "persona_model_binding_preserved": True, "model_requests": 0,
        "separate_model_display_title_api_available": False,
        "model_save_entry": "original_catalog_put_channel_models_unchanged",
        "cas_receipts_and_audit_retained": True, "current_catalog_sha256": _base["catalog_digest"](current)}


def _daily_begin(bridge, payload):
    owner = _owner(bridge)
    if _FULL_OPTIONS.intersection(payload):
        return _daily_full_begin(bridge, owner, payload)
    check(not _batch and set(payload) == {"channel_id", "model_id", "catalog_sha256", "max_requests", "token", "accept_current_cutoff"}
        and payload["accept_current_cutoff"] is True, "current_formal_cutoff_consent_required")
    token = payload["token"]
    check(str(uuid.UUID(token)) == token, "daily_batch_token_invalid")
    from mobile_formal_manual_policy import manual_chains
    eligibility = next(item for item in manual_chains(owner.formal_host) if item["task_kind"] == "daily_event")
    if not eligibility["eligible"]:
        return {"blocked": True, "reason_code": eligibility["reason_code"],
            "eligibility": eligibility, "model_requests": 0, "automatic_retry_performed": False}
    _base["_begin_live"](bridge, {key: payload[key] for key in ("channel_id", "model_id", "catalog_sha256", "max_requests")})
    invocation = "maintenance-daily-event-" + token
    _batch.update(kind="daily_event", invocation=invocation, expected=deepcopy(payload), formal_run=None)
    observer = _base["_state"]["observer"]
    def authorize(request):
        actual = _owner(bridge)
        check(actual is owner, "daily_original_owner_changed")
        _same_catalog(actual, payload)
        # The native background worker may run before Main returns the enqueue
        # reply. Its original durable invocation binding is already committed.
        formal_run = _daily_invocation_run(actual)
        check(_batch["formal_run"] in {None, formal_run}, "daily_original_run_changed")
        view = actual.formal_host._data_view_for_formal_run(formal_run)
        coordinator = view.ensure_manual_coordinator(execution=False)
        record = actual.app.runtime_state.run_repository.get(request.trace_id)
        binding = coordinator.kernel.trusted_execution(request.trace_id, record)
        check(binding["formal_run_id"] == formal_run
            and record.root_event.source.metadata.get("formal_task_kind") == "daily_event", "daily_execution_not_test_owned")
    observer.authorize = authorize
    return {"task_kind": "daily_event", "invocation_id": invocation,
        "enqueue": {"task_kind": "daily_event", "invocation_id": invocation},
        "current_cutoff_accepted": True, "formal_results_and_audit_will_be_retained": True}


def _daily_history(owner):
    names = ("formal_runs", "mobile_formal_manual_invocations", "mobile_formal_manual_current_requests",
        "run_receipts", "xingshi_job_queue", "formal_run_input_consumptions")
    result = {}
    with owner.formal_host.database.transaction(write=False) as db:
        present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in names:
            rows = {} if name not in present else {row["_rowid"]: sha({key: value.hex() if isinstance(value, bytes)
                else value for key, value in dict(row).items()})
                for row in db.execute('SELECT rowid AS _rowid,* FROM "' + name + '" ORDER BY rowid')}
            result[name] = rows
    return result


def _daily_old_records_unchanged(owner):
    actual = _daily_history(owner)
    before = _batch["old_records"]
    check(all(all(actual[name].get(key) == digest for key, digest in rows.items())
        for name, rows in before.items()), "daily_preexisting_records_changed")
    check(actual["mobile_formal_manual_current_requests"] == before["mobile_formal_manual_current_requests"],
        "daily_reproduction_created_or_changed_ui_current_intent")
    return {"preexisting_records_verified_unchanged": True, "ui_current_intents_verified_unchanged": True,
        "preexisting_record_counts": {name: len(rows) for name, rows in before.items()}}


def _daily_full_begin(bridge, owner, payload):
    from mobile_formal_manual_policy import manual_period
    from mobile_formal_policy import formal_job_id
    check(not _batch and set(payload) == {"channel_id", "model_id", "catalog_sha256", "max_requests", "token",
        "accept_current_cutoff"} | _FULL_OPTIONS and payload["accept_current_cutoff"] is True
        and all(payload[key] is True for key in _FULL_OPTIONS) and payload["max_requests"] is None,
        "explicit_full_source_unbounded_terminal_observation_consent_required")
    token = payload["token"]
    check(str(uuid.UUID(token)) == token, "daily_batch_token_invalid")
    root, captured = owner.formal_host, owner.formal_host.now()
    invocation = "maintenance-full-source-daily-event-" + token
    primary = root.cognition_view()
    with primary.database.transaction(write=False) as db:
        zone = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
            (primary.scope.workspace_id,)).fetchone()[0]
    period = manual_period("daily_event", captured, zone)
    # Exclusive now, with no start_at or selected IDs: all original eligible,
    # unconsumed historical inputs, never today's future end-of-day watermark.
    selection = {"end_before": datetime.fromtimestamp(captured / 1000, timezone.utc).isoformat(
        timespec="milliseconds").replace("+00:00", "Z"), "source_ids": []}
    view = root._manual_data_view("daily_event", period, selection, invocation)
    coordinator = view.ensure_manual_coordinator(execution=False)
    with view.database.transaction(write=False) as db:
        zone = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
            (view.scope.workspace_id,)).fetchone()[0]
        run_id = "manual_run_" + uuid.uuid5(uuid.NAMESPACE_URL, view.scope.workspace_id + "\0" + invocation).hex
        check(db.execute("SELECT 1 FROM formal_runs WHERE run_id=?", (run_id,)).fetchone() is None
            and db.execute("SELECT 1 FROM mobile_formal_manual_invocations WHERE invocation_id=?", (invocation,)).fetchone() is None,
            "daily_reproduction_invocation_already_owned_no_replay")
        check(db.execute("SELECT 1 FROM xingshi_job_queue WHERE state NOT IN ('succeeded','failed','cancelled') LIMIT 1").fetchone()
            is None, "daily_reproduction_original_queue_not_idle")
    period = manual_period("daily_event", captured, zone)
    check(root._manual_data_view("daily_event", period, selection, invocation) is view,
        "daily_reproduction_original_data_view_changed")
    old_records = _daily_history(owner)
    _base["_begin_live"](bridge, {key: payload[key] for key in
        ("channel_id", "model_id", "catalog_sha256", "max_requests")}, allow_unbounded=True)
    plan = {"schema_version": 1, "task_kind": "daily_event", "invocation_id": invocation,
        "run_id": run_id, "job_id": formal_job_id(run_id), "period_key": period, "timezone_name": zone,
        "captured_at_unix_ms": captured, "cutoff_end_exclusive_unix_ms": captured,
        "source_start_unix_ms": 0, "source_selection": selection, "source_workspace_sha256": sha(view.scope.workspace_id),
        "test_max_requests": None, "test_observation_deadline_seconds": None,
        "admission_entry": "original_formal_host.enqueue_manual", "ui_enqueue_current_called": False,
        "ui_22_hour_interval_bypassed_for_this_test_only": True,
        "production_limits_changed": False, "existing_failed_invocation_replayed": False}
    _batch.update(kind="daily_event", full_source_reproduction=True, owner=owner, root=root, view=view,
        invocation=invocation, expected=deepcopy(payload), formal_run=None, planned_run=run_id,
        job_id=plan["job_id"], period=period, zone=zone, selection=selection, captured=captured,
        cutoff_end_exclusive_unix_ms=captured, plan=plan, old_records=old_records,
        enqueue_attempted=False, arm_attempted=False, source_expected=None, source_proof=None)
    _base["_state"]["observer"].authorize = lambda request: _daily_full_authorize(bridge, request)
    _base["_state"]["formal_cleanup"] = _daily_full_cleanup
    return {**plan, "test_plan_sha256": sha(plan), "coverage": "full_original_selected_namespace_history_through_cutoff",
        "formal_results_and_audit_will_be_retained": True}


def _daily_full_owned(bridge):
    from xingshi_business_contracts import normalize_selection
    owner = _owner(bridge)
    check(owner is _batch["owner"] and owner.formal_host is _batch["root"], "daily_original_owner_changed")
    root, view = owner.formal_host, _batch["view"]
    check(root._manual_data_view("daily_event", _batch["period"], _batch["selection"], _batch["invocation"]) is view,
        "daily_reproduction_original_data_view_changed")
    with view.database.transaction(write=False) as db:
        rows = db.execute("SELECT workspace_id,run_id FROM mobile_formal_manual_invocations WHERE invocation_id=? LIMIT 2",
            (_batch["invocation"],)).fetchall()
    if not rows:
        return None
    check(len(rows) == 1 and rows[0]["workspace_id"] == view.scope.workspace_id
        and rows[0]["run_id"] == _batch["planned_run"], "daily_original_invocation_binding_changed")
    coordinator = view.ensure_manual_coordinator(execution=False)
    saved = coordinator._load(_batch["planned_run"])
    run = coordinator.business.get_run(view.scope, _batch["planned_run"])
    check(saved["auth_session_id"] == view.scope.auth_session_id and saved["auth_generation"] == view.scope.auth_generation
        and saved["job_id"] == run["job_id"] == _batch["job_id"]
        and run["task_kind"] == "daily_event" and run["period_key"] == _batch["period"]
        and run["timezone_name"] == _batch["zone"]
        and run["source_selection"] == normalize_selection(_batch["selection"], run)[0]
        and normalize_selection(run["source_selection"], run)[1:] == (0, _batch["captured"])
        and all(run["route"][key] == _batch["expected"][key] for key in ("channel_id", "model_id")),
        "daily_reproduction_original_run_scope_source_or_route_changed")
    return coordinator, saved, run


def _daily_member_shape(bundle):
    members = bundle["organizer_input_manifest"]["members"]
    keys = ("organizer_input_seq", "canonical_memory_id", "memory_revision", "origin_kind", "origin_m01_seq",
        "organizer_input_sha256", "member_sha256")
    return {"manifest_member_count": len(members), "source_memory_count": len({item["canonical_memory_id"] for item in members}),
        "source_input_utf8_bytes": sum(len(_base["canonical"](item["organizer_input"]).encode("utf-8")) for item in members),
        "manifest_members_sha256": sha([{key: item[key] for key in keys} for item in members])}


def _daily_full_source(coordinator, run):
    proof = _batch["source_proof"]
    if proof is not None:
        check(run["source_manifest_sha256"] == proof["source_manifest_sha256"], "daily_reproduction_frozen_source_changed")
        return proof
    source = coordinator.business.get_source_binding(coordinator.scope, run["run_id"])
    bundle = source["receipt"]["bundle"]
    shape = _daily_member_shape(bundle)
    check(source["source_kind"] == "formal_memory_bundle" and bundle["schema_version"] == 3
        and bundle["source_selection"] == _batch["selection"] and shape == _batch["source_expected"]
        and shape["manifest_member_count"] > 0, "daily_reproduction_frozen_manifest_not_exact_full_source")
    proof = {**shape, "source_manifest_sha256": run["source_manifest_sha256"], "source_bundle_sha256": sha(bundle),
        "full_original_eligible_unconsumed_manifest_verified": True, "source_ids_filtered": False,
        "source_start_unix_ms": 0, "cutoff_end_exclusive_unix_ms": _batch["captured"]}
    _batch["source_proof"] = proof
    return proof


def _daily_full_authorize(bridge, request):
    owner = _owner(bridge)
    _same_catalog(owner, _batch["expected"])
    check(owner.app.llm_core_runtime.manager._adapters.get(_batch["expected"]["channel_id"])
        is _base["_state"]["observer"].adapter, "daily_original_adapter_changed")
    owned = _daily_full_owned(bridge)
    check(owned is not None and _batch["arm_attempted"], "daily_reproduction_execution_not_admitted")
    coordinator, saved, run = owned
    record = owner.app.runtime_state.run_repository.get(request.trace_id)
    binding = coordinator.kernel.trusted_execution(request.trace_id, record)
    check(binding["formal_run_id"] == run["run_id"] and binding["job_id"] == run["job_id"]
        and binding["source_manifest_sha256"] == run["source_manifest_sha256"]
        and binding["auth_session_id"] == coordinator.scope.auth_session_id
        and binding["auth_generation"] == coordinator.scope.auth_generation
        and record.queue_sequence > _base["_state"]["queue_before"]
        and record.root_event.source.adapter == "xingshi_formal"
        and record.root_event.source.metadata.get("formal_task_kind") == "daily_event",
        "daily_reproduction_execution_not_exact_new_invocation")
    _daily_full_source(coordinator, run)


def _daily_full_enqueue(bridge):
    owner = _owner(bridge)
    check(_batch.get("full_source_reproduction") and not _batch["enqueue_attempted"], "daily_reproduction_enqueue_not_replayed")
    check(owner is _batch["owner"], "daily_original_owner_changed")
    _same_catalog(owner, _batch["expected"])
    _daily_old_records_unchanged(owner)
    _batch["enqueue_attempted"] = True
    reply = owner.formal_host.enqueue_manual("daily_event", _batch["period"],
        invocation_id=_batch["invocation"], source_selection=deepcopy(_batch["selection"]))
    coordinator, saved, run = _daily_full_owned(bridge)
    check(reply["run_id"] == run["run_id"] == _batch["planned_run"] and reply["job_id"] == _batch["job_id"]
        and reply["job_state"] == "queued" and reply["completed_steps"] == 0 and reply["beichen_run_id"] is None,
        "daily_original_enqueue_changed")
    # The original enqueue has caught up M01. Reuse its complete source policy
    # in a readonly transaction before arming, retaining shape/hash only.
    with coordinator.business._transaction(coordinator.scope, "manual_read", write=False) as db:
        expected = coordinator.business._memory_bundle(db, coordinator.scope, run, _batch["captured"])
    _batch["source_expected"] = _daily_member_shape(expected)
    check(_batch["source_expected"]["manifest_member_count"] > 0, "daily_reproduction_full_source_empty")
    preservation = _daily_old_records_unchanged(owner)
    _batch["formal_run"] = run["run_id"]
    check(owner.formal_manual is not None and owner.formal_manual.host is owner.formal_host,
        "daily_reproduction_original_native_driver_missing")
    _batch["arm_attempted"] = True
    owner.formal_manual.arm(run["run_id"])
    return {"reply": reply, "accepted_full_source": {**_batch["plan"], **preservation,
        "test_plan_sha256": sha(_batch["plan"]), "source_preflight": _batch["source_expected"],
        "original_enqueue_count": 1, "original_native_driver_arm_count": 1,
        "original_current_intent_created": False, "test_called_advance_or_recover": False}}


def _daily_full_cleanup(bridge, cancel):
    check(type(cancel) is bool, "daily_reproduction_cleanup_mode_invalid")
    owned = _daily_full_owned(bridge)
    if owned is None:
        return {"quiescent": not _batch["enqueue_attempted"], "cleanup_unknown": _batch["enqueue_attempted"],
            "run_ids": [], "formal_run_ids": []}
    coordinator, saved, run = owned
    current = coordinator.status(run["run_id"])
    with coordinator.business._transaction(coordinator.scope, "read_execution", write=False) as db:
        rows = db.execute("SELECT beichen_run_id FROM xingshi_formal_executions WHERE workspace_id=? "
            "AND formal_run_id=? ORDER BY attempt LIMIT 2", (coordinator.scope.workspace_id, run["run_id"])).fetchall()
    runs = [row[0] for row in rows]
    check(len(runs) <= 1 and (saved.get("ticket") is None or runs == [saved["ticket"]["beichen_run_id"]]),
        "daily_reproduction_cleanup_ticket_changed")
    statuses = []
    for run_id in runs:
        record = _batch["owner"].app.runtime_state.run_repository.get(run_id)
        check(coordinator.kernel.trusted_execution(run_id, record)["formal_run_id"] == run["run_id"],
            "daily_reproduction_cleanup_execution_changed")
        statuses.append(record.state.status.value)
    return {"quiescent": current["job_state"] in _JOB_TERMINAL and run["status"]
        in {"completed", "completed_noop", "blocked", "failed", "cancelled"}
        and all(status in {"completed", "failed", "cancelled", "timed_out"} for status in statuses),
        "cleanup_unknown": False, "run_ids": runs, "formal_run_ids": [run["run_id"]],
        "job_state": current["job_state"], "formal_run_status": run["status"], "terminal_statuses": statuses,
        "original_cancel_attempted": False, "test_called_advance_or_recover": False,
        "test_deadline_stop_performed": False, "unfinished_original_effect_preserved": current["job_state"] not in _JOB_TERMINAL}


def _daily_full_failure(owner, coordinator, saved):
    if not saved.get("ticket"):
        return {}
    from core.beichen_hub import errors
    from core.beichen_hub.xingshi_graph.formal_failure_diagnostics import (
        XingshiFormalFailureDiagnosticRequest, project_formal_failure_diagnostic)
    try:
        request = XingshiFormalFailureDiagnosticRequest(job_ref=saved["ticket"],
            workspace_id=coordinator.scope.workspace_id, actor_id=coordinator.scope.person_id)
        record = owner.app.runtime_state.run_repository.get(request.job_ref.beichen_run_id)
        diagnostic = project_formal_failure_diagnostic(record, request)
    except Exception:
        return {"failure_detail_source": "unavailable"}
    result = {"failure_detail_source": diagnostic.detail_source, "failure_beichen_status": diagnostic.beichen_status}
    codes = {value for name, value in vars(errors).items() if name.startswith("HUB_")
        and isinstance(value, str) and value.startswith("HUB-")}
    if record.state.failure_code in codes:
        result["failure_outer_code"] = record.state.failure_code
    if diagnostic.typed_terminal is not None:
        for key in ("error_code", "error_module", "timeout_subtype", "llm_error_retryable"):
            value = getattr(diagnostic.typed_terminal, key, None)
            if value is not None:
                result["failure_model_" + key] = value
    elif diagnostic.legacy_terminal_error_code is not None:
        result["failure_model_error_code"] = diagnostic.legacy_terminal_error_code
    return result


def _daily_invocation_run(owner):
    root = owner.formal_host
    view = _batch["view"] if _batch.get("full_source_reproduction") else root.cognition_view()
    business = view.ensure_business()
    with business._transaction(view.scope, "manual_read", write=False) as db:
        rows = db.execute("SELECT run_id FROM mobile_formal_manual_invocations WHERE invocation_id=? LIMIT 2",
            (_batch["invocation"],)).fetchall()
    check(len(rows) == 1, "daily_original_invocation_binding_missing")
    return rows[0]["run_id"]


def _daily_register(bridge, payload):
    owner = _owner(bridge)
    check(_batch.get("kind") == "daily_event" and _batch["formal_run"] is None
        and set(payload) == {"reply", "before_unix_ms", "after_unix_ms"}, "daily_register_order_invalid")
    reply = payload["reply"]
    check(reply.get("task_kind") == "daily_event" and reply.get("job_state") == "queued"
        and reply.get("completed_steps") == 0 and reply.get("beichen_run_id") is None, "daily_original_enqueue_changed")
    run_id = reply["run_id"]
    check(_daily_invocation_run(owner) == run_id, "daily_original_invocation_binding_changed")
    root = owner.formal_host
    base = root.cognition_view()
    business = base.ensure_business()
    with business._transaction(base.scope, "manual_read", write=False) as db:
        rows = db.execute("SELECT request_sha256,CASE WHEN typeof(record_json)='text' "
            "AND length(CAST(record_json AS BLOB))<=4096 THEN record_json ELSE NULL END AS record_json "
            "FROM mobile_formal_manual_current_requests WHERE workspace_id=? AND invocation_id=? LIMIT 2",
            (root.scope.workspace_id, _batch["invocation"])).fetchall()
    check(len(rows) == 1 and rows[0]["record_json"] is not None, "daily_current_intent_missing")
    from mobile_formal_manual_current import _decode, _selection
    intent = _decode(rows[0], workspace_id=root.scope.workspace_id, invocation_id=_batch["invocation"],
        task_kind="daily_event", business=business)
    check(payload["before_unix_ms"] <= intent["captured_at_unix_ms"] <= payload["after_unix_ms"]
        and intent["auth_generation"] == root.scope.auth_generation
        and intent["auth_session_id"] == root.scope.auth_session_id, "daily_current_clock_or_scope_changed")
    view = root._data_view_for_formal_run(run_id)
    run = view.ensure_business().get_run(view.scope, run_id)
    from xingshi_business_contracts import normalize_selection
    check(run["task_kind"] == "daily_event" and run["period_key"] == intent["period_key"]
        and run["source_selection"] == normalize_selection(_selection(intent), run)[0]
        and all(run["route"][key] == _batch["expected"][key] for key in ("channel_id", "model_id")), "daily_current_source_or_route_changed")
    _batch.update(formal_run=run_id, job_id=reply["job_id"], intent_sha256=sha(intent),
        cutoff_end_exclusive_unix_ms=intent["cutoff_end_exclusive_unix_ms"])
    return {"run_id": run_id, "job_id": reply["job_id"], "period_key": intent["period_key"],
        "timezone_name": intent["timezone_name"], "captured_at_unix_ms": intent["captured_at_unix_ms"],
        "cutoff_end_exclusive_unix_ms": intent["cutoff_end_exclusive_unix_ms"],
        "current_intent_sha256": _batch["intent_sha256"], "original_current_clock_and_cutoff_verified": True}


def _actual_model_outputs(owner, run_id):
    from mobile_deepseek import _read_exact_trace
    record = owner.app.runtime_state.run_repository.get(run_id)
    check(record is not None, "original_model_run_missing")
    requests = [row for row in _base["_state"]["observer"].snapshot()["records"]
        if row["run_id"] == run_id and row["outcome"] == "response_received"]
    outputs = []
    for request in requests:
        raw, event = _read_exact_trace(owner.app.xingshi_graph.trace_repository._database,
            run_id=run_id, invocation_id=request["invocation_id"], category="model_output",
            name="model.output.adapted", component="beichen.agent_runner", allow_missing=True)
        if raw is None:
            continue  # Child owner has original Gateway evidence, not an AgentRunner M01 claim.
        response = raw.get("provider_metadata", {}).get("provider_response_id")
        check(event == record.root_event.event_id and raw["invocation_id"] == request["invocation_id"]
            and isinstance(response, str) and _base["text_sha"](response) == request.get("provider_response_id_sha256"),
            "original_m01_provider_binding_changed")
        outputs.append({"invocation_id": request["invocation_id"], "model_output_sha256": sha(raw), "actual_provider_response_id_matches": True})
    return outputs


def _daily_progress(bridge, payload):
    owner = _owner(bridge)
    check(_batch.get("kind") == "daily_event" and _batch["formal_run"] is not None, "daily_progress_order_invalid")
    current = payload["reply"].get("manual", {}).get("run") if "manual" in payload["reply"] else payload["reply"]
    check(isinstance(current, dict) and current["run_id"] == _batch["formal_run"]
        and current["job_id"] == _batch["job_id"] and current["task_kind"] == "daily_event", "daily_original_run_changed")
    safe = {key: current.get(key) for key in ("run_id", "job_id", "period_key", "run_status", "job_state",
        "completed_steps", "total_steps", "beichen_run_id", "dispatch_state", "recovery_required", "failure_code", "receipt_id",
        "organized_through_unix_ms")}
    observer = _base["_state"].get("observer")
    requests = [] if observer is None or not isinstance(current.get("beichen_run_id"), str) else [row for row in observer.snapshot()["records"]
        if row["run_id"] == current.get("beichen_run_id")]
    safe.update(physical_model_in_flight=any(row["outcome"] == "in_flight" for row in requests),
        original_physical_request_count=len(requests), status_read_only=True)
    complete = current["run_status"] in {"completed", "completed_noop"} and current["job_state"] == "succeeded"
    safe["complete"] = complete
    if _batch.get("full_source_reproduction"):
        coordinator, saved, run = _daily_full_owned(bridge)
        safe.update(original_terminal=current["job_state"] in _JOB_TERMINAL,
            test_max_requests=None, test_observation_deadline_seconds=None, test_deadline_stop_performed=False,
            test_called_advance_or_recover=False, ui_enqueue_current_called=False)
        guard = None if observer is None else observer.snapshot().get("test_guard_failure")
        if guard is not None:
            safe.update(test_guard_failure=guard,
                failure_classification="test_observer_guard_failure_not_provider_failure")
        if run["source_manifest_sha256"] is not None:
            safe["full_source"] = _daily_full_source(coordinator, run)
        if current.get("failure_code") or current["job_state"] in {"failed", "cancelled"}:
            safe.update(_daily_full_failure(owner, coordinator, saved))
        if safe["original_terminal"]:
            safe.update(_daily_old_records_unchanged(owner))
    if not complete:
        return safe
    check(current["completed_steps"] == current["total_steps"] == 5 and current["dispatch_state"] == "terminal_acked"
        and not current["recovery_required"], "daily_terminal_not_proven")
    view = owner.formal_host._data_view_for_formal_run(_batch["formal_run"])
    coordinator = view.ensure_manual_coordinator(execution=False)
    business = coordinator.business
    receipt = business.get_run_receipt(coordinator.scope, _batch["formal_run"])
    activation = business.get_source_activation(coordinator.scope, _batch["formal_run"])
    commits = business.get_commit_receipts(coordinator.scope, _batch["formal_run"])
    check(receipt is not None and receipt["receipt_id"] == current["receipt_id"]
        and receipt["status"] == current["run_status"]
        and receipt["commit_ids"] == [item["commit_id"] for item in commits], "daily_original_business_receipt_missing")
    from mobile_formal_manual_policy import completed_projection
    projection = completed_projection(business, coordinator.scope, _batch["formal_run"])
    check(current.get("organized_through_unix_ms") == projection["organized_through_unix_ms"]
        == _batch["cutoff_end_exclusive_unix_ms"] - 1, "daily_original_organized_through_changed")
    original = coordinator._load(_batch["formal_run"])
    from core.beichen_hub.xingshi_graph.formal_analysis import XingshiFormalJobRef
    ticket = XingshiFormalJobRef.model_validate(original["ticket"])
    outcome = coordinator.kernel.artifacts.load_outcome(ticket)
    ack = coordinator.kernel.artifacts.load_ack_receipt(ticket)
    check(isinstance(outcome, dict) and isinstance(ack, dict) and outcome.get("response_outbox") == ack
        and ack.get("status") == "delivered", "daily_original_formal_ack_missing")
    outputs = _actual_model_outputs(owner, ticket.beichen_run_id)
    check(outputs, "daily_actual_provider_m01_missing")
    safe.update(original_business_receipt_sha256=sha(receipt), original_source_activation_sha256=sha(activation),
        original_receipted_source_activation_verified=True, commit_receipt_count=len(commits),
        commit_receipts_sha256=sha(commits), original_formal_ack_sha256=sha(ack), model_outputs=outputs,
        formal_results_and_audit_retained=True, sql_cleanup_performed=False,
        semantic_completion_proven=False, human_semantic_review_required=True)
    return safe


def _dispatch(bridge, operation, payload):
    if operation == "channel_begin":
        return _channel_begin(bridge, payload)
    if operation == "channel_next":
        return _channel_next(bridge)
    if operation == "channel_ack":
        return _channel_ack(bridge, payload["reply"])
    if operation == "channel_finish":
        return _channel_finish(bridge)
    if operation == "daily_begin":
        return _daily_begin(bridge, payload)
    if operation == "daily_full_enqueue":
        check(not payload, "daily_reproduction_enqueue_inputs_invalid")
        return _daily_full_enqueue(bridge)
    if operation == "daily_register":
        return _daily_register(bridge, payload)
    if operation == "daily_progress":
        return _daily_progress(bridge, payload)
    raise RuntimeError("registered.maintenance.additional_batch_unavailable")


def probe_json(operation, raw="{}"):
    try:
        check(isinstance(raw, str) and len(raw.encode("utf-8")) <= MAX_EFFECT_BYTES, "batch_input_budget_exceeded")
        payload = json.loads(raw)
        check(isinstance(payload, dict), "batch_inputs_invalid")
        import android_bridge as bridge
        with bridge._require_identity().authenticated_operation():
            result = _dispatch(bridge, operation, payload)
        return _base["canonical"]({"ok": True, **result})
    except Exception as error:
        code = getattr(error, "code", "registered.maintenance.additional_batch_failed")
        if not isinstance(code, str) or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code) is None:
            code = "registered.maintenance.additional_batch_failed"
        return json.dumps({"ok": False, "error_code": code, "error_type": type(error).__name__})
