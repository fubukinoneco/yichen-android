"""Beichen-owned approved MCP clients and fixed local Skill instructions.

The native core administrator alone approves external connection/credential
routes. Local Skill instructions may also be authored by a genuine Beichen
Run, binding only installed approved descriptors. No authoring or restoration
connects to a server; issued execution must admit every physical call.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import partial
import json
import hashlib
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from core.beichen_hub.contracts import (
    AbilityProtocol, CapabilityAccessProfile, CapabilitySideEffect, ConfirmationGrant, ControlMode, InteractionResponsePayload,
    ProtocolInterfaceCard, ProtocolInterfaceKind, ProtocolInterfaceRef,
    ProtocolNode, ProtocolNodeType, canonical_json_hash,
)
from core.beichen_hub.contracts.sequence_protocol import sequence_canonical_hash
from core.beichen_hub.run_repository import is_native_default_run
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri
from core.beichen_hub.capabilities.provider import CapabilityHandlerResult, ToolExecutionContext
from core.beichen_hub.capabilities.execution_evidence import ToolEffectReceipt
from mobile_beichen_managed_catalog import (
    ManagedCatalogAuthority, ManagedMCPEntry, ManagedMCPToolDeclaration, ManagedSkillAsset, ManagedSkillEntry, PutMCPMutation,
    PutSkillMutation, RemoveCatalogEntryMutation, SetCatalogEntryEnabledMutation,
    canonical_sha256, catalog_mutation_request_sha256,
)
from mobile_sequence_nodes import (
    OwnerBindingSpec, SequenceOwnerBindings, SequenceOwnerExecutionError, SkillDefinition, TrustedMcpBinding,
    TrustedSkillBinding, _json, _schema, mcp_public_output,
)
from mobile_sequence_llm import MobileBeichenSequenceLlmOwner


AUTHORITY = "host:yichen.android.beichen-managed.v1"
PERMISSION = "sequence.managed_external"
_RECEIPT_JSON_LIMIT = 524288
_MIN_RECEIPT_DISK_FREE = 64 * 1024 * 1024
_RECEIPT_WRITE_RESERVE = 4 * _RECEIPT_JSON_LIMIT
_RECEIPT_CLEANUP_BATCH = 16
_RECEIPT_HISTORY_SCAN_BYTES = 8 * 1024 * 1024
_SKILL_SOURCE_JSON_LIMIT = 256 * 1024
_REPORT_SCHEMA = {"type": "object", "properties": {
    "result_summary": {"type": "string"}, "artifacts": {"type": "array"}},
    "required": ["result_summary", "artifacts"], "additionalProperties": False}


class MobileManagedRequestError(RuntimeError):
    def __init__(self, code, *, outcome_unknown=False):
        self.code, self.outcome_unknown = code, outcome_unknown
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ManagedToolBinding:
    owner_ref: str
    owner_version: str
    input_schema: dict
    output_schema: dict
    side_effect: CapabilitySideEffect
    canonical_action_ref: str | None
    access_profile: CapabilityAccessProfile
    execute: Callable
    description: str = ""
    public_metadata: dict | None = None


def beichen_tool_descriptor_options(app, *, include_schemas=False):
    if app is None:
        return []
    try:
        mode = app.persona_store.resolve_work_mode("native-sequence")
        definitions = app.capability_registry.snapshot(mode, ControlMode.PROJECT).capabilities
    except Exception:
        return []
    return [{"descriptor_ref": item.capability_id, "capability_id": item.capability_id,
        "display_name": item.llm_name, "description": item.description,
        "source_kind": "beichen_registered_tool", **({"input_schema": _copy(item.input_schema),
        "output_schema": _copy(item.output_schema)} if include_schemas else {})}
        for item in definitions if item.enabled]


def _skill_interface_ref(skill_ref, content_sha256, route, *, display_name, description):
    return "android.skill." + canonical_sha256([skill_ref, content_sha256, route, display_name, description])[:32]


def canonical_json_bytes(value):
    return _json(value, limit=_RECEIPT_JSON_LIMIT).encode("utf-8")


def _thaw_json_containers(value):
    return _copy(value)


def _copy(value):
    return json.loads(_json(value))


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", value):
        raise ValueError("mobile.sequence.managed.identifier_invalid")
    return value


def _endpoint(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("mobile.sequence.mcp.endpoint_invalid")
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.fragment or parsed.query or parsed.scheme != "https"
            and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"})):
        raise ValueError("mobile.sequence.mcp.endpoint_invalid")
    parsed.port
    return value


def _bearer(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 8192 or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise ValueError("mobile.sequence.mcp.credential_invalid")
    return value


def _approved(entry, row, host=None):
    if (row is None or row["approval"].get("entry_sha256") != canonical_sha256(entry.model_dump(mode="json"))
            or row["approval"].get("projection_sha256") != canonical_sha256(row["projection"])):
        return False
    proof = row["approval"]
    if proof.get("authority") == "authenticated_native_core_management":
        return True
    if type(entry) is ManagedMCPEntry and proof.get("authority") == "authenticated_human_core_mcp":
        return _approved_authored_mcp(entry, row, host)
    if type(entry) is not ManagedSkillEntry or host is None or host.app is None:
        return False
    # Restore the approved definition only, never its historical Run or grant.
    try:
        repository = host.app.runtime_state.tool_executions
        runs = host.app.runtime_state.run_repository
        if repository._database.started:
            stored = repository._database.read_one("SELECT * FROM tool_executions WHERE execution_id=?",
                (proof["execution_id"],))
            run = runs.get(proof["run_id"])
        else:
            # Materialization precedes Runtime storage start. Read its existing
            # fixed file without initialization or historical task recovery.
            with closing(sqlite3.connect(sqlite_file_uri(repository._database.path) + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                stored = db.execute("SELECT * FROM tool_executions WHERE execution_id=?", (proof["execution_id"],)).fetchone()
                source_row = db.execute("SELECT * FROM runs WHERE run_id=?", (proof["run_id"],)).fetchone()
                run = runs._decode_available_record(source_row) if source_row is not None else None
        if stored is None or stored["result_payload"] is None or stored["status"] != "completed":
            return False
        request, result = repository._decode_request(stored), repository._decode_result(stored)
        source = run.root_event.source.metadata.get("beichen_trusted_host_scope") if run is not None else None
        if (result.status.value != "succeeded" or request.capability_id != "beichen.sequence.authoring.put_skill"
                or request.llm_name != "sequence_authoring_put_skill"
                or request.run_id != result.run_id or str(request.run_id) != proof["run_id"]
                or request.execution_id != result.execution_id or str(request.execution_id) != proof["execution_id"]
                or request.tool_call_id != result.tool_call_id or str(request.tool_call_id) != proof["tool_call_id"]
                or request.arguments_hash != canonical_json_hash(request.arguments) or request.arguments_hash != proof["arguments_hash"]
                or request.catalog_generation != proof["catalog_generation"] or request.catalog_hash != proof["catalog_hash"]
                or request.runtime_generation != proof["runtime_generation"]
                or not isinstance(source, dict) or source.get("workspace_id") != proof["workspace_id"]
                or proof["workspace_id"] != host.scope.workspace_id
                or source.get("owner_id") != proof["person_id"] or proof["person_id"] != host.scope.person_id
                or source.get("desktop_worker_generation") != proof["auth_generation"]
                or source.get("desktop_session_id") != run.root_event.session.session_id
                or str(run.root_event.event_id) != proof["root_event_id"]
                or proof["trigger_event_id"] not in {str(event.event_id) for event in (
                    run.root_event, run.trigger_event, *run.interaction_events)}
                or entry.entry_ref != "android:skill:" + request.arguments["skill_id"]
                or entry.skill_ref != "android:skill-source:" + request.arguments["skill_id"]
                or entry.display_name != request.arguments["display_name"] or entry.description != request.arguments["description"]
                or entry.desired_enabled != request.arguments.get("enabled", False)
                or entry.content_sha256 != hashlib.sha256(request.arguments["content"].encode("utf-8")).hexdigest()
                or result.output.get("entry_ref") != entry.entry_ref
                or result.output.get("content_sha256") != entry.content_sha256):
            return False
        expected_projection = {"input_schema": request.arguments["input_schema"],
            "argument_bindings": request.arguments["argument_bindings"],
            "descriptor_refs": sorted(set(request.arguments.get("descriptor_refs", []))),
            "output_schema": request.arguments.get("output_schema", _REPORT_SCHEMA),
            "result_format": request.arguments.get("result_format", "report"),
            "timeout_seconds": request.arguments.get("timeout_seconds", 60)}
        if canonical_sha256(expected_projection) != canonical_sha256(row["projection"]):
            return False
        if proof.get("authority") == "authenticated_beichen_run":
            return proof.get("confirmation_grant") is None and type(proof.get("beichen_core_enabled")) is bool
        if proof.get("authority") != "authenticated_human_core":
            return False
        grant = ConfirmationGrant.model_validate(proof.get("confirmation_grant"))
        response = next((event for event in (*run.interaction_events, run.trigger_event)
            if str(event.event_id) == proof["trigger_event_id"]), None)
        return (response is not None and isinstance(response.payload, InteractionResponsePayload)
            and response.payload.interaction_kind.value == "confirmation" and response.payload.decision.value == "accepted"
            and response.payload.run_id == request.run_id and response.payload.interaction_id == grant.interaction_id
            and response.source.adapter == "native_frontend" and response.actor.kind.value == "user"
            and response.actor.external_id == source.get("principal_id")
            and response.session.session_id == run.root_event.session.session_id
            and response.source.metadata.get("beichen_trusted_host_scope") == source
            and all(getattr(grant, key) == getattr(request, key) for key in (
                "run_id", "tool_call_id", "capability_id", "arguments_hash", "catalog_generation", "catalog_hash")))
    except Exception:
        return False


def _approved_authored_mcp(entry, row, host):
    """Restore only a settled exact configuration, never its Run or grant."""
    if host is None or host.app is None or entry.credential_ref is not None:
        return False
    try:
        from jsonschema import Draft202012Validator
        from mobile_sequence_mcp_author import MCP_AUTHOR_ID, MCP_AUTHOR_NAME, _input_schema
        proof = row["approval"]
        repository, runs = host.app.runtime_state.tool_executions, host.app.runtime_state.run_repository
        if repository._database.started:
            stored = repository._database.read_one("SELECT * FROM tool_executions WHERE execution_id=?",
                (proof["execution_id"],))
            run = runs.get(proof["run_id"])
        else:
            with closing(sqlite3.connect(sqlite_file_uri(repository._database.path) + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                stored = db.execute("SELECT * FROM tool_executions WHERE execution_id=?", (proof["execution_id"],)).fetchone()
                source_row = db.execute("SELECT * FROM runs WHERE run_id=?", (proof["run_id"],)).fetchone()
                run = runs._decode_available_record(source_row) if source_row is not None else None
        if stored is None or stored["result_payload"] is None or stored["status"] != "completed" or run is None:
            return False
        request, result = repository._decode_request(stored), repository._decode_result(stored)
        if not Draft202012Validator(_input_schema()).is_valid(request.arguments):
            return False
        source = run.root_event.source.metadata.get("beichen_trusted_host_scope")
        projection, mutation = MobileManagedNodeSettings._mcp_mutation(request.arguments)
        if (result.status.value != "succeeded" or request.capability_id != MCP_AUTHOR_ID or request.llm_name != MCP_AUTHOR_NAME
                or request.run_id != result.run_id or str(request.run_id) != proof["run_id"]
                or request.execution_id != result.execution_id or str(request.execution_id) != proof["execution_id"]
                or request.tool_call_id != result.tool_call_id or str(request.tool_call_id) != proof["tool_call_id"]
                or request.invocation_id != result.invocation_id or request.capability_id != result.capability_id
                or request.llm_name != result.llm_name or request.catalog_generation != result.catalog_generation
                or request.catalog_hash != result.catalog_hash
                or request.arguments_hash != canonical_json_hash(request.arguments) or request.arguments_hash != proof["arguments_hash"]
                or request.catalog_generation != proof["catalog_generation"] or request.catalog_hash != proof["catalog_hash"]
                or request.runtime_generation != proof["runtime_generation"]
                or not isinstance(source, dict) or source.get("workspace_id") != proof["workspace_id"]
                or proof["workspace_id"] != host.scope.workspace_id
                or source.get("owner_id") != proof["person_id"] or proof["person_id"] != host.scope.person_id
                or source.get("desktop_worker_generation") != proof["auth_generation"]
                or source.get("desktop_session_id") != run.root_event.session.session_id
                or source.get("principal_id") != proof["native_principal_id"]
                or run.root_event.source.adapter != "native_frontend" or run.root_event.actor.kind.value != "user"
                or run.root_event.actor.external_id != source.get("principal_id")
                or str(run.root_event.event_id) != proof["root_event_id"]
                or proof.get("permission") != HardPermission.CONNECTOR_MANAGE.value
                or proof.get("permission_group_id") != CORE_ADMIN_GROUP_ID
                or proof.get("request_id") != "r" + str(request.execution_id)
                or proof.get("catalog_receipt_ref") != "android:managed-save:" + proof["request_id"]
                or mutation.entry != entry or projection != row["projection"]
                or result.output.get("entry_ref") != entry.entry_ref
                or result.output.get("configuration_sha256") != entry.configuration_sha256
                or result.output.get("revision") != request.arguments["expected_revision"] + 1):
            return False
        grant = ConfirmationGrant.model_validate(proof["confirmation_grant"])
        response = next((event for event in (*run.interaction_events, run.trigger_event)
            if str(event.event_id) == proof["trigger_event_id"]), None)
        return (response is not None and isinstance(response.payload, InteractionResponsePayload)
            and response.payload.interaction_kind.value == "confirmation" and response.payload.decision.value == "accepted"
            and response.payload.run_id == request.run_id and response.payload.interaction_id == grant.interaction_id
            and response.source.adapter == "native_frontend" and response.actor.kind.value == "user"
            and response.actor.external_id == source.get("principal_id")
            and response.session.session_id == run.root_event.session.session_id
            and response.source.metadata.get("beichen_trusted_host_scope") == source
            and grant.session_id == run.root_event.session.session_id
            and grant.work_mode_id == proof["work_mode_id"] and grant.control_mode.value == proof["control_mode"]
            and all(getattr(grant, key) == getattr(request, key) for key in (
                "run_id", "tool_call_id", "capability_id", "arguments_hash", "catalog_generation", "catalog_hash")))
    except Exception:
        return False


@dataclass(frozen=True, slots=True)
class _DiscoveryTarget:
    endpoint: str
    max_result_bytes: int = 131072

    def __post_init__(self):
        _endpoint(self.endpoint)
        if type(self.max_result_bytes) is not int or not 1024 <= self.max_result_bytes <= 131072:
            raise ValueError("mobile.sequence.mcp.response_bound_invalid")


@dataclass(frozen=True, slots=True)
class MobileMcpConnection:
    entry: ManagedMCPEntry
    endpoint: str
    tool_names: tuple[tuple[str, str], ...]
    max_result_bytes: int = 131072

    def __post_init__(self):
        _endpoint(self.endpoint)
        if (type(self.entry) is not ManagedMCPEntry
                or type(self.max_result_bytes) is not int or not 1024 <= self.max_result_bytes <= 131072
                or tuple(ref for ref, _ in self.tool_names) != tuple(item.managed_tool_ref for item in self.entry.tools)
                or len({name for _, name in self.tool_names}) != len(self.tool_names)
                or any(not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", name) for _, name in self.tool_names)
                or any(not 100 <= item.timeout_ms <= 180000 for item in self.entry.tools)):
            raise ValueError("mobile.sequence.mcp.connection_invalid")
        for tool in self.entry.tools:
            _schema(_thaw_json_containers(tool.input_schema))
            _schema(_thaw_json_containers(tool.output_schema))
        if self.entry.configuration_sha256 != canonical_sha256(self.projection()):
            raise ValueError("mobile.sequence.mcp.configuration_binding_changed")

    def projection(self):
        return {"endpoint": self.endpoint, "tool_names": [list(item) for item in self.tool_names],
            "max_result_bytes": self.max_result_bytes, "credential_ref": self.entry.credential_ref}

    @property
    def server_id(self):
        return "mcp_" + canonical_sha256(self.entry.server_ref)[:24]


class MobileManagedNodeSettings:
    """Local management projection beside the original sole catalog authority."""
    def __init__(self, host, data_root, *, mutation_allowed: Callable, descriptor_refs_provider=None):
        if not callable(mutation_allowed):
            raise TypeError("mobile.sequence.managed.active_owner_gate_required")
        self.host, self.scope, self.mutation_allowed = host, host.scope, mutation_allowed
        self.descriptor_refs_provider = descriptor_refs_provider
        self.catalog_authority = ManagedCatalogAuthority(Path(data_root))
        self._lock = threading.RLock()
        self._credentials, self._closed = {}, False
        self.catalog_authority.initialize()
        with host.database.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS mobile_beichen_sequence_managed_routes (entry_ref TEXT PRIMARY KEY, projection_json TEXT NOT NULL, approval_json TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS mobile_beichen_sequence_managed_revision (singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO mobile_beichen_sequence_managed_revision VALUES (1,1)")
            db.execute("CREATE TABLE IF NOT EXISTS mobile_beichen_sequence_managed_requests (request_id TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL, revision INTEGER NOT NULL)")

    def authorize_management(self):
        with self.host.identity.authenticated_operation():
            if self._closed or self.scope != self.host.scope:
                raise PermissionError("mobile.sequence.managed.management_scope_revoked")
            self.host.governance.authorize(self.scope, action="connector.manage")
            state = self.host.governance.status()
            grant = self.host.governance.authorize_current(state["person_id"], HardPermission.CONNECTOR_MANAGE)
            if grant["allowed"] is not True or grant.get("permission_group_id") != CORE_ADMIN_GROUP_ID:
                raise PermissionError("mobile.sequence.managed.core_administrator_required")
            return {"authority": "authenticated_native_core_management", **grant,
                "native_principal_id": self.host.identity.status()["native_principal_id"]}

    def frozen(self):
        self.host.governance.authorize(self.scope, action="mobile.sequence.managed.read")
        with self._lock, self.host.database.transaction(write=False) as db:
            revision = db.execute("SELECT revision FROM mobile_beichen_sequence_managed_revision WHERE singleton=1").fetchone()[0]
            rows = {row["entry_ref"]: {"projection": json.loads(row["projection_json"]),
                "approval": json.loads(row["approval_json"])} for row in db.execute("SELECT * FROM mobile_beichen_sequence_managed_routes")}
        return self.catalog_authority.load_snapshot(), revision, rows

    def snapshot(self):
        self.authorize_management()
        catalog, revision, rows = self.frozen()
        return {"revision": revision, "catalog_revision": catalog.catalog_revision,
            "default_enabled": False, "startup_network": False,
            "credential_storage": "runtime_memory_only",
            "entries": [{**item.model_dump(mode="json"), **rows.get(item.entry_ref, {}).get("projection", {}),
                "configuration_approved": _approved(item, rows.get(item.entry_ref), self.host),
                "credential_available": getattr(item, "credential_ref", None) is None or item.credential_ref in self._credentials,
                "runtime_status": "approval_invalid" if not _approved(item, rows.get(item.entry_ref), self.host) else (
                    "configured_not_probed" if item.desired_enabled else "disabled")}
                for item in catalog.entries]}

    @staticmethod
    def credential_ref(server_id):
        return "credential:android:mcp:" + _identifier(server_id)

    def credential_set(self, payload):
        self.authorize_management()
        if not isinstance(payload, dict) or set(payload) != {"server_id", "bearer"}:
            raise ValueError("mobile.sequence.managed.credential_request_invalid")
        reference, secret = self.credential_ref(payload["server_id"]), _bearer(payload["bearer"])
        with self._lock:
            catalog, _, rows = self.frozen()
            entry = next((item for item in catalog.entries if item.entry_ref == "android:mcp:" + payload["server_id"]), None)
            if type(entry) is not ManagedMCPEntry or entry.credential_ref != reference or not _approved(entry, rows.get(entry.entry_ref)):
                raise PermissionError("mobile.sequence.managed.approved_service_credential_required")
            self._credentials[reference] = secret
        return {"credential_ref": reference, "credential_available": True, "storage": "runtime_memory_only"}

    def credential_clear(self, payload):
        self.authorize_management()
        if not isinstance(payload, dict) or set(payload) - {"server_id"}:
            raise ValueError("mobile.sequence.managed.credential_request_invalid")
        with self._lock:
            if payload:
                self._credentials.pop(self.credential_ref(payload["server_id"]), None)
            else:
                self._credentials.clear()
        return {"credential_available": False, "storage": "runtime_memory_only"}

    def resolve_credential(self, reference):
        self.host.governance.authorize(self.scope, action="mobile.sequence.managed.read")
        with self._lock:
            if self._closed or self.scope != self.host.scope or reference not in self._credentials:
                raise PermissionError("mobile.sequence.mcp.credential_unavailable")
            return self._credentials[reference]

    def discover(self, payload):
        self.authorize_management()
        if (not isinstance(payload, dict)
                or set(payload) - {"endpoint", "bearer", "timeout_seconds", "max_result_bytes", "destination_confirmed"}
                or payload.get("destination_confirmed") is not True):
            raise ValueError("mobile.sequence.managed.discovery_request_invalid")
        target = _DiscoveryTarget(payload["endpoint"], payload.get("max_result_bytes", 131072))
        timeout = payload.get("timeout_seconds", 30)
        if type(timeout) not in {int, float} or not .1 <= timeout <= 60:
            raise ValueError("mobile.sequence.managed.discovery_timeout_invalid")
        bearer = None if not payload.get("bearer") else _bearer(payload["bearer"])
        def cancelled():
            try:
                self.authorize_management()
                return False
            except Exception:
                return True
        import anyio
        result, _ = anyio.run(partial(_sdk_call, target, None, None, timeout=timeout,
            cancelled=cancelled, bearer=bearer, mark_dispatched=lambda: None))
        self.authorize_management()
        return {"tools": result, "registered": False, "enabled": False, "credential_stored": False}

    def close(self):
        with self._lock:
            self._closed = True
            self._credentials.clear()

    def save(self, payload):
        return self._save(payload, authority=self.authorize_management(),
            mutation_allowed=self.mutation_allowed, readback=self.snapshot)

    def save_authored_skill(self, payload, *, authority, assert_authority, mutation_allowed):
        if payload.get("operation") != "skill.put" or authority.get("authority") not in {
                "authenticated_beichen_run", "authenticated_human_core"}:
            raise PermissionError("mobile.sequence.managed.local_skill_authority_required")
        assert_authority()
        return self._save(payload, authority=authority, mutation_allowed=mutation_allowed,
            readback=lambda: self._authored_skill_readback(payload["skill_id"]), recheck=assert_authority)

    def save_authored_mcp(self, payload, *, authority, assert_authority, mutation_allowed):
        if (payload.get("operation") != "mcp.put" or "credential_ref" in payload
                or authority.get("authority") != "authenticated_human_core_mcp"
                or authority.get("permission") != HardPermission.CONNECTOR_MANAGE.value
                or authority.get("permission_group_id") != CORE_ADMIN_GROUP_ID):
            raise PermissionError("mobile.sequence.managed.human_mcp_authority_required")
        assert_authority()
        with self._lock:
            catalog, _, _ = self.frozen()
            existing = next((item for item in catalog.entries if item.entry_ref == "android:mcp:" + payload["server_id"]), None)
            if type(existing) is ManagedMCPEntry and existing.credential_ref is not None:
                raise PermissionError("mobile.sequence.managed.native_credential_route_requires_management")
            return self._save(payload, authority=authority, mutation_allowed=mutation_allowed,
                readback=lambda: self._authored_mcp_readback(payload["server_id"]), recheck=assert_authority)

    def _authored_mcp_readback(self, server_id):
        catalog, revision, rows = self.frozen()
        entry = next((item for item in catalog.entries if item.entry_ref == "android:mcp:" + server_id), None)
        if type(entry) is not ManagedMCPEntry or entry.entry_ref not in rows:
            raise RuntimeError("mobile.sequence.managed.mcp_readback_missing")
        projection = rows[entry.entry_ref]["projection"]
        return {"entry_ref": entry.entry_ref, "server_ref": entry.server_ref,
            "configuration_sha256": entry.configuration_sha256, "enabled": entry.desired_enabled,
            "revision": revision, "catalog_revision": catalog.catalog_revision,
            "catalog_receipt_ref": rows[entry.entry_ref]["approval"]["catalog_receipt_ref"],
            "interfaces": [{"interface_ref": "android.mcp." + canonical_sha256([
                entry.model_dump(mode="json"), tool.managed_tool_ref])[:32],
                "version": canonical_sha256([entry.model_dump(mode="json"), projection])[:16],
                "managed_tool_ref": tool.managed_tool_ref} for tool in entry.tools],
            "registration_state": "activation_pending", "network_performed": False,
            "restart_required": False}

    def _authored_skill_readback(self, skill_id):
        catalog, revision, rows = self.frozen()
        entry = next((item for item in catalog.entries if item.entry_ref == "android:skill:" + skill_id), None)
        if type(entry) is not ManagedSkillEntry or entry.entry_ref not in rows:
            raise RuntimeError("mobile.sequence.managed.skill_readback_missing")
        return {"entry_ref": entry.entry_ref, "skill_ref": entry.skill_ref,
            "interface_ref": _skill_interface_ref(entry.skill_ref, entry.content_sha256, rows[entry.entry_ref]["projection"],
                display_name=entry.display_name, description=entry.description),
            "content_sha256": entry.content_sha256, "enabled": entry.desired_enabled,
            "revision": revision, "catalog_revision": catalog.catalog_revision,
            "catalog_receipt_ref": rows[entry.entry_ref]["approval"]["catalog_receipt_ref"],
            "registration_state": "activation_pending", "restart_required": False}

    @staticmethod
    def _skill_mutation(payload):
        """Validate inert Skill material; no catalog, authority or I/O access."""
        allowed = {"operation", "expected_revision", "request_id", "skill_id", "enabled", "display_name",
            "description", "content", "input_schema", "argument_bindings", "descriptor_refs",
            "output_schema", "result_format", "timeout_seconds"}
        if set(payload) - allowed or type(payload.get("enabled", False)) is not bool:
            raise ValueError("mobile.sequence.managed.skill_settings_invalid")
        skill_id = _identifier(payload["skill_id"])
        projection = {"input_schema": _schema(payload["input_schema"]),
            "argument_bindings": _copy(payload["argument_bindings"]),
            "descriptor_refs": sorted(set(payload.get("descriptor_refs", []))),
            "output_schema": _schema(payload.get("output_schema", _REPORT_SCHEMA)),
            "result_format": payload.get("result_format", "report"), "timeout_seconds": payload.get("timeout_seconds", 60)}
        if (projection["result_format"] not in {"report", "json"}
                or type(projection["timeout_seconds"]) not in {int, float} or not .1 <= projection["timeout_seconds"] <= 180
                or len(payload["content"].encode("utf-8")) > 32768
                or len(projection["descriptor_refs"]) > 64
                or not isinstance(projection["argument_bindings"], dict)
                or set(projection["argument_bindings"]) != set(projection["input_schema"].get("properties", {}))
                or projection["result_format"] == "report" and projection["output_schema"] != _REPORT_SCHEMA):
            raise ValueError("mobile.sequence.managed.skill_result_contract_invalid")
        preflight_card = ProtocolInterfaceCard(kind=ProtocolInterfaceKind.SKILL, ref_id="android.skill.settings_preflight",
            display_name=payload["display_name"], description=payload["description"], version="1.0.0",
            input_schema=projection["input_schema"], output_schema=projection["output_schema"])
        MobileSequenceManagedNodes._spec(preflight_card, ProtocolNodeType.SKILL,
            projection["argument_bindings"], projection["timeout_seconds"])
        mutation = PutSkillMutation(entry_ref="android:skill:" + skill_id, desired_enabled=payload.get("enabled", False),
            skill_ref="android:skill-source:" + skill_id, display_name=payload["display_name"],
            description=payload["description"], content_utf8=payload["content"])
        return projection, mutation

    @staticmethod
    def _mcp_mutation(payload):
        """Validate an inert route with the existing native MCP contract."""
        allowed = {"operation", "expected_revision", "request_id", "server_id", "enabled", "endpoint",
            "tools", "credential_ref", "max_result_bytes", "display_name"}
        if not isinstance(payload, dict) or set(payload) - allowed or type(payload.get("enabled", False)) is not bool:
            raise ValueError("mobile.sequence.managed.mcp_settings_invalid")
        server = _identifier(payload["server_id"])
        credential = payload.get("credential_ref")
        if credential is not None and credential != MobileManagedNodeSettings.credential_ref(server):
            raise PermissionError("mobile.sequence.managed.service_credential_only")
        tools, names = [], []
        if not isinstance(payload["tools"], list) or not 1 <= len(payload["tools"]) <= 64:
            raise ValueError("mobile.sequence.managed.mcp_tools_invalid")
        for item in payload["tools"]:
            if (not isinstance(item, dict) or set(item) - {
                    "name", "display_name", "description", "input_schema", "output_schema", "timeout_ms"}):
                raise ValueError("mobile.sequence.managed.mcp_tool_settings_invalid")
            name = item["name"]
            if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", name):
                raise ValueError("mobile.sequence.managed.mcp_tool_name_invalid")
            ref = "android:mcp-tool:" + server + ":" + name
            names.append((ref, name))
            tools.append(ManagedMCPToolDeclaration(managed_tool_ref=ref,
                display_name=item.get("display_name", name), description=item["description"],
                input_schema=_schema(item["input_schema"]), output_schema=_schema(item.get("output_schema", {"type": "object"})),
                timeout_ms=item.get("timeout_ms", 30000)))
        names.sort()
        tools.sort(key=lambda item: item.managed_tool_ref)
        projection = {"endpoint": payload["endpoint"], "tool_names": [list(item) for item in names],
            "max_result_bytes": payload.get("max_result_bytes", 131072), "credential_ref": credential}
        entry = ManagedMCPEntry(entry_ref="android:mcp:" + server, desired_enabled=payload.get("enabled", False),
            server_ref="android:mcp-server:" + server, managed_connection_ref="android:mcp-connection:" + server,
            credential_ref=credential, configuration_ref="android:mcp-config:" + server,
            configuration_sha256=canonical_sha256(projection), tools=tuple(tools))
        MobileMcpConnection(entry, projection["endpoint"], tuple(names), projection["max_result_bytes"])
        display_name = payload.get("display_name", server)
        if not isinstance(display_name, str) or not 1 <= len(display_name) <= 128:
            raise ValueError("mobile.sequence.managed.display_name_invalid")
        projection["display_name"] = display_name
        return projection, PutMCPMutation(entry=entry)

    def _save(self, payload, *, authority, mutation_allowed, readback, recheck=None):
        if not isinstance(payload, dict) or not {"operation", "expected_revision", "request_id"} <= set(payload):
            raise ValueError("mobile.sequence.managed.management_request_invalid")
        request_id = _identifier(payload["request_id"])
        request_sha = canonical_sha256(payload)
        with self._lock:
            with self.host.database.transaction(write=False) as db:
                prior = db.execute("SELECT request_sha256 FROM mobile_beichen_sequence_managed_requests WHERE request_id=?", (request_id,)).fetchone()
            if prior is not None:
                if prior[0] != request_sha:
                    raise PermissionError("mobile.sequence.managed.request_id_reused")
                return readback()
            catalog, revision, rows = self.frozen()
            if type(payload["expected_revision"]) is not int or payload["expected_revision"] != revision:
                raise ValueError("mobile.sequence.managed.revision_conflict")
            if mutation_allowed() is not True:
                raise RuntimeError("mobile.sequence.managed.active_effects_must_drain")
            operation = payload["operation"]
            projection = None
            if operation == "mcp.put":
                projection, mutation = self._mcp_mutation(payload)
                entry_ref = mutation.entry.entry_ref
            elif operation == "skill.put":
                projection, mutation = self._skill_mutation(payload)
                entry_ref = mutation.entry_ref
                if projection["descriptor_refs"] and (not callable(self.descriptor_refs_provider)
                        or not set(projection["descriptor_refs"]) <= set(self.descriptor_refs_provider())):
                    raise PermissionError("mobile.sequence.managed.skill_tools_not_approved")
            elif operation in {"set_enabled", "remove"}:
                if set(payload) - {"operation", "expected_revision", "request_id", "entry_ref", "enabled"}:
                    raise ValueError("mobile.sequence.managed.management_request_invalid")
                entry_ref = payload["entry_ref"]
                if entry_ref not in rows:
                    raise PermissionError("mobile.sequence.managed.unapproved_entry")
                mutation = RemoveCatalogEntryMutation(entry_ref=entry_ref) if operation == "remove" else (
                    SetCatalogEntryEnabledMutation(entry_ref=entry_ref, desired_enabled=payload["enabled"]))
            else:
                raise ValueError("mobile.sequence.managed.management_operation_invalid")
            digest = catalog_mutation_request_sha256(expected_revision=catalog.catalog_revision, mutation=mutation)
            # Projection and original catalog must agree before runtime admission.
            # A failed cross-store commit never authorizes an incomplete route.
            self.catalog_authority.preflight_mutation(mutation, expected_revision=catalog.catalog_revision,
                command_ref="android:managed-save:" + request_id, request_sha256=digest)
            if recheck is not None:
                recheck()
                if mutation_allowed() is not True:
                    raise RuntimeError("mobile.sequence.managed.active_effects_must_drain")
            try:
                with self.host.database.transaction() as db:
                    changed, receipt, _ = self.catalog_authority.apply_mutation(mutation,
                        expected_revision=catalog.catalog_revision, command_ref="android:managed-save:" + request_id,
                        request_sha256=digest, applied_at_unix_ms=time.time_ns() // 1000000)
                    actual = next((item for item in changed.entries if item.entry_ref == entry_ref), None)
                    if operation == "remove":
                        db.execute("DELETE FROM mobile_beichen_sequence_managed_routes WHERE entry_ref=?", (entry_ref,))
                    else:
                        if projection is None:
                            projection = rows[entry_ref]["projection"]
                        approval = {**authority, "request_id": request_id, "catalog_receipt_ref": receipt.command_ref,
                            "entry_sha256": canonical_sha256(actual.model_dump(mode="json")),
                            "projection_sha256": canonical_sha256(projection)}
                        db.execute("INSERT OR REPLACE INTO mobile_beichen_sequence_managed_routes VALUES (?,?,?)",
                            (entry_ref, _json(projection), _json(approval)))
                    db.execute("UPDATE mobile_beichen_sequence_managed_revision SET revision=revision+1 WHERE singleton=1")
                    db.execute("INSERT INTO mobile_beichen_sequence_managed_requests VALUES (?,?,?)", (request_id, request_sha, revision + 1))
            except Exception as error:
                raise MobileManagedRequestError("mobile.sequence.managed.catalog_commit_unconfirmed", outcome_unknown=True) from error
            try:
                return readback()
            except Exception as error:
                raise MobileManagedRequestError("mobile.sequence.managed.catalog_readback_unconfirmed", outcome_unknown=True) from error


async def _sdk_call(connection, tool, arguments, *, timeout, cancelled, bearer, mark_dispatched,
        network_admission=None):
    import anyio
    import httpx
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    received = 0

    class Stream(httpx.AsyncByteStream):
        def __init__(self, inner):
            self.inner = inner

        async def __aiter__(self):
            nonlocal received
            async for chunk in self.inner:
                received += len(chunk)
                if received > connection.max_result_bytes * 4 + 131072:
                    raise ValueError("mobile.sequence.mcp.response_too_large")
                yield chunk

        async def aclose(self):
            await self.inner.aclose()

    class Transport(httpx.AsyncBaseTransport):
        def __init__(self):
            self.inner = httpx.AsyncHTTPTransport(retries=0, trust_env=False)

        async def handle_async_request(self, request):
            if request.url != httpx.URL(connection.endpoint) or request.method not in {"POST", "GET", "DELETE"}:
                raise PermissionError("mobile.sequence.mcp.endpoint_changed")
            if cancelled():
                raise RuntimeError("mobile.sequence.mcp.cancelled")
            if network_admission is not None:
                network_admission()
            if request.method == "POST" and json.loads(request.content).get("method") == "tools/call":
                mark_dispatched()
            response = await self.inner.handle_async_request(request)
            response.stream = Stream(response.stream)
            return response

        async def aclose(self):
            await self.inner.aclose()

    async def watch(scope):
        while True:
            if cancelled():
                scope.cancel()
                return
            await anyio.sleep(.1)

    result = None
    with anyio.fail_after(timeout):
        async with anyio.create_task_group() as group:
            group.start_soon(watch, group.cancel_scope)
            async with httpx.AsyncClient(transport=Transport(), trust_env=False, follow_redirects=False,
                    timeout=httpx.Timeout(timeout), headers={} if bearer is None else {"Authorization": "Bearer " + bearer}) as client:
                async with streamable_http_client(connection.endpoint, http_client=client) as (read, write, _):
                    async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=timeout)) as session:
                        await session.initialize()
                        tools, cursor = [], None
                        for _ in range(16):
                            page = await session.list_tools() if cursor is None else await session.list_tools(cursor=cursor)
                            tools.extend(page.tools)
                            if len(tools) > 256:
                                raise ValueError("mobile.sequence.mcp.tool_catalog_too_large")
                            cursor = page.nextCursor
                            if cursor is None:
                                break
                        else:
                            raise ValueError("mobile.sequence.mcp.tool_catalog_too_large")
                        if tool is None:
                            result = [{"name": item.name, "description": item.description or item.name,
                                "input_schema": _schema(item.inputSchema),
                                **({"output_schema": _schema(item.outputSchema)} if item.outputSchema is not None else {})}
                                for item in tools]
                            if len({item["name"] for item in result}) != len(result):
                                raise ValueError("mobile.sequence.mcp.tool_catalog_duplicate")
                        else:
                            selected = [item for item in tools if item.name == dict(connection.tool_names)[tool.managed_tool_ref]]
                            if (len(selected) != 1 or selected[0].inputSchema != _thaw_json_containers(tool.input_schema)
                                    or selected[0].outputSchema is not None and selected[0].outputSchema != _thaw_json_containers(tool.output_schema)):
                                raise ValueError("mobile.sequence.mcp.remote_tool_definition_changed")
                            value = await session.call_tool(selected[0].name, arguments)
                            result = _copy(value.model_dump(mode="json", by_alias=True, exclude_none=True))
                        encoded = canonical_json_bytes(result)
                        if len(encoded) > connection.max_result_bytes or bearer and bearer.encode() in encoded:
                            raise ValueError("mobile.sequence.mcp.result_not_releasable")
            group.cancel_scope.cancel()
    if result is None:
        raise RuntimeError("mobile.sequence.mcp.cancelled")
    return result, received


class MobileManagedMcpHost:
    def __init__(self, owner, connection):
        self.owner, self.connection = owner, connection

    def _tool(self, server_ref, configuration_sha256, managed_tool_ref):
        self.owner._live()
        entry = self.connection.entry
        reference = "android.mcp." + canonical_sha256([entry.model_dump(mode="json"), managed_tool_ref])[:32]
        self.owner._entry_live(reference, connection=self.connection)
        if server_ref != entry.server_ref or configuration_sha256 != entry.configuration_sha256:
            raise PermissionError("mobile.sequence.mcp.binding_changed")
        return next(item for item in entry.tools if item.managed_tool_ref == managed_tool_ref)


    def call_tool(self, server_id, tool_name, arguments, *, operation_id, timeout_seconds, cancellation_check):
        entry = self.connection.entry
        if server_id != self.connection.server_id:
            raise PermissionError("mobile.sequence.mcp.server_mismatch")
        refs = [ref for ref, name in self.connection.tool_names if name == tool_name]
        if len(refs) != 1:
            raise PermissionError("mobile.sequence.mcp.tool_not_registered")
        tool = self._tool(entry.server_ref, entry.configuration_sha256, refs[0])
        context = self.owner._sequence_context()
        identity = {"source": "sequence", "run_id": context.run_id, "root_event_id": str(context.root_event.event_id),
            "parent_operation_id": str(context.current_execution_id),
            "operation_id": operation_id,
            "configuration": entry.configuration_sha256, "tool": refs[0], "arguments": _copy(arguments)}
        result = self.owner._physical_call(self.connection, tool, identity, arguments,
            timeout=min(timeout_seconds, tool.timeout_ms / 1000), cancelled=cancellation_check,
            authorization_check=partial(self.owner._sequence_context, expected=context))
        if result["result"] is None:
            if result["dispatched"]:
                from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN, "The approved MCP effect is unknown.")
            raise SequenceOwnerExecutionError("mobile.sequence.mcp.not_executed", status="blocked")
        return result["result"]



class _ManagedSkillService:
    def __init__(self, owner, asset, route, interface_ref):
        self.owner, self.asset, self.route = owner, asset, _copy(route)
        self.interface_ref = interface_ref

    def execute(self, definition, arguments, *, owner_context, operation_id, cancellation_check):
        self.owner._entry_live(self.interface_ref)
        if definition.source_sha256 != self.asset.content_sha256 or definition.instructions != self.asset.content_utf8:
            raise PermissionError("mobile.sequence.skill.asset_changed")
        if self.owner.authorize(owner_context, PERMISSION) is not True:
            raise PermissionError("mobile.sequence.skill.current_run_required")
        return self.owner.llm_owner.execute(instruction=definition.instructions, arguments=arguments,
            owner_context=owner_context, operation_id=operation_id, cancellation_check=cancellation_check,
            timeout_seconds=self.route["timeout_seconds"], output_schema=self.route["output_schema"],
            result_format=self.route["result_format"], capability_ids=self.route["descriptor_refs"])


class MobileSequenceManagedNodes:
    def __init__(self, host, settings, *, credential_resolver=None):
        if type(settings) is not MobileManagedNodeSettings or settings.host is not host:
            raise TypeError("mobile.sequence.managed.beichen_owner_required")
        self.host, self.scope, self.settings = host, host.scope, settings
        self.credential_resolver = credential_resolver
        self._closed, self._lock, self._permits = False, threading.RLock(), threading.local()
        self._active_operations = set()
        self._binding_history = {}
        self._approved_versions = {}
        self._receipt_cleanup_last = {"reviewed": 0, "deleted": 0, "retained": {}, "error": None}
        self.catalog, self.revision, self.rows = settings.frozen()
        self.receipt_path = settings.catalog_authority.root / "beichen_managed_operations.sqlite3"
        with sqlite3.connect(self.receipt_path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS managed_operations (identity_key TEXT PRIMARY KEY, identity_json TEXT NOT NULL, result_json TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS managed_approved_versions (version_ref TEXT PRIMARY KEY, entry_json TEXT NOT NULL, route_json TEXT NOT NULL, content_utf8 TEXT)")
        self.llm_owner = MobileBeichenSequenceLlmOwner(host)
        self._build_bindings()

    def _build_bindings(self):
        hosts, skills, mcps = [], [], []
        versions = {}
        with sqlite3.connect(self.receipt_path) as db:
            for reference, entry_json, route_json, content in db.execute("SELECT * FROM managed_approved_versions"):
                value = json.loads(entry_json)
                entry = (ManagedMCPEntry if value["entry_kind"] == "mcp" else ManagedSkillEntry).model_validate(value)
                row = json.loads(route_json)
                if _approved(entry, row, self.host):
                    versions[reference] = (entry, row, content)
        assets = {item.entry_ref: item for item in self.settings.catalog_authority.skill_assets()}
        for entry in self.catalog.entries:
            row = self.rows.get(entry.entry_ref)
            if not entry.desired_enabled or row is None:
                continue
            if not _approved(entry, row, self.host):
                raise PermissionError("mobile.sequence.managed.configuration_approval_changed")
            content = assets[entry.entry_ref].content_utf8 if isinstance(entry, ManagedSkillEntry) else None
            reference = canonical_sha256([entry.model_dump(mode="json"), row])
            versions[reference] = (entry, row, content)
            with sqlite3.connect(self.receipt_path) as db:
                prior = db.execute("SELECT entry_json,route_json,content_utf8 FROM managed_approved_versions WHERE version_ref=?", (reference,)).fetchone()
                values = (entry.model_dump_json(), _json(row), content)
                if prior is not None and prior != values:
                    raise PermissionError("mobile.sequence.managed.immutable_version_changed")
                db.execute("INSERT OR IGNORE INTO managed_approved_versions VALUES (?,?,?,?)", (reference, *values))
        for entry, row, _ in versions.values():
            if type(entry) is not ManagedMCPEntry:
                continue
            projection = row["projection"]
            connection = MobileMcpConnection(entry, projection["endpoint"],
                tuple(tuple(item) for item in projection["tool_names"]), projection["max_result_bytes"])
            physical = MobileManagedMcpHost(self, connection)
            for tool in entry.tools:
                card = ProtocolInterfaceCard(kind=ProtocolInterfaceKind.MCP,
                    ref_id="android.mcp." + canonical_sha256([entry.model_dump(mode="json"), tool.managed_tool_ref])[:32],
                    display_name=tool.display_name, description=tool.description, source="beichen_managed_catalog",
                    version=canonical_sha256([entry.model_dump(mode="json"), projection])[:16], permission_scope=PERMISSION,
                    input_schema=_copy(tool.input_schema), output_schema=_copy(tool.output_schema))
                arguments = {key: {"context_key": key} for key in card.input_schema.get("properties", {})}
                spec = self._spec(card, ProtocolNodeType.MCP, arguments, tool.timeout_ms / 1000, connection.max_result_bytes)
                binding = self._binding_history.get(card.ref_id)
                if binding is None:
                    binding = TrustedMcpBinding(spec, connection.server_id, dict(connection.tool_names)[tool.managed_tool_ref], physical)
                    self._binding_history[card.ref_id] = binding
                    self._approved_versions[card.ref_id] = (entry, _copy(row))
                if binding not in mcps:
                    mcps.append(binding)
                if binding.service not in hosts:
                    hosts.append(binding.service)
        for entry, row, content in versions.values():
            if type(entry) is not ManagedSkillEntry:
                continue
            asset = ManagedSkillAsset(entry_ref=entry.entry_ref, skill_ref=entry.skill_ref,
                content_sha256=entry.content_sha256, content_utf8=content)
            if hashlib.sha256(content.encode("utf-8")).hexdigest() != entry.content_sha256:
                raise PermissionError("mobile.sequence.skill.immutable_source_changed")
            route = _copy(row["projection"])
            card = ProtocolInterfaceCard(kind=ProtocolInterfaceKind.SKILL,
                ref_id=_skill_interface_ref(asset.skill_ref, asset.content_sha256, route,
                    display_name=entry.display_name, description=entry.description), display_name=entry.display_name,
                description=entry.description, source="beichen_managed_catalog",
                version=canonical_sha256([entry.model_dump(mode="json"), route])[:16],
                permission_scope=PERMISSION, input_schema=route["input_schema"], output_schema=route["output_schema"])
            binding = self._binding_history.get(card.ref_id)
            if binding is None:
                definition = SkillDefinition.from_published_bytes(asset.content_utf8.encode("utf-8"), card, source_sha256=asset.content_sha256)
                spec = self._spec(card, ProtocolNodeType.SKILL, route["argument_bindings"], route["timeout_seconds"])
                binding = TrustedSkillBinding(spec, definition, _ManagedSkillService(self, asset, route, card.ref_id))
                self._binding_history[card.ref_id] = binding
                self._approved_versions[card.ref_id] = (entry, _copy(row))
            if binding not in skills:
                skills.append(binding)
        self.mcp_hosts = tuple(hosts)
        self.owner_bindings = SequenceOwnerBindings(skills=tuple(skills), mcps=tuple(mcps), authorize=self.authorize)

    def health(self):
        with self._lock:
            return {"active_owner_leases": len(self._active_operations) + self.llm_owner.health()["active_owner_leases"]}

    def refresh(self):
        """A CAS head changes only after genuine author settlement and idle publication."""
        with self._lock:
            self.host.governance.authorize(self.scope, action="mobile.sequence.managed.read")
            if self._closed or self.host.scope != self.scope:
                raise PermissionError("mobile.sequence.managed.owner_revoked")
            current = self.settings.frozen()
            if current == (self.catalog, self.revision, self.rows):
                return {"activated": True, "revision": self.revision}
            if self.health()["active_owner_leases"]:
                return {"activated": False, "reason": "physical_owner_active"}
            with sqlite3.connect(self.receipt_path) as db:
                receipts = db.execute("SELECT result_json FROM managed_operations").fetchall()
            if any(not (value := json.loads(row[0])).get("settled") or (
                    value.get("dispatched") and value.get("result") is None) for row in receipts):
                return {"activated": False, "reason": "prior_effect_unknown"}
            if self.llm_owner.has_unresolved():
                return {"activated": False, "reason": "prior_model_effect_unknown"}
            if any(item.desired_enabled and not _approved(item, current[2].get(item.entry_ref), self.host)
                    for item in current[0].entries):
                return {"activated": False, "reason": "author_execution_not_settled"}
            before = (self.catalog, self.revision, self.rows, self.owner_bindings, self.mcp_hosts,
                dict(self._binding_history), dict(self._approved_versions))
            self.catalog, self.revision, self.rows = current
            try:
                self._build_bindings()
                from mobile_sequence import refresh_managed_bindings
                refresh_managed_bindings(self.host.app, self.owner_bindings)
            except Exception:
                (self.catalog, self.revision, self.rows, self.owner_bindings, self.mcp_hosts,
                    self._binding_history, self._approved_versions) = before
                return {"activated": False, "reason": "publication_boundary_unavailable"}
            return {"activated": True, "revision": self.revision}

    def tool_binding_catalog(self):
        with self._lock:
            self.refresh()
            try:
                catalog, _, rows = self._live()
            except PermissionError:
                # A deferred publication must not disclose the retired head.
                return []
            entries = {entry.entry_ref: entry for entry in catalog.entries}
            result = []
            for item in (*self.owner_bindings.skills, *self.owner_bindings.mcps):
                reference = item.spec.pin.interface_ref_id
                try:
                    binding, original, proof = self._approved_binding(reference)
                    connection = binding.service.connection if isinstance(binding, TrustedMcpBinding) else None
                    self._check_current_binding(reference, binding, original, proof,
                        entries.get(original.entry_ref), rows.get(original.entry_ref), connection=connection)
                except PermissionError:
                    continue
                binding = self._tool_binding_contract(binding, connection=connection)
                result.append({"owner_ref": binding.owner_ref, "owner_version": binding.owner_version,
                    "input_schema": binding.input_schema, "output_schema": binding.output_schema,
                    "side_effect": binding.side_effect.value, "canonical_action_ref": binding.canonical_action_ref,
                    "access_profile": binding.access_profile.value, "description": binding.description,
                    "public_metadata": binding.public_metadata})
            self.host.governance.authorize(self.scope, action="mobile.sequence.managed.read")
            return result

    def resolve_tool_binding(self, owner_ref):
        self.refresh()
        self._live()
        binding = self._binding_history.get(owner_ref)
        if binding is None:
            return None
        connection = binding.service.connection if isinstance(binding, TrustedMcpBinding) else None
        binding = self._entry_live(owner_ref, connection=connection)
        return self._tool_binding_contract(binding, connection=connection)

    def _tool_binding_contract(self, binding, *, connection):
        card = binding.spec.card()
        owner_ref = card.ref_id
        output_schema, owner_version = _copy(card.output_schema), card.version
        if isinstance(binding, TrustedMcpBinding):
            output_schema = {"type": "object", "properties": {
                "mcp_is_error": {"type": "boolean", "const": False},
                "mcp_content": {"type": "array", "items": {"type": "object"}},
                "mcp_structured": _copy(card.output_schema), "mcp_meta": {"type": "object"}},
                "required": ["mcp_is_error", "mcp_content", "mcp_structured"], "additionalProperties": False}
            owner_version = canonical_sha256({"source_version": card.version, "output_schema": output_schema})[:16]
        def execute(arguments, context, operation_id, cancellation_check):
            from jsonschema import Draft202012Validator
            self._entry_live(owner_ref, connection=connection)
            if not self.authorize(context, PERMISSION):
                raise PermissionError("mobile.sequence.managed.current_run_required")
            Draft202012Validator(card.input_schema).validate(arguments)
            if context.begin_effect() is not None or cancellation_check():
                raise SequenceOwnerExecutionError("mobile.sequence.managed.cancelled_before_dispatch", status="blocked")
            if isinstance(binding, TrustedSkillBinding):
                output = binding.service.execute(binding.definition, arguments, owner_context=context,
                    operation_id=operation_id, cancellation_check=cancellation_check)
                return CapabilityHandlerResult(output=output,
                    effect_receipt=self.llm_owner.effect_receipt(context, operation_id, output))
            raw = binding.service.call_tool(binding.server_id, binding.tool_name, arguments,
                operation_id=operation_id, timeout_seconds=binding.spec.timeout_seconds,
                cancellation_check=cancellation_check)
            if raw.get("isError", False):
                raise SequenceOwnerExecutionError("mobile.sequence.mcp.tool_failed", status="failed")
            result = mcp_public_output(binding, raw)
            Draft202012Validator(output_schema).validate(result)
            entry = connection.entry
            managed_ref = next(ref for ref, name in connection.tool_names if name == binding.tool_name)
            identity = {"source": "sequence", "run_id": context.run_id, "root_event_id": str(context.root_event.event_id),
                "parent_operation_id": str(context.current_execution_id), "operation_id": operation_id,
                "configuration": entry.configuration_sha256, "tool": managed_ref, "arguments": _copy(arguments)}
            receipt = self._lookup(identity)
            if receipt is None or not receipt["settled"] or receipt["result"] != raw:
                from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN, "The MCP result has no durable owner settlement.")
            key = self._operation_key(identity)
            return CapabilityHandlerResult(output=_copy(result), effect_receipt=ToolEffectReceipt(
                receipt_id="managed-mcp:" + key, owner_id=AUTHORITY, effect_identity="mcp:" + key,
                committed_at=datetime.fromtimestamp(receipt["completed_ms"] / 1000, tz=timezone.utc),
                result_ref="beichen_managed_operations:" + key, result_hash=canonical_json_hash(result)))
        return ManagedToolBinding(owner_ref=card.ref_id, owner_version=owner_version,
            input_schema=_copy(card.input_schema), output_schema=_copy(output_schema),
            side_effect=CapabilitySideEffect.EXTERNAL, canonical_action_ref=None,
            access_profile=CapabilityAccessProfile.EFFECTFUL, execute=execute,
            description=card.description, public_metadata={"kind": card.kind.value,
                "ref": card.ref_id, "version": owner_version})

    def skill_authoring_source(self, owner_ref, owner_version):
        """Read one exact current Skill under the existing identity/approval checks."""
        with self._lock:
            binding = self._entry_live(owner_ref)
            if not isinstance(binding, TrustedSkillBinding) or binding.spec.card().version != owner_version:
                raise PermissionError("mobile.sequence.skill.exact_source_version_required")
            original, original_row = self._approved_versions[owner_ref]
            catalog, revision, rows = self.settings.frozen()
            current = next((entry for entry in catalog.entries if entry.entry_ref == original.entry_ref), None)
            if current != original or rows.get(original.entry_ref, {}).get("projection") != original_row["projection"]:
                raise PermissionError("mobile.sequence.skill.source_not_current")
            projection = original_row["projection"]
            # Keep the source separate from CAS/authority metadata. No approval,
            # endpoint, credential or model route is part of Skill material.
            source = {"skill_id": original.entry_ref.removeprefix("android:skill:"),
                "enabled": current.desired_enabled, "display_name": original.display_name,
                "description": original.description, "content": binding.definition.instructions,
                **{key: projection[key] for key in ("input_schema", "argument_bindings", "descriptor_refs",
                    "output_schema", "result_format", "timeout_seconds")}}
            try:
                encoded = _json(source, limit=_SKILL_SOURCE_JSON_LIMIT)
            except (ValueError, TypeError, UnicodeError) as error:
                raise PermissionError("mobile.sequence.skill.source_budget_or_contract_invalid") from error
            self._live()
            return {"authoring_source": json.loads(encoded), "expected_revision": revision,
                "source_content_sha256": original.content_sha256, "source_is_current": True,
                "source_is_authority": False, "source_utf8_bytes": len(encoded.encode("utf-8"))}

    @staticmethod
    def _spec(card, kind, arguments, timeout, max_result_bytes=131072):
        node = ProtocolNode(node_id="registered", node_type=kind, title=card.display_name,
            interface_ref=ProtocolInterfaceRef(kind=card.kind, ref_id=card.ref_id))
        seed = AbilityProtocol(protocol_id="android.managed.registration.r" + canonical_sha256(card.ref_id)[:24],
            protocol_name=card.display_name, description="Trusted owner registration, not a published ability.",
            entry_node=node.node_id, nodes=[node])
        return OwnerBindingSpec.create(seed, node.node_id, card, argument_bindings=arguments,
            owner_id=AUTHORITY, permission_scope=PERMISSION, timeout_seconds=timeout, max_result_bytes=max_result_bytes)

    def _live(self):
        if self._closed or self.host.scope != self.scope:
            raise PermissionError("mobile.sequence.managed.owner_or_configuration_revoked")
        current = self.settings.frozen()
        if current != (self.catalog, self.revision, self.rows):
            raise PermissionError("mobile.sequence.managed.owner_or_configuration_revoked")
        self.host.governance.authorize(self.scope, action="mobile.sequence.managed.read")
        return current

    def _approved_binding(self, interface_ref):
        proof = self._approved_versions.get(interface_ref)
        binding = self._binding_history.get(interface_ref)
        if proof is None or binding is None:
            raise PermissionError("mobile.sequence.managed.version_not_issued")
        original, original_row = proof
        if not _approved(original, original_row, self.host):
            raise PermissionError("mobile.sequence.managed.version_approval_revoked")
        return binding, original, original_row

    def _check_current_binding(self, interface_ref, binding, original, original_row,
                               current, current_row, *, connection):
        if current is None or not current.desired_enabled or not _approved(current, current_row, self.host):
            raise PermissionError("mobile.sequence.managed.source_disabled_or_approval_revoked")
        if isinstance(binding, TrustedSkillBinding):
            expected_ref = _skill_interface_ref(original.skill_ref, original.content_sha256, original_row["projection"],
                display_name=original.display_name, description=original.description)
            if (expected_ref != interface_ref or binding.definition.source_sha256 != original.content_sha256
                    or hashlib.sha256(binding.definition.instructions.encode("utf-8")).hexdigest() != original.content_sha256
                    or binding.spec.card().input_schema != original_row["projection"]["input_schema"]
                    or binding.spec.card().output_schema != original_row["projection"]["output_schema"]):
                raise PermissionError("mobile.sequence.skill.version_material_changed")
        elif connection is None or current != connection.entry or original != connection.entry:
            raise PermissionError("mobile.sequence.mcp.current_destination_changed")

    def _entry_live(self, interface_ref, *, connection=None):
        self._live()
        binding, original, original_row = self._approved_binding(interface_ref)
        catalog, _, rows = self.settings.frozen()
        current = next((item for item in catalog.entries if item.entry_ref == original.entry_ref), None)
        self._check_current_binding(interface_ref, binding, original, original_row,
            current, rows.get(original.entry_ref), connection=connection)
        return binding

    def authorize(self, context, permission_scope):
        if permission_scope != PERMISSION or type(context) is not ToolExecutionContext:
            return False
        self._live()
        record = self.host.trusted_run(context.run_id)
        allowed = record.state.status.value == "running" and record.root_event == context.root_event and context.current_execution_id is not None
        if allowed:
            self._permits.context = context
        return allowed

    def _sequence_context(self, *, expected=None):
        context = getattr(self._permits, "context", None)
        if context is None or expected is not None and context is not expected or not self.authorize(context, PERMISSION):
            raise PermissionError("mobile.sequence.mcp.issued_node_authority_required")
        return context


    @staticmethod
    def _operation_key(identity):
        return canonical_sha256({key: value for key, value in identity.items() if key != "arguments"})

    def _lookup(self, identity):
        with self._lock, sqlite3.connect(self.receipt_path) as db:
            row = db.execute("SELECT identity_json,result_json FROM managed_operations WHERE identity_key=?", (self._operation_key(identity),)).fetchone()
            if row is None:
                return None
            if row[0] != _json(identity):
                raise PermissionError("mobile.sequence.mcp.operation_identity_changed")
            return json.loads(row[1])

    def _require_receipt_space(self):
        try:
            available = shutil.disk_usage(self.receipt_path.parent).free
        except OSError as error:
            raise RuntimeError("mobile.sequence.mcp.receipt_storage_unavailable") from error
        if available < _MIN_RECEIPT_DISK_FREE + _RECEIPT_WRITE_RESERVE:
            raise RuntimeError("mobile.sequence.mcp.receipt_disk_headroom")

    def receipt_storage_status(self):
        self.settings.authorize_management()
        if self._closed or self.scope != self.host.scope:
            raise PermissionError("mobile.sequence.managed.management_scope_revoked")
        with self._lock, sqlite3.connect(self.receipt_path) as db:
            count = db.execute("SELECT COUNT(*) FROM managed_operations").fetchone()[0]
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            reusable = db.execute("PRAGMA freelist_count").fetchone()[0]
            last = _copy(self._receipt_cleanup_last)
        return {"operation_count": count, "allocated_bytes": pages * page_size,
            "reusable_bytes": reusable * page_size, "disk_free_bytes": shutil.disk_usage(self.receipt_path.parent).free,
            "minimum_disk_free_bytes": _MIN_RECEIPT_DISK_FREE, "write_reserve_bytes": _RECEIPT_WRITE_RESERVE,
            "result_json_byte_limit": _RECEIPT_JSON_LIMIT, "lifetime_operation_limit": None,
            "retention": "beichen_seven_day_acknowledged_copies", "last_cleanup": last,
            "sequence_copy_cleanup": "original_run_ack_and_typed_result", "unknown_effects_retained": True}

    def _physical_call(self, connection, tool, identity, arguments, *, timeout, cancelled, authorization_check=None):
        key = self._operation_key(identity)
        with self._lock:
            if key in self._active_operations:
                raise SequenceOwnerExecutionError("mobile.sequence.mcp.operation_active", status="blocked")
            self._active_operations.add(key)
        try:
            return self._physical_call_impl(connection, tool, identity, arguments, timeout=timeout,
                cancelled=cancelled, authorization_check=authorization_check)
        finally:
            with self._lock:
                self._active_operations.discard(key)

    def _physical_call_impl(self, connection, tool, identity, arguments, *, timeout, cancelled, authorization_check=None):
        self._live()
        from jsonschema import Draft202012Validator
        Draft202012Validator(_thaw_json_containers(tool.input_schema)).validate(arguments)
        key = self._operation_key(identity)
        receipt = {"identity": identity, "settled": False, "dispatched": False, "result": None, "error_code": "mobile.sequence.mcp.admission_unresolved",
            "wall_ms": 0, "active_ms": 0, "completed_ms": time.time_ns() // 1000000, "received_bytes": 0}
        with self._lock, sqlite3.connect(self.receipt_path) as db:
            prior = self._lookup(identity)
            if prior is not None:
                return prior
            if not callable(authorization_check):
                raise PermissionError("mobile.sequence.mcp.issued_physical_authority_required")
            authorization_check()
            self._require_receipt_space()
            db.execute("INSERT INTO managed_operations VALUES (?,?,?)", (key, _json(identity), _json(receipt, limit=_RECEIPT_JSON_LIMIT)))

        def persist():
            with self._lock, sqlite3.connect(self.receipt_path) as db:
                db.execute("UPDATE managed_operations SET result_json=? WHERE identity_key=?", (_json(receipt, limit=_RECEIPT_JSON_LIMIT), key))

        def mark_dispatched():
            self._live()
            if cancelled() or receipt["dispatched"]:
                raise RuntimeError("mobile.sequence.mcp.cancelled_or_duplicate_dispatch")
            authorization_check()
            self._require_receipt_space()
            receipt["dispatched"] = True
            persist()

        def network_admission():
            authorization_check()
            reference = "android.mcp." + canonical_sha256([connection.entry.model_dump(mode="json"), tool.managed_tool_ref])[:32]
            self._entry_live(reference, connection=connection)
            self._require_receipt_space()

        started, cpu = time.monotonic_ns(), time.thread_time_ns()
        try:
            if cancelled():
                raise RuntimeError("mobile.sequence.mcp.cancelled_before_dispatch")
            bearer = None
            if connection.entry.credential_ref is not None:
                if not callable(self.credential_resolver):
                    raise PermissionError("mobile.sequence.mcp.credential_authority_missing")
                resolved = self.credential_resolver(connection.entry.credential_ref)
                bearer = resolved.get_secret_value() if hasattr(resolved, "get_secret_value") else resolved
                _bearer(bearer)
            import anyio
            receipt["result"], receipt["received_bytes"] = anyio.run(partial(_sdk_call, connection, tool, arguments,
                timeout=timeout, cancelled=cancelled, bearer=bearer, mark_dispatched=mark_dispatched,
                network_admission=network_admission))
            receipt["error_code"] = None
        except Exception:
            receipt["error_code"] = "mobile.sequence.mcp.effect_unknown" if receipt["dispatched"] else "mobile.sequence.mcp.not_executed"
        receipt.update(settled=True, wall_ms=(time.monotonic_ns() - started) // 1000000,
            active_ms=(time.thread_time_ns() - cpu) // 1000000, completed_ms=time.time_ns() // 1000000)
        persist()
        return receipt


    def _receipt_sequence_proof(self, identity, receipt, now):
        from core.beichen_hub.capabilities.builtins import _protocol_business_value
        from mobile_sequence_activation import MobileSequenceActivationPort
        from mobile_sequence_nodes import MobileMcpOwnerPort

        app = self.host.app
        if app is None or not app.runtime_state._database.started:
            return None, "original_run_owner_unavailable"
        state = app.runtime_state
        run_id = identity.get("run_id")
        record = state.run_repository.get(run_id)
        source = record.root_event.source.metadata.get("beichen_trusted_host_scope")
        if (not is_native_default_run(record, owner_id=self.scope.person_id)
                or not isinstance(source, dict) or source.get("workspace_id") != self.scope.workspace_id
                or str(record.root_event.event_id) != identity.get("root_event_id")):
            return None, "original_run_scope_mismatch"
        cutoff = now - timedelta(days=7)
        if (record.state.status.value != "completed" or record.state.pending_interaction is not None
                or record.execution_lease_id is not None or record.terminal_response_intent is not None):
            return None, "original_run_still_reachable"
        if (record.state.finished_at >= cutoff or type(receipt.get("completed_ms")) is not int
                or receipt["completed_ms"] >= int(cutoff.timestamp() * 1000)):
            return None, "original_retention_window"
        if state.tool_executions.release_blockers_for_runs((run_id,)):
            return None, "original_run_responsibility_open"
        deliveries = state.response_outbox.inspect_run(run_id)
        finals = [item for item in deliveries if item.response.kind.value == "final"]
        if (len(finals) != 1 or any(item.status.value != "delivered" for item in deliveries)
                or finals[0].sent_at is None or finals[0].sent_at >= cutoff):
            return None, "original_run_ack_unavailable"
        port = app.sequence_runtime.node_dispatcher._owner_ports.get(ProtocolNodeType.MCP)
        if type(port) is MobileSequenceActivationPort:
            with port.store.lock:
                delegate, bindings = port.delegate, tuple(port.delegate.bindings)
        elif type(port) is MobileMcpOwnerPort:
            delegate, bindings = port, tuple(port.bindings)
        else:
            return None, "original_node_binding_unavailable"
        if type(delegate) is not MobileMcpOwnerPort:
            return None, "original_node_binding_unavailable"
        repository = state.tool_executions
        rows = repository._database.read_all("SELECT * FROM tool_executions WHERE run_id=? "
            "ORDER BY tool_call_id LIMIT 65", (run_id,))
        if len(rows) > 64 or sum(row["request_bytes"] + (row["result_bytes"] or 0) for row in rows) > _RECEIPT_HISTORY_SCAN_BYTES:
            return None, "original_run_proof_bound"
        for row in rows:
            request = repository._decode_request(row)
            if request.capability_id not in {"beichen.protocol_registry.invoke", "beichen.sequence.run_protocol"}:
                continue
            result = repository._decode_result(row)
            if (request.run_id != run_id or result.run_id != run_id or result.execution_id != request.execution_id
                    or result.tool_call_id != request.tool_call_id or result.status.value != "succeeded"
                    or not isinstance(result.output, dict) or result.output.get("status") != "completed"):
                continue
            invocation = app.sequence_runtime.invocation_journal.read(result.output.get("invocation_id"))
            if (invocation is None or invocation["status"] != "completed"
                    or invocation["parent_operation_id"] != str(request.execution_id)
                    or json.loads(invocation["caller_binding_json"]).get("run_id") != run_id):
                continue
            nodes = json.loads(invocation["node_receipts_json"])
            steps = result.output.get("steps", ())
            if not isinstance(steps, (list, tuple)) or not steps:
                continue
            for node in nodes:
                child = node.get("receipt")
                if (node.get("status") != "child_completed" or not isinstance(child, dict)
                        or child.get("receipt_type") != "sequence_mcp_operation"
                        or child.get("operation_id") != identity.get("operation_id")):
                    continue
                if (child.get("parent_operation_id") != str(request.execution_id)
                        or child.get("protocol_invocation_id") != invocation["invocation_id"]
                        or child.get("status") != "succeeded"
                        or child.get("input_hash") != sequence_canonical_hash(identity["arguments"])
                        or node.get("node_id") != child.get("protocol_node_id")):
                    return None, "original_node_copy_mismatch"
                binding = next((item for item in bindings
                    if item.spec.binding_hash == child.get("binding_hash")
                    and item.spec.pin.protocol_id == child.get("protocol_id")
                    and item.spec.pin.protocol_version == child.get("protocol_version")
                    and item.spec.pin.node_id == node.get("node_id")
                    and item.spec.pin.interface_ref_id == child.get("interface_ref_id")
                    and item.spec.owner_id == child.get("owner_id")
                    and item.server_id == child.get("server_id")
                    and item.tool_name == child.get("mcp_tool_name")
                    and item.service in self.mcp_hosts), None)
                if binding is None:
                    return None, "original_node_binding_unavailable"
                connection = binding.service.connection
                if (connection.entry.configuration_sha256 != identity.get("configuration")
                        or dict(connection.tool_names).get(identity.get("tool")) != binding.tool_name):
                    return None, "original_node_copy_mismatch"
                # Canonical ToolResult stores the original business projection,
                # not a ProtocolRuntimeStep. Reuse both original owner codecs.
                normalized = delegate._output(binding, receipt["result"])
                if (normalized.get("mcp_is_error") is not False
                        or sequence_canonical_hash(normalized) != child.get("result_hash")
                        or not any(isinstance(step, dict) and step.get("status") == "completed"
                            and step.get("output") == _protocol_business_value(normalized) for step in steps)):
                    return None, "original_node_copy_mismatch"
                return run_id, None
        return None, "original_node_copy_unavailable"


    def cleanup_receipts(self, *, now):
        """Conservative bounded cleanup, only after the real Run/child/outbox proof."""
        self._live()
        retained, deleted = {}, 0
        with self._lock, sqlite3.connect(self.receipt_path) as db:
            rows = db.execute("SELECT identity_key,identity_json,result_json FROM managed_operations ORDER BY identity_key LIMIT ?",
                (_RECEIPT_CLEANUP_BATCH,)).fetchall()
            for key, identity_json, result_json in rows:
                identity, result = json.loads(identity_json), json.loads(result_json)
                if not result.get("settled") or result.get("result") is None or result["result"].get("isError", False):
                    reason = "unresolved_or_failed_effect"
                else:
                    _, reason = self._receipt_sequence_proof(identity, result, now)
                if reason is None:
                    db.execute("DELETE FROM managed_operations WHERE identity_key=?", (key,))
                    deleted += 1
                else:
                    retained[reason] = retained.get(reason, 0) + 1
            self._receipt_cleanup_last = {"reviewed": len(rows), "deleted": deleted, "retained": retained, "error": None}
            return _copy(self._receipt_cleanup_last)

    def close(self):
        self._closed = True
        self.llm_owner.close()
