"""Opt-in selected-task audit on the registered installation, never a reply generator.

Legacy registered guards remain unchanged. This entry verifies the independent
channel owners and observes the production controller/AgentRunner as sole ACKs.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registered_install_probe as base
from registered_android_simplification_guard import AndroidSimplificationGuard, MAX_REQUESTS, MAX_OUTPUT, MAX_SECONDS


state = base._state
OWNER_PATH = {"beichen": "shared-channels", "workbench": "workbench-channels"}
ROLE = {"beichen": "primary_chat", "workbench": "parent"}
_DIAGNOSTIC_OPERATIONS = frozenset({
    "preflight", "guard", "catalog_plan", "catalog_session_load", "catalog_configured", "catalog_ready",
    "connected", "register_session", "runs", "run", "inspiration_observe", "delegation", "integrity",
})
_MAX_JOURNAL_EVENTS = 2048
_MAX_JOURNAL_BYTES = 8 * 1024 * 1024
WORKBENCH_CASES = ("full", "delegation")


def check(value, code):
    base._check(value, "android_simplification." + code)


def set_ui_receipt_reader(reader):
    return base.set_ui_receipt_reader(reader)


def _catalog_file(root, scope, owner):
    path = root / OWNER_PATH[owner] / "catalog.sqlite3"
    if not path.exists():
        return None
    with base._readonly(path) as db:
        row = db.execute("SELECT * FROM mobile_channel_state WHERE singleton=1").fetchone()
        check(row is not None and row["person_id"] == scope.person_id and row["workspace_id"] == scope.workspace_id,
              "catalog_scope_changed")
        check(base._count(db, "mobile_channel_vault_cleanup") == 0, "existing_vault_cleanup_pending")
        channels = [dict(item) for item in db.execute("SELECT * FROM mobile_channels ORDER BY channel_id LIMIT 33")]
        bindings = [dict(item) for item in db.execute("SELECT * FROM mobile_channel_bindings ORDER BY owner,role LIMIT 33")]
        check(len(channels) <= 32 and len(bindings) <= 32, "catalog_inventory_bound")
        protected = [{"channel_id": item["channel_id"], "credential_generation": item["credential_generation"],
            "vault_reference_sha256": hashlib.sha256(item["vault_ref"].encode()).hexdigest()}
            for item in db.execute("SELECT channel_id,credential_generation,vault_ref FROM mobile_channel_protected_credentials ORDER BY channel_id LIMIT 33")]
        check(len(protected) <= 32, "catalog_inventory_bound")
        receipts = {}
        for table in ("mobile_channel_receipts", "mobile_channel_receipt_tombstones"):
            digest, count = hashlib.sha256(), 0
            for item in db.execute("SELECT * FROM " + table + " ORDER BY caller_key LIMIT 4097"):
                count += 1
                check(count <= 4096, "catalog_receipt_inventory_bound")
                digest.update(json.dumps(dict(item), sort_keys=True, ensure_ascii=True).encode())
                digest.update(b"\n")
            receipts[table] = {"count": count, "sha256": digest.hexdigest()}
        # Only secret-free catalog metadata is retained in-process. Keystore
        # contents are neither loaded by this fixture nor included in evidence.
        return {"state": dict(row), "channels": channels, "bindings": bindings,
            "protected": protected, "receipts": receipts}


def _history(host):
    from mobile_workbench_local_view import MobileWorkbenchLocalView
    view = MobileWorkbenchLocalView(host.database.path.parent, scope=host.scope)
    rows, cursor = {}, None
    try:
        for _ in range(6):
            payload = {"schema_version": "2.0", "operation": "llm.control.observation.task.list", "limit": 50}
            if cursor is not None:
                payload["cursor"] = cursor
            page = view.call_control(payload)
            for item in page["tasks"]:
                ref = item["execution_ref"]
                check(ref not in rows and item["lifecycle_state"] == "terminal", "existing_workbench_task_not_terminal")
                detail = view.call_control({"schema_version": "2.0", "operation": "llm.control.observation.task.get", "execution_ref": ref})
                check(detail.get("delivery", {}).get("state") == "accepted", "existing_workbench_report_not_acked")
                rows[ref] = hashlib.sha256(json.dumps(detail, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
            cursor = page.get("next_cursor")
            if cursor is None:
                return rows
        check(False, "history_inventory_bound")
    finally:
        view.close()


def _binding_preflight_inventory(bridge, host, root, runtime_connection):
    """Read-only exclusions only after original cold-start Run/Task validation."""
    from core.beichen_hub.contracts import canonical_json_hash
    from mobile_cold_start import (ABANDONED_REASON, PayloadCodec, RuntimeStateConfigStore,
        SQLiteAgentTaskRepository, SQLiteRunRepository, _ReadonlyRunDatabase,
        _record_scope, read_cold_start_runtime_record)
    from core.beichen_hub.errors import HUB_STATE_DATABASE_FAILED
    from mobile_workbench import MobileWorkbench
    from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskSubmitRequest

    root = Path(root).resolve()
    check(host.database.path.parent.resolve() == root and not host._closed, "binding_storage_scope_changed")
    path = root / "beichen-workbench" / "bindings.sqlite3"
    verified = set()
    if not path.exists():
        return {"unacked_bindings": 0, "abandoned_bindings_not_acked": 0}, verified
    with base._readonly(path) as db:
        rows = db.execute("SELECT * FROM workbench_bindings WHERE acknowledged=0 LIMIT 257").fetchall()
        check(len(rows) <= 256, "binding_inventory_bound")
        for row in rows:
            check(runtime_connection is not None, "binding_original_runtime_required")
            admission = getattr(bridge, "_process_admission", None)
            check(admission is not None, "binding_native_cold_start_required")
            admission.require_ready(host)
            check((row["person_id"], row["workspace_id"]) == (host.scope.person_id, host.scope.workspace_id),
                  "binding_scope_changed")
            binding = json.loads(row["binding_json"], object_pairs_hook=base._unique_object)
            run_id = binding["request"]["owner_run_id"]
            # This reader authenticates the original root, native scope, Run and
            # cancelled AgentTask audit. The binding table alone is not evidence.
            record = read_cold_start_runtime_record(root, host, runtime_connection, run_id)
            check(record is not None and record["verified"] is True and record["run_id"] == run_id
                  and record["workspace_id"] == host.scope.workspace_id and record["unknown_effects"] is True
                  and record["reason_code"] == ABANDONED_REASON
                  and {item["task_id"]: item["status"] for item in record["agent_tasks"]}.get(row["local_task_id"]) == "cancelled",
                  "binding_cold_start_audit_incomplete")
            audit = db.execute("SELECT * FROM workbench_abandoned_bindings WHERE person_id=? AND workspace_id=? AND local_task_id=?",
                (host.scope.person_id, host.scope.workspace_id, row["local_task_id"])).fetchone()
            # Harness cleanup can cancel the original wait before the binding
            # writer observes it; the verified runtime audit still proves waiting.
            check(audit is not None and audit["owner_run_id"] == run_id
                  and audit["original_task_status"] in {"waiting", "cancelled"}
                  and audit["reason_code"] == ABANDONED_REASON and audit["unknown_effects"] == 1,
                  "binding_abandonment_conflict")
            config = RuntimeStateConfigStore().load()
            codec = PayloadCodec(config.compression_threshold_bytes, corrupted_code=HUB_STATE_DATABASE_FAILED,
                corrupted_message="Stored Beichen runtime state is corrupted.")
            readonly = _ReadonlyRunDatabase(runtime_connection)
            original = SQLiteRunRepository(readonly, codec).get(run_id)
            _record_scope(host, original)
            task = SQLiteAgentTaskRepository(readonly).get(row["local_task_id"])
            check(binding.get("local_task_id") == row["local_task_id"]
                  and binding.get("session_id") == original.root_event.session.session_id
                  and binding.get("owner_event_sha256") == canonical_json_hash(original.root_event.model_dump(mode="json"))
                  and task is not None and str(task.owner_run_id) == run_id and task.task_kind == "workbench_task"
                  and task.status.value == "cancelled" and task.failure_summary == ABANDONED_REASON
                  and task.feedback_accepted_at is None and task.feedback_event_id is None
                  and (task.logical_work_thread_ref.model_dump(mode="json") if task.logical_work_thread_ref else None)
                      == binding["request"].get("logical_work_thread_ref"), "binding_original_owner_or_task_changed")
            # The narrowly approved historical case is an unknown submission,
            # not a report, an ACK or permission to replay the stored request.
            check(row["request_json"] is not None and row["submission_json"] is None
                  and row["execution_ref"] is None and row["report_json"] is None, "binding_unknown_submission_changed")
            request = StandardTaskSubmitRequest.model_validate_json(row["request_json"])
            check(request.caller_idempotency_key == binding["caller_idempotency_key"]
                  and request.external_task_ref == binding["external_task_ref"]
                  and request.task_port_ref == MobileWorkbench.PORTS[MobileWorkbench.BEICHEN]
                  and request.goal == binding["request"]["task_summary"], "binding_original_request_changed")
            verified.add((row["person_id"], row["workspace_id"], row["local_task_id"]))
            admission.require_ready(host)
        check(len(rows) - len(verified) == 0, "existing_feedback_not_acked")
    return {"unacked_bindings": 0, "abandoned_bindings_not_acked": len(verified),
        "abandoned_binding_effects_still_unknown": bool(verified)}, verified


def _preflight(bridge, expected_root, token, workbench_case="full"):
    check(not state and re.fullmatch(r"[a-f0-9-]{36}", token), "preflight_order")
    check(workbench_case in WORKBENCH_CASES, "workbench_case_invalid")
    check(bridge._identity_root == Path(expected_root).resolve() and bridge._owner is None, "registered_owner_not_idle")
    identity = bridge._require_identity()
    identity_state = identity.status()
    host = bridge._formal_host
    check(identity_state.get("authenticated") is True and not identity_state.get("backup_confirmation_required")
          and host is not None and host.app is None, "registered_identity_not_ready")
    host.governance.authorize(host.scope, action="workbench.call")
    root = host.database.path.parent
    runtime_db = root / "runtime_state" / "beichen_hub" / "runtime_state.sqlite3"
    old_runs = set()
    if runtime_db.exists():
        with base._readonly(runtime_db) as db:
            base._runtime_preflight_inventory(bridge, host, root, db)
            bindings, verified_bindings = _binding_preflight_inventory(bridge, host, root, db)
            old_runs = {row[0] for row in db.execute("SELECT run_id FROM runs")}
    else:
        bindings, verified_bindings = _binding_preflight_inventory(bridge, host, root, None)
    lifecycle = root / "workbench" / "mobile_runtime.sqlite3"
    enabled = False
    if lifecycle.exists():
        with base._readonly(lifecycle) as db:
            row = db.execute("SELECT * FROM mobile_workbench_lifecycle WHERE singleton=1").fetchone()
            check(row is not None and row["person_id"] == host.scope.person_id and row["workspace_id"] == host.scope.workspace_id
                  and row["cleanup_unknown"] == 0, "existing_workbench_cleanup_unknown")
            enabled = bool(row["enabled"])
    owner = bridge._workbench_owner
    check(owner is None or owner._runtime is None and not owner.snapshot()["cancellation_pending"]
          and not owner.snapshot()["cleanup_unknown"], "existing_workbench_runtime_active")
    history = _history(host)
    catalogs = {owner: _catalog_file(root, host.scope, owner) for owner in OWNER_PATH}
    ui = Path(identity_state["identity_directory"]) / "ui" / "conversations.sqlite3"
    sessions, digest = base._ui_digest(ui)
    state.update(binding=base._binding(identity_state), core=host.governance.status()["beichen_core_enabled"],
        root=root, runtime_db=runtime_db, ui=ui, old_runs=old_runs, old_sessions=sessions,
        old_digest=digest, sessions=set(), runs=set(), token=token, guard=None,
        previous_logging=logging.root.manager.disable, catalogs=catalogs, history=history,
        initial_enabled=enabled, configured=set(), expected_catalogs={}, expected_snapshots={},
        catalog_instances={}, plans={}, owner_credentials={}, task_refs=set(), inspiration=None,
        workbench_case=workbench_case, verified_abandoned_bindings=verified_bindings)
    return {"authenticated": True, "formal_ready": True, "independent_channel_owners": list(OWNER_PATH),
        "old_workbench_reports_accepted": len(history), "existing_business_idle": True,
        "initial_workbench_enabled": enabled, "legacy_rejection_guards_unchanged": True,
        "workbench_case": workbench_case, **bindings}


def _input(raw, workbench_case="full"):
    value = json.loads(raw, object_pairs_hook=base._unique_object)
    check(isinstance(value, dict) and set(value) == {"schema_version", "selection", "owners", "workbench_case"}
          and value["schema_version"] == "1.0" and value["selection"] == "android_simplification"
          and set(value["owners"]) == set(OWNER_PATH), "explicit_two_owner_input_required")
    check(workbench_case in WORKBENCH_CASES and value["workbench_case"] == workbench_case, "workbench_case_input_mismatch")
    owners = {}
    for owner in OWNER_PATH:
        draft, model, key = base._formal_input(json.dumps(value["owners"][owner]))
        owners[owner] = {"channel": draft.model_dump(mode="json"), "model_id": model, "key": key}
    check(hmac.compare_digest(owners["beichen"]["key"], owners["workbench"]["key"]), "approved_source_credentials_differ")
    return owners


def _install_admission_guard(bridge, scope):
    from mobile_workbench import MobileWorkbench
    original = MobileWorkbench._call
    check(not getattr(original, "android_simplification_guard", False), "admission_guard_already_installed")
    state["admissions"] = {}

    def bounded(runtime, caller, payload):
        if isinstance(payload, dict) and payload.get("operation") == "llm.task.submit":
            guard = state["guard"]
            with guard._reservation:
                check(base._scope(bridge).scope == scope == runtime.scope, "task_admission_scope_changed")
                full = state.get("workbench_case", "full") == "full"
                allowed = {runtime.COMPONENT, runtime.BEICHEN} if full else {runtime.BEICHEN}
                if (guard.no_live or guard._clock() >= guard.deadline or caller not in allowed
                        or caller in state["admissions"]
                        or full and caller == runtime.BEICHEN and not (state.get("inspiration") or {}).get("completed")):
                    guard.no_live = True
                    guard.reject()
                # The public call_component/call_beichen authorization already
                # ran. Reserve before original admission; never retry uncertainty.
                state["admissions"][caller] = payload.get("caller_idempotency_key")
        return original(runtime, caller, payload)

    bounded.android_simplification_guard = True
    MobileWorkbench._call = bounded


def _selected(snapshot, owner):
    expected = state["owners"][owner]
    check(snapshot["owner"] == owner and snapshot["model_permissions"]["nonlocal_allowed"] is True
          and snapshot["automatic_fallback"] is False and snapshot["vault_cleanup_pending"] == 0,
          "approved_owner_route_not_available")
    binding = snapshot["bindings"][owner].get(ROLE[owner])
    check(isinstance(binding, dict) and set(binding) == {"channel_id", "model_id"}, "approved_owner_binding_not_present")
    rows = [item for item in snapshot["channels"] if item["channel"]["channel_id"] == binding["channel_id"]]
    check(len(rows) == 1, "selected_channel_not_unique")
    row, approved = rows[0], expected["channel"]
    definition = row["channel"]
    check(all(definition.get(key) == approved.get(key) for key in
          ("provider_id", "adapter", "channel_role", "base_url", "auth_kind", "enabled")),
          "selected_endpoint_or_provider_not_approved")
    models = [model for model in definition["models"] if model["model_id"] == binding["model_id"]]
    approved_models = [model for model in approved["models"] if model["model_id"] == expected["model_id"]]
    check(len(models) == len(approved_models) == 1
          and models[0]["provider_model"] == approved_models[0]["provider_model"]
          and "chat" in models[0]["operations"] and "tool_calling" in models[0]["capabilities"],
          "selected_model_not_approved")
    check(isinstance(row["credential"], dict) and type(row["credential"]["generation"]) is int
          and row["credential"]["generation"] > 0, "selected_credential_generation_invalid")
    return row, binding


def _plan(bridge, owner):
    check(owner in OWNER_PATH and state.get("guard") is not None and bridge._owner is None, "catalog_plan_order")
    check(owner not in state["plans"] and state["guard"].count == 0, "catalog_plan_not_repeatable")
    host = base._scope(bridge)
    current = _catalog_file(state["root"], host.scope, owner)
    previous = state["catalogs"][owner]
    if previous is None:
        check(current is None or not current["channels"] and not current["bindings"] and current["state"]["revision"] == 1,
              "catalog_changed_before_configuration")
    else:
        check(current == previous, "catalog_changed_before_configuration")
    catalog = bridge._ensure_channel_catalog(owner)
    snapshot = catalog.snapshot()
    check(snapshot["owner"] == owner, "catalog_owner_mismatch")
    initialized_metadata = _catalog_file(state["root"], host.scope, owner)
    if current is not None:
        check(initialized_metadata == current, "original_catalog_initialization_changed")
    state["catalog_instances"][owner] = catalog
    if not snapshot["channels"]:
        check(not any(value is not None for value in snapshot["bindings"][owner].values()), "empty_catalog_has_bindings")
        action, generation = "create_session_only", 0
    else:
        row, _ = _selected(snapshot, owner)
        credential = row["credential"]
        generation = credential["generation"]
        if credential["remembered"]:
            check(credential["storage"] == "android_keystore" and credential["credential_present"] is True
                  and credential["restore_error"] is None and row["available"] is True,
                  "original_keystore_credential_unavailable")
            action = "reuse_original_keystore"
        else:
            check(credential["storage"] == "session" and credential["restore_error"] is None,
                  "original_session_metadata_invalid")
            action = "reuse_original_session" if credential["credential_present"] else "load_session_only"
            check(row["available"] is True if credential["credential_present"] else
                  row["unavailable_reason"] == "credential_required", "original_session_route_invalid")
    plan = {"catalog_empty": not snapshot["channels"], "action": action,
        "catalog_revision": snapshot["catalog_revision"], "expected_generation": generation}
    state["plans"][owner] = {**plan, "snapshot": snapshot, "metadata": initialized_metadata}
    return plan


def _configured(bridge, owner):
    check(owner in OWNER_PATH and state["guard"].count == 0, "catalog_configuration_started_model")
    plan = state["plans"][owner]
    catalog = state["catalog_instances"][owner]
    snapshot = catalog.snapshot()
    row, binding = _selected(snapshot, owner)
    credential = row["credential"]
    check(credential["credential_present"] is True and row["available"] is True, "configured_owner_not_available")
    metadata = _catalog_file(state["root"], base._scope(bridge).scope, owner)
    if not plan["catalog_empty"]:
        check(metadata == plan["metadata"], "original_catalog_metadata_changed")
        expected_snapshot = json.loads(json.dumps(plan["snapshot"]))
        if plan["action"] == "load_session_only":
            selected = next(item for item in expected_snapshot["channels"] if item["channel"]["channel_id"] == binding["channel_id"])
            selected["credential"]["credential_present"] = True
            selected.update(available=True, unavailable_reason=None)
        check(snapshot == expected_snapshot, "original_owner_snapshot_changed")
    else:
        expected = state["owners"][owner]
        check(len(snapshot["channels"]) == 1 and row["channel"] == expected["channel"]
              and binding == {"channel_id": expected["channel"]["channel_id"], "model_id": expected["model_id"]},
              "new_owner_definition_or_binding_mismatch")
    mode = "original_keystore_reused" if plan["action"] == "reuse_original_keystore" else "session_only"
    check(credential["storage"] == ("android_keystore" if mode == "original_keystore_reused" else "session")
          and credential["remembered"] is (mode == "original_keystore_reused"), "owner_credential_storage_changed")
    state["configured"].add(owner)
    state["expected_catalogs"][owner] = metadata
    state["expected_snapshots"][owner] = snapshot
    proof = {"owner": owner, "credential_mode": mode, "credential_action": plan["action"],
        "catalog_created": plan["catalog_empty"], "catalog_revision": snapshot["catalog_revision"],
        "channel_id": binding["channel_id"], "model_id": binding["model_id"],
        "credential_generation": credential["generation"], "credential_storage": credential["storage"],
        "credential_remembered": credential["remembered"], "credential_loaded_from_input": plan["action"] in {"create_session_only", "load_session_only"},
        "original_catalog_exactly_preserved": True if not plan["catalog_empty"] else None,
        "original_default_roles_preserved": True if not plan["catalog_empty"] else None,
        "configured_metadata_pinned": True, "independent_catalog": True}
    state["owner_credentials"][owner] = proof
    return proof


def _verify_catalog_pins(bridge):
    host = base._scope(bridge)
    check(state["configured"] == set(OWNER_PATH), "catalogs_not_pinned_before_send")
    for owner, attribute in (("beichen", "_channel_catalog"), ("workbench", "_workbench_catalog")):
        catalog = state["catalog_instances"][owner]
        check(getattr(bridge, attribute) is catalog, "original_catalog_instance_changed")
        snapshot = catalog.snapshot()
        check(snapshot == state["expected_snapshots"][owner]
              and _catalog_file(state["root"], host.scope, owner) == state["expected_catalogs"][owner],
              "pinned_catalog_metadata_changed")
        frozen = catalog.credentials._runtime_binding
        if frozen is not None:
            _, projection, active = frozen
            row, selected = _selected(snapshot, owner)
            check(projection.owner == owner and projection.credentials is catalog.credentials
                  and projection.catalog_revision == snapshot["catalog_revision"]
                  and projection.bindings[owner] == snapshot["bindings"][owner]
                  and projection.credential_bindings.get(selected["channel_id"]) ==
                      (row["credential"]["credential_ref"], row["credential"]["generation"])
                  and active() is True, "original_runtime_projection_changed")
    return True


def _workbench(bridge):
    owner = bridge._require_workbench_owner()
    runtime = owner.require_runtime()
    check(owner.catalog is bridge._workbench_catalog and owner.catalog.owner == "workbench"
          and runtime.credentials is owner.catalog.credentials and runtime.host.phase == "running", "independent_workbench_binding_invalid")
    frozen = owner.catalog.credentials._runtime_binding
    check(frozen is not None and frozen[0] is owner, "original_workbench_projection_not_bound")
    projection = frozen[1]
    check(runtime.model_ref == projection.workbench_model_ref and projection.credentials is owner.catalog.credentials
          and projection.catalog_revision == state["expected_snapshots"]["workbench"]["catalog_revision"],
          "workbench_projection_not_current")
    check(bridge._channel_catalog is not owner.catalog and bridge._channel_catalog.credentials is not owner.catalog.credentials,
          "channel_owners_not_independent")
    check(owner.snapshot()["cleanup_unknown"] is False and owner.snapshot()["automatic_fallback"] is False,
          "workbench_not_safely_running")
    return owner, runtime, runtime.host._kernel


def _terminal(runtime, kernel, ref, port):
    from core.yichen_llm_workbench.v2.contracts import canonical_sha256
    from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskTerminalReportAckRequest
    from core.yichen_llm_workbench.v2.terminal_reports import TerminalReport
    matches = [session for session in kernel.coordinator.sessions() if kernel.task_port_service.execution_ref(session) == ref]
    check(len(matches) == 1, "test_task_not_unique")
    session = matches[0]
    check(ref not in state["history"] and session.spec.request.task_port_ref == port
          and session.spec.parent_execution_id is None, "test_task_binding_mismatch")
    with session.changed:
        snapshot = session.owner.snapshot()
        check(snapshot.unknown_attempt_count == 0, "physical_task_outcome_unknown")
        if session.lifecycle.value != "terminal" or not session.done.is_set() or snapshot.status.value != "retired":
            return None
        check(session.terminal_disposition.value == "completed" and not session.errors and session.release_error is None
              and snapshot.open_attempt_count == snapshot.pending_child_count == 0 and not session.children,
              "test_workbench_task_not_completed")
        report = session.report
        if report is None or report.report_ref not in session.acknowledgements:
            return None
        check(type(report) is TerminalReport, "original_typed_report_missing")
        report = TerminalReport.model_validate_json(report.model_dump_json())
        ack, timestamp = session.acknowledgements[report.report_ref]
        check(type(ack) is StandardTaskTerminalReportAckRequest and ack.report_ref == report.report_ref
              and ack.disposition.value == "accepted" and timestamp >= report.finalized_at_unix_ms
              and len(session.acknowledgements) == 1 and report.execution_ref == ref and report.task_port_ref == port
              and report.terminal_disposition.value == "completed" and report.error_count == 0
              and all(getattr(report, key) is True for key in ("acceptance_coverage_verified", "required_evidence_committed", "structured_self_review_committed"))
              and report.final_record_sha256 == session.terminal_business_sha256
              and report.report_ref == "terminal-report:" + canonical_sha256([ref, session.terminal_business_sha256]),
              "exact_original_ack_invalid")
        state["task_refs"].add(ref)
        check(len(state["task_refs"]) <= 2, "more_than_two_new_tasks")
        return session, report


def _original_submission(runtime, kernel, session, report, caller):
    from core.yichen_llm_workbench.v2.contracts import canonical_sha256
    from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskSubmitRequest
    # Retired sessions retain identity only. The original journal is passive
    # evidence; reading it neither restores execution inputs nor admits work.
    with session.changed:
        spec = session.spec
        check(spec.root_execution_id == spec.execution_id and spec.parent_execution_id is None
              and kernel.coordinator.registry.get(spec.execution_id) is session.owner,
              "original_task_owner_mismatch")
        admitted, terminal, acknowledgements, model_count = [], [], [], 0
        offset, size, count = 0, 0, 0
        for _page in range(17):
            page = kernel.coordinator.journal.read(spec.root_execution_id, offset=offset, limit=128,
                scan_limit=128, scan_byte_limit=_MAX_JOURNAL_BYTES)
            check(not page.diagnostics, "journal_diagnostic")
            for event in page.events:
                location = event.location
                check(location.execution_id == spec.execution_id and location.root_execution_id == spec.root_execution_id
                      and location.parent_execution_id is None, "journal_task_binding_mismatch")
                count += 1
                size += location.length
                check(count <= _MAX_JOURNAL_EVENTS and size <= _MAX_JOURNAL_BYTES, "journal_inventory_bound")
                if location.kind == "task_admitted":
                    admitted.append(event.payload)
                elif location.kind == "task_terminal":
                    terminal.append(event.payload)
                elif location.kind == "terminal_report_ack":
                    acknowledgements.append(event.payload)
                elif location.kind == "model_request":
                    model_count += 1
            if page.next_offset is None:
                break
            check(type(page.next_offset) is int and page.next_offset > offset, "journal_cursor_invalid")
            offset = page.next_offset
        else:
            check(False, "journal_page_bound")
        check(len(admitted) == len(terminal) == len(acknowledgements) == 1 and model_count >= 1,
              "original_journal_lifecycle_incomplete")
        request = StandardTaskSubmitRequest.model_validate_json(json.dumps(admitted[0]["request"], allow_nan=False))
        origin = runtime._origins[caller]
        check(spec.caller.origin == origin and admitted[0]["origin"] == origin.model_dump(mode="json")
              and canonical_sha256(request) == session.submission_sha256
              and request.task_port_ref == spec.request.task_port_ref == runtime.PORTS[caller]
              and request.external_task_ref == spec.request.external_task_ref and request.goal == spec.request.goal
              and request.caller_idempotency_key == state["admissions"][caller], "original_admission_source_mismatch")
        final, acknowledgement = terminal[0], acknowledgements[0]
        check(canonical_sha256(final) == report.final_record_sha256 == session.terminal_business_sha256
              and final["disposition"] == "completed" and final["summary"] == report.result_summary
              and final["open_responsibilities"] == 0 and all(final[key] is True for key in
                  ("acceptance_coverage_verified", "required_evidence_committed", "structured_self_review_committed")),
              "original_terminal_source_mismatch")
        ack, timestamp = session.acknowledgements[report.report_ref]
        check(acknowledgement["report_ref"] == report.report_ref and acknowledgement["disposition"] == "accepted"
              and acknowledgement["request_sha256"] == canonical_sha256(ack)
              and acknowledgement["acknowledged_at_unix_ms"] == timestamp, "original_ack_source_mismatch")
        return request


def _inspiration(bridge, raw):
    check(state.get("workbench_case", "full") == "full", "inspiration_not_selected")
    snapshot = json.loads(raw)
    controller = snapshot.get("session")
    if not isinstance(controller, dict) or controller.get("phase") != "completed":
        return {"completed": False}
    template = controller["template"]
    check(controller["target_rounds"] == 1 and len(controller["rounds"]) == 1
          and len(template["row_axis"]["entries"]) == len(template["fields"]) == 1,
          "minimal_inspiration_shape_changed")
    round_ = controller["rounds"][0]
    check(round_["status"] == "accepted" and len(round_["attempts"]) == len(round_["rows"]) == 1
          and not round_["attempt_history"] and not round_["rejected_rows"], "inspiration_retried_or_not_adopted")
    attempt, row = round_["attempts"][0], round_["rows"][0]
    check(attempt["status"] == "succeeded" and attempt["kind"] == "generation"
          and row["status"] == "valid" and row["candidate_revision"] == 1, "controller_result_not_valid")
    owner, runtime, kernel = _workbench(bridge)
    final = _terminal(runtime, kernel, attempt["execution_ref"], runtime.PORTS[runtime.COMPONENT])
    if final is None:
        return {"completed": False}
    session, report = final
    submitted = _original_submission(runtime, kernel, session, report, runtime.COMPONENT)
    check(submitted.external_task_ref == attempt["external_task_ref"] and submitted.business_input["row_count"] == 1
          and submitted.business_input["field_count"] == 1 and not submitted.task_files and not submitted.asset_bindings,
          "controller_submission_not_minimal")
    result = json.loads(report.result_summary)
    field = template["fields"][0]["field_id"]
    check(result["generation_session_id"] == controller["generation_session_id"] and result["round_id"] == round_["round_id"]
          and len(result["rows"]) == 1 and result["rows"][0]["row_entry_id"] == row["row_entry_id"]
          and result["rows"][0]["values"] == row["values"] and set(row["values"]) == {field}
          and row["values"][field].strip() == "通过", "original_controller_values_do_not_match_report")
    component = bridge._component_workbench
    check(attempt["execution_ref"] not in component.pending and report.report_ref not in component.reports,
          "controller_exact_ack_not_settled")
    state["inspiration"] = {"completed": True, "execution_ref": report.execution_ref, "report_ref": report.report_ref,
        "controller_parsed_and_adopted": True, "original_exact_ack": True, "row_count": 1, "field_count": 1}
    return state["inspiration"]


def _delegation(bridge, session_id, run_id):
    from mobile_conversation_routes import INTENT_METADATA
    owner = bridge._require_owner()
    binding = base._delegation_binding(owner, run_id)
    if binding is None or "callback_id" not in binding:
        return {"completed": False}
    check(session_id in state["sessions"] and run_id in state["runs"], "delegation_run_not_registered")
    with base._readonly(state["runtime_db"]) as db:
        calls = db.execute("SELECT tool_call_id FROM tool_executions WHERE run_id=? AND result_payload IS NOT NULL", (run_id,)).fetchall()
    actual = [owner.app.runtime_state.tool_executions.lookup_by_identity(run_id, row[0]) for row in calls]
    submissions = [item for item in actual if item is not None and item.llm_name == "android_workbench_task_submit" and item.status.value == "succeeded"]
    check(len(submissions) == 1, "new_registered_tool_not_executed_exactly_once")
    wb, runtime, kernel = _workbench(bridge)
    final = _terminal(runtime, kernel, binding["execution_ref"], runtime.PORTS[runtime.BEICHEN])
    if final is None:
        return {"completed": False}
    task, report = final
    submitted = _original_submission(runtime, kernel, task, report, runtime.BEICHEN)
    envelope = json.loads(binding["binding_json"])["request"]
    check(envelope["call_id"] == str(submissions[0].tool_call_id) and envelope["owner_run_id"] == run_id
          and report.result_summary.strip() == "通过" and submitted.goal in {"只返回两个汉字：通过。", "只返回两个汉字：通过"}
          and not submitted.task_files and not submitted.asset_bindings,
          "registered_tool_task_result_or_binding_mismatch")
    callback = base._run(bridge, session_id, binding["callback_id"])
    check(callback["run_status"] not in {"failed", "cancelled", "timed_out"}, "feedback_callback_failed")
    deliveries = [item for item in owner.app.runtime.inspect_run_responses(binding["callback_id"])
        if item.response is not None and INTENT_METADATA in item.response.metadata]
    ids = [str(item.response_id) for item in deliveries]
    previews, receipts = base._ui_final_snapshot(session_id, ids)
    verified = bool(deliveries)
    for item in deliveries:
        intent = owner.native_outbound.validate_delivery(str(item.response_id))
        verified = verified and intent.origin_run_id == binding["callback_id"] and item.status.value == "delivered" \
            and intent.status.value == "acked" and intent.text in previews and receipts[str(item.response_id)] == session_id \
            and report.result_summary in intent.text and len(intent.segments) == 1 \
            and intent.segments[0].platform_receipt_id == str(item.response_id)
    if callback["run_status"] != "completed" or not verified or "beichen_outbound_send_text" not in callback["successful_tools"]:
        return {"completed": False}
    proof = {"completed": True, "owner_run_id": run_id, "callback_run_id": binding["callback_id"],
        "local_task_id": binding["local_task_id"], "execution_ref": report.execution_ref, "report_ref": report.report_ref,
        "new_registered_submit_tool_executed": True, "agent_task_bound": True, "original_feedback_accepted": True,
        "original_exact_ack": True, "original_conversation_ui_and_outbound_ack": True}
    state["delegation"] = proof
    return proof


def _dispatch(bridge, operation, first, second):
    host = base._scope(bridge)
    if operation == "guard":
        check(state["guard"] is None and bridge._owner is None, "guard_order")
        owners = _input(first, state["workbench_case"])
        logging.disable(logging.CRITICAL)
        guard = AndroidSimplificationGuard(owners["beichen"]["key"], marker=Path(second) / "transport-state.json",
            before_send=lambda: _verify_catalog_pins(bridge))
        guard.install()
        state.update(guard=guard, owners=owners, marker="SIMPLIFY-" + state["token"][:8])
        _install_admission_guard(bridge, host.scope)
        return {"memory_marker": state["marker"], **guard.snapshot()}
    if operation == "catalog_plan":
        return _plan(bridge, first)
    if operation == "catalog_session_load":
        from pydantic import SecretStr
        check(first in state["plans"], "session_load_requires_plan")
        plan = state["plans"][first]
        check(plan["action"] == "load_session_only" and not plan.get("load_attempted")
              and state["guard"].count == 0, "session_load_requires_absent_session_credential")
        catalog = state["catalog_instances"][first]
        check(catalog.snapshot() == plan["snapshot"]
              and _catalog_file(state["root"], host.scope, first) == plan["metadata"], "catalog_changed_before_session_load")
        expected = state["owners"][first]
        binding = plan["snapshot"]["bindings"][first][ROLE[first]]
        plan["load_attempted"] = True
        catalog.load_session_credential(binding["channel_id"], SecretStr(expected["key"]),
            expected_revision=plan["catalog_revision"], expected_generation=plan["expected_generation"])
        return {"loaded": True, "owner": first}
    if operation == "catalog_configured":
        return _configured(bridge, first)
    if operation == "catalog_ready":
        check(state["configured"] == set(OWNER_PATH) and bridge._owner is None and host.app is None
              and state["guard"].count == 0, "independent_catalogs_not_ready")
        _verify_catalog_pins(bridge)
        return {"runtime_prewarmed": False, "two_independent_owners_ready": True,
            "owner_credentials": state["owner_credentials"]}
    if operation == "connected":
        owner = bridge._require_owner()
        check(owner.formal_host is host and owner.channel_catalog is bridge._channel_catalog
              and owner.channel_catalog.owner == "beichen" and owner._uses_environment_key is False
              and owner.channel_projection.credentials is owner.channel_catalog.credentials,
              "beichen_owner_changed")
        _verify_catalog_pins(bridge)
        _workbench(bridge)
        return {"formal_catalog_projection": True, "credential_owner": "beichen", "beichen_channel_queue": True,
            "environment_credential_path_used": False, "workbench_credential_owner": "workbench",
            "independent_owner_credentials_verified": True}
    if operation in {"register_session", "runs", "run"}:
        return base._dispatch(bridge, operation, first, second)
    if operation == "inspiration_observe":
        return _inspiration(bridge, first)
    if operation == "delegation":
        return _delegation(bridge, first, second)
    if operation == "integrity":
        check(base._ui_digest(state["ui"], state["old_sessions"])[1] == state["old_digest"], "existing_conversation_changed")
        _verify_catalog_pins(bridge)
        return {"existing_conversations_unchanged": True, "independent_catalog_definitions_preserved": True}
    check(False, "operation_not_allowed")


def _probe_failure(error, diagnostics):
    failure = base._probe_failure(error, diagnostics)
    metadata = failure["failure_diagnostics"]
    metadata["operation"] = (diagnostics["operation"] if diagnostics["operation"] in _DIAGNOSTIC_OPERATIONS
                             else "unknown_diagnostic_operation")
    code = base._diagnostic_machine_code(metadata.get("error_code"))
    if code is None or code == "native_diagnostic_failed":
        code = "android_simplification.probe_failed"
    failure["error_code"] = metadata["error_code"] = code
    trace, sites = error.__traceback__, []
    while trace is not None:
        frame = trace.tb_frame.f_code
        basename = frame.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
        if (basename == "registered_android_simplification_probe.py"
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", frame.co_name)
                and 0 < trace.tb_lineno <= 2_147_483_647):
            sites.append({"source_basename": basename, "function_name": frame.co_name, "line": trace.tb_lineno})
        trace = trace.tb_next
    if sites:
        metadata["error_sites"] = sites[-6:]
    return failure


def probe_json(operation, first="", second="", workbench_case="full"):
    diagnostics = {"operation": operation if isinstance(operation, str) and operation in _DIAGNOSTIC_OPERATIONS
                   else "unknown_diagnostic_operation", "diagnostic_stage": "identity_scope"}
    try:
        import android_bridge as bridge
        if operation == "preflight":
            diagnostics["diagnostic_stage"] = "preflight"
            with bridge._lock, bridge._require_identity().authenticated_operation():
                result = _preflight(bridge, first, second, workbench_case)
        else:
            check(workbench_case in WORKBENCH_CASES and state.get("workbench_case", "full") == workbench_case,
                  "workbench_case_changed")
            base._scope(bridge)
            diagnostics["diagnostic_stage"] = "dispatch_scope"
            result = _dispatch(bridge, operation, first, second)
            base._scope(bridge)
        return json.dumps({"ok": True, **result}, ensure_ascii=True)
    except BaseException as error:
        guard = state.get("guard")
        if guard is not None:
            guard.no_live = True
        return json.dumps(_probe_failure(error, diagnostics), ensure_ascii=True, allow_nan=False)


def _selected_case_proof():
    mode = state["workbench_case"]
    check(mode in WORKBENCH_CASES, "workbench_case_invalid")
    selected = ("inspiration", "delegation") if mode == "full" else ("delegation",)
    expected = {"inspiration", "beichen"} if mode == "full" else {"beichen"}
    check(set(state["admissions"]) == expected and len(state["task_refs"]) == len(selected)
          and (mode == "full" or state.get("inspiration") is None), "selected_chains_incomplete")
    proof = {name: state.get(name) for name in selected}
    check(all(isinstance(item, dict) and item.get("completed") is True for item in proof.values())
          and {item.get("execution_ref") for item in proof.values()} == state["task_refs"], "selected_chains_incomplete")
    return proof


def finish_json():
    guard = state.get("guard")
    try:
        import android_bridge as bridge
        check(guard is not None and guard.blocked == 0 and 1 <= guard.count <= MAX_REQUESTS
              and guard.bearer_verified_requests == guard.catalog_verified_requests == guard.count, "selected_chains_incomplete")
        proof = _selected_case_proof()
        host = base._scope(bridge)
        _dispatch(bridge, "integrity", "", "")
        owner, runtime, kernel = _workbench(bridge)
        check({kernel.task_port_service.execution_ref(session) for session in kernel.coordinator.sessions()}
              - set(state["history"]) == state["task_refs"], "unexpected_new_workbench_task")
        for queue in (owner.queue, bridge._require_owner().call_queue):
            with queue._condition:
                check(not queue._channels, "physical_model_call_not_quiescent")
        with base._readonly(state["runtime_db"]) as db:
            inventory = base._runtime_preflight_inventory(bridge, host, state["root"], db)
        from business_chains_probe import _assert_no_plaintext_credential
        check(_assert_no_plaintext_credential(bridge._identity_root, guard.key, max_scan_bytes=1024 * 1024 * 1024), "plaintext_credential_persisted")
        guard.no_live = True
        if not state["initial_enabled"]:
            preference = owner.snapshot()
            owner.set_enabled(enabled=False, expected_revision=preference["revision"])
            until = time.monotonic() + 30
            while owner.snapshot()["phase"] != "off" and time.monotonic() < until:
                time.sleep(.2)
            check(owner.snapshot()["phase"] == "off" and not owner.snapshot()["cleanup_unknown"], "workbench_preference_restore_incomplete")
        return json.dumps({**guard.snapshot(), "cleanup_confirmed": True,
            "cleanup_scope": ("two_tasks_acked_original_data_retained_transport_frozen" if state["workbench_case"] == "full"
                else "one_task_acked_original_data_retained_transport_frozen"),
            "plaintext_credential_not_persisted_in_installation": True, "credential_storage": "owner_specific",
            "credential_remembered": any(item["credential_remembered"] for item in state["owner_credentials"].values()),
            "owner_credentials": state["owner_credentials"], "new_persistent_credentials_written": False,
            "original_saved_credentials_preserved": True, "existing_conversations_unchanged": True,
            "core_eligibility_unchanged": True, "runtime_connection_retained": True,
            "workbench_enabled_preference_restored": owner.snapshot()["enabled"] == state["initial_enabled"],
            "new_workbench_admissions": len(state["admissions"]),
            "new_workbench_task_refs": sorted(state["task_refs"]), "workbench_case": state["workbench_case"],
            "transport_guard_retained": True, "final_runtime_inventory": inventory,
            "android_simplification_proof": proof})
    except BaseException:
        return freeze_json()


def freeze_json():
    guard = state.get("guard")
    if guard is not None:
        guard.no_live = True
    return json.dumps({**(guard.snapshot() if guard is not None else {"request_count": 0}),
        "transport_fail_closed": True, "cleanup_confirmed": False, "restart_required": True,
        "unknown_effects_replayed": False, "test_data_retained": True})
