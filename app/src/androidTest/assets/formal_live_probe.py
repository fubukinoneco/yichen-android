"""Opt-in formal daily-event evidence on an existing synthetic installation.

No identity creation, model simulation, queue recovery, ordinary poll or ACK.
Only MobileFormalHost advances the original task's private delivery consumer.
"""
from __future__ import annotations

from datetime import datetime
import json
import logging
from pathlib import Path
import re
import sys
import threading
import time
import traceback
import uuid
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from business_chains_probe import BusinessGuard
from live_channel_smoke import BASE, MODEL
from component_live_probe import _readonly_sqlite, _storage_preflight

MAX_REQUESTS = 8
MAX_OUTPUT = 2048
MAX_ADVANCES = 480
DEADLINE_SECONDS = 480
_ACCOUNT = "business-test"
_PASSWORD = "Android business test password 2026!"
_MARKERS = ("TRAVEL-71Q", "WORK-92Z")
_FLAGS = {"test_workbench_only", "test_delegation_only", "test_user_conversations_only"}
_CODE = re.compile(r"[a-z][A-Za-z0-9_.:-]{1,160}\Z")


class FormalProbeError(RuntimeError):
    def __init__(self, code, *, preflight=None):
        self.code = code
        self.preflight = preflight
        super().__init__(code)


def _check(condition, code):
    if not condition:
        raise FormalProbeError(code)


def _json_file(path):
    _check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 128 * 1024,
           "formal_probe.invalid_retained_evidence")
    return json.loads(path.read_text(encoding="utf-8"))


def _attest_root(data_dir):
    from workbench_filesystem import install_posix_directory_handles
    install_posix_directory_handles()
    root = Path(data_dir)
    _check(root.is_absolute() and root.is_dir() and root.parent.name == "instrumentation-business"
           and re.fullmatch(r"[a-f0-9-]{36}", root.name), "formal_probe.not_synthetic_root")
    _check(not any(path.is_symlink() for path in (root, *root.parents)), "formal_probe.unsafe_test_root")
    _check(str(uuid.UUID(root.name)) == root.name, "formal_probe.invalid_test_root_id")
    previous = _json_file(root / "report.json")
    _check(previous.get("selected_chains") == "conversations"
           and previous.get("cleanup_confirmed") is True
           and previous.get("synthetic_identity_retained") is True
           and type(previous.get("request_count")) is int and 1 <= previous["request_count"] <= 8,
           "formal_probe.unverified_retained_fixture")
    _check((root / "identity" / "Identities").is_dir(), "formal_probe.existing_identity_required")
    marker = root / "formal-transport-state.json"
    _check(not marker.is_symlink() and not marker.with_suffix(".tmp").exists()
           and not marker.with_suffix(".tmp").is_symlink(), "formal_probe.transport_checkpoint_uncertain")
    if marker.exists():
        prior = _json_file(marker)
        _check(type(prior.get("request_count")) is int and prior["request_count"] == 0,
               "formal_probe.previous_paid_attempt")
    return root


def _channel(config_json):
    _check(isinstance(config_json, str) and len(config_json.encode("utf-8")) <= 16 * 1024,
           "formal_probe.invalid_channel")
    config = json.loads(config_json)
    required = {"provider", "base_url", "model_id", "api_key", "allow_nonlocal"}
    _check(isinstance(config, dict) and required <= set(config) and not set(config) - required - _FLAGS,
           "formal_probe.invalid_channel_fields")
    _check(all(type(config[name]) is bool for name in _FLAGS & set(config)), "formal_probe.invalid_test_flags")
    _check(config["provider"] == "openai" and config["base_url"] == BASE and config["model_id"] == MODEL
           and config["allow_nonlocal"] is True and isinstance(config["api_key"], str)
           and 1 <= len(config["api_key"]) <= 4096 and config["api_key"].strip() == config["api_key"],
           "formal_probe.unauthorized_channel")
    return {name: config[name] for name in required}


class FormalGuard(BusinessGuard):
    def __init__(self, key, **kwargs):
        super().__init__(key, max_requests=MAX_REQUESTS, **kwargs)
        self.lock = threading.RLock()

    def prepare(self, request):
        # Freeze and reservation share a lock; inherited transport has zero retries.
        with self.lock:
            outbound = super().prepare(request)
            if len(outbound.content) > 128 * 1024:
                self.reject()
            return outbound

    def freeze(self):
        with self.lock:
            self.no_live = True


def _formal_preflight(host):
    result = dict(_storage_preflight(host))
    with _readonly_sqlite(host.database.path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        _check(("formal_runs" in tables) == ("xingshi_job_queue" in tables),
               "formal_probe.partial_formal_schema")
        result.update(formal_active_runs=0, formal_active_jobs=0, formal_corrupt_metadata=0)
        if "formal_runs" in tables:
            result["formal_active_runs"] = db.execute(
                "SELECT count(*) FROM formal_runs WHERE status NOT IN ('completed','completed_noop','failed','blocked','cancelled')").fetchone()[0]
            result["formal_active_jobs"] = db.execute(
                "SELECT count(*) FROM xingshi_job_queue WHERE state NOT IN ('succeeded','failed','cancelled')").fetchone()[0]
            result["formal_corrupt_metadata"] = db.execute("""SELECT count(*) FROM formal_runs
                WHERE json_extract(record_json,'$.run_id') IS NOT run_id
                OR json_extract(record_json,'$.job_id') IS NOT job_id
                OR json_extract(record_json,'$.workspace_id') IS NOT workspace_id
                OR json_extract(record_json,'$.task_kind') IS NOT task_kind
                OR json_extract(record_json,'$.period_key') IS NOT period_key
                OR json_extract(record_json,'$.status') IS NOT status
                OR json_extract(record_json,'$.generation') IS NOT generation
                OR json_extract(record_json,'$.revision') IS NOT revision""").fetchone()[0]
            result["formal_corrupt_metadata"] += db.execute("""SELECT count(*) FROM xingshi_job_queue
                WHERE json_extract(record_json,'$.job_id') IS NOT job_id
                OR json_extract(record_json,'$.workspace_id') IS NOT workspace_id
                OR json_extract(record_json,'$.state') IS NOT state
                OR json_extract(record_json,'$.revision') IS NOT revision""").fetchone()[0]
    result["quiescent"] = not any(result[name] for name in (
        "formal_active_runs", "formal_active_jobs", "formal_corrupt_metadata"))
    if not result["quiescent"]:
        raise FormalProbeError("formal_probe.existing_active_job", preflight=result)
    return result


def _source_fixture(host):
    with host.identity.authenticated_operation():
        host.governance.authorize(host.scope, action="xingshi.formal.manual_status")
        with _readonly_sqlite(host.database.path) as db:
            timezone_name = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                                       (host.scope.workspace_id,)).fetchone()[0]
            rows = db.execute("SELECT canonical_memory_id,experienced_at_unix_ms,revision FROM formal_memory_records WHERE workspace_id=? AND is_model_visible=1 ORDER BY experienced_at_unix_ms,canonical_memory_id LIMIT 33",
                              (host.scope.workspace_id,)).fetchall()
        _check(1 <= len(rows) <= 32, "formal_probe.source_fixture_bounds")
        records = {row[0]: host.memory.get_formal_memory(host.scope, row[0]) for row in rows}
        _check(all(records.values()), "formal_probe.source_fixture_not_visible")
        texts = {key: json.dumps(value, ensure_ascii=False) for key, value in records.items()}
        _check(all(any(marker in text for text in texts.values()) for marker in _MARKERS),
               "formal_probe.retained_facts_missing")
        zone = ZoneInfo(timezone_name)
        period = datetime.fromtimestamp(rows[-1][1] / 1000, zone).date().isoformat()
        selected = [row[0] for row in rows if datetime.fromtimestamp(row[1] / 1000, zone).date().isoformat() == period]
        _check(all(any(marker in texts[key] for key in selected) for marker in _MARKERS),
               "formal_probe.fixture_spans_periods")
        _check_period_unused(host, period)
        return period, records


def _check_period_unused(host, period):
    with host.identity.authenticated_operation():
        host.governance.authorize(host.scope, action="xingshi.formal.manual_status")
        with _readonly_sqlite(host.database.path) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='formal_runs'").fetchone():
                _check(not db.execute("SELECT 1 FROM formal_runs WHERE workspace_id=? AND task_kind='daily_event' AND period_key=? LIMIT 1",
                                      (host.scope.workspace_id, period)).fetchone(), "formal_probe.duplicate_period")


def _semantic_evaluation(events, allowed_refs):
    text = "\n".join(str(row.get(field) or "") for row in events for field in ("summary", "notes"))
    groups = {"retained_exhibition_plan": any(word in text for word in ("\u770b\u5c55", "\u5c55\u89c8", "\u5c55\u89c2")),
              "retained_work_report_plan": "\u62a5\u544a" in text}
    provenance = bool(events) and all(isinstance(row.get("source_refs"), list) and row["source_refs"]
        and set(row["source_refs"]) <= allowed_refs for row in events)
    covered = bool(events) and all(groups.values()) and provenance
    return {"method": "bounded_known_synthetic_fact_and_source_heuristics", "event_count": len(events),
        "fact_groups": groups, "exact_marker_coverage": {marker: marker in text for marker in _MARKERS},
        "source_refs_within_frozen_projection": provenance, "required_fact_coverage_passed": covered,
        "model_quality_status": "bounded_fixture_checks_passed" if covered else "fixture_fact_coverage_failed",
        "human_review_required": True, "unsupported_claims_fully_assessed": False,
        "raw_source_and_model_text_omitted": True}


def _readback(host, state, before, m01_before):
    from core.beichen_hub.xingshi_graph import formal_analysis as original
    business, scope = host._business_store, host.scope
    run_id = state["run_id"]
    _check(state["job_state"] == "succeeded" and state["run_status"] in {"completed", "completed_noop"}
           and state["completed_steps"] == state["total_steps"] == 5
           and state["dispatch_state"] == "terminal_acked" and not state["recovery_required"],
           "formal_probe.final_contract_incomplete")
    receipt = business.get_run_receipt(scope, run_id)
    activation = business.get_source_activation(scope, run_id)
    head = business.get_period_head(scope, "daily_event", state["period_key"])
    _check(receipt and receipt["receipt_id"] == state["receipt_id"] and activation
           and head["formal_completion_confirmed"] and head["head"]["run_id"] == run_id,
           "formal_probe.receipt_or_head_missing")
    commits = business.get_commit_receipts(scope, run_id)
    source = business.get_source_binding(scope, run_id)["receipt"]
    view = source["manifest"]["reading_view"]
    members = source["bundle"]["organizer_input_manifest"]["members"]
    _check(members, "formal_probe.empty_frozen_source")
    with business._transaction(scope, "read", write=False) as db:
        consumed = db.execute("SELECT count(*) FROM formal_run_input_consumptions WHERE run_id=? AND period_kind='daily_event' AND disposition='consumed'",
                              (run_id,)).fetchone()[0]
        ids = [row[0] for row in db.execute("SELECT record_id FROM event_records WHERE workspace_id=? AND json_extract(record_json,'$.origin_run_id')=? ORDER BY record_id LIMIT 33",
                                          (scope.workspace_id, run_id))]
    _check(consumed == len(members) and len(ids) <= 32, "formal_probe.consumption_or_result_bounds")
    events = [business.get(scope, "events", key) for key in ids]
    saved = host._formal_coordinator._load(run_id)
    ticket = original.XingshiFormalJobRef.model_validate(saved["ticket"])
    outcome = host._formal_kernel.artifacts.load_outcome(ticket)
    ack = host._formal_kernel.artifacts.load_ack_receipt(ticket)
    record = host.app.runtime_state.run_repository.get(state["beichen_run_id"])
    _check(outcome and outcome["state"] == "succeeded" and ack and ack.get("response_id") == outcome["response_id"]
           and record and record.state.status.value == "completed", "formal_probe.model_terminal_unproved")
    delivery = host.app.runtime.inspect_response(outcome["response_id"])
    _check(delivery.status.value == "delivered" and delivery.sent_at is not None,
           "formal_probe.exact_final_ack_missing")
    binding = business.get_execution(scope, beichen_run_id=state["beichen_run_id"])
    _check(binding["formal_run_id"] == run_id and binding["auth_generation"] == scope.auth_generation
           and binding["auth_session_id"] == scope.auth_session_id
           and binding["root_event_id"] == str(record.root_event.event_id)
           and binding["session_id"] == record.root_event.session.session_id,
           "formal_probe.persisted_execution_mismatch")
    unchanged = all(host.memory.get_formal_memory(scope, key) == value for key, value in before.items())
    _check(unchanged, "formal_probe.original_memory_changed")
    producer = host.app.experience_journal.page(cursor=m01_before, limit=50)
    m01_after = host.memory.formal_memory_m01_watermark(scope)
    _check(m01_after == producer.high_watermark and m01_after >= m01_before,
           "formal_probe.producer_watermark_mismatch")
    result = {"run_id": run_id, "job_id": state["job_id"], "beichen_run_id": state["beichen_run_id"],
        "task_kind": state["task_kind"], "period_key": state["period_key"], "run_status": state["run_status"],
        "receipt_id": receipt["receipt_id"], "commit_count": len(commits), "event_count": len(events),
        "completed_steps": 5, "source_member_count": len(members), "consumed_input_count": consumed,
        "m01_cutoff_seq": activation["m01_cutoff_seq"], "organizer_input_cutoff_seq": activation["organizer_input_cutoff_seq"],
        "last_consumed_input_seq": activation["last_organizer_input_seq"],
        "automatic_organizer_watermark_claimed": False, "formal_completion_confirmed": True,
        "source_activation_verified": True, "exact_formal_response_delivered": True,
        "original_memories_unchanged": unchanged, "persistent_execution_binding_verified": True,
        "m01_watermark_before": m01_before, "m01_watermark_after": m01_after,
        "m01_cursor_advance": m01_after - m01_before, "producer_and_m01_watermark_consistent": True}
    return result, _semantic_evaluation(events, set(view["allowed_source_refs"]))


def _safe_failure(error):
    from core.beichen_hub.xingshi_graph.formal_failure_diagnostics import _VISIBLE_OUTER_FAILURE_CODES
    code = getattr(error, "code", None)
    result = {"failure": "formal_test_incomplete_or_contract_failed",
        "error_code": code if isinstance(code, str) and (code in _VISIBLE_OUTER_FAILURE_CODES or _CODE.fullmatch(code)) else "formal_probe.contract_failed",
        "failure_frames": [{"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
                           for frame in traceback.extract_tb(error.__traceback__)[-8:]]}
    if isinstance(error, FormalProbeError) and error.preflight is not None:
        result["preflight"] = error.preflight
    return result


def run_formal_live_json(data_dir, config_json, java_store, no_live=False):
    started, cpu_started = time.monotonic(), time.process_time()
    report = {"passed": False, "stage": "preflight", "selected_chains": "formal",
        "mode": "no_live_preflight" if no_live else "live_business", "run_status": "not_submitted",
        "request_count": 0, "max_requests": MAX_REQUESTS, "max_output_tokens": MAX_OUTPUT,
        "transport_retries": 0, "chains": {}, "cleanup_confirmed": False,
        "synthetic_identity_retained": True, "protected_material_may_be_retained": True,
        "identity_recreated": False, "automatic_organizing": False,
        "request_count_evidence": "transport_budget_checkpoint_attempt_reservation",
        "advance_limit": MAX_ADVANCES, "deadline_seconds": DEADLINE_SECONDS}
    bridge = guard = None
    identity_owned = submitted = quiet = False
    previous_logging = logging.root.manager.disable
    try:
        _check(type(no_live) is bool and java_store is not None, "formal_probe.invalid_arguments")
        root, config = _attest_root(data_dir), _channel(config_json)
        import android_bridge as bridge
        _check(bridge._owner is None and bridge._identity is None, "formal_probe.process_already_owned")
        logging.disable(logging.CRITICAL)
        report["stage"] = "existing_synthetic_identity"
        identity_owned = True
        initial = json.loads(bridge.identity_initialize(str(root), java_store, "UTC"))
        identities = initial.get("local_identities", [])
        _check(len(identities) == 1 and identities[0].get("account_name") == _ACCOUNT
               and identities[0].get("backup_confirmed") is True, "formal_probe.identity_not_existing_fixture")
        ready = json.loads(bridge.identity_unlock(_ACCOUNT, _PASSWORD))
        _check(ready.get("authenticated") is True and ready.get("formal_ready") is True
               and ready["formal_person_id"] == identities[0]["formal_person_id"], "formal_probe.identity_not_ready")
        host = bridge._formal_host
        _check(host.app is None and host.database.path.parent.is_relative_to(root), "formal_probe.unexpected_formal_host")
        report["preflight"] = _formal_preflight(host)
        period, before = _source_fixture(host)
        _check(host.governance.status()["beichen_core_enabled"] is False, "formal_probe.core_setting_changed")
        guard = FormalGuard(config["api_key"], marker=root / "formal-transport-state.json", no_live=no_live)
        guard.install()
        report["stage"] = "open_formal_runtime"
        status = json.loads(bridge.open(str(root), json.dumps(config)))
        owner, host = bridge._require_owner(), bridge._owner.formal_host
        _check(status["execution"] == "copied_beichen_harness" and owner.app.runtime._event_sources == (),
               "formal_probe.unexpected_runtime")
        manual = host.manual_status()
        _check(manual["ready"] and "daily_event" in manual["supported_manual_kinds"]
               and manual["automatic_organizing"] is False, manual.get("reason_code") or "formal_probe.catalog_incomplete")
        producer = host.app.experience_journal.page(cursor=0, limit=50)
        watermark = host.memory.formal_memory_m01_watermark(host.scope)
        _check(watermark == producer.high_watermark and watermark > 0, "formal_probe.producer_watermark_mismatch")
        report["chains"].update(existing_native_identity_and_formal_ready=True,
            quiescent_original_storage=True, actual_m01_producer_watermark=True, unchanged_core_disabled=True)
        if no_live:
            _check(guard.count == guard.blocked == 0 and host._formal_coordinator is None,
                   "formal_probe.preflight_had_side_effects")
            quiet = True
            report.update(passed=True, stage="preflight_completed")
        else:
            report["stage"] = "formal_daily_event_enqueue"
            submitted = True
            state = host.enqueue_manual("daily_event", period, invocation_id="formal-live-" + uuid.uuid4().hex)
            report["formal_result"] = {key: state[key] for key in (
                "run_id", "job_id", "task_kind", "period_key", "run_status", "job_state")}
            deadline = time.monotonic() + DEADLINE_SECONDS
            report["stage"] = "formal_daily_event_advance"
            for count in range(MAX_ADVANCES):
                _check(time.monotonic() < deadline, "formal_probe.advance_deadline")
                state = host.advance_manual(state["run_id"])
                report["run_status"] = state["run_status"]
                report["advance_count"] = count + 1
                report["formal_result"].update({key: state[key] for key in (
                    "beichen_run_id", "dispatch_state", "job_state", "completed_steps", "receipt_id", "failure_code")})
                _check(not state["recovery_required"] and state["job_state"] not in {"failed", "cancelled"},
                       state.get("failure_code") or "formal_probe.task_not_successful")
                if state["job_state"] == "succeeded":
                    break
                time.sleep(1)
            else:
                raise FormalProbeError("formal_probe.advance_limit")
            report["stage"] = "formal_receipt_and_semantic_readback"
            report["formal_result"], report["semantic_evaluation"] = _readback(host, state, before, watermark)
            _check(1 <= guard.count <= MAX_REQUESTS and len(guard.calls) == guard.count and guard.blocked == 0,
                   "formal_probe.transport_contract_incomplete")
            with owner.call_queue._condition:
                _check(not owner.call_queue._channels, "formal_probe.model_still_active")
            _check(host.governance.status()["beichen_core_enabled"] is False, "formal_probe.core_setting_changed")
            quiet = True
            report["chains"].update(original_task_tools_and_host_advance=True,
                durable_execution_and_exact_response_ack=True, same_transaction_final_receipt_and_consumption=True,
                semantic_source_readback=True, original_memory_unchanged_and_m01_producer_consistent=True)
            report.update(passed=report["semantic_evaluation"]["required_fact_coverage_passed"],
                stage="business_chains_completed", final_acked=True, transaction_contract_passed=True)
    except BaseException as error:
        report.update(_safe_failure(error))
    finally:
        if guard is not None:
            guard.freeze()
            report.update(request_count=guard.count, blocked_attempts=guard.blocked,
                calls=[{"status": call["status"], "usage": call["usage"],
                    "finish_reason": call["finish_reason"] if call["finish_reason"] in {
                        "stop", "length", "tool_calls", "content_filter"} else "other"} for call in guard.calls],
                tool_names=sorted(name for name in guard.tool_names if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,99}", name)))
        # Unknown/active formal work is preserved. No cancel, retry or unlocked
        # constructor hooks while a late worker could create another client.
        cleanup = not submitted or quiet
        if identity_owned and cleanup and bridge is not None:
            try:
                bridge.close()
                _check(bridge._owner is None, "formal_probe.owner_cleanup_unknown")
                locked = json.loads(bridge.identity_lock())
                _check(not locked.get("authenticated") and not locked.get("runtime_cleanup_warning"),
                       "formal_probe.identity_cleanup_unknown")
                bridge._identity.close()
                bridge._identity = bridge._identity_root = None
            except BaseException:
                cleanup = False
        if guard is not None and cleanup:
            guard.restore()
        report.update(cleanup_confirmed=cleanup, transport_guard_retained=guard is not None and not cleanup,
            transport_fail_closed=guard is not None and not cleanup, restart_required=not cleanup,
            cleanup_scope="synthetic_runtime_and_channel_only_preserve_existing_identity_memory_and_formal_history")
        report["passed"] = report["passed"] and cleanup
        if cleanup:
            logging.disable(previous_logging)
        report.update(elapsed_seconds=round(time.monotonic() - started, 3),
                      process_cpu_seconds=round(time.process_time() - cpu_started, 3))
    return json.dumps(report, ensure_ascii=True, allow_nan=False)
