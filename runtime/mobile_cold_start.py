"""Android-only, explicitly approved abandonment of old unfinished work.

The native process admission proves no local worker has been constructed. Only
the same installation's unfinished runs and exact responses/callbacks are
cancelled or quarantined. This is not ACK, recovery, or deletion of history.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
import uuid

from core.beichen_hub.contracts import HubRunStatus, response_id_for_emission, utc_now
from core.beichen_hub.errors import HUB_STATE_DATABASE_FAILED
from core.beichen_hub.state_store.config import RuntimeStateConfigStore
from core.beichen_hub.state_store.database import create_runtime_state_database
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from core.beichen_hub.agent_tasks.repository import SQLiteAgentTaskRepository
from core.beichen_hub.agent_tasks.service import AgentTaskService
from core.beichen_hub.state_store.logical_work_thread_repository import SQLiteLogicalWorkThreadRepository
from core.beichen_hub.xingshi_graph.codec import PayloadCodec
from xingshi_contracts import XingshiAccessDenied


ABANDONED_REASON = "mobile.restart.task_abandoned"
_ACTIVE = {"queued", "running", "waiting_for_input", "waiting_for_confirmation"}
_PERMIT_KEY = object()
_PAGE_SIZE = 128
_DDL = (
    """CREATE TABLE IF NOT EXISTS mobile_cold_start_abandoned_runs (
        workspace_id TEXT NOT NULL, run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
        original_status TEXT NOT NULL, original_failure_code TEXT,
        reason_code TEXT NOT NULL, unknown_effects INTEGER NOT NULL CHECK(unknown_effects IN (0,1)),
        process_ref TEXT NOT NULL, finalized INTEGER NOT NULL CHECK(finalized IN (0,1)),
        abandoned_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mobile_cold_start_discarded_responses (
        workspace_id TEXT NOT NULL, response_id TEXT PRIMARY KEY REFERENCES response_outbox(response_id),
        run_id TEXT NOT NULL REFERENCES runs(run_id), original_status TEXT NOT NULL,
        discarded_status TEXT NOT NULL CHECK(discarded_status IN ('dead_letter','publication_uncertain')),
        reason_code TEXT NOT NULL, abandoned_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mobile_cold_start_abandoned_agent_tasks (
        workspace_id TEXT NOT NULL, task_id TEXT PRIMARY KEY REFERENCES agent_tasks(task_id),
        owner_run_id TEXT NOT NULL REFERENCES runs(run_id), original_status TEXT NOT NULL,
        reason_code TEXT NOT NULL, unknown_effects INTEGER NOT NULL CHECK(unknown_effects IN (0,1)),
        abandoned_at TEXT NOT NULL)""",
)


class MobileColdStartError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _safe_code(error):
    for code in (getattr(error, "code", None), *error.args[:1]):
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code):
            return code
    return "mobile.restart.cleanup_failed"


class _ColdStartPermit:
    def __init__(self, owner, key):
        if key is not _PERMIT_KEY:
            raise XingshiAccessDenied("mobile.restart.admission_required")
        self.owner = owner

    def require(self, scope, database):
        owner = self.owner
        if (owner._state != "running" or database is not owner.host.database
                or (scope != owner.scope and (owner._namespace_registry is None
                    or scope not in owner._data_scopes))):
            raise XingshiAccessDenied("mobile.restart.admission_mismatch")
        owner._assert_live()


def require_cold_start_permit(startup, scope, database):
    if type(startup) is not _ColdStartPermit:
        raise XingshiAccessDenied("mobile.restart.admission_required")
    startup.require(scope, database)


def cold_start_namespace_scopes(startup, scope, database):
    """Only the native-verified DATA scopes of this admitted installation."""
    require_cold_start_permit(startup, scope, database)
    owner = startup.owner
    if owner._namespace_registry is None:
        return None
    if scope not in owner._data_scopes:
        raise XingshiAccessDenied("mobile.restart.data_scope_mismatch")
    return owner._data_scopes


def _matches_local_outbound_terminal(record, runs, expected):
    from core.beichen_hub.outbound_event_policy import trusted_outbound_terminal_identity
    from core.beichen_hub.state_store.outbound import SQLiteOutboundIntentRepository
    from mobile_conversation_routes import CONNECTOR, INSTANCE

    event = record.root_event
    identity = trusted_outbound_terminal_identity(event)
    if (identity is None or identity.owner_id != expected["owner_id"]
            or identity.principal_id != expected["principal_id"]
            or identity.workspace_id != expected["workspace_id"]
            or identity.origin_session_id != expected["desktop_session_id"]):
        return False
    marker = event.metadata["outbound_terminal"]
    intent = SQLiteOutboundIntentRepository(runs._database, runs._codec).inspect(marker["intent_id"])
    if (intent is None or intent.intent_id != marker["intent_id"]
            or intent.terminal_revision != marker["terminal_revision"]
            or (intent.owner_id, intent.principal_id) != identity.outbound_scope
            or (intent.connector_id, intent.connector_instance) != (CONNECTOR, INSTANCE)
            or intent.physical_target != {"session_id": identity.origin_session_id,
                "workspace_id": identity.workspace_id, "origin_session_id": identity.origin_session_id}
            or not intent.origin_run_id or intent.origin_run_id == record.state.run_id):
        return False
    data = event.payload.data
    if (data.get("status") != intent.status.value or data.get("route_label") != intent.route_label
            or data.get("error_code") != intent.error_code or data.get("partial_delivery") != intent.partial_delivery
            or data.get("message_summary") != intent.message_summary):
        return False
    return (record.state.inbound_event_id == event.event_id
            and runs.find_by_deduplication_key(event.deduplication_key) == record)


def _record_scope(formal_host, record, runs=None):
    event = record.root_event
    expected = formal_host.governance.trusted_host_scope(event.session.session_id)
    actual = event.source.metadata.get("beichen_trusted_host_scope")
    fields = ("owner_id", "principal_id", "workspace_id", "desktop_session_id")
    if (isinstance(actual, dict) and all(actual.get(key) == expected[key] for key in fields)
            and type(actual.get("desktop_worker_generation")) is int
            and actual["desktop_worker_generation"] >= 1):
        return
    # The original internal scheduler deliberately has no native-user stamp.
    # Its run must instead match a durable occurrence in this installation DB.
    if actual is None and runs is not None and event.source.adapter == "beichen_internal":
        if event.source.instance_id == "outbound_messaging":
            matched = _matches_local_outbound_terminal(record, runs, expected)
        else:
            from core.beichen_hub.scheduling.repository import SQLiteScheduleRepository
            from mobile_automatic_tasks import match_original_automatic_run
            schedules = SQLiteScheduleRepository(runs._database, runs._codec)
            matched = match_original_automatic_run(schedules, runs, record) is not None
        if matched:
            return
    raise XingshiAccessDenied("mobile.restart.run_scope_mismatch")


class _ReadonlyRunDatabase:
    def __init__(self, connection):
        self.connection = connection

    def read_one(self, statement, parameters=()):
        return self.connection.execute(statement, parameters).fetchone()


def read_cold_start_runtime_record(root, formal_host, connection, run_id):
    """Exact current-authorized audit metadata; no schema writes or workers.

    The caller supplies an already open query-only original-runtime connection.
    A missing audit returns None. Any conflicting audit fails closed. The IDs
    returned here are exclusions for this old abandoned run, never global ACKs.
    """
    root, scope = Path(root).resolve(), formal_host.scope
    with formal_host.identity.authenticated_operation():
        formal_host.identity.authorize(scope, action="mobile.restart.audit.read")
        if formal_host.database.path.parent.resolve() != root or formal_host._closed:
            raise MobileColdStartError("mobile.restart.storage_scope_mismatch")
        config = RuntimeStateConfigStore().load()
        directory = Path(config.data_directory)
        directory = directory if directory.is_absolute() else root / directory
        config = config.model_copy(update={"data_directory": str(directory.resolve())})
        expected = RuntimeStateConfigStore.database_path(config).resolve()
        files = {row[1]: row[2] for row in connection.execute("PRAGMA database_list")}
        if (not expected.is_relative_to(root) or not files.get("main")
                or not expected.samefile(files["main"])
                or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
            raise MobileColdStartError("mobile.restart.readonly_connection_required")
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_cold_start_abandoned_runs'").fetchone() is None:
            return None
        row = connection.execute("SELECT * FROM mobile_cold_start_abandoned_runs WHERE workspace_id=? AND run_id=?",
            (scope.workspace_id, run_id)).fetchone()
        if row is None:
            return None
        audit = dict(row)
        if (audit["finalized"] != 1 or audit["reason_code"] != ABANDONED_REASON
                or audit["unknown_effects"] != 1):
            raise MobileColdStartError("mobile.restart.audit_not_finalized")
        codec = PayloadCodec(config.compression_threshold_bytes, corrupted_code=HUB_STATE_DATABASE_FAILED,
            corrupted_message="Stored Beichen runtime state is corrupted.")
        runs = SQLiteRunRepository(_ReadonlyRunDatabase(connection), codec)
        record = runs.get(run_id)
        _record_scope(formal_host, record, runs)
        current = record.state.status.value
        if record.terminal_response_intent is not None:
            intent = record.terminal_response_intent
            response_id = str(response_id_for_emission(record.state.run_id, intent.emission_key))
            if connection.execute("SELECT 1 FROM response_outbox WHERE response_id=? AND run_id=? AND emission_key=? AND status IN ('delivered','dead_letter','publication_uncertain')",
                    (response_id, run_id, intent.emission_key)).fetchone() is None:
                raise MobileColdStartError("mobile.restart.unfinished_intent_remaining")
        if (audit["original_status"] in _ACTIVE and (
                current != "cancelled" or record.state.cancellation_reason != ABANDONED_REASON)) or (
                audit["original_status"] not in _ACTIVE and current != audit["original_status"]):
            raise MobileColdStartError("mobile.restart.run_audit_conflict")
        if record.state.failure_code != audit["original_failure_code"]:
            raise MobileColdStartError("mobile.restart.failure_history_changed")
        responses = connection.execute("""SELECT c.*,o.run_id AS current_run_id,o.status AS current_status,
            o.last_error_code,o.publication_started_at,o.consumer_id,o.lease_id,o.lease_expires_at
            FROM mobile_cold_start_discarded_responses c JOIN response_outbox o ON o.response_id=c.response_id
            WHERE c.workspace_id=? AND c.run_id=? ORDER BY c.response_id LIMIT 129""", (scope.workspace_id, run_id)).fetchall()
        tasks = connection.execute("""SELECT c.*,a.owner_run_id AS current_run_id,a.status AS current_status,a.failure_summary
            FROM mobile_cold_start_abandoned_agent_tasks c JOIN agent_tasks a ON a.task_id=c.task_id
            WHERE c.workspace_id=? AND c.owner_run_id=? ORDER BY c.task_id LIMIT 129""", (scope.workspace_id, run_id)).fetchall()
        tools = connection.execute("SELECT execution_id,tool_call_id,status FROM tool_executions WHERE run_id=? AND status IN ('reserved','uncertain','confirmation_required') ORDER BY execution_id LIMIT 129", (run_id,)).fetchall()
        if max(len(responses), len(tasks), len(tools)) > _PAGE_SIZE:
            raise MobileColdStartError("mobile.restart.audit_page_exceeded")
        for item in responses:
            expected_state = "dead_letter" if item["publication_started_at"] is None else "publication_uncertain"
            if (item["current_run_id"] != run_id or item["original_status"] not in {"pending", "leased"}
                    or item["reason_code"] != ABANDONED_REASON or item["last_error_code"] != ABANDONED_REASON
                    or item["discarded_status"] != expected_state or item["current_status"] != expected_state
                    or any(item[key] is not None for key in ("consumer_id", "lease_id", "lease_expires_at"))):
                raise MobileColdStartError("mobile.restart.response_audit_conflict")
        for item in tasks:
            if (item["current_run_id"] != run_id or item["original_status"] != "waiting"
                    or item["current_status"] != "cancelled" or item["reason_code"] != ABANDONED_REASON
                    or item["failure_summary"] != ABANDONED_REASON or item["unknown_effects"] != 1):
                raise MobileColdStartError("mobile.restart.task_audit_conflict")
        formal_host.identity.authorize(scope, action="mobile.restart.audit.read")
        return {"run_id": str(run_id), "workspace_id": scope.workspace_id, "verified": True,
            "current_status": current, "reason_code": ABANDONED_REASON, "unknown_effects": True,
            "original_status": audit["original_status"], "original_failure_code": audit["original_failure_code"],
            "responses": [{"response_id": item["response_id"], "status": item["current_status"]} for item in responses],
            "agent_tasks": [{"task_id": item["task_id"], "status": item["current_status"]} for item in tasks],
            "tool_executions": [dict(item) for item in tools]}


class MobileColdStart:
    """Private one-shot cleanup, gated by the real native process singleton."""

    def __init__(self, root: Path, formal_host, *, process_admission):
        self.root = Path(root).resolve()
        self.host = formal_host
        self.identity, self.scope = formal_host.identity, formal_host.scope
        self.process_admission = process_admission
        self._namespace_registry = getattr(formal_host, "namespace_registry", None)
        self._data_scopes = (self.scope,)
        self._data_views = {}
        self._state = "created"
        self._process_ref = "android-cold-" + uuid.uuid4().hex
        self._permit = _ColdStartPermit(self, _PERMIT_KEY)
        self._summary = None
        self._runtime_database = None
        self._runtime_runs = None
        self._accepted_reproof = None
        if (type(process_admission) is bool or any(not callable(getattr(process_admission, name, None))
                for name in ("authorize", "complete", "fail"))):
            raise MobileColdStartError("mobile.restart.admission_required")
        try:
            if self._namespace_registry is not None:
                self._data_scopes = tuple(formal_host.cognition_scopes)
            self._assert_live()
        except BaseException as error:
            self._state = "failed"
            process_admission.fail(_safe_code(error))
            raise

    def _assert_live(self):
        host = self.host
        if (host.identity is not self.identity or host.scope != self.scope
                or host.database.path.parent.resolve() != self.root or host._closed
                or host.app is not None or host._formal_kernel is not None
                or host._formal_coordinator is not None):
            raise MobileColdStartError("mobile.restart.runtime_already_constructed")
        self.identity.authorize(self.scope, action="mobile.restart.abandon")
        if self.process_admission.authorize(self.identity, self.scope, self.root) is not None:
            raise MobileColdStartError("mobile.restart.admission_invalid")
        if getattr(host, "namespace_registry", None) is not self._namespace_registry:
            raise MobileColdStartError("mobile.restart.namespace_changed")
        if self._namespace_registry is not None:
            self._assert_namespace()

    def _assert_namespace(self):
        from mobile_xingshi_namespace import (
            MobileXingshiNamespaceRegistry, NamespaceMemoryStore, verify_history_quarantine,
        )
        from xingshi_contracts import AuthenticatedXingshiScope

        registry, host = self._namespace_registry, self.host
        if (type(registry) is not MobileXingshiNamespaceRegistry
                or registry.identity is not self.identity or registry.target_scope != self.scope
                or not 1 <= len(self._data_scopes) <= 65
                or type(registry.scopes) is not tuple or type(host.cognition_scopes) is not tuple
                or any(type(scope) is not AuthenticatedXingshiScope for scope in self._data_scopes)
                or tuple(registry.scopes) != self._data_scopes
                or tuple(host.cognition_scopes) != self._data_scopes
                or host.cognition_scope != registry.write_scope
                or type(host.memory) is not NamespaceMemoryStore
                or host.memory.registry is not registry or host.memory.database is not host.database):
            raise MobileColdStartError("mobile.restart.namespace_binding_mismatch")
        registry.require_active()
        if registry.binding != registry.certificate["binding"]:
            raise MobileColdStartError("mobile.restart.namespace_binding_mismatch")
        expected = {(item["workspace_id"], item["source_scope_id"])
                    for item in registry.binding["historical_scopes"]}
        expected.add((registry.binding["write_workspace_id"], self.scope.source_scope_id))
        if (len({scope.workspace_id for scope in self._data_scopes}) != len(self._data_scopes)
                or {(scope.workspace_id, scope.source_scope_id) for scope in self._data_scopes} != expected
                or any((scope.person_id, scope.auth_session_id, scope.auth_generation)
                       != (self.scope.person_id, self.scope.auth_session_id, self.scope.auth_generation)
                       for scope in self._data_scopes)):
            raise MobileColdStartError("mobile.restart.namespace_binding_mismatch")
        database = host.database
        with database.lock:
            if database._closed:
                raise MobileColdStartError("mobile.restart.storage_closed")
            # The caller may already own this database's transaction. Keep its
            # boundary intact while reading the same protected connection.
            verify_history_quarantine(database._connection, "formal")
        for scope, view in host._cognition_views.items():
            if scope not in self._data_scopes:
                raise MobileColdStartError("mobile.restart.namespace_binding_mismatch")
            self._assert_data_view(scope, view)
        for scope, view in self._data_views.items():
            if host._cognition_views.get(scope) is not view:
                raise MobileColdStartError("mobile.restart.namespace_changed")

    def _assert_data_view(self, scope, view):
        from mobile_xingshi_namespace import NamespaceFormalHostView

        if (type(view) is not NamespaceFormalHostView or view.original_host is not self.host
                or view.identity is not self.identity or view.database is not self.host.database
                or view.memory is not self.host.memory or view.scope != scope
                or view.namespace_registry is not self._namespace_registry
                or view._business_lock is not self.host._business_lock
                or view._closed or view.app is not None or view._formal_kernel is not None
                or view._formal_coordinator is not None or view._formal_automatic is not None
                or getattr(view, "_automatic_driver", None) is not None
                or getattr(view, "_app_binding", None) is not None):
            raise MobileColdStartError("mobile.restart.runtime_already_constructed")

    def _data_view(self, scope):
        self._assert_live()
        if self._namespace_registry is None:
            if scope != self.scope:
                raise MobileColdStartError("mobile.restart.data_scope_mismatch")
            return self.host
        if scope not in self._data_scopes:
            raise MobileColdStartError("mobile.restart.data_scope_mismatch")
        view = self.host.cognition_view(scope)
        self._assert_data_view(scope, view)
        previous = self._data_views.setdefault(scope, view)
        if previous is not view:
            raise MobileColdStartError("mobile.restart.namespace_changed")
        return view

    @contextmanager
    def authorized(self):
        with self.identity.authenticated_operation():
            self._assert_live()
            yield
            self._assert_live()

    def validate_record(self, record, business):
        """Old generation may be terminated; it is never adopted for execution."""
        self._assert_live()
        event = record.root_event
        _record_scope(self.host, record, self._runtime_runs)
        if event.source.adapter == "xingshi_formal":
            from mobile_formal_kernel import validate_cold_start_execution
            scope = self.scope
            if self._namespace_registry is not None:
                workspace = event.source.metadata.get("workspace_id")
                scope = next((item for item in self._data_scopes if item.workspace_id == workspace), None)
                if scope is None:
                    raise MobileColdStartError("mobile.restart.data_scope_mismatch")
                business = self._data_view(scope).ensure_business()
                with business._transaction(scope, "cold_start_read", write=False) as db:
                    if db.execute("""SELECT 1 FROM mobile_xingshi_restored_ids
                            WHERE (kind='run' AND record_id=?) OR (kind='job' AND record_id=?) LIMIT 1""",
                            (event.source.metadata.get("formal_run_id"),
                             event.source.metadata.get("formal_job_id"))).fetchone():
                        # Skipping a runnable target harness reference would
                        # allow upstream startup to replay historical execution.
                        raise MobileColdStartError("mobile.restart.historical_execution_reference")
            validate_cold_start_execution(business, scope, record, startup=self._permit)
        self._assert_live()

    def _open_runtime_database(self):
        config = RuntimeStateConfigStore().load()
        directory = Path(config.data_directory)
        directory = directory if directory.is_absolute() else self.root / directory
        directory = directory.resolve()
        if not directory.is_relative_to(self.root):
            raise MobileColdStartError("mobile.restart.storage_scope_mismatch")
        config = config.model_copy(update={"data_directory": str(directory)})
        if not RuntimeStateConfigStore.database_path(config).is_relative_to(self.root):
            raise MobileColdStartError("mobile.restart.storage_scope_mismatch")
        database = create_runtime_state_database(config)
        database.start()  # Database/schema only; no runtime service or worker.
        return database, config

    def _clear_harness(self, database, config, business):
        codec = PayloadCodec(config.compression_threshold_bytes,
            corrupted_code=HUB_STATE_DATABASE_FAILED,
            corrupted_message="Stored Beichen runtime state is corrupted.")
        runs = SQLiteRunRepository(database, codec)
        self._runtime_runs = runs
        tasks = AgentTaskService(SQLiteAgentTaskRepository(database), SQLiteLogicalWorkThreadRepository(database))
        from mobile_workspace.cold_reproof import ColdReproofIndex
        with self.authorized():
            self._accepted_reproof = ColdReproofIndex(self, runs)
        with self.authorized(), database.transaction() as db:
            for ddl in _DDL:
                db.execute(ddl)
        counts = {"runs_cancelled": 0, "responses_discarded": 0,
                  "responses_uncertain": 0, "agent_tasks_cancelled": 0, "bindings_abandoned": 0}
        cursor = ""
        while True:
            with self.authorized():
                rows = database.read_all("""SELECT run_id FROM runs r WHERE run_id>? AND (
                    status IN ('queued','running','waiting_for_input','waiting_for_confirmation')
                    OR EXISTS (SELECT 1 FROM response_outbox o WHERE o.run_id=r.run_id AND o.status IN ('pending','leased'))
                    OR EXISTS (SELECT 1 FROM agent_tasks a WHERE a.owner_run_id=r.run_id AND a.status='waiting')
                    OR EXISTS (SELECT 1 FROM mobile_cold_start_abandoned_runs c WHERE c.run_id=r.run_id AND c.finalized=0))
                    ORDER BY run_id LIMIT ?""", (cursor, _PAGE_SIZE))
            if not rows:
                break
            for row in rows:
                run_id = str(row["run_id"])
                with self.authorized():
                    record = runs.get(run_id)
                    self._accepted_reproof.consider(record)
                self.validate_record(record, business)
                if not self._accepted_reproof.contains(record):
                    self._abandon_run(database, runs, tasks, record, counts)
                cursor = run_id
        # A failed run's unqueued terminal intent is also an undelivered response.
        # Scan in bounded pages, modifying only actual intents, never failed history.
        cursor = ""
        while True:
            with self.authorized():
                rows = database.read_all("SELECT run_id FROM runs WHERE status IN ('failed','timed_out') AND run_id>? ORDER BY run_id LIMIT ?", (cursor, _PAGE_SIZE))
            if not rows:
                break
            for row in rows:
                run_id = str(row["run_id"])
                with self.authorized():
                    record = runs.get(run_id)
                if self._unfinished_terminal_intent(database, record):
                    with self.authorized():
                        self._accepted_reproof.consider(record)
                    self.validate_record(record, business)
                    if not self._accepted_reproof.contains(record):
                        self._abandon_run(database, runs, tasks, record, counts)
                cursor = run_id
        from workbench_beichen_gateway import abandon_cold_start_bindings
        path = self.root / "beichen-workbench" / "bindings.sqlite3"
        if path.is_file():
            counts["bindings_abandoned"] = abandon_cold_start_bindings(
                path, self.scope, runs=runs, tasks=tasks, business=business, startup=self._permit)
        with self.authorized():
            for row in database.read_all("SELECT run_id FROM runs WHERE status IN ('queued','running','waiting_for_input','waiting_for_confirmation')"):
                if not self._accepted_reproof.contains(runs.get(row["run_id"])):
                    raise MobileColdStartError("mobile.restart.active_run_remaining")
            for row in database.read_all("SELECT DISTINCT run_id FROM response_outbox WHERE status IN ('pending','leased')"):
                if not self._accepted_reproof.contains(runs.get(row["run_id"])):
                    raise MobileColdStartError("mobile.restart.pending_response_remaining")
            for row in database.read_all("SELECT * FROM agent_tasks WHERE status='waiting'"):
                saved = self._accepted_reproof.report_tasks.get(row["task_id"])
                if (saved is None or tasks.get_task(row["task_id"]) != saved
                        or not self._accepted_reproof.contains(runs.get(row["owner_run_id"]))):
                    raise MobileColdStartError("mobile.restart.waiting_task_remaining")
        return counts

    def _unfinished_terminal_intent(self, database, record):
        intent = record.terminal_response_intent
        if intent is None:
            return False
        expected = str(response_id_for_emission(record.state.run_id, intent.emission_key))
        with self.authorized():
            row = database.read_one("SELECT response_id,run_id,emission_key,status FROM response_outbox WHERE response_id=? OR (run_id=? AND emission_key=?)",
                (expected, record.state.run_id, intent.emission_key))
        if row is None:
            return True
        if (str(row["response_id"]) != expected or str(row["run_id"]) != str(record.state.run_id)
                or row["emission_key"] != intent.emission_key):
            raise MobileColdStartError("mobile.restart.terminal_intent_mismatch")
        if row["status"] not in {"pending", "leased", "delivered", "dead_letter", "publication_uncertain"}:
            raise MobileColdStartError("mobile.restart.response_state_unknown")
        return row["status"] in {"pending", "leased"}

    def _abandon_run(self, database, runs, tasks, record, counts):
        run_id, original_status = str(record.state.run_id), record.state.status.value
        now = utc_now().isoformat()
        with self.authorized(), database.transaction() as db:
            db.execute("INSERT OR IGNORE INTO mobile_cold_start_abandoned_runs VALUES(?,?,?,?,?,?,?,0,?)",
                (self.scope.workspace_id, run_id, original_status, record.state.failure_code,
                 ABANDONED_REASON, 1, self._process_ref, now))
            saved = db.execute("SELECT workspace_id,reason_code FROM mobile_cold_start_abandoned_runs WHERE run_id=?", (run_id,)).fetchone()
            if tuple(saved) != (self.scope.workspace_id, ABANDONED_REASON):
                raise MobileColdStartError("mobile.restart.abandonment_scope_conflict")
        with self.authorized():
            stopped = runs.cancel_if_active(run_id, ABANDONED_REASON)
            if original_status in _ACTIVE:
                if stopped.state.status is not HubRunStatus.CANCELLED:
                    raise MobileColdStartError("mobile.restart.run_changed")
                counts["runs_cancelled"] += 1
            if self._unfinished_terminal_intent(database, stopped):
                state = stopped.state.model_copy(update={"revision": stopped.state.revision + 1, "updated_at": utc_now()})
                runs.replace_state(run_id, expected_revision=stopped.state.revision, state=state)
        with self.authorized(), database.transaction() as db:
            rows = db.execute("SELECT * FROM response_outbox WHERE run_id=? AND status IN ('pending','leased') ORDER BY sequence", (run_id,)).fetchall()
            for row in rows:
                status = "dead_letter" if row["publication_started_at"] is None else "publication_uncertain"
                changed = db.execute("""UPDATE response_outbox SET status=?,consumer_id=NULL,lease_id=NULL,
                    lease_expires_at=NULL,last_error_code=?,updated_at=? WHERE response_id=? AND status=?""",
                    (status, ABANDONED_REASON, now, row["response_id"], row["status"])).rowcount
                if changed != 1:
                    raise MobileColdStartError("mobile.restart.response_changed")
                db.execute("INSERT OR IGNORE INTO mobile_cold_start_discarded_responses VALUES(?,?,?,?,?,?,?)",
                    (self.scope.workspace_id, row["response_id"], run_id, row["status"], status, ABANDONED_REASON, now))
                counts["responses_discarded" if status == "dead_letter" else "responses_uncertain"] += 1
        cursor = ""
        while True:
            with self.authorized():
                ids = database.read_all("SELECT task_id FROM agent_tasks WHERE owner_run_id=? AND status='waiting' AND task_id>? ORDER BY task_id LIMIT ?", (run_id, cursor, _PAGE_SIZE))
            if not ids:
                break
            for row in ids:
                task_id = str(row["task_id"])
                with self.authorized():
                    stopped_task = tasks.cancel_task(task_id, reason=ABANDONED_REASON)
                    if stopped_task.status.value != "cancelled":
                        raise MobileColdStartError("mobile.restart.agent_task_changed")
                    with database.transaction() as db:
                        db.execute("INSERT OR IGNORE INTO mobile_cold_start_abandoned_agent_tasks VALUES(?,?,?,?,?,1,?)",
                            (self.scope.workspace_id, task_id, run_id, "waiting", ABANDONED_REASON, now))
                counts["agent_tasks_cancelled"] += 1
                cursor = task_id
        with self.authorized(), database.transaction() as db:
            db.execute("UPDATE mobile_cold_start_abandoned_runs SET finalized=1 WHERE workspace_id=? AND run_id=?", (self.scope.workspace_id, run_id))

    def _clear_formal(self, business):
        from mobile_formal_coordinator import abandon_cold_start_formal
        if self._namespace_registry is None:
            return abandon_cold_start_formal(self.host, business, startup=self._permit)
        counts = {"jobs_cancelled": 0, "runs_cancelled": 0}
        for scope in self._data_scopes:
            view = self._data_view(scope)
            result = abandon_cold_start_formal(view, view.ensure_business(), startup=self._permit)
            for key, value in result.items():
                counts[key] = counts.get(key, 0) + value
        return counts

    def run(self):
        if self._state == "complete":
            self.identity.authorize(self.scope, action="mobile.restart.completed")
            return json.loads(json.dumps(self._summary))
        if self._state != "created":
            raise MobileColdStartError("mobile.restart.cleanup_not_repeatable")
        self._state = "running"
        database = None
        try:
            self._assert_live()
            business = self.host.ensure_business()
            database, config = self._open_runtime_database()
            self._runtime_database = database
            harness = self._clear_harness(database, config, business)
            formal = self._clear_formal(business)
            from mobile_inspiration_restart import abandon_cold_start_inspiration
            inspiration = abandon_cold_start_inspiration(self.host, startup=self._permit)
            self._assert_live()
            database.stop(checkpoint=False)
            database = None
            summary = {"state": "completed", "reason_code": ABANDONED_REASON,
                "no_retry": True, "unknown_effects_preserved": True,
                "model_requests": 0, "harness": harness, "formal": formal,
                "inspiration": inspiration,
                "coverage": "harness_formal_beichen_workbench_callbacks_and_inspiration",
                "uncovered": ["workbench_persistent_journals"]}
            if self.process_admission.complete(summary) is not None:
                raise MobileColdStartError("mobile.restart.admission_invalid")
            # Ordinary immutable data only. No startup permit survives into work.
            self.host._workspace_cold_report_bindings = {
                task_id: dict(self._accepted_reproof.bindings[task_id])
                for task_id in self._accepted_reproof.report_tasks}
            self._summary, self._state = summary, "complete"
            return json.loads(json.dumps(summary))
        except BaseException as error:
            self._state = "failed"
            code = _safe_code(error)
            try:
                self.process_admission.fail(code)
            finally:
                if database is not None:
                    database.stop(checkpoint=False)
            raise MobileColdStartError(code) from None
        finally:
            self._runtime_database = None
            self._runtime_runs = None
