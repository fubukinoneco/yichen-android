"""Local-only standard-container composition around the original restore owner.

Only native final-frame, physical EOF and complete outer inventory verification
release a whole signed material. Python never handles plaintext crypto frames.
The signed SQLite archive still goes through its existing strict validators.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import sys

from mobile_identity import MobileIdentityHost
import mobile_xingshi_archive as framing
from mobile_xingshi_backup_owner import (
    EXPORT_PURPOSE, IMPORT_PURPOSE, MobileXingshiBackupError, _Authorization, _plain_path,
)


MAX_CONTAINER_BYTES = framing.ARCHIVE_LIMIT + 16 * 1024 * 1024
MATERIAL_NAME = "Android SQLite signed archive"
MATERIAL_TYPE = "application/zip"
MATERIAL_OWNER = "xingshi.android.sqlite"


def _reject(code):
    raise MobileXingshiBackupError("migration_" + code)


def _hash(value, length=64):
    if type(value) is not str or len(value) != length or any(c not in "0123456789abcdef" for c in value):
        _reject("native_response_invalid")
    return value


def _current(snapshot):
    return {field: snapshot[field] for field in
            ("generation", "auth_session_id", "formal_person_id", "workspace_database_key")}


def _file_digest(path, *, limit=MAX_CONTAINER_BYTES):
    path = _plain_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
        _reject("file_invalid")
    digest, count = hashlib.sha256(), 0
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            _reject("file_changed")
        while chunk := source.read(1024 * 1024):
            count += len(chunk)
            if count > limit:
                _reject("file_invalid")
            digest.update(chunk)
    if count != info.st_size or (path.stat().st_dev, path.stat().st_ino) != (info.st_dev, info.st_ino):
        _reject("file_changed")
    return digest.hexdigest(), count


@dataclass(frozen=True)
class StandardMigrationArtifact:
    path: Path
    sha256: str
    bytes: int
    package_id: str
    inventory_sha256: str


class NativeMigrationContainer:
    """Exact bound native host operations, never a model-visible crypto tool."""

    def __init__(self, identity, *, private_directory):
        if not isinstance(identity, MobileIdentityHost):
            _reject("identity_binding_invalid")
        self.identity = identity
        self.directory = _plain_path(private_directory, directory=True)
        self._active = None
        self.cleanup_warning = None

    def _request(self, authorization, snapshot, path, digest, purpose):
        if (type(authorization) is not _Authorization
                or authorization.arguments["purpose"] != purpose
                or self._active is not None):
            _reject("authorization_binding_invalid")
        path = _plain_path(path)
        if not path.is_relative_to(self.directory):
            _reject("private_candidate_required")
        if _file_digest(path)[0] != digest:
            _reject("file_changed")
        with self.identity.authenticated_operation(snapshot) as current:
            self.identity.verify_receipt(authorization.signed, **authorization.arguments)
            request = {"current": _current(current), "receipt": authorization.signed,
                "operation_id": authorization.operation_id,
                "proposal_hash": authorization.arguments["proposal_hash"],
                "input_path": path, "input_sha256": digest}
            if purpose == IMPORT_PURPOSE:
                if (type(authorization.proposal) is not dict
                        or authorization.proposal.get("candidate_sha256") != digest
                        or authorization.proposal.get("operation_id") != authorization.operation_id
                        or authorization.proposal.get("purpose") != IMPORT_PURPOSE):
                    _reject("authorization_binding_invalid")
                request["authorization_proposal"] = authorization.proposal
            return request

    def _output(self, value, *, import_material=False):
        fields = ({"package_id", "container_sha256", "path", "sha256", "bytes", "material"}
                  if import_material else
                  {"package_id", "path", "sha256", "bytes", "archive_bytes", "inventory_sha256"})
        if type(value) is not dict or set(value) != fields:
            _reject("native_response_invalid")
        _hash(value["package_id"])
        _hash(value["sha256"])
        if type(value["bytes"]) is not int or not 0 < value["bytes"] <= MAX_CONTAINER_BYTES:
            _reject("native_response_invalid")
        path = _plain_path(value["path"])
        # Rust canonicalization uses a Windows verbatim anchor. The already
        # checked plain ancestors must still identify our actual private root.
        within_directory = path.is_relative_to(self.directory) or any(
            parent.samefile(self.directory) for parent in path.parents)
        if not within_directory or _file_digest(path) != (value["sha256"], value["bytes"]):
            _reject("native_file_binding_invalid")
        if import_material:
            _hash(value["container_sha256"])
            material = value["material"]
            if (type(material) is not dict or set(material) != {"material_id", "logical_name", "media_type",
                    "owner", "revision", "sha256", "captured_at_unix_ms", "bytes"}
                    or material["material_id"] != value["sha256"] or material["logical_name"] != MATERIAL_NAME
                    or material["media_type"] != MATERIAL_TYPE or material["owner"] != MATERIAL_OWNER
                    or material["sha256"] != value["sha256"] or type(material["bytes"]) is not int
                    or material["bytes"] != value["bytes"]
                    or type(material["captured_at_unix_ms"]) is not int or material["captured_at_unix_ms"] < 1):
                _reject("material_incompatible")
            _hash(material["revision"])
        else:
            _hash(value["inventory_sha256"])
            if type(value["archive_bytes"]) is not int or not 0 < value["archive_bytes"] <= MAX_CONTAINER_BYTES:
                _reject("native_response_invalid")
        return path

    @contextmanager
    def _hold(self, authorization, snapshot, path, digest, purpose):
        request = self._request(authorization, snapshot, path, digest, purpose)
        operation = authorization.operation_id
        self.cleanup_warning = None
        self._active = operation
        try:
            with self.identity.authenticated_operation(snapshot):
                method = (self.identity.seal_xingshi_migration_container if purpose == EXPORT_PURPOSE
                          else self.identity.open_xingshi_migration_container)
                value = method(**request)
            output = self._output(value, import_material=purpose == IMPORT_PURPOSE)
            if purpose == IMPORT_PURPOSE and value["container_sha256"] != digest:
                _reject("candidate_changed")
            yield value, output
            if _file_digest(output) != (value["sha256"], value["bytes"]):
                _reject("native_file_changed")
        finally:
            released = False
            try:
                # A failed response may still have issued this slot. Release
                # only the exact operation, never another outstanding artifact.
                with self.identity.authenticated_operation(snapshot) as current:
                    result = self.identity.release_xingshi_migration_container(
                        current=_current(current), operation_id=operation)
                if type(result) is not dict or result != {"released": True}:
                    _reject("native_release_unknown")
                released = True
            except Exception:
                # Native may still own this exact slot. Keep it unavailable;
                # cleanup cannot hide an already known publication or commit.
                self.cleanup_warning = "mobile.xingshi_migration.native_release_unknown"
            finally:
                if released:
                    self._active = None

    @contextmanager
    def seal(self, path, *, snapshot, authorization):
        digest, _ = _file_digest(path)
        with self._hold(authorization, snapshot, path, digest, EXPORT_PURPOSE) as (value, output):
            yield StandardMigrationArtifact(output, value["sha256"], value["bytes"],
                                            value["package_id"], value["inventory_sha256"])

    @contextmanager
    def open(self, path, *, snapshot, authorization):
        digest, _ = _file_digest(path)
        with self._hold(authorization, snapshot, path, digest, IMPORT_PURPOSE) as (value, output):
            yield value, output


class MobileXingshiMigrationCoordinator:
    """Own one private preview capability and the original authorized replacement."""

    def __init__(self, bridge):
        from mobile_identity import RustCanonicalJson
        from mobile_xingshi_archive_attestation import NativeXingshiArchiveSealer
        from mobile_xingshi_backup_owner import MobileXingshiBackupOwner
        from mobile_xingshi_restore_stage import MobileXingshiRestoreStager
        from mobile_xingshi_snapshot_port import AndroidXingshiCopySnapshotPort
        self.bridge = bridge
        with bridge._lock:
            host = bridge._ensure_management_host()
            self._formal, self._identity = host, host.identity
            directory = bridge._identity_root / "backup-staging"
            directory.mkdir(exist_ok=True)
            self.container = NativeMigrationContainer(host.identity, private_directory=directory)
            self.snapshot_port = AndroidXingshiCopySnapshotPort(bridge, admission=bridge._backup_admission,
                private_directory=directory)
            self.restore_port = None
            self.owner = MobileXingshiBackupOwner(host.identity, host.governance, self.snapshot_port,
                notebook_database_path=self.snapshot_port.notebook_database_path, private_directory=directory,
                canonical_port=RustCanonicalJson(host.identity.library_path),
                archive_sealer=NativeXingshiArchiveSealer(host.identity), migration_container=self.container,
                namespace_registry=host.namespace_registry)
            self.stager = MobileXingshiRestoreStager(self.owner)
        self._input_context = self._candidate = self._preview = None
        self.cleanup_warning = None

    def export(self, *, password, reason, document_sink):
        if not callable(getattr(document_sink, "copyArchive", None)):
            _reject("document_sink_invalid")
        published = False
        try:
            with self.owner.export(password=password, reason=reason) as artifact:
                published = True
                size = document_sink.copyArchive(str(artifact.path))
                if type(size) is not int or size != artifact.path.stat().st_size:
                    _reject("publication_unknown")
                result = {"ok": True, "state": "exported", "sha256": artifact.sha256,
                    "bytes": size, "format_version": artifact.format_version,
                    "runtime_stopped": False, "cleanup_unknown": False, "workbench_stopped": False,
                    "restart_required": False, "live_changed": False}
            result["cleanup_warning"] = self.container.cleanup_warning
            return result
        except BaseException as error:
            if isinstance(error, MobileXingshiBackupError) and published:
                error.publication_may_have_started = True
            raise

    def preview(self, *, password, reason, document_source):
        if self._candidate is not None or not callable(getattr(document_source, "copyArchive", None)):
            _reject("document_source_invalid")
        authorization = None
        context = self.owner.restore_input()
        candidate = context.__enter__()
        try:
            copied = document_source.copyArchive(str(candidate.path), MAX_CONTAINER_BYTES)
            digest, size = _file_digest(candidate.path)
            if type(copied) is not int or copied != size:
                _reject("document_copy_unknown")
            authorization = self.owner._authorize(password, reason, IMPORT_PURPOSE, candidate_sha256=digest)
            with self.container.open(candidate.path, snapshot=self.owner._snapshot,
                                     authorization=authorization) as (_, material):
                # Replace only this owner-created private candidate after the
                # native whole-container completion, not a live database path.
                with material.open("rb") as source, candidate.path.open("wb") as output:
                    while chunk := source.read(1024 * 1024):
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
            preview = self.stager.validate(candidate, password=password, reason=reason)
            self._input_context, self._candidate, self._preview = context, candidate, preview
            return {"ok": True, "state": preview.state, "candidate_ref": candidate.candidate_ref,
                "source_workspace_id": preview.source_workspace_id,
                "target_workspace_id": preview.target_workspace_id, "sha256": preview.envelope_sha256,
                "source_device_id": preview.source_device_id,
                "exported_at_unix_ms": preview.exported_at_unix_ms,
                "table_rows": {domain + "." + table: count for domain, table, count in preview.schema.table_rows},
                "requires_confirmation": True, "ready_to_replace": False, "runtime_stopped": False,
                "restart_required": False, "cleanup_unknown": False, "live_changed": False,
                "cleanup_warning": self.container.cleanup_warning}
        except BaseException:
            try:
                context.__exit__(*sys.exc_info())
            except Exception:
                self.cleanup_warning = "mobile.xingshi_migration.private_candidate_cleanup_failed"
            raise
        finally:
            password = None
            if authorization is not None:
                authorization.signed.clear()

    def cancel(self, candidate_ref):
        if self._candidate is None or candidate_ref != self._candidate.candidate_ref:
            _reject("candidate_binding_invalid")
        context = self._input_context
        self._input_context = self._candidate = self._preview = None
        self.cleanup_warning = self.cleanup_warning or self.container.cleanup_warning
        try:
            context.__exit__(None, None, None)
        except Exception:
            self.cleanup_warning = self.cleanup_warning or "mobile.xingshi_migration.private_candidate_cleanup_failed"
        return {"ok": True, "state": "cancelled", "runtime_stopped": False,
                "restart_required": False, "cleanup_unknown": False, "live_changed": False,
                "candidate_retained": False, "cleanup_warning": self.cleanup_warning}

    def replace(self, candidate_ref, *, password, reason, confirm):
        from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry
        from mobile_xingshi_restore_commit import AndroidXingshiRestorePort
        if (confirm is not True or self._candidate is None
                or candidate_ref != self._candidate.candidate_ref):
            _reject("confirmation_required")
        # Only explicit overwrite binds the original running-owner stop port.
        # Validation without an execution instance does not fabricate a lease.
        self.restore_port = AndroidXingshiRestorePort(self.bridge, admission=self.bridge._backup_admission)
        self.stager.bind_restore_port(self.restore_port)
        registry = self.owner._namespace_registry
        if registry is None:
            directory = self.owner._formal_path.parent / "xingshi-restore"
            directory.mkdir(exist_ok=True)
            registry = MobileXingshiNamespaceRegistry(identity=self.owner._identity, target_scope=self.owner._scope,
                target_paths={"formal": self.owner._formal_path, "notebook": self.owner._notebook_path},
                directory=directory)
        else:
            registry.require_active()
        candidate = self._candidate
        evidence = None
        self.cleanup_warning = self.container.cleanup_warning
        self.publication_may_have_started = False
        try:
            with self.stager.prepare_replace(candidate, password=password, reason=reason, registry=registry) as prepared:
                try:
                    evidence = prepared.commit(registry=registry)
                finally:
                    self.publication_may_have_started = bool(prepared._lease._publication)
                if evidence.state != "reconciled" or evidence.namespace_installed is not True:
                    _reject("commit_unknown")
                self.bridge._xingshi_restore_completed(self.owner._snapshot)
        except Exception:
            if evidence is None or evidence.state != "reconciled" or evidence.namespace_installed is not True:
                raise
            self.cleanup_warning = "mobile.xingshi_migration.post_commit_cleanup_failed"
        finally:
            password = None
            warning = self.cleanup_warning
            self.cancel(candidate_ref)
            self.cleanup_warning = warning or self.cleanup_warning
        return {"ok": True, "state": evidence.state, "operation_id": evidence.operation_id,
                "activation_generation": evidence.activation_generation,
                "namespace_installed": evidence.namespace_installed, "old_tasks_started": False,
                "restart_required": True, "runtime_stopped": True, "cleanup_unknown": False,
                "candidate_retained": False, "cleanup_warning": self.cleanup_warning}
