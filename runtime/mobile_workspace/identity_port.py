"""Native-only PDI identity port. Web components do not receive this bridge entry."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import secrets
import threading
import time
import weakref
from typing import Any

from mobile_identity import MobileIdentityError
from .origin_contracts import (
    PDI_CLIENT_VERSION_V2, PDI_CLIENT_VERSION_V3, PDI_CLIENT_CAPABILITIES_V2,
    HostSourceRefV1, NativePrincipalBindingV1, PdiIssuedEventSourceV3, PersonalOriginV1, ServerOriginV1,
    SoftwareSourceRefV1, validate_pdi_client_contract,
)

CLIENT_VERSION = PDI_CLIENT_VERSION_V2
CAPABILITIES = PDI_CLIENT_CAPABILITIES_V2
_SEAL = object()
_LOCK = threading.RLock()
_SESSIONS: weakref.WeakKeyDictionary[Any, dict[str, VerifiedWorkspaceSession]] = weakref.WeakKeyDictionary()
_MAX_CAPTURED_SOURCES = 80


@dataclass
class _ActivationPhase:
    handle: str
    session: VerifiedWorkspaceSession
    binding: dict
    source_key: str
    store_path: str


@dataclass
class _ActivationPermit:
    handle: str
    phase: _ActivationPhase
    store: Any
    accepted_source: Any = None
    published: bool = False
    consumed: bool = False


@dataclass
class _V3Selection:
    peer_handle: str
    hello_json: str
    binding: dict
    store: Any
    credential_binding: str | None = None


@dataclass
class _ActivationState:
    epoch: tuple
    phase: _ActivationPhase | None = None
    permit: _ActivationPermit | None = None
    selection: _V3Selection | None = None
    successful_session: VerifiedWorkspaceSession | None = None
    successful_binding: dict | None = None
    _seal: object = field(default=None, repr=False)


@dataclass(frozen=True)
class VerifiedWorkspaceSession:
    session_handle: str
    session_id: str
    peer_id: str
    source_workspace_id: str
    source_device_id: str
    source_person_id: str
    source_account_id: str
    local_person_id: str
    local_device_id: str
    local_workspace_id: str
    local_account_id: str
    auth_generation: int
    auth_session_id: str
    capabilities: tuple[str, ...]
    expires_at_unix_ms: int
    peer_handle: str = field(repr=False)
    client_version: str = CLIENT_VERSION
    credential_binding: str | None = field(default=None, repr=False)
    policy_generation: int | None = None
    transport: str = "personal"
    same_owner: bool = True
    _seal: object = field(default=None, repr=False, compare=False)
    _remote_session_json: str | None = field(default=None, repr=False, compare=False)
    _appearance_capture_handle: str | None = field(default=None, repr=False, compare=False)
    _appearance_retiring: bool = field(default=False, repr=False, compare=False)
    _issued_sources: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True)
class VerifiedWorkspaceIssuedSource:
    """Private transport evidence, not a deserializable remote authority DTO."""
    session: VerifiedWorkspaceSession = field(repr=False)
    issued: PdiIssuedEventSourceV3
    host_source_ref: HostSourceRefV1
    _seal: object = field(default=None, repr=False, compare=False)

    @property
    def verified_native_creator(self) -> bool:
        origin = self.issued.event.origin
        proof = origin.verified_native_owner if isinstance(origin, ServerOriginV1) else None
        return bool(self._seal is _SEAL and self.session.client_version == PDI_CLIENT_VERSION_V3
            and proof is not None and self.issued.event.actor.kind == "user"
            and self.session.same_owner and self.session.source_person_id == self.session.local_person_id
            and proof.person_id == self.host_source_ref.person_id
            and proof.device_id == self.host_source_ref.device_id
            and proof.source_workspace_id == self.host_source_ref.source_workspace_id
            and proof.native_principal_id == self.session.source_account_id
            and self.issued.event.actor.account_id == proof.person_id)

    @property
    def verified_native_person(self) -> NativePrincipalBindingV1 | None:
        if (self._seal is not _SEAL or self.session.client_version != PDI_CLIENT_VERSION_V3
                or self.issued.event.actor.kind != "user" or not self.session.same_owner
                or self.session.source_person_id != self.session.local_person_id):
            return None
        origin = self.issued.event.origin
        proof = origin.native_author if isinstance(origin, PersonalOriginV1) else origin.verified_native_owner
        if (proof is None or proof.person_id != self.session.local_person_id
                or self.issued.event.actor.account_id != proof.person_id
                or proof.native_principal_id != _principal(proof.person_id, proof.device_id)):
            return None
        if isinstance(origin, ServerOriginV1) and not self.verified_native_creator:
            return None
        # The private original Host-issued/TLS capture attests a Personal author,
        # including a third trusted device. The DTO alone is never that evidence.
        return proof

    @property
    def verified_same_person(self) -> bool:
        return self.verified_native_person is not None


def _fail(code: str = "request_invalid") -> None:
    raise MobileIdentityError("workspace." + code)


def _fields(payload: dict, allowed: set[str], required: set[str] = frozenset()) -> None:
    if not isinstance(payload, dict) or set(payload) - allowed or not required <= set(payload):
        _fail()


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 256 or any(ord(c) < 32 for c in value):
        _fail()
    return value


def _principal(person: str, device: str) -> str:
    return hashlib.sha256(b"yichen.native-device-principal.v1\0" + person.encode() + b"\0" + device.encode()).hexdigest()


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def _activation_state(identity, current):
    epoch = (current["generation"], current["auth_session_id"], current["formal_person_id"],
        current["native_principal_id"], current["workspace_database_key"])
    with _LOCK:
        state = getattr(identity, "_workspace_activation", None)
        if type(state) is not _ActivationState or state._seal is not _SEAL or state.epoch != epoch:
            state = _ActivationState(epoch, _seal=_SEAL)
            identity._workspace_activation = state
        return state


def selector_source(identity, peer_handle, *, store, current=None):
    """Stable native evidence; never a version or execution permission."""
    if current is None:
        with identity.authenticated_operation() as snapshot:
            return selector_source(identity, peer_handle, store=store, current=snapshot)
    peer = identity.workspace_authorize_peer(_text(peer_handle))
    local = identity.workspace_public_credential()
    if (peer["native_generation"] != current["generation"] or local["native_generation"] != current["generation"]
            or peer["person_id"] != current["formal_person_id"] or local["person_id"] != current["formal_person_id"]
            or local["device_id"] != current["device_id"]
            or _principal(local["person_id"], local["device_id"]) != current["native_principal_id"]):
        _fail("scope_changed")
    result = {"schema": "android.workspace.selector_source.v1",
        "host_source_ref": {"person_id": peer["person_id"], "device_id": peer["device_id"],
            "source_workspace_id": peer["workspace_id"]},
        "host_device_public_key": peer["device_public_key"],
        "host_tls_certificate_sha256": peer["tls_certificate_sha256"],
        "target_source_ref": {"person_id": local["person_id"], "device_id": local["device_id"],
            "source_workspace_id": local["source_workspace_id"], "software_id": "beichen"},
        "local_workspace_key": current["workspace_database_key"], "local_account_id": current["native_principal_id"]}
    result["local_root_person_id"] = _selector_store(store, identity, result)["person_id"]
    return result


def _selector_store(store, identity, binding):
    if (store is None or store.host.identity is not identity
            or store.host.scope.workspace_id != binding["local_workspace_key"]):
        _fail("activation_source_changed")
    identity.authorize(store.host.scope, action="workspace.activation")
    return store.host.governance.status()


def capture_activation_pause(identity, session, source_key, store):
    with identity.authenticated_operation() as current:
        if authorize_session(identity, session.session_handle) is not session or session.client_version != PDI_CLIENT_VERSION_V2:
            _fail("incompatible")
        binding = selector_source(identity, session.peer_handle, store=store, current=current)
        state = _activation_state(identity, current)
        with _LOCK:
            existing = state.phase
            if (type(existing) is _ActivationPhase and existing.session is session and existing.binding == binding
                    and existing.source_key == source_key and existing.store_path == str(store.database.path.resolve())):
                return {"paused": True, "activation_handle": existing.handle}
            phase = _ActivationPhase(secrets.token_urlsafe(32), session, binding, source_key, str(store.database.path.resolve()))
            state.phase, state.permit, state.selection = phase, None, None
        return {"paused": True, "activation_handle": phase.handle}


def require_activation_phase(identity, session, handle, store):
    with identity.authenticated_operation() as current:
        if authorize_session(identity, session.session_handle) is not session or session.client_version != PDI_CLIENT_VERSION_V2:
            _fail("incompatible")
        state = _activation_state(identity, current)
        with _LOCK:
            phase = state.phase
        binding = selector_source(identity, session.peer_handle, store=store, current=current)
        if (type(phase) is not _ActivationPhase or phase.handle != _text(handle) or phase.session is not session
                or phase.binding != binding or not store.admission_paused(session)
                or phase.store_path != str(store.database.path.resolve())
                or phase.source_key != store.source_key(store.authority(session))):
            _fail("activation_phase_stale")
        return phase


def capture_activation_permit(identity, session, handle, store, *, accepted_source=None):
    """Unpublished until the original full inventory fence exits successfully."""
    phase = require_activation_phase(identity, session, handle, store)
    return _ActivationPermit(secrets.token_urlsafe(32), phase, store, accepted_source)


def publish_activation_permit(identity, permit):
    if type(permit) is not _ActivationPermit or permit.published or permit.consumed:
        _fail("activation_permit_invalid")
    session = permit.phase.session
    phase = require_activation_phase(identity, session, permit.phase.handle, permit.store)
    with identity.authenticated_operation() as current:
        state = _activation_state(identity, current)
        with _LOCK:
            if state.phase is not phase:
                _fail("activation_phase_stale")
            permit.published = True
            state.permit = permit
    return {"activation_permit": permit.handle}


def retire_activation(identity):
    with identity.authenticated_operation() as current:
        state = _activation_state(identity, current)
        with _LOCK:
            state.phase, state.permit, state.selection = None, None, None
            state.successful_session, state.successful_binding = None, None


def has_successful_v3_source(identity, session, store):
    with identity.authenticated_operation() as current:
        binding = selector_source(identity, session.peer_handle, store=store, current=current)
        state = _activation_state(identity, current)
        with _LOCK:
            successful = state.successful_session
            return bool(type(successful) is VerifiedWorkspaceSession and successful._seal is _SEAL
                and successful.client_version == PDI_CLIENT_VERSION_V3 and state.successful_binding == binding
                and successful.auth_generation == current["generation"]
                and successful.auth_session_id == current["auth_session_id"])


def _select_v3(identity, peer_handle, hello, token, store):
    with identity.authenticated_operation() as current:
        binding = selector_source(identity, peer_handle, store=store, current=current)
        state = _activation_state(identity, current)
        with _LOCK:
            permit, successful = state.permit, state.successful_session
        if token is not None:
            if (type(permit) is not _ActivationPermit or not permit.published or permit.consumed
                    or permit.handle != _text(token) or state.phase is not permit.phase or permit.phase.binding != binding
                    or int(time.time() * 1000) >= permit.phase.session.expires_at_unix_ms
                    or str(permit.store.database.path.resolve()) != str(store.database.path.resolve())):
                _fail("activation_permit_invalid")
            if permit.accepted_source is not None:
                store.require_selector_evidence(permit.accepted_source, binding)
        elif not (type(successful) is VerifiedWorkspaceSession and successful._seal is _SEAL
                and successful.client_version == PDI_CLIENT_VERSION_V3 and state.successful_binding == binding
                and successful.auth_generation == current["generation"]
                and successful.auth_session_id == current["auth_session_id"]):
            _fail("activation_required")
        with _LOCK:
            if permit is not None and token is not None:
                permit.consumed = True
            selection = _V3Selection(peer_handle, _json(hello), binding, store)
            state.selection = selection
        return selection


def _require_v3_selection(identity, peer_handle, *, hello=None):
    with identity.authenticated_operation() as current:
        state = _activation_state(identity, current)
        with _LOCK:
            selection = state.selection
        if type(selection) is not _V3Selection:
            _fail("activation_selection_stale")
        binding = selector_source(identity, peer_handle, store=selection.store, current=current)
        if (selection.peer_handle != peer_handle or selection.binding != binding
                or (hello is not None and selection.hello_json != _json(hello))):
            _fail("activation_selection_stale")
        return selection


def _peer_input(peer: dict) -> dict:
    _fields(peer, {"id", "label", "locator", "invitation", "source_device_id", "source_workspace_id",
                  "device_id", "workspace_id", "workspace_descriptor", "device_license_base64",
                  "peer_handle", "native_generation", "person_id", "expected_name", "device_public_key",
                  "tls_certificate_der_base64", "tls_certificate_sha256", "descriptor_revision", "client_version"},
            {"invitation"})
    invitation = peer["invitation"]
    result = None
    if isinstance(invitation, str):
        if len(invitation.encode("utf-8")) > 160 * 1024:
            _fail("peer_invalid")
        if invitation.startswith("yichen1."):
            result = {"invitation_code": invitation}
        else:
            try:
                invitation = json.loads(invitation)
            except (ValueError, TypeError):
                _fail("peer_invalid")
    if result is None:
        if not isinstance(invitation, dict):
            _fail("peer_invalid")
        # Accept the existing exported WorkspaceInvitation tag, never an unsigned locator descriptor.
        if invitation.get("kind") == "trusted_device":
            _fields(invitation, {"kind", "invitation"}, {"kind", "invitation"})
            invitation = invitation["invitation"]
        if "claims" in invitation:
            result = {"invitation": invitation}
        else:
            _fields(invitation, {"invitation", "workspace_descriptor", "device_license_base64"})
            result = dict(invitation)
    for name in ("workspace_descriptor", "device_license_base64"):
        if name in peer:
            if name in result and result[name] != peer[name]:
                _fail("peer_binding_mismatch")
            result[name] = peer[name]
    for public, native in (("source_device_id", "expected_device_id"),
                           ("source_workspace_id", "expected_workspace_id")):
        alias = "device_id" if public == "source_device_id" else "workspace_id"
        expected = peer.get(public, peer.get(alias))
        if public in peer and alias in peer and peer[public] != peer[alias]:
            _fail("peer_binding_mismatch")
        if expected is not None:
            result[native] = _text(expected)
    return result


def _session_contract(identity: Any, peer_handle: str, generation: int) -> dict:
    native = getattr(identity, "workspace_session_contract", None)
    # Preserve legacy v2 identity adapters; they can never supply v3 evidence.
    contract = native(peer_handle) if native is not None else {
        "native_generation": generation, "peer_handle": peer_handle, "client_version": CLIENT_VERSION,
        "capabilities": list(CAPABILITIES), "credential_binding": None,
    }
    _fields(contract, {"native_generation", "peer_handle", "client_version", "capabilities", "credential_binding"},
            {"native_generation", "peer_handle", "client_version", "capabilities", "credential_binding"})
    if (type(contract["native_generation"]) is not int or contract["native_generation"] != generation
            or contract["peer_handle"] != peer_handle):
        _fail("scope_changed")
    validate_pdi_client_contract(contract["client_version"], contract["capabilities"])
    binding = contract["credential_binding"]
    if binding is not None and (type(binding) is not str or len(binding) != 64
                                or any(char not in "0123456789abcdef" for char in binding)):
        _fail("session_contract_invalid")
    if contract["client_version"] == PDI_CLIENT_VERSION_V3 and binding is None:
        _fail("session_contract_unproven")
    return contract


def begin_session(identity: Any, payload: dict) -> dict:
    """Only the internal platform TLS client calls this after its authenticated response."""
    _fields(payload, {"peer_handle", "native_generation", "session", "source_device_id", "source_workspace_id",
                      "accepted_online_ttl_ms", "handshake_sequence"},
            {"peer_handle", "native_generation", "session", "source_device_id", "source_workspace_id",
             "accepted_online_ttl_ms", "handshake_sequence"})
    try:
        session = json.loads(_json(payload["session"]))
    except (TypeError, ValueError, UnicodeError):
        _fail("session_invalid")
    _fields(session, {"schema_version", "session_id", "kind", "server_id", "workspace_id", "person_id", "device_id",
                      "member_id", "granted_capabilities", "policy_generation", "created_at_unix_ms",
                      "idle_expires_at_unix_ms", "expires_at_unix_ms"},
            {"schema_version", "session_id", "kind", "workspace_id", "person_id", "device_id", "granted_capabilities",
             "policy_generation", "created_at_unix_ms", "idle_expires_at_unix_ms", "expires_at_unix_ms"})
    with identity.authenticated_operation() as current:
        peer = identity.workspace_authorize_peer(_text(payload["peer_handle"]))
        local = identity.workspace_public_credential()
        contract = _session_contract(identity, payload["peer_handle"], current["generation"])
        if (type(payload["native_generation"]) is not int or payload["native_generation"] != current["generation"]
                or peer["native_generation"] != current["generation"] or local["native_generation"] != current["generation"]):
            _fail("scope_changed")
        if (payload["source_device_id"] != peer["device_id"] or payload["source_workspace_id"] != peer["workspace_id"]
                or session["workspace_id"] != peer["workspace_id"] or session["person_id"] != local["person_id"]
                or session["device_id"] != local["device_id"] or peer["person_id"] != local["person_id"]):
            _fail("session_binding_mismatch")
        capabilities = session["granted_capabilities"]
        if (type(session["schema_version"]) is not int or session["schema_version"] != 1
                or session["kind"] != "trusted_device" or session.get("server_id") is not None
                or session.get("member_id") is not None or not isinstance(capabilities, list)
                or capabilities != contract["capabilities"]):
            _fail("incompatible")
        validate_pdi_client_contract(contract["client_version"], capabilities)
        names = ("policy_generation", "created_at_unix_ms", "idle_expires_at_unix_ms", "expires_at_unix_ms")
        if any(type(session[n]) is not int or session[n] <= 0 for n in names):
            _fail("session_invalid")
        now = int(time.time() * 1000)
        created, idle, expires = (session[n] for n in names[1:])
        if not (created <= now + 60_000 and now < idle <= expires <= created + 8 * 60 * 60 * 1000
                and idle <= now + 16 * 60 * 1000):
            _fail("session_expired")
        if (type(payload["accepted_online_ttl_ms"]) is not int or not 1_000 <= payload["accepted_online_ttl_ms"] <= 35 * 60 * 1000
                or type(payload["handshake_sequence"]) is not int or payload["handshake_sequence"] <= 0):
            _fail("presence_invalid")
        handle = secrets.token_urlsafe(32)
        context = VerifiedWorkspaceSession(
            session_handle=handle, session_id=_text(session["session_id"]), peer_id=peer["device_id"],
            source_workspace_id=peer["workspace_id"], source_device_id=peer["device_id"], source_person_id=peer["person_id"],
            source_account_id=_principal(peer["person_id"], peer["device_id"]), local_person_id=local["person_id"],
            local_device_id=local["device_id"], local_workspace_id=local["source_workspace_id"],
            local_account_id=_principal(local["person_id"], local["device_id"]), auth_generation=current["generation"],
            auth_session_id=current["auth_session_id"], capabilities=tuple(capabilities), expires_at_unix_ms=idle,
            peer_handle=payload["peer_handle"], client_version=contract["client_version"],
            credential_binding=contract["credential_binding"], policy_generation=session["policy_generation"], _seal=_SEAL,
            _remote_session_json=_json(session))
        with _LOCK:
            sessions = _SESSIONS.setdefault(identity, {})
            retired_sessions = tuple(sessions.values())
            for retired in retired_sessions:
                object.__setattr__(retired, "_appearance_retiring", True)
        for retired in retired_sessions:
            try:
                _retire_appearance_session(identity, retired)
            finally:
                retired._issued_sources.clear()
            with _LOCK:
                if sessions.get(retired.session_handle) is retired:
                    sessions.pop(retired.session_handle)
        try:
            if context.client_version == PDI_CLIENT_VERSION_V3:
                # This is the original private successful-session snapshot, never a capture DTO route.
                result = identity.workspace_appearance_capture(context.session_handle, context.peer_handle,
                    context.credential_binding, json.loads(context._remote_session_json))
                capture_handle = result.get("session_capture_handle")
                if isinstance(capture_handle, str) and capture_handle:
                    object.__setattr__(context, "_appearance_capture_handle", capture_handle)
                if (set(result) != {"native_generation", "session_capture_handle"}
                        or result["native_generation"] != context.auth_generation):
                    _fail("native_response_invalid")
                object.__setattr__(context, "_appearance_capture_handle", _text(result["session_capture_handle"]))
            with _LOCK:
                sessions[handle] = context
        except BaseException:
            if context._appearance_capture_handle is not None:
                object.__setattr__(context, "_appearance_retiring", True)
                with _LOCK:
                    sessions[handle] = context
                try:
                    _retire_appearance_session(identity, context)
                except Exception:
                    # Keep this same non-authorizing context for explicit owner cleanup.
                    pass
                else:
                    with _LOCK:
                        if sessions.get(handle) is context:
                            sessions.pop(handle)
            raise
        return {"session_handle": handle, "native_generation": current["generation"]}


def authorize_session(identity: Any, session_handle: str) -> VerifiedWorkspaceSession:
    with _LOCK:
        context = _SESSIONS.get(identity, {}).get(_text(session_handle))
    if context is None or context._seal is not _SEAL or context._appearance_retiring:
        _fail("session_handle_stale")
    with identity.authenticated_operation() as current:
        peer = identity.workspace_authorize_peer(context.peer_handle)
        contract = _session_contract(identity, context.peer_handle, context.auth_generation)
        if (current["generation"] != context.auth_generation or current["auth_session_id"] != context.auth_session_id
                or peer["native_generation"] != context.auth_generation or peer["device_id"] != context.source_device_id
                or peer["workspace_id"] != context.source_workspace_id or current["formal_person_id"] != context.local_person_id):
            _fail("scope_changed")
        if (contract["client_version"] != context.client_version or tuple(contract["capabilities"]) != context.capabilities
                or contract["credential_binding"] != context.credential_binding):
            _fail("scope_changed")
        if int(time.time() * 1000) >= context.expires_at_unix_ms:
            _fail("session_expired")
    return context


def end_session(identity: Any, session_handle: str) -> None:
    with _LOCK:
        sessions = _SESSIONS.get(identity, {})
        context = sessions.get(_text(session_handle))
        if context is not None:
            object.__setattr__(context, "_appearance_retiring", True)
            context._issued_sources.clear()
    if context is not None:
        _retire_appearance_session(identity, context)
        with _LOCK:
            if sessions.get(context.session_handle) is context:
                sessions.pop(context.session_handle)


def _retire_appearance_session(identity, context):
    capture = context._appearance_capture_handle
    if capture is not None:
        identity.workspace_appearance_retire(context.session_handle, capture, {"kind": "session"})
        object.__setattr__(context, "_appearance_capture_handle", None)


def appearance_operation(identity: Any, name: str, payload: dict) -> dict:
    """Private platform operations; no caller can submit a remote session or native current."""
    shapes = {
        "appearance_authorize": {"session_handle"},
        "appearance_task_capture": {"session_handle", "binding", "enqueue"},
        "appearance_prepare": {"session_handle", "task_handle", "action"},
        "appearance_decode": {"session_handle", "task_handle", "prepared_handle", "response_data"},
        "appearance_retire_task": {"session_handle", "task_handle"},
        "appearance_retire_prepared": {"session_handle", "task_handle", "prepared_handle"},
        "appearance_manifest_validate": {"session_handle", "expected_source_ref", "expected_content_version", "manifest_json"},
        "appearance_transport_capture": {"session_handle", "transport_epoch", "remote_address"},
        "appearance_transport_retire": {"session_handle", "transport_epoch"},
        "appearance_publication_capture": {"session_handle", "manifest_json"},
        "appearance_publication_prepare": {"session_handle", "publication_handle", "action"},
        "appearance_publication_decode": {"session_handle", "publication_handle", "request_id", "response_data"},
        "appearance_publication_asset": {"session_handle", "publication_handle", "asset_id"},
        "appearance_publication_next": {"session_handle", "publication_handle", "task_handle"},
    }
    if name not in shapes:
        _fail("operation_unsupported")
    _fields(payload, shapes[name], shapes[name])
    if name.startswith("appearance_retire_") or name == "appearance_transport_retire":
        # A sealed original owner may clean materials after expiry/logout; no grant is issued.
        with _LOCK:
            context = _SESSIONS.get(identity, {}).get(_text(payload["session_handle"]))
        if context is None or context._seal is not _SEAL or context._appearance_capture_handle is None:
            _fail("session_handle_stale")
        if name == "appearance_transport_retire":
            epoch = payload["transport_epoch"]
            if type(epoch) is not int or not 0 <= epoch < 2**64:
                _fail()
            return identity.workspace_appearance_transport_retire(context.session_handle, context._appearance_capture_handle, epoch)
        target = {"kind": "prepared" if name.endswith("prepared") else "task",
            "task_handle": _text(payload["task_handle"])}
        if name.endswith("prepared"):
            target["prepared_handle"] = _text(payload["prepared_handle"])
        return identity.workspace_appearance_retire(context.session_handle, context._appearance_capture_handle, target)
    with identity.authenticated_operation():
        context = authorize_session(identity, payload["session_handle"])
        capture = context._appearance_capture_handle
        if context.client_version != PDI_CLIENT_VERSION_V3 or capture is None:
            _fail("incompatible")
        arguments = (context.session_handle, capture)
        authorized = identity.workspace_appearance_authorize(*arguments)
        if authorized.get("authorized") is not True:
            _fail("native_response_invalid")
        if name == "appearance_authorize":
            result = authorized
        elif name.startswith("appearance_publication_"):
            body = {key: value for key, value in payload.items() if key != "session_handle"}
            result = identity.workspace_appearance_publication(name.removeprefix("appearance_publication_"), *arguments, body)
        elif name == "appearance_transport_capture":
            epoch = payload["transport_epoch"]
            address = payload["remote_address"]
            if (type(epoch) is not int or not 0 <= epoch < 2**64 or type(address) is not dict
                    or set(address) != {"ip_octets", "port", "ipv6_scope_id"}
                    or type(address["ip_octets"]) is not list or len(address["ip_octets"]) not in (4, 16)
                    or any(type(value) is not int or not 0 <= value <= 255 for value in address["ip_octets"])
                    or type(address["port"]) is not int or not 0 < address["port"] <= 65535
                    or type(address["ipv6_scope_id"]) is not int or not 0 <= address["ipv6_scope_id"] < 2**32
                    or (len(address["ip_octets"]) == 4 and address["ipv6_scope_id"] != 0)):
                _fail()
            result = identity.workspace_appearance_transport_capture(*arguments, epoch, address)
            if result.get("captured") is not True or result.get("transport_epoch") != epoch:
                _fail("native_response_invalid")
        elif name == "appearance_task_capture":
            if type(payload["binding"]) is not dict or type(payload["enqueue"]) is not dict:
                _fail()
            result = identity.workspace_appearance_task_capture(*arguments, payload["binding"], payload["enqueue"])
        elif name == "appearance_prepare":
            if type(payload["action"]) is not dict:
                _fail()
            result = identity.workspace_appearance_prepare(*arguments, _text(payload["task_handle"]), payload["action"])
        elif name == "appearance_decode":
            if type(payload["response_data"]) is not dict:
                _fail()
            result = identity.workspace_appearance_decode(*arguments, _text(payload["task_handle"]),
                _text(payload["prepared_handle"]), payload["response_data"])
        else:
            manifest = payload["manifest_json"]
            try:
                valid_manifest = isinstance(manifest, str) and 0 < len(manifest.encode("utf-8")) <= 512 * 1024
            except UnicodeError:
                valid_manifest = False
            if not valid_manifest or type(payload["expected_source_ref"]) is not dict:
                _fail()
            version = payload["expected_content_version"]
            if not isinstance(version, str) or len(version) != 64 or any(c not in "0123456789abcdef" for c in version):
                _fail()
            result = identity.workspace_appearance_validate_manifest(*arguments, payload["expected_source_ref"], version, manifest)
            if result.get("validated") is not True:
                _fail("native_response_invalid")
        if (authorize_session(identity, context.session_handle) is not context
                or context._appearance_capture_handle != capture
                or result.get("native_generation") != context.auth_generation):
            _fail("scope_changed")
        return result


def appearance_recovery_prepare(identity: Any, session_handle: str) -> dict:
    """Typed platform binding caller only; never registered in JSON operation tables."""
    return _appearance_recovery_call(identity, session_handle)


def appearance_recovery_decode(identity: Any, session_handle: str, prepared_handle: str, response: dict) -> dict:
    if type(response) is not dict:
        _fail("request_invalid")
    return _appearance_recovery_call(identity, session_handle, _text(prepared_handle), response)


def _appearance_recovery_call(identity: Any, session_handle: str,
                              prepared_handle: str | None = None, response: dict | None = None) -> dict:
    # Network exchange is performed by Kotlin between these short native calls,
    # never while the identity/auth or session-map lock is held.
    with identity.authenticated_operation():
        context = authorize_session(identity, _text(session_handle))
        capture = context._appearance_capture_handle
        if context.client_version != PDI_CLIENT_VERSION_V3 or capture is None:
            _fail("incompatible")
        authorized = identity.workspace_appearance_authorize(context.session_handle, capture)
        if authorized.get("authorized") is not True:
            _fail("native_response_invalid")
        if prepared_handle is None:
            result = identity.workspace_appearance_recovery_prepare(context.session_handle, capture)
            if type(result) is not dict or type(result.get("available")) is not bool:
                _fail("native_response_invalid")
            if result["available"]:
                if (type(result.get("query_available")) is not bool or result.get("unknown_retained") is not True
                        or result.get("publication_published") is not False):
                    _fail("native_response_invalid")
                if result["query_available"]:
                    _text(result.get("prepared_handle"))
                    request = result.get("request_json")
                    if not isinstance(request, str) or not 0 < len(request.encode("utf-8")) <= 128 * 1024:
                        _fail("native_response_invalid")
        else:
            result = identity.workspace_appearance_recovery_decode(context.session_handle, capture, prepared_handle, response)
            if (type(result) is not dict or result.get("observed") is not True
                    or type(result.get("completed")) is not bool or type(result.get("response")) is not dict
                    or result.get("unknown_retained") is not True or result.get("publication_published") is not False):
                _fail("native_response_invalid")
        if (authorize_session(identity, context.session_handle) is not context
                or context._appearance_capture_handle != capture
                or type(result.get("native_generation")) is not int
                or result.get("native_generation") != context.auth_generation):
            _fail("scope_changed")
        return result


def appearance_upload(identity: Any, payload: dict, raw_png: bytes | bytearray, source_current) -> dict:
    """Native platform source owner only; never route bytes or callbacks through WebView JSON."""
    _fields(payload, {"session_handle", "task_handle", "transport_epoch"}, {"session_handle", "task_handle", "transport_epoch"})
    epoch = payload["transport_epoch"]
    if type(epoch) is not int or not 0 <= epoch < 2**64 or not callable(source_current):
        _fail()
    task = _text(payload["task_handle"])
    with identity.authenticated_operation():
        context = authorize_session(identity, payload["session_handle"])
        capture = context._appearance_capture_handle
        if context.client_version != PDI_CLIENT_VERSION_V3 or capture is None:
            _fail("incompatible")

    def selected_source_current():
        # No identity reentry here: native invokes this outside HOSTS and auth locks.
        with _LOCK:
            if (_SESSIONS.get(identity, {}).get(context.session_handle) is not context
                    or context._appearance_retiring or context._appearance_capture_handle != capture):
                return False
        return source_current() is True

    result = identity.workspace_appearance_upload(context.session_handle, capture, task, epoch, raw_png, selected_source_current)
    try:
        with identity.authenticated_operation():
            if (authorize_session(identity, context.session_handle) is not context
                    or context._appearance_capture_handle != capture or not selected_source_current()):
                _fail("scope_changed")
    except Exception as error:
        from mobile_identity import MobileIdentityError
        raise MobileIdentityError("transfer.effect_uncertain") from error
    return result


def conversation_media_call(identity: Any, payload: dict, command: dict) -> dict:
    """Called only by the runtime claim or native history owner, never a model tool."""
    with identity.authenticated_operation():
        context = authorize_session(identity, _text(payload["session_handle"]))
        capture = context._appearance_capture_handle
        if context.client_version != PDI_CLIENT_VERSION_V3 or capture is None:
            _fail("incompatible")
        epoch = payload["transport_epoch"]
        if type(epoch) is not int or not 0 <= epoch < 2**64:
            _fail()
        identity.workspace_appearance_transport_capture(context.session_handle, capture, epoch, payload["remote_address"])
    result = identity.workspace_conversation_media_call(context.session_handle, capture, epoch, command)
    with identity.authenticated_operation():
        if authorize_session(identity, context.session_handle) is not context or context._appearance_capture_handle != capture:
            _fail("scope_changed")
    return result


def capture_issued_source(identity: Any, payload: dict) -> dict:
    """Called only after the private platform client verified the original TLS event_source response."""
    with identity.authenticated_operation():
        return _capture_issued_source(identity, payload)


def _capture_issued_source(identity: Any, payload: dict) -> dict:
    _fields(payload, {"session_handle", "issued"}, {"session_handle", "issued"})
    context = authorize_session(identity, payload["session_handle"])
    if context.client_version != PDI_CLIENT_VERSION_V3:
        _fail("incompatible")
    try:
        # Reparse data into the recursively frozen owned schema; no caller object is retained.
        raw = payload["issued"]
        if type(raw) is not dict:
            _fail("event_source_invalid")
        issued = PdiIssuedEventSourceV3.model_validate(raw)
        host = HostSourceRefV1(person_id=context.source_person_id, device_id=context.source_device_id,
                               source_workspace_id=context.source_workspace_id)
        target = SoftwareSourceRefV1(person_id=context.local_person_id, device_id=context.local_device_id,
                                     source_workspace_id=context.local_workspace_id, software_id="beichen")
    except (ValueError, TypeError):
        _fail("event_source_invalid")
    if issued.delivery.target_source_ref != target:
        _fail("delivery_target_mismatch")
    if isinstance(issued.event.origin, PersonalOriginV1) and issued.event.origin.workspace_id != context.source_workspace_id:
        _fail("delivery_scope_mismatch")
    captured = VerifiedWorkspaceIssuedSource(session=context, issued=issued, host_source_ref=host, _seal=_SEAL)
    if (isinstance(issued.event.origin, ServerOriginV1) and issued.event.origin.verified_native_owner is not None
            and not captured.verified_native_creator):
        _fail("creator_binding_mismatch")
    key = (issued.delivery.scope, issued.delivery.recipient_actor_ref, issued.delivery.event_id)
    with _LOCK:
        if _SESSIONS.get(identity, {}).get(context.session_handle) is not context:
            _fail("session_handle_stale")
        for handle, original in context._issued_sources.items():
            if type(original) is not VerifiedWorkspaceIssuedSource:
                continue
            previous = original.issued.delivery
            if (previous.scope, previous.recipient_actor_ref, previous.event_id) == key:
                if original.issued != issued:
                    _fail("event_source_changed")
                return {"source_handle": handle, "native_generation": context.auth_generation}
        if len(context._issued_sources) >= _MAX_CAPTURED_SOURCES:
            _fail("source_capture_capacity_exceeded")
        handle = secrets.token_urlsafe(32)
        context._issued_sources[handle] = captured
    return {"source_handle": handle, "native_generation": context.auth_generation}


def authorize_issued_source(identity: Any, session: VerifiedWorkspaceSession,
                            source_handle: str) -> VerifiedWorkspaceIssuedSource:
    if not isinstance(session, VerifiedWorkspaceSession) or session._seal is not _SEAL:
        _fail("session_handle_stale")
    current = authorize_session(identity, session.session_handle)
    if current is not session or session.client_version != PDI_CLIENT_VERSION_V3:
        _fail("scope_changed")
    with _LOCK:
        captured = session._issued_sources.get(_text(source_handle))
        if type(captured) is not VerifiedWorkspaceIssuedSource or captured._seal is not _SEAL or captured.session is not session:
            _fail("source_handle_stale")
        return captured


def require_issued_source(identity: Any, session: VerifiedWorkspaceSession,
                          captured: VerifiedWorkspaceIssuedSource) -> VerifiedWorkspaceIssuedSource:
    if (type(captured) is not VerifiedWorkspaceIssuedSource or captured._seal is not _SEAL
            or captured.session is not session):
        _fail("source_handle_stale")
    if authorize_session(identity, session.session_handle) is not session or session.client_version != PDI_CLIENT_VERSION_V3:
        _fail("scope_changed")
    with _LOCK:
        if not any(original is captured for original in session._issued_sources.values()):
            _fail("source_handle_stale")
    return captured


def require_same_person_issued_source(identity: Any, session: VerifiedWorkspaceSession,
                                      captured: VerifiedWorkspaceIssuedSource) -> VerifiedWorkspaceIssuedSource:
    captured = require_issued_source(identity, session, captured)
    if not captured.verified_same_person:
        _fail("same_person_basis_unavailable")
    return captured


def release_issued_sources(identity: Any, session: VerifiedWorkspaceSession, source_handles: list[str]) -> None:
    """Retire transport evidence after durable admission; this does not ACK or cancel work."""
    if type(source_handles) is not list or len(source_handles) > _MAX_CAPTURED_SOURCES:
        _fail()
    handles = tuple(dict.fromkeys(_text(handle) for handle in source_handles))
    with _LOCK:
        if _SESSIONS.get(identity, {}).get(session.session_handle) is session:
            for handle in handles:
                if type(session._issued_sources.get(handle)) is VerifiedWorkspaceIssuedSource:
                    session._issued_sources.pop(handle, None)


def operation(identity: Any, name: str, payload: dict, *, selector_store=None) -> dict:
    if name == "public_credential":
        _fields(payload, {"peer_handle", "hello", "client_version", "activation_permit"})
        if payload:
            _fields(payload, {"peer_handle", "hello", "client_version", "activation_permit"}, {"peer_handle", "hello"})
            arguments = {"peer_handle": _text(payload["peer_handle"]), "hello": payload["hello"]}
            if "client_version" in payload:
                arguments["client_version"] = _text(payload["client_version"])
            with identity.authenticated_operation() as current:
                if arguments.get("client_version", CLIENT_VERSION) == PDI_CLIENT_VERSION_V3:
                    _select_v3(identity, arguments["peer_handle"], arguments["hello"],
                        payload.get("activation_permit"), selector_store)
                else:
                    if "activation_permit" in payload:
                        _fail()
                    with _LOCK:
                        _activation_state(identity, current).selection = None
                try:
                    return identity.workspace_public_credential(**arguments)
                except Exception:
                    with _LOCK:
                        _activation_state(identity, current).selection = None
                    raise
        return identity.workspace_public_credential()
    if name == "verify_peer":
        peer = payload.get("peer", payload)
        if "peer" in payload:
            _fields(payload, {"peer"}, {"peer"})
        result = identity.workspace_verify_peer(_peer_input(peer))
        return {**{k: peer[k] for k in ("id", "locator", "invitation") if k in peer}, **result}
    if name == "challenge_proof":
        _fields(payload, {"peer_handle", "hello", "challenge"}, {"peer_handle", "hello", "challenge"})
        if type(payload["hello"]) is not dict:
            _fail()
        with identity.authenticated_operation():
            peer_handle = _text(payload["peer_handle"])
            selection = None
            if payload["hello"].get("requested_capabilities") != list(CAPABILITIES):
                selection = _require_v3_selection(identity, peer_handle, hello=payload["hello"])
            result = identity.workspace_challenge_proof(peer_handle, payload["hello"], payload["challenge"])
            if selection is not None:
                contract = _session_contract(identity, peer_handle, result["native_generation"])
                if contract["client_version"] != PDI_CLIENT_VERSION_V3:
                    _fail("incompatible")
                selection.credential_binding = contract["credential_binding"]
            return result
    if name == "session_open":
        with identity.authenticated_operation() as current:
            peer_handle = _text(payload.get("peer_handle"))
            contract = _session_contract(identity, peer_handle, current["generation"])
            selection = None
            if contract["client_version"] == PDI_CLIENT_VERSION_V3:
                selection = _require_v3_selection(identity, peer_handle)
                if selection.credential_binding is None or selection.credential_binding != contract["credential_binding"]:
                    _fail("activation_selection_stale")
            opened = begin_session(identity, payload)
            if selection is not None:
                context = authorize_session(identity, opened["session_handle"])
                with _LOCK:
                    state = _activation_state(identity, current)
                    if state.selection is not selection:
                        end_session(identity, context.session_handle)
                        _fail("activation_selection_stale")
                    state.successful_session, state.successful_binding = context, selection.binding
                    state.selection, state.permit, state.phase = None, None, None
            return opened
    if name == "capture_issued_source":
        return capture_issued_source(identity, payload)
    if name == "release_issued_sources":
        _fields(payload, {"session_handle", "source_handles"}, {"session_handle", "source_handles"})
        with identity.authenticated_operation():
            context = authorize_session(identity, payload["session_handle"])
            release_issued_sources(identity, context, payload["source_handles"])
            return {"released": True, "native_generation": context.auth_generation}
    if name == "session_close":
        _fields(payload, {"session_handle"}, {"session_handle"})
        end_session(identity, payload["session_handle"])
        return {"closed": True}
    _fail("operation_unsupported")
