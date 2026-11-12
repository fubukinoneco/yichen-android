"""Password-authorized, lease-bound cognition export and private input staging.

The user explicitly approved this Android-only owner on 2026-10-05: existing
native password receipts and fixed-table export. Backup/preview use private
copies without stopping the software; only explicit overwrite owns shutdown.
No request-supplied scope, path or receipt replaces trusted composition.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import uuid

from core.beichen_hub.governance.contracts import HardPermission
from mobile_governance import GovernanceIntegrityError, MobileGovernance
from mobile_identity import MobileIdentityError, MobileIdentityHost
import mobile_xingshi_archive as framing
from mobile_xingshi_archive_schema import (
    ArchiveSchemaError, ArchiveSchemaEvidence, validate_archive_schema, validate_snapshots,
)
from xingshi_business_contracts import TERMINAL
from xingshi_contracts import AuthenticatedXingshiScope, XingshiAccessDenied, canonical_hash


EXPORT_PURPOSE = "xingshi_backup_export"
IMPORT_PURPOSE = "xingshi_backup_import"
RESTORE_BLOCKERS = (
    "source_signature_attestation_unavailable",
    "historical_namespace_activation_unavailable",
    "target_m01_and_cognition_epoch_binding_unavailable",
    "paired_database_crash_commit_unavailable",
    "inert_execution_and_notebook_restore_unavailable",
)
_AUTH_ERRORS = (MobileIdentityError, XingshiAccessDenied, GovernanceIntegrityError)


class MobileXingshiBackupError(RuntimeError):
    def __init__(self, code, *, absent_groups=(), validation_code=None,
                 publication_may_have_started=False):
        self.code = "mobile.xingshi_backup." + code
        self.absent_groups = tuple(absent_groups)
        self.validation_code = validation_code
        self.publication_may_have_started = publication_may_have_started
        super().__init__(self.code)


class OfflineSnapshotLease(ABC):
    """Root-owned stable pair, not an authorization token from a request."""

    @property
    @abstractmethod
    def snapshots(self) -> Mapping[str, sqlite3.Connection]:
        """Two fixed connections with query_only and active BEGIN."""

    @abstractmethod
    def recheck(self) -> None:
        """Check this port's stable pair and original identity binding."""


class OfflineSnapshotPort(ABC):
    requires_live_authority = False

    def snapshot_paths(self, lease):
        """Private copy ports bind their own paths; stopped ports use origins."""
        return None

    @abstractmethod
    def hold(self, *, operation_id: str, expected_scope: AuthenticatedXingshiScope):
        """Return a context manager yielding an OfflineSnapshotLease.

        Copy ports release live locks before yielding private views. Restore
        ports keep physical shutdown admission through their own lease exit.
        """


@dataclass(frozen=True)
class BackupAuthorizationEvidence:
    receipt_id: str
    actor_person_id: str
    purpose: str
    proposal_hash: str
    issued_at_unix_ms: int
    expires_at_unix_ms: int
    governance_revision: int


@dataclass(frozen=True)
class ExportArtifact:
    operation_id: str
    path: Path
    sha256: str
    evidence: ArchiveSchemaEvidence
    authorization: BackupAuthorizationEvidence
    format_version: int = 1


@dataclass(frozen=True)
class RestoreInput:
    candidate_ref: str
    path: Path


@dataclass(frozen=True)
class RestoreStagingEvidence:
    candidate_ref: str
    state: str
    ready_to_replace: bool
    source_workspace_id: str
    target_workspace_id: str
    sha256: str
    schema: ArchiveSchemaEvidence
    authorization: BackupAuthorizationEvidence
    blockers: tuple[str, ...]


@dataclass(frozen=True)
class _Authorization:
    operation_id: str
    actor: str
    revision: int
    arguments: dict = field(repr=False)
    signed: dict = field(repr=False)
    proposal: dict = field(default_factory=dict, repr=False)

    def evidence(self):
        return BackupAuthorizationEvidence(self.signed["receipt_id"], self.actor,
            self.arguments["purpose"], self.arguments["proposal_hash"],
            self.signed["issued_at_unix_ms"], self.signed["expires_at_unix_ms"], self.revision)


def _reject(code, **metadata):
    raise MobileXingshiBackupError(code, **metadata)


def _plain_path(path, *, directory=False):
    value = Path(path)
    if not value.is_absolute():
        _reject("private_path_invalid")
    # Resolve only after rejecting links/reparse points, including ancestors.
    for part in (value, *value.parents):
        info = part.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            _reject("private_path_invalid")
    if directory and not value.is_dir():
        _reject("private_path_invalid")
    return value.resolve(strict=True)


def _reclaim_cold_preview_inputs(data_root):
    """The cold main-process bridge calls this before any preview can exist."""
    prefix, suffix = "xingshi-input-", ".zip"
    try:
        root = _plain_path(data_root, directory=True)
        directory = _plain_path(root / "backup-staging", directory=True)
        if directory.parent != root:
            return
        with os.scandir(directory) as entries:
            for count, entry in enumerate(entries):
                if count >= 1024:
                    break
                name = entry.name
                if not name.startswith(prefix) or not name.endswith(suffix):
                    continue
                ref = name[len(prefix):-len(suffix)]
                if len(ref) != 32 or any(c not in "0123456789abcdef" for c in ref):
                    continue
                try:
                    # Windows DirEntry metadata does not include link counts.
                    info = os.lstat(entry.path)
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                            or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                            or hasattr(os, "getuid") and info.st_uid != os.getuid()):
                        continue
                    os.unlink(entry.path)
                except OSError:
                    continue
    except (OSError, MobileXingshiBackupError):
        # Optional scratch reclamation must not prevent identity startup.
        return


def _digest(path):
    path = _plain_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > framing.ARCHIVE_LIMIT:
        _reject("candidate_invalid")
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            _reject("candidate_changed")
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > framing.ARCHIVE_LIMIT:
                _reject("candidate_invalid")
            digest.update(chunk)
    return digest.hexdigest()


class MobileXingshiBackupOwner:
    """A single exact native/governance binding, supplied only by composition."""

    def __init__(self, identity, governance, offline_port, *, notebook_database_path,
                 private_directory, canonical_port, archive_sealer=None, migration_container=None,
                 namespace_registry=None):
        if (not isinstance(identity, MobileIdentityHost) or not isinstance(governance, MobileGovernance)
                or governance.identity is not identity or not isinstance(offline_port, OfflineSnapshotPort)
                or not callable(getattr(canonical_port, "serialize", None))):
            _reject("owner_binding_invalid")
        self._identity, self._governance = identity, governance
        self._database, self._offline = governance.database, offline_port
        self._canonical = canonical_port
        if archive_sealer is not None:
            from mobile_xingshi_archive_attestation import NativeXingshiArchiveSealer
            if (type(archive_sealer) is not NativeXingshiArchiveSealer
                    or archive_sealer.authority.identity is not identity):
                _reject("archive_sealer_binding_invalid")
        self._archive_sealer = archive_sealer
        if migration_container is not None:
            from mobile_xingshi_migration_coordinator import NativeMigrationContainer
            if (type(migration_container) is not NativeMigrationContainer
                    or migration_container.identity is not identity or archive_sealer is None):
                _reject("migration_container_binding_invalid")
        self._migration_container = migration_container
        self._operation_lock = threading.Lock()
        self._input_lock = threading.RLock()
        self._inputs = {}
        with self._errors():
            self._directory = _plain_path(private_directory, directory=True)
            self._formal_path = _plain_path(governance.database.path)
            self._notebook_path = Path(notebook_database_path)
            if not self._notebook_path.is_absolute() or self._notebook_path == self._formal_path:
                _reject("owner_binding_invalid")
            # The private exchange folder must not contain either source DB.
            if (self._formal_path.is_relative_to(self._directory)
                    or self._notebook_path.resolve().is_relative_to(self._directory)):
                _reject("owner_binding_invalid")
            with identity.authenticated_operation() as snapshot:
                self._snapshot = dict(snapshot)
                self._scope = governance.scope()
                self._live_authority()
            self._namespace_registry = namespace_registry
            self._data_scope = self._scope
            if namespace_registry is not None:
                from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry
                if (type(namespace_registry) is not MobileXingshiNamespaceRegistry
                        or namespace_registry.identity is not identity or namespace_registry.target_scope != self._scope
                        or namespace_registry.targets != {"formal": self._formal_path, "notebook": _plain_path(self._notebook_path)}):
                    _reject("owner_binding_invalid")
                namespace_registry.require_active()
                self._data_scope = namespace_registry.write_scope

    @contextmanager
    def _errors(self, publication=None):
        try:
            yield
        except MobileXingshiBackupError as error:
            if publication and publication[0]:
                error.publication_may_have_started = True
            raise
        except _AUTH_ERRORS:
            raise MobileXingshiBackupError("authorization_denied",
                publication_may_have_started=bool(publication and publication[0])) from None
        except ArchiveSchemaError as error:
            raise MobileXingshiBackupError("schema_validation_failed", validation_code=error.code,
                publication_may_have_started=bool(publication and publication[0])) from None
        except Exception:
            # A storage or root callback diagnostic can contain private paths/text.
            raise MobileXingshiBackupError("storage_or_lifecycle_failed",
                publication_may_have_started=bool(publication and publication[0])) from None

    @contextmanager
    def _exclusive(self):
        if not self._operation_lock.acquire(blocking=False):
            _reject("busy")
        try:
            yield
        finally:
            self._operation_lock.release()

    def _live_authority(self):
        if (self._governance.identity is not self._identity
                or self._governance.database is not self._database
                or self._database.path.resolve() != self._formal_path):
            _reject("owner_binding_invalid")
        self._identity.authorize(self._scope, action="mobile.xingshi_backup.authorize")
        self._governance.authorize(self._scope, action="mobile.xingshi_backup.authorize")
        state = self._governance.status()
        if self._governance.authorize_current(state["person_id"], HardPermission.MEMORY_PRIVILEGED_MAINTAIN)["allowed"] is not True:
            _reject("authorization_denied")
        return state

    def _authorize(self, password, reason, purpose, *, candidate_sha256=None):
        if (type(password) is not str or not 1 <= len(password) <= 4096
                or type(reason) is not str or not reason.strip()):
            _reject("request_invalid")
        if len(reason.encode("utf-8")) > 4096:
            _reject("request_invalid")
        operation_id = uuid.uuid4().hex
        with self._identity.authenticated_operation(self._snapshot):
            state = self._live_authority()
            proposal = {"version": 1, "operation_id": operation_id, "purpose": purpose,
                "formal_person_id": self._scope.person_id, "workspace_id": self._scope.workspace_id,
                "source_scope_id": self._scope.source_scope_id, "auth_session_id": self._scope.auth_session_id,
                "auth_generation": self._scope.auth_generation, "device_id": self._snapshot["device_id"],
                "actor_person_id": state["person_id"], "governance_revision": state["governance_revision"],
                "archive_format": framing.FORMAT, "archive_version": framing.VERSION,
                "complete_inventory_required": True, "candidate_sha256": candidate_sha256, "reason": reason}
            digest = canonical_hash(proposal, self._canonical)
            arguments = {"voter_person_id": state["person_id"], "proposal_id": "xsb:" + operation_id,
                "proposal_hash": digest, "purpose": purpose, "decision": "yes"}
            signed = self._identity.issue_receipt(password, **arguments)
            self._identity.verify_receipt(signed, **arguments)
            return _Authorization(operation_id, state["person_id"], state["governance_revision"], arguments, signed, proposal)

    def _verify_live(self, authorization):
        with self._identity.authenticated_operation(self._snapshot):
            state = self._live_authority()
            if state["person_id"] != authorization.actor or state["governance_revision"] != authorization.revision:
                _reject("authorization_denied")
            self._identity.verify_receipt(authorization.signed, **authorization.arguments)

    def _origin_baselines(self):
        if self._namespace_registry is None:
            return None
        self._namespace_registry.require_active()
        return self._namespace_registry.origin_baselines

    def _connections(self, lease):
        if not isinstance(lease, OfflineSnapshotLease):
            _reject("snapshot_binding_invalid")
        values = dict(lease.snapshots)
        if set(values) != set(framing.TABLES):
            _reject("snapshot_binding_invalid")
        paths = self._offline.snapshot_paths(lease)
        if paths is None:
            paths = {"formal": self._formal_path, "notebook": self._notebook_path}
        if set(paths) != set(values):
            _reject("snapshot_binding_invalid")
        for domain, expected in paths.items():
            connection = values[domain]
            if (not isinstance(connection, sqlite3.Connection) or not connection.in_transaction
                    or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
                _reject("snapshot_binding_invalid")
            attached = connection.execute("PRAGMA database_list").fetchall()
            if (len(attached) != 1 or attached[0][1] != "main"
                    or _plain_path(attached[0][2]) != _plain_path(expected)):
                _reject("snapshot_binding_invalid")
        return values

    def _verify_snapshot(self, lease, values, authorization):
        if self._offline.requires_live_authority:
            # The copy only records the original binding. Revocation and
            # maintenance permission still come from actual live governance.
            self._verify_live(authorization)
        if lease.recheck() is not None:
            _reject("offline_lease_invalid")
        if any(values[key] is not value for key, value in self._connections(lease).items()):
            _reject("snapshot_binding_invalid")
        with self._identity.authenticated_operation(self._snapshot):
            self._identity.authorize(self._scope, action=EXPORT_PURPOSE)
            # Compare the frozen installation binding with the real receipt.
            root, _profile = self._governance._root(values["formal"], self._snapshot)
            state = values["formal"].execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()
            credential = json.loads(root["credential_json"])
            if (root["person_id"] != authorization.actor or root["source_scope_id"] != self._scope.source_scope_id
                    or state is None or state[0] != authorization.revision
                    or credential["credential_revision"] != authorization.signed["credential_revision"]):
                _reject("authorization_denied")
            self._identity.verify_receipt(authorization.signed, **authorization.arguments)
        if lease.recheck() is not None:
            _reject("offline_lease_invalid")

    @staticmethod
    def _complete(evidence):
        if evidence.absent_groups:
            _reject("incomplete_inventory", absent_groups=evidence.absent_groups)
        components = dict(evidence.components)
        # The optional entity-format marker has no new tables; old complete
        # archives are upgraded in the private candidate, not rejected here.
        components.setdefault(framing.BUSINESS_CONTRACT_COMPONENT, framing.BUSINESS_CONTRACT_VERSION)
        table_ids = tuple((domain, table) for domain, table, _ in evidence.table_rows)
        current = tuple((domain, table) for domain, tables in framing.TABLES.items() for table in tables)
        inventories = (current,)
        if framing.RECEIPT_COMPONENT not in components:
            # Receipt-less archives must match the exact previous complete
            # inventory (or explicitly describe the absent optional table).
            previous = tuple((domain, table) for domain, tables in
                framing.PRE_BUSINESS_RECEIPT_TABLES.items() for table in tables)
            if any(table == framing.RECEIPT_TABLE and count != 0 for _, table, count in evidence.table_rows):
                _reject("incomplete_inventory")
            inventories = (current, previous)
            components[framing.RECEIPT_COMPONENT] = framing.RECEIPT_VERSION
        if table_ids not in inventories or components != framing.COMPONENT_VERSIONS:
            _reject("incomplete_inventory")

    @staticmethod
    def _no_unfinished_work(connection):
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # The original coordinator recognizes only these three queue terminals.
        if "xingshi_job_queue" in tables and connection.execute(
                "SELECT 1 FROM xingshi_job_queue WHERE state NOT IN ('succeeded','failed','cancelled') LIMIT 1").fetchone():
            _reject("unfinished_work")
        if "formal_runs" in tables and connection.execute(
                "SELECT 1 FROM formal_runs WHERE status NOT IN (" + ",".join("?" for _ in TERMINAL) + ") LIMIT 1",
                tuple(TERMINAL)).fetchone():
            _reject("unfinished_work")
        for table in ("organizer_write_leases", "reading_increment_fences"):
            if table in tables and connection.execute(
                    'SELECT 1 FROM "' + table + '" WHERE released_at_unix_ms IS NULL LIMIT 1').fetchone():
                _reject("unfinished_work")

    @contextmanager
    def export(self, *, password, reason):
        """Publish via the root inside this context; success requires clean exit."""
        publication, authorization = [False], None
        with self._errors(publication), self._exclusive():
            try:
                authorization = self._authorize(password, reason, EXPORT_PURPOSE)
                password = None
                with tempfile.TemporaryDirectory(prefix="xingshi-export-", dir=self._directory) as temporary:
                    # No native identity lock spans snapshot copying.
                    with self._offline.hold(operation_id=authorization.operation_id, expected_scope=self._scope) as lease:
                        values = self._connections(lease)
                        self._verify_snapshot(lease, values, authorization)
                        self._no_unfinished_work(values["formal"])
                        source = validate_snapshots(values, formal_person_id=self._scope.person_id,
                            source_workspace_id=self._data_scope.workspace_id, scratch_directory=Path(temporary),
                            canonical_port=self._canonical, origin_baselines=self._origin_baselines())
                        self._complete(source)
                        path = Path(temporary) / "cognition.zip"
                        written = framing.write_archive(path, values, formal_person_id=self._scope.person_id,
                            source_workspace_id=self._data_scope.workspace_id)
                        with path.open("r+b") as stream:
                            stream.flush()
                            os.fsync(stream.fileno())
                        # The same frozen rows were already checked against trusted DDL.
                        # Stream the actual ZIP and bind every descriptor to that writer.
                        before = _digest(path)
                        try:
                            packaged = framing.validate_archive(path, formal_person_id=self._scope.person_id)
                        except framing.CognitionArchiveError:
                            raise ArchiveSchemaError("framing_invalid") from None
                        if (packaged != written
                                or source.table_rows != tuple((part["domain"], part["table"], part["rows"])
                                    for part in packaged["tables"])
                                or source.components != tuple(sorted(packaged["components"].items()))
                                or source.source_workspace_id != packaged["source_workspace_id"]):
                            _reject("snapshot_changed")
                        if _digest(path) != before:
                            _reject("candidate_changed")
                        evidence = replace(source, archive_sha256=before,
                            verified_layers=source.verified_layers + ("frozen_writer_and_streamed_archive_rows",))
                        self._verify_snapshot(lease, values, authorization)
                        archive_sha256, format_version = evidence.archive_sha256, 1
                        if self._archive_sealer is not None:
                            sealed = self._archive_sealer.seal(path, Path(temporary) / "sealed.zip",
                                scope=self._data_scope, expected_snapshot=self._snapshot,
                                authorization=authorization, snapshots=values, namespace_registry=self._namespace_registry)
                            if sealed.payload_sha256 != evidence.archive_sha256:
                                _reject("snapshot_changed")
                            path, archive_sha256, format_version = sealed.path, sealed.sha256, 2
                            self._verify_snapshot(lease, values, authorization)
                        if self._migration_container is not None:
                            with self._migration_container.seal(path, snapshot=self._snapshot,
                                    authorization=authorization) as container:
                                artifact = ExportArtifact(authorization.operation_id, container.path, container.sha256,
                                    evidence, authorization.evidence(), 3)
                                publication[0] = True
                                yield artifact
                                self._verify_snapshot(lease, values, authorization)
                        else:
                            artifact = ExportArtifact(authorization.operation_id, path, archive_sha256,
                                evidence, authorization.evidence(), format_version)
                            publication[0] = True
                            yield artifact
                            self._verify_snapshot(lease, values, authorization)
                            if _digest(path) != artifact.sha256:
                                _reject("candidate_changed")
            finally:
                password = None
                if authorization is not None:
                    authorization.signed.clear()

    @contextmanager
    def restore_input(self):
        """Reserve an owner-only private path for the root's bounded SAF copy."""
        with self._errors():
            with self._identity.authenticated_operation(self._snapshot):
                self._live_authority()
            with self._input_lock:
                if self._inputs:
                    _reject("busy")
                ref = uuid.uuid4().hex
                path = self._directory / ("xingshi-input-" + ref + ".zip")
                with path.open("xb"):
                    pass
                candidate = RestoreInput(ref, path)
                self._inputs[ref] = candidate
            try:
                yield candidate
            finally:
                with self._input_lock:
                    self._inputs.pop(candidate.candidate_ref, None)
                    candidate.path.unlink(missing_ok=True)

    def stage_restore(self, candidate, *, password, reason):
        """Validate one same-person candidate; never mutate or activate target DBs."""
        authorization = None
        with self._errors(), self._exclusive(), self._input_lock:
            try:
                if (not isinstance(candidate, RestoreInput)
                        or self._inputs.get(candidate.candidate_ref) is not candidate
                        or _plain_path(candidate.path).parent != self._directory):
                    _reject("candidate_binding_invalid")
                before = _digest(candidate.path)
                authorization = self._authorize(password, reason, IMPORT_PURPOSE, candidate_sha256=before)
                password = None
                if _digest(candidate.path) != before:
                    _reject("candidate_changed")
                evidence = validate_archive_schema(candidate.path, formal_person_id=self._scope.person_id,
                    scratch_directory=self._directory, canonical_port=self._canonical)
                self._complete(evidence)
                if evidence.archive_sha256 != before:
                    _reject("candidate_changed")
                self._verify_live(authorization)
                return RestoreStagingEvidence(candidate.candidate_ref, "validated_candidate_only", False,
                    evidence.source_workspace_id, self._scope.workspace_id, before, evidence,
                    authorization.evidence(), RESTORE_BLOCKERS)
            finally:
                password = None
                if authorization is not None:
                    authorization.signed.clear()
