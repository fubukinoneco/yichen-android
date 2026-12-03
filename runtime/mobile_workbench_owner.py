"""Independent Workbench lifecycle with model routes from the Beichen catalog."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import threading

from mobile_channel_catalog import MobileChannelError
from xingshi_sqlite import XingshiSqliteDatabase


class MobileWorkbenchOwnerError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class MobileWorkbenchOwner:
    def __init__(self, root, *, formal_host, catalog, input_resolver=None,
                 beichen_authorizer=None, runtime_factory=None, activity_port=None, component_pages=None, document_files=None):
        if catalog.owner != "workbench" or catalog.formal_host is not formal_host:
            raise MobileWorkbenchOwnerError("mobile.workbench.catalog_owner_invalid")
        self.root = Path(root).resolve()
        self.formal_host, self.scope, self.catalog = formal_host, formal_host.scope, catalog
        self.queue = catalog.call_queue
        self._input_resolver = input_resolver
        self._beichen_authorizer = beichen_authorizer
        self._runtime_factory = runtime_factory
        self._component_pages = component_pages
        self._document_files = document_files
        self._lock, self._operations = threading.RLock(), threading.RLock()
        self._activity_lock = threading.RLock()
        self._activity_port = activity_port
        self._published_activity = None
        self._activity_error = None
        self._runtime = self._local_view = self._inspiration = None
        self._worker = None
        self._gateways = []
        self._closed = self._revoked = False
        self._phase, self._reason = "configuration_error", "mobile.channels.workbench_parent_binding_required"
        self._pending = False
        self._shutdown_pending = False
        self._configuration_pending = False
        self._configuration_version = None
        self._published_catalog_revision = None
        self._configuration_requested_version = None
        self._configuration_error = None
        self._catalog_worker = None
        self._catalog_event = 0
        self._storage_cleanup_active = False
        self.database = XingshiSqliteDatabase(self.root / "workbench" / "mobile_runtime.sqlite3")
        self.database.initialize_schema("mobile_workbench_lifecycle", 1, (
            """CREATE TABLE mobile_workbench_lifecycle (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), person_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
            enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
            cleanup_unknown INTEGER NOT NULL DEFAULT 0 CHECK(cleanup_unknown IN (0,1)))""",
        ))
        with self._authorized(), self.database.transaction() as db:
            row = db.execute("SELECT * FROM mobile_workbench_lifecycle WHERE singleton=1").fetchone()
            if row is None:
                db.execute("INSERT INTO mobile_workbench_lifecycle VALUES(1,?,?,1,0,0)",
                           (self.scope.person_id, self.scope.workspace_id))
            elif (row["person_id"], row["workspace_id"]) != (self.scope.person_id, self.scope.workspace_id):
                raise MobileWorkbenchOwnerError("mobile.workbench.scope_mismatch")
            self._unknown = bool(row and row["cleanup_unknown"])
        if self._unknown:
            self._phase, self._reason = "cleanup_unknown", "mobile.workbench.cleanup_unknown.restart_required"
        else:
            # The old enabled column is only a derived lifecycle fact now.
            # Revalidate this identity's explicit selection, including legacy off rows.
            self.publish_catalog()

    @contextmanager
    def _authorized(self):
        with self.formal_host.identity.authenticated_operation():
            if self._closed:
                raise MobileWorkbenchOwnerError("mobile.workbench.owner_closed")
            self.formal_host.governance.authorize(self.scope, action="workbench.call")
            yield
            self.formal_host.governance.authorize(self.scope, action="workbench.call")

    def _settings(self):
        with self.database.transaction(write=False) as db:
            return dict(db.execute("SELECT * FROM mobile_workbench_lifecycle WHERE singleton=1").fetchone())

    def snapshot(self):
        with self._authorized(), self._lock:
            row = self._settings()
            return {"enabled": bool(row["enabled"]), "revision": row["revision"],
                    "phase": self._phase, "accepting_new_tasks": bool(row["enabled"])
                    and self._phase == "running" and not self._revoked and not self._unknown
                    and not self._configuration_pending and not self._storage_cleanup_active,
                    "cancellation_pending": self._shutdown_pending,
                    "cleanup_unknown": self._unknown, "reason_code": self._reason,
                    "publication_pending": self._configuration_pending,
                    "published_catalog_revision": self._published_catalog_revision,
                    "publication_error": self._configuration_error,
                    "configuration_owner": "workbench", "automatic_fallback": False}

    @property
    def available(self):
        with self._lock:
            return (self._phase == "running" and not self._revoked and not self._unknown
                and not self._configuration_pending and not self._storage_cleanup_active)

    def status(self):
        state = self.snapshot()
        with self._lock:
            runtime = self._runtime if self._phase == "running" and not self._unknown else None
        result = {"state": state["phase"]} if runtime is None else runtime.status()
        with self._authorized():
            return {**result, "runtime": state}

    def _set_configured(self, configured):
        with self.database.transaction() as db:
            db.execute("""UPDATE mobile_workbench_lifecycle SET enabled=?,revision=revision+1
                WHERE singleton=1 AND enabled<>?""", (int(configured), int(configured)))

    def ensure_ready(self):
        # This finite catalog event runs on a bridge worker. Do not hold native
        # authentication or state locks while waiting, and never create a task.
        with self._authorized(), self._lock:
            if self._storage_cleanup_active:
                raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
            worker = self._worker if self._phase == "starting" else None
        if worker is not None and worker is not threading.current_thread():
            worker.join(30)
            if worker.is_alive():
                raise MobileWorkbenchOwnerError("mobile.workbench.owner_not_ready")
        return self.snapshot()

    def model_options(self):
        with self._authorized():
            return self.catalog.workbench_model_snapshot()

    def select_model(self, *, model_option_ref, expected_catalog_revision):
        with self._authorized():
            result = self.catalog.select_workbench_model(model_option_ref=model_option_ref,
                expected_catalog_revision=expected_catalog_revision)
        try:
            publication = self.publish_catalog()
        except Exception:
            # Selection was saved, even if its local activation is deferred.
            publication = {**self.catalog_publication_status(), "publication_pending": True,
                "publication_error": "mobile.workbench.catalog_publication_failed"}
        return {**result, "saved": True, **publication}

    def _catalog_current(self):
        # The durable save can win a race with its notification. Fence new Task
        # admission here as well; an already admitted Task keeps its projection.
        return self.catalog.workbench_version() == self._configuration_version

    def _record_catalog_publication(self, projection):
        self._configuration_version = projection.workbench_version
        self._published_catalog_revision = projection.catalog_revision
        self._configuration_pending = self._configuration_requested_version > self._configuration_version
        self._configuration_error = None

    def _spawn(self, operation, name):
        # One finite lifecycle operation; never a polling or always-on service.
        thread = threading.Thread(target=operation, name=name, daemon=True)
        self._worker = thread
        thread.start()

    def _mark_unknown(self, reason):
        with self._lock:
            self._unknown, self._pending, self._shutdown_pending = True, False, False
            self._phase, self._reason = "cleanup_unknown", reason
            self._set_configured(False)
            with self.database.transaction() as db:
                db.execute("UPDATE mobile_workbench_lifecycle SET cleanup_unknown=1 WHERE singleton=1")
        self._publish_activity()

    def _activate(self):
        publication_retry = False
        with self._operations:
            construction_started = False
            projection = None
            try:
                with self._lock:
                    if self._closed or self._revoked or self._unknown or self._storage_cleanup_active:
                        self._pending = False
                        return
                    if self._runtime is not None:
                        return
                projection = self.catalog.runtime_projection(allow_unconfigured=True)
                if projection.workbench_model_ref is None:
                    raise MobileChannelError(projection.route_errors["workbench"])
                with self._lock:
                    if self._closed or self._revoked or self._shutdown_pending:
                        return
                    self._set_configured(True)
                factory = self._runtime_factory
                if factory is None:
                    from mobile_workbench import MobileWorkbench
                    factory = MobileWorkbench
                with self.catalog.bind_runtime_projection(projection, runtime_owner=self,
                        active_check=lambda: not self._closed and not self._unknown and not self._shutdown_pending):
                    construction_started = True
                    component_arguments = ({"component_pages": self._component_pages}
                        if self._component_pages is not None else {})
                    if self._document_files is not None:
                        component_arguments["document_files"] = self._document_files
                    if self._runtime_factory is None:
                        component_arguments["search_service"] = self.catalog.search_settings.search
                        component_arguments["web_read_service"] = self.catalog.search_settings.read_webpage
                    candidate = factory(self.root, formal_host=self.formal_host, queue=self.queue,
                        channels_config=projection.workbench_channels, credential_store=projection.credentials,
                        credential_bindings=projection.credential_bindings,
                        default_model_ref=projection.workbench_model_ref, input_resolver=self._input_resolver,
                        beichen_authorizer=self._beichen_authorizer,
                        activity_observer=self._publish_activity,
                        completion_observer=self._publish_completion, **component_arguments)
                with self._lock:
                    self._runtime = candidate
                    if self._revoked or self._shutdown_pending:
                        candidate.close_admission()
                        return
                candidate.start()
                with self._lock:
                    if not self._revoked and not self._shutdown_pending:
                        self._phase, self._reason, self._pending = "running", None, False
                        self._record_catalog_publication(projection)
                        if self._configuration_pending:
                            candidate.stage_catalog()
                            publication_retry = True
            except BaseException as error:
                if construction_started:
                    # A partially issued original owner is not clean rollback.
                    self._mark_unknown("mobile.workbench.startup_cleanup_unproven")
                else:
                    with self._lock:
                        if self._shutdown_pending:
                            return
                        self._pending = False
                        if not self._revoked:
                            self._set_configured(False)
                            self._phase = "configuration_error"
                            self._reason = (error.code if isinstance(error, MobileChannelError)
                                            else "mobile.workbench.activation_rejected")
                            if projection is not None and projection.workbench_model_ref is None:
                                self._record_catalog_publication(projection)
                                publication_retry = self._configuration_pending
                            elif not isinstance(error, MobileChannelError) or error.code != "mobile.channels.revision_conflict":
                                self._configuration_error = "mobile.workbench.catalog_publication_failed"
                            else:
                                publication_retry = True
                        else:
                            self._phase, self._reason = "off", "mobile.workbench.identity_locked"
        if publication_retry:
            self._request_catalog_publication()

    def _shutdown(self):
        with self._operations:
            with self._lock:
                runtime = self._runtime
                if self._unknown:
                    return
            try:
                if runtime is not None:
                    runtime.stop()
                with self._lock:
                    self._runtime = self._inspiration = None
                    self._phase, self._reason, self._pending = "off", "mobile.workbench.identity_locked", False
                    self._shutdown_pending = False
                    self._configuration_pending = False
                    self._configuration_version = None
                    self._published_catalog_revision = None
                    self._configuration_error = None
                    self.catalog.release_runtime_projection(self)
                self._publish_activity()
            except BaseException:
                self._mark_unknown("mobile.workbench.cleanup_unknown.restart_required")

    def require_runtime(self, *, new_task=False):
        with self._authorized(), self._lock:
            if self._unknown:
                raise MobileWorkbenchOwnerError("mobile.workbench.cleanup_unknown.restart_required")
            if self._revoked:
                raise MobileWorkbenchOwnerError(self._reason or "mobile.workbench.identity_locked")
            if new_task and self._storage_cleanup_active:
                raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
            if new_task and self._configuration_pending:
                raise MobileWorkbenchOwnerError("mobile.workbench.catalog_publication_pending")
            if self._runtime is None or self._phase != "running":
                raise MobileWorkbenchOwnerError(self._reason or "mobile.workbench.owner_not_ready")
            if new_task and not self._catalog_current():
                raise MobileWorkbenchOwnerError("mobile.workbench.catalog_publication_pending")
            return self._runtime

    def control(self, payload):
        with self._authorized():
            with self._lock:
                runtime = self._runtime if self._phase == "running" and not self._unknown else None
                if runtime is None:
                    if self._local_view is None:
                        from mobile_workbench_local_view import MobileWorkbenchLocalView
                        self._local_view = MobileWorkbenchLocalView(self.root, scope=self.scope)
                    view = self._local_view
            if runtime is None:
                return view.call_control(payload)
        # Never pin the identity/state/bridge lock over an original control call.
        result = runtime.call_control(payload)
        with self._authorized():
            return result

    def attach_gateway(self, gateway):
        with self._lock:
            if gateway not in self._gateways:
                self._gateways.append(gateway)
                try:
                    bind_reader = getattr(gateway, "_bind_readonly_workbench_owner", None)
                    if callable(bind_reader):
                        bind_reader(self)
                except BaseException:
                    self._gateways.remove(gateway)
                    raise

    def detach_gateway(self, gateway):
        # The originating Beichen owner must stop successfully first. Serialize
        # retirement with pump/resume so no observer can outlive its authority.
        if not self._operations.acquire(blocking=False):
            raise MobileWorkbenchOwnerError("mobile.workbench.gateway_retirement_busy")
        try:
            with self._lock:
                if gateway in self._gateways:
                    self._gateways.remove(gateway)
        finally:
            self._operations.release()

    def maintain(self):
        with self._authorized():
            if not self._operations.acquire(blocking=False):
                return {"error": None, "busy": True, "feedback": []}
        try:
            runtime = self.require_runtime()
            result = runtime.maintain()
            if result.get("busy"):
                return {**result, "feedback": []}
            with self._lock:
                gateways = tuple(self._gateways)
            result["feedback"] = [gateway.pump() for gateway in gateways]
            return result
        finally:
            self._operations.release()
            self._publish_activity()

    def resume_feedback(self):
        self.require_runtime()
        with self._operations:
            with self._lock:
                gateways = tuple(self._gateways)
            replies = [gateway.resume_pending() for gateway in gateways]
        return {"resumed": sum(reply["resumed"] for reply in replies),
                "busy": any(reply["busy"] for reply in replies),
                "pending": any(reply["pending"] for reply in replies),
                "pending_count": sum(reply["pending_count"] for reply in replies),
                "paused": any(reply["paused"] for reply in replies),
                "errors": [error for reply in replies for error in reply["errors"]]}

    def catalog_publication_status(self):
        with self._lock:
            return {"configuration_owner": "workbench", "publication_pending": self._configuration_pending,
                "published_catalog_revision": self._published_catalog_revision,
                "publication_error": self._configuration_error}

    def publish_catalog(self):
        version = self.catalog.workbench_version()
        with self._lock:
            if self._storage_cleanup_active:
                raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
            self._configuration_requested_version = max(version, self._configuration_requested_version or version,
                self._configuration_version or version)
            self._configuration_pending = (self._configuration_requested_version != self._configuration_version
                and not (self._revoked and self._runtime is None and not self._pending))
            self._configuration_error = None
            if self._runtime is not None and self._configuration_pending:
                self._runtime.stage_catalog()
            if self._unknown and self._configuration_pending:
                self._configuration_error = "mobile.workbench.cleanup_unknown.restart_required"
            elif (not self._closed and not self._revoked and not self._storage_cleanup_active
                    and self._configuration_pending and self._runtime is None and not self._pending):
                self._phase, self._reason, self._pending = "starting", None, True
                self._configuration_pending = True
                self._spawn(self._activate, "android-workbench-start")
        self._request_catalog_publication()
        return self.catalog_publication_status()

    def _request_catalog_publication(self, source=None):
        with self._lock:
            if (not self._configuration_pending or self._closed or self._revoked or self._unknown or self._shutdown_pending
                    or source is not None and source is not self._runtime):
                return
            self._catalog_event += 1
            if self._catalog_worker is not None:
                return

            def publish():
                try:
                    while True:
                        with self._lock:
                            event = self._catalog_event
                        self._publish_catalog_once()
                        with self._lock:
                            if not self._configuration_pending or event == self._catalog_event:
                                self._catalog_worker = None
                                return
                except Exception:
                    with self._lock:
                        self._configuration_error = "mobile.workbench.catalog_publication_failed"
                finally:
                    with self._lock:
                        if self._catalog_worker is threading.current_thread():
                            self._catalog_worker = None

            worker = threading.Thread(target=publish, name="android-workbench-config", daemon=True)
            self._catalog_worker = worker
            try:
                worker.start()
            except Exception:
                self._catalog_worker = None
                self._configuration_error = "mobile.workbench.catalog_publication_failed"

    def _beichen_terminal_feedback_pending(self, runtime, kernel):
        if any(session.spec.parent_execution_id is None
               and session.spec.request.task_port_ref == runtime.PORTS[runtime.BEICHEN]
               and session.terminal_business_sha256 is not None
               and not session.acknowledgements for session in kernel.coordinator.sessions()):
            return True
        with self._lock:
            gateways = tuple(self._gateways)
        for gateway in gateways:
            # If the ACK receipt was lost after Workbench committed it, the
            # gateway still needs its exact replay. A mere binding is not a report.
            store = gateway._store
            with store.transaction() as db:
                if db.execute("SELECT 1 FROM workbench_bindings WHERE " + store._pending_condition()
                        + " AND report_json IS NOT NULL LIMIT 1", store.scope).fetchone():
                    return True
        return False

    def _publish_catalog_once(self):
        if not self._operations.acquire(blocking=False):
            return
        try:
            with self._lock:
                runtime = self._runtime
                if (not self._configuration_pending or self._unknown or self._shutdown_pending or self._closed or self._revoked):
                    return
                activate = (runtime is None and self._phase == "configuration_error" and not self._revoked)
                if not activate and (runtime is None or self._phase != "running"):
                    return
            if activate:
                self._activate()
                return
            host = getattr(runtime, "host", None)
            kernel = None if host is None else host._kernel
            if kernel is None or not host._lock.acquire(blocking=False):
                return
            try:
                if not kernel._provider_config_lock.acquire(blocking=False):
                    return
                try:
                    demand = runtime.execution_demand()
                    if any(demand.get(key, 0) for key in ("active_task_count", "execution_active_count",
                            "open_attempt_count", "unknown_attempt_count", "pending_child_count",
                            "physical_call_count", "waiting_call_count")):
                        return
                    projection = self.catalog.runtime_projection(allow_unconfigured=True)
                    if projection.workbench_model_ref is not None:
                        with self.catalog.bind_runtime_projection(projection, runtime_owner=self,
                                active_check=lambda: not self._closed and not self._unknown
                                    and not self._shutdown_pending):
                            runtime.publish_projection(projection,
                                credential_bindings=projection.credential_bindings)
                finally:
                    kernel._provider_config_lock.release()
                if projection.workbench_model_ref is None:
                    # Keep the issued owner live for maintain() to pull and ACK.
                    if self._beichen_terminal_feedback_pending(runtime, kernel):
                        return
                    try:
                        runtime.stop()
                    except BaseException:
                        self._mark_unknown("mobile.workbench.cleanup_unknown.restart_required")
                        with self._lock:
                            self._configuration_error = "mobile.workbench.cleanup_unknown.restart_required"
                        return
                    self.catalog.release_runtime_projection(self)
                    with self._lock:
                        self._runtime = self._inspiration = None
                        if not self._shutdown_pending:
                            self._phase = "configuration_error"
                            self._reason = projection.route_errors["workbench"]
                            self._set_configured(False)
                with self._lock:
                    self._record_catalog_publication(projection)
                    if self._configuration_pending and self._runtime is runtime:
                        runtime.stage_catalog()
            except Exception:
                with self._lock:
                    self._configuration_error = "mobile.workbench.catalog_publication_failed"
            finally:
                host._lock.release()
        finally:
            self._operations.release()

    def inspiration(self, *, new_task=False):
        runtime = self.require_runtime(new_task=new_task)
        with self._lock:
            if self._inspiration is None:
                from mobile_inspiration import MobileInspiration
                self._inspiration = MobileInspiration(self.formal_host, runtime)
            return self._inspiration

    def identity_change_allowed(self):
        if not self._operations.acquire(blocking=False):
            return False
        try:
            with self._lock:
                return self._idle_for_management()
        finally:
            self._operations.release()

    def _idle_for_management(self):
        if (self._closed or self._unknown or self._pending or self._shutdown_pending
                or self._configuration_pending or self._storage_cleanup_active):
            return False
        acquired = []
        try:
            host = None if self._runtime is None else getattr(self._runtime, "host", None)
            if host is not None:
                kernel = host._kernel
                if kernel is None:
                    return False
                coordinator = kernel.coordinator
                for lock in (host._lock, kernel._provider_config_lock, coordinator._lock):
                    if not lock.acquire(blocking=False):
                        return False
                    acquired.append(lock)
                # Dispatch authenticates while holding a Task owner's lock.
                # A caller may already hold native identity: never wait here.
                for session in coordinator.sessions():
                    if not session.owner._lock.acquire(blocking=False):
                        return False
                    acquired.append(session.owner._lock)
            demand = self.queue.physical_demand() if self._runtime is None else self._runtime.execution_demand()
            return not any(demand.get(key, 0) for key in ("active_task_count", "execution_active_count",
                "open_attempt_count", "unknown_attempt_count", "pending_child_count", "physical_call_count",
                "waiting_call_count"))
        except Exception:
            return False
        finally:
            for lock in reversed(acquired):
                lock.release()

    @contextmanager
    def cognition_replace_guard(self):
        """Authorized whole-cognition replacement only; never an export switch."""
        if not self._operations.acquire(blocking=False):
            raise MobileWorkbenchOwnerError("mobile.xingshi_restore.workbench_busy")
        try:
            with self._lock:
                if (self._closed or self._pending or self._shutdown_pending
                        or self._unknown or self._configuration_pending
                        or any(thread is not None and thread.is_alive()
                               for thread in (self._worker, self._catalog_worker))):
                    raise MobileWorkbenchOwnerError("mobile.xingshi_restore.workbench_busy")
                runtime = self._runtime
                demand = self.queue.physical_demand() if runtime is None else runtime.execution_demand()
                if any(demand.get(key, 0) for key in ("active_task_count", "execution_active_count",
                        "open_attempt_count", "unknown_attempt_count", "pending_child_count",
                        "physical_call_count", "waiting_call_count")):
                    raise MobileWorkbenchOwnerError("mobile.xingshi_restore.workbench_busy")
                # The original predicate excludes cold-abandoned historical
                # audit. Unconsumed live feedback cannot become a fake ACK.
                if any(gateway._store.pending_count() for gateway in self._gateways):
                    raise MobileWorkbenchOwnerError("mobile.xingshi_restore.workbench_feedback_pending")
            if runtime is not None:
                self._revoked = True
                runtime.close_admission()
                runtime.stop()
                with self._lock:
                    self._runtime = self._inspiration = None
                    self._phase, self._reason = "off", "mobile.xingshi_restore.restart_required"
                    self.catalog.release_runtime_projection(self)
            yield
        finally:
            self._operations.release()

    @contextmanager
    def storage_cleanup_guard(self):
        """Fence bounded cleanup against real admission, not idle readiness."""
        with self._authorized():
            if not self._operations.acquire(blocking=False):
                raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
            if not self._lock.acquire(blocking=False):
                self._operations.release()
                raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
            acquired = []
            try:
                if self._runtime is not None:
                    host = getattr(self._runtime, "host", None)
                    kernel = None if host is None else host._kernel
                    if kernel is None:
                        raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
                    # Never wait on original admission while pinning native
                    # authentication. These same locks fence real Task submit.
                    for lock in (host._lock, kernel._provider_config_lock):
                        if not lock.acquire(blocking=False):
                            raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
                        acquired.append(lock)
                if (not self._idle_for_management()
                        or any(gateway._store.pending_count() for gateway in self._gateways)):
                    raise MobileWorkbenchOwnerError("mobile.workbench.storage_cleanup_busy")
                self._storage_cleanup_active = True
                try:
                    yield
                finally:
                    self._storage_cleanup_active = False
            finally:
                for lock in reversed(acquired):
                    lock.release()
                self._lock.release()
                self._operations.release()

    def execution_status(self):
        with self._lock:
            runtime = self._runtime
            result = {"pending": self._pending or self._unknown,
                      "cancellation_pending": self._shutdown_pending,
                      "cleanup_unknown": self._unknown, "phase": self._phase,
                      "active_demand_count": 0, "execution_active_count": 0,
                      "open_attempt_count": 0, "unknown_attempt_count": 0,
                      "active_task_count": 0, "pending_child_count": 0,
                      "activity_projection_error": self._activity_error,
                      **self.queue.physical_demand()}
            result["active_demand_count"] = result["physical_call_count"]
        if runtime is not None:
            try:
                demand = runtime.execution_demand()
                result.update(demand)
                result["pending"] = result["pending"] or demand["active_task_count"] > 0
            except Exception:
                result.update(pending=True, demand_unknown=True)
        return result

    def bind_activity_port(self, port):
        with self._activity_lock:
            if self._activity_port is not None and port is not self._activity_port:
                raise MobileWorkbenchOwnerError("mobile.workbench.activity_port_rebind_denied")
            self._activity_port = port
        self._publish_activity()

    def _publish_activity(self, source=None):
        self._request_catalog_publication(source)
        with self._activity_lock:
            if self._activity_port is None:
                return
            try:
                with self._authorized():
                    with self._lock:
                        if source is not None and source is not self._runtime:
                            return
                        runtime, phase = self._runtime, self._phase
                # Kernel admission/provider locks call the identity authority.
                # Never take those locks while pinning native authentication.
                count = self.execution_status()["active_demand_count"]
                with self._authorized():
                    with self._lock:
                        if runtime is not self._runtime or phase != self._phase:
                            return
                        if source is not None and source is not self._runtime:
                            return
                    ticket = (count, self.scope.auth_session_id, self.scope.auth_generation)
                    if ticket == self._published_activity and self._activity_error is None:
                        return
                    publish = getattr(self._activity_port, "publishWorkbenchActivity", None)
                    if not callable(publish):
                        raise MobileWorkbenchOwnerError("mobile.workbench.activity_projection_unavailable")
                    if not publish(*ticket):
                        raise MobileWorkbenchOwnerError("mobile.workbench.activity_scope_rejected")
                self._published_activity, self._activity_error = ticket, None
            except Exception as error:
                # Native projection is not execution or cleanup truth.
                self._activity_error = (error.code if isinstance(error, MobileWorkbenchOwnerError)
                                        else type(error).__name__)

    def _publish_completion(self, source):
        # A real Future edge is independent of physical demand (including 0->0).
        # It permits one bounded drain, never a new task or a residency lease.
        with self._activity_lock:
            if self._activity_port is None:
                return
            try:
                with self._authorized():
                    with self._lock:
                        if source is not self._runtime:
                            return
                    publish = getattr(self._activity_port, "publishWorkbenchCompletion", None)
                    if not callable(publish):
                        raise MobileWorkbenchOwnerError("mobile.workbench.completion_projection_unavailable")
                    if not publish(self.scope.auth_session_id, self.scope.auth_generation):
                        raise MobileWorkbenchOwnerError("mobile.workbench.activity_scope_rejected")
            except Exception as error:
                self._activity_error = (error.code if isinstance(error, MobileWorkbenchOwnerError)
                                        else type(error).__name__)

    def revoke_for_identity_lock(self):
        with self._lock:
            self._revoked = True
            self._set_configured(False)
            if self._runtime is not None:
                self._runtime.close_admission()
            if not self._unknown and not self._shutdown_pending and (self._runtime is not None or self._pending):
                self._phase, self._reason, self._pending = "stopping", "mobile.workbench.cancellation_pending", True
                self._shutdown_pending = True
                self._spawn(self._shutdown, "android-workbench-identity-cancel")
            elif not self._unknown and self._runtime is None and not self._pending:
                self._phase, self._reason = "off", "mobile.workbench.identity_locked"
                self._configuration_pending = False

    def close(self):
        if not self._operations.acquire(blocking=False):
            raise MobileWorkbenchOwnerError("mobile.workbench.cleanup_not_proven")
        try:
            with self._lock:
                if not self._idle_for_management():
                    raise MobileWorkbenchOwnerError("mobile.workbench.cleanup_not_proven")
                self._revoked = True
                self._set_configured(False)
                runtime = self._runtime
                if runtime is not None:
                    runtime.close_admission()
            if runtime is not None:
                self._shutdown()
            with self._lock:
                if self._unknown or self._runtime is not None:
                    raise MobileWorkbenchOwnerError("mobile.workbench.cleanup_not_proven")
                self._closed = True
                if self._local_view is not None:
                    self._local_view.close()
                self.database.close()
        finally:
            self._operations.release()


class IndependentWorkbenchTaskPort:
    """Lazy explicit Task delegation; constructing Beichen never opens WB."""
    def __init__(self, owner_getter=None, *, availability_getter=None):
        self._owner_getter = owner_getter
        self._availability_getter = availability_getter

    def _require_owner(self):
        if self._owner_getter is None:
            raise MobileWorkbenchOwnerError("mobile.channels.workbench_parent_binding_required")
        return self._owner_getter()

    @property
    def available(self):
        # Reading Beichen's capability directory never constructs a WB owner.
        return bool(self._availability_getter and self._availability_getter())

    @property
    def PORTS(self):
        from mobile_workbench import MobileWorkbench
        return MobileWorkbench.PORTS

    @property
    def BEICHEN(self):
        return "beichen"

    def owner_epoch(self):
        return self._require_owner().require_runtime().owner_epoch()

    def authorize_beichen(self, run_id):
        self._require_owner().require_runtime().authorize_beichen(run_id)

    def call_beichen(self, run_id, payload):
        owner = self._require_owner()
        if payload.get("operation") == "llm.task.submit":
            # The original submit returns immediately after durable admission.
            # No model future or task completion is awaited under this lock.
            with owner._operations:
                runtime = owner.require_runtime(new_task=True)
                return runtime.call_beichen(run_id, payload)
        return owner.require_runtime().call_beichen(run_id, payload)
