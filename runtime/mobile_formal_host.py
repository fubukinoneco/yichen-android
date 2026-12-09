"""Trusted Android host binding for M01, identity and SQLite formal memory."""
from __future__ import annotations

import re
import json
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import replace
from functools import wraps

from core.beichen_hub.information_control.host_projection import (
    HostCurrentEffectAuthorizer,
)
from mobile_governance import MobileGovernance
from mobile_memory_segments import LogicalMemoryMaterialBudgetError
from mobile_storage_authority import MobileStorageAuthority
from xingshi_contracts import M01Page, TrustedContextScope, XingshiAccessDenied
from xingshi_sqlite import XingshiSqliteDatabase
from xingshi_business_memory import MaintainedXingshiMemoryStore
from xingshi_tools import SqliteXingshiToolAdapter


_COGNITION_PREPARE = "xingshi.formal.task_bound.cognition.prepare"


class MobileFormalHostError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _error_code(error):
    code = getattr(error, "code", None)
    return code if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", code) else "mobile.formal_host.business_initialization_failed"


def authenticated_operation(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self.identity.authenticated_operation():
            return method(self, *args, **kwargs)
    return guarded


class AuthenticatedContextProvider:
    def __init__(self, identity, provider, *, omit=None):
        self.identity, self.provider = identity, provider
        self.provider_id = provider.provider_id
        self._omit = omit

    def query(self, query):
        with self.identity.authenticated_operation():
            if self._omit is not None and self._omit(query):
                return []
            return self.provider.query(query)

    def health(self):
        return self.provider.health()


class _BoundFormalHandler:
    def __init__(self, host, handler):
        self.host, self.handler = host, handler

    def execute(self, arguments, context):
        self.host.validate_formal_tool_context(context)
        result = self.handler.execute(arguments, context)
        self.host.validate_formal_tool_context(context)
        return result


class _BoundFormalProvider:
    provider_id = "xingshi.formal_task"

    def __init__(self, host):
        from mobile_formal_projection import MobileFormalTaskCapabilityProvider
        self.host = host
        self.original = MobileFormalTaskCapabilityProvider(
            lambda: host._formal_kernel.artifacts if host._formal_kernel is not None else None, host)

    def load(self):
        return tuple(replace(item, handler=_BoundFormalHandler(self.host, item.handler))
                     for item in self.original.load())


class MobileFormalHost:
    def __init__(self, root, identity, *, canonical_port, timezone_name="UTC", namespace_registry=None):
        from mobile_user_data_retention import preflight, confirm_initialized
        preflight(root, "formal")
        self.identity = identity
        self.database = XingshiSqliteDatabase(root / "xingshi_formal.sqlite3")
        try:
            self.governance = MobileGovernance(self.database, identity)
            self.governance.bootstrap()
            self.scope = self.governance.scope()
            self.namespace_registry = namespace_registry
            self._cognition_views = {}
            if namespace_registry is None:
                self.cognition_scope = self.scope
                self.cognition_scopes = (self.scope,)
                self.memory = MaintainedXingshiMemoryStore(self.database,
                    access_port=MobileStorageAuthority(identity, self.scope), canonical_port=canonical_port)
                # The device zone seeds a new workspace; existing memory keeps its calendar binding.
                with self.database.transaction(write=False) as db:
                    settings = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                        (self.scope.workspace_id,)).fetchone()
                workspace_timezone = timezone_name if settings is None else settings["timezone_name"]
                self.memory.initialize_workspace(self.scope, timezone_name=workspace_timezone, now_unix_ms=self.now())
            else:
                from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry
                if (type(namespace_registry) is not MobileXingshiNamespaceRegistry
                        or namespace_registry.identity is not identity or namespace_registry.target_scope != self.scope):
                    raise MobileFormalHostError("mobile.formal_host.namespace_binding_invalid")
                namespace_registry.require_active()
                self.cognition_scope = namespace_registry.write_scope
                self.cognition_scopes = namespace_registry.scopes
                self.memory = namespace_registry.create_memory(self.database, canonical_port=canonical_port)
            self.memory_tools = SqliteXingshiToolAdapter(self.memory)
            confirm_initialized(root, "formal")
        except BaseException:
            self.database.close()
            raise
        from mobile_self_echo import MobileIdentityProjectionPort, MobileGovernanceProjectionPort
        self.identity_port = MobileIdentityProjectionPort(self)
        self.governance_port = MobileGovernanceProjectionPort(self)
        self.effect_authorizer = HostCurrentEffectAuthorizer(self)
        self.app = None
        self._workspace_store = None
        self.workbench_gateway = None
        self.governance_gateway = None
        self._sync_lock = threading.RLock()
        self._holder = "android-m01-" + uuid.uuid4().hex
        self._last_error = None
        self._memory_ingest_block = None
        self._memory_ingest_block_scope = None
        self._business_lock = threading.RLock()
        self._close_lock = threading.Lock()
        self._business_store = None
        self._job_queue = None
        self._semantic_search = None
        self._formal_kernel = None
        self._formal_coordinator = None
        self._formal_automatic = None
        self._formal_manual = None
        self._owned_design_workspace = None
        self._business_error = None
        self._self_identity_status = {"state": "deferred", "error_code": None}
        self._business_cleanup_failed = False
        self._canonical_port = canonical_port
        self._closed = False
        self._memory_maintenance = None
        self._formal_activity_lock = threading.RLock()
        self._formal_activity_count = 0
        self._formal_activity_observer = None

    def cognition_view(self, scope=None):
        scope = self.cognition_scope if scope is None else scope
        if self.namespace_registry is None:
            if scope != self.scope:
                raise XingshiAccessDenied("mobile.formal_host.data_scope_invalid")
            return self
        self.namespace_registry.require_active()
        if scope not in self.cognition_scopes:
            raise XingshiAccessDenied("mobile.formal_host.data_scope_invalid")
        with self._business_lock:
            if scope not in self._cognition_views:
                self._cognition_views[scope] = self.namespace_registry.host_view(self, scope)
            return self._cognition_views[scope]

    def _data_view_for_formal_run(self, run_id):
        if self.namespace_registry is None or hasattr(self, "original_host"):
            return self
        self.namespace_registry.require_active()
        with self.identity.authenticated_operation(), self.database.transaction(write=False) as db:
            row = db.execute("SELECT workspace_id FROM formal_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None or db.execute("SELECT 1 FROM mobile_xingshi_restored_ids WHERE kind='run' AND record_id=?", (run_id,)).fetchone():
                raise XingshiAccessDenied("mobile.xingshi_restore.historical_execution_inert")
            scopes = [scope for scope in self.cognition_scopes if scope.workspace_id == row[0]]
        if len(scopes) != 1:
            raise XingshiAccessDenied("mobile.xingshi_restore.data_scope_not_owned")
        return self.cognition_view(scopes[0])

    def _data_view_for_execution(self, run_id):
        if self.namespace_registry is None or hasattr(self, "original_host"):
            return self
        with self.identity.authenticated_operation():
            record = self._formal_record(run_id)
            source = record.root_event.source
            if source.adapter != "xingshi_formal" or source.metadata.get("context_policy") != "formal_input_only":
                return self.cognition_view()
            scopes = [scope for scope in self.cognition_scopes if scope.workspace_id == source.metadata.get("workspace_id")]
        if len(scopes) != 1:
            raise XingshiAccessDenied("mobile.xingshi_restore.data_scope_not_owned")
        view = self.cognition_view(scopes[0])
        if view._formal_kernel is None:
            raise XingshiAccessDenied("xingshi.formal.execution_not_bound")
        return view

    def _manual_data_view(self, task_kind, period_key, source_selection, invocation_id, *, current_at_unix_ms=None):
        if self.namespace_registry is None or hasattr(self, "original_host"):
            return self
        from xingshi_business_contracts import normalize_selection, period_window
        from xingshi_contracts import XingshiInvalidRequest
        self.namespace_registry.require_active()
        if task_kind not in ("daily_event", "daily_cognition_and_temporary_knowledge",
                "daily_relationship_and_organization", "weekly_journal", "monthly_journal", "yearly_journal"):
            raise XingshiInvalidRequest("xingshi.formal.manual_task_unavailable")
        candidates, owners, fallback_scopes = [], [], []
        with self.identity.authenticated_operation(), self.database.transaction(write=False) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "mobile_formal_manual_invocations" in tables:
                rows = db.execute("SELECT workspace_id FROM mobile_formal_manual_invocations WHERE invocation_id=?", (invocation_id,)).fetchall()
                for row in rows:
                    owners.extend(scope for scope in self.cognition_scopes if scope.workspace_id == row[0])
                if owners:
                    if len(owners) != 1:
                        raise XingshiAccessDenied("mobile.xingshi_restore.invocation_scope_ambiguous")
            if not owners:
                for index, scope in enumerate(self.cognition_scopes):
                    zone = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()[0]
                    selected_period = period_key
                    if current_at_unix_ms is not None:
                        from mobile_formal_manual_policy import manual_period, manual_cutoff
                        from datetime import datetime, timezone
                        selected_period = manual_period(task_kind, current_at_unix_ms, zone)
                        source_selection = {"end_before": datetime.fromtimestamp(manual_cutoff(
                            task_kind, selected_period, current_at_unix_ms, zone) / 1000,
                            timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")}
                    start, end = period_window(task_kind, selected_period, zone)
                    selection, start, end = normalize_selection(source_selection,
                        {"task_kind": task_kind, "timezone_name": zone, "window_start_unix_ms": start,
                         "window_end_exclusive_unix_ms": end})
                    identifiers = selection["source_ids"] if selection else []
                    if identifiers:
                        table, field = (("weekly_journals", "journal_id") if task_kind == "monthly_journal" else
                            ("monthly_journals", "journal_id") if task_kind == "yearly_journal" else
                            ("formal_memory_identity_registry", "canonical_memory_id"))
                        if all(db.execute('SELECT 1 FROM "' + table + '" WHERE workspace_id=? AND "' + field + '"=?',
                            (scope.workspace_id, identifier)).fetchone() for identifier in identifiers):
                            owners.append(scope)
                        continue
                    from mobile_formal_admission import MEMORY_PERIOD_KINDS, first_memory_at, memory_period_reason
                    if task_kind in MEMORY_PERIOD_KINDS:
                        if memory_period_reason(task_kind, selected_period, zone,
                                first_memory_at(db, scope.workspace_id)) is not None:
                            continue
                        fallback_scopes.append(scope)
                    row = db.execute("""SELECT MIN(identity.experienced_at_unix_ms) FROM formal_memory_organizer_inputs input
                        JOIN formal_memory_identity_registry identity ON identity.workspace_id=input.workspace_id
                            AND identity.canonical_memory_id=input.canonical_memory_id
                        WHERE input.workspace_id=? AND identity.experienced_at_unix_ms>=? AND identity.experienced_at_unix_ms<?
                        AND NOT EXISTS(SELECT 1 FROM formal_run_input_consumptions consumed
                            WHERE consumed.workspace_id=input.workspace_id AND consumed.period_kind=?
                            AND consumed.organizer_input_seq=input.organizer_input_seq)""",
                        (scope.workspace_id, start, end, task_kind)).fetchone()
                    if row[0] is not None:
                        candidates.append((row[0], index, scope))
                    if task_kind in ("monthly_journal", "yearly_journal"):
                        lower = "weekly_journal" if task_kind == "monthly_journal" else "monthly_journal"
                        row = db.execute("""SELECT MIN(json_extract(run.record_json,'$.window_end_exclusive_unix_ms')-1)
                            FROM formal_period_heads head JOIN formal_runs run ON run.run_id=head.head_run_id
                            JOIN run_receipts receipt ON receipt.run_id=run.run_id
                            WHERE head.workspace_id=? AND head.task_kind=?
                            AND run.status IN ('completed','completed_noop')
                            AND json_extract(run.record_json,'$.window_end_exclusive_unix_ms')-1>=?
                            AND json_extract(run.record_json,'$.window_end_exclusive_unix_ms')-1<?""",
                            (scope.workspace_id, lower, start, end)).fetchone()
                        if row[0] is not None:
                            candidates.append((row[0], index, scope))
        if owners:
            if len(owners) != 1:
                raise XingshiAccessDenied("mobile.xingshi_restore.source_selection_scope_ambiguous")
            scope = owners[0]
        elif source_selection and source_selection.get("source_ids"):
            raise XingshiInvalidRequest("xingshi.formal.selected_memory_missing")
        else:
            scope = (min(candidates, key=lambda value: value[:2])[2] if candidates else
                fallback_scopes[0] if fallback_scopes else self.cognition_scope)
        return self.cognition_view(scope)

    def _storage_authority(self):
        if self.namespace_registry is not None:
            return self.namespace_registry.storage_authority(self.scope)
        return MobileStorageAuthority(self.identity, self.scope)

    @staticmethod
    def now():
        return max(1, int(time.time() * 1000))

    def bind(self, app):
        if self.app is not None:
            raise RuntimeError("mobile.formal_host.already_bound")
        self.app = app
        from mobile_memory_presentation import MobileMemoryPresentationAuthority
        self.memory._presentation_authority = MobileMemoryPresentationAuthority(self)
        from mobile_information_journal import install_mobile_information_journal
        self._information_journal = install_mobile_information_journal(app, self)
        app.information_control.bind_final_information_observer(self._observe, strict=True)

    def reconcile_beichen_self_identity(self, app, *, retry_deferred=False):
        """Update the reserved row from the current local settings owner only."""
        from core.beichen_hub.contracts import HubLifecycleStatus
        from xingshi_self_identity import SelfIdentityConflict, reconcile_self_identity

        if retry_deferred and self._self_identity_status["state"] != "deferred":
            return
        try:
            with self.identity.authenticated_operation():
                self.governance.authorize(self.scope, action="xingshi.formal.install")
                if self._closed or self.app is not app:
                    raise XingshiAccessDenied()
                runtime, scope = app.runtime, self.cognition_scope
                if not runtime._lock.acquire(blocking=False):
                    raise XingshiAccessDenied()
                try:
                    generation = runtime.generation
                    if runtime.lifecycle_status != HubLifecycleStatus.RUNNING:
                        raise XingshiAccessDenied()
                finally:
                    runtime._lock.release()
                name = app.hub_settings.load_appearance()["ai_name"]
                self.ensure_business()
                with self._business_lock:
                    if not runtime._lock.acquire(blocking=False):
                        raise XingshiAccessDenied()
                    try:
                        if (self._closed or self.app is not app or app.runtime is not runtime
                                or runtime.generation != generation or runtime.lifecycle_status != HubLifecycleStatus.RUNNING
                                or self.cognition_scope != scope):
                            raise XingshiAccessDenied()
                        if self.namespace_registry is not None:
                            registry = self.namespace_registry
                            if scope != registry.write_scope:
                                raise XingshiAccessDenied()
                            registry.storage_authority(scope).authorize(scope, action="formal_memory.read")
                        with self.database.transaction() as db:
                            self.memory._binding(db, scope)
                            state = reconcile_self_identity(db, scope.workspace_id, name, self.now())
                            self.identity.authorize(self.scope, action="xingshi.formal.install")
                    finally:
                        runtime._lock.release()
                self._self_identity_status = {"state": state, "error_code": None}
        except SelfIdentityConflict as error:
            self._self_identity_status = {"state": "conflict", "error_code": error.code}
        except Exception:
            # No model/scheduler effect or settings rollback depends on this
            # projection. A single foreground retry may recover a busy owner.
            self._self_identity_status = {"state": "deferred",
                "error_code": "xingshi.formal.beichen_self_identity_not_ready", "retry_pending": not retry_deferred}

    def bind_automatic_organizer(self, *, execution_admission, request_tick):
        """First-party serial owner hooks; no model-supplied admission or timer."""
        from mobile_formal_automatic import MobileFormalAutomatic
        with self.identity.authenticated_operation(), self._business_lock:
            if self._formal_automatic is not None:
                raise MobileFormalHostError("xingshi.organizer.already_bound")
            view = self.cognition_view()
            driver_type, driver_host = MobileFormalAutomatic, view
            if self.namespace_registry is not None:
                from mobile_xingshi_namespace_automatic import MobileNamespaceFormalAutomatic
                driver_type, driver_host = MobileNamespaceFormalAutomatic, self
            self._formal_automatic = driver_type(driver_host,
                execution_admission=execution_admission, request_tick=request_tick)
            if view is not self:
                view._formal_automatic = self._formal_automatic
            return self._formal_automatic

    def automatic_enabled(self):
        with self.identity.authenticated_operation():
            self.governance.authorize(self.scope, action="xingshi.organizer.settings.read")
            with self.database.transaction(write=False) as db:
                row = db.execute("SELECT enabled FROM formal_settings WHERE workspace_id=?", (self.cognition_scope.workspace_id,)).fetchone()
                return bool(row and row[0])

    def automatic_status(self):
        if self._formal_automatic is not None:
            return self._formal_automatic.status()
        from mobile_formal_automatic import MobileOrganizerSqliteStore
        value = MobileOrganizerSqliteStore(self.cognition_view()).settings()
        return {"schema_version": 1, "enabled": value["enabled"], "chains": value["chains"],
            "revision": value["revision"], "timezone_name": value["timezone_name"],
            "driver_bound": False, "reason_code": "xingshi.organizer.native_port_required",
            "active_count": 0, "next_due_at_millis": None, "running_plans": [],
            "failed_plans": [], "progress": [], "deferred_kinds": ["monthly_backup"]}

    def update_automatic_settings(self, *, enabled, chains, expected_revision):
        if self._formal_automatic is not None:
            self._formal_automatic.update_settings(enabled=enabled, chains=chains, expected_revision=expected_revision)
        else:
            from mobile_formal_automatic import MobileOrganizerSqliteStore
            MobileOrganizerSqliteStore(self.cognition_view()).update_settings(enabled=enabled, chains=chains, expected_revision=expected_revision)
        return self.automatic_status()

    def automatic_definition_due_at_millis(self):
        if self.namespace_registry is not None:
            from mobile_xingshi_namespace_automatic import namespace_definition_due_at_millis
            return namespace_definition_due_at_millis(self)
        from mobile_formal_automatic import MobileOrganizerSqliteStore
        return MobileOrganizerSqliteStore(self.cognition_view()).definition_due_at_millis()

    def _discard_business(self):
        error = None
        if self._semantic_search is not None:
            try:
                self._semantic_search.close()
                self._semantic_search = None
            except BaseException as failure:
                error = failure
        if self._owned_design_workspace is not None:
            try:
                self._owned_design_workspace.stop()
                self._owned_design_workspace = None
            except BaseException as failure:
                error = error or failure
        if error is not None:
            self._business_cleanup_failed = True
            raise error
        self._semantic_search = self._business_store = self._job_queue = self._formal_kernel = self._formal_coordinator = None
        self._business_cleanup_failed = False

    def ensure_business(self):
        """Install only on explicit use; this does not start a queue worker."""
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            view = self.cognition_view()
            result = view.ensure_business()
            self._business_store, self._job_queue = view._business_store, view._job_queue
            return result
        from mobile_semantic import RustSemanticScorer
        from mobile_storage_authority import MobileStorageAuthority
        from xingshi_business import XingshiBusinessStore
        from xingshi_business_search import SqliteCognitionSemanticSearch
        from xingshi_jobs import XingshiJobQueue

        # Initialization and its callers share identity -> business -> database.
        with self.identity.authenticated_operation(), self._business_lock:
            if self._closed or self._business_cleanup_failed:
                raise MobileFormalHostError("mobile.formal_host.business_unavailable")
            if self._business_store is not None:
                with self.identity.authenticated_operation():
                    self.governance.authorize(self.scope, action="xingshi.formal.install")
                return self._business_store
            try:
                with self.identity.authenticated_operation():
                    self.governance.authorize(self.scope, action="xingshi.formal.install")
                scorer = RustSemanticScorer(getattr(self.identity, "library_path", None))
                self._semantic_search = SqliteCognitionSemanticSearch(score_port=scorer)
                with self.identity.authenticated_operation():
                    self.governance.authorize(self.scope, action="xingshi.formal.install")
                    authority = self._storage_authority()
                    jobs = XingshiJobQueue(self.database, access_port=authority)
                    business = XingshiBusinessStore(self.database, self.memory,
                        access_port=authority, canonical_port=self._canonical_port,
                        job_queue=jobs, semantic_search=self._semantic_search)
                    if self.namespace_registry is None:
                        business.sync_registered_person(self.scope)
                    elif self.scope == self.namespace_registry.write_scope:
                        business.sync_registered_person(self.scope, registration_scope=self.namespace_registry.target_scope)
                self._job_queue, self._business_store = jobs, business
                self._business_error = None
                return business
            except BaseException as error:
                self._business_error = _error_code(error)
                self._discard_business()
                raise

    def ensure_formal_kernel(self):
        from mobile_formal_kernel import MobileFormalKernel

        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            view = self.cognition_view()
            result = view.ensure_formal_kernel()
            self._formal_kernel = view._formal_kernel
            return result

        with self.identity.authenticated_operation(), self._business_lock:
            business = self.ensure_business()
            if self.app is None:
                raise MobileFormalHostError("mobile.formal_host.not_bound")
            if self._formal_kernel is None:
                try:
                    workspace = self.app.xingshi_design_workspace
                    if workspace.health()["status"] == "stopped":
                        self._owned_design_workspace = workspace
                        workspace.start()
                    self._formal_kernel = MobileFormalKernel(self.database.path.parent, self, self.app, business)
                    self._formal_kernel.authorize()
                    if hasattr(self, "original_host"):
                        self.original_host._formal_kernel = self._formal_kernel
                except BaseException as error:
                    self._business_error = _error_code(error)
                    self._discard_business()
                    raise
            return self._formal_kernel

    def formal_request(self, operation, payload):
        """Trusted in-process coordinator entry, not an additional model tool."""
        return self.ensure_formal_kernel().request(operation, payload)

    def formal_task_provider(self):
        """Reuse the original six tools with the Android execution boundary."""
        return _BoundFormalProvider(self)

    def bind_formal_activity_observer(self, observer):
        if observer is not None and not callable(observer):
            raise TypeError("formal activity observer must be callable")
        with self._formal_activity_lock:
            self._formal_activity_observer = observer

    def formal_execution_active_count(self):
        with self._formal_activity_lock:
            return self._formal_activity_count

    def _publish_formal_activity(self):
        with self._formal_activity_lock:
            observer = self._formal_activity_observer
        if observer is not None:
            observer()

    @contextmanager
    def formal_execution_activity(self):
        with self._formal_activity_lock:
            self._formal_activity_count += 1
        try:
            self._publish_formal_activity()
            yield
        finally:
            with self._formal_activity_lock:
                self._formal_activity_count -= 1
            self._publish_formal_activity()

    def validate_formal_caller(self, context):
        from core.beichen_hub.capabilities.provider import ToolExecutionContext
        if (type(context) is not ToolExecutionContext or context.current_execution_id is None
                or context.is_cancelled() or self.app is None or self._closed
                or self.app.runtime.lifecycle_status.value != "running"
                or context.runtime_generation != self.app.runtime.generation):
            raise XingshiAccessDenied("xingshi.formal.caller_inactive")
        with self.identity.authenticated_operation():
            record = self.trusted_run(str(context.run_id))
            if (record.state.status.value != "running" or record.root_event != context.root_event
                    or context.event_id != record.root_event.event_id
                    or context.source != record.root_event.source or context.actor != record.root_event.actor
                    or context.session != record.root_event.session):
                raise XingshiAccessDenied("xingshi.formal.caller_binding_mismatch")
            repository = self.app.runtime_state.tool_executions
            row = repository._database.read_one("SELECT * FROM tool_executions WHERE execution_id=?",
                (str(context.current_execution_id),))
            if row is None or row["status"] != "reserved":
                raise XingshiAccessDenied("xingshi.formal.original_execution_required")
            request = repository._decode_request(row)
            if (request.run_id != context.run_id or request.invocation_id != context.invocation_id
                    or request.execution_id != context.current_execution_id
                    or request.capability_id != "beichen.xingshi.run_formal"):
                raise XingshiAccessDenied("xingshi.formal.original_execution_mismatch")
        return record

    def run_formal_from_tool(self, payload, context):
        self.validate_formal_caller(context)
        if payload.get("action") == "status":
            return self.formal_tool_status(payload.get("run_id"))
        from xingshi_contracts import canonical_hash
        binding = {"run_id": str(context.run_id), "invocation_id": str(context.invocation_id),
            "execution_id": str(context.current_execution_id), "generation": context.runtime_generation,
            "root_event_id": str(context.root_event.event_id)}
        view = self._manual_data_view(payload["task_kind"], payload["period_key"], payload.get("source_selection"),
            "beichen_tool_" + canonical_hash(binding, self._canonical_port))
        with self.formal_execution_activity():
            result = view.ensure_manual_coordinator().enqueue_from_tool(payload, context)
            manual = getattr(self, "_formal_manual", None)
            # Exact invocation retries, including historical jobs, stay inert.
            # New tools use the same native owner as explicit UI admissions.
            if manual is not None and not result["duplicate"]:
                manual.arm(result["run_id"])
            return result

    def formal_response_ready(self, beichen_run_id, generation):
        if self.app is None or generation != self.app.runtime.generation:
            return
        manual = getattr(self, "_formal_manual", None)
        if manual is not None:
            manual.worker_finished(beichen_run_id, generation)
        automatic = getattr(self, "_formal_automatic", None)
        if automatic is not None and automatic.active_job_count():
            automatic._request_tick()

    def formal_child_finished(self, beichen_run_id, generation):
        self.formal_response_ready(beichen_run_id, generation)
        if self.namespace_registry is not None:
            for view in tuple(self._cognition_views.values()):
                if view._formal_coordinator is not None:
                    view._formal_coordinator.settle_tool_child(beichen_run_id, generation=generation)
            return
        coordinator = self._formal_coordinator
        if coordinator is not None:
            coordinator.settle_tool_child(beichen_run_id, generation=generation)

    def formal_tool_status(self, run_id=None):
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            if run_id is not None:
                return self._data_view_for_formal_run(run_id).formal_tool_status(run_id)
            value = self.cognition_view().formal_tool_status()
            result = {**value, "tasks": [{**item, "period_heads": [], "source_progress": {"sources": []}}
                                        for item in value["tasks"]]}
            for scope in self.cognition_scopes:
                value = self.cognition_view(scope).formal_tool_status()
                for target, source in zip(result["tasks"], value["tasks"]):
                    target["period_heads"].extend({**head, "source_workspace_id": scope.workspace_id}
                                                for head in source.get("period_heads", []))
                    if "source_progress" in source:
                        target["source_progress"]["sources"].append({"source_workspace_id": scope.workspace_id,
                                                                  **source["source_progress"]})
            return result
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from mobile_formal_coordinator import MODEL_KINDS
        readiness = self.manual_status(run_id)
        business = self.ensure_business()
        with business._transaction(self.scope, "read", write=False) as db:
            settings = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                (self.scope.workspace_id,)).fetchone()
            progress = {row["period_kind"]: dict(row) for row in db.execute(
                "SELECT period_kind,count(*) AS consumed_count,max(organizer_input_seq) AS last_consumed_input_seq "
                "FROM formal_run_input_consumptions WHERE workspace_id=? GROUP BY period_kind",
                (self.scope.workspace_id,))}
            heads = {kind: [dict(row) for row in db.execute(
                "SELECT period_key,head_run_id,head_generation FROM formal_period_heads "
                "WHERE workspace_id=? AND task_kind=? ORDER BY period_key DESC LIMIT 10",
                (self.scope.workspace_id, kind))] for kind in MODEL_KINDS}
        timezone_name = settings[0]
        return {"action": "status", "observed_at": datetime.fromtimestamp(self.now() / 1000,
            ZoneInfo(timezone_name)).isoformat(), "timezone_name": timezone_name,
            "tasks": [{"task_kind": kind, "ready": readiness["ready"],
                "reason_code": readiness["reason_code"], "period_heads": heads[kind],
                "source_progress": progress.get(kind, {"period_kind": kind,
                    "consumed_count": 0, "last_consumed_input_seq": None})} for kind in sorted(MODEL_KINDS)]
                + [{"task_kind": "monthly_backup", "ready": False, "reason_code": "xingshi.formal.manual_task_unavailable"}],
            "run": readiness.get("run"),
            "rules": ["Acceptance is not completion; use the returned run_id for status, never resubmit it.",
                "Only completed/completed_noop original finalize advances source consumption; failure/cancellation does not.",
                "period_key names the content period in the configured timezone, not the trigger date.",
                "New weekly/monthly formal requests require an already-ended content period; completed historical periods remain valid.",
                "New daily/yearly sources stop at actual host time, never a future calendar end; current-year plans remain plans, not future experiences.",
                "Use actual source IDs and existing source-selection rules; do not set watermarks.",
                "Default month/year sources are weekly/monthly records; memory queries and existing period_reflection_v2 host rules remain available.",
                "Monthly backup remains unavailable on this Android host."]}

    def validate_formal_tool_context(self, context):
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            return self._data_view_for_execution(str(context.run_id)).validate_formal_tool_context(context)
        kernel = self._formal_kernel
        if kernel is None:
            raise XingshiAccessDenied("xingshi.formal.execution_not_bound")
        if self.app.runtime.lifecycle_status.value != "running":
            raise XingshiAccessDenied("xingshi.formal.runtime_not_running")
        with self.identity.authenticated_operation():
            record = self._formal_record(str(context.run_id))
        if context.root_event is None or context.root_event != record.root_event:
            raise XingshiAccessDenied("xingshi.formal.execution_binding_mismatch")
        binding = kernel.trusted_execution(str(context.run_id), record)
        kernel.business.assert_model_step(self.scope, binding["formal_run_id"], binding["step_id"],
            binding["source_manifest_sha256"], attempt=binding["attempt"])
        return binding

    def manual_status(self, run_id=None):
        """Read readiness without installing a kernel, worker or model task."""
        if self.namespace_registry is not None and not hasattr(self, "original_host") and run_id is not None:
            return self._data_view_for_formal_run(run_id).manual_status(run_id)
        reason = None
        if self._closed or self._business_cleanup_failed:
            reason = "xingshi.formal.host_unavailable"
        else:
            try:
                with self.identity.authenticated_operation():
                    self.governance.authorize(self.scope, action="xingshi.formal.manual_status")
            except Exception:
                reason = "xingshi.formal.auth_scope_changed"
        local_reason = reason
        if reason is None:
            if self.app is None:
                reason = "xingshi.formal.runtime_not_configured"
            elif self.app.runtime.lifecycle_status.value != "running":
                reason = "xingshi.formal.runtime_not_running"
            else:
                health = self.app.llm_core_runtime.health_snapshot()
                if not health["processor"]["running"]:
                    reason = "xingshi.formal.model_runtime_not_running"
                elif not any(item.get("selectable") is True and "chat" in item.get("operations", [])
                             for item in self.app.available_model_routes()):
                    reason = "xingshi.formal.model_route_unavailable"
                else:
                    from core.beichen_hub.prompting.manager import _FORMAL_LONG_TASK_CAPABILITIES
                    tools = self.app.capability_registry.inspection_snapshot()["tools"]
                    registered = {item["capability_id"] for item in tools if item["enabled"] and item["llm_callable"]}
                    if not _FORMAL_LONG_TASK_CAPABILITIES <= registered:
                        reason = "xingshi.formal.catalog_incomplete"
        result = {"ready": reason is None, "reason_code": reason, "automatic_organizing": self.automatic_enabled() if reason is None else False,
                  "coordinator_initialized": self._formal_coordinator is not None,
                  "supported_manual_kinds": ["daily_event", "daily_cognition_and_temporary_knowledge",
                      "daily_relationship_and_organization", "weekly_journal", "monthly_journal", "yearly_journal"],
                  "deferred_manual_kinds": ["monthly_backup"]}
        if run_id is not None:
            if local_reason is None:
                coordinator = self.ensure_manual_coordinator(execution=False)
                result["run"] = coordinator.status(run_id)
                result["coordinator_initialized"] = True
            else:
                result["run"] = None
                result["run_reason_code"] = local_reason
        return result

    def ensure_manual_coordinator(self, *, execution=True):
        from mobile_formal_coordinator import MobileFormalCoordinator, MobileFormalCoordinatorError
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            view = self.cognition_view()
            result = view.ensure_manual_coordinator(execution=execution)
            self._formal_coordinator = view._formal_coordinator
            return result
        if execution:
            status = self.manual_status()
            if not status["ready"]:
                raise MobileFormalCoordinatorError(status["reason_code"])
        with self.identity.authenticated_operation(), self._business_lock:
            if not execution:
                self.ensure_business()
            if self._formal_coordinator is None:
                self._formal_coordinator = MobileFormalCoordinator(self, execution=execution)
            elif execution:
                self._formal_coordinator._initialize_execution()
            return self._formal_coordinator

    def enqueue_manual(self, task_kind, period_key, *, invocation_id, source_selection=None, route=None):
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            return self._manual_data_view(task_kind, period_key, source_selection, invocation_id).enqueue_manual(
                task_kind, period_key, invocation_id=invocation_id, source_selection=source_selection, route=route)
        status = self.manual_status()
        if not status["ready"]:
            from mobile_formal_coordinator import MobileFormalCoordinatorError
            # A new rejected request must not activate business resources. Only
            # an existing exact invocation gets the full local readonly path.
            with self.identity.authenticated_operation():
                self.governance.authorize(self.scope, action="xingshi.formal.manual_read")
                with self.database.transaction(write=False) as db:
                    registered = db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_formal_manual_invocations' AND type='table'").fetchone()
                    if registered:
                        registered = db.execute("SELECT 1 FROM mobile_formal_manual_invocations WHERE workspace_id=? AND invocation_id=?",
                            (self.scope.workspace_id, invocation_id)).fetchone()
            if not registered:
                raise MobileFormalCoordinatorError(status["reason_code"])
        return self.ensure_manual_coordinator(execution=False).enqueue_manual(task_kind, period_key,
            invocation_id=invocation_id, source_selection=source_selection, route=route)

    def advance_manual(self, run_id):
        return self._data_view_for_formal_run(run_id).ensure_manual_coordinator().advance(run_id)

    def cancel_manual(self, run_id, *, expected_job_revision, expected_job_id=None, intent="cancel"):
        return self._data_view_for_formal_run(run_id).ensure_manual_coordinator(execution=False).cancel(
            run_id, expected_job_revision=expected_job_revision, expected_job_id=expected_job_id, intent=intent)

    def list_manual(self, *, limit=25, offset=0):
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            from mobile_formal_coordinator import MobileFormalCoordinator, MobileFormalCoordinatorError
            if type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or not 0 <= offset <= 1_000_000:
                raise MobileFormalCoordinatorError("xingshi.formal.invalid_page")
            self.namespace_registry.require_active()
            page_scopes = tuple(self.cognition_scopes)
            workspaces = tuple(scope.workspace_id for scope in self.cognition_scopes)
            with self.identity.authenticated_operation():
                for scope in self.cognition_scopes:
                    self.namespace_registry.storage_authority(scope).authorize(scope, action="xingshi.formal.manual_read")
                with self.database.transaction(write=False) as db:
                    page_epoch = MobileFormalCoordinator._read_epoch(db)
                    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    registrations = ["SELECT workspace_id,run_id FROM " + table for table in
                        ("mobile_formal_manual_invocations", "mobile_formal_automatic_invocations") if table in tables]
                    if not registrations:
                        return {"records": [], "total": 0, "offset": offset, "limit": limit}
                    query = """ FROM (""" + " UNION ALL ".join(registrations) + """
                        ) invocation JOIN formal_runs run ON run.run_id=invocation.run_id
                        AND run.workspace_id=invocation.workspace_id WHERE invocation.workspace_id IN (""" + ",".join("?" for _ in workspaces) + """ )
                        AND NOT EXISTS(SELECT 1 FROM mobile_xingshi_restored_ids old
                            WHERE old.kind='run' AND old.record_id=run.run_id)"""
                    selected = [(row[0], row[1]) for row in db.execute("SELECT run.run_id,invocation.workspace_id" + query +
                        " ORDER BY run.rowid DESC,run.run_id LIMIT ? OFFSET ?", (*workspaces, limit, offset))]
                    total = db.execute("SELECT count(*)" + query, workspaces).fetchone()[0]
            groups, projected, guarded = {}, {}, []
            for run_id, workspace_id in selected:
                groups.setdefault(workspace_id, []).append(run_id)
            for workspace_id, run_ids in groups.items():
                scopes = [scope for scope in self.cognition_scopes if scope.workspace_id == workspace_id]
                if len(scopes) != 1:
                    raise XingshiAccessDenied("mobile.xingshi_restore.data_scope_not_owned")
                view = self.cognition_view(scopes[0])
                coordinator = view.ensure_manual_coordinator(execution=False)
                batch = coordinator._status_batch_with_proof(run_ids)
                values = batch["records"]
                guarded.append((coordinator, batch["token"]))
                projected.update({value["run_id"]: {**value, "source_workspace_id": workspace_id} for value in values})
            with self.identity.authenticated_operation():
                self.namespace_registry.require_active()
                if tuple(self.cognition_scopes) != page_scopes:
                    raise XingshiAccessDenied("xingshi.formal.auth_scope_changed")
                for scope in self.cognition_scopes:
                    self.namespace_registry.storage_authority(scope).authorize(scope, action="xingshi.formal.manual_read")
                with self.database.transaction(write=False) as db:
                    if MobileFormalCoordinator._read_epoch(db)[1] != page_epoch[1]:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
                    current_selected = [(row[0], row[1]) for row in db.execute("SELECT run.run_id,invocation.workspace_id" + query +
                        " ORDER BY run.rowid DESC,run.run_id LIMIT ? OFFSET ?", (*workspaces, limit, offset))]
                    current_total = db.execute("SELECT count(*)" + query, workspaces).fetchone()[0]
                    if current_selected != selected or current_total != total:
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
                # No outer SQLite transaction while each namespace proves its
                # own scope. Each token permits at most one full readonly redo.
                for coordinator, token in guarded:
                    coordinator._revalidate_status_token(token)
                with self.database.transaction(write=False) as db:
                    final_epoch = MobileFormalCoordinator._read_epoch(db)
                    if any(token["epoch"] != final_epoch for _, token in guarded):
                        raise MobileFormalCoordinatorError("xingshi.formal.manual_read_snapshot_changed")
            return {"records": [projected[run_id] for run_id, _ in selected],
                "total": total, "offset": offset, "limit": limit}
        return self.ensure_manual_coordinator(execution=False).list_manual(limit=limit, offset=offset)

    def recover_manual(self, run_id, *, expected_job_revision, expected_checkpoint_revision):
        return self._data_view_for_formal_run(run_id).ensure_manual_coordinator().recover(run_id,
            expected_job_revision=expected_job_revision, expected_checkpoint_revision=expected_checkpoint_revision)

    def _formal_record(self, run_id):
        self.governance.authorize(self.scope, action="xingshi.formal.read_execution")
        if self.app is None:
            raise XingshiAccessDenied()
        # Unlike Runtime.get_run_record, this read cannot expire interactions.
        record = self.app.runtime_state.run_repository.get(run_id)
        if (record is None or record.state.status.value != "running"
                or record.root_event.source.metadata.get("beichen_trusted_host_scope")
                != self.governance.trusted_host_scope(record.root_event.session.session_id)):
            raise XingshiAccessDenied("mobile.formal_host.task_run_inactive")
        return record

    def _task_bound_cognition(self, run_id, payload):
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            return self._data_view_for_execution(run_id)._task_bound_cognition(run_id, payload)
        kernel = self.ensure_formal_kernel()
        with self.identity.authenticated_operation():
            record = self._formal_record(run_id)
        binding = kernel.trusted_execution(run_id, record)
        verified_root = record.root_event.model_copy(deep=True)
        if (not isinstance(payload, dict)
                or payload.get("formal_run_id") != binding["formal_run_id"]
                or payload.get("formal_step_id") != binding["step_id"]):
            raise XingshiAccessDenied("mobile.formal_host.task_binding_mismatch")
        # Freeze pages, indexing and native scoring own their short guards. Never
        # wrap this call in _request_authenticated's whole-operation guard.
        result = kernel.business.prepare_task_bound_cognition(self.scope, payload, self.now())
        with self.identity.authenticated_operation():
            record = self._formal_record(run_id)
        current = kernel.business.get_execution(self.scope, beichen_run_id=run_id)
        if current != binding or record.root_event != verified_root:
            raise XingshiAccessDenied("mobile.formal_host.task_binding_mismatch")
        kernel.authorize()
        return result

    def validate_formal_knowledge(self, run_id, item):
        """The formal stage's own selector/CAS check; never a direct mutation."""
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            return self._data_view_for_execution(run_id).validate_formal_knowledge(run_id, item)
        kernel = self.ensure_formal_kernel()
        with self.identity.authenticated_operation():
            record = self._formal_record(run_id)
            binding = kernel.trusted_execution(run_id, record)
        if record.root_event.source.metadata.get("formal_task_kind") != "daily_cognition_and_temporary_knowledge":
            from xingshi_contracts import XingshiInvalidRequest
            raise XingshiInvalidRequest("xingshi.formal.knowledge_task_not_allowed")
        with kernel.business._transaction(self.scope, "validate_knowledge_stage", write=False) as db:
            kernel.business._query_binding(db, self.scope, {"formal_run_id": binding["formal_run_id"],
                "formal_step_id": binding["step_id"], "source_manifest_sha256": binding["source_manifest_sha256"],
                "source_refs": item.get("source_refs", [])})
            current = kernel.business._validate_knowledge_operation(db, self.scope, item)
        operation = item.get("knowledge_action", "create")
        return "already_present" if operation == "create" and current is not None else {
            "create": "created", "update": "updated", "delete": "deleted"}[operation]

    def _cognition_read_record(self, run_id):
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            return self._data_view_for_execution(run_id)._cognition_read_record(run_id)
        if self.app is None or self.app.runtime.lifecycle_status.value != "running":
            raise XingshiAccessDenied("xingshi.formal.runtime_not_running")
        with self.identity.authenticated_operation():
            record = self.trusted_run(run_id, read_only=True)
            if record.state.status.value != "running":
                raise XingshiAccessDenied("mobile.formal_host.task_run_inactive")
        if record.root_event.source.metadata.get("context_policy") == "formal_input_only":
            if self._formal_kernel is None:
                raise XingshiAccessDenied("xingshi.formal.execution_not_bound")
            binding = self._formal_kernel.trusted_execution(run_id, record)
            self._formal_kernel.business.assert_model_step(self.scope, binding["formal_run_id"],
                binding["step_id"], binding["source_manifest_sha256"], attempt=binding["attempt"])
        return record

    def _cognition_read(self, run_id, operation, payload):
        # Both original D0 read tools remain usable in ordinary trusted Runs.
        # Formal roots additionally require their durable execution and lease.
        record = self._cognition_read_record(run_id)
        verified_root = record.root_event.model_copy(deep=True)
        business = self.ensure_business()
        if self.namespace_registry is not None and not hasattr(self, "original_host"):
            view = self._data_view_for_execution(run_id)
            if record.root_event.source.metadata.get("context_policy") == "formal_input_only":
                return view._cognition_read(run_id, operation, payload)
            from mobile_xingshi_namespace_tools import MobileXingshiNamespaceTools
            tools = MobileXingshiNamespaceTools(self)
            tools.prepare(operation, payload)
            result = tools.cognition_read(operation, payload)
        else:
            result = (business.get_cognition_chunk(self.scope, payload) if operation == "xingshi.cognition.get"
                      else business.audit_cognition(self.scope, payload))
        current = self._cognition_read_record(run_id)
        if current.root_event != verified_root:
            raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")
        return result

    def _observe(self, information, reason):
        self.catch_up()

    def _clear_memory_ingest_block(self):
        self._memory_ingest_block = None
        self._memory_ingest_block_scope = None
        if self._last_error == LogicalMemoryMaterialBudgetError.code:
            self._last_error = None

    def _record_memory_material_failure(self, error, scope, *, stage, source_high_watermark=None):
        diagnostic = error.diagnostic()
        if not isinstance(diagnostic, dict) or not isinstance(diagnostic.get("source"), dict):
            self._clear_memory_ingest_block()
            return
        watermark = self.memory.formal_memory_m01_watermark(scope)
        self._memory_ingest_block = {**diagnostic, "stage": stage,
            "highest_contiguous_origin_m01_seq": watermark,
            "source_high_watermark": source_high_watermark,
            "attempted_at_unix_ms": self.now(), "last_attempt_only": True}
        self._memory_ingest_block_scope = (self.scope, scope)
        self._last_error = error.code

    @authenticated_operation
    def catch_up(self):
        if self.app is None:
            raise RuntimeError("mobile.formal_host.not_bound")
        with self._sync_lock:
            self.governance.authorize(self.scope, action="formal_memory.ingest")
            scope = self.cognition_scope
            page = None
            try:
                for _ in range(512):
                    cursor = self.memory.formal_memory_m01_watermark(scope)
                    raw = self.app.experience_journal.page(cursor=cursor, limit=50)
                    page = M01Page.from_experience_page(raw.model_dump(mode="json"), expected_cursor=cursor,
                        snapshot_resolver=lambda item: self._information_journal.resolve(item, scope))
                    if not page.entries:
                        if page.source_high_watermark != cursor:
                            raise RuntimeError("mobile.formal_host.source_gap")
                        self._last_error = None
                        self._clear_memory_ingest_block()
                        return cursor
                    lease = uuid.uuid4().hex
                    self.memory.acquire_organizer_write_lease(scope, lease_id=lease, holder_id=self._holder, lease_duration_ms=30_000, now_unix_ms=self.now())
                    try:
                        self.memory.ingest_m01_page(scope, page, write_lease_id=lease, holder_id=self._holder, ingested_at_unix_ms=self.now())
                    finally:
                        self.memory.release_organizer_write_lease(scope, lease_id=lease, holder_id=self._holder, released_at_unix_ms=self.now())
                    if not page.has_more:
                        self._last_error = None
                        self._clear_memory_ingest_block()
                        return page.next_source_cursor
                raise RuntimeError("mobile.formal_host.catchup_budget_exhausted")
            except BaseException as error:
                self._clear_memory_ingest_block()
                if isinstance(error, LogicalMemoryMaterialBudgetError):
                    self._record_memory_material_failure(error, scope, stage="m01_ingest",
                        source_high_watermark=page.source_high_watermark if page is not None else None)
                self._last_error = getattr(error, "code", type(error).__name__)
                raise

    def trusted_run(self, run_id, *, read_only=False):
        self.governance.authorize(self.scope, action="formal_memory.read")
        if self.app is None:
            raise XingshiAccessDenied()
        reader = self.app.runtime_state.run_repository.get if read_only else self.app.runtime.get_run_record
        record = reader(run_id)
        if record is None:
            raise XingshiAccessDenied("mobile.formal_host.task_run_inactive")
        feedback = getattr(self, "_workspace_feedback", None)
        if (record.root_event.metadata.get("beichen_agent_task_feedback") is True
                and record.root_event.source.metadata.get("mobile_workspace") is not None):
            if feedback is None:
                raise XingshiAccessDenied("mobile.formal_host.feedback_not_registered")
            source = feedback.source_for_run(str(record.state.run_id))
            if source.run_id != str(record.state.run_id):
                raise XingshiAccessDenied("mobile.formal_host.feedback_scope_mismatch")
            return record
        if record.root_event.metadata.get("beichen_agent_task_feedback") is True:
            owner_id = (self.workbench_gateway.registered_feedback_owner(run_id, record)
                        if self.workbench_gateway is not None else None)
            if owner_id is None or owner_id == run_id:
                raise XingshiAccessDenied("mobile.formal_host.feedback_not_registered")
            owner = reader(owner_id)
            if owner is None:
                raise XingshiAccessDenied("mobile.formal_host.feedback_not_registered")
            owner_expected = self.governance.trusted_host_scope(owner.root_event.session.session_id)
            if (owner.root_event.source.metadata.get("beichen_trusted_host_scope") != owner_expected
                    or owner.root_event.session.session_id != record.root_event.session.session_id):
                raise XingshiAccessDenied("mobile.formal_host.feedback_scope_mismatch")
        expected = self.governance.trusted_host_scope(record.root_event.session.session_id)
        actual = record.root_event.source.metadata.get("beichen_trusted_host_scope")
        if actual != expected:
            self._require_reproved_workspace_run(record, actual, expected)
        else:
            source = self._workspace_source(record)
            if source is not None and source.has_native_person_basis:
                source.require_native_person(self.identity)
        return record

    def _business_request_run(self, run_id, operation, payload, scheduled_read_context, scheduled_runtime):
        if scheduled_read_context is None:
            return self.trusted_run(run_id)
        from core.beichen_hub.capabilities.provider import ToolExecutionContext
        from core.beichen_hub.capabilities.yichen_gateway import (
            XINGSHI_BUSINESS_GET_OPERATION, XINGSHI_BUSINESS_QUERY_OPERATION, _normalize_gateway_payload,
        )
        from core.beichen_hub.contracts import CapabilitySideEffect, HubRunPhase, HubRunStatus
        from core.beichen_hub.errors import HubRuntimeError
        from mobile_automatic_tasks import match_original_automatic_run
        from mobile_conversation_routes import MobileConversationRouter

        tool = {XINGSHI_BUSINESS_QUERY_OPERATION: "query_business",
                XINGSHI_BUSINESS_GET_OPERATION: "get_business"}.get(operation)
        context, app = scheduled_read_context, self.app
        denied = "mobile.formal_host.run_scope_mismatch"
        if (tool is None or type(context) is not ToolExecutionContext or self._closed or app is None
                or str(context.run_id) != run_id or context.current_execution_id is None):
            raise XingshiAccessDenied(denied)
        self.governance.authorize(self.scope, action="formal_memory.read")
        runtime, state = app.runtime, app.runtime_state
        router = getattr(runtime, "_scheduled_response_router", None)
        runs, schedules, executions = state.run_repository, state.schedules, state.tool_executions
        if (runtime is not scheduled_runtime or type(router) is not MobileConversationRouter
                or router.host is not self or router.owner.app is not app
                or runtime._repository is not runs or runs._database is not state._database
                or schedules._database is not state._database or executions._database is not state._database):
            raise XingshiAccessDenied(denied)
        try:
            record = runs.get(run_id)
        except HubRuntimeError as error:
            raise XingshiAccessDenied(denied) from error
        if (not router.is_scheduled_run(record) or record.state.status != HubRunStatus.RUNNING
                or record.execution_generation != context.runtime_generation or not record.execution_lease_id
                or record.state.phase != HubRunPhase.EXECUTING_TOOL
                or record.state.current_invocation_id != context.invocation_id
                or context.root_event != record.root_event or context.event_id != record.root_event.event_id
                or context.source != record.root_event.source or context.actor != record.root_event.actor
                or context.session != record.root_event.session):
            raise XingshiAccessDenied(denied)
        row = executions._database.read_one("SELECT * FROM tool_executions WHERE execution_id=?",
            (str(context.current_execution_id),))
        if row is None or row["status"] != "reserved":
            raise XingshiAccessDenied(denied)
        request = executions._decode_request(row)
        if (request.run_id != context.run_id or request.invocation_id != context.invocation_id
                or request.execution_id != context.current_execution_id
                or request.runtime_generation != context.runtime_generation
                or request.capability_id != "beichen.xingshi." + tool or request.side_effect != CapabilitySideEffect.READ
                or _normalize_gateway_payload(operation, request.arguments) != payload):
            raise XingshiAccessDenied(denied)
        try:
            occurrence = match_original_automatic_run(schedules, runs, record)
            if occurrence is None or occurrence.status.value not in {"claimed", "submitted"}:
                raise XingshiAccessDenied(denied)
            # This proves the current local creator/owner without resolving a
            # target, sending anything, or granting authority to other tools.
            router._scheduled_target(record)
        except (HubRuntimeError, ValueError) as error:
            raise XingshiAccessDenied(denied) from error
        return record

    def _require_reproved_workspace_run(self, record, actual, expected):
        generation = "desktop_worker_generation"
        if (type(actual) is not dict or set(actual) != set(expected)
                or type(actual[generation]) is not int or actual[generation] < 1
                or any(actual[name] != expected[name] for name in expected if name != generation)):
            raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")
        with self.identity.authenticated_operation() as snapshot:
            self.governance.authorize(self.scope, action="formal_memory.read")
            if self.governance.trusted_host_scope(record.root_event.session.session_id) != expected:
                raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")
            source = self._workspace_source(record)
            if (source is None or source.origin_route_version != "pdi.desktop.v2"
                    or not source.has_native_person_basis or not source.has_reproved_execution_basis
                    or source._selector_source_json is None):
                raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")
            from mobile_workspace.identity_port import selector_source
            execution = json.loads(source._execution_basis_json)
            current = selector_source(self.identity, execution["peer_handle"], store=source._store, current=snapshot)
            if json.loads(source._selector_source_json) != current:
                raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")
            # Reproof changes only its current read basis, never the frozen root
            # scope, admission, issued snapshot, route, or social/governance data.
            self.governance.workspace_native_person(source).require_internal()

    def _workspace_source(self, record):
        if record.root_event.source.metadata.get("mobile_workspace") is None:
            return None
        store = self._workspace_store
        if store is None or store.host is not self or store.database is not self.database:
            raise XingshiAccessDenied("mobile.formal_host.workspace_source_unavailable")
        source = store.source_for_event(record.root_event)
        if source is None or source.run_id != str(record.state.run_id):
            raise XingshiAccessDenied("mobile.formal_host.workspace_run_mismatch")
        return source

    @authenticated_operation
    def workspace_native_person_projection(self, run_id):
        record = self.trusted_run(run_id)
        feedback = self._workspace_feedback_source(record)
        source = feedback.owner_source if feedback is not None else self._workspace_source(record)
        if source is None or not source.has_native_person_basis:
            raise XingshiAccessDenied("mobile.formal_host.native_person_basis_required")
        return self.governance.workspace_native_person(source)

    def _workspace_feedback_source(self, record):
        if (record.root_event.metadata.get("beichen_agent_task_feedback") is not True
                or record.root_event.source.metadata.get("mobile_workspace") is None):
            return None
        feedback = getattr(self, "_workspace_feedback", None)
        if feedback is None:
            raise XingshiAccessDenied("mobile.formal_host.feedback_not_registered")
        return feedback.source_for_run(str(record.state.run_id))

    def _workspace_request_source(self, run_id):
        if self.app is None or self._workspace_store is None:
            return None
        from core.beichen_hub.errors import HubRuntimeError, HUB_RUN_NOT_FOUND
        try:
            record = self.app.runtime_state.run_repository.get(run_id)
        except HubRuntimeError as error:
            if error.code != HUB_RUN_NOT_FOUND:
                raise
            return None
        if record.root_event.source.metadata.get("mobile_workspace") is None:
            return None
        checked = self.trusted_run(run_id)
        feedback = self._workspace_feedback_source(checked)
        return feedback.owner_source if feedback is not None else self._workspace_source(checked)

    def _current_self_projection(self, payload):
        from mobile_governance_identity import resolve_exact_identity
        from xingshi_self_identity import BEICHEN_SELF_PERSON_ID, SelfIdentityConflict, read_self_identity

        if self._closed or self.app is None or self._self_identity_status["state"] == "conflict":
            return {"status": "unavailable"}
        scope = self.cognition_scope
        if self.namespace_registry is not None:
            registry = self.namespace_registry
            if scope != registry.write_scope:
                return {"status": "unavailable"}
            registry.storage_authority(scope).authorize(scope, action="formal_memory.read")
        with self.database.transaction(write=False) as db:
            self.memory._binding(db, scope)
            result = resolve_exact_identity(db, scope.workspace_id, payload["ingress_domain"],
                payload["stable_endpoint"], payload["channel_account_id"])
            if result.get("person_id") != BEICHEN_SELF_PERSON_ID:
                return result if result["status"] == "unavailable" else {"status": "unresolved"}
            try:
                if read_self_identity(db, scope.workspace_id) is None:
                    return {"status": "unavailable"}
            except SelfIdentityConflict:
                return {"status": "unavailable"}
        return result

    def _require_workspace_subject(self, source, person_id, permission_group_id=None):
        if source.incoming["actor"]["kind"] != "user":
            raise XingshiAccessDenied("mobile.formal_host.workspace_actor_not_person")
        resolved = self.governance.resolve_identity("external_channel", "yichen_framework:" + source.workspace_id,
            source.incoming["actor"]["account_id"])
        if (resolved.get("status") != "resolved" or resolved.get("person_id") != person_id
                or (permission_group_id is not None and resolved.get("permission_group_id") != permission_group_id)):
            raise XingshiAccessDenied("mobile.formal_host.workspace_subject_mismatch")

    def context_scope(self, query):
        record = self.trusted_run(str(query.run_id))
        if str(record.root_event.event_id) != str(query.root_event_id):
            raise XingshiAccessDenied("mobile.formal_host.query_scope_mismatch")
        self.catch_up()
        final = self.app.information_control.final_information_for_event(str(query.root_event_id))
        if final is None:
            raise XingshiAccessDenied("mobile.formal_host.final_origin_unavailable")
        if (final.path.activity_scope != query.session_id
                or final.path.ingress_domain.value != query.source_adapter
                or final.path.stable_endpoint != query.source_instance_id):
            raise XingshiAccessDenied("mobile.formal_host.query_path_mismatch")
        return TrustedContextScope(self.cognition_scope, final.path)

    def request(self, run_id, operation, payload, *, business_mutation_id=None, scheduled_read_context=None):
        scheduled_runtime = None
        if scheduled_read_context is not None:
            from core.beichen_hub.capabilities.provider import ToolExecutionContext
            if (type(scheduled_read_context) is not ToolExecutionContext
                    or operation not in {"xingshi.business.query", "xingshi.business.get"}):
                raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")
            scheduled_runtime = self.app.runtime if self.app is not None else None
            self._require_scheduled_read_runtime(scheduled_runtime, scheduled_read_context)
        if operation == _COGNITION_PREPARE:
            return self._task_bound_cognition(run_id, payload)
        if operation in {"xingshi.cognition.get", "xingshi.cognition.audit"}:
            return self._cognition_read(run_id, operation, payload)
        if self.governance_gateway is not None:
            from mobile_governance_gateway import OPERATIONS as GOVERNANCE_OPERATIONS
            if operation in GOVERNANCE_OPERATIONS:
                return self.governance_gateway.request(run_id, operation, payload)
        if self.workbench_gateway is not None:
            from workbench_beichen_gateway import OPERATIONS
            if operation in OPERATIONS:
                # The gateway checks its scope without holding the identity
                # lock across Workbench coordinator/provider locks.
                return self.workbench_gateway.request(run_id, operation, payload)
        if operation in {"xingshi.business.query", "xingshi.business.get", "xingshi.business.mutate"}:
            from mobile_cognition_tools import GET_DATASETS, QUERY_DATASETS
            from mobile_business_mutation_contract import BUSINESS_MUTATION_ACTIONS
            from xingshi_contracts import XingshiInvalidRequest
            if not isinstance(payload, dict) or not isinstance(payload.get("dataset"), str):
                raise XingshiInvalidRequest()
            dataset = payload["dataset"]
            scheduled_lease = None
            business = tools = None
            if operation != "xingshi.business.mutate" and dataset in {"formal_memory", "formal_memory_dialogue"}:
                pass  # Recall has no business-owner preparation phase.
            else:
                if operation == "xingshi.business.mutate" and payload.get("action") not in BUSINESS_MUTATION_ACTIONS.get(dataset, ()):
                    raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
                if operation == "xingshi.business.query" and dataset not in QUERY_DATASETS:
                    raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
                if operation == "xingshi.business.get" and dataset not in GET_DATASETS:
                    raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
                # Keep the business-owner lock outside the native identity guard.
                with self.identity.authenticated_operation():
                    preflight = self._business_request_run(run_id, operation, payload, scheduled_read_context, scheduled_runtime)
                if scheduled_read_context is not None:
                    scheduled_lease = preflight.execution_lease_id
                business = self.ensure_business()
                if self.namespace_registry is not None and operation != "xingshi.business.mutate":
                    from mobile_xingshi_namespace_tools import MobileXingshiNamespaceTools
                    tools = MobileXingshiNamespaceTools(self)
                    tools.prepare(operation, payload)
            result = self._request_authenticated(run_id, operation, payload, business=business,
                namespace_tools=tools, business_mutation_id=business_mutation_id,
                scheduled_read_context=scheduled_read_context, scheduled_runtime=scheduled_runtime,
                scheduled_lease=scheduled_lease)
            if scheduled_read_context is not None:
                self._require_scheduled_read_runtime(scheduled_runtime, scheduled_read_context)
            return result
        return self._request_authenticated(run_id, operation, payload)

    def _require_scheduled_read_runtime(self, runtime, context):
        from core.beichen_hub.contracts import HubLifecycleStatus
        # Runtime and coordinator acquire locks; do not take them while pinning
        # identity. Inside that guard the durable run/lease is checked again.
        if (self._closed or self.app is None or self.app.runtime is not runtime
                or runtime.lifecycle_status != HubLifecycleStatus.RUNNING
                or runtime.generation != context.runtime_generation or context.is_cancelled()):
            raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")

    @authenticated_operation
    def _request_authenticated(self, run_id, operation, payload, *, business=None, namespace_tools=None,
                               business_mutation_id=None, scheduled_read_context=None,
                               scheduled_runtime=None, scheduled_lease=None):
        if operation == "xingshi.identity.resolve":
            from xingshi_self_identity import SELF_CHANNEL

            source = self._workspace_request_source(run_id)
            if source is not None and source.origin_route_version is not None:
                expected = {"ingress_domain": "external_channel", "stable_endpoint": "yichen_framework:" + source.workspace_id,
                    "channel_account_id": source.incoming["actor"]["account_id"]}
                if payload != expected:
                    raise XingshiAccessDenied("mobile.formal_host.workspace_identity_path_mismatch")
                if source.has_native_person_basis:
                    raise XingshiAccessDenied("mobile.formal_host.native_person_projection_required")
                if source.incoming["actor"]["kind"] == "bot":
                    if source.issued is None or source.issued.event.origin.source_ref is None:
                        return {"status": "unresolved"}
                    return self._current_self_projection(payload)
            elif source is None and payload == dict(zip(
                    ("ingress_domain", "stable_endpoint", "channel_account_id"), SELF_CHANNEL)):
                from core.beichen_hub.information_control.contracts import InformationActorKind
                record = self.trusted_run(run_id)
                information = self.app.runtime_state.information_adapter.adapt(record.root_event)
                if (information.actor.kind == InformationActorKind.BEICHEN
                        and (information.path.ingress_domain.value, information.path.stable_endpoint,
                             information.actor.channel_account_id) == SELF_CHANNEL):
                    return self._current_self_projection(payload)
                return {"status": "unresolved"}
            return self.governance.resolve_identity(**payload)
        if operation == "beichen.governance.project":
            source = self._workspace_request_source(run_id)
            if source is not None and source.origin_route_version is not None:
                if source.has_native_person_basis:
                    return self.governance.project_workspace_native_person(source, **payload)
                self._require_workspace_subject(source, payload.get("canonical_subject_id"), payload.get("permission_group_id"))
            return self.governance.project(**payload)
        if operation == "beichen.governance.authorize_current":
            record = self.trusted_run(run_id)
            feedback = self._workspace_feedback_source(record)
            source = feedback.owner_source if feedback is not None else self._workspace_source(record)
            if source is not None and source.origin_route_version is not None:
                if source.has_native_person_basis:
                    return self.governance.authorize_workspace_native_person(source, **payload)
                self._require_workspace_subject(source, payload.get("person_id"))
            value = self.governance.authorize_current(**payload)
            return {**value, "allowed": False} if feedback is not None else value
        if operation == "beichen.governance.authorize_beichen":
            record = self.trusted_run(run_id)
            value = self.governance.authorize_beichen(payload["permission"])
            return {**value, "allowed": False} if self._workspace_feedback_source(record) is not None else value
        if operation in {"xingshi.business.query", "xingshi.business.get", "xingshi.business.mutate"}:
            record = self._business_request_run(run_id, operation, payload, scheduled_read_context, scheduled_runtime)
            if scheduled_lease is not None and record.execution_lease_id != scheduled_lease:
                raise XingshiAccessDenied("mobile.formal_host.run_scope_mismatch")
            if (operation == "xingshi.business.mutate" and payload["dataset"] == "relationship_records"
                    and payload["action"] == "delete"):
                root = record.root_event
                expected = self.governance.trusted_host_scope(root.session.session_id)
                if (business_mutation_id is None or record.state.status.value != "running"
                        or root.event_type.value != "message" or root.session.scope.value != "direct"
                        or root.source.adapter != "native_frontend" or root.source.instance_id != "native-default"
                        or root.actor.kind.value != "user" or root.actor.external_id != expected["principal_id"]
                        or root.source.metadata.get("beichen_trusted_host_scope") != expected
                        or root.source.metadata.get("mobile_workspace") is not None
                        or root.metadata.get("beichen_agent_task_feedback") is True):
                    raise XingshiAccessDenied("xingshi.business.person_delete_local_owner_required")
            self.catch_up()
            if self.namespace_registry is not None and operation != "xingshi.business.mutate":
                if namespace_tools is None:
                    from mobile_xingshi_namespace_tools import MobileXingshiNamespaceTools
                    namespace_tools = MobileXingshiNamespaceTools(self)
                return namespace_tools.request(operation, payload, beichen_run_id=str(run_id), now_unix_ms=self.now())
            if operation != "xingshi.business.mutate" and payload.get("dataset") in {"formal_memory", "formal_memory_dialogue"}:
                return self.memory_tools.request(self.cognition_scope, operation, payload)
            if business is None or business is not self._business_store:
                raise XingshiAccessDenied("mobile.formal_host.business_unavailable")
            from mobile_cognition_tools import SqliteCognitionToolAdapter
            return SqliteCognitionToolAdapter(business, self.cognition_scope).request(operation, payload,
                beichen_run_id=str(run_id), now_unix_ms=self.now(), business_mutation_id=business_mutation_id)
        raise RuntimeError("mobile.host_operation.not_available:" + operation)

    def request_beichen_service(self, permission):
        self.governance.authorize(self.scope, action="governance.beichen_authorize")
        return self.governance.authorize_beichen(permission)

    def health(self):
        watermark = self.memory.formal_memory_m01_watermark(self.cognition_scope)
        if self._memory_ingest_block is not None and (
                self._memory_ingest_block_scope != (self.scope, self.cognition_scope)
                or self._memory_ingest_block["highest_contiguous_origin_m01_seq"] != watermark):
            self._clear_memory_ingest_block()
        from copy import deepcopy
        return {"status": "ready" if self._last_error is None else "degraded",
                "last_error_code": self._last_error, "storage": "sqlite",
                "m01_watermark": watermark, "memory_ingest_block": deepcopy(self._memory_ingest_block),
                "automatic_organizing": self.automatic_enabled(),
                "formal_business_status": "closed" if self._closed else (
                    "cleanup_failed" if self._business_cleanup_failed else (
                        "ready" if self._business_store is not None else (
                            "failed" if self._business_error is not None else "uninitialized"))),
                "formal_business_error_code": self._business_error}

    def memory_maintenance_command(self):
        with self.identity.authenticated_operation(), self._business_lock:
            if self._closed:
                raise XingshiAccessDenied("mobile.memory_maintenance.owner_unavailable")
            if self._memory_maintenance is None:
                from mobile_memory_maintenance import MobileMemoryMaintenance
                command = MobileMemoryMaintenance(self)
                self.memory._reauth = command
                self._memory_maintenance = command
            return self._memory_maintenance

    def close(self):
        with self._close_lock:
            with self._business_lock:
                self._closed = True
                manual, self._formal_manual = self._formal_manual, None
                automatic, self._formal_automatic = self._formal_automatic, None
            # Drivers acquire the business lock while settling original jobs.
            # Fence first, then stop without holding that lock.
            if manual is not None:
                manual.stop()
            if automatic is not None:
                automatic.stop()
            with self._business_lock:
                for view in self._cognition_views.values():
                    view._discard_business()
                self.memory._reauth = None
                self._memory_maintenance = None
                try:
                    self._discard_business()
                finally:
                    self.database.close()
