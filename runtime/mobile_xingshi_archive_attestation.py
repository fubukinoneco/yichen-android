"""Fixed v2 ZIP framing and the actual native .yid archive/namespace signatures.

An archive signature authenticates exported bytes, not target permissions or a
completed restore. The original v1 payload is preserved without retagging its
workspace, receipts, JSON, IDs or M01 sequences. No package public key is used.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import zipfile

from mobile_identity import MobileIdentityHost
import mobile_xingshi_archive as framing
from mobile_xingshi_backup_owner import _Authorization, _digest, _plain_path
from mobile_xingshi_origin_baselines import OriginBaselineError, archive_origin_baselines
from xingshi_contracts import AuthenticatedXingshiScope


SEALED_VERSION = 2
ATTESTATION_LIMIT = 16 * 1024
SEALED_ENTRIES = ("payload.zip", "attestation.json")


class ArchiveAttestationError(RuntimeError):
    def __init__(self, code):
        self.code = "mobile.xingshi_attestation." + code
        super().__init__(self.code)


def _reject(code):
    raise ArchiveAttestationError(code)


def _current(snapshot):
    return {name: snapshot[name] for name in
            ("generation", "auth_session_id", "formal_person_id", "workspace_database_key")}


@dataclass(frozen=True)
class SealedArchive:
    path: Path
    sha256: str
    payload_sha256: str
    attestation: dict


@dataclass(frozen=True)
class VerifiedArchiveCandidate:
    payload_path: Path
    envelope_sha256: str
    payload_sha256: str
    attestation: dict
    attestation_sha256: str


class NativeXingshiArchiveAuthority:
    """Composition-only fixed operations on a real native identity host."""

    def __init__(self, identity):
        if not isinstance(identity, MobileIdentityHost):
            _reject("native_identity_required")
        self.identity = identity

    def verify_archive(self, attestation, *, expected_snapshot=None):
        with self.identity.authenticated_operation(expected_snapshot):
            result = self.identity._call({"op": "verify_xingshi_archive", "attestation": attestation})
        if (type(result) is not dict or set(result) != {"binding", "attestation_sha256"}
                or result["binding"] != attestation.get("binding")):
            _reject("native_response_invalid")
        return result

    def prepare_namespace(self, authorization, *, expected_snapshot, source,
                          historical_scopes,
                          target_scope, target_m01_watermark, target_cognition_epoch,
                          previous_activation_generation, target_formal_sha256,
                          target_notebook_sha256, formal_sha256, notebook_sha256):
        if (type(authorization) is not _Authorization
                or authorization.arguments["purpose"] != "xingshi_backup_import"
                or type(target_scope) is not AuthenticatedXingshiScope):
            _reject("import_authorization_required")
        target_scope.validate()
        with self.identity.authenticated_operation(expected_snapshot) as current:
            self.identity.authorize(target_scope, action="mobile.xingshi_backup.authorize")
            self.identity.verify_receipt(authorization.signed, **authorization.arguments)
            result = self.identity._call({"op": "prepare_xingshi_namespace", "current": _current(current),
                "receipt": authorization.signed, "input": {
                    "operation_id": authorization.operation_id,
                    "proposal_hash": authorization.arguments["proposal_hash"], "source": source,
                    "historical_scopes": historical_scopes,
                    "target_source_scope_id": target_scope.source_scope_id,
                    "target_m01_watermark": target_m01_watermark,
                    "target_cognition_epoch": target_cognition_epoch,
                    "previous_activation_generation": previous_activation_generation,
                    "target_formal_sha256": target_formal_sha256,
                    "target_notebook_sha256": target_notebook_sha256,
                    "formal_sha256": formal_sha256, "notebook_sha256": notebook_sha256}})
        self.verify_namespace(result, expected_snapshot=expected_snapshot)
        return result

    def verify_namespace(self, certificate, *, expected_snapshot=None):
        with self.identity.authenticated_operation(expected_snapshot):
            result = self.identity._call({"op": "verify_xingshi_namespace", "certificate": certificate})
        if (type(result) is not dict or set(result) != {"binding", "certificate_sha256"}
                or result["binding"] != certificate.get("binding")):
            _reject("native_response_invalid")
        return result

    def authorize_data(self, certificate, scope, *, expected_snapshot, action):
        if type(scope) is not AuthenticatedXingshiScope:
            _reject("data_scope_invalid")
        scope.validate()
        with self.identity.authenticated_operation(expected_snapshot) as current:
            if (scope.person_id != current["formal_person_id"]
                    or scope.auth_session_id != current["auth_session_id"]
                    or scope.auth_generation != current["generation"]):
                _reject("data_scope_invalid")
            result = self.identity._call({"op": "authorize_xingshi_namespace", "current": _current(current),
                "certificate": certificate, "data_workspace_id": scope.workspace_id,
                "data_source_scope_id": scope.source_scope_id, "action": action})
        if (type(result) is not dict or set(result) != {"data_workspace_id", "data_source_scope_id",
                "activation_generation", "certificate_sha256", "auth_session_id", "generation"}
                or result["data_workspace_id"] != scope.workspace_id
                or result["data_source_scope_id"] != scope.source_scope_id
                or result["auth_session_id"] != scope.auth_session_id
                or result["generation"] != scope.auth_generation):
            _reject("native_response_invalid")
        return result


class NativeXingshiArchiveSealer:
    """Called by the export owner while its actual offline lease is held."""

    def __init__(self, identity):
        self.authority = NativeXingshiArchiveAuthority(identity)

    def seal(self, payload_path, destination, *, scope, expected_snapshot, authorization, snapshots,
             namespace_registry=None):
        if (type(scope) is not AuthenticatedXingshiScope or type(authorization) is not _Authorization
                or authorization.arguments["purpose"] != "xingshi_backup_export"
                or set(snapshots) != set(framing.TABLES)):
            _reject("export_binding_invalid")
        for connection in snapshots.values():
            if (not isinstance(connection, sqlite3.Connection) or not connection.in_transaction
                    or connection.execute("PRAGMA query_only").fetchone()[0] != 1):
                _reject("readonly_snapshot_required")
        source = snapshots["formal"]
        row = source.execute("SELECT person_id,source_scope_id FROM formal_memory_source_bindings WHERE workspace_id=?",
                             (scope.workspace_id,)).fetchone()
        if row is None or tuple(row) != (scope.person_id, scope.source_scope_id):
            _reject("export_binding_invalid")
        watermark = source.execute("SELECT highest_contiguous_origin_m01_seq FROM formal_memory_m01_watermarks WHERE workspace_id=?",
                                   (scope.workspace_id,)).fetchone()
        epoch = source.execute("SELECT current_set_epoch FROM cognition_workspace_epochs WHERE workspace_id=?",
                               (scope.workspace_id,)).fetchone()
        if watermark is None:
            _reject("complete_snapshot_required")
        payload = _plain_path(payload_path)
        before = _digest(payload)
        manifest = framing.validate_archive(payload, formal_person_id=scope.person_id)
        if manifest["source_workspace_id"] != scope.workspace_id:
            _reject("export_binding_invalid")
        manifest_sha256 = hashlib.sha256(framing._json(manifest)).hexdigest()
        identity = self.authority.identity
        with identity.authenticated_operation(expected_snapshot) as current:
            if namespace_registry is None:
                identity.authorize(scope, action="mobile.xingshi_backup.authorize")
            else:
                from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry
                if (type(namespace_registry) is not MobileXingshiNamespaceRegistry
                        or namespace_registry.identity is not identity or namespace_registry.write_scope != scope):
                    _reject("export_binding_invalid")
                namespace_registry.require_active()
                identity.authorize(namespace_registry.target_scope, action="mobile.xingshi_backup.authorize")
            identity.verify_receipt(authorization.signed, **authorization.arguments)
            request = {"op": "sign_xingshi_archive", "current": _current(current),
                "receipt": authorization.signed, "input": {"operation_id": authorization.operation_id,
                    "proposal_hash": authorization.arguments["proposal_hash"], "source_scope_id": scope.source_scope_id,
                    "payload_sha256": before, "manifest_sha256": manifest_sha256,
                    "source_m01_watermark": watermark[0], "source_cognition_epoch": 0 if epoch is None else epoch[0]}}
            if namespace_registry is not None:
                request["namespace_certificate"] = namespace_registry.certificate
            attestation = identity._call(request)
        self.authority.verify_archive(attestation, expected_snapshot=expected_snapshot)
        source_scopes = dict(source.execute(
            "SELECT workspace_id,source_scope_id FROM formal_memory_source_bindings"))
        try:
            baselines = archive_origin_baselines(attestation["binding"], source_scopes)
        except OriginBaselineError:
            _reject("native_origin_baseline_mapping_invalid")
        expected_baselines = ({workspace: 0 for workspace in source_scopes} if namespace_registry is None
            else namespace_registry.origin_baselines)
        if baselines != expected_baselines:
            _reject("native_origin_baseline_mapping_invalid")
        encoded = framing._json({"format": "yichen.xingshi.sealed", "version": SEALED_VERSION,
                                "attestation": attestation})
        if len(encoded) > ATTESTATION_LIMIT:
            _reject("attestation_too_large")
        destination = Path(destination)
        if destination.parent != payload.parent or destination == payload:
            _reject("private_destination_invalid")
        created = False
        try:
            with destination.open("xb") as output:
                created = True
                with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
                    archive.write(payload, "payload.zip")
                    archive.writestr("attestation.json", encoded)
                output.flush()
                os.fsync(output.fileno())
            if _digest(payload) != before:
                _reject("payload_changed")
            return SealedArchive(destination, _digest(destination), before, attestation)
        except BaseException:
            if created:
                destination.unlink(missing_ok=True)
            raise


@contextmanager
def verified_candidate(source, *, authority, private_directory, expected_snapshot):
    """Extract just the fixed payload privately; v1 has no cross-phone authority."""
    if type(authority) is not NativeXingshiArchiveAuthority:
        _reject("native_identity_required")
    root = _plain_path(private_directory, directory=True)
    source = _plain_path(source)
    if not source.is_relative_to(root):
        _reject("private_candidate_required")
    before = _digest(source)
    try:
        with tempfile.TemporaryDirectory(prefix="xingshi-sealed-", dir=root) as temporary:
            path = Path(temporary) / "payload.zip"
            with zipfile.ZipFile(source) as archive:
                infos = archive.infolist()
                if len(infos) != 2 or {item.filename for item in infos} != set(SEALED_ENTRIES):
                    _reject("sealed_inventory_invalid")
                if any(item.flag_bits & 1 or item.compress_type != zipfile.ZIP_STORED for item in infos):
                    _reject("sealed_inventory_invalid")
                info = archive.getinfo("attestation.json")
                if info.file_size > ATTESTATION_LIMIT:
                    _reject("attestation_too_large")
                with archive.open(info) as stream:
                    encoded = stream.read(ATTESTATION_LIMIT + 1)
                if len(encoded) > ATTESTATION_LIMIT:
                    _reject("attestation_too_large")
                metadata = framing._parse(encoded)
                if (type(metadata) is not dict or set(metadata) != {"format", "version", "attestation"}
                        or metadata["format"] != "yichen.xingshi.sealed"
                        or type(metadata["version"]) is not int or metadata["version"] != SEALED_VERSION):
                    _reject("sealed_format_invalid")
                result = authority.verify_archive(metadata["attestation"], expected_snapshot=expected_snapshot)
                binding = result["binding"]
                payload = archive.getinfo("payload.zip")
                if not 0 < payload.file_size <= framing.ARCHIVE_LIMIT:
                    _reject("payload_too_large")
                digest, count = hashlib.sha256(), 0
                with archive.open(payload) as stream, path.open("xb") as output:
                    while chunk := stream.read(1024 * 1024):
                        count += len(chunk)
                        if count > payload.file_size or count > framing.ARCHIVE_LIMIT:
                            _reject("payload_too_large")
                        output.write(chunk)
                        digest.update(chunk)
                if count != payload.file_size or digest.hexdigest() != binding["payload_sha256"]:
                    _reject("payload_signature_binding_invalid")
            manifest = framing.validate_archive(path, formal_person_id=expected_snapshot["formal_person_id"])
            if (manifest["source_workspace_id"] != binding["source_workspace_id"]
                    or hashlib.sha256(framing._json(manifest)).hexdigest() != binding["manifest_sha256"]):
                _reject("manifest_signature_binding_invalid")
            if _digest(source) != before:
                _reject("candidate_changed")
            candidate = VerifiedArchiveCandidate(path, before, binding["payload_sha256"],
                                                  metadata["attestation"], result["attestation_sha256"])
            yield candidate
            authority.verify_archive(candidate.attestation, expected_snapshot=expected_snapshot)
            if _digest(path) != candidate.payload_sha256 or _digest(source) != before:
                _reject("candidate_changed")
    except (zipfile.BadZipFile, NotImplementedError, OSError, RuntimeError) as error:
        if isinstance(error, ArchiveAttestationError):
            raise
        raise ArchiveAttestationError("sealed_candidate_invalid") from None
