"""Independent stopped-attempt receipts; never ledger-clear or success receipts."""
from datetime import datetime, timezone
import json
import sqlite3
from urllib.parse import quote

from core.beichen_hub.contracts.delivery import ResponseDeliveryResult, ResponseDeliveryStatus
from core.beichen_hub.sidecar_application import _xingshi_formal_record_failure_disposition
from core.beichen_hub.xingshi_graph import formal_analysis as original
from xingshi_sqlite import XingshiSqliteDatabase


_DDL = ("""CREATE TABLE terminal_exits (
    workspace_id TEXT NOT NULL, formal_run_id TEXT NOT NULL,
    execution_id TEXT NOT NULL, phase TEXT NOT NULL,
    record_json TEXT NOT NULL CHECK(json_valid(record_json)),
    PRIMARY KEY(workspace_id,execution_id,phase))""",)
_PHASES = {"failed", "cancelled", "abandoned"}
_READBACK_FIELDS = {"receipt_schema_version", "workspace_id", "information_id", "final_hash",
    "journal_content_hash", "origin_m01_seq", "canonical_memory_id", "formal_revision",
    "source_receipt_sha256", "highest_contiguous_origin_m01_seq", "readback_sha256"}


def _reject():
    raise RuntimeError("xingshi.formal.terminal_exit_unconfirmed")


def require_no_native_submission(host, job_id):
    """An empty formal binding table alone cannot prove callback nonacceptance."""
    repository = getattr(getattr(host.app, "runtime_state", None), "run_repository", None)
    database = getattr(repository, "_database", None)
    read = getattr(database, "read_one", None)
    if not callable(read):
        _reject()
    prefix = "xsf:" + job_id + ":"
    if read("SELECT 1 FROM inbound_events WHERE substr(deduplication_key,1,?)=? LIMIT 1",
            (len(prefix), prefix)) is not None:
        _reject()


def _confirmed_outcome(owner, binding, record, ticket, *, allow_success=False, require_ack=False):
    ticket = original.XingshiFormalJobRef.model_validate(ticket)
    original.validate_formal_run_record(record, ticket)
    if any(getattr(ticket, key) != binding[key] for key in (
            "job_id", "step_id", "attempt", "beichen_run_id", "input_sha256")):
        _reject()
    artifacts, runtime = owner.kernel.artifacts, owner.host.app.runtime
    outcome = artifacts.load_outcome(ticket)
    prepared, ack_raw = artifacts.load_prepared_outcome(ticket), artifacts.load_ack_receipt(ticket)
    error = outcome.get("error") if isinstance(outcome, dict) else None
    successful = bool(isinstance(outcome, dict) and outcome.get("state") == "succeeded")
    if (not isinstance(outcome, dict)
            or outcome.get("state") not in ({"failed", "cancelled", "succeeded"} if allow_success else {"failed", "cancelled"})
            or successful and (record.state.status.value != "completed"
                or outcome.get("output_kind") != "proposal" or outcome.get("output_contract_version") != "xingshi.proposal.v1")
            or not successful and (not isinstance(error, dict) or type(error.get("retryable")) is not bool
                or error.get("code") == "HUB-AGENT-MODEL-INVOCATION-UNCERTAIN")
            or any(outcome.get(key) != value for key, value in ticket.model_dump(mode="json").items()
                if outcome.get("response_id") is not None or key in {
                    "job_id", "step_id", "attempt", "beichen_run_id", "input_sha256"})):
        _reject()
    response_id = outcome.get("response_id")
    if response_id is None:
        if require_ack or successful:
            _reject()
        disposition = _xingshi_formal_record_failure_disposition(record)
        if (record.state.status.value not in {"failed", "timed_out", "cancelled"}
                or disposition.code != error["code"] or disposition.step_retryable != error["retryable"]
                or outcome["state"] != ("cancelled" if record.state.status.value == "cancelled" else "failed")
                or outcome.get("response_outbox") is not None or prepared is not None or ack_raw is not None
                or runtime.inspect_run_responses(ticket.beichen_run_id)):
            _reject()
    else:
        if (not isinstance(prepared, dict) or not isinstance(ack_raw, dict)
                or prepared.get("job_ref") != ticket.model_dump(mode="json")
                or (prepared.get("ack_intent") or {}).get("response_id") != response_id
                or outcome.get("response_outbox") != ack_raw
                or any(prepared.get("result", {}).get(key) != value for key, value in outcome.items()
                    if key != "response_outbox")):
            _reject()
        ack = ResponseDeliveryResult.model_validate(ack_raw)
        inspected = runtime.inspect_response(response_id)
        delivered = inspected.response
        if (ack.status != ResponseDeliveryStatus.DELIVERED or ack.response_id != response_id
                or inspected.status != ResponseDeliveryStatus.DELIVERED or delivered is None
                or ack.response != delivered or str(delivered.run_id) != ticket.beichen_run_id
                or delivered.kind.value not in {"error", "final"}
                or delivered.inbound_event_id != record.root_event.event_id
                or delivered.reply_target != record.root_event.reply_target):
            _reject()
    return {"outcome_sha256": original._sha256_json(outcome), "response_id": response_id,
        "ack_sha256": original._sha256_json(ack_raw) if ack_raw is not None else None,
        "failure_code": None if successful else error["code"], "state": outcome["state"],
        "native_execution_status": record.state.status.value}


def _save(database, saved):
    with database.transaction() as db:
        db.execute("UPDATE terminal_exits SET record_json=? WHERE workspace_id=? AND execution_id=? AND phase=?",
            (json.dumps(saved, ensure_ascii=False, separators=(",", ":")), saved["workspace_id"],
                saved["execution_id"], saved["phase"]))


def _recover(owner, database, saved):
    published = owner._publisher.receipt(saved)
    if published is None:
        return saved
    final, journal = published
    readback = owner._notification_readback(saved, final, journal, catch_up=True)
    if readback is None:
        return saved
    receipt = {"schema_version": 1, "receipt_id": saved["receipt_id"],
        "workspace_id": saved["workspace_id"], "formal_run_id": saved["formal_run_id"],
        "beichen_run_id": saved["beichen_run_id"], "phase": saved["phase"], "state": "boundary_recorded",
        "terminal_confirmation": saved["terminal_confirmation"], "process_evidence": saved["process_evidence"],
        "information_id": saved["information_id"], "m01_sequence": journal.sequence,
        "final_hash": final.final_hash, "canonical_memory_id": readback["canonical_memory_id"],
        "memory_readback_sha256": readback["readback_sha256"]}
    if "notice_memory_binding" in saved:
        receipt["notice_memory_binding"] = saved["notice_memory_binding"]
    if saved.get("pin_failed_readback") is True:
        receipt["memory_readback_preimage"] = dict(readback)
    receipt["receipt_sha256"] = original._sha256_json(receipt)
    if saved.get("receipt") is not None and saved["receipt"] != receipt:
        _reject()
    saved = {**saved, "state": "boundary_recorded", "receipt": receipt}
    # The context owner re-reads this exact durable receipt before retirement.
    _save(database, saved)
    if saved["cleanup_state"] != "released":
        released = owner.kernel.contexts.release_terminal(saved["beichen_run_id"], receipt)
        if released.get("state") != "released" or released.get("receipt_id") != receipt["receipt_id"]:
            _reject()
        saved["cleanup_state"] = "released"
    _save(database, saved)
    return saved


def verify_terminal_release(kernel, beichen_run_id, receipt):
    """Re-read owner/M01/memory evidence; a caller hash is not authority."""
    verified = _verify_terminal_release(kernel, beichen_run_id, receipt)
    return {key: verified[key] for key in ("state", "receipt_id")}


def _read_exit(owner, execution_id, phase):
    path = owner.host.database.path.parent / "formal_terminal_exits.sqlite3"
    if not path.is_file():
        _reject()
    owner._authorize()
    resolved = path.resolve()
    uri = ("file:" + quote(str(resolved), safe="/:")
        if str(resolved).startswith("\\\\?\\") else resolved.as_uri()) + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        row = connection.execute("SELECT * FROM terminal_exits WHERE workspace_id=? AND execution_id=? AND phase=?",
            (owner.scope.workspace_id, str(execution_id), phase)).fetchone()
        saved = json.loads(row[4]) if row is not None else None
    finally:
        connection.close()
    if (not isinstance(saved, dict) or saved.get("workspace_id") != owner.scope.workspace_id
            or saved.get("formal_run_id") != row[1] or saved.get("phase") != phase):
        _reject()
    owner._authorize()
    return saved


def _retired_context(owner, binding, record, receipt):
    """Require an existing real retirement, never the context owner's empty fallback."""
    from mobile_formal_context import FORMAL_CONTEXT_POLICY_VERSION, _BINDING_FIELDS
    from mobile_formal_policy import require_terminal_policy
    contexts, run_id = owner.kernel.contexts, binding["beichen_run_id"]
    managed = require_terminal_policy(owner.business, owner.scope, binding["formal_run_id"])
    if managed is None:
        _reject()
    expected = {"beichen_run_id": run_id, "context_policy": FORMAL_CONTEXT_POLICY_VERSION,
        "managed_policy_version": managed["managed_policy_version"],
        **{key: record.root_event.source.metadata[key] for key in _BINDING_FIELDS}}
    process = receipt.get("process_evidence") or {}
    identity = {key: receipt.get(key) for key in ("receipt_id", "receipt_sha256", "phase")}
    with contexts._lock:
        path = contexts._path(run_id)
        if not path.is_file():
            _reject()
        value = json.loads(path.read_text(encoding="utf-8"))
        digest = value.pop("state_sha256", None)
        if (digest != original._sha256_json(value) or value.get("schema_version") != 1
                or value.get("binding") != expected or value.get("released") is not True
                or value.get("active") != {} or value.get("pending") != {}
                or value.get("terminal_release") != identity
                or value.get("thread") != {"id": process.get("logical_work_thread_id"),
                    "generation": process.get("thread_work_generation")}):
            _reject()
        cached = contexts._states.get(run_id)
        if cached is not None and cached != value:
            _reject()
    return value


def _readback_preimage(owner, receipt, readback, *, historical=False, anchor=None):
    from xingshi_contracts import hash_without_field
    pinned = receipt.get("memory_readback_preimage")
    if anchor is not None:
        if pinned is not None and pinned != anchor:
            _reject()
        pinned = anchor
    if pinned is None:
        if receipt.get("memory_readback_sha256") != readback.get("readback_sha256"):
            _reject()
        pinned = dict(readback)
    if (not isinstance(pinned, dict) or set(pinned) != _READBACK_FIELDS
            or pinned.get("readback_sha256") != receipt.get("memory_readback_sha256")
            or hash_without_field(pinned, "readback_sha256", owner.host.memory._canonical) != pinned["readback_sha256"]):
        _reject()
    if not historical:
        if readback != pinned:
            _reject()
    elif (set(readback) != _READBACK_FIELDS
            or any(readback[key] != pinned[key] for key in _READBACK_FIELDS
                - {"highest_contiguous_origin_m01_seq", "readback_sha256"})
            or type(pinned["highest_contiguous_origin_m01_seq"]) is not int
            or type(readback["highest_contiguous_origin_m01_seq"]) is not int
            or readback["highest_contiguous_origin_m01_seq"] < pinned["highest_contiguous_origin_m01_seq"]):
        _reject()
    return dict(pinned)


def _verify_terminal_release(kernel, beichen_run_id, receipt, *, historical=False, anchor=None):
    from mobile_formal_boundaries import MobileFormalBoundaryRecorder
    owner = MobileFormalBoundaryRecorder(kernel.host, kernel.business, kernel.scope, kernel=kernel)
    if (not isinstance(receipt, dict) or receipt.get("schema_version") != 1 or receipt.get("state") != "boundary_recorded"
            or receipt.get("phase") not in _PHASES or receipt.get("beichen_run_id") != str(beichen_run_id)
            or receipt.get("workspace_id") != kernel.scope.workspace_id
            or receipt.get("receipt_sha256") != original._sha256_json(
                {key: value for key, value in receipt.items() if key != "receipt_sha256"})):
        _reject()
    path = kernel.host.database.path.parent / "formal_terminal_exits.sqlite3"
    if not path.is_file():
        _reject()
    with kernel.host.identity.authenticated_operation():
        owner._authorize()
        resolved = path.resolve()
        # Path.as_uri treats a Windows extended-path prefix as URI authority.
        # Keep the exact filename, escaped as in the original namespace reader.
        uri = ("file:" + quote(str(resolved), safe="/:") if str(resolved).startswith("\\\\?\\")
            else resolved.as_uri()) + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        try:
            row = connection.execute("SELECT record_json FROM terminal_exits WHERE workspace_id=? AND execution_id=? AND phase=?",
                (kernel.scope.workspace_id, str(beichen_run_id), receipt["phase"])).fetchone()
            saved = json.loads(row[0]) if row is not None else None
        finally:
            connection.close()
        if (not isinstance(saved, dict) or saved.get("state") != "boundary_recorded"
                or saved.get("receipt") != receipt or saved.get("formal_run_id") != receipt.get("formal_run_id")
                or saved.get("beichen_run_id") != str(beichen_run_id)):
            _reject()
        run = owner._run(receipt["formal_run_id"], terminal=True)
        record = kernel.application.runtime_state.run_repository.get(beichen_run_id)
        binding = kernel.trusted_execution(beichen_run_id, record)
        expected_key = "formal-terminal-exit:" + original._sha256_json({"workspace_id": kernel.scope.workspace_id,
            "formal_run_id": run["run_id"], "beichen_run_id": str(beichen_run_id),
            "step_id": binding["step_id"], "attempt": binding["attempt"], "phase": receipt["phase"]})
        if (saved.get("receipt_id") != expected_key or receipt.get("receipt_id") != expected_key
                or saved.get("information_id") != expected_key[:64]
                or receipt.get("information_id") != saved["information_id"]):
            _reject()
        retired = None
        if historical:
            if receipt["phase"] != "failed" or saved.get("cleanup_state") != "released":
                _reject()
            retired = _retired_context(owner, binding, record, receipt)
            if kernel.contexts.terminal_evidence(str(beichen_run_id)) != receipt.get("process_evidence"):
                _reject()
        process = receipt.get("process_evidence") or {}
        if (any(process.get(key) != binding[key] for key in (
                "formal_run_id", "job_id", "step_id", "attempt", "beichen_run_id", "input_sha256", "source_manifest_sha256"))
                or saved.get("step_id") != binding["step_id"]):
            _reject()
        if receipt["phase"] in {"cancelled", "abandoned"} and (
                run["status"] != "cancelled" or kernel.business.get_run_receipt(kernel.scope, run["run_id"]) is not None):
            _reject()
        if record.state.status.value == "cancelled" and receipt["phase"] != "failed":
            confirmation = {"state": "cancelled", "cancellation_reason": record.state.cancellation_reason,
                "root_event_id": str(record.root_event.event_id), "native_execution_status": "cancelled"}
        else:
            confirmation = _confirmed_outcome(owner, binding, record, saved.get("job_ref"),
                allow_success=receipt["phase"] != "failed", require_ack=historical or receipt["phase"] != "failed")
        if receipt["phase"] == "abandoned":
            from mobile_formal_coordinator import cold_start_formal_record
            abandonment = cold_start_formal_record(kernel.business, kernel.scope, run["run_id"])
            job = kernel.business.jobs.get(kernel.scope, run["job_id"])
            if (not abandonment or abandonment["unknown_effects"] or not abandonment["finalized"]
                    or abandonment["job_id"] != job["job_id"]
                    or abandonment["stopped_job_revision"] != job["revision"]):
                _reject()
            confirmation["abandonment"] = dict(abandonment)
        if (receipt["phase"] == "failed" and confirmation["state"] != "failed"
                or confirmation != receipt.get("terminal_confirmation") or confirmation != saved.get("terminal_confirmation")):
            _reject()
        channel = saved.get("channel") or {}
        parts = channel.get("content") or []
        data = parts[0].get("data") if parts and isinstance(parts[0], dict) else None
        source_record = kernel.host.app.information_control._repository.query(event_id=binding["root_event_id"])
        source = source_record.final_information if source_record is not None else None
        if (not isinstance(data, dict) or source is None or source_record.run_id != str(beichen_run_id)
                or source.path.stable_endpoint != "module:xingshi_graph"
                or source.path.activity_scope != "activity:" + binding["job_id"]
                or parts[0].get("content_type") != "beichen.runtime.lifecycle.formal_boundary_" + receipt["phase"]
                or data.get("formal_run_id") != run["run_id"] or data.get("job_id") != binding["job_id"]
                or (data.get("termination") or {}).get("phase") != receipt["phase"]
                or (data.get("termination") or {}).get("attempt") != binding["attempt"]
                or (data.get("termination") or {}).get("native_execution_status") != record.state.status.value
                or channel.get("path") != source.path.model_dump(mode="json")
                or channel.get("idempotency_key") != expected_key
                or not any(item.get("kind") == "reply" and item.get("reference_id") == source.information_id
                    and item.get("reference_revision") == source.final_hash for item in channel.get("relations", []))):
            _reject()
        published = owner._publisher.receipt(saved)
        if published is None:
            _reject()
        final, journal = published
        readback = owner._notification_readback(saved, final, journal)
        if (readback is None or receipt.get("information_id") != final.information_id
                or receipt.get("notice_memory_binding") != saved.get("notice_memory_binding")
                or receipt.get("final_hash") != final.final_hash or receipt.get("m01_sequence") != journal.sequence
                or readback["origin_m01_seq"] != journal.sequence or readback["journal_content_hash"] != journal.content_hash
                or receipt.get("canonical_memory_id") != readback["canonical_memory_id"]):
            _reject()
        pinned = _readback_preimage(owner, receipt, readback, historical=historical, anchor=anchor)
        if historical and _retired_context(owner, binding, record, receipt) != retired:
            _reject()
        owner._authorize()
    return {"state": "verified", "receipt_id": receipt["receipt_id"], "memory_readback_preimage": pinned}


def _row_value(row):
    return {key: value.hex() if isinstance(value, bytes) else value for key, value in dict(row).items()}


def _queued_retry_snapshot(coordinator, run_id, *, stopped=False):
    from xingshi_business_contracts import BUSINESS_STEP
    business, scope = coordinator.business, coordinator.scope
    with business._transaction(scope, "manual_read", write=False) as db:
        checkpoint = coordinator._load(run_id, _db=db)
        run = business._run(db, scope, run_id)
        job, queue = business.jobs._load(db, scope, run["job_id"])
        expected_state = "cancelled" if stopped else "queued"
        if (checkpoint.get("trigger_kind") != "scheduled" or checkpoint.get("automatic_retry") is not True
                or checkpoint.get("ticket") is not None or checkpoint.get("dispatch_state") != "not_submitted"
                or checkpoint.get("failure_code") is not None
                or any(checkpoint.get(key) is not None for key in ("reflection_context", "output_ref", "output_sha256", "commit"))
                or (checkpoint.get("auth_session_id"), checkpoint.get("auth_generation"))
                    != (scope.auth_session_id, scope.auth_generation)
                or checkpoint.get("job_id") != run["job_id"] or job["state"] != expected_state
                or job["workspace_id"] != scope.workspace_id or job["created_by"] != scope.person_id
                or job["job_type"] != "xingshi.formal." + run["task_kind"]
                or job["current_step_id"] is not None
                or queue["lease_owner"] is not None or queue["lease_expires_at_unix_ms"] is not None
                or run["status"] != ("cancelled" if stopped else "running")
                or stopped and run.get("error_code") != "xingshi.formal.cancel.user"):
            _reject()
        if stopped and ((job.get("cancellation") or {}).get("reason_key") != "xingshi.formal.cancel.user"
                or (job.get("cancellation") or {}).get("requested_by") != scope.person_id):
            _reject()
        for table in ("formal_staged_commit_payloads", "commit_receipts", "run_receipts",
                "formal_run_input_consumptions", "formal_run_source_activations"):
            if db.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (run_id,)).fetchone() is not None:
                _reject()
        if db.execute("SELECT 1 FROM xingshi_formal_candidates WHERE formal_run_id=? LIMIT 1", (run_id,)).fetchone():
            _reject()
        steps = [business._step(db, run_id, row[0]) for row in db.execute(
            "SELECT step_id FROM formal_steps WHERE run_id=? ORDER BY step_id", (run_id,))]
        models = [step for step in steps if step["step_kind"] == BUSINESS_STEP[run["task_kind"]]]
        queue_models = [step for step in job["steps"]
            if step["operation"] == "xingshi.formal." + BUSINESS_STEP[run["task_kind"]]]
        if len(models) != 1 or len(queue_models) != 1:
            _reject()
        model, queue_model = models[0], queue_models[0]
        archives = checkpoint.get("terminal_attempts")
        if (not isinstance(archives, list) or not 1 <= len(archives) < 3
                or queue_model["max_attempts"] != 3 or queue_model["attempt"] != len(archives)
                or queue_model["state"] != ("skipped" if stopped else "pending")
                or model["step_id"] != queue_model["step_id"] or model["attempt"] != len(archives)
                or model["status"] != ("cancelled" if stopped else "running")):
            _reject()
        rows = db.execute("SELECT * FROM xingshi_formal_executions WHERE formal_run_id=? OR job_id=? ORDER BY attempt,beichen_run_id",
            (run_id, run["job_id"])).fetchall()
        if len(rows) != len(archives) or any(row["workspace_id"] != scope.workspace_id for row in rows):
            _reject()
        executions = [business._execution(db, scope, beichen_run_id=row["beichen_run_id"]) for row in rows]
        if any(binding["formal_run_id"] != run_id or binding["job_id"] != run["job_id"]
                or binding["step_id"] != model["step_id"] or binding["attempt"] != index
                for index, binding in enumerate(executions, 1)):
            _reject()
        source_rows = {table: [_row_value(row) for row in db.execute(
            f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid", (run_id,))]
            for table in ("formal_source_bindings", "formal_run_input_manifests", "formal_run_input_manifest_members")}
        source = business._source(db, scope, run)
        return {"checkpoint": checkpoint, "run": run, "job": job, "queue": _row_value(queue),
            "steps": steps, "executions": executions, "source_rows": source_rows, "verified_source": source}


def _queued_exit_key(scope, run_id, job_id, histories):
    return "formal-queued-retry-exit:" + original._sha256_json({"workspace_id": scope.workspace_id,
        "formal_run_id": run_id, "job_id": job_id, "phase": "cancelled", "historical_failed_exits": histories})


def prepare_queued_retry_cancel(coordinator, run_id, *, stopped=False):
    """Read the whole accepted set and real retired failures before the original CAS."""
    from mobile_formal_boundaries import MobileFormalBoundaryRecorder
    owner = MobileFormalBoundaryRecorder(coordinator.host, coordinator.business, coordinator.scope,
        kernel=coordinator.kernel)
    with owner.host.identity.authenticated_operation():
        snapshot = _queued_retry_snapshot(coordinator, run_id, stopped=stopped)
        run, archives = snapshot["run"], snapshot["checkpoint"]["terminal_attempts"]
        repository = coordinator.host.app.runtime_state.run_repository
        database = getattr(repository, "_database", None)
        read_all = getattr(database, "read_all", None)
        if not callable(read_all):
            _reject()
        prefix = "xsf:" + run["job_id"] + ":"
        native_rows = read_all("SELECT * FROM inbound_events WHERE substr(deduplication_key,1,?)=? ORDER BY deduplication_key LIMIT 4",
            (len(prefix), prefix))
        if len(native_rows) != len(archives):
            _reject()
        native_index = {row["run_id"]: row for row in native_rows}
        if len(native_index) != len(native_rows):
            _reject()
        anchors = {}
        path = owner.host.database.path.parent / "formal_terminal_exits.sqlite3"
        if path.is_file():
            # The new queue intent may pin an old receipt's strict readback for
            # publication recovery. Its hash must still be the original hash.
            resolved = path.resolve()
            uri = ("file:" + quote(str(resolved), safe="/:") if str(resolved).startswith("\\\\?\\")
                else resolved.as_uri()) + "?mode=ro"
            with sqlite3.connect(uri, uri=True) as db:
                row = db.execute("SELECT record_json FROM terminal_exits WHERE workspace_id=? AND execution_id=? AND phase='cancelled'",
                    (owner.scope.workspace_id, run_id)).fetchone()
            if row is not None:
                queued = json.loads(row[0])
                if (not stopped or queued.get("formal_run_id") != run_id
                        or queued.get("current_accepted_execution", "missing") is not None):
                    _reject()
                for item in queued.get("historical_failed_exits", []):
                    if not isinstance(item, dict) or item.get("beichen_run_id") in anchors:
                        _reject()
                    anchors[item.get("beichen_run_id")] = item
        histories, complete = [], []
        for index, (binding, archive) in enumerate(zip(snapshot["executions"], archives), 1):
            if (not isinstance(archive, dict) or archive.get("attempt") != index
                    or archive.get("ack_performed") is not True):
                _reject()
            ticket = original.XingshiFormalJobRef.model_validate(archive.get("ticket"))
            beichen_id = binding["beichen_run_id"]
            record = repository.get(beichen_id)
            if (record.state.status.value != "failed" or owner.kernel.trusted_execution(beichen_id, record) != binding
                    or binding.get("auth_session_id") != owner.scope.auth_session_id
                    or binding.get("auth_generation") != owner.scope.auth_generation):
                _reject()
            native = native_index.get(beichen_id)
            expected_dedup = f"xsf:{binding['job_id']}:{binding['step_id']}:a{index}:{binding['input_sha256']}"
            if (native is None or native["deduplication_key"] != expected_dedup
                    or native["event_id"] != str(record.root_event.event_id)
                    or record.root_event.deduplication_key != expected_dedup):
                _reject()
            confirmation = _confirmed_outcome(owner, binding, record, ticket.model_dump(mode="json"), require_ack=True)
            disposition = _xingshi_formal_record_failure_disposition(record)
            if (confirmation["state"] != "failed" or archive.get("error_code") != confirmation["failure_code"]
                    or disposition.code != confirmation["failure_code"] or disposition.step_retryable is not True):
                _reject()
            saved = _read_exit(owner, beichen_id, "failed")
            receipt = saved.get("receipt")
            if (saved.get("execution_id") != beichen_id or saved.get("job_ref") != ticket.model_dump(mode="json")
                    or saved.get("cleanup_state") != "released" or saved.get("terminal_confirmation") != confirmation
                    or not isinstance(receipt, dict)):
                _reject()
            anchor = anchors.get(beichen_id)
            verified = _verify_terminal_release(owner.kernel, beichen_id, receipt, historical=True,
                anchor=None if anchor is None else anchor.get("memory_readback_preimage"))
            context = _retired_context(owner, binding, record, receipt)
            history = {"beichen_run_id": beichen_id, "step_id": binding["step_id"], "attempt": index,
                "failed_exit_receipt_id": receipt["receipt_id"], "failed_exit_receipt_sha256": receipt["receipt_sha256"],
                "retired_context_sha256": original._sha256_json(context),
                "memory_readback_preimage": verified["memory_readback_preimage"]}
            if anchor is not None and anchor != history:
                _reject()
            histories.append(history)
            artifacts = owner.kernel.artifacts
            native_run = read_all("SELECT * FROM runs WHERE run_id=?", (beichen_id,))
            if len(native_run) != 1:
                _reject()
            complete.append({"binding": binding, "native_run": _row_value(native_run[0]),
                "outcome": artifacts.load_outcome(ticket), "prepared": artifacts.load_prepared_outcome(ticket),
                "ack": artifacts.load_ack_receipt(ticket), "failed_exit": saved, "context": context})
        if anchors and set(anchors) != {item["beichen_run_id"] for item in histories}:
            _reject()
        if snapshot["checkpoint"].get("last_failure_code") != complete[-1]["outcome"]["error"]["code"]:
            _reject()
        # Re-read full original values, not just indexes or revisions. Nothing
        # in this proof dispatches, acknowledges, publishes or saves context.
        if _queued_retry_snapshot(coordinator, run_id, stopped=stopped) != snapshot:
            _reject()
        owner._authorize()
    return {"formal_run_id": run_id, "job_id": run["job_id"], "job_revision": snapshot["job"]["revision"],
        "historical_failed_exits": histories, "snapshot_sha256": original._sha256_json({"business": snapshot,
            "native_inbound": [_row_value(row) for row in native_rows], "historical_attempts": complete})}


def record_queued_retry_cancel(coordinator, proof):
    """A new formal stop notice, not a second retirement of a failed native attempt."""
    from mobile_formal_boundaries import MobileFormalBoundaryRecorder
    owner = MobileFormalBoundaryRecorder(coordinator.host, coordinator.business, coordinator.scope,
        kernel=coordinator.kernel)
    run_id = proof["formal_run_id"]
    stopped = prepare_queued_retry_cancel(coordinator, run_id, stopped=True)
    histories = stopped["historical_failed_exits"]
    if stopped["job_id"] != proof["job_id"] or histories != proof["historical_failed_exits"]:
        _reject()
    run = owner._run(run_id, terminal=True)
    execution = owner._execution(run)
    if execution is None:
        _reject()
    _, binding, record, source = execution
    if binding["beichen_run_id"] != histories[-1]["beichen_run_id"] or record.state.status.value != "failed":
        _reject()
    key = _queued_exit_key(owner.scope, run_id, run["job_id"], histories)
    _, notice_binding = owner._notification_memory_binding()
    data = owner._task_data(run)
    data.pop("standard_goal", None)
    data["termination"] = {"phase": "cancelled", "attempt": binding["attempt"],
        "native_execution_status": "failed", "formal_task_ended": True,
        "current_accepted_execution": None, "historical_failed_exits": histories,
        "successful_completion": False, "source_progress_advanced": False,
        "ledger_cleared": False, "audit_retained": True}
    channel = owner._publisher.channel(source, information_id=key[:64], key=key, phase="cancelled", data=data,
        observed_at=datetime.fromtimestamp(owner.host.now() / 1000, timezone.utc), run_id=binding["beichen_run_id"])
    database = XingshiSqliteDatabase(owner.host.database.path.parent / "formal_terminal_exits.sqlite3")
    try:
        database.initialize_schema("xingshi.formal.terminal_exits", 1, _DDL)
        with database.transaction() as db:
            row = db.execute("SELECT record_json FROM terminal_exits WHERE workspace_id=? AND execution_id=? AND phase='cancelled'",
                (owner.scope.workspace_id, run_id)).fetchone()
            if row is None:
                saved = {"schema_version": 1, "workspace_id": owner.scope.workspace_id,
                    "formal_run_id": run_id, "execution_id": run_id, "job_id": run["job_id"],
                    "job_revision": stopped["job_revision"], "beichen_run_id": binding["beichen_run_id"],
                    "step_id": binding["step_id"], "current_accepted_execution": None,
                    "historical_failed_exits": histories, "phase": "cancelled", "state": "pending_unknown",
                    "receipt_id": key, "information_id": channel.information_id,
                    "channel": channel.model_dump(mode="json"), "notice_memory_binding": notice_binding,
                    "cleanup_state": "not_applicable", "cleanup_mode": "historical_contexts_already_retired"}
                db.execute("INSERT INTO terminal_exits VALUES(?,?,?,'cancelled',?)", (owner.scope.workspace_id,
                    run_id, run_id, json.dumps(saved, ensure_ascii=False, separators=(",", ":"))))
            else:
                saved = json.loads(row[0])
        if (saved.get("schema_version") != 1 or saved.get("workspace_id") != owner.scope.workspace_id
                or saved.get("formal_run_id") != run_id or saved.get("execution_id") != run_id
                or saved.get("job_id") != run["job_id"] or saved.get("job_revision") != stopped["job_revision"]
                or saved.get("beichen_run_id") != binding["beichen_run_id"]
                or saved.get("current_accepted_execution", "missing") is not None
                or saved.get("historical_failed_exits") != histories or saved.get("phase") != "cancelled"
                or saved.get("receipt_id") != key or saved.get("information_id") != key[:64]
                or saved.get("notice_memory_binding") != notice_binding
                or saved.get("cleanup_state") != "not_applicable"
                or saved.get("cleanup_mode") != "historical_contexts_already_retired"):
            _reject()
        saved_channel = saved.get("channel") or {}
        parts = saved_channel.get("content") or []
        if (not parts or parts[0].get("data") != {"event_name": "formal_boundary_cancelled", **data}
                or saved_channel.get("path") != source.path.model_dump(mode="json")
                or saved_channel.get("idempotency_key") != key
                or not any(item.get("kind") == "reply" and item.get("reference_id") == source.information_id
                    and item.get("reference_revision") == source.final_hash for item in saved_channel.get("relations", []))):
            _reject()
        if row is None:
            try:
                with owner.host.identity.authenticated_operation():
                    owner._authorize()
                    owner._publisher.publish(channel, run_id=binding["beichen_run_id"], step_id=binding["step_id"])
            except Exception as error:
                saved["publication_error_code"] = getattr(error, "code", "xingshi.formal.terminal_exit_publication_unknown")
                _save(database, saved)
        published = owner._publisher.receipt(saved)
        current_confirmed = False
        if published is not None:
            final, journal = published
            readback = owner._notification_readback(saved, final, journal, catch_up=True)
            if readback is not None:
                # Own publication (or an ordinary chat) can advance M01, but
                # never rewrites any earlier failed receipt or retirement.
                rechecked = prepare_queued_retry_cancel(coordinator, run_id, stopped=True)
                if rechecked != stopped:
                    _reject()
                base = {"schema_version": 1, "receipt_id": key, "workspace_id": owner.scope.workspace_id,
                    "formal_run_id": run_id, "job_id": run["job_id"], "job_revision": stopped["job_revision"],
                    "beichen_run_id": None, "current_accepted_execution": None,
                    "historical_failed_exits": histories, "phase": "cancelled", "state": "boundary_recorded",
                    "information_id": final.information_id, "m01_sequence": journal.sequence,
                    "final_hash": final.final_hash, "canonical_memory_id": readback["canonical_memory_id"],
                    "notice_memory_binding": notice_binding, "ledger_cleared": False,
                    "cleanup_mode": "historical_contexts_already_retired"}
                receipt = saved.get("receipt")
                if receipt is None:
                    receipt = {**base, "memory_readback_sha256": readback["readback_sha256"],
                        "memory_readback_preimage": dict(readback)}
                    receipt["receipt_sha256"] = original._sha256_json(receipt)
                else:
                    if (not isinstance(receipt, dict) or any(receipt.get(key) != value for key, value in base.items())
                            or receipt.get("receipt_sha256") != original._sha256_json(
                                {key: value for key, value in receipt.items() if key != "receipt_sha256"})):
                        _reject()
                    _readback_preimage(owner, receipt, readback, historical=True)
                changed = {**saved, "state": "boundary_recorded", "receipt": receipt}
                if changed != saved:
                    _save(database, changed)
                saved = changed
                current_confirmed = True
        receipt = saved.get("receipt") or {}
        state = saved["state"]
        if not current_confirmed and (receipt or state == "boundary_recorded"):
            # Keep the original confirmed side receipt untouched. This read
            # cannot report it as currently verified without its live proof.
            state = "pending_verification"
        return {"state": state, "phase": "cancelled", "cleanup_state": "not_applicable",
            "receipt_id": key, "receipt_sha256": receipt.get("receipt_sha256"),
            "information_id": saved["information_id"], "ledger_cleared": False}
    finally:
        database.close()


def _unsubmitted_exit(owner, run, job, phase):
    require_no_native_submission(owner.host, job["job_id"])
    with owner.business._transaction(owner.scope, "manual_read", write=False) as db:
        bound = db.execute("SELECT 1 FROM xingshi_formal_executions WHERE workspace_id=? AND formal_run_id=? LIMIT 1",
            (owner.scope.workspace_id, run["run_id"])).fetchone()
        stopped = db.execute("SELECT revision,state,lease_owner,lease_expires_at_unix_ms FROM xingshi_job_queue WHERE workspace_id=? AND job_id=?",
            (owner.scope.workspace_id, job["job_id"])).fetchone()
    if (bound is not None or stopped is None or stopped["revision"] != job["revision"]
            or stopped["state"] not in {"failed", "cancelled"}
            or stopped["lease_owner"] is not None or stopped["lease_expires_at_unix_ms"] is not None
            or run["status"] not in {"failed", "cancelled", "blocked"}):
        _reject()
    receipt = {"schema_version": 1, "workspace_id": owner.scope.workspace_id,
        "formal_run_id": run["run_id"], "job_id": job["job_id"], "job_revision": job["revision"],
        "beichen_run_id": None, "phase": phase, "state": "no_process_context", "ledger_cleared": False}
    receipt["receipt_id"] = "formal-terminal-exit:" + original._sha256_json(receipt)
    receipt["receipt_sha256"] = original._sha256_json(receipt)
    database = XingshiSqliteDatabase(owner.host.database.path.parent / "formal_terminal_exits.sqlite3")
    try:
        database.initialize_schema("xingshi.formal.terminal_exits", 1, _DDL)
        with database.transaction() as db:
            row = db.execute("SELECT record_json FROM terminal_exits WHERE workspace_id=? AND execution_id=? AND phase=?",
                (owner.scope.workspace_id, run["run_id"], phase)).fetchone()
            if row is None:
                db.execute("INSERT INTO terminal_exits VALUES(?,?,?,?,?)", (owner.scope.workspace_id,
                    run["run_id"], run["run_id"], phase, json.dumps(receipt, separators=(",", ":"))))
            elif json.loads(row[0]) != receipt:
                _reject()
    finally:
        database.close()
    return {**receipt, "cleanup_state": "not_applicable"}


def record_cold_start_exit(host, business, run_id, *, startup):
    """Audit stopped old ownership; unknown effects never release process state."""
    from mobile_cold_start import ABANDONED_REASON, require_cold_start_permit
    from mobile_formal_unqueued_cancel import _EFFECT_TABLES, _verified_unqueued_cold_cancel
    require_cold_start_permit(startup, host.scope, business.database)
    with business._transaction(host.scope, "cold_start_read", write=False) as db:
        run = business._run(db, host.scope, run_id)
        if business._run_receipt(db, run_id) is not None:
            return {"state": "not_applicable_success", "cleanup_state": "retained"}
        if run["status"] not in {"failed", "blocked", "cancelled"}:
            _reject()
        job_row = db.execute("SELECT * FROM xingshi_job_queue WHERE workspace_id=? AND job_id=?",
            (host.scope.workspace_id, run["job_id"])).fetchone()
        if job_row is None:
            if not _verified_unqueued_cold_cancel(db, host.scope, run):
                _reject()
            if any(db.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (run_id,)).fetchone()
                    for table, column in _EFFECT_TABLES):
                _reject()
            audit = dict(db.execute("SELECT * FROM mobile_cold_start_unqueued_claim_audit WHERE run_id=? AND workspace_id=?",
                (run_id, host.scope.workspace_id)).fetchone())
            no_process = True
        else:
            job, _ = business.jobs._load(db, host.scope, run["job_id"])
            audit_row = db.execute("SELECT * FROM mobile_cold_start_abandoned_formal WHERE workspace_id=? AND run_id=?",
                (host.scope.workspace_id, run_id)).fetchone()
            if (audit_row is None or not audit_row["finalized"] or audit_row["reason_code"] != ABANDONED_REASON
                    or audit_row["job_id"] != job["job_id"] or audit_row["stopped_job_revision"] != job["revision"]
                    or job["created_by"] != host.scope.person_id or job["state"] not in {"failed", "cancelled"}
                    or job_row["lease_owner"] is not None or job_row["lease_expires_at_unix_ms"] is not None):
                _reject()
            audit = dict(audit_row)
            execution = db.execute("SELECT 1 FROM xingshi_formal_executions WHERE workspace_id=? AND formal_run_id=? LIMIT 1",
                (host.scope.workspace_id, run_id)).fetchone()
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            records = [json.loads(row[0]) for table in (
                "mobile_formal_manual_invocations", "mobile_formal_automatic_invocations") if table in tables
                for row in db.execute(f"SELECT record_json FROM {table} WHERE workspace_id=? AND run_id=?",
                    (host.scope.workspace_id, run_id))]
            no_process = (execution is None and len(records) == 1 and records[0].get("ticket") is None
                and records[0].get("dispatch_state") in {"not_submitted", "local_failed"})
        receipt = {"schema_version": 1, "workspace_id": host.scope.workspace_id, "formal_run_id": run_id,
            "job_id": run["job_id"], "phase": "abandoned", "abandonment_audit_sha256": original._sha256_json(audit),
            "original_unknown_effects": bool(audit["unknown_effects"]), "ledger_cleared": False,
            "state": "no_process_context" if no_process else "retained_unknown",
            "cleanup_state": "not_applicable" if no_process else "retained",
            "retains_original_audit_and_ledger": True}
        receipt["receipt_id"] = "formal-terminal-exit:" + original._sha256_json(receipt)
        receipt["receipt_sha256"] = original._sha256_json(receipt)
        require_cold_start_permit(startup, host.scope, business.database)
    try:
        _store_cold_receipt(host, receipt)
    except (OSError, sqlite3.Error):
        # Only ancillary side-store I/O is isolated, after the authoritative
        # stop/scope/audit proof above. Security and integrity failures propagate.
        require_cold_start_permit(startup, host.scope, business.database)
        return {"state": "pending_receipt", "cleanup_state": receipt["cleanup_state"],
            "receipt_id": None, "pending_receipt_id": receipt["receipt_id"],
            "error_code": "xingshi.formal.terminal_exit_store_unavailable",
            "original_unknown_effects": receipt["original_unknown_effects"]}
    require_cold_start_permit(startup, host.scope, business.database)
    return receipt


def _store_cold_receipt(host, receipt):
    run_id = receipt["formal_run_id"]
    database = XingshiSqliteDatabase(host.database.path.parent / "formal_terminal_exits.sqlite3")
    try:
        database.initialize_schema("xingshi.formal.terminal_exits", 1, _DDL)
        with database.transaction() as db:
            row = db.execute("SELECT record_json FROM terminal_exits WHERE workspace_id=? AND execution_id=? AND phase='abandoned'",
                (host.scope.workspace_id, run_id)).fetchone()
            if row is None:
                db.execute("INSERT INTO terminal_exits VALUES(?,?,?,'abandoned',?)", (host.scope.workspace_id,
                    run_id, run_id, json.dumps(receipt, separators=(",", ":"))))
            elif json.loads(row[0]) != receipt:
                _reject()
    finally:
        database.close()


def record_terminal_exit(owner, formal_run_id, phase, *, ticket=None):
    if phase not in _PHASES:
        _reject()
    run = owner._run(formal_run_id, terminal=True)
    if owner.business.get_run_receipt(owner.scope, formal_run_id) is not None:
        _reject()
    job = owner.business.jobs.get(owner.scope, run["job_id"])
    if job is None or job["created_by"] != owner.scope.person_id:
        _reject()
    execution = owner._execution(run)
    if execution is None:
        return _unsubmitted_exit(owner, run, job, phase)
    _, binding, record, source = execution
    if record.state.status.value not in {"completed", "failed", "timed_out", "cancelled"}:
        _reject()
    if phase == "failed":
        confirmation = _confirmed_outcome(owner, binding, record, ticket)
        if confirmation["state"] != "failed":
            _reject()
    else:
        if ticket is not None:
            original.validate_formal_run_record(record, original.XingshiFormalJobRef.model_validate(ticket))
        if job["state"] not in {"failed", "cancelled"} or run["status"] != "cancelled":
            _reject()
        if record.state.status.value == "cancelled":
            confirmation = {"state": "cancelled", "cancellation_reason": record.state.cancellation_reason,
                "root_event_id": str(record.root_event.event_id), "native_execution_status": "cancelled"}
        else:
            confirmation = _confirmed_outcome(owner, binding, record, ticket, allow_success=True, require_ack=True)
        if phase == "abandoned":
            from mobile_formal_coordinator import cold_start_formal_record
            abandoned = cold_start_formal_record(owner.business, owner.scope, formal_run_id)
            if (not abandoned or abandoned["unknown_effects"] or not abandoned["finalized"]
                    or abandoned["job_id"] != job["job_id"] or abandoned["stopped_job_revision"] != job["revision"]):
                _reject()
            confirmation["abandonment"] = dict(abandoned)
    process = owner.kernel.contexts.terminal_evidence(binding["beichen_run_id"])
    _, notice_memory_binding = owner._notification_memory_binding()
    key = "formal-terminal-exit:" + original._sha256_json({"workspace_id": owner.scope.workspace_id,
        "formal_run_id": formal_run_id, "beichen_run_id": binding["beichen_run_id"],
        "step_id": binding["step_id"], "attempt": binding["attempt"], "phase": phase})
    path = owner.host.database.path.parent / "formal_terminal_exits.sqlite3"
    database = XingshiSqliteDatabase(path)
    try:
        database.initialize_schema("xingshi.formal.terminal_exits", 1, _DDL)
        with database.transaction() as db:
            row = db.execute("SELECT record_json FROM terminal_exits WHERE workspace_id=? AND execution_id=? AND phase=?",
                (owner.scope.workspace_id, binding["beichen_run_id"], phase)).fetchone()
            if row is None:
                data = owner._task_data(run)
                data.pop("standard_goal", None)
                data["termination"] = {"phase": phase, "attempt": binding["attempt"],
                    "native_execution_status": record.state.status.value,
                    "formal_task_ended": run["status"] in {"failed", "cancelled", "blocked"},
                    "failure_code": confirmation.get("failure_code"), "successful_completion": False,
                    "source_progress_advanced": False, "ledger_cleared": False, "audit_retained": True}
                channel = owner._publisher.channel(source, information_id=key[:64], key=key,
                    phase=phase, data=data, observed_at=datetime.fromtimestamp(owner.host.now() / 1000, timezone.utc),
                    run_id=binding["beichen_run_id"])
                saved = {"schema_version": 1, "workspace_id": owner.scope.workspace_id,
                    "formal_run_id": formal_run_id, "execution_id": binding["beichen_run_id"],
                    "beichen_run_id": binding["beichen_run_id"], "step_id": binding["step_id"],
                    "phase": phase, "state": "pending_unknown", "receipt_id": key,
                    "job_ref": ticket,
                    "terminal_confirmation": confirmation, "process_evidence": process,
                    "information_id": channel.information_id, "channel": channel.model_dump(mode="json"),
                    "notice_memory_binding": notice_memory_binding,
                    "cleanup_state": "pending_publication"}
                if phase == "failed":
                    saved["pin_failed_readback"] = True
                db.execute("INSERT INTO terminal_exits VALUES(?,?,?,?,?)", (owner.scope.workspace_id,
                    formal_run_id, binding["beichen_run_id"], phase,
                    json.dumps(saved, ensure_ascii=False, separators=(",", ":"))))
            else:
                saved = json.loads(row[0])
                if (saved.get("formal_run_id") != formal_run_id or saved.get("terminal_confirmation") != confirmation
                        or saved.get("process_evidence") != process):
                    _reject()
        if row is None:
            try:
                with owner.host.identity.authenticated_operation():
                    owner._authorize()
                    owner._publisher.publish(channel, run_id=binding["beichen_run_id"], step_id=binding["step_id"])
            except Exception as error:
                saved["publication_error_code"] = getattr(error, "code", "xingshi.formal.terminal_exit_publication_unknown")
                _save(database, saved)
        saved = _recover(owner, database, saved)
        receipt = saved.get("receipt") or {}
        return {"state": saved["state"], "phase": phase, "cleanup_state": saved["cleanup_state"],
            "receipt_id": saved["receipt_id"], "receipt_sha256": receipt.get("receipt_sha256"),
            "information_id": saved["information_id"], "ledger_cleared": False}
    finally:
        database.close()
