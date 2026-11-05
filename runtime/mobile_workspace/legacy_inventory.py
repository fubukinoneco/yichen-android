"""Read original v2 debt and recover only already durable admission ACKs.

This is not an activation authority. The source admission fence and the Host's
independent unacknowledged-issued gate are separate, mandatory owners.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import sqlite3

from core.beichen_hub.contracts import InboundEvent
from core.beichen_hub.state_store.config import RuntimeStateConfigStore
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from core.beichen_hub.state_store.schema import RUNTIME_STATE_SCHEMA_VERSION, validate_runtime_state_schema
from core.beichen_hub.xingshi_graph.codec import PayloadCodec
from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri

from .contracts import digest, fail, identifier
from .identity_port import VerifiedWorkspaceSession, authorize_session
from .legacy_reader import InventoryReader, InventoryUnavailable, ScanBudget, checked_payload
from .origin_contracts import PDI_CLIENT_VERSION_V2
from .store import MAX_ASSOCIATIONS, MAX_RESPONSE_CLAIMS


_TERMINAL = frozenset({"completed", "failed", "cancelled", "timed_out"})
_SOURCE_FIELDS = ("local_workspace_key", "local_person_id", "local_device_id", "local_account_id",
    "source_workspace_id", "source_device_id", "source_person_id", "source_account_id", "transport", "same_owner")
_Unavailable = InventoryUnavailable


class _ReadPort:
    def __init__(self, connection):
        self.connection = connection

    def read_one(self, sql, parameters=()):
        return self.connection.execute(sql, parameters).fetchone()


def _session(store, session):
    if (type(session) is not VerifiedWorkspaceSession
            or authorize_session(store.host.identity, session.session_handle) is not session
            or session.client_version != PDI_CLIENT_VERSION_V2):
        fail("incompatible")
    authority = store.authority(session)
    snapshot = store.host.identity.status()
    if (authority["local_workspace_key"] != snapshot["workspace_database_key"]
            or authority["local_person_id"] != snapshot["formal_person_id"]
            or authority["local_account_id"] != snapshot["native_principal_id"]):
        fail("scope_changed")
    return authority


def _same_source(authority, selected):
    if type(authority) is not dict or any(name not in authority for name in _SOURCE_FIELDS):
        raise _Unavailable("inventory_source_unverifiable")
    return all(authority[name] == selected[name] for name in _SOURCE_FIELDS)


def _rows(connection, table, limit):
    if connection.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] > limit:
        raise _Unavailable("inventory_capacity_exceeded")
    return connection.execute("SELECT * FROM " + table).fetchall()


@contextmanager
def _readonly(path, *, stable=False):
    path = Path(path)
    if not path.is_file():
        raise _Unavailable("inventory_storage_missing")
    connection = sqlite3.connect(sqlite_file_uri(path) + "?mode=ro", uri=True, timeout=3, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        version = connection.execute("PRAGMA data_version").fetchone()[0]
        connection.execute("BEGIN")
        yield connection
        connection.execute("ROLLBACK")
        if stable and connection.execute("PRAGMA data_version").fetchone()[0] != version:
            raise _Unavailable("inventory_changed")
    finally:
        connection.close()


@contextmanager
def _core(store, *, stable=False):
    state = getattr(getattr(store.host, "app", None), "runtime_state", None)
    if state is not None:
        config, path = state.config, state._database.path
    else:
        config = RuntimeStateConfigStore().load()
        if not Path(config.data_directory).is_absolute():
            config = config.model_copy(update={"data_directory": str(store.database.path.parent / config.data_directory)})
        path = RuntimeStateConfigStore.database_path(config)
    with _readonly(path, stable=stable) as connection:
        version = connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
        if version is None or version[0] != str(RUNTIME_STATE_SCHEMA_VERSION):
            raise _Unavailable("inventory_schema_unverifiable")
        validate_runtime_state_schema(connection)
        codec = PayloadCodec(config.compression_threshold_bytes)
        yield connection, SQLiteRunRepository(_ReadPort(connection), codec), codec


def _payload(row, codec, prefix="payload"):
    return checked_payload(row, codec, prefix)


def _accepted(store, row, authority, repository, connection, codec):
    if row["run_id"] is None or row["origin_route_version"] is not None:
        fail("ack_reference_invalid")
    source = store._source(row, json.loads(row["binding_json"]))
    source.require_recipient(store.host.identity.status(), authority)
    raw = connection.execute("SELECT * FROM runs WHERE run_id=?", (source.run_id,)).fetchone()
    if raw is None:
        fail("ack_reference_invalid")
    _payload(raw, codec)
    record = repository.get(source.run_id)
    fresh = store.source_for_event(record.root_event, inspect_only=True)
    event_row = connection.execute("SELECT * FROM inbound_events WHERE event_id=?", (record.root_event.event_id,)).fetchone()
    if (fresh is None or fresh.run_id != source.run_id or str(record.state.run_id) != source.run_id
            or fresh.binding != source.binding or fresh.authority != source.authority
            or event_row is None or event_row["run_id"] != source.run_id
            or event_row["deduplication_key"] != record.root_event.deduplication_key
            or InboundEvent.model_validate(_payload(event_row, codec)) != record.root_event):
        fail("ack_reference_invalid")
    return source


def pending_v2_acknowledgements(store, session, limit=40):
    """Return exact old IDs with original Core acceptance, including old epochs."""
    if type(limit) is not int or not 1 <= limit <= 40:
        fail("request_invalid")
    with store.host.identity.authenticated_operation():
        authority = _session(store, session)
        with store.database.transaction(write=False) as db:
            rows = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND origin_route_version IS NULL "
                "AND run_id IS NOT NULL AND delivery_acknowledged=0 ORDER BY rowid LIMIT ?",
                (store.source_key(authority), MAX_ASSOCIATIONS + 1)).fetchall()
        if len(rows) > MAX_ASSOCIATIONS:
            fail("legacy_inventory_unverifiable")
        try:
            with _core(store) as (connection, repository, codec):
                result = [_accepted(store, row, authority, repository, connection, codec).incoming["event_id"] for row in rows[:limit]]
        except _Unavailable:
            fail("legacy_inventory_unverifiable")
        _session(store, session)
        return result


def settle_v2_acknowledgements(store, session, event_ids):
    """Persist only the original Host-confirmed subset; never submit an input."""
    if (type(event_ids) is not list or not 1 <= len(event_ids) <= 40
            or any(type(value) is not str or not 1 <= len(value) <= 256 for value in event_ids)
            or len(set(event_ids)) != len(event_ids)):
        fail("request_invalid")
    for event_id in event_ids:
        identifier(event_id)
    with store.host.identity.authenticated_operation():
        authority = _session(store, session)
        key = store.source_key(authority)
        try:
            with _core(store) as (connection, repository, codec):
                with store.database.transaction(write=False) as db:
                    rows = [db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                        (key, event_id)).fetchone() for event_id in event_ids]
                for row in rows:
                    if row is None:
                        fail("ack_reference_invalid")
                    _accepted(store, row, authority, repository, connection, codec)
                # The original source validator owns its own read transaction.
                # Recheck its immutable rows before the one atomic ACK write.
                names = ("source_key", "event_id", "run_id", "binding_json", "authority_json", "incoming_json",
                    "event_sha256", "origin_route_version", "input_sha256")
                with store.database.transaction() as db:
                    for event_id, original in zip(event_ids, rows):
                        row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?", (key, event_id)).fetchone()
                        if row is None or any(row[name] != original[name] for name in names):
                            fail("ack_reference_invalid")
                    _session(store, session)
                    for event_id in event_ids:
                        db.execute("UPDATE mobile_workspace_admissions SET delivery_acknowledged=1 WHERE source_key=? AND event_id=?", (key, event_id))
        except _Unavailable:
            fail("legacy_inventory_unverifiable")
    return list(event_ids)


def _producers(store, owner):
    try:
        if (owner is None or owner.formal_host is not store.host or owner.app is not store.host.app
                or not owner._configuration_active or owner._close_failed or owner._runtime_cleanup_unknown):
            return None
        executor = owner.app.capability_executor.health()
        queue = owner.call_queue.physical_demand()
        core = owner.app.llm_core_runtime
        tasks = core.queue_manager.stats(blocked_after_seconds=core.runtime_config.blocked_task_seconds)
        values = (executor["active_executions"], executor["abandoned_running_executions"],
            executor["late_trace_failures"], core.physical_execution_active_count(),
            len(core._task_ownership), core._active_workers, core._input_queue.qsize(), core._output_queue.qsize(),
            tasks["queued"], tasks["running"], len(core._task_cancellations),
            queue["physical_call_count"], queue["waiting_call_count"], store.host.formal_execution_active_count(),
            int(core._mobile_publication_cleanup_unknown))
        if any(type(value) is not int or value < 0 for value in values):
            return None
        return values
    except Exception:
        return None


@contextmanager
def _inventory_fence(store, owner):
    """Use original admission/publication locks; never wait while pinning auth."""
    app = store.host.app
    if app is None:
        if owner is not None:
            raise _Unavailable("inventory_owner_unverifiable")
        yield None
        return
    if owner is None or owner.app is not app or owner.formal_host is not store.host:
        raise _Unavailable("inventory_owner_unverifiable")
    runtime = app.runtime
    core = getattr(app, "llm_core_runtime", None)
    with ExitStack() as stack:
        def lock(value):
            if value is None or not value.acquire(blocking=False):
                raise _Unavailable("inventory_fence_busy")
            stack.callback(value.release)
        lock(runtime._lock)
        if core is not None:
            lock(core._lifecycle_lock)
        coordinator = runtime._coordinator
        if coordinator is not None:
            lock(coordinator._condition)
        lock(runtime._response_publish_lock)
        # Logical completion cannot stand in for a returned model/tool worker.
        # Missing original physical ownership ports leaves accepted work unknown.
        physical = (getattr(getattr(app, "capability_executor", None), "_lock", None),
            getattr(core, "_physical_tasks_lock", None), getattr(getattr(owner, "call_queue", None), "_condition", None),
            getattr(core, "_worker_lock", None), getattr(getattr(core, "queue_manager", None), "_lock", None),
            getattr(core, "_task_cancellations_lock", None),
            getattr(store.host, "_formal_activity_lock", None))
        producers = None
        if all(value is not None for value in physical):
            for value in physical:
                lock(value)
            producers = _producers(store, owner)
            if coordinator is not None and (coordinator.active_count or coordinator.queued_count):
                producers = (1,)
        yield producers


def _inspect_core(store, session, admissions, reader, reasons, counts, *, stack, gateway, binding_connection, snapshot):
    proofs, verified_feedback = {}, set()
    admitted = {row["run_id"]: row for row in admissions if row["run_id"] is not None}
    for item in reader.relevant():
        kind, key, _, flag = item
        pending = False
        def debt(code):
            nonlocal pending
            reasons.add(code)
            pending = True
        if kind == "wb_binding":
            row = reader.row("workbench_bindings", key, schema="legacy_wb")
            local = row["local_task_id"]
            value = json.loads(row["binding_json"])
            owner_id = value["request"]["owner_run_id"]
            owner = reader.records.get(owner_id)
            counts["workbench_bindings"] += 1
            proof = None
            reader.budget.candidate(sum(len(value.encode("utf-8")) for value in tuple(row) if isinstance(value, str)) + 2048)
            if (row["person_id"] != store.host.scope.person_id or row["workspace_id"] != store.host.scope.workspace_id
                    or owner is None or digest(owner.root_event.model_dump(mode="json")) != value["owner_event_sha256"]):
                reasons.add("workbench_binding_unverifiable")
            elif gateway is not None:
                source = store.source_for_event(owner.root_event, inspect_only=True)
                if source is not None:
                    proof = stack.enter_context(gateway.readonly_source_task_release(source, local,
                        core_connection=reader.connection, binding_connection=binding_connection))
                    if proof is not None:
                        proof.require_source(source)
            if not row["acknowledged"] or not row["execution_ref"] or not row["report_json"]:
                reasons.add("workbench_feedback_pending")
            if proof is None:
                reasons.add("workbench_settlement_unverifiable")
            else:
                verified_feedback.add(proof.feedback_run_id)
            proofs[local] = proof
            continue
        if kind == "wb_abandoned":
            counts["workbench_abandoned"] += 1
            debt("workbench_abandoned_requires_review")
        elif kind == "wb_feedback":
            row = reader.row("workbench_feedback_runs", key, schema="legacy_wb")
            record = reader.records.get(row["run_id"])
            if (record is None or reader.event_runs.get(row["event_id"]) != row["run_id"]
                    or digest(record.root_event.model_dump(mode="json")) != row["event_sha256"]):
                debt("workbench_feedback_unverifiable")
        elif kind == "node":
            counts["related_runs"] += 1
            record = reader.records.get(key)
            if record is None:
                debt("related_run_missing")
            else:
                if reader.is_seed(record) and key not in admitted and key not in verified_feedback:
                    debt("orphan_core_admission")
                if record.state.status.value not in _TERMINAL:
                    debt("run_not_terminal")
                if record.state.pending_interaction is not None:
                    debt("interaction_pending")
                if record.terminal_response_intent is not None:
                    debt("terminal_response_pending")
                if record.execution_lease_id is not None:
                    debt("run_lease_active")
                n, low, high = reader.execute("SELECT COUNT(*),MIN(sequence),MAX(sequence) FROM response_outbox INDEXED BY idx_response_outbox_run WHERE run_id=?", (key,)).fetchone()
                if record.next_response_sequence != n + 1 or n and (low != 1 or high != n):
                    debt("outbox_history_missing")
        elif kind == "quarantine":
            debt("run_quarantined")
        else:
            table = {"agent": "agent_sessions", "tool": "tool_executions", "response": "response_outbox", "task": "agent_tasks",
                "thread": "logical_work_threads", "thread_outbox": "logical_work_thread_outbox", "child": "logical_work_thread_child_work",
                "intent": "outbound_intents", "grant": "capability_invocation_grants", "scheduled": "scheduled_tasks"}[kind]
            row = reader.row(table, key)
            if kind == "agent":
                agent = reader.decode(table, row)
                if row["lease_id"] is not None or agent.pending is not None or agent.pending_tool_result_deliveries:
                    debt("agent_producer_pending")
            elif kind == "tool":
                counts["tool_executions"] += 1
                _, result = reader.decode(table, row)
                if row["status"] != "completed" or result is None:
                    debt("tool_execution_pending")
                elif result.status.value not in {"succeeded", "failed", "denied", "skipped"} or row["effect_stage"] not in {"not_applicable", "receipt_recorded", "result_recorded"}:
                    debt("tool_execution_requires_review")
            elif kind == "response":
                counts["responses"] += 1
                if not flag:
                    debt("orphan_response")
                if row["status"] != "delivered":
                    debt("outbox_" + row["status"])
                elif row["sent_at"] is None or row["lease_id"] is not None:
                    debt("outbox_delivery_unverifiable")
            elif kind == "task":
                counts["agent_tasks"] += 1
                if row["status"] == "waiting" or row["feedback_event_id"] is None or row["feedback_accepted_at"] is None:
                    debt("agent_feedback_pending")
                elif reader.event_runs.get(row["feedback_event_id"]) is None:
                    debt("agent_feedback_unverifiable")
                if row["task_kind"] == "workbench_task" and row["task_id"] not in proofs:
                    debt("workbench_inventory_unverifiable")
            elif kind == "thread" and row["state"] != "RELEASED":
                debt("logical_thread_pending")
            elif kind == "thread_outbox" and row["status"] != "acknowledged":
                debt("logical_thread_outbox_pending")
            elif kind == "child" and row["state"] != "terminal":
                debt("logical_child_work_pending")
            elif kind == "intent" and row["status"] != "acked":
                debt("outbound_intent_pending")
            elif kind == "grant" and row["status"] not in {"exhausted", "revoked", "expired"}:
                debt("capability_producer_unverifiable")
            elif kind == "scheduled" and row["status"] not in {"completed", "cancelled"}:
                debt("scheduled_producer_pending")
        if pending:
            reader.budget.candidate()
    for run_id, row in admitted.items():
        record = reader.records.get(run_id)
        if record is None:
            reasons.add("accepted_run_missing")
            continue
        source = store._source(row, json.loads(row["binding_json"]))
        source.require_local_owner(snapshot)
        marker = record.root_event.source.metadata.get("mobile_workspace")
        event_row = reader.execute("SELECT * FROM inbound_events WHERE event_id=?", (record.root_event.event_id,)).fetchone()
        if (source.run_id != run_id or marker != source.binding or digest(source.authority) != source.binding["authority_sha256"]
                or store.source_key(source.authority) != row["source_key"]
                or row["event_sha256"] != digest(record.root_event.model_dump(mode="json"))
                or event_row is None or event_row["run_id"] != run_id or reader.decode("inbound_events", event_row) != record.root_event):
            reasons.add("accepted_run_binding_invalid")
    return counts["related_runs"] != 0


def _report(reasons, counts):
    return {"local_clear": not reasons, "blocked": bool(reasons), "reasons": sorted(reasons), "counts": counts,
        "host_gate_required": True, "activation_ready": False}


@contextmanager
def legacy_inventory_snapshot(store, session, owner=None):
    """Hold original fences through a private capture, not permit publication.

    A caller may publish its capture only after normal context exit. Any exit
    exception invalidates that capture; no version/credential switch occurs here.
    """
    reasons = set()
    counts = dict(admissions=0, unaccepted_admissions=0, ack_debt=0, response_claims=0,
        related_runs=0, responses=0, tool_executions=0, agent_tasks=0, workbench_bindings=0, workbench_abandoned=0)
    yielded = False
    try:
        with store.host.identity.authenticated_operation():
            authority = _session(store, session)
            with _inventory_fence(store, owner) as producers, store.database.lock, _core(store, stable=True) as (connection, repository, codec), ExitStack() as stack:
                snapshot = store.host.identity.status()
                with store.database.transaction(write=False) as db:
                    data_version = db.execute("PRAGMA data_version").fetchone()[0]
                    changes = db.total_changes
                    all_admissions = _rows(db, "mobile_workspace_admissions", MAX_ASSOCIATIONS)
                    claims = _rows(db, "mobile_workspace_response_claims", MAX_RESPONSE_CLAIMS)
                admissions = []
                for row in all_admissions:
                    if row["origin_route_version"] is not None:
                        continue
                    original = json.loads(row["authority_json"])
                    if not _same_source(original, authority):
                        continue
                    admissions.append(row)
                    source = store._source(row, json.loads(row["binding_json"]))
                    source.require_local_owner(snapshot)
                    if store.source_key(authority) != row["source_key"]:
                        reasons.add("legacy_peer_binding_changed")
                    if row["run_id"] is None:
                        counts["unaccepted_admissions"] += 1
                        reasons.add("unaccepted_admission")
                    elif row["delivery_acknowledged"] != 1:
                        counts["ack_debt"] += 1
                        reasons.add("accepted_ack_pending")
                counts["admissions"] = len(admissions)
                for row in claims:
                    if row["source_key"] in {item["source_key"] for item in admissions} or _same_source(json.loads(row["authority_json"]), authority):
                        counts["response_claims"] += 1
                        reasons.add("response_claim_pending")
                gateway, binding_connection, workbench_path = None, None, None
                candidate = store.database.path.parent / "beichen-workbench" / "bindings.sqlite3"
                if candidate.is_file():
                    workbench_path = candidate.resolve()
                    if not workbench_path.is_relative_to(store.database.path.parent.resolve()):
                        raise _Unavailable("inventory_storage_unverifiable")
                    from workbench_beichen_gateway import WorkbenchBeichenGateway
                    existing = store.host.workbench_gateway
                    if (type(existing) is WorkbenchBeichenGateway and existing.formal_host is store.host
                            and existing.application is store.host.app and existing._store.path.resolve() == workbench_path):
                        gateway = existing
                        if not gateway._store._lock.acquire(blocking=False):
                            raise _Unavailable("inventory_fence_busy")
                        stack.callback(gateway._store._lock.release)
                    binding_connection = stack.enter_context(_readonly(workbench_path, stable=True))
                queue = getattr(owner, "call_queue", None)
                coordinator = getattr(getattr(store.host.app, "runtime", None), "_coordinator", None)
                budget = ScanBudget(cancelled=lambda: bool(getattr(queue, "_closed", False) or getattr(coordinator, "_stopping", False)))
                reader = InventoryReader(connection, repository, codec, budget=budget,
                    source_keys={row["source_key"] for row in admissions},
                    admitted_runs={row["run_id"] for row in admissions if row["run_id"] is not None},
                    source_workspace_id=session.source_workspace_id)
                stack.callback(reader.close)
                try:
                    reader.open(workbench_path)
                    reader.validate_history()
                    related = _inspect_core(store, session, admissions, reader, reasons, counts, stack=stack,
                        gateway=gateway, binding_connection=binding_connection, snapshot=snapshot)
                finally:
                    counts.update(reader.metrics())
                if related and producers is None:
                    reasons.add("late_producer_unverifiable")
                elif producers is not None and any(producers):
                    reasons.add("physical_producer_pending")
                with store.database.transaction(write=False) as db:
                    if db.total_changes != changes or db.execute("PRAGMA data_version").fetchone()[0] != data_version:
                        reasons.add("inventory_changed")
                yielded = True
                yield _report(reasons, counts)
                budget.check()
                with store.database.transaction(write=False) as db:
                    if db.total_changes != changes or db.execute("PRAGMA data_version").fetchone()[0] != data_version:
                        raise _Unavailable("inventory_changed")
                _session(store, session)
            _session(store, session)
    except _Unavailable as error:
        if yielded:
            raise
        reasons.add(str(error))
    except (MemoryError, sqlite3.Error) as error:
        if yielded:
            raise
        reasons.add("inventory_resource_exhausted" if isinstance(error, MemoryError) else "inventory_sql_unverifiable")
    except Exception:
        if yielded:
            raise
        reasons.add("inventory_unverifiable")
    if not yielded:
        yield _report(reasons, counts)


def inventory_v2(store, session, *, owner=None):
    """Complete bounded local preflight; never a transferable activation proof."""
    report = None
    try:
        with legacy_inventory_snapshot(store, session, owner) as report:
            pass
        return report
    except Exception as error:
        reasons = set(report["reasons"]) if report is not None else set()
        reasons.add(str(error) if isinstance(error, _Unavailable) else "inventory_unverifiable")
        return _report(reasons, report["counts"] if report is not None else {})
