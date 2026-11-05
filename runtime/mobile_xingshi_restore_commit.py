"""Fenced, crash-reconciled publication of one fixed pair of cognition stores.

Two renames are NOT atomic. A durable signed intent fences every cold-start
owner until both fixed files are known published and the namespace/Notebook
registry has actually been installed. Unknown files never become a rollback
target. No source task is executed and no owner is automatically restarted.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import threading
from types import MappingProxyType
from urllib.parse import quote

import mobile_xingshi_archive as framing
from mobile_xingshi_archive_attestation import NativeXingshiArchiveAuthority
from mobile_xingshi_backup_owner import _plain_path
from mobile_xingshi_snapshot_port import (
    AndroidXingshiSnapshotPort, _BRIDGE_RESOURCES, _PhysicalThreads,
    _StoppedSnapshotLease, _connection_closed, _file_identity, _PHYSICAL_THREAD_PREFIXES,
)


DATABASE_LIMIT = 4 * 1024 * 1024 * 1024
JOURNAL_LIMIT = 64 * 1024
HANDOFF_RECEIPT = "handoff-completed.json"
HANDOFF_RECEIPT_LIMIT = 4096
_STATES = ("prepared", "formal_published", "pair_published", "committed", "reconciled")


class XingshiRestoreCommitError(RuntimeError):
    def __init__(self, code):
        self.code = "mobile.xingshi_restore." + code
        super().__init__(self.code)


def _reject(code):
    raise XingshiRestoreCommitError(code)


def database_digest(path):
    path = _plain_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= DATABASE_LIMIT:
        _reject("database_file_invalid")
    digest, count = hashlib.sha256(), 0
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            _reject("database_changed")
        while chunk := source.read(1024 * 1024):
            count += len(chunk)
            if count > DATABASE_LIMIT:
                _reject("database_file_invalid")
            digest.update(chunk)
    if count != info.st_size or _file_identity(path) != (info.st_dev, info.st_ino):
        _reject("database_changed")
    return digest.hexdigest()


def _sync_directory(path):
    if os.name == "nt":
        # Android production uses fsync(dir). Windows labelled host fixtures use
        # flushed files and atomic replace, not a claim of Android power-loss durability.
        return
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_once(path, value):
    encoded = framing._json(value)
    if len(encoded) > JOURNAL_LIMIT:
        _reject("journal_too_large")
    with Path(path).open("xb") as output:
        output.write(encoded)
        output.flush()
        os.fsync(output.fileno())
    _sync_directory(Path(path).parent)


def _replace_journal(path, value):
    pending = path.with_suffix(".next")
    if pending.exists():
        _reject("journal_unknown")
    _write_once(pending, value)
    os.replace(pending, path)
    _sync_directory(path.parent)


def _read_journal(path):
    path = _plain_path(path)
    if path.stat().st_size > JOURNAL_LIMIT:
        _reject("journal_too_large")
    value = framing._parse(path.read_bytes())
    fields = {"version", "operation_id", "state", "certificate", "certificate_sha256", "files"}
    if (type(value) is not dict or set(value) != fields or type(value["version"]) is not int
            or value["version"] != 1 or value["state"] not in _STATES
            or type(value["operation_id"]) is not str or len(value["operation_id"]) != 32
            or any(c not in "0123456789abcdef" for c in value["operation_id"])
            or type(value["files"]) is not dict or set(value["files"]) != {"formal", "notebook"}):
        _reject("journal_invalid")
    for domain, item in value["files"].items():
        if (type(item) is not dict or set(item) != {"candidate", "preimage", "old_sha256", "new_sha256"}
                or item["candidate"] != domain + ".candidate.sqlite3"
                or item["preimage"] != domain + ".preimage.sqlite3"
                or any(type(item[key]) is not str or len(item[key]) != 64
                       or any(c not in "0123456789abcdef" for c in item[key])
                       for key in ("old_sha256", "new_sha256"))):
            _reject("journal_invalid")
    return value


def _read_handoff_receipt(path):
    path = _plain_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > HANDOFF_RECEIPT_LIMIT:
        _reject("handoff_receipt_unknown")
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino) or opened.st_nlink != 1:
            _reject("handoff_receipt_unknown")
        encoded = source.read(HANDOFF_RECEIPT_LIMIT + 1)
    if len(encoded) > HANDOFF_RECEIPT_LIMIT or _file_identity(path) != (info.st_dev, info.st_ino):
        _reject("handoff_receipt_unknown")
    value = framing._parse(encoded)
    if (type(value) is not dict or set(value) != {"version", "operation_id", "activation_generation",
            "certificate_sha256", "state"} or type(value["version"]) is not int or value["version"] != 1
            or value["state"] != "completed" or type(value["activation_generation"]) is not int
            or value["activation_generation"] < 1):
        _reject("handoff_receipt_unknown")
    for key, length in (("operation_id", 32), ("certificate_sha256", 64)):
        if type(value[key]) is not str or len(value[key]) != length or any(c not in "0123456789abcdef" for c in value[key]):
            _reject("handoff_receipt_unknown")
    return value


def _publish_handoff_receipt(path, value):
    pending = path.with_suffix(".next")
    if path.exists():
        existing = _read_handoff_receipt(path)
        if existing == value and not pending.exists():
            return
    if pending.exists():
        if _read_handoff_receipt(pending) != value:
            _reject("handoff_receipt_unknown")
        os.replace(pending, path)
        _sync_directory(path.parent)
    else:
        _replace_journal(path, value)


def _handoff_file_stamp(path):
    info = _plain_path(path).stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def _unlink_handoff_file(path, stamp, *, preimage):
    if _handoff_file_stamp(path) != stamp:
        _reject("handoff_file_changed")
    if os.name == "nt" and preimage:
        # Only a digest-verified old file may have its Windows readonly bit cleared.
        os.chmod(path, path.stat().st_mode | stat.S_IWRITE)
        after = _handoff_file_stamp(path)
        if after[:4] != stamp[:4] or after[5] != stamp[5]:
            _reject("handoff_file_changed")
    path.unlink()


def _target_path(value):
    path = Path(value)
    parent = _plain_path(path.parent, directory=True)
    if path.name in {"", ".", ".."}:
        _reject("commit_binding_invalid")
    result = parent / path.name
    return _plain_path(result) if result.exists() else result


def _checkpoint_stopped_pair(paths):
    """Seal the fixed, fully closed restore targets before read-only snapshots."""
    if set(paths) != {"formal", "notebook"}:
        _reject("commit_binding_invalid")
    for value in paths.values():
        path = _plain_path(value)
        before = _file_identity(path)
        connection = None
        try:
            connection = sqlite3.connect("file:" + quote(str(path), safe="/:") + "?mode=rw",
                uri=True, isolation_level=None, timeout=0)
            checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            # DELETE-mode databases legitimately return (0, -1, -1).
            if (checkpoint is None or len(checkpoint) != 3 or checkpoint[0] != 0
                    or checkpoint[1] != checkpoint[2]):
                _reject("checkpoint_busy")
            mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()
            if mode is None or mode[0] != "delete":
                _reject("checkpoint_busy")
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", 0)
            _reject("checkpoint_busy" if code & 0xff in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
                    else "checkpoint_failed")
        finally:
            if connection is not None:
                connection.close()
        if (_file_identity(path) != before
                or any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))):
            _reject("publication_file_invalid")


class RestoreRegistryPort(ABC):
    """Durably install the native-verified DATA factory before owners can open."""

    @abstractmethod
    def install_committed(self, *, certificate, target_paths, operation_id):
        """Return None only after the committed fixed files and cold-start factory are bound."""


class OfflineRestoreLease(ABC):
    @property
    @abstractmethod
    def snapshots(self): ...

    @property
    @abstractmethod
    def target_paths(self): ...

    @abstractmethod
    def recheck(self): ...

    @abstractmethod
    def begin_publication(self, candidates):
        """Close true read snapshots, retain the physical fence and bind exact new inodes."""


class _AndroidRestoreLease(OfflineRestoreLease):
    def __init__(self, port, token, threads):
        self._port, self._token, self._threads = port, token, threads
        self._snapshot = _StoppedSnapshotLease(port, token, threads)
        self._publication, self._closed = False, False
        self._allowed = {path: {_file_identity(path)} for path in self.target_paths.values()}
        port._lease = self._snapshot
        self._snapshot.open()

    @property
    def snapshots(self):
        if self._publication or self._closed:
            _reject("snapshot_phase_expired")
        return self._snapshot.snapshots

    @property
    def target_paths(self):
        return MappingProxyType({"formal": self._port._formal_path, "notebook": self._port._notebook_path})

    def recheck(self):
        if self._closed:
            _reject("lease_expired")
        if not self._publication:
            return self._snapshot.recheck()
        port, bridge = self._port, self._port._bridge
        try:
            port._admission.require_wired(bridge)
            port._admission.require_frozen(self._token)
            port._native()
            if (any(getattr(bridge, name) is not None for name in _BRIDGE_RESOURCES)
                    or bridge._formal_binding is not None or bridge._component_binding is not None
                    or bridge._formal_close_failed):
                _reject("owner_revived")
            port._stopped(self._threads)
            for path, inodes in self._allowed.items():
                if not path.exists() or _file_identity(path) not in inodes:
                    _reject("publication_file_unknown")
        except BaseException:
            port._admission.poison()
            raise

    def begin_publication(self, candidates):
        if self._publication or set(candidates) != set(self.target_paths):
            _reject("publication_phase_invalid")
        self.recheck()
        for domain, target in self.target_paths.items():
            candidate = _plain_path(candidates[domain])
            if candidate.stat().st_dev != target.stat().st_dev or candidate == target:
                _reject("publication_file_invalid")
            self._allowed[target].add(_file_identity(candidate))
        self._snapshot.close()
        self._publication = True
        self.recheck()

    def close(self):
        try:
            self.recheck()
        finally:
            self._closed = True
            self._snapshot.close()


class AndroidXingshiRestorePort(AndroidXingshiSnapshotPort):
    """The same real stop/join proof, with a separately explicit publication phase."""

    def __init__(self, bridge, *, admission):
        super().__init__(bridge, admission=admission, retain_components=False)

    @contextmanager
    def _workbench_replace_hold(self):
        owner = self._resources["_workbench_owner"]
        if owner is None:
            yield
        else:
            with owner.cognition_replace_guard():
                yield

    @contextmanager
    def hold_restore(self, *, operation_id, expected_scope):
        if type(operation_id) is not str or not operation_id or len(operation_id) > 128:
            _reject("request_invalid")
        admission, bridge = self._admission, self._bridge
        with admission.freeze() as token:
            admission.require_wired(bridge)
            if not bridge._lock.acquire(blocking=False):
                admission.poison()
                _reject("untracked_bridge_call")
            mutated, lease = False, None
            try:
                with self._workbench_replace_hold(), self._automatic_hold():
                    provider = self._before_stop(expected_scope)
                    threads = _PhysicalThreads(self._owner, provider)
                    connections = [self._notebook.database._connection, self._formal.database._connection]
                    component = self._resources["_component_host"]
                    if component is not None:
                        connections.append(component.database._connection)
                    mutated = True
                    self._owner.stop()
                    self._owner.app.xingshi_design_workspace.stop()
                    threads.join(5.0)
                    self._queue_idle()
                    self._owner.call_queue.close()
                    self._stopped(threads)
                    bridge._discard_components()
                    bridge._discard_formal_host()
                    for connection in connections:
                        _connection_closed(connection)
                    if any(not host._closed or not host.database._closed or host._business_cleanup_failed
                           for host in (self._formal, component) if host is not None):
                        _reject("cleanup_unknown")
                    bridge._owner = None
                    _checkpoint_stopped_pair({"formal": self._formal_path, "notebook": self._notebook_path})
                    lease = _AndroidRestoreLease(self, token, threads)
                    lease.recheck()
                    yield lease
                    lease.recheck()
            except BaseException:
                safe_before_publication = False
                if lease is not None and not lease._publication:
                    try:
                        lease.recheck()
                        safe_before_publication = True
                    except BaseException:
                        pass
                if mutated and not safe_before_publication:
                    admission.poison()
                raise
            finally:
                try:
                    if lease is not None:
                        lease.close()
                except BaseException:
                    admission.poison()
                    raise
                finally:
                    self._lease = None
                    bridge._lock.release()


@dataclass(frozen=True)
class PairedCommitEvidence:
    operation_id: str
    state: str
    activation_generation: int
    namespace_installed: bool
    old_tasks_started: bool = False


class PairedCognitionCommitJournal:
    """Private fixed-path store. Cold reconciliation must run BEFORE any DB owner."""

    def __init__(self, *, directory, target_paths, authority):
        if type(authority) is not NativeXingshiArchiveAuthority or set(target_paths) != {"formal", "notebook"}:
            _reject("commit_binding_invalid")
        self.directory = _plain_path(directory, directory=True)
        self.targets = {key: _target_path(value) for key, value in target_paths.items()}
        if (len(set(self.targets.values())) != 2
                or any(path.is_relative_to(self.directory) for path in self.targets.values())):
            _reject("commit_binding_invalid")
        self.authority, self.path = authority, self.directory / "restore-intent.json"
        self._lock = threading.Lock()

    def pending(self):
        return self.path.exists() or self.path.with_suffix(".next").exists()

    def _verify_value(self, value, expected_snapshot):
        native = self.authority.verify_namespace(value["certificate"], expected_snapshot=expected_snapshot)
        binding = native["binding"]
        if (native["certificate_sha256"] != value["certificate_sha256"]
                or binding["operation_id"] != value["operation_id"]
                or any(value["files"][key]["new_sha256"] != binding[key + "_sha256"]
                       or value["files"][key]["old_sha256"] != binding["target_" + key + "_sha256"]
                       for key in self.targets)):
            _reject("journal_signature_binding_invalid")
        return value

    def _verified(self, expected_snapshot):
        value = self._verify_value(_read_journal(self.path), expected_snapshot)
        pending = self.path.with_suffix(".next")
        if pending.exists():
            following = self._verify_value(_read_journal(pending), expected_snapshot)
            before = {key: item for key, item in value.items() if key != "state"}
            after = {key: item for key, item in following.items() if key != "state"}
            if before != after or _STATES.index(following["state"]) - _STATES.index(value["state"]) not in (0, 1):
                _reject("journal_unknown")
            os.replace(pending, self.path)
            _sync_directory(self.directory)
            value = following
        return value

    def abort_unpublished(self, *, expected_snapshot):
        value = self._verified(expected_snapshot)
        if (value["state"] != "prepared"
                or any((self.directory / item["preimage"]).exists() for item in value["files"].values())
                or any(not target.exists() or database_digest(target) != value["files"][domain]["old_sha256"]
                       for domain, target in self.targets.items())):
            _reject("publication_outcome_requires_reconciliation")
        self.path.unlink()
        _sync_directory(self.directory)

    def prepare(self, *, operation_id, certificate, candidates, expected_snapshot):
        if self.pending() or set(candidates) != set(self.targets):
            _reject("pending_restore_exists")
        native = self.authority.verify_namespace(certificate, expected_snapshot=expected_snapshot)
        binding, files = native["binding"], {}
        if operation_id != binding["operation_id"]:
            _reject("operation_binding_invalid")
        for domain, target in self.targets.items():
            candidate = _plain_path(candidates[domain])
            expected = self.directory / (domain + ".candidate.sqlite3")
            if (candidate != expected or candidate.stat().st_dev != target.stat().st_dev
                    or any(Path(str(target) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))):
                _reject("publication_file_invalid")
            new = database_digest(candidate)
            if new != binding[domain + "_sha256"]:
                _reject("candidate_signature_binding_invalid")
            files[domain] = {"candidate": expected.name, "preimage": domain + ".preimage.sqlite3",
                             "old_sha256": database_digest(target), "new_sha256": new}
            if files[domain]["old_sha256"] != binding["target_" + domain + "_sha256"]:
                _reject("target_signature_binding_invalid")
            if (self.directory / files[domain]["preimage"]).exists():
                _reject("preimage_unknown")
        _write_once(self.path, {"version": 1, "operation_id": operation_id, "state": "prepared",
            "certificate": certificate, "certificate_sha256": native["certificate_sha256"], "files": files})

    def _publish_one(self, domain, value):
        info, target = value["files"][domain], self.targets[domain]
        candidate, preimage = self.directory / info["candidate"], self.directory / info["preimage"]
        if target.exists():
            actual = database_digest(target)
            if actual == info["new_sha256"] and preimage.exists():
                if not preimage.exists() or database_digest(preimage) != info["old_sha256"]:
                    _reject("preimage_unknown")
                os.chmod(preimage, stat.S_IRUSR)
                return
            if actual != info["old_sha256"]:
                _reject("target_changed_or_unknown")
            if preimage.exists():
                _reject("preimage_unknown")
            if not candidate.exists() or database_digest(candidate) != info["new_sha256"]:
                _reject("candidate_changed_or_unknown")
            os.replace(target, preimage)
            _sync_directory(target.parent)
            _sync_directory(self.directory)
        elif not preimage.exists() or database_digest(preimage) != info["old_sha256"]:
            _reject("target_missing_unknown")
        if not candidate.exists() or database_digest(candidate) != info["new_sha256"]:
            _reject("candidate_changed_or_unknown")
        os.replace(candidate, target)
        _sync_directory(target.parent)
        _sync_directory(self.directory)
        if database_digest(target) != info["new_sha256"]:
            _reject("published_pair_unknown")
        with preimage.open("r+b") as saved:
            os.chmod(preimage, stat.S_IRUSR)
            os.fsync(saved.fileno())
        _sync_directory(self.directory)

    def reconcile(self, *, expected_snapshot, lease, registry):
        if not isinstance(lease, OfflineRestoreLease) or not isinstance(registry, RestoreRegistryPort):
            _reject("physical_and_registry_ports_required")
        if not self._lock.acquire(blocking=False):
            _reject("commit_busy")
        try:
            value = self._verified(expected_snapshot)
            if dict(lease.target_paths) != self.targets:
                _reject("physical_target_binding_invalid")
            if lease.recheck() is not None:
                _reject("physical_lease_invalid")
            candidates = {domain: self.directory / info["candidate"] for domain, info in value["files"].items()}
            # A cold port must support already-published candidates and bind their known inodes itself.
            if lease.begin_publication(candidates) is not None:
                _reject("physical_lease_invalid")
            for domain, state in (("formal", "formal_published"), ("notebook", "pair_published")):
                self._publish_one(domain, value)
                if _STATES.index(value["state"]) < _STATES.index(state):
                    value["state"] = state
                    _replace_journal(self.path, value)
                lease.recheck()
            if _STATES.index(value["state"]) < _STATES.index("committed"):
                value["state"] = "committed"
                _replace_journal(self.path, value)
            self.authority.verify_namespace(value["certificate"], expected_snapshot=expected_snapshot)
            if registry.install_committed(certificate=value["certificate"], target_paths=MappingProxyType(self.targets),
                                          operation_id=value["operation_id"]) is not None:
                _reject("registry_installation_unknown")
            lease.recheck()
            if value["state"] != "reconciled":
                value["state"] = "reconciled"
                _replace_journal(self.path, value)
            return PairedCommitEvidence(value["operation_id"], value["state"],
                value["certificate"]["binding"]["activation_generation"], True)
        finally:
            self._lock.release()

    def finish_handoff(self, *, verified_value, expected_snapshot, receipt):
        """Remove only this startup-verified operation's obsolete private files."""
        with self._lock:
            if (verified_value["state"] != "reconciled" or self.path.with_suffix(".next").exists()
                    or _read_journal(self.path) != verified_value
                    or self.directory.name != verified_value["operation_id"]):
                _reject("handoff_intent_changed")
            self._verify_value(verified_value, expected_snapshot)
            expected_receipt = {"version": 1, "operation_id": verified_value["operation_id"],
                "activation_generation": verified_value["certificate"]["binding"]["activation_generation"],
                "certificate_sha256": verified_value["certificate_sha256"], "state": "completed"}
            if receipt != expected_receipt:
                _reject("handoff_receipt_unknown")
            allowed = {self.path.name}
            files = []
            for item in verified_value["files"].values():
                for key, digest in (("preimage", "old_sha256"), ("candidate", "new_sha256")):
                    path = self.directory / item[key]
                    allowed.add(path.name)
                    if path.exists():
                        files.append((path, item[digest], key == "preimage"))
            if any(path.name not in allowed for path in self.directory.iterdir()):
                _reject("handoff_residue_unknown")
            verified_files = []
            # Validate every owned file before deleting any; never hash live stores.
            for path, digest, preimage in files:
                stamp = _handoff_file_stamp(path)
                if database_digest(path) != digest or _handoff_file_stamp(path) != stamp:
                    _reject("handoff_file_unknown")
                verified_files.append((path, stamp, preimage))
            for path, stamp, preimage in verified_files:
                _unlink_handoff_file(path, stamp, preimage=preimage)
                _sync_directory(self.directory)
            if any(path.name != self.path.name for path in self.directory.iterdir()):
                _reject("handoff_residue_unknown")
            _publish_handoff_receipt(self.directory.parent / HANDOFF_RECEIPT, receipt)
            if _read_journal(self.path) != verified_value:
                _reject("handoff_intent_changed")
            self.path.unlink()
            _sync_directory(self.directory)
            self.directory.rmdir()
            _sync_directory(self.directory.parent)


class _ColdRestoreLease(OfflineRestoreLease):
    def __init__(self, controller, token, journal, expected_snapshot, scope):
        self.controller, self.token, self.journal = controller, token, journal
        self.snapshot, self.scope = dict(expected_snapshot), scope
        self._closed, self._publication = False, False
        self._allowed = {path: set() for path in journal.targets.values()}
        value = journal._verified(self.snapshot)
        for domain, target in journal.targets.items():
            item = value["files"][domain]
            for path, digest in ((target, None), (journal.directory / item["candidate"], item["new_sha256"]),
                                 (journal.directory / item["preimage"], item["old_sha256"])):
                if path.exists():
                    actual = database_digest(path)
                    if actual not in ({item["old_sha256"], item["new_sha256"]} if digest is None else {digest}):
                        _reject("cold_file_unknown")
                    self._allowed[target].add(_file_identity(path))
            if not target.exists() and not (journal.directory / item["preimage"]).exists():
                _reject("cold_file_unknown")
        self.recheck()

    @property
    def snapshots(self):
        _reject("cold_snapshot_not_available")

    @property
    def target_paths(self):
        return MappingProxyType(self.journal.targets)

    def recheck(self):
        root, bridge = self.controller, self.controller.bridge
        if self._closed:
            _reject("lease_expired")
        root.admission.require_wired(bridge)
        root.admission.require_frozen(self.token)
        if (bridge._identity is not root.identity or bridge._formal_close_failed
                or any(getattr(bridge, key) is not None for key in _BRIDGE_RESOURCES)
                or bridge._formal_binding is not None or bridge._component_binding is not None):
            _reject("cold_owner_not_absent")
        with root.identity.authenticated_operation(self.snapshot):
            root.identity.authorize(self.scope, action="xingshi.backup.cold_restore")
        for target, allowed in self._allowed.items():
            if target.exists() and _file_identity(target) not in allowed:
                _reject("publication_file_unknown")
            if any(Path(str(target) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
                _reject("cold_writer_or_recovery_unknown")
        if any(thread.name.startswith(_PHYSICAL_THREAD_PREFIXES)
               for thread in threading.enumerate() if thread is not threading.current_thread()):
            _reject("cold_physical_work_unknown")

    def begin_publication(self, candidates):
        if self._publication or set(candidates) != set(self.target_paths):
            _reject("publication_phase_invalid")
        self.recheck()
        self._publication = True


class MobileXingshiRestoreController:
    """Composition calls reconcile_startup before constructing either database owner."""
    def __init__(self, bridge, *, admission, registry):
        from mobile_bridge_admission import BridgeOperationAdmission
        from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry
        if (type(registry) is not MobileXingshiNamespaceRegistry
                or type(admission) is not BridgeOperationAdmission
                or bridge._identity is not registry.identity):
            _reject("controller_binding_invalid")
        self.bridge, self.admission, self.registry = bridge, admission, registry
        self.identity = registry.identity
        admission.require_wired(bridge)

    def reconcile_startup(self, *, expected_snapshot):
        results = []
        completed = {}
        with self.admission.freeze() as token:
            if not self.bridge._lock.acquire(blocking=False):
                _reject("cold_untracked_call")
            try:
                for directory in self.registry.operation_directories():
                    journal = PairedCognitionCommitJournal(directory=directory, target_paths=self.registry.targets,
                        authority=self.registry.authority)
                    if not journal.pending():
                        continue
                    value = journal._verified(expected_snapshot)
                    if value["state"] == "reconciled":
                        # Old committed data can have lawful new writes. Do not
                        # compare it with an earlier publication hash or replay it.
                        completed[value["operation_id"]] = (journal, value)
                        continue
                    lease = _ColdRestoreLease(self, token, journal, expected_snapshot, self.registry.target_scope)
                    try:
                        results.append(journal.reconcile(expected_snapshot=expected_snapshot, lease=lease,
                                                        registry=self.registry))
                        completed[value["operation_id"]] = (journal, journal._verified(expected_snapshot))
                    finally:
                        lease._closed = True
                self.registry.load(expected_snapshot=expected_snapshot)
                if self.registry.binding is not None:
                    current = completed.get(self.registry.binding["operation_id"])
                    if current is not None:
                        self.registry._bind_startup_handoff(*current)
                return tuple(results)
            except BaseException:
                self.admission.poison()
                raise
            finally:
                self.bridge._lock.release()
