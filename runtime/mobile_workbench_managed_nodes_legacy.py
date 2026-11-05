"""PC-port companion for approved MCP clients and original Skill TaskPorts.

The native core administrator alone approves external connection/credential
routes. Local Skill instructions may also be authored by a genuine Beichen
Run, binding only installed approved descriptors. No authoring or restoration
connects to a server; issued execution must admit every physical call.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import timedelta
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

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.beichen_hub.contracts import (
    AbilityProtocol, ConfirmationGrant, InteractionResponsePayload,
    ProtocolInterfaceCard, ProtocolInterfaceKind, ProtocolInterfaceRef,
    ProtocolNode, ProtocolNodeType, canonical_json_hash,
)
from core.beichen_hub.contracts.sequence_protocol import sequence_canonical_hash
from core.beichen_hub.run_repository import is_native_default_run
from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri
from core.yichen_llm_workbench.v2.budget import BudgetLimitVector, ToolAttemptReservationProfile
from core.yichen_llm_workbench.v2.artifacts import ArtifactEncoding
from core.yichen_llm_workbench.v2.contracts import (
    ArtifactRef, ErrorEnvelope, ToolAttemptState, ToolExecutionDisposition,
    _freeze_json_containers, _thaw_json_containers, canonical_json_bytes, canonical_sha256,
)
from core.yichen_llm_workbench.v2.generated_digests import create_with_digests
from core.yichen_llm_workbench.v2.management_catalog import (
    ManagedCatalogAuthority, ManagedMCPEntry, ManagedMCPToolDeclaration, ManagedSkillEntry, PutMCPMutation,
    PutSkillMutation, RemoveCatalogEntryMutation, SetCatalogEntryEnabledMutation,
    catalog_mutation_request_sha256,
)
from core.yichen_llm_workbench.v2.managed_runtime import (
    ManagedMCPRuntimeBinding, ManagedMCPRuntimeProfileBinding, ManagedMCPRuntimeRegistration,
    ManagedRuntimeMaterializer, ManagedRuntimeVerificationState,
)
from core.yichen_llm_workbench.v2.measurements import (
    BudgetMeasurement, MeasuredBudgetVector, MeasurementProvenance, MeasurementSourceKind,
)
from core.yichen_llm_workbench.v2.standard_port_contracts import (
    StandardTaskCancelResponse, StandardTaskSubmitRequest, StandardTaskSubmitResponse,
    StandardTaskTerminalReportAckResponse, StandardTaskTerminalReportPullResponse,
)
from core.yichen_llm_workbench.v2.task_runtime_ports import CurrentTaskPortService
from core.yichen_llm_workbench.v2.tools.execution_gateway import ToolBackendOutcome
from core.yichen_llm_workbench.v2.task_runtime_tools import CurrentToolBackendRequest
from core.yichen_llm_workbench.v2.tools.descriptors import UnifiedToolDescriptor, ToolSourceKind
from core.yichen_llm_workbench.v2.tools.mcp_adapter import ManagedMCPDescriptorAdapter, ManagedMCPToolSpec
from core.yichen_llm_workbench.v2.tools.skill_policy import SkillDisclosureController
from mobile_sequence_nodes import (
    OwnerBindingSpec, SequenceOwnerBindings, SkillDefinition, TrustedMcpBinding,
    TrustedSkillBinding, _json, _schema,
)


AUTHORITY = "host:yichen.android.managed-mcp.v1"
PERMISSION = "sequence.managed_external"
_RECEIPT_JSON_LIMIT = 524288
_MIN_RECEIPT_DISK_FREE = 64 * 1024 * 1024
_RECEIPT_WRITE_RESERVE = 4 * _RECEIPT_JSON_LIMIT
_RECEIPT_CLEANUP_BATCH = 16
_RECEIPT_HISTORY_SCAN_BYTES = 8 * 1024 * 1024
_REPORT_SCHEMA = {"type": "object", "properties": {
    "result_summary": {"type": "string"}, "artifacts": {"type": "array"}},
    "required": ["result_summary", "artifacts"], "additionalProperties": False}


class MobileManagedRequestError(RuntimeError):
    def __init__(self, code, *, outcome_unknown=False):
        self.code, self.outcome_unknown = code, outcome_unknown
        super().__init__(code)


def _install_mcp_schema_boundary():
    original = UnifiedToolDescriptor.create.__func__
    if getattr(original, "_android_mcp_schema_boundary", False):
        return
    def create(cls, **values):
        if values.get("origin") is not None and values["origin"].source_kind is ToolSourceKind.MCP:
            values = {**values, "input_schema": _thaw_json_containers(values["input_schema"]),
                "output_schema": _thaw_json_containers(values["output_schema"])}
        return original(cls, **values)
    create._android_mcp_schema_boundary = True
    # The original MCP adapter passes nested frozen containers to jsonschema's
    # plain-JSON metaschema validator. Keep its validation and semantic digest.
    UnifiedToolDescriptor.create = classmethod(create)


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
            db.execute("CREATE TABLE IF NOT EXISTS mobile_sequence_managed_routes (entry_ref TEXT PRIMARY KEY, projection_json TEXT NOT NULL, approval_json TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS mobile_sequence_managed_revision (singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO mobile_sequence_managed_revision VALUES (1,1)")
            db.execute("CREATE TABLE IF NOT EXISTS mobile_sequence_managed_requests (request_id TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL, revision INTEGER NOT NULL)")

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
        self.host.governance.authorize(self.scope, action="workbench.call")
        with self._lock, self.host.database.transaction(write=False) as db:
            revision = db.execute("SELECT revision FROM mobile_sequence_managed_revision WHERE singleton=1").fetchone()[0]
            rows = {row["entry_ref"]: {"projection": json.loads(row["projection_json"]),
                "approval": json.loads(row["approval_json"])} for row in db.execute("SELECT * FROM mobile_sequence_managed_routes")}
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
        self.host.governance.authorize(self.scope, action="workbench.call")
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

    def _authored_skill_readback(self, skill_id):
        catalog, revision, rows = self.frozen()
        entry = next((item for item in catalog.entries if item.entry_ref == "android:skill:" + skill_id), None)
        if type(entry) is not ManagedSkillEntry or entry.entry_ref not in rows:
            raise RuntimeError("mobile.sequence.managed.skill_readback_missing")
        return {"entry_ref": entry.entry_ref, "skill_ref": entry.skill_ref,
            "interface_ref": "android.skill." + canonical_sha256(entry.skill_ref)[:32],
            "content_sha256": entry.content_sha256, "enabled": entry.desired_enabled,
            "revision": revision, "catalog_revision": catalog.catalog_revision,
            "catalog_receipt_ref": rows[entry.entry_ref]["approval"]["catalog_receipt_ref"],
            "registration_state": "saved_pending_restart", "restart_required": True}

    def _save(self, payload, *, authority, mutation_allowed, readback, recheck=None):
        if not isinstance(payload, dict) or not {"operation", "expected_revision", "request_id"} <= set(payload):
            raise ValueError("mobile.sequence.managed.management_request_invalid")
        request_id = _identifier(payload["request_id"])
        request_sha = canonical_sha256(payload)
        with self._lock:
            with self.host.database.transaction(write=False) as db:
                prior = db.execute("SELECT request_sha256 FROM mobile_sequence_managed_requests WHERE request_id=?", (request_id,)).fetchone()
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
                allowed = {"operation", "expected_revision", "request_id", "server_id", "enabled", "endpoint",
                    "tools", "credential_ref", "max_result_bytes", "display_name"}
                if set(payload) - allowed or type(payload.get("enabled", False)) is not bool:
                    raise ValueError("mobile.sequence.managed.mcp_settings_invalid")
                server = _identifier(payload["server_id"])
                credential = payload.get("credential_ref")
                if credential is not None and credential != self.credential_ref(server):
                    raise PermissionError("mobile.sequence.managed.service_credential_only")
                tools, names = [], []
                if not isinstance(payload["tools"], list) or not 1 <= len(payload["tools"]) <= 64:
                    raise ValueError("mobile.sequence.managed.mcp_tools_invalid")
                for item in payload["tools"]:
                    if set(item) - {"name", "display_name", "description", "input_schema", "output_schema", "timeout_ms"}:
                        raise ValueError("mobile.sequence.managed.mcp_tool_settings_invalid")
                    name = item["name"]
                    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", name):
                        raise ValueError("mobile.sequence.managed.mcp_tool_name_invalid")
                    ref = "android:mcp-tool:" + server + ":" + name
                    names.append((ref, name))
                    tools.append(ManagedMCPToolDeclaration(managed_tool_ref=ref,
                        display_name=item.get("display_name", name), description=item["description"],
                        input_schema=_schema(item["input_schema"]), output_schema=_schema(item.get("output_schema", {"type": "object"})),
                        timeout_ms=item.get("timeout_ms", 30000)))
                names.sort()
                tools.sort(key=lambda item: item.managed_tool_ref)
                entry_ref = "android:mcp:" + server
                projection = {"endpoint": payload["endpoint"], "tool_names": [list(item) for item in names],
                    "max_result_bytes": payload.get("max_result_bytes", 131072), "credential_ref": credential}
                entry = ManagedMCPEntry(entry_ref=entry_ref, desired_enabled=payload.get("enabled", False),
                    server_ref="android:mcp-server:" + server, managed_connection_ref="android:mcp-connection:" + server,
                    credential_ref=credential, configuration_ref="android:mcp-config:" + server,
                    configuration_sha256=canonical_sha256(projection), tools=tuple(tools))
                MobileMcpConnection(entry, projection["endpoint"], tuple(names), projection["max_result_bytes"])
                display_name = payload.get("display_name", server)
                if not isinstance(display_name, str) or not 1 <= len(display_name) <= 128:
                    raise ValueError("mobile.sequence.managed.display_name_invalid")
                projection["display_name"] = display_name
                mutation = PutMCPMutation(entry=entry)
            elif operation == "skill.put":
                allowed = {"operation", "expected_revision", "request_id", "skill_id", "enabled", "display_name",
                    "description", "content", "input_schema", "argument_bindings", "descriptor_refs",
                    "output_schema", "result_format", "timeout_seconds"}
                if set(payload) - allowed or type(payload.get("enabled", False)) is not bool:
                    raise ValueError("mobile.sequence.managed.skill_settings_invalid")
                skill_id = _identifier(payload["skill_id"])
                entry_ref = "android:skill:" + skill_id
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
                if projection["descriptor_refs"] and (not callable(self.descriptor_refs_provider)
                        or not set(projection["descriptor_refs"]) <= set(self.descriptor_refs_provider())):
                    raise PermissionError("mobile.sequence.managed.skill_tools_not_approved")
                preflight_card = ProtocolInterfaceCard(kind=ProtocolInterfaceKind.SKILL, ref_id="android.skill.settings_preflight",
                    display_name=payload["display_name"], description=payload["description"], version="1.0.0",
                    input_schema=projection["input_schema"], output_schema=projection["output_schema"])
                MobileSequenceManagedNodes._spec(preflight_card, ProtocolNodeType.SKILL,
                    projection["argument_bindings"], projection["timeout_seconds"])
                mutation = PutSkillMutation(entry_ref=entry_ref, desired_enabled=payload.get("enabled", False),
                    skill_ref="android:skill-source:" + skill_id, display_name=payload["display_name"],
                    description=payload["description"], content_utf8=payload["content"])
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
                        db.execute("DELETE FROM mobile_sequence_managed_routes WHERE entry_ref=?", (entry_ref,))
                    else:
                        if projection is None:
                            projection = rows[entry_ref]["projection"]
                        approval = {**authority, "request_id": request_id, "catalog_receipt_ref": receipt.command_ref,
                            "entry_sha256": canonical_sha256(actual.model_dump(mode="json")),
                            "projection_sha256": canonical_sha256(projection)}
                        db.execute("INSERT OR REPLACE INTO mobile_sequence_managed_routes VALUES (?,?,?)",
                            (entry_ref, _json(projection), _json(approval)))
                    db.execute("UPDATE mobile_sequence_managed_revision SET revision=revision+1 WHERE singleton=1")
                    db.execute("INSERT INTO mobile_sequence_managed_requests VALUES (?,?,?)", (request_id, request_sha, revision + 1))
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
        self.profiles = ()
        self.checked_ms = time.time_ns() // 1000000

    def _tool(self, server_ref, configuration_sha256, managed_tool_ref):
        self.owner._live()
        entry = self.connection.entry
        if server_ref != entry.server_ref or configuration_sha256 != entry.configuration_sha256:
            raise PermissionError("mobile.sequence.mcp.binding_changed")
        return next(item for item in entry.tools if item.managed_tool_ref == managed_tool_ref)

    def spec(self, tool):
        entry = self.connection.entry
        return ManagedMCPToolSpec.create(server_ref=entry.server_ref, server_configuration_sha256=entry.configuration_sha256,
            managed_tool_ref=tool.managed_tool_ref, display_name=tool.display_name, description=tool.description,
            input_schema=tool.input_schema, output_schema=tool.output_schema, execution_authority_ref=AUTHORITY,
            permission_authority_ref=AUTHORITY, permission_refs=(PERMISSION,),
            authorization_policy_ref="android:core-approved-managed-catalog.v1", sandbox_policy_ref="android:no-process-or-resource-read.v1",
            network_policy_ref="android:exact-managed-endpoint.v1", credential_authority_ref=entry.credential_ref,
            managed_asset_refs=(), required_capability_refs=tool.required_capability_refs,
            timeout_ms=tool.timeout_ms, healthy=True, checked_at_unix_ms=self.checked_ms)

    def describe_managed_mcp_runtime(self, *, server_ref, managed_connection_ref, configuration_ref):
        entry = self.connection.entry
        if (server_ref, managed_connection_ref, configuration_ref) != (entry.server_ref, entry.managed_connection_ref, entry.configuration_ref):
            raise PermissionError("mobile.sequence.mcp.configuration_mismatch")
        return ManagedMCPRuntimeBinding.create(server_ref=entry.server_ref,
            managed_connection_ref=entry.managed_connection_ref, credential_ref=entry.credential_ref,
            configuration_ref=entry.configuration_ref, configuration_sha256=entry.configuration_sha256,
            execution_authority_ref=AUTHORITY, permission_authority_ref=AUTHORITY, permission_refs=(PERMISSION,),
            authorization_policy_ref="android:core-approved-managed-catalog.v1", sandbox_policy_ref="android:no-process-or-resource-read.v1",
            network_policy_ref="android:exact-managed-endpoint.v1", managed_asset_refs=(),
            profile_bindings=tuple(ManagedMCPRuntimeProfileBinding(managed_tool_ref=tool.managed_tool_ref,
                profile_ref=profile.profile_ref, profile_sha256=profile.profile_sha256) for tool, profile in zip(entry.tools, self.profiles, strict=True)),
            v2_attempt_protocol=True, request_bound_control=True, stable_idempotency=True,
            measured_usage=True, measurement_provenance=True, caller_identity_binding=True, checked_at_unix_ms=self.checked_ms)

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
            "operation_id": operation_id,
            "configuration": entry.configuration_sha256, "tool": refs[0], "arguments": _copy(arguments)}
        result = self.owner._physical_call(self.connection, tool, identity, arguments,
            timeout=min(timeout_seconds, tool.timeout_ms / 1000), cancelled=cancellation_check,
            authorization_check=partial(self.owner._sequence_context, expected=context))
        if result["result"] is None:
            raise RuntimeError("mobile.sequence.mcp.effect_unknown" if result["dispatched"] else "mobile.sequence.mcp.not_executed")
        return result["result"]

    def query_managed_tool(self, *, server_ref, configuration_sha256, managed_tool_ref, attempt_ref, idempotency_key, control):
        tool = self._tool(server_ref, configuration_sha256, managed_tool_ref)
        with self.owner._workbench_authority(control, observation=True) as request:
            if request.attempt_ref != attempt_ref or request.idempotency_key != idempotency_key:
                raise PermissionError("mobile.sequence.mcp.attempt_mismatch")
            result = self.owner._lookup(self._identity(request, configuration_sha256, managed_tool_ref))
            return None if result is None else self._outcome(request, result, tool=tool)

    reconcile_managed_tool = query_managed_tool

    def execute_managed_tool(self, *, server_ref, configuration_sha256, managed_tool_ref, request, control):
        tool = self._tool(server_ref, configuration_sha256, managed_tool_ref)
        control.assert_request(request)
        with self.owner._workbench_authority(control, observation=False) as current:
            if current is not request:
                raise PermissionError("mobile.sequence.mcp.request_not_current")
        result = self.owner._physical_call(self.connection, tool, self._identity(request, configuration_sha256, managed_tool_ref),
            _thaw_json_containers(request.arguments), timeout=min(tool.timeout_ms, control.remaining_timeout_ms()) / 1000,
            cancelled=control.is_cancelled,
            authorization_check=partial(control.assert_current_authority, allow_observation=False))
        return self._outcome(request, result, tool=tool)

    @staticmethod
    def _identity(request, configuration, tool):
        return {"source": "workbench", "execution_id": request.execution_id, "generation": request.generation,
            "step_id": request.step_id, "attempt_ref": request.attempt_ref, "idempotency_key": request.idempotency_key,
            "configuration": configuration, "tool": tool, "arguments": _thaw_json_containers(request.arguments)}

    @staticmethod
    def _outcome(request, result, *, tool=None):
        known = result["settled"] and (result["result"] is not None or not result["dispatched"])
        executed = result["result"] is not None and known
        failed = result["result"] is None or result["result"].get("isError", False)
        error_code = result["error_code"]
        if executed and tool is not None:
            from jsonschema import Draft202012Validator
            if not Draft202012Validator(_thaw_json_containers(tool.output_schema)).is_valid(result["result"].get("structuredContent", {})):
                failed, error_code = True, "mobile.sequence.mcp.output_schema_invalid"
        receipt = "android-mcp:" + canonical_sha256([request.attempt_ref, result["identity"]])
        payload = result["result"] if executed else {"error_code": result["error_code"]}
        usage = MeasuredBudgetVector.from_framework_usage(wall_time_ms=result["wall_ms"], active_time_ms=result["active_ms"],
            tool_cost_units=int(result["dispatched"]), artifact_bytes=0,
            step_working_set_bytes=len(canonical_json_bytes(request.arguments)) + len(canonical_json_bytes(payload)))
        if not known:
            usage = usage.model_copy(update={"step_working_set_bytes": BudgetMeasurement.unknown()})
        provenance = create_with_digests(MeasurementProvenance, digest_fields=("provenance_sha256",),
            authority_ref=AUTHORITY, source_kind=MeasurementSourceKind.MCP_RECEIPT, source_receipt_ref=receipt,
            source_receipt_sha256=canonical_sha256(result), attempt_ref=request.attempt_ref, generation=request.generation,
            method_ref="android:bounded-streamable-http-rpc.v1", measured_at_unix_ms=result["completed_ms"])
        return ToolBackendOutcome.create(attempt_ref=request.attempt_ref, result_ref=receipt,
            state=ToolAttemptState.OUTCOME_UNKNOWN if not known else ToolAttemptState.FAILED if failed else ToolAttemptState.SUCCEEDED,
            disposition=ToolExecutionDisposition.OUTCOME_UNKNOWN if not known else ToolExecutionDisposition.EXECUTED_WITH_EFFECT if executed else ToolExecutionDisposition.NOT_EXECUTED,
            executed=executed if known else None, effect=executed if known else None, effect_ref=receipt if executed else None,
            outcome_known=known, retryable=False, receipt_ref=receipt if executed or not known else None,
            responsibility_receipt_ref=None if known else receipt,
            measurement_responsibility_receipt_ref=None if known else receipt, payload=payload,
            media_type="application/json", encoding=ArtifactEncoding.CANONICAL_JSON, cumulative_usage=usage, measurement_provenance=(provenance,),
            error=ErrorEnvelope(code=error_code or "mobile.sequence.mcp.tool_error", message="Managed MCP did not return a confirmed success.", retryable=False, details={}) if failed else None,
            completed_at_unix_ms=result["completed_ms"])


class _ManagedSkillService:
    def __init__(self, owner, asset, route):
        self.owner, self.asset, self.route = owner, asset, route

    def execute(self, definition, arguments, *, owner_context, operation_id, cancellation_check):
        self.owner._live()
        if definition.source_sha256 != self.asset.content_sha256 or definition.instructions != self.asset.content_utf8:
            raise PermissionError("mobile.sequence.skill.asset_changed")
        workbench, route = self.owner.workbench_getter(), self.route
        call = lambda payload: workbench.call_sequence_skill(route["caller"], owner_context.run_id, payload)
        token = "sequence-skill:" + operation_id
        submit = StandardTaskSubmitRequest.model_validate_json(_json({"schema_version": "2.0", "operation": "llm.task.submit",
            "task_port_ref": route["task_port_ref"], "caller_idempotency_key": token, "external_task_ref": token,
            "goal": definition.instructions, "acceptance_contract": {"summary": "Complete the exact managed Skill.",
                "criteria": ["Use only the Skill's frozen TaskPort tools.", "Return JSON matching the declared output schema."
                    if route["result_format"] == "json" else "Return the original task summary and artifacts."]},
            "context": {"skill_ref": self.asset.skill_ref, "skill_source_sha256": self.asset.content_sha256,
                "output_schema": route["output_schema"]}, "business_input": arguments}))
        submitted = StandardTaskSubmitResponse.model_validate_json(_json(call(submit.model_dump(mode="json"))))
        if not submitted.admitted or submitted.caller_idempotency_key != token or submitted.task_port_ref != route["task_port_ref"]:
            raise RuntimeError("mobile.sequence.skill.task_not_admitted")
        execution, policy = submitted.execution_ref, None
        deadline = time.monotonic() + route["timeout_seconds"]
        while True:
            if cancellation_check() or time.monotonic() >= deadline:
                response = StandardTaskCancelResponse.model_validate_json(_json(call({"schema_version": "2.0",
                    "operation": "llm.task.cancel", "execution_ref": execution, "caller_idempotency_key": token + ":cancel",
                    "reason": "Managed Skill parent cancelled or expired."})))
                if response.execution_ref != execution:
                    raise ValueError("mobile.sequence.skill.cancel_binding_changed")
                raise RuntimeError("mobile.sequence.skill.cancel_requested")
            policy = policy or self.owner._skill_policy(workbench, execution, self.asset, route)
            pulled = StandardTaskTerminalReportPullResponse.model_validate_json(_json(call({"schema_version": "2.0",
                "operation": "llm.task.terminal-report.pull", "execution_ref": execution, "limit": 1})))
            if not pulled.reports:
                time.sleep(.1)
                continue
            report = pulled.reports[0]
            if (len(pulled.reports) != 1 or report.execution_ref != execution or report.external_task_ref != token
                    or report.task_port_ref != route["task_port_ref"] or policy is None):
                raise ValueError("mobile.sequence.skill.report_binding_changed")
            completed = report.terminal_disposition.value == "completed"
            value = None
            if completed:
                value = json.loads(report.result_summary) if route["result_format"] == "json" else {
                    "result_summary": report.result_summary, "artifacts": [item.model_dump(mode="json") for item in report.artifacts]}
                from jsonschema import Draft202012Validator
                Draft202012Validator(route["output_schema"]).validate(value)
                value = _copy(value)
            ack = StandardTaskTerminalReportAckResponse.model_validate_json(_json(call({"schema_version": "2.0",
                "operation": "llm.task.terminal-report.ack", "caller_idempotency_key": token + ":ack",
                "report_ref": report.report_ref, "disposition": "accepted"})))
            if (not ack.acknowledged or ack.report_ref != report.report_ref or ack.caller_idempotency_key != token + ":ack"
                    or not completed):
                raise RuntimeError("mobile.sequence.skill.task_not_completed")
            return value


class MobileSequenceManagedNodes:
    def __init__(self, host, settings, *, workbench_getter: Callable, credential_resolver=None):
        if type(settings) is not MobileManagedNodeSettings or settings.host is not host or not callable(workbench_getter):
            raise TypeError("mobile.sequence.managed.original_owners_required")
        self.host, self.scope, self.settings = host, host.scope, settings
        self.workbench_getter, self.credential_resolver = workbench_getter, credential_resolver
        self._closed, self._lock, self._permits = False, threading.RLock(), threading.local()
        self._receipt_cleanup_last = {"reviewed": 0, "deleted": 0, "retained": {}, "error": None}
        _install_mcp_schema_boundary()
        self.catalog, self.revision, self.rows = settings.frozen()
        self.receipt_path = host.database.path.parent / "sequence_managed_operations.sqlite3"
        with sqlite3.connect(self.receipt_path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS managed_operations (identity_key TEXT PRIMARY KEY, identity_json TEXT NOT NULL, result_json TEXT NOT NULL)")
        hosts, registrations = [], []
        for entry in self.catalog.entries:
            row = self.rows.get(entry.entry_ref)
            if not entry.desired_enabled or row is None:
                continue
            if not _approved(entry, row, self.host):
                raise PermissionError("mobile.sequence.managed.configuration_approval_changed")
            if type(entry) is not ManagedMCPEntry:
                continue
            projection = row["projection"]
            connection = MobileMcpConnection(entry, projection["endpoint"],
                tuple(tuple(item) for item in projection["tool_names"]), projection["max_result_bytes"])
            physical = MobileManagedMcpHost(self, connection)
            descriptors = [ManagedMCPDescriptorAdapter().adapt(physical.spec(tool)) for tool in entry.tools]
            physical.profiles = tuple(ToolAttemptReservationProfile.create(
                profile_ref="android-mcp-profile:" + canonical_sha256(descriptor.descriptor_ref),
                descriptor_ref=descriptor.descriptor_ref, descriptor_sha256=descriptor.descriptor_sha256,
                cost_class_ref=descriptor.cost_class_ref, rate_scope_ref=descriptor.rate_scope_ref,
                retry_policy_ref=descriptor.retry_policy_ref, timeout_ms=descriptor.timeout_ms,
                reservation=BudgetLimitVector.from_overrides(wall_time_ms=descriptor.timeout_ms, active_time_ms=descriptor.timeout_ms,
                    tool_cost_units=1, artifact_bytes=connection.max_result_bytes * 2,
                    model_projection_bytes=connection.max_result_bytes * 4, ui_projection_bytes=connection.max_result_bytes * 2,
                    database_write_bytes=connection.max_result_bytes * 8, step_working_set_bytes=connection.max_result_bytes * 4)) for descriptor in descriptors)
            hosts.append(physical)
            registrations.append(ManagedMCPRuntimeRegistration(entry_ref=entry.entry_ref, profiles=physical.profiles,
                host=physical, verification_state=ManagedRuntimeVerificationState.UNTESTED))
        self.mcp_hosts = tuple(hosts)
        self.materialization = ManagedRuntimeMaterializer(mcp_registrations=tuple(registrations)).materialize(
            catalog_authority=settings.catalog_authority)
        self.managed_non_web_tools = self.materialization.bundle
        self.skill_task_ports, self.task_port_tool_refs, self.skill_policies = {}, {}, {}
        self._skill_routes, self._bound_workbench = {}, None
        skills, mcps = [], []
        for physical in hosts:
            connection = physical.connection
            for tool in connection.entry.tools:
                card = ProtocolInterfaceCard(kind=ProtocolInterfaceKind.MCP,
                    ref_id="android.mcp." + canonical_sha256([connection.entry.server_ref, tool.managed_tool_ref])[:32],
                    display_name=tool.display_name, description=tool.description, source="android_managed_catalog",
                    version=connection.entry.configuration_sha256[:16], permission_scope=PERMISSION,
                    input_schema=_thaw_json_containers(tool.input_schema), output_schema=_thaw_json_containers(tool.output_schema))
                arguments = {key: {"context_key": key} for key in card.input_schema.get("properties", {})}
                spec = self._spec(card, ProtocolNodeType.MCP, arguments, tool.timeout_ms / 1000, connection.max_result_bytes)
                mcps.append(TrustedMcpBinding(spec, connection.server_id, dict(connection.tool_names)[tool.managed_tool_ref], physical))
        entries = {item.entry_ref: item for item in self.catalog.entries}
        for asset in self.materialization.skill_assets:
            row = self.rows.get(asset.entry_ref)
            if row is None:
                continue
            entry = entries[asset.entry_ref]
            route = _copy(row["projection"])
            caller = "sequence-skill-" + canonical_sha256(asset.entry_ref)[:24]
            route.update(caller=caller, task_port_ref="port:" + caller)
            card = ProtocolInterfaceCard(kind=ProtocolInterfaceKind.SKILL,
                ref_id="android.skill." + canonical_sha256(asset.skill_ref)[:32], display_name=entry.display_name,
                description=entry.description, source="android_managed_catalog", version=canonical_sha256([asset.content_sha256, route])[:16],
                permission_scope=PERMISSION, input_schema=route["input_schema"], output_schema=route["output_schema"])
            definition = SkillDefinition.from_published_bytes(asset.content_utf8.encode("utf-8"), card, source_sha256=asset.content_sha256)
            spec = self._spec(card, ProtocolNodeType.SKILL, route["argument_bindings"], route["timeout_seconds"])
            skills.append(TrustedSkillBinding(spec, definition, _ManagedSkillService(self, asset, route)))
            self.skill_task_ports[caller] = route["task_port_ref"]
            self.task_port_tool_refs[route["task_port_ref"]] = tuple(route["descriptor_refs"])
            self._skill_routes[route["task_port_ref"]] = (asset, route)
        self.owner_bindings = SequenceOwnerBindings(skills=tuple(skills), mcps=tuple(mcps), authorize=self.authorize)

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
        if self._closed or self.host.scope != self.scope or self.settings.frozen() != (self.catalog, self.revision, self.rows):
            raise PermissionError("mobile.sequence.managed.owner_or_configuration_revoked")
        self.host.governance.authorize(self.scope, action="workbench.call")

    def authorize(self, context, permission_scope):
        if permission_scope != PERMISSION:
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

    @contextmanager
    def _workbench_authority(self, control, *, observation):
        self._live()
        control.assert_current_authority(allow_observation=observation)
        workbench = self.workbench_getter()
        kernel = workbench.host._kernel
        runtime = None if kernel is None else kernel._current_tool_runtime
        context = control._current_context
        if runtime is None or context is None or context._current_runtime is not runtime or not workbench._active:
            raise PermissionError("mobile.sequence.mcp.foreign_workbench_authority")
        with runtime._lock:
            backend, request, current_context = runtime._active[(control.execution_id, control.attempt_ref)]
            descriptor = next((item for item in self.managed_non_web_tools.descriptors if item.descriptor_ref == request.descriptor_ref), None)
            if current_context is not context or descriptor is None or self.managed_non_web_tools.backends.get(request.descriptor_ref) is not backend:
                raise PermissionError("mobile.sequence.mcp.foreign_backend")
        yield request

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
            "retention": "original_seven_day_acknowledged_copies", "last_cleanup": last,
            "sequence_copy_cleanup": "original_run_ack_and_typed_result", "unknown_effects_retained": True}

    def _physical_call(self, connection, tool, identity, arguments, *, timeout, cancelled, authorization_check=None):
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

    def _skill_policy(self, workbench, execution_ref, asset, route):
        kernel = workbench.host._kernel
        session = next((item for item in kernel.coordinator.sessions()
            if CurrentTaskPortService.execution_ref(item) == execution_ref and item.spec.request.task_port_ref == route["task_port_ref"]), None)
        if session is None:
            return None
        cached = self.skill_policies.get(session.spec.execution_id)
        if cached is not None:
            return cached
        envelope = getattr(session.spec, "envelope", None)
        if envelope is None:
            return self.skill_policies.get(execution_ref)
        if envelope.descriptor_refs != tuple(route["descriptor_refs"]):
            raise PermissionError("mobile.sequence.skill.task_envelope_expanded")
        policy = SkillDisclosureController(registry=kernel.configuration.tool_registry).compile_policy(
            envelope=envelope, skill_ref=asset.skill_ref, skill_digest=asset.content_sha256,
            requested_descriptor_refs=tuple(route["descriptor_refs"]))
        self.skill_policies[session.spec.execution_id] = policy
        return policy

    def bind_workbench(self, workbench):
        if self._bound_workbench is not None:
            if self._bound_workbench is not workbench:
                raise PermissionError("mobile.sequence.skill.foreign_task_owner")
            return
        if workbench is not self.workbench_getter() or workbench.managed_nodes is not self:
            raise PermissionError("mobile.sequence.skill.foreign_task_owner")
        coordinator = workbench.host._kernel.coordinator
        original = coordinator.spec_factory

        def freeze_skill_policy(caller, request, execution_id):
            spec = original(caller, request, execution_id)
            selected = self._skill_routes.get(request.task_port_ref)
            if selected is not None:
                asset, route = selected
                self._live()
                if caller.origin != workbench._origins[route["caller"]] or spec.envelope.descriptor_refs != tuple(route["descriptor_refs"]):
                    raise PermissionError("mobile.sequence.skill.task_envelope_expanded")
                self.skill_policies[execution_id] = SkillDisclosureController(
                    registry=workbench.host._kernel.configuration.tool_registry).compile_policy(
                    envelope=spec.envelope, skill_ref=asset.skill_ref, skill_digest=asset.content_sha256,
                    requested_descriptor_refs=tuple(route["descriptor_refs"]))
            return spec

        # Preserve the original admission factory; freeze its real envelope before
        # the original coordinator can dispatch or retire a fast child task.
        coordinator.spec_factory = freeze_skill_policy
        self._bind_receipt_retention(workbench)
        self._bound_workbench = workbench

    def _receipt_owner_inactive(self, kernel, execution_id):
        from core.yichen_llm_workbench.v2.task_runtime_state import RuntimeTaskStatus
        owner = kernel.coordinator.registry.get(execution_id)
        if owner is not None:
            state = owner.snapshot()
            if state.status is not RuntimeTaskStatus.RETIRED or state.open_attempt_count:
                return False
        runtime = kernel._current_tool_runtime
        with runtime._lock:
            return not any(key[0] == execution_id for mapping in (runtime._active, runtime._unresolved)
                for key in mapping)

    def _receipt_workbench_proof(self, kernel, row, now, protection):
        from core.yichen_llm_workbench.v2.task_runtime_history import CurrentTaskHistoryPort
        identity, receipt = json.loads(row[1]), json.loads(row[2])
        if (self._operation_key(identity) != row[0] or receipt.get("identity") != identity
                or receipt.get("settled") is not True or type(receipt.get("dispatched")) is not bool
                or receipt.get("dispatched") and receipt.get("result") is None):
            return None, "unknown_or_invalid_receipt"
        if identity.get("source") == "sequence":
            return self._receipt_sequence_proof(identity, receipt, now)
        if identity.get("source") != "workbench":
            return None, "receipt_source_unavailable"
        execution = identity.get("execution_id")
        if not isinstance(execution, str) or not self._receipt_owner_inactive(kernel, execution):
            return None, "execution_still_reachable"
        session = kernel.coordinator.get(execution)
        root = execution if session is None else session.spec.root_execution_id
        if protection.contains(root):
            return None, "original_retention_protected"
        cutoff = now - timedelta(days=7)
        completed = receipt.get("completed_ms")
        if type(completed) is not int or completed >= int(cutoff.timestamp() * 1000):
            return None, "original_retention_window"
        admitted = terminal = requested = copied = None
        acknowledgements, offset = [], 0
        for _ in range(8):
            page = kernel.journal.read(root, execution_id=execution, offset=offset, limit=1000,
                scan_byte_limit=_RECEIPT_HISTORY_SCAN_BYTES // 8)
            if page.diagnostics:
                return None, "original_history_invalid"
            for event in page.events:
                kind = event.location.kind
                if kind == "task_admitted":
                    admitted = event
                elif kind == "task_terminal":
                    terminal = event
                elif kind == "terminal_report_ack":
                    acknowledgements.append(event.payload)
                elif kind == "tool_request" and event.location.attempt_id == identity.get("attempt_ref"):
                    requested = event.payload
                elif kind == "tool_result" and event.location.attempt_id == identity.get("attempt_ref"):
                    copied = event.payload
            if page.next_offset is None:
                break
            offset = page.next_offset
        else:
            return None, "original_history_scan_bound"
        if admitted is None or terminal is None or terminal.payload.get("open_responsibilities") != 0:
            return None, "terminal_proof_unavailable"
        historical = CurrentTaskHistoryPort._from_events(admitted, terminal)
        report = CurrentTaskPortService.report(historical)
        if report is None or historical.finalized_at >= cutoff:
            return None, "original_retention_window"
        if not any(item.get("report_ref") == report.report_ref and item.get("disposition") == "accepted"
                and type(item.get("acknowledged_at_unix_ms")) is int
                and item["acknowledged_at_unix_ms"] >= int(historical.finalized_at.timestamp() * 1000)
                and re.fullmatch(r"[0-9a-f]{64}", str(item.get("request_sha256", ""))) is not None
                for item in acknowledgements):
            return None, "original_ack_unavailable"
        if requested is None or copied is None:
            return None, "typed_result_copy_unavailable"
        if (set(requested) != set(CurrentToolBackendRequest.__dataclass_fields__)
                or requested["request_sha256"] != canonical_sha256({
                    key: value for key, value in requested.items() if key != "request_sha256"})):
            return None, "typed_request_copy_invalid"
        request = CurrentToolBackendRequest(**{**requested,
            "arguments": _freeze_json_containers(requested["arguments"]),
            "source_artifacts": tuple(ArtifactRef.model_validate_json(_json(item)) for item in requested["source_artifacts"])})
        if MobileManagedMcpHost._identity(request, identity["configuration"], identity["tool"]) != identity:
            return None, "typed_request_copy_mismatch"
        outcome = ToolBackendOutcome.model_validate_json(_json(copied))
        expected = MobileManagedMcpHost._outcome(request, receipt)
        if not outcome.outcome_known or outcome != expected:
            return None, "typed_result_copy_mismatch"
        return root, None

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

    def _bind_receipt_retention(self, workbench):
        kernel = workbench.host._kernel
        original = kernel.journal.cleanup

        def cleanup(*, now, protection):
            # The original coordinator/dispatch locks own this same maintenance call.
            retained, reviewed, deleted = {}, 0, 0
            error = None
            try:
                self._live()
                with self._lock, sqlite3.connect(self.receipt_path) as db:
                    end = db.execute("SELECT MAX(identity_key) FROM managed_operations").fetchone()[0]
                cursor = ""
                while end is not None:
                    self._live()
                    with self._lock, sqlite3.connect(self.receipt_path) as db:
                        rows = db.execute("SELECT identity_key,identity_json,result_json FROM managed_operations "
                            "WHERE identity_key>? AND identity_key<=? ORDER BY identity_key LIMIT ?",
                            (cursor, end, _RECEIPT_CLEANUP_BATCH)).fetchall()
                    if not rows:
                        break
                    candidates = []
                    for row in rows:
                        reviewed += 1
                        try:
                            root, reason = self._receipt_workbench_proof(kernel, row, now, protection)
                        except Exception:
                            root, reason = None, "original_owner_proof_unavailable"
                        if root is None:
                            retained[reason] = retained.get(reason, 0) + 1
                        else:
                            candidates.append(row)
                    if candidates:
                        self._live()
                        # Proof precedes the original journal's prune. Every page is
                        # visited, so later pages cannot lose proof to that prune.
                        batch_deleted = 0
                        with self._lock, sqlite3.connect(self.receipt_path) as db:
                            for row in candidates:
                                changed = db.execute("DELETE FROM managed_operations WHERE identity_key=? "
                                    "AND identity_json=? AND result_json=?", row).rowcount
                                batch_deleted += changed
                                if not changed:
                                    retained["receipt_changed"] = retained.get("receipt_changed", 0) + 1
                        deleted += batch_deleted
                    cursor = rows[-1][0]
            except Exception as failure:
                error = type(failure).__name__
            with self._lock:
                self._receipt_cleanup_last = {"reviewed": reviewed, "deleted": deleted, "retained": retained, "error": error}
            return original(now=now, protection=protection)

        kernel.journal.cleanup = cleanup

    def close(self):
        self._closed = True

