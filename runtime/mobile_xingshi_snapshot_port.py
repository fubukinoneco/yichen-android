"""Private backup copies and physically stopped explicit-overwrite snapshots.

Composition must decorate the complete public Android bridge calls. A global
RLock alone does not cover the bridge's deliberately off-lock service calls.
No model/request-supplied status, path or boolean substitutes for this lease.
"""
from __future__ import annotations

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import time
import tempfile
from pathlib import Path
from types import MappingProxyType
from urllib.parse import quote

from core.beichen_hub.contracts import HubLifecycleStatus, HubRunStatus
from core.beichen_hub.xingshi_graph.notebook_v3 import SQLiteNotebookV3Repository
from channel_call_queue import ChannelCallQueue
from mobile_formal_host import MobileFormalHost
from mobile_identity import MobileIdentityHost
from mobile_bridge_admission import (
    BridgeOperationAdmission, REQUIRED_BRIDGE_ENTRIES, _public_functions,
)
from mobile_xingshi_backup_owner import (
    MobileXingshiBackupError, OfflineSnapshotLease, OfflineSnapshotPort, _plain_path,
)
from xingshi_contracts import AuthenticatedXingshiScope


_BRIDGE_RESOURCES = (
    "_owner", "_formal_host", "_component_host", "_component_port", "_component_images",
    "_planning", "_component_workbench", "_channel_catalog",
    "_workbench_owner", "_workbench_catalog",
)
_BINDING_FIELDS = ("identity_directory", "formal_person_id", "workspace_database_key",
                   "native_principal_id", "auth_session_id", "generation", "device_id")
_COMPONENT_FIELDS = ("experience_journal", "xingshi_graph", "runtime_state",
    "information_control", "response_delivery", "llm_gateway", "capability_registry",
    "capability_executor", "sequence_interfaces", "sequence_protocols", "sequence_runtime")
_LOCAL_COMPONENT_FIELDS = ("experience_journal", "xingshi_graph", "runtime_state",
    "information_control", "response_delivery", "capability_registry", "sequence_interfaces", "sequence_protocols")
_PHYSICAL_THREAD_PREFIXES = ("beichen-run-", "beichen-coordinator-", "beichen-capability",
    "beichen-llm-router-", "beichen-interaction-expiry", "llm-core-g", "llm-worker-g",
    "yichen-workbench-g", "beichen-mobile-speech", "mobile-speech-cancellation",
    "beichen-sequence-script-", "beichen-sequence-reconcile-", "beichen-sequence-llm", "android-sequence-",
    "android-original-schedule-signals")


def _reject(code):
    raise MobileXingshiBackupError("offline_" + code)


def _zero(value):
    if type(value) is not int or value != 0:
        _reject("active_work")


def _connection_closed(connection):
    if not isinstance(connection, sqlite3.Connection):
        _reject("cleanup_unknown")
    try:
        connection.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return
    _reject("cleanup_unknown")


def _file_identity(path):
    info = _plain_path(path).stat()
    return info.st_dev, info.st_ino


class AndroidXingshiCopySnapshotPort(OfflineSnapshotPort):
    """Pin the existing pair briefly; all later work uses private SQLite copies."""

    requires_live_authority = True

    def __init__(self, bridge, *, admission, private_directory):
        from core.beichen_hub.xingshi_graph.config import XingshiConfigStore
        from mobile_owner import MobileBeichenOwner
        if not isinstance(admission, BridgeOperationAdmission):
            _reject("admission_binding_invalid")
        admission.require_wired(bridge)
        self._bridge, self._admission = bridge, admission
        self._directory = _plain_path(private_directory, directory=True)
        with bridge._lock:
            formal, identity = bridge._formal_host, bridge._identity
            if (not isinstance(formal, MobileFormalHost) or not isinstance(identity, MobileIdentityHost)
                    or formal.identity is not identity or formal._closed or formal.database._closed
                    or formal._business_cleanup_failed or bridge._formal_close_failed):
                raise MobileXingshiBackupError("snapshot_source_unavailable")
            self._formal, self._identity, self._scope = formal, identity, formal.scope
            self._identity_root, self._formal_binding = bridge._identity_root, bridge._formal_binding
            self._formal_path = _plain_path(formal.database.path)
            owner = bridge._owner
            if owner is not None:
                if type(owner) is not MobileBeichenOwner or owner.formal_host is not formal or formal.app is not owner.app:
                    _reject("owner_binding_invalid")
                notebook = owner.app.xingshi_graph.notebook_v3_repository
                if not isinstance(notebook, SQLiteNotebookV3Repository):
                    _reject("owner_binding_invalid")
                self._notebook_path = _plain_path(notebook.path)
            elif formal.namespace_registry is not None:
                self._notebook_path = formal.namespace_registry.targets["notebook"]
            else:
                config = XingshiConfigStore().load()
                directory = Path(config.data_directory)
                if not directory.is_absolute():
                    directory = self._formal_path.parent / directory
                self._notebook_path = (directory / config.notebook_database).resolve()
            if (self._notebook_path == self._formal_path or self._formal_path.is_relative_to(self._directory)
                    or self._notebook_path.is_relative_to(self._directory)):
                _reject("owner_binding_invalid")
            with identity.authenticated_operation() as snapshot:
                self._snapshot = dict(snapshot)
                formal.governance.authorize(self._scope, action="xingshi.backup.snapshot.bind")
            if self._formal_binding != tuple(self._snapshot[key] for key in _BINDING_FIELDS):
                _reject("owner_binding_invalid")
        self._lease = None

    @property
    def notebook_database_path(self):
        return self._notebook_path

    def _binding(self):
        bridge, formal = self._bridge, self._formal
        if (bridge._identity is not self._identity or bridge._identity_root != self._identity_root
                or bridge._formal_host is not formal or bridge._formal_binding != self._formal_binding
                or formal.identity is not self._identity or formal.scope != self._scope
                or formal._closed or formal.database._closed or formal._business_cleanup_failed
                or bridge._formal_close_failed):
            _reject("owner_binding_invalid")

    def _native(self):
        with self._identity.authenticated_operation(self._snapshot):
            self._identity.authorize(self._scope, action="xingshi.backup.snapshot.recheck")

    def snapshot_paths(self, lease):
        if type(lease) is not _CopySnapshotLease or lease._port is not self or self._lease is not lease:
            _reject("snapshot_binding_invalid")
        return MappingProxyType(lease._paths)

    @contextmanager
    def _pinned_pair(self, expected_scope):
        from mobile_owner import MobileBeichenOwner
        bridge, held, values = self._bridge, [], {}
        if not isinstance(expected_scope, AuthenticatedXingshiScope) or expected_scope != self._scope:
            _reject("scope_changed")
        if not bridge._lock.acquire(blocking=False):
            raise MobileXingshiBackupError("snapshot_busy")
        try:
            self._admission.require_wired(bridge)
            self._binding()
            # Auth -> DB is the existing lock order. No native call occurs once
            # the real writer locks are held, and no lock is waited on below.
            self._native()
            locks = [self._formal.database.lock]
            component = bridge._component_host
            if component is not None:
                if (not isinstance(component, MobileFormalHost) or component.identity is not self._identity
                        or component.scope != self._scope or component._closed or component.database._closed
                        or _plain_path(component.database.path) != self._formal_path):
                    _reject("owner_binding_invalid")
                locks.append(component.database.lock)
            owner = bridge._owner
            notebook = None
            if owner is not None:
                if (type(owner) is not MobileBeichenOwner or owner.formal_host is not self._formal
                        or self._formal.app is not owner.app or not owner._started or not owner._configuration_active
                        or owner._close_failed or owner._runtime_cleanup_unknown
                        or not owner.root.samefile(self._formal_path.parent)):
                    _reject("owner_binding_invalid")
                notebook = owner.app.xingshi_graph.notebook_v3_repository
                if (not isinstance(notebook, SQLiteNotebookV3Repository)
                        or _plain_path(notebook.path) != self._notebook_path):
                    _reject("owner_binding_invalid")
                locks.extend((notebook._working_set_lock, notebook.database._lock))
            for lock in locks:
                if any(lock is previous for previous in held):
                    continue
                if not lock.acquire(blocking=False):
                    raise MobileXingshiBackupError("snapshot_busy")
                held.append(lock)
            if notebook is not None and (not notebook.available or not notebook.database.started):
                raise MobileXingshiBackupError("snapshot_source_unavailable")
            for domain, path in (("formal", self._formal_path), ("notebook", self._notebook_path)):
                if not path.is_file():
                    raise MobileXingshiBackupError("snapshot_source_unavailable")
                path = _plain_path(path)
                connection = sqlite3.connect("file:" + quote(str(path), safe="/:") + "?mode=ro",
                    uri=True, isolation_level=None, timeout=0)
                values[domain] = connection
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA query_only=ON")
                connection.execute("BEGIN")
                connection.execute("SELECT rootpage FROM sqlite_master LIMIT 1").fetchone()
        except BaseException:
            for connection in values.values():
                connection.close()
            raise
        finally:
            for lock in reversed(held):
                lock.release()
            bridge._lock.release()
        try:
            yield values
        finally:
            for connection in values.values():
                connection.close()

    @staticmethod
    def _backup_pair(values, paths):
        def progress(status, remaining, total):
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise MobileXingshiBackupError("snapshot_busy")
        for domain, source in values.items():
            with paths[domain].open("xb"):
                pass
            target = sqlite3.connect(paths[domain], isolation_level=None)
            try:
                source.backup(target, pages=256, progress=progress, sleep=0)
                target.execute("PRAGMA journal_mode=DELETE")
            finally:
                target.close()

    @contextmanager
    def hold(self, *, operation_id, expected_scope):
        if type(operation_id) is not str or not operation_id or len(operation_id) > 128 or self._lease is not None:
            _reject("request_invalid")
        with tempfile.TemporaryDirectory(prefix="xingshi-snapshot-", dir=self._directory) as temporary:
            paths = {domain: Path(temporary) / (domain + ".sqlite3") for domain in ("formal", "notebook")}
            with self._pinned_pair(expected_scope) as values:
                self._backup_pair(values, paths)
            # Source read transactions are closed before validation, compression
            # or crypto. Never stop, freeze, checkpoint or reopen a live owner.
            lease = _CopySnapshotLease(self, paths)
            self._lease = lease
            try:
                lease.open()
                lease.recheck()
                yield lease
                lease.recheck()
            finally:
                try:
                    lease.close()
                finally:
                    self._lease = None


class _CopySnapshotLease(OfflineSnapshotLease):
    def __init__(self, port, paths):
        self._port, self._paths, self._values, self._files = port, paths, {}, {}
        self._closed = False

    @property
    def snapshots(self):
        if self._closed:
            _reject("lease_expired")
        return MappingProxyType(self._values)

    def open(self):
        for domain, path in self._paths.items():
            self._files[domain] = _file_identity(path)
            connection = sqlite3.connect("file:" + quote(str(path), safe="/:") + "?mode=ro",
                uri=True, isolation_level=None)
            self._values[domain] = connection
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            connection.execute("SELECT rootpage FROM sqlite_master LIMIT 1").fetchone()

    def recheck(self):
        port = self._port
        if self._closed or port._lease is not self or set(self._values) != set(self._paths):
            _reject("lease_expired")
        with port._bridge._lock:
            port._binding()
        port._native()
        for domain, connection in self._values.items():
            attached = connection.execute("PRAGMA database_list").fetchall()
            if (not connection.in_transaction or connection.execute("PRAGMA query_only").fetchone()[0] != 1
                    or len(attached) != 1 or attached[0][1] != "main"
                    or _plain_path(attached[0][2]) != _plain_path(self._paths[domain])
                    or _file_identity(self._paths[domain]) != self._files[domain]):
                _reject("snapshot_binding_invalid")

    def close(self):
        self._closed = True
        failures = []
        try:
            for connection in self._values.values():
                try:
                    connection.close()
                except BaseException as error:
                    failures.append(error)
        finally:
            self._values.clear()
        if failures:
            raise MobileXingshiBackupError("private_snapshot_cleanup_failed")


class ComponentCognitionReadLease:
    """Keep the retained shared connection read-only without locking native auth.

    Acquire only after Beichen's physical writers have joined. The connection's
    own short transaction lock drains an entered transaction; query_only then
    rejects later writes while independent WB stores keep their own lifecycle.
    """

    def __init__(self, host):
        self.host = host
        self.database = host.database
        self.connection = self.database._connection
        self._previous = None
        self._active = False

    def acquire(self):
        database = self.database
        if not database.lock.acquire(blocking=False):
            _reject("active_work")
        try:
            if (self._active or self.host._closed or database._closed
                    or database._connection is not self.connection
                    or self.connection.in_transaction):
                _reject("active_work")
            self._previous = self.connection.execute("PRAGMA query_only").fetchone()[0]
            self.connection.execute("PRAGMA query_only=ON")
            self._active = True
        finally:
            database.lock.release()

    def recheck(self):
        if not self._active:
            _reject("lease_expired")
        if not self.database.lock.acquire(blocking=False):
            _reject("active_work")
        try:
            if (self.host._closed or self.database._closed
                    or self.database._connection is not self.connection
                    or self.connection.execute("PRAGMA query_only").fetchone()[0] != 1):
                _reject("retained_authority_changed")
        finally:
            self.database.lock.release()

    def close(self):
        if not self._active:
            return
        if not self.database.lock.acquire(timeout=5.0):
            _reject("cleanup_unknown")
        try:
            if (self.database._closed or self.database._connection is not self.connection
                    or self.connection.in_transaction):
                _reject("cleanup_unknown")
            self.connection.execute("PRAGMA query_only=" + str(self._previous))
            self._active = False
        finally:
            self.database.lock.release()


class _PhysicalThreads:
    def __init__(self, owner, provider=None, *, independent_threads=()):
        self.threads, self.pools = set(), set()
        self._independent_threads = independent_threads
        app, runtime, core = owner.app, owner.app.runtime, owner.app.llm_core_runtime
        self._thread(runtime._interaction_expiry_thread)
        coordinator = runtime._coordinator
        if coordinator is not None:
            self._thread(coordinator._scheduler)
            self._pool(coordinator._executor)
        self._thread(app.llm_gateway._consumer)
        self._thread(core._coordinator)
        self._thread(owner.automatic_tasks._thread)
        self._pool(core._executor)
        self._pool(app.capability_executor._executor)
        if provider is not None:
            self._pool(provider._runtime._executor)
        if owner.speech_commands is not None:
            self._pool(owner.speech_commands._executor)
        self._require_no_untracked_threads()

    def _thread(self, value):
        if value is not None:
            if not isinstance(value, threading.Thread):
                _reject("owner_binding_invalid")
            self.threads.add(value)

    def _pool(self, value):
        if value is not None:
            if not isinstance(value, ThreadPoolExecutor):
                _reject("owner_binding_invalid")
            self.pools.add(value)

    def _require_no_untracked_threads(self):
        known = self.threads | {thread for pool in self.pools for thread in pool._threads}
        # Original SCRIPT/late reconcilers have no retained join handle. A known
        # first-party thread without this owner's handle is refusal, not proof.
        independent = set(self._independent_threads() if callable(self._independent_threads)
                          else self._independent_threads)
        if any(thread not in known and thread not in independent and thread.name.startswith(_PHYSICAL_THREAD_PREFIXES)
               for thread in threading.enumerate()):
            _reject("untracked_physical_work")

    def join(self, seconds):
        deadline = time.monotonic() + seconds
        # Retain the pools themselves: stop may erase their owner references,
        # and a dispatcher may have created one last thread before stop.
        for pool in self.pools:
            if pool._shutdown is not True:
                _reject("cleanup_unknown")
            self.threads.update(pool._threads)
        for thread in self.threads:
            if thread is threading.current_thread() or thread.ident is None:
                _reject("cleanup_unknown")
            thread.join(max(0, deadline - time.monotonic()))
            if thread.is_alive():
                _reject("cleanup_unknown")

    def recheck(self):
        self._require_no_untracked_threads()
        if any(thread.is_alive() for thread in self.threads):
            _reject("cleanup_unknown")
        if any(pool._shutdown is not True or any(thread.is_alive() for thread in pool._threads)
               for pool in self.pools):
            _reject("cleanup_unknown")


class AndroidXingshiSnapshotPort(OfflineSnapshotPort):
    """Version-bound stopped-owner adapter; no implicit construction or restart."""

    def __init__(self, bridge, *, admission, retain_components=True):
        from mobile_owner import MobileBeichenOwner
        if not isinstance(admission, BridgeOperationAdmission):
            _reject("admission_binding_invalid")
        admission.require_wired(bridge)
        self._bridge, self._admission = bridge, admission
        with bridge._lock:
            owner, formal, identity = bridge._owner, bridge._formal_host, bridge._identity
            if (not isinstance(owner, MobileBeichenOwner) or not isinstance(formal, MobileFormalHost)
                    or not isinstance(identity, MobileIdentityHost) or owner.formal_host is not formal
                    or formal.identity is not identity or formal.app is not owner.app
                    or not owner._started or not owner._configuration_active or type(owner.local_only) is not bool):
                _reject("owner_unavailable")
            notebook = owner.app.xingshi_graph.notebook_v3_repository
            if not isinstance(notebook, SQLiteNotebookV3Repository) or not notebook.available:
                _reject("notebook_unavailable")
            self._owner, self._formal, self._identity, self._notebook = owner, formal, identity, notebook
            self._local_only = owner.local_only
            self._resources = {name: getattr(bridge, name) for name in _BRIDGE_RESOURCES}
            self._retain_components = retain_components
            self._retained = ({name: value for name, value in self._resources.items()
                if name not in {"_owner", "_formal_host"}} if retain_components else {})
            self._retained_lease = None
            self._formal_path, self._notebook_path = _plain_path(formal.database.path), _plain_path(notebook.path)
            if self._formal_path == self._notebook_path:
                _reject("owner_binding_invalid")
            self._files = {_path: _file_identity(_path) for _path in (self._formal_path, self._notebook_path)}
            with identity.authenticated_operation() as snapshot:
                self._snapshot = dict(snapshot)
                self._scope = formal.scope
                formal.governance.authorize(self._scope, action="xingshi.backup.snapshot.bind")
            self._formal_binding = bridge._formal_binding
            self._component_binding = bridge._component_binding
            if self._formal_binding != tuple(self._snapshot[key] for key in _BINDING_FIELDS):
                _reject("owner_binding_invalid")
            component = bridge._component_host
            if component is not None and (not isinstance(component, MobileFormalHost)
                    or component.identity is not identity or component.scope != self._scope
                    or _plain_path(component.database.path) != self._formal_path):
                _reject("owner_binding_invalid")
            self._lease = None
            self._signals = owner.automatic_tasks
            self._schedule_gate = owner.automatic_task_gate
            self._scheduler = owner.app.scheduler
            self._automatic_port = owner.automatic_task_port
            self._formal_automatic = owner.formal_automatic
            self._activation = getattr(owner.app, "sequence_activation_owner", None)
            self._activation_generation = None if self._activation is None else self._activation.store.generation
            self._identity_root = bridge._identity_root

    @property
    def notebook_database_path(self):
        return self._notebook_path

    def _native(self):
        if self._bridge._identity is not self._identity:
            _reject("owner_binding_invalid")
        if self._bridge._identity_root != self._identity_root:
            _reject("owner_binding_invalid")
        with self._identity.authenticated_operation(self._snapshot):
            self._identity.authorize(self._scope, action="xingshi.backup.snapshot.recheck")

    def _before_stop(self, expected_scope):
        if not isinstance(expected_scope, AuthenticatedXingshiScope) or expected_scope != self._scope:
            _reject("scope_changed")
        if (any(getattr(self._bridge, name) is not value for name, value in self._resources.items())
                or self._bridge._formal_binding != self._formal_binding
                or self._bridge._component_binding != self._component_binding
                or self._formal._closed or self._formal._business_cleanup_failed
                or self._bridge._formal_close_failed or self._owner._close_failed
                or self._owner._runtime_cleanup_unknown):
            _reject("owner_binding_invalid")
        self._native()
        self._formal.governance.authorize(self._scope, action="xingshi.backup.snapshot.stop")
        app, runtime = self._owner.app, self._owner.app.runtime
        if self._local_only:
            from core.beichen_hub.bootstrap_contracts import BootstrapEffectsGate
            if type(runtime._bootstrap_effects_gate) is not BootstrapEffectsGate:
                _reject("owner_binding_invalid")
            runtime._bootstrap_effects_gate.require_closed()
            components = tuple(getattr(app, name) for name in _LOCAL_COMPONENT_FIELDS)
            components = components[:3] + (self._schedule_gate,) + components[3:]
        else:
            components = tuple(getattr(app, name) for name in _COMPONENT_FIELDS)
            components = components[:3] + (self._schedule_gate, self._signals) + components[3:]
        if self._activation is not None:
            from mobile_sequence_activation import MobileSequenceActivationOwner, MobileSequencePublicationRestoration
            if (type(self._activation) is not MobileSequenceActivationOwner
                    or self._activation.host is not self._formal
                    or type(self._activation.restoration_component) is not MobileSequencePublicationRestoration
                    or self._activation.restoration_component.owner is not self._activation
                    or app.sequence_activation_owner is not self._activation):
                _reject("owner_binding_invalid")
            components += (self._activation.restoration_component,)
        sources = (self._scheduler,) if self._automatic_port is not None and not self._local_only else ()
        if (runtime.lifecycle_status != HubLifecycleStatus.RUNNING
                or tuple(runtime._event_sources) != sources
                or tuple(runtime._components) != components):
            _reject("owner_binding_invalid")
        self._automatic_idle()
        # Do not use runtime.health(): it expires waiting interactions and can
        # modify history. The original repository's counts are read-only.
        counts = runtime._repository.status_counts()
        if set(counts) != {item.value for item in HubRunStatus}:
            _reject("owner_binding_invalid")
        for status in (HubRunStatus.QUEUED, HubRunStatus.RUNNING, HubRunStatus.WAITING_FOR_INPUT,
                       HubRunStatus.WAITING_FOR_CONFIRMATION):
            _zero(counts[status.value])
        coordinator = runtime._coordinator
        if coordinator is None:
            _reject("owner_binding_invalid")
        _zero(coordinator.active_count)
        _zero(coordinator.queued_count)
        core = app.llm_core_runtime.health_snapshot()
        for value in (core["processor"]["active_workers"], core["processor"]["input_queue_size"],
                      core["queue"]["queued"], core["queue"]["running"]):
            _zero(value)
        capabilities = app.capability_executor.health()
        _zero(capabilities["active_executions"])
        _zero(capabilities["abandoned_running_executions"])
        self._sequence_idle(app)
        if self._owner._claims:
            _reject("active_work")
        if self._owner.speech_commands is not None:
            _zero(self._owner.speech_commands.pending_count())
        component = self._bridge._component_workbench
        if component is not None and (component.pending or component.admission_unknown):
            _reject("active_work")
        self._queue_idle()
        with self._formal.database.transaction(write=False) as connection:
            from mobile_xingshi_backup_owner import MobileXingshiBackupOwner
            MobileXingshiBackupOwner._no_unfinished_work(connection)
        self._independent_workbench_threads()
        return None

    def _independent_workbench_threads(self):
        """Exclude only the exact independently owned, non-cognition WB workers."""
        from mobile_workbench import MobileWorkbench
        from mobile_workbench_owner import MobileWorkbenchOwner
        owner = self._resources["_workbench_owner"]
        if owner is None:
            return ()
        if (type(owner) is not MobileWorkbenchOwner
                or owner.formal_host is not self._resources["_component_host"]):
            _reject("owner_binding_invalid")
        with owner._lock:
            threads = {thread for thread in (owner._worker, owner._catalog_worker)
                       if isinstance(thread, threading.Thread)}
            runtime = owner._runtime
            if runtime is None:
                return threads
            if type(runtime) is not MobileWorkbench or runtime.managed_nodes is not None:
                _reject("workbench_writer_unverified")
            kernel = runtime.host._kernel
            if kernel is not None:
                for pool in (kernel.coordinator._main_workers, kernel.coordinator._child_workers):
                    if not isinstance(pool, ThreadPoolExecutor):
                        _reject("owner_binding_invalid")
                    threads.update(pool._threads)
                provider = runtime.host._arguments["provider_runtime_host"]
                pool = provider._runtime._executor
                if pool is not None:
                    if not isinstance(pool, ThreadPoolExecutor):
                        _reject("owner_binding_invalid")
                    threads.update(pool._threads)
            return threads

    def _resources_stopped(self):
        bridge = self._bridge
        return (all(getattr(bridge, name) is self._retained.get(name) for name in _BRIDGE_RESOURCES)
                and bridge._formal_binding is None
                and bridge._component_binding == (self._component_binding if self._retain_components else None)
                and not bridge._formal_close_failed)

    def _close_storage_owners(self):
        bridge, component = self._bridge, self._resources["_component_host"]
        if self._retain_components and component is not None:
            # Physical Beichen writers have joined before this shared authority
            # is made read-only. No DB lock spans a native guard or thread join.
            self._retained_lease = ComponentCognitionReadLease(component)
            self._retained_lease.acquire()
        elif not self._retain_components:
            bridge._discard_components()
        bridge._discard_formal_host()

    def _automatic_binding(self):
        from mobile_automatic_tasks import (
            MobileAutomaticTaskColdGate, MobileScheduleEventSource, MobileScheduleSignalWorker,
        )
        owner, app = self._owner, self._owner.app
        if (owner.local_only is not self._local_only
                or type(self._signals) is not MobileScheduleSignalWorker
                or type(self._schedule_gate) is not MobileAutomaticTaskColdGate
                or type(self._scheduler) is not MobileScheduleEventSource
                or owner.automatic_tasks is not self._signals
                or owner.automatic_task_gate is not self._schedule_gate
                or app.scheduler is not self._scheduler
                or owner.automatic_task_port is not self._automatic_port
                or self._bridge._automatic_task_port is not self._automatic_port
                or self._signals._tick != owner._automatic_terminal_tick
                or self._signals._settled != owner._automatic_signals_settled
                or self._scheduler._cold_gate is not self._schedule_gate
                or self._scheduler._repository is not self._schedule_gate.repository
                or self._schedule_gate._runs is not app.runtime_state.run_repository
                or type(self._scheduler._lock) is not type(threading.RLock())):
            _reject("owner_binding_invalid")

    def _local_automatic_idle(self, state):
        # Local preparation never starts these original execution owners.
        if (any(state[key] is not False for key in
                ("running", "accepting", "pending", "executing", "thread_alive"))
                or self._signals._thread is not None or self._scheduler._mobile_started
                or self._scheduler._thread is not None or self._scheduler._restart_watcher is not None
                or self._scheduler._pending_start is not None or self._scheduler._started_at is not None
                or self._scheduler._submit is not None or self._scheduler._get_run is not None
                or self._formal_automatic is not None):
            _reject("owner_binding_invalid")

    def _automatic_idle(self):
        self._automatic_binding()
        state = self._signals.snapshot()
        if (state["pending"] is not False or state["executing"] is not False
                or state["accepting"] is not False):
            _reject("active_work")
        if self._local_only:
            self._local_automatic_idle(state)
        elif state["running"] is not True or state["thread_alive"] is not True:
            _reject("owner_binding_invalid")
        _zero(self._scheduler.original_execution_count())
        if self._scheduler._repository.list_claimed():
            _reject("active_work")
        self._formal_automatic_binding(stopped=False)

    def _formal_automatic_binding(self, *, stopped):
        from mobile_formal_automatic import MobileFormalAutomatic
        driver = self._formal_automatic
        # The same host's close() retires its driver reference after physical
        # stop. Only that fully closed state may replace the captured binding.
        retired = (stopped and self._formal._closed is True and self._formal.database._closed is True
                   and self._formal._formal_automatic is None
                   and driver is not None and driver._closed is True)
        if (self._owner.formal_automatic is not driver
                or (self._formal._formal_automatic is not driver and not retired)):
            _reject("owner_binding_invalid")
        if driver is None:
            return
        if self._formal.namespace_registry is None:
            bound = (type(driver) is MobileFormalAutomatic and driver.host is self._formal
                     and driver.store.host is self._formal)
        else:
            from mobile_xingshi_namespace_automatic import MobileNamespaceFormalAutomatic
            bound = (type(driver) is MobileNamespaceFormalAutomatic and driver.root_host is self._formal
                and driver.host is self._formal._cognition_views.get(driver.host.scope)
                and driver.store.host is driver.host and driver.store is driver._stores.get(driver.host.scope)
                and driver._settings_store.host is self._formal._cognition_views.get(self._formal.cognition_scope)
                and all(scope in self._formal.cognition_scopes and store.host is self._formal._cognition_views.get(scope)
                        and store.business.database is self._formal.database for scope, store in driver._stores.items()))
        if (not bound or driver._admission != self._owner._formal_automatic_admission
                or driver._request_tick != self._signals.signal
                or type(driver._lock) is not type(threading.RLock())):
            _reject("owner_binding_invalid")
        _zero(driver.active_count())
        if driver._executing or driver._claims or driver._heartbeat_due:
            _reject("active_work")
        if stopped:
            if driver._closed is not True:
                _reject("cleanup_unknown")
        else:
            if driver._closed or driver.status()["running_plans"]:
                _reject("active_work")

    @contextmanager
    def _automatic_hold(self):
        self._automatic_binding()
        state = self._signals.snapshot()
        if state["pending"] is not False or state["executing"] is not False:
            _reject("active_work")
        if self._local_only:
            self._local_automatic_idle(state)
        elif state["running"] is not True or state["thread_alive"] is not True:
            _reject("owner_binding_invalid")
        restore_admission = state["accepting"] is True
        paused = acquired = False
        held = []
        try:
            # The Condition is released before taking the original source lock
            # or joining. A native direct tick may have admitted before pause.
            try:
                self._signals.pause_admission()
            except RuntimeError as error:
                if str(error) == "mobile.schedule.signals_busy":
                    _reject("active_work")
                raise
            paused = True
            if not self._scheduler._lock.acquire(blocking=False):
                _reject("active_work")
            acquired = True
            if self._formal_automatic is not None:
                if not self._formal_automatic._lock.acquire(blocking=False):
                    _reject("active_work")
                held.append(self._formal_automatic._lock)
            if self._activation is not None:
                if not self._activation.store.lock.acquire(blocking=False):
                    _reject("active_work")
                held.append(self._activation.store.lock)
            yield
        finally:
            for lock in reversed(held):
                lock.release()
            if acquired:
                self._scheduler._lock.release()
            # A pre-stop refusal restores only this short admission pause, not
            # any task. Once stop began, never re-admit an unknown old owner.
            if (paused and restore_admission and self._owner._configuration_active
                    and self._owner._started and not self._owner._close_failed
                    and not self._owner._runtime_cleanup_unknown and not self._admission._poisoned):
                self._signals.resume_admission()

    def _sequence_idle(self, app):
        from core.beichen_hub.contracts import ProtocolNodeType
        from core.beichen_hub.sequence_protocol import CapabilityExecutorNodePort
        from core.beichen_hub.sequence_protocol.dispatcher import PublishedPolicyCompatibilityPort
        from mobile_sequence_nodes import (
            BoundScriptOwnerPort, MobileMcpOwnerPort, MobileSkillOwnerPort,
        )
        ports = app.sequence_runtime.node_dispatcher._owner_ports
        expected = {ProtocolNodeType.SCRIPT: BoundScriptOwnerPort, ProtocolNodeType.SKILL: MobileSkillOwnerPort,
            ProtocolNodeType.MCP: MobileMcpOwnerPort, ProtocolNodeType.POLICY: PublishedPolicyCompatibilityPort,
            ProtocolNodeType.TOOL: CapabilityExecutorNodePort}
        if self._activation is not None:
            from mobile_sequence_activation import (
                MobileSequenceActivationManifest, MobileSequenceActivationPort, _ActivationStore,
            )
            from core.beichen_hub.sequence_protocol.script_manifest import TrustedScriptManifest
            from mobile_sequence_extra_nodes import (
                MobileBeichenLlmStepOwnerPort, MobileMemoryNodeOwnerPort, MobileNestedProtocolOwnerPort,
            )
            from mobile_sequence_frontend import MobileSequenceFrontendOwnerPort
            expected.update({ProtocolNodeType.PROTOCOL: MobileNestedProtocolOwnerPort,
                ProtocolNodeType.MEMORY: MobileMemoryNodeOwnerPort, ProtocolNodeType.LLM_STEP: MobileBeichenLlmStepOwnerPort,
                ProtocolNodeType.FRONTEND: MobileSequenceFrontendOwnerPort})
            store = self._activation.store
            if (type(store) is not _ActivationStore or store.app is not app
                    or type(store.original_manifest) is not TrustedScriptManifest
                    or store.generation != self._activation_generation
                    or type(store.manifest) is not MobileSequenceActivationManifest
                    or store.manifest.store is not store
                    or store.manifest.original_manifest is not store.original_manifest
                    or app.sequence_runtime.trusted_script_manifest is not store.manifest):
                _reject("owner_binding_invalid")
            unwrapped = {}
            for kind, expected_type in expected.items():
                port = ports.get(kind)
                if kind == ProtocolNodeType.TOOL:
                    unwrapped[kind] = port
                    continue
                if type(port) is not MobileSequenceActivationPort:
                    _reject("owner_binding_invalid")
                status = port.snapshot_binding_status()
                if (status["store"] is not store or status["node_type"] != kind
                        or status["generation"] != self._activation_generation
                        or status["original_delegate"] is not store.original_ports[kind]
                        or status["delegate"] is not store.delegates[kind]
                        or type(status["original_delegate"]) is not expected_type
                        or status["manifest"] is not store.manifest
                        or status["original_manifest"] is not store.original_manifest):
                    _reject("owner_binding_invalid")
                _zero(status["active_dispatch_leases"])
                original = status["original_delegate"]
                if kind in (ProtocolNodeType.SKILL, ProtocolNodeType.MCP, ProtocolNodeType.PROTOCOL, ProtocolNodeType.LLM_STEP):
                    with original._lease_lock:
                        if original._active_services:
                            _reject("active_work")
                unwrapped[kind] = status["delegate"]
            if set(ports) != set(expected):
                _reject("owner_binding_invalid")
            ports = unwrapped
            for kind in (ProtocolNodeType.PROTOCOL, ProtocolNodeType.MEMORY, ProtocolNodeType.LLM_STEP, ProtocolNodeType.FRONTEND):
                if ports[kind].host is not self._formal or ports[kind].store is not store:
                    _reject("owner_binding_invalid")
            memory = ports[ProtocolNodeType.MEMORY].capability_port
            if type(memory) is not CapabilityExecutorNodePort or memory.executor is not app.capability_executor:
                _reject("owner_binding_invalid")
        if set(ports) != set(expected) or any(type(ports[key]) is not value for key, value in expected.items()):
            _reject("owner_binding_invalid")
        if (ports[ProtocolNodeType.TOOL].executor is not app.capability_executor
                or ports[ProtocolNodeType.SCRIPT].delegate.manifest is not app.sequence_runtime.trusted_script_manifest):
            _reject("owner_binding_invalid")
        if ProtocolNodeType.FRONTEND in ports:
            _zero(ports[ProtocolNodeType.FRONTEND].health()["active_owner_leases"])
        for key in (ProtocolNodeType.SKILL, ProtocolNodeType.MCP, ProtocolNodeType.PROTOCOL, ProtocolNodeType.LLM_STEP):
            if key not in ports:
                continue
            _zero(ports[key].health()["active_owner_leases"])
            with ports[key]._lease_lock:
                if ports[key]._active_services:
                    _reject("active_work")

    def _queue_idle(self, *, stopped=False):
        queue = self._owner.call_queue
        if not isinstance(queue, ChannelCallQueue):
            _reject("owner_binding_invalid")
        with queue._condition:
            _zero(queue._pending_count)
            if queue._channels or (stopped and queue._closed is not True):
                _reject("active_work")

    def _stopped(self, threads):
        owner, app = self._owner, self._owner.app
        self._automatic_binding()
        state = self._signals.snapshot()
        if self._local_only:
            self._local_automatic_idle(state)
        if (owner._configuration_active or owner._started or owner._application_started
                or owner._close_failed or owner._runtime_cleanup_unknown
                or app.runtime.lifecycle_status != HubLifecycleStatus.STOPPED
                or app.xingshi_graph.notebook_available or self._notebook.database.started
                or self._notebook.available or app.xingshi_design_workspace.health()["status"] != "stopped"
                or app.runtime_evidence.started):
            _reject("cleanup_unknown")
        if (any(state[key] is not False for key in
                ("running", "accepting", "pending", "executing", "thread_alive"))
                or self._schedule_gate.admitted() or self._scheduler._mobile_started
                or (not self._scheduler._stop.is_set() and self._automatic_port is not None and not self._local_only)
                or self._scheduler._submit is not None or self._scheduler._get_run is not None):
            _reject("cleanup_unknown")
        _zero(self._scheduler.original_execution_count())
        self._formal_automatic_binding(stopped=True)
        self._sequence_idle(app)
        threads.recheck()
        self._queue_idle(stopped=True)
        _zero(app.capability_executor.health()["active_executions"])
        _zero(app.capability_executor.health()["abandoned_running_executions"])
        if app.llm_core_runtime.health_snapshot()["processor"]["running"] is not False:
            _reject("cleanup_unknown")

    @contextmanager
    def hold(self, *, operation_id, expected_scope):
        if type(operation_id) is not str or not operation_id or len(operation_id) > 128:
            _reject("request_invalid")
        admission, bridge = self._admission, self._bridge
        with admission.freeze() as token:
            admission.require_wired(bridge)
            # Freeze admission before acquiring the bridge lock. Never wait for
            # off-lock calls while holding the lock they need on return.
            if not bridge._lock.acquire(blocking=False):
                admission.poison()
                _reject("untracked_bridge_call")
            mutated, lease = False, None
            try:
                with self._automatic_hold():
                    provider = self._before_stop(expected_scope)
                    threads = _PhysicalThreads(self._owner, provider,
                        independent_threads=self._independent_workbench_threads)
                    connections = [self._notebook.database._connection, self._formal.database._connection]
                    component = self._resources["_component_host"]
                    if component is not None and not self._retain_components:
                        connections.append(component.database._connection)
                    mutated = True
                    self._owner.stop()
                    self._owner.app.xingshi_design_workspace.stop()
                    threads.join(5.0)
                    self._queue_idle()
                    self._owner.call_queue.close()
                    self._stopped(threads)
                    self._close_storage_owners()
                    for connection in connections:
                        _connection_closed(connection)
                    if any(not host._closed or not host.database._closed or host._business_cleanup_failed
                           for host in (self._formal, None if self._retain_components else component) if host is not None):
                        _reject("cleanup_unknown")
                    bridge._owner = None
                    lease = _StoppedSnapshotLease(self, token, threads)
                    self._lease = lease
                    lease.open()
                    lease.recheck()
                    yield lease
                    lease.recheck()
            except BaseException:
                # Once shutdown has begun, failed physical proof must never be
                # cleared by a second empty stop or an implicit reconstruction.
                if mutated and (lease is None or not lease._safe_to_close):
                    admission.poison()
                raise
            finally:
                try:
                    if lease is not None:
                        try:
                            # Consumer cancellation must not skip the last owner
                            # check just because normal context exit was skipped.
                            if lease._safe_to_close:
                                lease.recheck()
                        finally:
                            lease.close()
                except BaseException:
                    admission.poison()
                    raise
                finally:
                    try:
                        if self._retained_lease is not None:
                            try:
                                self._retained_lease.close()
                            except BaseException:
                                admission.poison()
                                raise
                            finally:
                                self._retained_lease = None
                    finally:
                        self._lease = None
                        bridge._lock.release()


class _StoppedSnapshotLease(OfflineSnapshotLease):
    def __init__(self, port, token, threads):
        self._port, self._token, self._threads = port, token, threads
        self._values, self._closed, self._safe_to_close = {}, False, False

    @property
    def snapshots(self):
        if self._closed:
            _reject("lease_expired")
        return MappingProxyType(self._values)

    def open(self):
        for domain, path in (("formal", self._port._formal_path), ("notebook", self._port._notebook_path)):
            if _file_identity(path) != self._port._files[path]:
                _reject("source_path_changed")
            # Encode the absolute filename, not an authority. Windows native
            # identity paths can carry an extended prefix Path.as_uri misframes.
            uri = "file:" + quote(str(path), safe="/:") + "?mode=ro"
            connection = sqlite3.connect(uri, uri=True, isolation_level=None)
            self._values[domain] = connection
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            connection.execute("SELECT rootpage FROM sqlite_master LIMIT 1").fetchone()

    def recheck(self):
        self._safe_to_close = False
        port, bridge = self._port, self._port._bridge
        try:
            if self._closed or port._lease is not self:
                _reject("lease_expired")
            port._admission.require_wired(bridge)
            port._admission.require_frozen(self._token)
            port._native()
            if not port._resources_stopped():
                _reject("owner_revived")
            if port._retained_lease is not None:
                port._retained_lease.recheck()
            port._stopped(self._threads)
            if set(self._values) != {"formal", "notebook"}:
                _reject("snapshot_binding_invalid")
            for domain, path in (("formal", port._formal_path), ("notebook", port._notebook_path)):
                connection = self._values[domain]
                attached = connection.execute("PRAGMA database_list").fetchall()
                if (not connection.in_transaction or connection.execute("PRAGMA query_only").fetchone()[0] != 1
                        or len(attached) != 1 or attached[0][1] != "main"
                        or _plain_path(attached[0][2]) != path or _file_identity(path) != port._files[path]):
                    _reject("snapshot_binding_invalid")
            self._safe_to_close = True
        except BaseException:
            port._admission.poison()
            raise

    def close(self):
        self._closed = True
        failures = []
        for connection in self._values.values():
            try:
                connection.close()
            except BaseException as error:
                failures.append(error)
        if failures:
            _reject("cleanup_unknown")
