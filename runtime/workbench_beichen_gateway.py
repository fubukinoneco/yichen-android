"""Android-owned Workbench binding and original Beichen feedback delivery.

Contracts retained from workbench_tools.rs / beichen_workbench_delivery.rs:
freeze exact business arguments, bind a local task before dispatch, preserve
unknown submissions, deliver the original owner-thread feedback, then ACK the
exact Workbench report. New registry tools use direct_submit/status/cancel;
the retained legacy adapter is not registered in the Android model catalog.
This module adds no model, file tool or polling thread.
"""

from __future__ import annotations

from contextlib import closing, contextmanager, ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
import unicodedata
import weakref
from uuid import uuid4

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.beichen_hub.agent_tasks.workbench_delivery import deliver_workbench_feedback
from core.beichen_hub.capabilities.yichen_gateway import _derive_agent_task_name
from core.beichen_hub.contracts import ResponseTextItem, SubmissionResult, canonical_json_hash, response_id_for_emission
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from core.beichen_hub.sidecar_protocol import SidecarHostGatewayError
from core.beichen_hub.state_store import RuntimeStateConfigStore
from core.yichen_llm_workbench.v2.contracts import TaskCancelDisposition
from core.yichen_llm_workbench.v2.standard_port_contracts import (
    StandardTaskCancelResponse, StandardTaskSubmitRequest, StandardTaskSubmitResponse,
    StandardTaskTerminalReportAckResponse, StandardTaskTerminalReportPullResponse,
)
from core.yichen_llm_workbench.v2.terminal_reports import TerminalReport
from mobile_conversation_routes import CONNECTOR, INSTANCE, INTENT_METADATA, MobileConversationRouter
from workbench_failure_diagnostics import feedback_error_code


SUBMIT = "yichen.workbench.task_submit"
CANCEL = "yichen.workbench.task_cancel"
CURRENT_CAPABILITIES = "yichen.capability_registry.current"
_SOURCE_TASK_RELEASE_SEAL = object()


@dataclass(frozen=True)
class WorkspaceSourceTaskRelease:
    """Current issued-owner proof, not a serialized report or a new grant."""
    source_binding_sha256: str
    owner_run_id: str
    feedback_run_id: str
    local_task_id: str
    owner_epoch: str
    _seal: object = field(default=None, repr=False, compare=False)
    _live: list = field(default_factory=list, repr=False, compare=False)
    _current: object = field(default=None, repr=False, compare=False)

    def require_source(self, source):
        if (self._seal is not _SOURCE_TASK_RELEASE_SEAL or self._live != [True]
                or self.owner_run_id != source.run_id
                or self.source_binding_sha256 != canonical_json_hash(source.binding)
                or not callable(self._current) or self._current() is not True):
            raise RuntimeError("workspace.workbench_source_release_unverifiable")

OPERATIONS = frozenset({"yichen.tools.search", "yichen.tools.describe", "yichen.tools.prepare",
    "yichen.tools.invoke", "yichen.workbench.task_bind", "yichen.tasks.get"})
GATEWAY_CAPABILITIES = frozenset({"beichen.yichen.current_capabilities", "beichen.yichen.search_tools", "beichen.yichen.describe_tool",
    "beichen.yichen.invoke_tool", "beichen.yichen.get_task"})
PACKAGE = "yichen.workbench"
REGISTRY_PACKAGE = "yichen.capability_registry"
_CALL = re.compile(r"^call_[0-9a-f]{32}$")
_LOCAL_TASK = re.compile(r"^batk_[0-9a-f]{32}$")


class _AuthenticatedFeedbackApplication:
    """Pin identity before runtime's atomic acceptance, not over post-ACK release."""

    def __init__(self, gateway, owner_run_id):
        self._gateway, self._owner_run_id = gateway, owner_run_id
        self.runtime = self
        self.runtime_state = gateway.application.runtime_state
        self.work_thread_host_control = gateway.application.work_thread_host_control

    def submit_event_with_acceptance(self, event, on_accepted=None, *, continuation_source_run_id=None):
        with self._gateway._authorized_store(self._owner_run_id) as owner:
            feedback = self._gateway._workspace_feedback(owner)
            if feedback is not None:
                purpose = feedback.for_submission(event, self._owner_run_id)
                return self._gateway.application.runtime.submit_workspace_feedback(purpose.event,
                    purpose=purpose, on_accepted=on_accepted,
                    continuation_source_run_id=continuation_source_run_id)
            return self._gateway.application.runtime.submit_event_with_acceptance(event,
                on_accepted=on_accepted, continuation_source_run_id=continuation_source_run_id)
_TTL_MS = 300_000


def workbench_gateway_registrations(registrations, *, gateway=None):
    """Retain the original D0 entry and receipt-bound handlers/guards."""
    selected = tuple(item for item in registrations if item.definition.capability_id in GATEWAY_CAPABILITIES)
    return selected


def _fail(code="yichen.tool_gateway_request_invalid"):
    raise SidecarHostGatewayError(code)


def _copy_json(value, *, maximum=262_144):
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if len(encoded.encode("utf-8")) > maximum:
            _fail()
        return json.loads(encoded)
    except (TypeError, ValueError, UnicodeError):
        _fail()


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _definitions():
    acceptance = {"type": "object", "additionalProperties": False, "required": ["summary", "criteria"],
        "properties": {"summary": {"type": "string", "minLength": 1, "maxLength": 8192},
            "criteria": {"type": "array", "minItems": 1, "maxItems": 256,
                         "items": {"type": "string", "minLength": 1}},
            "forbidden_outcomes": {"type": "array", "maxItems": 256, "items": {"type": "string", "minLength": 1}},
            "output_schema_ref": {"type": ["string", "null"], "maxLength": 192}}}
    schemas = {
        SUBMIT: {"type": "object", "additionalProperties": False, "required": ["goal", "acceptance_contract"],
            "properties": {"goal": {"type": "string", "minLength": 1, "maxLength": 65536},
                "acceptance_contract": acceptance, "context": {"type": "object"},
                "business_input": {"type": "object", "properties": {"target_ref": {"type": "null"}}},
                # Managed asset/file ingress is not integrated on Android yet.
                "task_file_refs": {"type": "array", "maxItems": 0},
                "asset_refs": {"type": "array", "maxItems": 0},
                "short_name": {"type": ["string", "null"], "minLength": 1, "maxLength": 10},
                "related_to_hint": {"type": "string", "maxLength": 512},
                "feedback_prompt": {"type": "string", "maxLength": 2048}}},
        CANCEL: {"type": "object", "additionalProperties": False, "required": ["local_task_id", "reason"],
            "properties": {"local_task_id": {"type": "string", "pattern": _LOCAL_TASK.pattern},
                           "reason": {"type": "string", "minLength": 1, "maxLength": 2048}}},
    }
    names = {SUBMIT: ("Delegate complete task", "Submit a complete independent parent task; its terminal feedback arrives asynchronously."),
             CANCEL: ("Cancel delegated task", "Request cancellation of a bound local task; only later terminal feedback confirms completion.")}
    result = {}
    for tool_id, schema in schemas.items():
        Draft202012Validator.check_schema(schema)
        name, summary = names[tool_id]
        result[tool_id] = {"tool_id": tool_id, "package_id": PACKAGE, "version": "0.1.0",
            "display_name": name, "summary": summary, "input_schema": schema, "output_schema": {"type": "object"},
            "execution_mode": "immediate", "side_effect": "write",
            "risk": "consequential", "confirmation_policy": "not_required"}
    result[CURRENT_CAPABILITIES] = {"tool_id": CURRENT_CAPABILITIES, "package_id": REGISTRY_PACKAGE,
        "version": "0.1.0", "display_name": "Current authorized capabilities",
        "summary": "Ask the YiChen framework for the current authorized capability directory and progressive-disclosure entry points.",
        "input_schema": {"type": "object", "additionalProperties": False}, "output_schema": {"type": "object"},
        "execution_mode": "immediate", "side_effect": "read", "risk": "routine",
        "confirmation_policy": "not_required"}
    return result


class _Bindings:
    """Android-private routing/delivery facts, never a second task executor."""

    def __init__(self, path, scope):
        self.path, self.scope = Path(path), scope
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self.transaction() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS workbench_bindings(
                    person_id TEXT NOT NULL, workspace_id TEXT NOT NULL, local_task_id TEXT NOT NULL,
                    binding_json TEXT NOT NULL, request_json TEXT, host_epoch TEXT, submission_json TEXT,
                    execution_ref TEXT, report_json TEXT, acknowledged INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(person_id,workspace_id,local_task_id));
                CREATE TABLE IF NOT EXISTS workbench_feedback_runs(
                    person_id TEXT NOT NULL,workspace_id TEXT NOT NULL,run_id TEXT NOT NULL,
                    local_task_id TEXT NOT NULL,event_id TEXT NOT NULL,event_sha256 TEXT NOT NULL,
                    PRIMARY KEY(person_id,workspace_id,run_id));
                CREATE TABLE IF NOT EXISTS workbench_abandoned_bindings(
                    person_id TEXT NOT NULL,workspace_id TEXT NOT NULL,local_task_id TEXT NOT NULL,
                    owner_run_id TEXT NOT NULL,original_task_status TEXT NOT NULL,
                    reason_code TEXT NOT NULL,unknown_effects INTEGER NOT NULL CHECK(unknown_effects IN (0,1)),
                    abandoned_at_unix_ms INTEGER NOT NULL,
                    PRIMARY KEY(person_id,workspace_id,local_task_id));
            """)

    @contextmanager
    def transaction(self):
        with self._lock:
            connection = sqlite3.connect(self.path, timeout=3)
            connection.row_factory = sqlite3.Row
            try:
                connection.execute("PRAGMA synchronous=FULL")
                with connection:
                    yield connection
            finally:
                connection.close()

    def get(self, local_task_id):
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM workbench_bindings WHERE person_id=? AND workspace_id=? AND local_task_id=?",
                                     (*self.scope, local_task_id)).fetchone()
            return dict(row) if row else None

    def bind(self, binding):
        encoded, local = _encoded(binding), binding["local_task_id"]
        with self.transaction() as connection:
            existing = connection.execute("SELECT binding_json FROM workbench_bindings WHERE person_id=? AND workspace_id=? AND local_task_id=?",
                                          (*self.scope, local)).fetchone()
            if existing is not None and existing[0] != encoded:
                _fail("beichen.workbench_task_binding_invalid")
            if existing is None:
                connection.execute("INSERT INTO workbench_bindings(person_id,workspace_id,local_task_id,binding_json) VALUES(?,?,?,?)",
                                   (*self.scope, local, encoded))

    def update(self, local, **fields):
        allowed = {"request_json", "host_epoch", "submission_json", "execution_ref", "report_json", "acknowledged"}
        if not fields or set(fields) - allowed:
            raise ValueError("Invalid internal Workbench routing update")
        with self.transaction() as connection:
            changes = ",".join(name + "=?" for name in fields)
            if connection.execute("UPDATE workbench_bindings SET " + changes + " WHERE person_id=? AND workspace_id=? AND local_task_id=?",
                                  (*fields.values(), *self.scope, local)).rowcount != 1:
                _fail("beichen.workbench_task_binding_invalid")

    def pending(self, limit, after):
        with self.transaction() as connection:
            condition = self._pending_condition()
            rows = list(connection.execute(
                "SELECT rowid AS routing_cursor,* FROM workbench_bindings WHERE " + condition + " AND rowid>? ORDER BY rowid LIMIT ?",
                (*self.scope, after, limit)))
            if len(rows) < limit:
                rows.extend(connection.execute(
                    "SELECT rowid AS routing_cursor,* FROM workbench_bindings WHERE " + condition + " AND rowid<=? ORDER BY rowid LIMIT ?",
                    (*self.scope, after, limit - len(rows))))
            return tuple(dict(row) for row in rows)

    def pending_count(self):
        with self.transaction() as connection:
            return connection.execute("SELECT COUNT(*) FROM workbench_bindings WHERE " + self._pending_condition(),
                                      self.scope).fetchone()[0]

    @staticmethod
    def _pending_condition():
        return """person_id=? AND workspace_id=? AND acknowledged=0 AND NOT EXISTS (
            SELECT 1 FROM workbench_abandoned_bindings a WHERE a.person_id=workbench_bindings.person_id
            AND a.workspace_id=workbench_bindings.workspace_id AND a.local_task_id=workbench_bindings.local_task_id)"""

    def abandonment(self, local_task_id):
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM workbench_abandoned_bindings WHERE person_id=? AND workspace_id=? AND local_task_id=?",
                (*self.scope, local_task_id)).fetchone()
            return dict(row) if row is not None else None

    def register_feedback(self, local, submission, event):
        values = (local, str(submission.event_id), canonical_json_hash(event.model_dump(mode="json")))
        with self.transaction() as connection:
            previous = connection.execute("SELECT local_task_id,event_id,event_sha256 FROM workbench_feedback_runs WHERE person_id=? AND workspace_id=? AND run_id=?",
                                          (*self.scope, str(submission.run_id))).fetchone()
            if previous is not None and tuple(previous) != values:
                _fail("beichen.workbench_task_binding_invalid")
            connection.execute("INSERT OR IGNORE INTO workbench_feedback_runs VALUES(?,?,?,?,?,?)",
                               (*self.scope, str(submission.run_id), *values))

    def feedback(self, run_id):
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM workbench_feedback_runs WHERE person_id=? AND workspace_id=? AND run_id=?",
                                     (*self.scope, run_id)).fetchone()
            return dict(row) if row else None

    def feedback_page(self, after, limit):
        with self.transaction() as connection:
            rows = list(connection.execute(
                "SELECT rowid AS feedback_cursor,run_id FROM workbench_feedback_runs "
                "WHERE person_id=? AND workspace_id=? AND rowid>? ORDER BY rowid LIMIT ?",
                (*self.scope, after, limit + 1)))
            return tuple(dict(row) for row in rows[:limit]), len(rows) > limit


def abandon_cold_start_bindings(path, scope, *, runs, tasks, business, startup):
    """Stop only verified old callback routing; retain real report/ACK facts."""
    from mobile_cold_start import ABANDONED_REASON, MobileColdStartError, require_cold_start_permit

    require_cold_start_permit(startup, scope, business.database)
    owner = startup.owner
    if Path(path).resolve() != (owner.root / "beichen-workbench" / "bindings.sqlite3").resolve():
        raise MobileColdStartError("mobile.restart.workbench_storage_mismatch")
    store = _Bindings(path, (scope.person_id, scope.workspace_id))
    after, count = 0, 0
    while True:
        with owner.authorized(), store.transaction() as db:
            rows = db.execute("SELECT rowid AS routing_cursor,* FROM workbench_bindings WHERE " + store._pending_condition()
                + " AND rowid>? ORDER BY rowid LIMIT 128", (*store.scope, after)).fetchall()
        if not rows:
            break
        for row in rows:
            retained = getattr(owner, "_accepted_reproof", None)
            if retained is not None:
                with owner.authorized():
                    retained.consider(runs.get(json.loads(row["binding_json"])["request"]["owner_run_id"]))
            if retained is not None and retained.contains_binding(row):
                after = row["routing_cursor"]
                continue
            binding = json.loads(row["binding_json"])
            run_id = binding["request"]["owner_run_id"]
            with owner.authorized():
                record = runs.get(run_id)
            owner.validate_record(record, business)
            if (binding.get("local_task_id") != row["local_task_id"]
                    or binding.get("session_id") != record.root_event.session.session_id
                    or binding.get("owner_event_sha256") != canonical_json_hash(record.root_event.model_dump(mode="json"))):
                raise MobileColdStartError("mobile.restart.workbench_binding_mismatch")
            with owner.authorized():
                task = tasks.get_task(row["local_task_id"])
                if task is None or task.owner_run_id != run_id:
                    raise MobileColdStartError("mobile.restart.workbench_task_unbound")
                original = task.status.value
                if original == "waiting":
                    task = tasks.cancel_task(task.task_id, reason=ABANDONED_REASON)
                    if task.status.value != "cancelled":
                        raise MobileColdStartError("mobile.restart.workbench_task_changed")
                with store.transaction() as db:
                    current = db.execute("SELECT binding_json,acknowledged FROM workbench_bindings WHERE person_id=? AND workspace_id=? AND local_task_id=?",
                        (*store.scope, row["local_task_id"])).fetchone()
                    if current is None or tuple(current) != (row["binding_json"], 0):
                        raise MobileColdStartError("mobile.restart.workbench_binding_changed")
                    db.execute("INSERT INTO workbench_abandoned_bindings VALUES(?,?,?,?,?,?,1,?)",
                        (*store.scope, row["local_task_id"], run_id, original, ABANDONED_REASON, owner.host.now()))
            count += 1
            after = row["routing_cursor"]
    with owner.authorized():
        with store.transaction() as db:
            remaining = db.execute("SELECT * FROM workbench_bindings WHERE " + store._pending_condition(), store.scope).fetchall()
        for row in remaining:
            retained = getattr(owner, "_accepted_reproof", None)
            if retained is None or not retained.contains_binding(row):
                raise MobileColdStartError("mobile.restart.workbench_binding_remaining")
    return count


class WorkbenchBeichenGateway:
    """Persistent task service, with retained legacy adapter and exact feedback."""

    def __init__(self, data_root, *, workbench, application, formal_host, planning_service=None):
        self.workbench, self.application, self.formal_host = workbench, application, formal_host
        self._readonly_workbench_owner = None
        self._readonly_owner_binding = None
        scope = formal_host.scope
        self._store = _Bindings(Path(data_root).resolve() / "beichen-workbench" / "bindings.sqlite3",
                                (scope.person_id, scope.workspace_id))
        self._definitions = _definitions()
        # Personal planning now has real registry capabilities. Never publish
        # the retired raw planning leaves through this Workbench gateway.
        self._catalog = {"generation": 1, "catalog_hash": canonical_json_hash(self._definitions)}
        self._disclosures, self._preparations = {}, {}
        self._lock, self._pump_lock = threading.RLock(), threading.Lock()
        self._pump_cursor = 0
        self._paused, self._unknown_recoveries = {}, set()
        self._paused_stages = {}

    def _bind_readonly_workbench_owner(self, owner):
        from mobile_workbench_owner import MobileWorkbenchOwner
        if (type(owner) is not MobileWorkbenchOwner or not self._same_readonly_workspace_host(owner.formal_host)
                or owner.scope != self.formal_host.scope or self not in owner._gateways):
            raise RuntimeError("workspace.workbench_source_owner_mismatch")
        self._readonly_workbench_owner = weakref.ref(owner)
        self._readonly_owner_binding = object()

    def _same_readonly_workspace_host(self, host):
        from mobile_formal_host import MobileFormalHost
        return (type(host) is MobileFormalHost and type(self.formal_host) is MobileFormalHost
            and not host._closed and not self.formal_host._closed
            and host.identity is self.formal_host.identity and host.scope == self.formal_host.scope
            and host.database.path.resolve() == self.formal_host.database.path.resolve())

    @contextmanager
    def readonly_source_task_release(self, source, local_task_id, *, core_connection, binding_connection):
        """Observe current retired CAS owners plus the exact durable feedback.

        Neither a journal/FinalLedger-shaped report nor a new process registry
        can replace the current Android issued owner. No recovery, ACK, provider
        input release, session construction or lifecycle mutation is called.
        """
        live = [True]
        try:
            with ExitStack() as stack:
                try:
                    stack.enter_context(self.formal_host.identity.authenticated_operation())
                    proof = self._readonly_source_task_release(source, local_task_id, stack=stack, live=live,
                        core_connection=core_connection, binding_connection=binding_connection)
                except Exception:
                    stack.close()
                    proof = None
                yield proof
                if proof is not None:
                    proof.require_source(source)
        finally:
            live[0] = False

    def _readonly_source_task_release(self, source, local_task_id, *, stack, live, core_connection, binding_connection):
        from mobile_workspace.store import AcceptedWorkspaceSource
        from mobile_workbench import MobileWorkbench
        from mobile_workbench_owner import MobileWorkbenchOwner
        from core.yichen_llm_workbench.v2.contracts import TaskLifecycleState, canonical_sha256
        from core.yichen_llm_workbench.v2.kernel import _kernel_is_issued
        from core.yichen_llm_workbench.v2.task_runtime_kernel import CurrentTaskProductionKernel
        from core.yichen_llm_workbench.v2.task_runtime_state import RuntimeTaskStatus
        from core.yichen_llm_workbench.v2.task_runtime_ports import CurrentTaskPortService
        from core.beichen_hub.agent_tasks.event_factory import build_agent_task_feedback_event
        from core.beichen_hub.agent_tasks.workbench_delivery import feedback_from_task

        def require(condition):
            if not condition:
                raise RuntimeError("workspace.workbench_source_release_unverifiable")

        require(type(source) is AcceptedWorkspaceSource and source._store is not None
            and source._store.host is self.formal_host and self.formal_host.app is self.application
            and source.run_id is not None and source.origin_route_version is None)
        source.require_local_owner(self.formal_host.identity.status())
        for connection, path in ((core_connection, self.application.runtime_state._database.path),
                (binding_connection, self._store.path)):
            require(type(connection) is sqlite3.Connection and connection.in_transaction
                and connection.execute("PRAGMA query_only").fetchone()[0] == 1)
            actual = connection.execute("PRAGMA database_list").fetchone()[2]
            require(Path(actual).resolve() == Path(path).resolve())
        row = binding_connection.execute("SELECT * FROM workbench_bindings WHERE person_id=? AND workspace_id=? AND local_task_id=?",
            (self.formal_host.scope.person_id, self.formal_host.scope.workspace_id, local_task_id)).fetchone()
        require(row is not None and row["acknowledged"] == 1 and row["request_json"] is not None
            and row["report_json"] is not None and row["submission_json"] is not None)
        require(binding_connection.execute("SELECT 1 FROM workbench_abandoned_bindings WHERE person_id=? AND workspace_id=? AND local_task_id=?",
            (self.formal_host.scope.person_id, self.formal_host.scope.workspace_id, local_task_id)).fetchone() is None)
        binding = json.loads(row["binding_json"])
        require(binding["local_task_id"] == local_task_id and binding["request"]["owner_run_id"] == source.run_id)
        request = StandardTaskSubmitRequest.model_validate_json(row["request_json"])
        submission = StandardTaskSubmitResponse.model_validate_json(row["submission_json"])
        report = TerminalReport.model_validate_json(row["report_json"])
        require(submission.admitted and submission.execution_ref == row["execution_ref"] == report.execution_ref
            and request.caller_idempotency_key == binding["caller_idempotency_key"] == submission.caller_idempotency_key
            and request.external_task_ref == binding["external_task_ref"] == report.external_task_ref
            and request.task_port_ref == report.task_port_ref == "port:beichen")
        owner = self._readonly_workbench_owner() if self._readonly_workbench_owner is not None else None
        owner_binding = self._readonly_owner_binding
        require(type(owner) is MobileWorkbenchOwner)
        with ExitStack() as locks:
            def lock(value):
                require(value.acquire(blocking=False))
                locks.callback(value.release)
            lock(owner._operations)
            lock(owner._lock)
            require(self._readonly_owner_binding is owner_binding and owner_binding is not None
                and self._same_readonly_workspace_host(owner.formal_host) and owner.scope == self.formal_host.scope
                and self in owner._gateways and not owner._closed and not owner._revoked and not owner._unknown
                and not owner._shutdown_pending and owner._phase == "running")
            self.formal_host.identity.authorize(owner.scope, action="workbench.source_task_release.read")
            self.formal_host.governance.authorize(self.formal_host.scope, action="workbench.source_task_release.read")
            owner.formal_host.governance.authorize(owner.scope, action="workbench.source_task_release.read")
            runtime = owner._runtime
            require(type(runtime) is MobileWorkbench and runtime.formal_host is owner.formal_host and runtime._active)
            lock(runtime.host._lock)
            kernel = runtime.host._kernel
            require(type(kernel) is CurrentTaskProductionKernel and _kernel_is_issued(kernel)
                and runtime.host._phase == "running" and kernel._phase == "active")
            coordinator, registry = kernel.coordinator, kernel._current_tasks
            lock(coordinator._lock)
            lock(kernel._dispatch_lock)
            lock(registry._lock)
            lock(owner.queue._condition)
            require(row["host_epoch"] == registry.owner_epoch and coordinator.registry is registry
                and coordinator.kernel is kernel and kernel.task_port_service.coordinator is coordinator)
            demand = owner.queue.physical_demand()
            require(demand["physical_call_count"] == demand["waiting_call_count"] == 0)
            candidates = [item for item in coordinator.sessions() if CurrentTaskPortService.execution_ref(item) == report.execution_ref]
            require(len(candidates) == 1)
            session = candidates[0]
            require(session.spec.parent_execution_id is None and session.spec.root_execution_id == session.execution_id
                and session.spec.caller.origin == runtime._origins["beichen"]
                and session.spec.caller.origin.owner.owner_id == source.authority["local_person_id"]
                and session.submission_sha256 == canonical_sha256(request)
                and session.report == report and session.terminal_business_sha256 == report.final_record_sha256)
            family = [item for item in coordinator.sessions() if item.spec.root_execution_id == session.execution_id]
            require(1 <= len(family) <= 4096)
            for member in family:
                lock(member.changed)
                lock(member.owner._lock)
                snapshot = member.owner.snapshot()
                require(coordinator.get(member.execution_id) is member and registry.get(member.execution_id) is member.owner
                    and snapshot.version.owner_epoch == registry.owner_epoch
                    and snapshot.version.execution_id == member.execution_id and snapshot.status is RuntimeTaskStatus.RETIRED
                    and snapshot.terminal_ref is not None and snapshot.open_attempt_count == snapshot.unknown_attempt_count == snapshot.pending_child_count == 0
                    and snapshot.budget_release_ready and not snapshot.accepts_successor_work
                    and member.lifecycle is TaskLifecycleState.TERMINAL and member.done.is_set()
                    and member.future is not None and member.future.done() and member.release_error is None
                    and member.unresolved_parent is None
                    and (member.spec.parent_execution_id is None or member.parent_delivery_complete))
            ack = session.acknowledgements.get(report.report_ref)
            require(ack is not None and ack[0].caller_idempotency_key == "beichen-feedback-ack-" + local_task_id
                and ack[0].report_ref == report.report_ref and ack[0].disposition.value == "accepted"
                and type(ack[1]) is int and ack[1] > 0)
            repository = self.application.runtime_state.run_repository
            def decode_payload(raw):
                value = repository._codec.decode(codec=raw["payload_codec"], payload=bytes(raw["payload"]), sha256=raw["payload_sha256"])
                encoded = repository._codec.encode(value)
                require(encoded.sha256 == raw["payload_sha256"] and encoded.uncompressed_bytes == raw["payload_bytes"])
                return value
            def record(run_id):
                raw = core_connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
                require(raw is not None)
                decode_payload(raw)
                value = repository._decode_available_record(raw)
                require(str(value.state.run_id) == run_id and value.state.status.value == raw["status"]
                    and value.state.status.value in {"completed", "failed", "cancelled", "timed_out"}
                    and value.terminal_response_intent is None and value.state.pending_interaction is None and raw["lease_id"] is None)
                event = core_connection.execute("SELECT * FROM inbound_events WHERE event_id=?", (value.root_event.event_id,)).fetchone()
                require(event is not None and event["run_id"] == run_id
                    and decode_payload(event) == value.root_event.model_dump(mode="json")
                    and event["deduplication_key"] == value.root_event.deduplication_key)
                return value
            original = record(source.run_id)
            fresh = source._store.source_for_event(original.root_event, inspect_only=True)
            require(fresh is not None and fresh.run_id == source.run_id and fresh.binding == source.binding
                and binding["owner_event_sha256"] == canonical_json_hash(original.root_event.model_dump(mode="json"))
                and binding["session_id"] == str(original.root_event.session.session_id))
            task_row = core_connection.execute("SELECT * FROM agent_tasks WHERE task_id=?", (local_task_id,)).fetchone()
            require(task_row is not None)
            task = self.application.runtime_state.agent_task_repository._decode(task_row)
            status = {"completed": "succeeded", "failed": "failed", "blocked": "failed", "cancelled": "cancelled"}[report.terminal_disposition.value]
            summary = "".join(ch for ch in report.result_summary if unicodedata.category(ch) != "Cc" or ch in "\n\t")[:2000]
            require(str(task.owner_run_id) == source.run_id and task.task_kind == "workbench_task"
                and task.status.value == status and task.terminal_disposition == report.terminal_disposition.value
                and task.business_target_ref == binding["request"]["business_target_ref"]
                and task.result_summary == (summary if status == "succeeded" else None)
                and task.failure_summary == (None if status == "succeeded" else summary)
                and task.logical_work_thread_ref is not None
                and task.logical_work_thread_ref.model_dump(mode="json") == binding["request"]["logical_work_thread_ref"]
                and task.feedback_accepted_at is not None and task.finished_at is not None
                and int(task.finished_at.timestamp() * 1000) == report.finalized_at_unix_ms)
            callbacks = binding_connection.execute("SELECT * FROM workbench_feedback_runs WHERE person_id=? AND workspace_id=? AND local_task_id=?",
                (self.formal_host.scope.person_id, self.formal_host.scope.workspace_id, local_task_id)).fetchall()
            require(len(callbacks) == 1 and callbacks[0]["event_id"] == str(task.feedback_event_id))
            callback = record(callbacks[0]["run_id"])
            event = callback.root_event
            root = original.root_event
            feedback = feedback_from_task(task).model_copy(update={"conversation_context": {
                "source_adapter": root.source.adapter[:128], "source_instance": (root.source.instance_id or "")[:128],
                "source_module": (root.source.module_id or "")[:128], "session_scope": root.session.scope.value[:64],
                "session_external_id": (root.session.external_id or "")[:256],
                "actor_display_name": (root.actor.display_name or "")[:128], "actor_external_id": (root.actor.external_id or "")[:256]}})
            expected = build_agent_task_feedback_event(feedback, session=root.session, execution=root.execution, context_event=root)
            require(str(event.event_id) == str(task.feedback_event_id)
                and canonical_json_hash(event.model_dump(mode="json")) == callbacks[0]["event_sha256"]
                and event.payload == expected.payload and event.metadata == expected.metadata
                and event.deduplication_key == expected.deduplication_key and event.occurred_at == expected.occurred_at
                and event.reply_target is None and event.source == original.root_event.source
                and event.actor == original.root_event.actor and event.session == original.root_event.session
                and event.execution == expected.execution)
            run_ids = (source.run_id, str(callback.state.run_id))
            for run_id in run_ids:
                link = core_connection.execute("SELECT * FROM logical_work_thread_runs WHERE run_id=?", (run_id,)).fetchone()
                require(link is not None and (link["thread_id"], link["thread_generation"]) == (task.logical_work_thread_ref.thread_id, task.logical_work_thread_ref.generation))
                tools = core_connection.execute("SELECT * FROM tool_executions WHERE run_id=?", (run_id,)).fetchall()
                require(not self.application.runtime_state.tool_executions._decode_release_blockers(tools))
                outputs = core_connection.execute("SELECT * FROM response_outbox WHERE run_id=?", (run_id,)).fetchall()
                for output in outputs:
                    decode_payload(output)
                    response = self.application.runtime_state.response_outbox._decode_response(output)
                    require(output["status"] == "delivered" and output["sent_at"] is not None and output["lease_id"] is None
                        and str(response.run_id) == run_id and response.reply_target == original.root_event.reply_target)
                intents = core_connection.execute("SELECT * FROM outbound_intents WHERE origin_run_id=?", (run_id,)).fetchall()
                for intent in intents:
                    decode_payload(intent)
                    value = self.application.runtime_state.outbound_intents._decode(intent)
                    require(value.status.value == "acked" and value.owner_id == source.authority["local_person_id"]
                        and value.principal_id == source.authority["local_account_id"])
            def current():
                return (self._same_readonly_workspace_host(owner.formal_host)
                    and self._readonly_workbench_owner() is owner and self._readonly_owner_binding is owner_binding
                    and self.formal_host.app is self.application and self in owner._gateways
                    and owner._runtime is runtime and runtime._active and not owner._closed
                    and not owner._revoked and not owner._unknown and not owner._shutdown_pending
                    and owner._phase == "running" and runtime.host._kernel is kernel
                    and runtime.host._phase == "running" and kernel._phase == "active"
                    and kernel._current_tasks is registry and row["host_epoch"] == registry.owner_epoch
                    and coordinator.get(session.execution_id) is session
                    and registry.get(session.execution_id) is session.owner)
            proof = WorkspaceSourceTaskRelease(canonical_json_hash(source.binding), source.run_id,
                str(callback.state.run_id), local_task_id, registry.owner_epoch,
                _seal=_SOURCE_TASK_RELEASE_SEAL, _live=live, _current=current)
            stack.enter_context(locks.pop_all())
            return proof

    @property
    def agent_tasks(self):
        return self.application.runtime_state.agent_tasks

    def _host_epoch(self):
        return self.workbench.owner_epoch()

    @contextmanager
    def _authorized_store(self, run_id):
        with self.formal_host.identity.authenticated_operation():
            self.formal_host.governance.authorize(self.formal_host.scope, action="workbench.call")
            record = self.formal_host.trusted_run(run_id)
            self.workbench.authorize_beichen(run_id)
            self._host_epoch()
            yield record

    @contextmanager
    def _authority(self, run_id):
        # Kernel dispatch/retention acquire their own locks and call the live
        # credential authority. Never hold the native identity lock over them.
        with self._authorized_store(run_id) as record:
            epoch = self._host_epoch()
        yield record
        with self._authorized_store(run_id):
            if self._host_epoch() != epoch:
                _fail("yichen.tool_gateway_unavailable")

    @contextmanager
    def _metadata_authority(self, run_id):
        # Catalog reads use their original Beichen Run authority, not WB effects.
        # Every WB Task action retains _authority and original origin auth.
        with self.formal_host.identity.authenticated_operation():
            self.formal_host.governance.authorize(self.formal_host.scope, action="yichen.tool_metadata")
            record = self.formal_host.trusted_run(run_id)
            generation = self.application.runtime.generation
        yield record
        with self.formal_host.identity.authenticated_operation():
            self.formal_host.governance.authorize(self.formal_host.scope, action="yichen.tool_metadata")
            self.formal_host.trusted_run(run_id)
            if self.application.runtime.generation != generation:
                _fail("yichen.tool_gateway_unavailable")

    def _metadata_request(self, operation, payload):
        if operation in {"yichen.tools.search", "yichen.tools.describe", "yichen.tasks.get"}:
            return True
        tool_id = payload.get("tool_id")
        if operation == "yichen.tools.invoke":
            with self._lock:
                plan = self._preparations.get(payload.get("preparation_id"))
                tool_id = plan["tool_id"] if plan is not None else None
        return operation in {"yichen.tools.prepare", "yichen.tools.invoke"} and tool_id == CURRENT_CAPABILITIES

    def _update(self, run_id, local, **fields):
        with self._authorized_store(run_id):
            self._store.update(local, **fields)

    def request(self, run_id, operation, payload):
        if operation not in OPERATIONS:
            _fail("yichen.tool_gateway_operation_unsupported")
        if not isinstance(run_id, str) or not run_id or not isinstance(payload, dict):
            _fail()
        payload = _copy_json(payload)
        authority = self._metadata_authority if self._metadata_request(operation, payload) else self._authority
        with authority(run_id) as record:
            feedback = getattr(self.formal_host, "_workspace_feedback", None)
            if (feedback is not None and feedback.is_workspace_feedback(record.root_event)
                    and not self._metadata_request(operation, payload)):
                _fail("workspace.feedback_readonly")
            dispatch = {"yichen.tools.search": self._search, "yichen.tools.describe": self._describe,
                "yichen.tools.prepare": self._prepare, "yichen.tools.invoke": self._invoke,
                "yichen.workbench.task_bind": self._bind, "yichen.tasks.get": self._task_get}
            return dispatch[operation](run_id, record, payload)

    def _search(self, run_id, record, payload):
        if set(payload) - {"query", "package_id", "limit", "cursor"}:
            _fail()
        query, package = payload.get("query", ""), payload.get("package_id")
        limit, cursor = payload.get("limit", 100), payload.get("cursor")
        cursor = 0 if cursor is None else cursor
        if (not isinstance(query, str) or len(query) > 256 or type(limit) is not int or not 1 <= limit <= 100
                or type(cursor) is not int or cursor < 0 or package is not None and not isinstance(package, str)):
            _fail()
        matching = [definition for tool_id, definition in sorted(self._definitions.items())
                    if (package is None or package == definition["package_id"])
                    and query.lower() in (tool_id + " " + definition["summary"]).lower()]
        summary_fields = ("tool_id", "package_id", "version", "display_name", "summary",
                          "execution_mode", "side_effect", "risk", "confirmation_policy")
        tools = [{key: item[key] for key in summary_fields} for item in matching[cursor:cursor + limit]]
        packages = []
        for package_id in sorted({item["package_id"] for item in matching}):
            registry = package_id == REGISTRY_PACKAGE
            packages.append({"package_id": package_id, "version": "0.1.0" if registry else "2.0.0",
                "display_name": "Capability registry" if registry else "LLM Workbench",
                "summary": "Current authorized Android capability directory." if registry else "Original independent parent-task port.",
                "tool_ids": sorted(tool_id for tool_id, item in self._definitions.items() if item["package_id"] == package_id)})
        total, end = len(matching), cursor + len(tools)
        return {"catalog": deepcopy(self._catalog), "packages": packages, "tools": tools,
            "total": total, "truncated": end < total, "next_cursor": end if end < total else None}

    def _current_capabilities(self):
        # The original shortcut grants from actual host definitions/receipts,
        # never from this prose. Only the implemented Android surface is listed.
        scope = self.formal_host.scope
        workbench_available = bool(getattr(self.workbench, "available", False))
        workbench_status = ("Workbench accepts new delegated tasks.\n" if workbench_available else
                            "Workbench configuration or lifecycle is not ready; no delegated task is admitted.\n")
        return {"status": "succeeded", "output": {
            "person_id": scope.person_id, "workspace_id": scope.workspace_id,
            **deepcopy(self._catalog), "availability": "available",
            "workbench_available": workbench_available,
            "content": (
                "Current authorized Android capabilities\n"
                "- LLM Workbench (system.llm_workbench): delegate a complete independent parent task "
                "with its goal, acceptance contract and isolated context. Terminal feedback is asynchronous.\n"
                f"- Workbench Task contracts: {SUBMIT}, {CANCEL}.\n" + workbench_status +
                "Use this receipt's ready shortcuts and the next invocation's actual typed schema. "
                "Cancel requires the submitted local_task_id; cancellation is not terminal completion.\n"
                "Managed file/asset ingress, child agents, OCR and desktop tools are not exposed on Android. "
                "Personal profile/planning use the actual android_personal_* registry tools, not retired yichen.planning leaves."
            )}}

    def _prune(self):
        now = time.time_ns() // 1_000_000
        self._disclosures = {key: value for key, value in self._disclosures.items() if value[1]["expires_at_unix_ms"] > now}
        self._preparations = {key: value for key, value in self._preparations.items()
                              if value["expires_at_unix_ms"] > now or value.get("active")}

    def _describe(self, run_id, record, payload):
        if set(payload) != {"catalog", "tool_id"} or payload["catalog"] != self._catalog:
            _fail("yichen.tool_gateway_registry_rejected")
        definition = self._definitions.get(payload["tool_id"])
        if definition is None:
            _fail("yichen.tool_gateway_registry_rejected")
        with self._lock:
            self._prune()
            if len(self._disclosures) >= 64:
                _fail("yichen.tool_gateway_capacity_reached")
            now = time.time_ns() // 1_000_000
            receipt = {"disclosure_id": "disclosure:" + uuid4().hex, "tool_id": payload["tool_id"],
                "definition_hash": canonical_json_hash(definition), "catalog": deepcopy(self._catalog),
                "issued_at_unix_ms": now, "expires_at_unix_ms": now + _TTL_MS}
            self._disclosures[receipt["disclosure_id"]] = (run_id, receipt)
        return {"receipt": deepcopy(receipt), "definition": deepcopy(definition)}

    def _prepare(self, run_id, record, payload):
        required = {"invocation_id", "tool_id", "catalog", "disclosure", "arguments", "idempotency"}
        if set(payload) != required or payload["idempotency"] is not None or payload["catalog"] != self._catalog:
            _fail()
        if not isinstance(payload["invocation_id"], str) or not _CALL.fullmatch(payload["invocation_id"]):
            _fail()
        definition, receipt = self._definitions.get(payload["tool_id"]), payload["disclosure"]
        if definition is None or not isinstance(receipt, dict) or not isinstance(payload["arguments"], dict):
            _fail()
        if next(Draft202012Validator(definition["input_schema"]).iter_errors(payload["arguments"]), None) is not None:
            _fail("yichen.tool_gateway_schema_rejected")
        if payload["tool_id"] == SUBMIT:
            self._submit_request(payload["invocation_id"], payload["arguments"])
        with self._lock:
            self._prune()
            if self._disclosures.get(receipt.get("disclosure_id")) != (run_id, receipt):
                _fail("yichen.tool_gateway_scope_mismatch")
            if receipt["tool_id"] != payload["tool_id"] or receipt["definition_hash"] != canonical_json_hash(definition):
                _fail("yichen.tool_gateway_scope_mismatch")
            for plan in self._preparations.values():
                if (plan["run_id"], plan["invocation_id"]) == (run_id, payload["invocation_id"]):
                    if (plan["tool_id"], plan["arguments"]) != (payload["tool_id"], payload["arguments"]):
                        _fail("yichen.tool_gateway_scope_mismatch")
                    return self._prepared_receipt(plan)
            if len(self._preparations) >= 64:
                _fail("yichen.tool_gateway_capacity_reached")
            plan = {"preparation_id": "preparation:" + uuid4().hex, "run_id": run_id,
                "invocation_id": payload["invocation_id"], "tool_id": payload["tool_id"],
                "arguments": deepcopy(payload["arguments"]), "expires_at_unix_ms": receipt["expires_at_unix_ms"], "active": False}
            self._preparations[plan["preparation_id"]] = plan
            return self._prepared_receipt(plan)

    @staticmethod
    def _prepared_receipt(plan):
        return {"status": "confirmation_required" if "confirmation" in plan else "ready",
            "preparation_id": plan["preparation_id"], "expires_at_unix_ms": plan["expires_at_unix_ms"],
            **({"confirmation": deepcopy(plan["confirmation"])} if "confirmation" in plan else {})}

    def _bind(self, run_id, record, payload):
        required = {"call_id", "owner_run_id", "logical_work_thread_ref", "task_summary", "display_name", "business_target_ref"}
        if set(payload) != required or payload["owner_run_id"] != run_id or not isinstance(payload["call_id"], str) or not _CALL.fullmatch(payload["call_id"]):
            _fail("beichen.workbench_task_binding_invalid")
        actual_thread = self.application.runtime_state.logical_work_threads.thread_for_run(run_id).ref
        if payload["logical_work_thread_ref"] != actual_thread.model_dump(mode="json"):
            _fail("beichen.workbench_task_binding_invalid")
        with self._lock:
            self._prune()
            matching = [plan for plan in self._preparations.values()
                        if (plan["run_id"], plan["invocation_id"], plan["tool_id"]) == (run_id, payload["call_id"], SUBMIT)]
            if len(matching) != 1:
                _fail("beichen.workbench_task_binding_invalid")
            arguments = matching[0]["arguments"]
            if (payload["task_summary"] != arguments["goal"] or payload["display_name"] != arguments.get("short_name")
                    or payload["business_target_ref"] is not None):
                _fail("beichen.workbench_task_binding_invalid")
            local = "batk_" + payload["call_id"][5:]
            binding = {"local_task_id": local, "caller_idempotency_key": "beichen-submit-" + payload["call_id"],
                "external_task_ref": "beichen-task:" + payload["call_id"], "request": payload,
                "session_id": str(record.root_event.session.session_id),
                "expires_at_unix_ms": matching[0]["expires_at_unix_ms"],
                "owner_event_sha256": canonical_json_hash(record.root_event.model_dump(mode="json"))}
        with self._authorized_store(run_id):
            self._store.bind(binding)
        return {name: binding[name] for name in ("local_task_id", "caller_idempotency_key", "external_task_ref")}

    def _local_scope(self, record, local):
        if not isinstance(local, str) or not _LOCAL_TASK.fullmatch(local):
            _fail()
        row = self._store.get(local)
        if row is None:
            _fail("yichen.tool_gateway_scope_mismatch")
        binding = json.loads(row["binding_json"])
        if binding["session_id"] != str(record.root_event.session.session_id):
            _fail("yichen.tool_gateway_scope_mismatch")
        return row, binding

    def _invoke(self, run_id, record, payload):
        if set(payload) != {"preparation_id", "user_confirmed"} or type(payload["user_confirmed"]) is not bool:
            _fail()
        with self._lock:
            self._prune()
            plan = self._preparations.get(payload["preparation_id"])
            if plan is None or plan["run_id"] != run_id:
                _fail("yichen.tool_gateway_preparation_unavailable")
            if "response" in plan:
                return deepcopy(plan["response"])
            if plan["active"]:
                _fail("sidecar.host_gateway_busy")
            plan["active"] = True
        try:
            arguments = plan["arguments"]
            if plan["tool_id"] == CURRENT_CAPABILITIES:
                response = self._current_capabilities()
            elif plan["tool_id"] == SUBMIT:
                response = self._submit(run_id, record, plan)
            else:
                row, binding = self._local_scope(record, arguments["local_task_id"])
                if not row["execution_ref"]:
                    _fail("yichen.tool_gateway_task_query_failed")
                receipt = StandardTaskCancelResponse.model_validate_json(_encoded(self.workbench.call_beichen(run_id, {"schema_version": "2.0", "operation": "llm.task.cancel",
                    "caller_idempotency_key": "beichen-cancel-" + plan["invocation_id"],
                    "execution_ref": row["execution_ref"], "reason": arguments["reason"]}))).model_dump(mode="json")
                if (receipt["execution_ref"] != row["execution_ref"]
                        or receipt["caller_idempotency_key"] != "beichen-cancel-" + plan["invocation_id"]):
                    _fail("llm.workbench.task_response_invalid")
                response = self._cancel_projection(binding, receipt)
            with self._lock:
                plan["response"] = deepcopy(response)
            return response
        finally:
            with self._lock:
                plan["active"] = False

    def _submit(self, run_id, record, plan):
        local = "batk_" + plan["invocation_id"][5:]
        row, binding = self._local_scope(record, local)
        task = self.agent_tasks.get_task(local)
        if (task is None or task.task_kind != "workbench_task" or str(task.owner_run_id) != run_id
                or task.logical_work_thread_ref.model_dump(mode="json") != binding["request"]["logical_work_thread_ref"]):
            _fail("beichen.workbench_task_binding_invalid")
        request = self._submit_request(plan["invocation_id"], plan["arguments"])
        if row["request_json"] is not None and json.loads(row["request_json"]) != request:
            _fail("beichen.workbench_task_binding_invalid")
        if row["submission_json"] is not None:
            previous = json.loads(row["submission_json"])
            if (previous["admitted"] or not previous["retryable"]
                    or previous["retry_after_unix_ms"] > time.time_ns() // 1_000_000):
                return self._submit_projection(binding, previous)
        if row["request_json"] is not None and row["host_epoch"] != self._host_epoch():
            _fail("yichen.tool_gateway_task_query_failed")
        self._update(run_id, local, request_json=_encoded(request), host_epoch=self._host_epoch())
        response = StandardTaskSubmitResponse.model_validate_json(_encoded(self.workbench.call_beichen(run_id, request))).model_dump(mode="json")
        if (response["caller_idempotency_key"] != request["caller_idempotency_key"]
                or response["task_port_ref"] != request["task_port_ref"]):
            _fail("llm.workbench.task_response_invalid")
        self._update(run_id, local, submission_json=_encoded(response), execution_ref=response["execution_ref"])
        return self._submit_projection(binding, response)

    def _submit_request(self, call_id, arguments):
        try:
            return StandardTaskSubmitRequest.model_validate_json(_encoded({"schema_version": "2.0", "operation": "llm.task.submit",
                "caller_idempotency_key": "beichen-submit-" + call_id, "external_task_ref": "beichen-task:" + call_id,
                "task_port_ref": self.workbench.PORTS[self.workbench.BEICHEN], "goal": arguments["goal"],
                "acceptance_contract": arguments["acceptance_contract"], "context": arguments.get("context", {}),
                "business_input": arguments.get("business_input", {})})).model_dump(mode="json")
        except ValidationError:
            _fail("llm.workbench.task_request_invalid")

    @staticmethod
    def _submit_projection(binding, response):
        return {"status": "succeeded", "output": {"operation": "llm.task.submit.result",
            "local_task_id": binding["local_task_id"], "disposition": response["disposition"],
            "admitted": response["admitted"], "retryable": response["retryable"],
            "retry_after_unix_ms": response["retry_after_unix_ms"], "lifecycle_state": response["lifecycle_state"],
            "display": binding["request"]["display_name"], "error": response["error"]}}

    @staticmethod
    def _cancel_projection(binding, receipt):
        return {"status": "succeeded", "output": {"local_task_id": binding["local_task_id"],
            "cancellation_requested": receipt["disposition"] in (
                TaskCancelDisposition.CANCELLING.value, TaskCancelDisposition.ALREADY_CANCELLING.value),
            "terminal_confirmed": False, "error": receipt["error"]}}

    def _task_get(self, run_id, record, payload):
        if set(payload) != {"task_id"}:
            _fail()
        row, binding = self._local_scope(record, payload["task_id"])
        task = self.agent_tasks.get_task(binding["local_task_id"])
        if task is None:
            _fail("yichen.tool_gateway_task_query_failed")
        abandonment = self._store.abandonment(task.task_id)
        return {"status": "succeeded", "output": {"local_task_id": task.task_id, "status": task.status.value,
            "task_name": task.task_name, "terminal_disposition": task.terminal_disposition,
            "result_summary": task.result_summary, "failure_summary": task.failure_summary,
            "feedback_accepted": task.feedback_accepted_at is not None,
            "startup_abandoned": abandonment is not None,
            "abandonment_reason": abandonment["reason_code"] if abandonment else None}}

    def direct_submit(self, run_id, call_id, arguments, *, logical_work_thread):
        """Registered-tool entry; identities come only from the frozen executor."""
        if (not isinstance(call_id, str) or not _CALL.fullmatch(call_id)
                or logical_work_thread is None or not isinstance(arguments, dict)):
            _fail("beichen.workbench_task_binding_invalid")
        arguments = _copy_json(arguments)
        if not Draft202012Validator(self._definitions[SUBMIT]["input_schema"]).is_valid(arguments):
            _fail("yichen.tool_gateway_schema_rejected")
        display = arguments.get("short_name")
        if display is not None and any(unicodedata.category(ch) == "Cc" for ch in display):
            _fail("beichen.workbench_task_binding_invalid")
        # Construct the StandardTask request before persisting any wait. The
        # caller may provide business material, never an origin or task port.
        request = self._submit_request(call_id, arguments)
        with self._authority(run_id) as record:
            feedback = getattr(self.formal_host, "_workspace_feedback", None)
            if feedback is not None and feedback.is_workspace_feedback(record.root_event):
                _fail("workspace.feedback_readonly")
            actual_thread = self.application.runtime_state.logical_work_threads.thread_for_run(run_id).ref
            if actual_thread != logical_work_thread:
                _fail("beichen.workbench_task_binding_invalid")
            local = "batk_" + call_id[5:]
            binding_request = {"call_id": call_id, "owner_run_id": run_id,
                "logical_work_thread_ref": actual_thread.model_dump(mode="json"),
                "task_summary": arguments["goal"], "display_name": display, "business_target_ref": None}
            binding = {"local_task_id": local, "caller_idempotency_key": request["caller_idempotency_key"],
                "external_task_ref": request["external_task_ref"], "request": binding_request,
                "session_id": str(record.root_event.session.session_id),
                "owner_event_sha256": canonical_json_hash(record.root_event.model_dump(mode="json")),
                "direct_arguments_hash": canonical_json_hash(arguments)}
            with self._lock, self._authorized_store(run_id):
                self._store.bind(binding)
                try:
                    task = self.agent_tasks.create_waiting_task(owner_run_id=run_id,
                        task_name=display or _derive_agent_task_name(arguments["goal"]),
                        task_summary=arguments["goal"][:4096], feedback_correlation=local,
                        task_id=local, logical_work_thread_ref=actual_thread, wait_seconds=None,
                        business_target_ref=None, related_to_hint=arguments.get("related_to_hint", ""),
                        feedback_prompt=arguments.get("feedback_prompt", ""), task_kind="workbench_task")
                except Exception as error:
                    raise SidecarHostGatewayError("beichen.agent_task_storage_unavailable") from error
                if task.task_id != local:
                    _fail("beichen.workbench_task_binding_invalid")
            return self._submit(run_id, record, {"invocation_id": call_id, "arguments": arguments})

    def direct_status(self, run_id, local_task_id):
        """Read the original local wait without admitting or retrying a task."""
        with self._metadata_authority(run_id) as record:
            result = self._task_get(run_id, record, {"task_id": local_task_id})
            row = self._store.get(local_task_id)
            result["output"].update({"submission_state": (
                "terminal_report_recorded" if row["report_json"] else
                "admitted" if row["execution_ref"] else
                "submission_unknown" if row["request_json"] and row["submission_json"] is None else
                "not_admitted" if row["submission_json"] else "bound"),
                "report_acknowledged": bool(row["acknowledged"]),
                "unknown_effects": bool(row["request_json"] and not row["execution_ref"]
                    and row["submission_json"] is None)})
            return result

    def direct_cancel(self, run_id, call_id, arguments):
        """Cancellation requests never settle the Beichen task locally."""
        if (not isinstance(call_id, str) or not _CALL.fullmatch(call_id)
                or not Draft202012Validator(self._definitions[CANCEL]["input_schema"]).is_valid(arguments)):
            _fail("yichen.tool_gateway_schema_rejected")
        with self._authority(run_id) as record:
            row, binding = self._local_scope(record, arguments["local_task_id"])
            if not row["execution_ref"]:
                _fail("yichen.tool_gateway_task_query_failed")
            key = "beichen-cancel-" + call_id
            try:
                receipt = StandardTaskCancelResponse.model_validate_json(_encoded(self.workbench.call_beichen(run_id,
                    {"schema_version": "2.0", "operation": "llm.task.cancel", "caller_idempotency_key": key,
                     "execution_ref": row["execution_ref"], "reason": arguments["reason"]}))).model_dump(mode="json")
                if receipt["execution_ref"] != row["execution_ref"] or receipt["caller_idempotency_key"] != key:
                    _fail("llm.workbench.task_response_invalid")
            except Exception as error:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "Workbench cancellation outcome is unknown for local_task_id=" + binding["local_task_id"]
                    + ". Keep the original task; cancellation has not confirmed terminal completion.") from error
            return self._cancel_projection(binding, receipt)

    def registered_feedback_owner(self, run_id, record):
        """Read-only trusted mapping; arbitrary source metadata is not evidence."""
        registered = self._store.feedback(str(run_id))
        if registered is None:
            return None
        event = record.root_event
        if (str(event.event_id) != registered["event_id"]
                or canonical_json_hash(event.model_dump(mode="json")) != registered["event_sha256"]
                or event.metadata.get("beichen_agent_task_feedback") is not True
                or event.metadata.get("task_id") != registered["local_task_id"] or event.reply_target is not None):
            return None
        row = self._store.get(registered["local_task_id"])
        if row is None:
            return None
        binding = json.loads(row["binding_json"])
        if str(event.session.session_id) != binding["session_id"]:
            return None
        return binding["request"]["owner_run_id"]

    def _workspace_feedback(self, record):
        if record.root_event.source.metadata.get("mobile_workspace") is None:
            return None
        feedback = getattr(self.formal_host, "_workspace_feedback", None)
        if feedback is None or feedback.application is not self.application:
            _fail("workspace.feedback_owner_unavailable")
        return feedback

    def require_workspace_feedback_task(self, data):
        """Original local Task binding, not an issuer or an authorization flag."""
        task, owner = data.task, data.owner
        row = self._store.get(str(task.task_id))
        if row is None or self._store.abandonment(str(task.task_id)) is not None:
            _fail("beichen.workbench_task_binding_invalid")
        binding = json.loads(row["binding_json"])
        if (binding["local_task_id"] != str(task.task_id)
                or binding["request"]["owner_run_id"] != str(task.owner_run_id)
                or binding["session_id"] != str(owner.root_event.session.session_id)
                or binding["owner_event_sha256"] != canonical_json_hash(owner.root_event.model_dump(mode="json"))
                or task.logical_work_thread_ref is None
                or binding["request"]["logical_work_thread_ref"] != task.logical_work_thread_ref.model_dump(mode="json")
                or task.business_target_ref != binding["request"]["business_target_ref"]
                or task.task_summary != binding["request"]["task_summary"][:4096]):
            _fail("beichen.workbench_task_binding_invalid")
        return row

    def register_workspace_feedback(self, data):
        self.require_workspace_feedback_task(data)
        if data.feedback_run_id is None:
            _fail("beichen.workbench_task_binding_invalid")
        record = self.application.runtime_state.run_repository.get(data.feedback_run_id)
        result = SubmissionResult(event_id=data.event.event_id, run_id=data.feedback_run_id,
            accepted=True, duplicate=True, current_status=record.state.status)
        self._store.register_feedback(str(data.task.task_id), result, data.event)

    def resume_workspace_feedback(self, task_id):
        # Only a newly verified W01 purpose retries its own source-bound pause.
        # Other physical/unknown/report errors require their original recovery.
        code = self._paused.get(task_id)
        if isinstance(code, str) and code.startswith("workspace.feedback_"):
            self._paused.pop(task_id, None)
            self._paused_stages.pop(task_id, None)

    def registered_feedback_runs(self, *, after=0, limit=32):
        """Expose only persisted, verified callbacks to the native Run observer."""
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("Invalid internal feedback cursor")
        with self.formal_host.identity.authenticated_operation():
            self.formal_host.governance.authorize(self.formal_host.scope, action="workbench.call")
            rows, more = self._store.feedback_page(after, limit)
            runs = []
            for row in rows:
                record = self.application.runtime_state.run_repository.get(row["run_id"])
                owner_id = self.registered_feedback_owner(row["run_id"], record) if record is not None else None
                if owner_id is None:
                    _fail("beichen.workbench_task_binding_invalid")
                feedback = getattr(self.formal_host, "_workspace_feedback", None)
                if (feedback is not None and feedback.is_workspace_feedback(record.root_event)
                        and record.state.status.value not in {"queued", "running", "waiting_for_input", "waiting_for_confirmation"}):
                    # Settled internal feedback is not a history playback input.
                    feedback.inspect_terminal(record)
                    continue
                expected = self.formal_host.governance.trusted_host_scope(record.root_event.session.session_id)
                actual = record.root_event.source.metadata.get("beichen_trusted_host_scope")
                generation = actual.get("desktop_worker_generation") if isinstance(actual, dict) else None
                if type(generation) is int and 0 < generation < expected["desktop_worker_generation"]:
                    if not self._retired_completed_feedback(record, owner_id, actual, expected):
                        _fail("mobile.workbench.feedback_history_not_retired")
                    continue
                self.formal_host.trusted_run(row["run_id"], read_only=True)
                runs.append(row["run_id"])
            return {"run_ids": runs, "cursor": rows[-1]["feedback_cursor"] if rows else after, "more": more}

    def _retired_completed_feedback(self, record, owner_id, actual, expected):
        """Retire settled history, including silent callbacks, without losing obligations."""
        previous = {**expected, "desktop_worker_generation": actual["desktop_worker_generation"]}
        owner = self.application.runtime_state.run_repository.get(owner_id)
        callback_status = record.state.status.value
        if (actual != previous or owner is None or owner.state.status.value != "completed"
                or callback_status not in {"completed", "failed"}
                or owner.root_event.session.session_id != record.root_event.session.session_id
                or owner.root_event.source.metadata.get("beichen_trusted_host_scope") != previous
                or any(event.source.adapter != "native_frontend" or event.source.instance_id != "native-default"
                       for event in (owner.root_event, record.root_event))):
            return False
        row = self._store.get(record.root_event.metadata["task_id"])
        binding = json.loads(row["binding_json"])
        if (not row["acknowledged"] or not row["execution_ref"] or not row["report_json"]
                or canonical_json_hash(owner.root_event.model_dump(mode="json")) != binding["owner_event_sha256"]):
            return False
        task = self.agent_tasks.get_task(row["local_task_id"])
        if (task is None or str(task.owner_run_id) != owner_id or task.task_kind != "workbench_task"
                or task.feedback_accepted_at is None or str(task.feedback_event_id) != str(record.root_event.event_id)
                or task.logical_work_thread_ref is None
                or task.logical_work_thread_ref.model_dump(mode="json") != binding["request"]["logical_work_thread_ref"]):
            return False
        report = TerminalReport.model_validate_json(row["report_json"])
        request = StandardTaskSubmitRequest.model_validate_json(row["request_json"])
        disposition = report.terminal_disposition.value
        status_by_disposition = {"completed": "succeeded", "failed": "failed", "blocked": "failed", "cancelled": "cancelled"}
        if (disposition not in status_by_disposition or task.status.value != status_by_disposition[disposition]
                or task.terminal_disposition != disposition or report.execution_ref != row["execution_ref"]
                or report.external_task_ref != binding["external_task_ref"]
                or report.task_port_ref != request.task_port_ref):
            return False
        run_ids = (owner_id, str(record.state.run_id))
        if self.application.runtime_state.tool_executions.release_blockers_for_runs(run_ids):
            return False
        deliveries = tuple(item for run_id in run_ids for item in self.application.runtime.inspect_run_responses(run_id))
        if any(item.status.value != "delivered" or item.response is None
                or item.response.run_id not in run_ids or item.response.reply_target.adapter != "native_frontend"
                or item.response.reply_target.instance_id != "native-default"
                or item.response.reply_target.address.get("session_id") != record.root_event.session.session_id
                for item in deliveries):
            return False
        repository = self.application.runtime_state.outbound_intents
        rows = repository._database.read_all("SELECT * FROM outbound_intents WHERE origin_run_id IN (?, ?)", run_ids)
        intents = tuple(repository._decode(row) for row in rows)
        if any(row["status"] != "acked" for row in rows) or any(intent.status.value != "acked"
                or intent.owner_id != previous["owner_id"] or intent.principal_id != previous["principal_id"] for intent in intents):
            return False
        callback_id = str(record.state.run_id)
        callback_intents = tuple(intent for intent in intents if intent.origin_run_id == callback_id)
        # No outbound intent is a legitimate internal decision, not a delivery receipt.
        responses = {str(item.response_id): item.response for item in deliveries}
        for intent in callback_intents:
            response_id = str(response_id_for_emission(callback_id, MobileConversationRouter._emission(intent)))
            response = responses.get(response_id)
            if (intent.connector_id != CONNECTOR or intent.connector_instance != INSTANCE
                    or intent.owner_id != previous["owner_id"] or intent.principal_id != previous["principal_id"]
                    or intent.physical_target != {"session_id": record.root_event.session.session_id,
                        "workspace_id": previous["workspace_id"], "origin_session_id": record.root_event.session.session_id}
                    or response is None or str(response.run_id) != callback_id or response.kind.value != "progress"
                    or response.reply_target != owner.root_event.reply_target
                    or response.metadata.get(INTENT_METADATA) != intent.intent_id
                    or len(response.items) != 1 or not isinstance(response.items[0], ResponseTextItem)
                    or response.items[0].text != intent.text or len(intent.segments) != 1
                    or intent.segments[0].status.value != "acked" or not intent.segments[0].crossed_send_boundary
                    or intent.segments[0].platform_receipt_id != response_id):
                return False
        if callback_status == "failed":
            if callback_intents or any(str(item.response.run_id) == callback_id for item in deliveries):
                return False
            return self._retired_released_failure(record, owner_id, binding)
        return True

    def _retired_released_failure(self, record, owner_id, binding):
        """Observe an isolated failure only after original thread/effect/ledger readiness."""
        from mobile_cold_start import MobileColdStartError, read_cold_start_runtime_record

        if record.terminal_response_intent is not None:
            return False
        threads = self.application.runtime_state.logical_work_threads
        owner_thread = threads.thread_for_run(owner_id)
        callback_thread = threads.thread_for_run(str(record.state.run_id))
        if (owner_thread is None or callback_thread is None or owner_thread.ref != callback_thread.ref
                or owner_thread.ref.model_dump(mode="json") != binding["request"]["logical_work_thread_ref"]):
            return False
        if owner_thread.status.value == "RELEASED":
            if (not owner_thread.ledger_destroy_receipt_id or owner_thread.ledger_destroy_revision is None
                    or not owner_thread.closing_fence):
                return False
        elif not threads.autonomous_release_is_ready(owner_id):
            return False
        path = RuntimeStateConfigStore.database_path(self.application.runtime_state.config)
        if str(path).startswith("\\\\?\\"):
            path = Path(str(path)[4:])
        # Reuse the original audit reader against the exact query-only runtime store.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            if connection.execute("SELECT 1 FROM tool_executions WHERE run_id=? LIMIT 1",
                    (str(record.state.run_id),)).fetchone() is not None:
                return False
            try:
                audit = read_cold_start_runtime_record(self.formal_host.database.path.parent,
                    self.formal_host, connection, str(record.state.run_id))
            except MobileColdStartError:
                return False
        return bool(audit and audit["verified"] and audit["original_status"] == audit["current_status"] == "failed"
            and audit["original_failure_code"] == record.state.failure_code
            and not audit["responses"] and not audit["agent_tasks"] and not audit["tool_executions"])

    def _deliver(self, row, binding, task):
        local = binding["local_task_id"]

        def accepted(submission):
            record = self.application.runtime_state.run_repository.get(submission.run_id)
            if str(record.root_event.event_id) != str(task.feedback_event_id):
                _fail("beichen.workbench_task_binding_invalid")
            with self._authorized_store(binding["request"]["owner_run_id"]) as owner:
                try:
                    self._store.register_feedback(local, submission, record.root_event)
                except Exception as error:
                    if self._workspace_feedback(owner) is not None:
                        from mobile_workspace.contracts import MobileWorkspaceError
                        # Only this known post-Core stage may be reconciled by
                        # a fresh purpose. Do not clear unrelated pump failures.
                        raise MobileWorkspaceError("workspace.feedback_acceptance_incomplete") from error
                    raise

        application = _AuthenticatedFeedbackApplication(self, binding["request"]["owner_run_id"])
        result = deliver_workbench_feedback(application, self.agent_tasks, task, on_accepted=accepted)
        owner = self.application.runtime_state.run_repository.get(binding["request"]["owner_run_id"])
        feedback = self._workspace_feedback(owner)
        if feedback is not None:
            feedback.after_delivery(local, result.submission)
        return result

    def pump(self, *, limit=16):
        """One bounded host-driven delivery pass; no task-level model-call lock."""
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("Workbench feedback batch must be 1..32")
        result = {"processed": 0, "delivered": 0, "acknowledged": 0, "errors": []}
        if not self._pump_lock.acquire(blocking=False):
            return self._pending_state(result)
        try:
            for row in self._store.pending(limit, self._pump_cursor):
                self._pump_cursor = row["routing_cursor"]
                result["processed"] += 1
                binding = json.loads(row["binding_json"])
                if binding["local_task_id"] in self._paused:
                    continue
                stage = ["workbench.feedback.authorize"]
                try:
                    with self._authority(binding["request"]["owner_run_id"]) as owner_record:
                        self._pump_one(row, binding, owner_record, result,
                            progress=lambda value: stage.__setitem__(0, value))
                        stage[0] = "workbench.feedback.reauthorize"
                except Exception as error:
                    # Only known gateway codes or exception classes, never body/keys.
                    code = feedback_error_code(error)
                    from mobile_workspace.contracts import MobileWorkspaceError
                    if (isinstance(error, MobileWorkspaceError) and isinstance(error.code, str)
                            and re.fullmatch(r"workspace\.feedback_[a-z0-9_.-]{1,128}", error.code)):
                        code = error.code
                    self._paused[binding["local_task_id"]] = code
                    self._paused_stages[binding["local_task_id"]] = stage[0]
            return self._pending_state(result)
        finally:
            self._pump_lock.release()

    def _pending_state(self, result):
        count = self._store.pending_count()
        return {**result, "pending": count > 0, "pending_count": count, "paused": bool(self._paused),
                "errors": [{"local_task_id": local, "code": code, "error_code": code,
                    "phase": self._paused_stages.get(local, "workbench.feedback.authorize")}
                    for local, code in sorted(self._paused.items())[:32]]}

    def resume_pending(self):
        """Explicit trusted-host retry; not a catalog/model operation."""
        with self.formal_host.identity.authenticated_operation():
            self.formal_host.governance.authorize(self.formal_host.scope, action="workbench.call")
            # Per-row _authority below rechecks every original Run and WB origin.
            self._host_epoch()
        result = {"resumed": 0, "busy": False}
        if not self._pump_lock.acquire(blocking=False):
            return self._pending_state({**result, "busy": True})
        try:
            for local in tuple(self._paused):
                row = self._store.get(local)
                if row is None or row["acknowledged"] or self._store.abandonment(local) is not None:
                    self._paused.pop(local, None)
                    self._paused_stages.pop(local, None)
                    continue
                binding = json.loads(row["binding_json"])
                try:
                    with self._authority(binding["request"]["owner_run_id"]):
                        if row["request_json"] and not row["execution_ref"] and row["host_epoch"] != self._host_epoch():
                            _fail("yichen.tool_gateway_task_query_failed")
                except Exception as error:
                    self._paused[local] = feedback_error_code(error)
                    self._paused_stages[local] = "workbench.feedback.resume_authorize"
                    continue
                self._paused.pop(local, None)
                self._paused_stages.pop(local, None)
                self._unknown_recoveries.discard(local)
                result["resumed"] += 1
            return self._pending_state(result)
        finally:
            self._pump_lock.release()

    def _pump_one(self, row, binding, owner_record, result, *, progress=None):
        progress = progress or (lambda value: None)
        progress("workbench.feedback.binding")
        local, run_id = binding["local_task_id"], binding["request"]["owner_run_id"]
        cold_report = getattr(self.formal_host, "_workspace_cold_report_bindings", {}).get(local)
        if cold_report is not None and any(row[name] != value for name, value in cold_report.items()):
            # Never turn a retained stored-result continuation into a new pull
            # or physical submission after its original snapshot changed.
            _fail("beichen.workbench_task_binding_invalid")
        if self._store.abandonment(local) is not None:
            return
        if canonical_json_hash(owner_record.root_event.model_dump(mode="json")) != binding["owner_event_sha256"]:
            _fail("beichen.workbench_task_binding_invalid")
        if row["request_json"] is None:
            # Direct bindings can be visible before their request is recorded;
            # only a legacy preparation has an expiration deadline.
            expires_at = binding.get("expires_at_unix_ms")
            if expires_at is not None and expires_at <= time.time_ns() // 1_000_000:
                _fail("yichen.tool_gateway_preparation_unavailable")
            return
        if not row["execution_ref"]:
            response = json.loads(row["submission_json"]) if row["submission_json"] else None
            if response is not None and not response["admitted"] and not response["retryable"]:
                task = self.agent_tasks.get_task(local)
                if task is not None and task.status.value == "waiting":
                    task = self.agent_tasks.mark_submission_failed(local, failure_summary="Workbench rejected the bound submission.")
                progress("workbench.feedback.submit")
                self._deliver(row, binding, task)
                self._update(run_id, local, acknowledged=1)
                result["delivered"] += 1
                return
            if row["host_epoch"] != self._host_epoch():
                # Original coordinator idempotency is epoch-local. Do not make
                # a new task to hide an unknown prior physical admission.
                _fail("yichen.tool_gateway_task_query_failed")
            if response is not None and response["retry_after_unix_ms"] > time.time_ns() // 1_000_000:
                return
            if response is None:
                if local in self._unknown_recoveries:
                    _fail("yichen.tool_gateway_task_query_failed")
                self._unknown_recoveries.add(local)
            progress("workbench.feedback.reconcile_submission")
            raw_response = self.workbench.call_beichen(run_id, json.loads(row["request_json"]))
            response = StandardTaskSubmitResponse.model_validate_json(_encoded(raw_response)).model_dump(mode="json")
            request = json.loads(row["request_json"])
            if (response["caller_idempotency_key"] != request["caller_idempotency_key"]
                    or response["task_port_ref"] != request["task_port_ref"]):
                _fail("llm.workbench.task_response_invalid")
            self._update(run_id, local, submission_json=_encoded(response), execution_ref=response["execution_ref"])
            if not response["admitted"]:
                return
            row = self._store.get(local)
        if row["report_json"]:
            report = TerminalReport.model_validate_json(row["report_json"])
        else:
            progress("workbench.feedback.report_pull")
            pulled = StandardTaskTerminalReportPullResponse.model_validate_json(_encoded(self.workbench.call_beichen(run_id,
                {"schema_version": "2.0", "operation": "llm.task.terminal-report.pull", "execution_ref": row["execution_ref"], "limit": 1})))
            if not pulled.reports:
                return
            report, = pulled.reports
            if (report.execution_ref != row["execution_ref"] or report.external_task_ref != binding["external_task_ref"]
                    or report.task_port_ref != self.workbench.PORTS[self.workbench.BEICHEN]):
                _fail("llm.workbench.task_response_invalid")
            self._update(run_id, local, report_json=report.model_dump_json())
        if (report.execution_ref != row["execution_ref"] or report.external_task_ref != binding["external_task_ref"]
                or report.task_port_ref != self.workbench.PORTS[self.workbench.BEICHEN]):
            _fail("llm.workbench.task_response_invalid")
        # Match the original desktop bounded feedback projection; keep the
        # complete immutable report separately until exact Workbench ACK.
        summary = "".join(ch for ch in report.result_summary if unicodedata.category(ch) != "Cc" or ch in "\n\t")[:2000]
        completed = report.terminal_disposition.value == "completed"
        progress("workbench.feedback.settle")
        with self._authorized_store(run_id):
            task = self.agent_tasks.settle_workbench_terminal(local,
                terminal_disposition=report.terminal_disposition.value,
                result_summary=summary if completed else None, failure_summary=None if completed else summary,
                business_target_ref=binding["request"]["business_target_ref"],
                finished_at=datetime.fromtimestamp(report.finalized_at_unix_ms / 1000, timezone.utc))
        if task.feedback_accepted_at is None:
            progress("workbench.feedback.submit")
            self._deliver(row, binding, task)
            result["delivered"] += 1
        ack_key = "beichen-feedback-ack-" + local
        progress("workbench.feedback.terminal_ack")
        ack = StandardTaskTerminalReportAckResponse.model_validate_json(_encoded(self.workbench.call_beichen(run_id,
            {"schema_version": "2.0", "operation": "llm.task.terminal-report.ack",
             "caller_idempotency_key": ack_key,
             "report_ref": report.report_ref, "disposition": "accepted"})))
        if (not ack.acknowledged or ack.report_ref != report.report_ref
                or ack.caller_idempotency_key != ack_key or ack.disposition.value != "accepted"):
            _fail("llm.workbench.task_response_invalid")
        self._update(run_id, local, acknowledged=1)
        result["acknowledged"] += 1
