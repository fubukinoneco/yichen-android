"""Native-attested cognition namespaces, original stores, and inert old execution IDs.

This is DATA routing, never governance routing. The current installation root
still authorizes every operation. Historical job/run IDs are protected in SQL,
including callers of the unmodified original repositories. New tasks use the
original queue, leases, typed states and commit rules; no jobs-prefix grant exists.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading
from urllib.parse import quote

import mobile_xingshi_archive as framing
from mobile_identity import MobileIdentityHost
from mobile_xingshi_archive_attestation import NativeXingshiArchiveAuthority
from mobile_xingshi_backup_owner import _plain_path
from mobile_xingshi_origin_baselines import namespace_origin_baselines, verified_m01_heads
from mobile_xingshi_restore_commit import (
    HANDOFF_RECEIPT, PairedCognitionCommitJournal, RestoreRegistryPort, _read_handoff_receipt, _read_journal,
    _reject, _replace_journal, _sync_directory, _target_path, _write_once, database_digest,
)
from xingshi_business_memory import MaintainedXingshiMemoryStore
from xingshi_contracts import AuthenticatedXingshiScope, XingshiAccessDenied, XingshiIntegrityError
from xingshi_sqlite import XingshiMemoryStore


_JOB_ACTIONS = frozenset("xingshi.jobs." + value for value in (
    "enqueue", "get", "list", "claim", "renew_lease", "heartbeat_lease", "assert_owned_lease",
    "assert_owned_step_lease", "assert_fence", "request_pause", "resume", "request_cancel",
    "safe_point", "complete_step", "fail_step", "retry_failed_xingshi_formal",
    "recover_startup", "cancel_cold_start", "complete_finalized_cold_start", "recover_expired",
))
_BUSINESS_ACTIONS = frozenset("xingshi.formal." + value for value in (
    "read", "read_cognition", "audit_cognition", "task_bound_cognition", "freeze_task_inputs",
    "reflection_evidence", "claim", "cancel_run", "start_step", "finish_step", "bind_execution",
    "read_model_step", "read_execution", "freeze_source", "prepare", "bind_source", "record_barrier",
    "validate_proposal", "commit_staged", "finalize", "cold_start_read", "cold_start_install",
    "cold_start_record", "cold_start_finalize", "cold_start_verify",
    "manual_install", "manual_read", "manual_checkpoint", "manual_enqueue", "manual_recover",
    "organizer_read", "organizer_write", "read_business", "mutate_business",
    "automatic_failure_checkpoint", "automatic_terminal_failure",
    "reflection_evidence_budget", "human_browser.bind", "human_browser.read",
    "notice_attention", "notice_enqueue", "notice_read", "notice_attempt_unconfirmed", "notice_attempt",
    "notice_delivery_failed", "notice_delivery_accepted",
))
_MEMORY_ACTIONS = frozenset({"formal_memory.read", "formal_memory.query", "formal_memory.recovery_readback",
    "formal_memory.organizer_source", "formal_memory.maintenance_target", "memory_privileged_maintain"})

_META_DDL = """CREATE TABLE mobile_xingshi_restored_ids (
    kind TEXT NOT NULL, record_id TEXT NOT NULL, PRIMARY KEY(kind,record_id))"""
_KEYS = {
    "formal": {"xingshi_job_queue": ("job", "job_id"), "formal_runs": ("run", "run_id"),
        **{table: ("run", "run_id") for table in ("formal_steps", "formal_barriers", "formal_source_bindings",
            "formal_run_input_manifests", "formal_run_input_manifest_members", "formal_run_input_consumptions",
            "formal_run_source_activations", "formal_staged_commit_payloads", "commit_receipts", "run_receipts")},
        "xingshi_formal_executions": ("run", "formal_run_id"), "xingshi_formal_candidates": ("run", "formal_run_id")},
    "notebook": {"thread_ledger_containers": ("thread", "logical_work_thread_id"),
        "thread_ledger_tasks": ("thread", "logical_work_thread_id"),
        "thread_ledger_tombstones": ("thread", "logical_work_thread_id"),
        "active_note_reflection_executions": ("reflection", "execution_id"),
        "active_note_reflection_reviews": ("review", "review_id"),
        "active_note_reflection_governance": ("review", "review_id")},
}


def quarantine_statements(domain):
    statements = [_META_DDL]
    for table, (kind, column) in _KEYS[domain].items():
        for operation in ("INSERT", "UPDATE", "DELETE"):
            refs = ("OLD", "NEW") if operation == "UPDATE" else (("NEW",) if operation == "INSERT" else ("OLD",))
            condition = " OR ".join("EXISTS(SELECT 1 FROM mobile_xingshi_restored_ids WHERE kind='" + kind
                + "' AND record_id=" + ref + '."' + column + '")' for ref in refs)
            statements.append('CREATE TRIGGER "mobile_xsb_' + table + '_' + operation.lower() + '" BEFORE '
                + operation + ' ON "' + table + '" WHEN ' + condition
                + " BEGIN SELECT RAISE(ABORT,'mobile.xingshi_restore.historical_execution_inert'); END")
    for operation in ("INSERT", "UPDATE", "DELETE"):
        statements.append('CREATE TRIGGER "mobile_xsb_ids_' + operation.lower() + '" BEFORE ' + operation
            + " ON mobile_xingshi_restored_ids BEGIN SELECT RAISE(ABORT,'mobile.xingshi_restore.quarantine_immutable'); END")
    return tuple(statements)


def install_history_quarantine(connection, domain):
    if domain not in _KEYS:
        _reject("quarantine_domain_invalid")
    statements = quarantine_statements(domain)
    connection.execute(statements[0])
    sources = (("job", "xingshi_job_queue", "job_id"), ("run", "formal_runs", "run_id")) if domain == "formal" else (
        ("thread", "thread_ledger_containers", "logical_work_thread_id"),
        ("reflection", "active_note_reflection_executions", "execution_id"),
        ("review", "active_note_reflection_reviews", "review_id"))
    for kind, table, column in sources:
        connection.execute("INSERT OR IGNORE INTO mobile_xingshi_restored_ids SELECT ?,\"" + column
                           + '\" FROM "' + table + '"', (kind,))
    for statement in statements[1:]:
        connection.execute(statement)


def verify_history_quarantine(connection, domain):
    expected = {statement.split('"')[1]: statement for statement in quarantine_statements(domain)[1:]}
    actual = {row[0]: row[1] for row in connection.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'")
              if row[0].startswith("mobile_xsb_")}
    if actual != expected:
        _reject("quarantine_definition_changed")
    info = [tuple(row[1:6]) for row in connection.execute("PRAGMA table_info(mobile_xingshi_restored_ids)")]
    if info != [("kind", "TEXT", 1, None, 1), ("record_id", "TEXT", 1, None, 2)]:
        _reject("quarantine_definition_changed")


@contextmanager
def _readonly(path):
    path = _plain_path(path)
    connection = sqlite3.connect("file:" + quote(str(path), safe="/:") + "?mode=ro", uri=True, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def _operation_directories(directory):
    directories = []
    for path in directory.iterdir():
        if path.name in {"active-namespace.json", "active-namespace.next", HANDOFF_RECEIPT,
                Path(HANDOFF_RECEIPT).with_suffix(".next").name}:
            continue
        if len(path.name) != 32 or any(c not in "0123456789abcdef" for c in path.name):
            _reject("private_restore_entry_unknown")
        path = _plain_path(path, directory=True)
        # Older unpublished attempts can leave an empty operation directory.
        # Only a plain, empty directory is inert; all material remains in scope.
        if any(path.iterdir()):
            directories.append(path)
    return tuple(sorted(directories))


class NamespaceStorageAuthority:
    def __init__(self, registry, scope):
        self.registry, self.scope = registry, scope

    def authorize(self, scope, *, action):
        if scope != self.scope:
            raise XingshiAccessDenied("mobile.storage.scope_mismatch")
        registry = self.registry
        registry.require_active()
        if scope not in registry.scopes:
            raise XingshiAccessDenied("mobile.xingshi_restore.data_scope_not_owned")
        write = scope.workspace_id == registry.binding["write_workspace_id"]
        allowed = _MEMORY_ACTIONS | _JOB_ACTIONS | _BUSINESS_ACTIONS
        if write:
            allowed |= {"formal_memory.initialize", "formal_memory.ingest", "xingshi.formal.sync_registered_person"}
        if action not in allowed:
            raise XingshiAccessDenied("mobile.xingshi_restore.action_not_owned")
        # Native certificate proves only this fixed DATA binding. The live
        # installation and its original effect/maintenance owners still decide.
        registry.identity.authorize(registry.target_scope, action=action)
        proof_action = action if action in {"formal_memory.initialize", "formal_memory.ingest"} else "formal_memory.organizer_source"
        registry.authority.authorize_data(registry.certificate, scope,
            expected_snapshot=registry.snapshot, action=proof_action)

    @contextmanager
    def authenticated_operation(self):
        with self.registry.identity.authenticated_operation(self.registry.snapshot):
            self.authorize(self.scope, action="formal_memory.read")
            yield


class NamespaceMemoryStore(MaintainedXingshiMemoryStore):
    def __init__(self, database, *, registry, canonical_port, maintenance_reauth_port=None):
        registry.require_active()
        self.registry = registry
        super().__init__(database, access_port=NamespaceStorageAuthority(registry, registry.write_scope),
                         canonical_port=canonical_port, maintenance_reauth_port=maintenance_reauth_port)

    def _authorize(self, scope, action):
        NamespaceStorageAuthority(self.registry, scope).authorize(scope, action=action)

    def _verified_heads(self, connection, workspace):
        if workspace not in self.registry.origin_baselines:
            raise XingshiIntegrityError("mobile.xingshi_restore.data_scope_not_owned")
        return verified_m01_heads(connection, workspace,
            origin_baseline=self.registry.origin_baselines[workspace], canonical_port=self._canonical)


class MobileXingshiNamespaceRegistry(RestoreRegistryPort):
    def __init__(self, *, identity, target_scope, target_paths, directory):
        if not isinstance(identity, MobileIdentityHost) or type(target_scope) is not AuthenticatedXingshiScope or set(target_paths) != {"formal", "notebook"}:
            _reject("registry_binding_invalid")
        self.identity, self.target_scope = identity, target_scope
        self.targets = {key: _target_path(value) for key, value in target_paths.items()}
        self.directory = _plain_path(directory, directory=True)
        if len(set(self.targets.values())) != 2 or any(path.is_relative_to(self.directory) for path in self.targets.values()):
            _reject("registry_binding_invalid")
        self.authority, self._lock = NativeXingshiArchiveAuthority(identity), threading.RLock()
        self.path = self.directory / "active-namespace.json"
        self.certificate = self.binding = self.snapshot = None
        self._origin_baselines = None
        self.scopes = ()
        self._startup_handoff = None
        self.handoff_cleanup_status = None

    def operation_directories(self):
        return _operation_directories(self.directory)

    def _read_active(self, expected_snapshot):
        if self.path.with_suffix(".next").exists():
            _reject("registry_write_unknown")
        if not self.path.exists():
            return None
        if self.path.stat().st_size > 64 * 1024:
            _reject("registry_invalid")
        value = framing._parse(self.path.read_bytes())
        if type(value) is not dict or set(value) != {"version", "operation_id", "certificate"} or value["version"] != 1:
            _reject("registry_invalid")
        verified = self.authority.verify_namespace(value["certificate"], expected_snapshot=expected_snapshot)
        if verified["binding"]["operation_id"] != value["operation_id"]:
            _reject("registry_invalid")
        return value

    def current_generation(self, *, expected_snapshot):
        with self._lock:
            if any((path / "restore-intent.next").exists() or ((path / "restore-intent.json").exists()
                    and framing._parse((path / "restore-intent.json").read_bytes()).get("state") != "reconciled")
                   for path in self.operation_directories()):
                _reject("prior_restore_reconciliation_required")
            value = self._read_active(expected_snapshot)
            return 0 if value is None else value["certificate"]["binding"]["activation_generation"]

    def _bind(self, value, expected_snapshot):
        certificate, binding = value["certificate"], value["certificate"]["binding"]
        if (binding["target_workspace_id"] != self.target_scope.workspace_id
                or binding["target_source_scope_id"] != self.target_scope.source_scope_id):
            _reject("registry_target_scope_invalid")
        baselines = namespace_origin_baselines(binding)
        with _readonly(self.targets["formal"]) as formal, _readonly(self.targets["notebook"]) as notebook:
            from mobile_governance import MobileGovernance
            MobileGovernance._root(None, formal, expected_snapshot)
            verify_history_quarantine(formal, "formal")
            verify_history_quarantine(notebook, "notebook")
            rows = formal.execute("SELECT workspace_id,person_id,source_scope_id FROM formal_memory_source_bindings ORDER BY workspace_id").fetchall()
            if any(row["person_id"] != self.target_scope.person_id for row in rows):
                _reject("registry_source_identity_invalid")
            expected_scopes = {(item["workspace_id"], item["source_scope_id"]) for item in binding["historical_scopes"]}
            expected_scopes.add((binding["write_workspace_id"], binding["target_source_scope_id"]))
            if {(row["workspace_id"], row["source_scope_id"]) for row in rows} != expected_scopes:
                _reject("registry_historical_scope_invalid")
            for row in rows:
                verified_m01_heads(formal, row["workspace_id"], origin_baseline=baselines[row["workspace_id"]])
        self.certificate, self.binding, self.snapshot = certificate, binding, dict(expected_snapshot)
        self._origin_baselines = baselines
        self.scopes = tuple(AuthenticatedXingshiScope(row["workspace_id"], row["person_id"], row["source_scope_id"],
                            self.target_scope.auth_session_id, self.target_scope.auth_generation) for row in rows)
        if self.write_scope not in self.scopes:
            _reject("registry_write_scope_missing")

    @property
    def origin_baselines(self):
        if self._origin_baselines is None:
            _reject("registry_not_active")
        return self._origin_baselines

    @property
    def write_scope(self):
        if self.binding is None:
            _reject("registry_not_active")
        return AuthenticatedXingshiScope(self.binding["write_workspace_id"], self.target_scope.person_id,
            self.target_scope.source_scope_id, self.target_scope.auth_session_id, self.target_scope.auth_generation)

    def load(self, *, expected_snapshot):
        with self._lock:
            value = self._read_active(expected_snapshot)
            if value is None:
                return False
            self._bind(value, expected_snapshot)
            return True

    def require_active(self):
        if self.certificate is None or self.snapshot is None:
            _reject("registry_not_active")
        active = self._read_active(self.snapshot)
        if active is None or active["certificate"] != self.certificate:
            _reject("registry_changed")

    def _bind_startup_handoff(self, journal, value):
        if (type(journal) is not PairedCognitionCommitJournal or journal.authority is not self.authority
                or journal.targets != self.targets or journal.directory.parent != self.directory
                or journal.directory.name != value["operation_id"] or value["state"] != "reconciled"
                or value["certificate"] != self.certificate
                or value["operation_id"] != self.binding["operation_id"]):
            _reject("handoff_startup_binding_invalid")
        self._startup_handoff = journal, framing._parse(framing._json(value))

    def _finish_handoff(self, bridge, formal):
        from mobile_formal_host import MobileFormalHost
        from mobile_owner import MobileBeichenOwner
        from mobile_process_admission import NativeProcessAdmission
        owner, admission = bridge._owner, bridge._process_admission
        if (type(formal) is not MobileFormalHost or type(owner) is not MobileBeichenOwner
                or type(admission) is not NativeProcessAdmission
                or admission._native is not bridge._process_admission_port
                or bridge._formal_host is not formal or bridge._identity is not self.identity
                or formal.identity is not self.identity or formal.scope != self.target_scope
                or formal.namespace_registry is not self or owner.formal_host is not formal
                or formal.app is not owner.app or not owner._started or not owner._configuration_active
                or owner._close_failed or owner._runtime_cleanup_unknown or formal.database._closed):
            _reject("handoff_owner_not_ready")
        notebook = owner.app.xingshi_graph.notebook_v3_repository
        if (type(notebook) is not NamespaceNotebookRepository or notebook.namespace_registry is not self
                or not notebook.database.started or not formal.database.path.samefile(self.targets["formal"])
                or not notebook.path.samefile(self.targets["notebook"])):
            _reject("handoff_owner_binding_invalid")
        admission.require_ready(formal)
        with self._lock:
            self.require_active()
            verified = self.authority.verify_namespace(self.certificate, expected_snapshot=self.snapshot)
            receipt = {"version": 1, "operation_id": verified["binding"]["operation_id"],
                "activation_generation": verified["binding"]["activation_generation"],
                "certificate_sha256": verified["certificate_sha256"], "state": "completed"}
            if self._startup_handoff is not None:
                journal, value = self._startup_handoff
                if value["certificate"] != self.certificate or value["operation_id"] != receipt["operation_id"]:
                    _reject("handoff_startup_binding_invalid")
                journal.finish_handoff(verified_value=value, expected_snapshot=self.snapshot, receipt=receipt)
                self._startup_handoff = None
            else:
                # A result receipt never authorizes deletion of a remaining file.
                if (_read_handoff_receipt(self.directory / HANDOFF_RECEIPT) != receipt
                        or (self.directory / Path(HANDOFF_RECEIPT).with_suffix(".next")).exists()):
                    _reject("handoff_receipt_unknown")
                directory = self.directory / receipt["operation_id"]
                if directory.exists():
                    directory = _plain_path(directory, directory=True)
                    if any(directory.iterdir()):
                        _reject("handoff_intent_unavailable")
                    directory.rmdir()
                    _sync_directory(self.directory)
            status = {"state": "completed", "operation_id": receipt["operation_id"]}
            if self.operation_directories():
                status.update(state="pending", code="mobile.xingshi_restore.prior_handoff_residue_unknown",
                    operation_completed=True)
            self.handoff_cleanup_status = status
            return status

    def install_committed(self, *, certificate, target_paths, operation_id):
        if dict(target_paths) != self.targets:
            _reject("registry_target_path_invalid")
        with self._lock, self.identity.authenticated_operation() as snapshot:
            verified = self.authority.verify_namespace(certificate, expected_snapshot=snapshot)
            binding = verified["binding"]
            if binding["operation_id"] != operation_id:
                _reject("registry_operation_invalid")
            for domain, path in self.targets.items():
                if database_digest(path) != binding[domain + "_sha256"]:
                    _reject("registry_pair_not_committed")
            prior = self._read_active(snapshot)
            if prior is not None and prior["certificate"] == certificate:
                self._bind(prior, snapshot)
                return
            previous = 0 if prior is None else prior["certificate"]["binding"]["activation_generation"]
            if binding["previous_activation_generation"] != previous:
                _reject("registry_generation_invalid")
            value = {"version": 1, "operation_id": operation_id, "certificate": certificate}
            # Validate the real target root and inert history before publishing
            # the private index, not after an apparently successful restore.
            self._bind(value, snapshot)
            if self.path.exists():
                _replace_journal(self.path, value)
            else:
                _write_once(self.path, value)

    def create_memory(self, database, *, canonical_port, maintenance_reauth_port=None):
        self.require_active()
        if _plain_path(database.path) != self.targets["formal"]:
            _reject("memory_factory_path_invalid")
        return NamespaceMemoryStore(database, registry=self, canonical_port=canonical_port,
                                    maintenance_reauth_port=maintenance_reauth_port)

    def storage_authority(self, scope):
        self.require_active()
        if scope not in self.scopes:
            _reject("data_scope_not_owned")
        return NamespaceStorageAuthority(self, scope)

    def host_view(self, host, scope):
        return NamespaceFormalHostView(host, registry=self, scope=scope)

    def create_notebook(self, path, *, busy_timeout_ms=5000):
        if _plain_path(path) != self.targets["notebook"]:
            _reject("notebook_factory_path_invalid")
        return NamespaceNotebookRepository(path, registry=self, busy_timeout_ms=busy_timeout_ms)


def finish_namespace_handoff(bridge, formal):
    """One best-effort cleanup after the real admitted owner has been published."""
    registry = formal.namespace_registry
    if registry is None:
        return None
    try:
        if type(registry) is not MobileXingshiNamespaceRegistry:
            _reject("handoff_registry_invalid")
        return registry._finish_handoff(bridge, formal)
    except Exception as error:
        code = getattr(error, "code", None)
        if (not isinstance(code, str) or not 1 <= len(code) <= 160
                or not code.startswith(("mobile.xingshi_restore.", "mobile.xingshi_attestation.",
                    "mobile.cold_start.", "identity."))
                or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-" for c in code)):
            code = "mobile.xingshi_restore.handoff_cleanup_pending"
        status = {"state": "pending", "code": code}
        if type(registry) is MobileXingshiNamespaceRegistry:
            if registry.binding is not None:
                status["operation_id"] = registry.binding["operation_id"]
            registry.handoff_cleanup_status = status
        return status


def reconcile_namespace_startup(bridge, domain_root, snapshot):
    """Resolve the certified pair before either writable owner is constructed."""
    from core.beichen_hub.xingshi_graph.config import XingshiConfigStore
    from mobile_governance import MobileGovernance
    from mobile_xingshi_restore_commit import MobileXingshiRestoreController
    directory = domain_root / "xingshi-restore"
    if not directory.exists():
        return None
    directory = _plain_path(directory, directory=True)
    config = XingshiConfigStore().load()
    notebook_directory = Path(config.data_directory)
    if not notebook_directory.is_absolute():
        notebook_directory = domain_root / notebook_directory
    paths = {"formal": domain_root / "xingshi_formal.sqlite3",
             "notebook": notebook_directory / config.notebook_database}
    source = None
    if paths["formal"].exists():
        with _readonly(paths["formal"]) as db:
            root, _ = MobileGovernance._root(None, db, snapshot)
            source = root["source_scope_id"]
    else:
        # A crash between the paired renames can leave the target temporarily
        # absent. Only its original root-signed intent supplies this binding.
        authority = NativeXingshiArchiveAuthority(bridge._identity)
        for path in _operation_directories(directory):
            intent = path / "restore-intent.json"
            if not os.path.lexists(intent):
                _reject("cold_target_authority_missing")
            certificate = _read_journal(intent)["certificate"]
            verified = authority.verify_namespace(certificate, expected_snapshot=snapshot)["binding"]
            if verified["target_workspace_id"] != snapshot["workspace_database_key"]:
                _reject("cold_target_authority_missing")
            value = verified["target_source_scope_id"]
            if source is not None and value != source:
                _reject("cold_target_authority_missing")
            source = value
    if source is None:
        _reject("cold_target_authority_missing")
    scope = AuthenticatedXingshiScope(snapshot["workspace_database_key"], snapshot["formal_person_id"],
        source, snapshot["auth_session_id"], snapshot["generation"])
    registry = MobileXingshiNamespaceRegistry(identity=bridge._identity, target_scope=scope,
        target_paths=paths, directory=directory)
    MobileXingshiRestoreController(bridge, admission=bridge._backup_admission,
        registry=registry).reconcile_startup(expected_snapshot=snapshot)
    return registry if registry.certificate is not None else None


class _NamespaceGovernanceView:
    def __init__(self, host, registry, scope):
        self.host, self.registry, self.data_scope = host, registry, scope

    def authorize(self, scope, *, action):
        if scope != self.data_scope:
            raise XingshiAccessDenied()
        self.registry.storage_authority(scope).authorize(scope, action="formal_memory.read")
        self.host.governance.authorize(self.registry.target_scope, action=action)

    def trusted_host_scope(self, session_id):
        return self.host.governance.trusted_host_scope(session_id)


class NamespaceFormalHostView:
    """One original kernel's DATA view; identity/permissions stay on the real host."""
    def __init__(self, host, *, registry, scope):
        from mobile_formal_host import MobileFormalHost
        if (type(registry) is not MobileXingshiNamespaceRegistry or not isinstance(host, MobileFormalHost)
                or host.identity is not registry.identity or host.scope != registry.target_scope
                or _plain_path(host.database.path) != registry.targets["formal"] or scope not in registry.scopes
                or type(host.memory) is not NamespaceMemoryStore or host.memory.registry is not registry):
            _reject("formal_data_view_binding_invalid")
        self.original_host, self.registry, self.scope = host, registry, scope
        self.identity, self.database, self.memory = host.identity, host.database, host.memory
        self.governance = _NamespaceGovernanceView(host, registry, scope)
        self.namespace_registry = registry
        self.cognition_scope, self.cognition_scopes = scope, registry.scopes
        self._canonical_port = host._canonical_port
        self._business_store = self._job_queue = self._semantic_search = None
        self._formal_kernel = self._formal_coordinator = self._formal_automatic = None
        self._owned_design_workspace = None
        self._business_error, self._business_cleanup_failed = None, False

    @property
    def app(self):
        return self.original_host.app

    @property
    def _closed(self):
        return self.original_host._closed

    def cognition_view(self, scope=None):
        return self if scope is None or scope == self.scope else self.original_host.cognition_view(scope)

    def __getattr__(self, name):
        from mobile_formal_host import MobileFormalHost
        # Only DATA operations execute on this facet. Root Run/effect authority,
        # shared locks, activity accounting and M01 admission remain the host's.
        methods = {"_storage_authority", "ensure_business", "_discard_business", "ensure_formal_kernel",
            "ensure_manual_coordinator", "formal_request", "formal_tool_status", "enqueue_manual",
            "advance_manual", "cancel_manual", "list_manual", "recover_manual", "automatic_enabled",
            "manual_status", "_data_view_for_formal_run", "_data_view_for_execution", "_manual_data_view",
            "_task_bound_cognition", "_cognition_read_record", "_cognition_read"}
        if name in methods:
            return getattr(MobileFormalHost, name).__get__(self, type(self))
        return getattr(self.original_host, name)

    def trusted_run(self, run_id, *, read_only=False):
        return self.original_host.trusted_run(run_id, read_only=read_only)

    def validate_formal_tool_context(self, context):
        from mobile_formal_host import MobileFormalHost
        return MobileFormalHost.validate_formal_tool_context(self, context)


from core.beichen_hub.xingshi_graph.notebook_v3 import SQLiteNotebookV3Repository


class NamespaceNotebookRepository(SQLiteNotebookV3Repository):
    def __init__(self, path, *, registry, busy_timeout_ms=5000):
        if type(registry) is not MobileXingshiNamespaceRegistry or _plain_path(path) != registry.targets["notebook"]:
            _reject("notebook_factory_path_invalid")
        self.namespace_registry = registry
        super().__init__(path, busy_timeout_ms=busy_timeout_ms)
    def _historical(self, kind, value):
        self.namespace_registry.require_active()
        return self.database.read_one("SELECT 1 FROM mobile_xingshi_restored_ids WHERE kind=? AND record_id=?", (kind, value)) is not None

    def start(self):
        self.namespace_registry.require_active()
        return super().start()

    def ensure_thread_container(self, *, outbox_id, thread_ref, idempotency_key, source_run_id):
        if self._historical("thread", thread_ref.logical_work_thread_id):
            _reject("historical_execution_inert")
        return super().ensure_thread_container(outbox_id=outbox_id, thread_ref=thread_ref,
            idempotency_key=idempotency_key, source_run_id=source_run_id)

    def replay_reflection(self, execution_id):
        if self._historical("reflection", execution_id):
            _reject("historical_execution_inert")
        return super().replay_reflection(execution_id)

    def prepare_reflection_governance_submission(self, execution_id, freeze_candidate):
        if self._historical("reflection", execution_id):
            _reject("historical_execution_inert")
        return super().prepare_reflection_governance_submission(execution_id, freeze_candidate)


def bind_namespace_notebook(app, registry):
    """Replace the known original captures before this application is published."""
    from core.beichen_hub.prompting.context import CompositeContextProvider
    from core.beichen_hub.xingshi_graph.context_provider import SQLiteNotebookV3ContextProvider
    from core.beichen_hub.xingshi_graph.notebook_capabilities import NotebookV3CapabilityProvider
    from core.beichen_hub.xingshi_graph.thread_ledger_adapter import NotebookThreadLedgerAdapter
    from core.beichen_hub.maintenance.notebook_active_note_revisions import NotebookActiveNoteRevisionMaintenance
    graph, original = app.xingshi_graph, app.xingshi_graph.notebook_v3_repository
    retriever = app.prompt_manager.context_retriever
    ledger = app.thread_ledger_adapter
    maintenance = app.notebook_active_note_revision_maintenance
    providers = tuple(provider for provider in app.capability_registry._providers
                      if type(provider) is NotebookV3CapabilityProvider)
    if (graph._started or type(original) is not SQLiteNotebookV3Repository or original.database.started
            or original.database._connection is not None or type(retriever) is not CompositeContextProvider
            or not retriever._providers or type(retriever._providers[0]) is not SQLiteNotebookV3ContextProvider
            or type(ledger) is not NotebookThreadLedgerAdapter
            or type(maintenance) is not NotebookActiveNoteRevisionMaintenance or len(providers) != 1):
        _reject("notebook_composition_binding_invalid")
    context, capability = retriever._providers[0], providers[0]
    if any(consumer._repository is not original for consumer in (ledger, context, capability, maintenance)):
        _reject("notebook_composition_binding_invalid")
    replacement = registry.create_notebook(original.path, busy_timeout_ms=graph.config.busy_timeout_ms)
    graph.notebook_v3_repository = replacement
    ledger._repository = context._repository = capability._repository = maintenance._repository = replacement
    return replacement
