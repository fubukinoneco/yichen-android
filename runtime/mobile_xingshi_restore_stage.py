"""Same-.yid whole-cognition candidate construction; no package SQL or data merge.

The source's fixed-inventory tables replace target cognition in PRIVATE candidates.
Target installation authority, credentials, channels and keys are never imported.
Only an explicit prepared transaction may publish, while its real physical
restore fence remains held. Plain validation creates no durable commit intent.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import zipfile

import mobile_xingshi_archive as framing
from mobile_xingshi_archive_attestation import NativeXingshiArchiveAuthority, verified_candidate
from mobile_xingshi_archive_schema import validate_archive_schema, validate_snapshots
from mobile_xingshi_backup_owner import (
    IMPORT_PURPOSE, MobileXingshiBackupOwner, RestoreInput, _digest, _plain_path,
)
from mobile_xingshi_restore_commit import (
    AndroidXingshiRestorePort, OfflineRestoreLease, PairedCognitionCommitJournal,
    database_digest, _reject, _sync_directory,
)
from xingshi_contracts import checked_int


# User-approved candidate-only isolation. The original two target files retain
# this complete local history; source planner state is not part of the ZIP.
LOCAL_EXECUTION_PROJECTIONS = (
    "mobile_organizer_period_progress", "mobile_organizer_receipts",
    "mobile_organizer_plan_run_bindings", "mobile_organizer_plans",
    "mobile_formal_automatic_invocations",
    "mobile_formal_manual_invocations",
    "mobile_formal_manual_current_requests",
    "mobile_cold_start_abandoned_formal",
    "mobile_cold_start_finalized_postprocessing",
)
DERIVED_COGNITION_INDEXES = ("cognition_fast_map", "relationship_account_bindings", "relationship_person_edges")


def _rebuild_indexes(connection):
    for table in DERIVED_COGNITION_INDEXES:
        connection.execute('DELETE FROM "' + table + '"')
    for row in connection.execute("SELECT workspace_id,cognition_id,revision,record_json FROM cognition_records"):
        value = json.loads(row["record_json"])
        projection = {key: value[key] for key in ("cognition_id", "short_summary", "tags", "domain", "action_hint")}
        projection.update(workspace_id=row["workspace_id"], cognition_revision=row["revision"],
                          updated_at_unix_ms=value["updated_at_unix_ms"])
        connection.execute("INSERT INTO cognition_fast_map VALUES (?,?,?,?)",
                           (row["workspace_id"], row["cognition_id"], row["revision"], framing._json(projection).decode()))
    people = {(row["workspace_id"], row["record_id"]): json.loads(row["record_json"])
              for row in connection.execute("SELECT workspace_id,record_id,record_json FROM relationship_records")}
    by_person = {(workspace, person["person_id"]): record for (workspace, record), person in people.items()}
    for (workspace, record), person in people.items():
        for key, value in person["channel_identity_index"].items():
            connection.execute("INSERT INTO relationship_account_bindings VALUES (?,?,?,?,?,?,?)",
                (workspace, key, value, record, person["person_id"], person["created_at_unix_ms"], person["updated_at_unix_ms"]))
        for relation in person["person_relationships"]:
            target = by_person.get((workspace, relation["target_person_id"]))
            if target is None:
                _reject("relationship_projection_dependency_missing")
            # This is an index of the preserved current profile, not invented
            # edge history. Its version is explicitly the owning profile's.
            projection = {"workspace_id": workspace, "source_record_id": record, "target_record_id": target,
                "relation_labels": relation["relation_labels"], "source_refs": relation.get("source_refs", []),
                "revision": person["revision"], "created_at_unix_ms": person["created_at_unix_ms"],
                "updated_at_unix_ms": person["updated_at_unix_ms"], "projection_basis": "restored_current_profile"}
            connection.execute("INSERT INTO relationship_person_edges VALUES (?,?,?,?)",
                (workspace, record, target, framing._json(projection).decode()))


@dataclass(frozen=True)
class ValidatedRestoreCandidate:
    state: str
    candidate_ref: str
    envelope_sha256: str
    source_workspace_id: str
    target_workspace_id: str
    schema: object
    ready_to_replace: bool = False
    source_device_id: str | None = None
    exported_at_unix_ms: int | None = None


def write_workspace_id(target, generation):
    checked_int(generation, minimum=1)
    digest = hashlib.sha256(b"yichen.xingshi.write-namespace.v1\0" + target.encode("utf-8")
                            + b"\0" + generation.to_bytes(8, "big")).hexdigest()
    return "xcn-" + digest


def _rows(archive, descriptor):
    with archive.open(descriptor["domain"] + "/" + descriptor["table"] + ".jsonl") as source:
        while raw := source.readline(framing.ROW_LIMIT + 1):
            if len(raw) > framing.ROW_LIMIT or not raw.endswith(b"\n"):
                _reject("candidate_row_invalid")
            yield [framing.decode_cell(value) for value in framing._parse(raw)]


def _source_header(candidate):
    manifest = framing.validate_archive(candidate.payload_path,
        formal_person_id=candidate.attestation["binding"]["formal_person_id"])
    descriptor = {item["table"]: item for item in manifest["tables"]}
    binding = candidate.attestation["binding"]
    def value(table, field):
        with zipfile.ZipFile(candidate.payload_path) as archive:
            rows = [dict(zip(descriptor[table]["columns"], row)) for row in _rows(archive, descriptor[table])]
        found = [row for row in rows if row.get("workspace_id") == binding["source_workspace_id"]]
        if table == "cognition_workspace_epochs" and not found:
            return 0  # Original FormalBusinessQueries._cognition_epoch contract.
        if len(found) != 1:
            _reject("source_header_invalid")
        return found[0][field]
    if (value("formal_memory_source_bindings", "person_id") != binding["formal_person_id"]
            or value("formal_memory_source_bindings", "source_scope_id") != binding["source_scope_id"]
            or value("formal_memory_m01_watermarks", "highest_contiguous_origin_m01_seq") != binding["source_m01_watermark"]
            or value("cognition_workspace_epochs", "current_set_epoch") != binding["source_cognition_epoch"]):
        _reject("source_signature_header_mismatch")
    with zipfile.ZipFile(candidate.payload_path) as archive:
        versions = list(_rows(archive, descriptor["schema_meta"]))
        if versions != [["schema_version", "4"]]:
            _reject("legacy_notebook_restore_unverified")
        # Signing proves provenance, not that unfinished source control is
        # transferable. This is the production exporter's same invariant.
        from xingshi_business_contracts import TERMINAL
        for table, field, terminals in (("xingshi_job_queue", "state", {"succeeded", "failed", "cancelled"}),
                ("formal_runs", "status", TERMINAL)):
            columns = descriptor[table]["columns"]
            index = columns.index(field)
            if any(row[index] not in terminals for row in _rows(archive, descriptor[table])):
                _reject("source_unfinished_control")
    return manifest


def _clear_and_copy(snapshots, candidates, manifest, source_path, *, namespace_registry=None):
    connections = {}
    try:
        for domain, source in snapshots.items():
            path = candidates[domain]
            with path.open("xb"):
                pass
            target = sqlite3.connect(path, isolation_level=None)
            target.row_factory = sqlite3.Row
            connections[domain] = target
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
            target.execute("PRAGMA foreign_keys=OFF")
            # A package cannot supply triggers. Unknown existing triggers must
            # not make cognition inserts rewrite installation authority.
            if namespace_registry is None:
                if target.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' LIMIT 1").fetchone():
                    _reject("target_trigger_unverified")
            else:
                from mobile_xingshi_namespace import verify_history_quarantine, quarantine_statements
                namespace_registry.require_active()
                verify_history_quarantine(target, domain)
                # Only the certified target's known isolation controls are
                # removed in this private copy, then rebuilt for the new pair.
                for statement in quarantine_statements(domain)[1:]:
                    name = statement.split('"')[1]
                    target.execute('DROP TRIGGER "' + name + '"')
                target.execute("DROP TABLE mobile_xingshi_restored_ids")
            target.execute("BEGIN IMMEDIATE")
            for table in framing.TABLES[domain]:
                target.execute('DELETE FROM "' + table + '"')
            if domain == "formal":
                present = {row[0] for row in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in LOCAL_EXECUTION_PROJECTIONS:
                    if table in present:
                        target.execute('DELETE FROM "' + table + '"')
        with zipfile.ZipFile(source_path) as archive:
            for descriptor in manifest["tables"]:
                domain, table, columns = (descriptor[key] for key in ("domain", "table", "columns"))
                if (domain == "formal" and table == framing.RECEIPT_TABLE and not columns
                        and framing.RECEIPT_COMPONENT not in manifest["components"]):
                    continue
                current = [row[1] for row in connections[domain].execute('PRAGMA table_info("' + table + '")')]
                if not columns or columns != current:
                    _reject("candidate_target_layout_mismatch")
                sql = ('INSERT INTO "' + table + '" (' + ','.join('"' + column + '"' for column in columns)
                       + ') VALUES (' + ','.join('?' for _ in columns) + ')')
                connections[domain].executemany(sql, _rows(archive, descriptor))
        for target in connections.values():
            if target is connections.get("formal"):
                _rebuild_indexes(target)
            if target.execute("PRAGMA foreign_key_check").fetchone():
                _reject("candidate_foreign_key_dependency")
            target.execute("COMMIT")
            target.execute("PRAGMA query_only=ON")
            target.execute("BEGIN")
        yield connections
    finally:
        for connection in connections.values():
            connection.close()


def _seed_new_target(connection, *, scope, workspace, m01_baseline, epoch, timezone_name, ordinals, now):
    # Private reconstruction of the original initialize_workspace rows. This
    # does not pretend the not-yet-installed namespace is a runtime auth scope.
    connection.execute("PRAGMA query_only=OFF")
    connection.execute("BEGIN IMMEDIATE")
    try:
        # Upgrade only after the original copy/count proof, before publication.
        from mobile_business_contract_migration import migrate_business_contract_rows
        imported_workspaces = [row[0] for row in connection.execute("SELECT workspace_id FROM formal_settings")]
        migrate_business_contract_rows(connection, workspace_ids=imported_workspaces, force=True, now_unix_ms=now)
        connection.execute("INSERT INTO formal_memory_source_bindings VALUES (?,?,?,?)",
                           (workspace, scope.person_id, scope.source_scope_id, now))
        connection.execute("INSERT INTO formal_settings VALUES (?,0,?,'xingshi.default.formal.v2.long_task',?,?,?)",
                           (workspace, timezone_name, now, now, now))
        connection.execute("INSERT INTO formal_memory_m01_watermarks VALUES (?,?,?)", (workspace, m01_baseline, now))
        connection.execute("INSERT INTO formal_memory_organizer_commit_heads VALUES (?,0,?)", (workspace, now))
        connection.execute("INSERT INTO cognition_workspace_epochs VALUES (?,?,?)", (workspace, epoch, now))
        for day, ordinal in sorted(ordinals.items()):
            connection.execute("INSERT INTO formal_memory_local_date_ordinals VALUES (?,?,?,?)", (workspace, day, ordinal, now))
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise


class PreparedCognitionRestore:
    """A live owner capability, not a DTO supplied by JSON or a model."""

    def __init__(self, stager, journal, lease, authorization, certificate):
        self._stager, self._journal, self._lease = stager, journal, lease
        self._authorization, self.certificate = authorization, certificate
        self.state, self._active = "prepared", True

    def commit(self, *, registry):
        if (not self._active or self._stager._prepared is not self or self.state != "prepared"
                or registry is not self._registry):
            _reject("prepared_capability_expired")
        self._stager._verify_target(self._lease, self._authorization)
        result = self._journal.reconcile(expected_snapshot=self._stager.owner._snapshot,
                                        lease=self._lease, registry=registry)
        self.state = result.state
        return result


class MobileXingshiRestoreStager:
    def __init__(self, owner, *, restore_port=None):
        if type(owner) is not MobileXingshiBackupOwner:
            _reject("stager_binding_invalid")
        self.owner, self.port = owner, None
        self.authority = NativeXingshiArchiveAuthority(owner._identity)
        self._prepared = None
        if restore_port is not None:
            self.bind_restore_port(restore_port)

    def bind_restore_port(self, restore_port):
        owner = self.owner
        if (type(restore_port) is not AndroidXingshiRestorePort or self._prepared is not None
                or restore_port._identity is not owner._identity
                or restore_port._formal.governance is not owner._governance
                or restore_port._formal_path != owner._formal_path
                or restore_port._notebook_path != owner._notebook_path
                or restore_port._scope != owner._scope):
            _reject("stager_binding_invalid")
        self.port = restore_port

    def _input(self, candidate):
        if (type(candidate) is not RestoreInput or self.owner._inputs.get(candidate.candidate_ref) is not candidate
                or _plain_path(candidate.path).parent != self.owner._directory):
            _reject("candidate_binding_invalid")
        return _digest(candidate.path)

    def validate(self, candidate, *, password, reason):
        owner, authorization = self.owner, None
        with owner._errors(), owner._exclusive(), owner._input_lock:
            try:
                before = self._input(candidate)
                authorization = owner._authorize(password, reason, IMPORT_PURPOSE, candidate_sha256=before)
                password = None
                with verified_candidate(candidate.path, authority=self.authority,
                        private_directory=owner._directory, expected_snapshot=owner._snapshot) as verified:
                    evidence = validate_archive_schema(verified.payload_path,
                        formal_person_id=owner._scope.person_id, scratch_directory=owner._directory,
                        canonical_port=owner._canonical, archive_binding=verified.attestation["binding"])
                    owner._complete(evidence)
                    _source_header(verified)
                    if verified.envelope_sha256 != before:
                        _reject("candidate_changed")
                    owner._verify_live(authorization)
                    return ValidatedRestoreCandidate("validated", candidate.candidate_ref, before,
                        evidence.source_workspace_id, owner._scope.workspace_id, evidence,
                        source_device_id=verified.attestation["binding"]["source_device_id"],
                        exported_at_unix_ms=verified.attestation["binding"]["exported_at_unix_ms"])
            finally:
                password = None
                if authorization is not None:
                    authorization.signed.clear()

    def _verify_target(self, lease, authorization):
        owner = self.owner
        if not isinstance(lease, OfflineRestoreLease) or lease.recheck() is not None:
            _reject("physical_lease_invalid")
        values = lease.snapshots
        with owner._identity.authenticated_operation(owner._snapshot):
            owner._identity.authorize(owner._scope, action=IMPORT_PURPOSE)
            root, _ = owner._governance._root(values["formal"], owner._snapshot)
            state = values["formal"].execute("SELECT revision FROM mobile_governance_state WHERE singleton=1").fetchone()
            if (root["person_id"] != authorization.actor or state is None or state[0] != authorization.revision
                    or root["source_scope_id"] != owner._scope.source_scope_id):
                _reject("target_authority_changed")
            owner._identity.verify_receipt(authorization.signed, **authorization.arguments)
        lease.recheck()

    @contextmanager
    def prepare_replace(self, candidate, *, password, reason, registry):
        from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry
        owner, authorization, prepared = self.owner, None, None
        self.bind_restore_port(self.port)
        if (type(registry) is not MobileXingshiNamespaceRegistry
                or registry.identity is not owner._identity
                or registry.target_scope != owner._scope
                or registry.targets != {"formal": owner._formal_path, "notebook": owner._notebook_path}):
            _reject("registry_binding_invalid")
        previous_activation_generation = registry.current_generation(expected_snapshot=owner._snapshot)
        with owner._errors(), owner._exclusive(), owner._input_lock:
            try:
                before = self._input(candidate)
                authorization = owner._authorize(password, reason, IMPORT_PURPOSE, candidate_sha256=before)
                password = None
                with verified_candidate(candidate.path, authority=self.authority,
                        private_directory=owner._directory, expected_snapshot=owner._snapshot) as verified:
                    source = validate_archive_schema(verified.payload_path, formal_person_id=owner._scope.person_id,
                        scratch_directory=owner._directory, canonical_port=owner._canonical,
                        archive_binding=verified.attestation["binding"])
                    owner._complete(source)
                    manifest = _source_header(verified)
                    owner._verify_live(authorization)
                    with self.port.hold_restore(operation_id=authorization.operation_id, expected_scope=owner._scope) as lease:
                        self._verify_target(lease, authorization)
                        values = lease.snapshots
                        target = validate_snapshots(values, formal_person_id=owner._scope.person_id,
                            source_workspace_id=owner._data_scope.workspace_id, scratch_directory=owner._directory,
                            canonical_port=owner._canonical, origin_baselines=owner._origin_baselines())
                        owner._complete(target)
                        owner._no_unfinished_work(values["formal"])
                        paths = dict(lease.target_paths)
                        old_sha = {domain: database_digest(path) for domain, path in paths.items()}
                        row = values["formal"].execute("SELECT highest_contiguous_origin_m01_seq FROM formal_memory_m01_watermarks WHERE workspace_id=?",
                                                      (owner._data_scope.workspace_id,)).fetchone()
                        target_m01 = row[0]
                        row = values["formal"].execute("SELECT current_set_epoch FROM cognition_workspace_epochs WHERE workspace_id=?",
                                                      (owner._data_scope.workspace_id,)).fetchone()
                        target_epoch = 0 if row is None else row[0]
                        timezone_name = values["formal"].execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                                                                (owner._data_scope.workspace_id,)).fetchone()[0]
                        ordinals = dict(values["formal"].execute("SELECT workspace_local_date,MAX(last_allocated_ordinal) FROM formal_memory_local_date_ordinals GROUP BY workspace_local_date"))
                        directory = registry.directory / authorization.operation_id
                        directory.mkdir()
                        directory = _plain_path(directory, directory=True)
                        candidates = {domain: directory / (domain + ".candidate.sqlite3") for domain in paths}
                        try:
                            with contextmanager(_clear_and_copy)(values, candidates, manifest, verified.payload_path,
                                    namespace_registry=owner._namespace_registry) as copies:
                                evidence = validate_snapshots(copies, formal_person_id=owner._scope.person_id,
                                    source_workspace_id=source.source_workspace_id, scratch_directory=owner._directory,
                                    canonical_port=owner._canonical, archive_binding=verified.attestation["binding"])
                                expected_counts = {(domain, table): count for domain, table, count in source.table_rows}
                                # Historical manifests did not carry receipt rows.
                                expected_counts.setdefault(("formal", framing.RECEIPT_TABLE), 0)
                                if {(domain, table): count for domain, table, count in evidence.table_rows} != expected_counts:
                                    _reject("private_copy_changed")
                                for connection in copies.values():
                                    connection.execute("ROLLBACK")
                                    connection.execute("PRAGMA query_only=OFF")
                                for day, ordinal in copies["formal"].execute("SELECT workspace_local_date,last_allocated_ordinal FROM formal_memory_local_date_ordinals"):
                                    ordinals[day] = max(ordinals.get(day, 0), ordinal)
                                write_workspace = write_workspace_id(owner._scope.workspace_id, previous_activation_generation + 1)
                                source_epoch = copies["formal"].execute("SELECT COALESCE(MAX(current_set_epoch),0) FROM cognition_workspace_epochs").fetchone()[0]
                                epoch = max(target_epoch, source_epoch) + 1
                                _seed_new_target(copies["formal"], scope=owner._scope, workspace=write_workspace,
                                    m01_baseline=target_m01, epoch=epoch, timezone_name=timezone_name, ordinals=ordinals,
                                    now=self.port._formal.now())
                                historical_scopes = [dict(row) for row in copies["formal"].execute(
                                    "SELECT s.workspace_id,s.source_scope_id,COALESCE(e.current_set_epoch,0) AS cognition_epoch "
                                    "FROM formal_memory_source_bindings s LEFT JOIN cognition_workspace_epochs e "
                                    "ON e.workspace_id=s.workspace_id WHERE s.workspace_id<>? ORDER BY s.workspace_id", (write_workspace,))]
                                if not 1 <= len(historical_scopes) <= 64:
                                    _reject("historical_namespace_count_invalid")
                                from mobile_xingshi_namespace import install_history_quarantine
                                for domain, connection in copies.items():
                                    install_history_quarantine(connection, domain)
                            for path in candidates.values():
                                with path.open("r+b") as output:
                                    output.flush()
                                    os.fsync(output.fileno())
                            _sync_directory(directory)
                            self._verify_target(lease, authorization)
                            digests = {domain: database_digest(path) for domain, path in candidates.items()}
                            certificate = self.authority.prepare_namespace(authorization,
                                expected_snapshot=owner._snapshot, source=verified.attestation, target_scope=owner._scope,
                                historical_scopes=historical_scopes,
                                target_m01_watermark=target_m01, target_cognition_epoch=target_epoch,
                                previous_activation_generation=previous_activation_generation,
                                target_formal_sha256=old_sha["formal"], target_notebook_sha256=old_sha["notebook"],
                                formal_sha256=digests["formal"], notebook_sha256=digests["notebook"])
                            if certificate["binding"]["write_workspace_id"] != write_workspace or certificate["binding"]["cognition_epoch"] != epoch:
                                _reject("native_namespace_binding_mismatch")
                            journal = PairedCognitionCommitJournal(directory=directory, target_paths=paths, authority=self.authority)
                            journal.prepare(operation_id=authorization.operation_id, certificate=certificate,
                                            candidates=candidates, expected_snapshot=owner._snapshot)
                            prepared = PreparedCognitionRestore(self, journal, lease, authorization, certificate)
                            prepared._registry = registry
                            self._prepared = prepared
                            yield prepared
                            if prepared.state != "reconciled":
                                _reject("restore_not_reconciled")
                        finally:
                            if prepared is not None and prepared.state == "prepared":
                                # Abandoning before the first rename is not deferred consent.
                                # A changed or partially published pair keeps its durable intent.
                                journal.abort_unpublished(expected_snapshot=owner._snapshot)
                            # Do not remove an intent or any preimage after publication.
                            if not any(os.path.lexists(directory / name)
                                       for name in ("restore-intent.json", "restore-intent.next")):
                                for path in candidates.values():
                                    path.unlink(missing_ok=True)
                                # The removal is optional and must not hide the
                                # original outcome or remove unknown residue.
                                try:
                                    directory.rmdir()
                                except OSError:
                                    pass
            finally:
                password = None
                self._prepared = None
                if prepared is not None:
                    prepared._active = False
                if authorization is not None:
                    authorization.signed.clear()
