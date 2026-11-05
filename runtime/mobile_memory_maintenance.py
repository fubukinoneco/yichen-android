"""Trusted Android command for original privileged seven-zone maintenance."""
from __future__ import annotations

import copy
import threading
from dataclasses import dataclass

from core.beichen_hub.governance.contracts import HardPermission
from mobile_governance import MobileGovernance
from mobile_storage_authority import MobileStorageAuthority
from xingshi_business_memory import MaintainedXingshiMemoryStore, PURPOSE
from xingshi_contracts import XingshiAccessDenied, XingshiInvalidRequest, XingshiSourceConflict
from xingshi_projection import public_timestamp, timestamp_millis, validate_canonical_memory_id


_FIELDS = frozenset({"canonical_memory_id", "expected_modified_at", "action", "zones", "reason", "password"})


@dataclass(frozen=True)
class _NativeAuthorization:
    thread_id: int
    request: dict
    receipt: dict
    candidate_sha256: str
    signed: dict


class MobileMemoryMaintenance:
    """Explicit host-owned command; construction does not enable writes."""

    def __init__(self, host):
        from mobile_formal_host import MobileFormalHost

        if not isinstance(host, MobileFormalHost):
            raise XingshiAccessDenied("mobile.memory_maintenance.owner_unavailable")
        self._host = host
        self._identity, self._database = host.identity, host.database
        self._memory, self._governance, self._scope = host.memory, host.governance, host.scope
        self._canonical = host._canonical_port
        self._lock = threading.RLock()
        self._authorization = None
        self._maintenance_scope = None
        with self._identity.authenticated_operation() as snapshot:
            self._snapshot = dict(snapshot)
            self._binding(installed=False)
            self._authorize()

    def _binding(self, *, installed):
        host, memory, governance = self._host, self._memory, self._governance
        access = getattr(memory, "_access", None)
        registry = getattr(host, "namespace_registry", None)
        if registry is None:
            valid_access = (isinstance(access, MobileStorageAuthority)
                            and access.identity is self._identity and access.scope == self._scope)
        else:
            from mobile_xingshi_namespace import NamespaceMemoryStore, NamespaceStorageAuthority
            registry.require_active()
            valid_access = (type(memory) is NamespaceMemoryStore and memory.registry is registry
                and type(access) is NamespaceStorageAuthority and access.registry is registry
                and registry.identity is self._identity and registry.target_scope == self._scope
                and access.scope == registry.write_scope)
        if (host._closed or host.identity is not self._identity or host.database is not self._database
                or host.scope != self._scope or host.memory is not memory or host.governance is not governance
                or host._canonical_port is not self._canonical
                or not isinstance(memory, MaintainedXingshiMemoryStore)
                or memory.database is not self._database or memory._canonical is not self._canonical
                or not isinstance(governance, MobileGovernance)
                or governance.database is not self._database or governance.identity is not self._identity
                or not valid_access
                or (installed and memory._reauth is not self)):
            raise XingshiAccessDenied("mobile.memory_maintenance.owner_unavailable")

    def _authorize(self):
        self._identity.authorize(self._scope, action=PURPOSE)
        self._governance.authorize(self._scope, action=PURPOSE)
        actor = self._governance.status()["person_id"]
        permission = self._governance.authorize_current(actor, HardPermission.MEMORY_PRIVILEGED_MAINTAIN)
        if permission["allowed"] is not True:
            raise XingshiAccessDenied()
        return actor

    @staticmethod
    def _receipt(signed):
        return {"receipt_id": signed["receipt_id"], "actor_person_id": signed["voter_person_id"],
            "proposal_id": signed["proposal_id"], "candidate_sha256": signed["proposal_hash"],
            "purpose": signed["purpose"], "decision": signed["decision"],
            **{key: signed[key] for key in ("credential_revision", "issued_at_unix_ms", "expires_at_unix_ms")}}

    def _data_scope(self, canonical_memory_id, source_workspace_id=None):
        registry = getattr(self._host, "namespace_registry", None)
        if registry is None:
            if source_workspace_id is not None and source_workspace_id != self._scope.workspace_id:
                raise XingshiAccessDenied("mobile.memory_maintenance.data_scope_not_owned")
            return self._scope
        registry.require_active()
        scopes = registry.scopes
        if source_workspace_id is not None:
            scopes = tuple(scope for scope in scopes if scope.workspace_id == source_workspace_id)
            if len(scopes) != 1:
                raise XingshiAccessDenied("mobile.memory_maintenance.data_scope_not_owned")
        with self._database.transaction(write=False) as db:
            found = [scope for scope in scopes if db.execute("SELECT 1 FROM formal_memory_records "
                "WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, canonical_memory_id)).fetchone()]
        if len(found) != 1:
            raise XingshiAccessDenied("mobile.memory_maintenance.record_scope_ambiguous" if found
                                     else "mobile.memory_maintenance.target_missing")
        registry.storage_authority(found[0]).authorize(found[0], action="formal_memory.maintenance_target")
        return found[0]

    def target(self, canonical_memory_id, source_workspace_id=None):
        validate_canonical_memory_id(canonical_memory_id)
        with self._identity.authenticated_operation(self._snapshot):
            self._binding(installed=False)
            self._authorize()
            scope = self._data_scope(canonical_memory_id, source_workspace_id)
            target = self._memory.formal_memory_maintenance_target(scope, canonical_memory_id)
            result = {**target, "modified_at": public_timestamp(target["revision"])}
            if getattr(self._host, "namespace_registry", None) is not None:
                result["source_workspace_id"] = scope.workspace_id
            return result

    def execute(self, payload):
        if (not isinstance(payload, dict) or not _FIELDS <= set(payload)
                or set(payload) - _FIELDS - {"source_workspace_id"}):
            raise XingshiInvalidRequest("mobile.memory_maintenance.request_invalid")
        password = payload["password"]
        if not isinstance(password, str) or not 1 <= len(password) <= 4096:
            raise XingshiInvalidRequest("mobile.memory_maintenance.request_invalid")
        value = copy.deepcopy({key: payload[key] for key in _FIELDS - {"password"}})
        validate_canonical_memory_id(value["canonical_memory_id"])
        expected_millis = timestamp_millis(value["expected_modified_at"])
        # Lock order stays identity -> command -> SQLite; no authorization survives a retry.
        with self._identity.authenticated_operation(self._snapshot), self._lock:
            self._binding(installed=True)
            actor = self._authorize()
            scope = self._data_scope(value["canonical_memory_id"], payload.get("source_workspace_id"))
            target = self._memory.formal_memory_maintenance_target(scope, value["canonical_memory_id"])
            if target["updated_at_unix_ms"] != expected_millis:
                raise XingshiSourceConflict("xingshi.formal_memory_maintenance_conflict")
            request = {"workspace_id": scope.workspace_id, "canonical_memory_id": value["canonical_memory_id"],
                "expected_revision": target["revision"], "action": value["action"], "zones": value["zones"],
                "reason": value["reason"], "actor_person_id": actor, "now_unix_ms": self._host.now()}
            candidate = self._memory.maintenance_candidate_sha256(request)
            arguments = {"voter_person_id": actor, "proposal_id": "memmaint:" + candidate[:32],
                "proposal_hash": candidate, "purpose": PURPOSE, "decision": "yes"}
            signed = None
            try:
                signed = self._identity.issue_receipt(password, **arguments)
                self._identity.verify_receipt(signed, **arguments)
                request["now_unix_ms"] = self._host.now()
                receipt = self._receipt(signed)
                self._memory._validate_reauth(request, receipt, candidate)
                self._authorization = _NativeAuthorization(threading.get_ident(), copy.deepcopy(request),
                    copy.deepcopy(receipt), candidate, signed)
                self._maintenance_scope = scope
                return self._memory.maintain_formal_memory(scope, request, receipt)
            finally:
                self._authorization = None
                self._maintenance_scope = None
                if signed is not None:
                    signed.clear()
                password = None

    def verify(self, scope, *, request, receipt, candidate_sha256):
        """Consume only the current synchronous command's actual native signature."""
        with self._identity.authenticated_operation(self._snapshot), self._lock:
            self._binding(installed=True)
            authorization, self._authorization = self._authorization, None
            if (authorization is None or authorization.thread_id != threading.get_ident()
                    or scope != self._maintenance_scope or request != authorization.request
                    or receipt != authorization.receipt or candidate_sha256 != authorization.candidate_sha256):
                raise XingshiAccessDenied("mobile.memory_maintenance.native_authorization_required")
            actor = self._authorize()
            if request["actor_person_id"] != actor:
                raise XingshiAccessDenied()
            self._identity.verify_receipt(authorization.signed, voter_person_id=actor,
                proposal_id="memmaint:" + candidate_sha256[:32], proposal_hash=candidate_sha256,
                purpose=PURPOSE, decision="yes")
