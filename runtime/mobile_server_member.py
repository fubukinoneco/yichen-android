"""Private Android-native Server Human bridge. No model/Web/raw-call adapter."""
from __future__ import annotations

import ctypes
import json
from typing import Any

from mobile_identity import MobileIdentityError, _PU8, _U8, _APPEARANCE_SOURCE_CHECK

_FIELDS = {
    "join_prepare": ({"invitation_code"}, {"locator"}),
    "join_submit": ({"owner_handle", "epoch", "nickname", "registration_policy_revision",
                     "registration_answers", "account_name"}, set()),
    "connect_password": ({"owner_handle", "epoch", "account_name"}, set()),
    "connect_refresh": ({"owner_handle", "epoch"}, set()),
    "registration_status": ({"owner_handle", "epoch"}, set()),
    "restore": ({"server_id", "workspace_id"}, set()),
    "invoke": ({"owner_handle", "epoch", "call"}, set()),
    "keepalive": ({"owner_handle", "epoch"}, set()),
    "media_download": ({"owner_handle", "epoch", "binding"}, set()),
    "media_upload": ({"owner_handle", "epoch", "binding"}, {"selected_image"}),
    "file_download": ({"owner_handle", "epoch", "binding"}, set()),
    "file_upload": ({"owner_handle", "epoch", "binding"}, set()),
    "close": ({"owner_handle", "epoch"}, set()),
}
# Only the member's own conversation operations, never the separate guest relay.
_MUTATIONS = frozenset(("conversation.session_create", "conversation.session_rename", "conversation.session_close",
    "conversation.message_send", "conversation.read_update", "conversation.presence_update",
    "conversation.content_prepare_v1", "conversation.content_message_send_v1",
    "conversation.file_prepare_v1", "conversation.file_message_send_v1"))
_ACTIONS = _MUTATIONS | frozenset(("conversation.directory", "conversation.guest_ai_directory",
    "conversation.threads_list", "conversation.messages_list", "conversation.thread_members",
    "conversation.message_receipt", "conversation.roster", "conversation.live_poll", "conversation.session_list",
    "conversation.content_capabilities", "conversation.content_messages_list_v1",
    "conversation.content_message_receipt_v1", "conversation.file_capabilities_v1",
    "conversation.file_message_receipt_v1", "conversation.file_metadata_v1"))
GUEST_PROBE = "conversation.guest_media_capabilities_v1"
GUEST_REGISTER = "conversation.guest_ai_register"
GUEST_PULL = "conversation.guest_ai_pull"
GUEST_SOURCE = "conversation.guest_media_source_v1"
GUEST_ACK = "conversation.guest_ai_ack"
GUEST_PUBLISH = "conversation.guest_media_publish_v1"
GUEST_RECEIPT = "conversation.guest_media_receipt_v1"
_GUEST_OPERATIONS = {
    "guest_invoke": {"owner_handle", "epoch", "call"},
    "guest_media_download": {"owner_handle", "epoch", "message_id", "part_id"},
}
_GUEST_ARGUMENTS = {
    GUEST_PROBE: set(), GUEST_PULL: set(),
    GUEST_REGISTER: {"mutation_id", "display_name", "avatar_data_url", "enabled"},
    GUEST_SOURCE: {"conversation_id", "message_id", "workspace_event_sequence"},
    GUEST_ACK: {"mutation_id", "sequence"},
    GUEST_PUBLISH: {"mutation_id", "conversation_id", "publication_id", "text", "content"},
    GUEST_RECEIPT: {"conversation_id", "publication_id", "content_sha256"},
}
_GUEST_MUTATIONS = frozenset((GUEST_REGISTER, GUEST_ACK, GUEST_PUBLISH))
_CURRENT = ("generation", "auth_session_id", "formal_person_id", "workspace_database_key")
_FENCE = (*_CURRENT, "device_id", "native_principal_id")
_DIAGNOSTIC_STAGES = frozenset(("native_authentication", "native_persistence", "native_dto", "native_wire"))
_DIAGNOSTIC_CODES = frozenset(("ok", "server_member.operation_failed", "server.account_credential_store_unavailable",
    "remote.unsupported_operation", "conversation.target_offline", "conversation.files_target_unsupported", "conversation.file_not_found",
    "server.account_credential_binding_invalid", "server.account_credential_invalid", "server.client_metadata_unavailable",
    "server.client_metadata_invalid", "server.client_response_invalid", "server.client_owner_stale", "server.account_login_required",
    "remote.authentication_rejected", "remote.authentication_result_invalid", "remote.authentication_binding_invalid",
    "remote.member_card_invalid", "remote.member_card_binding_invalid", "remote.connection_failed",
    "remote.capability_forbidden", "remote.session_expired", "server.policy_generation_changed", "server.membership_required",
    "remote.request_send_failed", "remote.response_receive_failed", "remote.response_invalid", "remote.response_binding_invalid",
    "remote.idempotency_response_invalid", "remote.capability_response_invalid", "remote.capability_response_binding_invalid",
    "remote.tls_rejected", "remote.client_configuration_failed", "remote.control_pool_busy", "remote.authentication_expired",
    "remote.challenge_rejected", "remote.challenge_proof_rejected", "remote.member_card_missing", "remote.account_grant_invalid",
    "remote.account_grant_expired", "remote.account_grant_binding_invalid", "server.client_request_invalid", "remote.request_invalid",
    "server.client_pending_limit", "server.message_effect_uncertain", "identity.authenticated_scope_mismatch",
    "server.client_remote_rejected", "server.appearance_recovery_unavailable", "server.maintenance_health_unavailable",
    "transfer.effect_uncertain", "transfer.integrity", "transfer.source_unavailable", "pixel_room.appearance_selection_changed",
    "pixel_room.appearance_invalid", "desktop.clock_unavailable", "desktop.random_unavailable"))
_DIAGNOSTIC_ACTIONS = _ACTIONS | frozenset(_GUEST_ARGUMENTS) | frozenset(("workspace.connection.keepalive", "pixel_room.appearance.own_probe",
    "pixel_room.appearance.publish.part", "pixel_room.appearance.publish.commit", "transfer.enqueue", "transfer.query",
    "transfer.renew_ticket", "transfer.resume", "transfer.verified_ranges", "transfer.finish_upload"))
_DIAGNOSTIC_CONTEXT = frozenset(("action", "effect", "recovery", "owner_epoch", "source_digest", "session_digest",
    "request_id", "correlation_id", "mutation_id", "dispatch_started", "granted_capabilities_bits"))


def _hex(value: Any, size: int) -> bool:
    return type(value) is str and len(value) == size and all(c in "0123456789abcdef" for c in value)


def _verified_authentication(value: dict[str, Any]) -> None:
    if "verified_authentication" not in value:
        return
    observation = value["verified_authentication"]
    source = {"server_id": 32, "workspace_id": 32, "member_id": 32, "person_id": 64, "device_id": 32}
    if (type(observation) is not dict or set(observation) != {*source, "generation", "granted_capabilities_bits"}
            or type(observation["generation"]) is not int or not 0 < observation["generation"] < 2**63
            or type(observation["granted_capabilities_bits"]) is not int or not 0 <= observation["granted_capabilities_bits"] <= 255
            or any(not _hex(observation[key], size) for key, size in source.items())
            or any(key in value and observation[key] != value[key] for key in source)):
        raise MobileIdentityError("server.client_response_invalid")


def _diagnostics(value: Any) -> list[dict[str, Any]]:
    if type(value) is not list or len(value) > 16:
        raise MobileIdentityError("server.client_response_invalid")
    for row in value:
        if (type(row) is not dict or not {"stage", "code", "duration_ms", "ok"} <= row.keys()
                or row.keys() - {"stage", "code", "duration_ms", "ok"} - _DIAGNOSTIC_CONTEXT
                or row["stage"] not in _DIAGNOSTIC_STAGES or row["code"] not in _DIAGNOSTIC_CODES
                or type(row["duration_ms"]) is not int or not 0 <= row["duration_ms"] <= 3_600_000
                or type(row["ok"]) is not bool or row["ok"] != (row["code"] == "ok")):
            raise MobileIdentityError("server.client_response_invalid")
        for key, item in row.items():
            if ((key == "action" and item not in _DIAGNOSTIC_ACTIONS)
                    or (key == "effect" and item not in ("read_only", "mutation"))
                    or (key == "recovery" and item not in ("read_only_once", "never_replay"))
                    or (key in ("source_digest", "session_digest") and not _hex(item, 64))
                    or (key in ("request_id", "correlation_id", "mutation_id") and not _hex(item, 32))
                    or (key == "owner_epoch" and (type(item) is not int or not 0 < item < 2**64))
                    or (key == "dispatch_started" and type(item) is not bool)
                    or (key == "granted_capabilities_bits" and (type(item) is not int or not 0 <= item <= 255))):
                raise MobileIdentityError("server.client_response_invalid")
        if "effect" in row and row.get("recovery") != ("never_replay" if row["effect"] == "mutation" else "read_only_once"):
            raise MobileIdentityError("server.client_response_invalid")
    return value


class MobileServerMember:
    """Retains the real identity and protected callbacks for each in-flight call."""

    def __init__(self, identity: Any) -> None:
        self._identity = identity

    def appearance(self, owner_handle: str, epoch: int, source: Any, asset_id: str | None = None) -> dict[str, Any]:
        """Fixed native-only source adapter. No caller path, ticket or session is accepted."""
        identity = self._identity
        if (type(owner_handle) is not str or len(owner_handle) != 32
                or any(c not in "0123456789abcdef" for c in owner_handle)
                or type(epoch) is not int or not 0 < epoch < 2**64
                or asset_id is not None and (type(asset_id) is not str or len(asset_id) != 32
                    or any(c not in "0123456789abcdef" for c in asset_id))):
            raise MobileIdentityError("server.client_request_invalid")
        with identity._lock:
            if (not identity._handle or identity._in_callback or identity._auth_operation_depth
                    or getattr(identity._appearance_callback_state, "active", False)):
                raise MobileIdentityError("identity.host_unavailable")
            snapshot = identity.status()
            if snapshot.get("authenticated") is not True:
                raise MobileIdentityError("identity.authenticated_scope_unavailable")
            handle = identity._handle
            entry = getattr(identity._native.library, "yichen_identity_server_member_appearance", None)
            if entry is None:
                raise MobileIdentityError("server.appearance_unavailable")
            entry.argtypes = [ctypes.c_uint64, _PU8, ctypes.c_size_t, _PU8, ctypes.c_size_t,
                _APPEARANCE_SOURCE_CHECK, ctypes.c_void_p, ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            entry.restype = ctypes.c_int
            pins = (identity, getattr(identity, "_callback", None), getattr(identity, "_store", None))

        def check(_context):
            identity._appearance_callback_state.active = True
            try:
                return 0 if bool(source.getCurrent().invoke()) else 1
            except Exception:
                return 1
            finally:
                identity._appearance_callback_state.active = False

        callback = _APPEARANCE_SOURCE_CHECK(check)
        if check(None):
            raise MobileIdentityError("pixel_room.appearance_selection_changed")
        manifest = str(source.manifestForNative())
        if not 0 < len(manifest.encode("utf-8")) <= 128 * 1024:
            raise MobileIdentityError("server.client_request_invalid")
        png = bytearray() if asset_id is None else bytearray(source.readAsset(asset_id))
        if asset_id is not None and not 0 < len(png) <= 1_400_000:
            raise MobileIdentityError("server.client_request_invalid")
        raw, buffer = identity._native.input({"current": {key: snapshot[key] for key in _CURRENT},
            "owner_handle": owner_handle, "epoch": epoch, "manifest_json": manifest, "asset_id": asset_id})
        output, size = _PU8(), ctypes.c_size_t()
        called = False
        try:
            if check(None) or len(raw) > 160 * 1024:
                raise MobileIdentityError("pixel_room.appearance_selection_changed")
            png_buffer = (_U8 * len(png)).from_buffer(png)
            called = True
            code = entry(handle, buffer, len(raw), png_buffer, len(png), callback, None,
                ctypes.byref(output), ctypes.byref(size))
            envelope = identity._native.consume(code, output, size.value, max_size=32 * 1024)
            if type(envelope) is not dict or type(envelope.get("ok")) is not bool:
                raise MobileIdentityError("server.client_response_invalid")
            from mobile_appearance_diagnostics import project
            observation = project(envelope.pop("appearance_observation", None))
            if observation is not None and (observation["native_generation"] != snapshot["generation"] or observation["owner_epoch"] != epoch):
                observation = None
            diagnostics = _diagnostics(envelope.get("diagnostics", []))
            if not envelope["ok"]:
                if (set(envelope) != {"ok", "error", "effect", "diagnostics"}
                        or envelope["error"] not in _DIAGNOSTIC_CODES or envelope["effect"] not in ("unknown", "no_effect")):
                    raise MobileIdentityError("server.client_response_invalid")
                if observation is not None:
                    envelope["appearance_observation"] = observation
                return envelope
            if set(envelope) != {"ok", "result", "diagnostics"} or type(envelope["result"]) is not dict:
                raise MobileIdentityError("server.client_response_invalid")
            result = envelope["result"]
            if check(None):
                raise MobileIdentityError("transfer.effect_uncertain")
            with identity._lock:
                latest = identity.status()
                if handle != identity._handle or latest.get("authenticated") is not True or any(
                        latest.get(key) != snapshot.get(key) for key in _FENCE):
                    raise MobileIdentityError("transfer.effect_uncertain")
            if (type(result) is not dict or set(result) != {"owner_handle", "epoch", "native_generation", "result"}
                    or result["owner_handle"] != owner_handle or result["epoch"] != epoch
                    or result["native_generation"] != snapshot["generation"] or type(result["result"]) is not dict):
                raise MobileIdentityError("transfer.effect_uncertain")
            projected = {**result["result"], "diagnostics": diagnostics}
            if observation is not None and "content_version" in projected and projected["content_version"] != observation["content_version"]:
                observation = None
            if observation is not None:
                projected["appearance_observation"] = observation
            return projected
        except MobileIdentityError:
            if called:
                raise MobileIdentityError("transfer.effect_uncertain") from None
            raise
        except Exception:
            raise MobileIdentityError("transfer.effect_uncertain" if called else "server.client_request_invalid") from None
        finally:
            raw[:] = b"\0" * len(raw)
            png[:] = b"\0" * len(png)
            pins = None

    @staticmethod
    def _failure(code: str, unknown: bool, mutation_id: Any = None) -> dict[str, Any]:
        result = {"ok": False, "error": code, "effect": "unknown" if unknown else "no_effect"}
        if type(mutation_id) is str:
            result["mutation_id"] = mutation_id
        return result

    def call(self, operation: str, payload: dict[str, Any], account_password: bytearray | None = None,
             join_password: bytearray | None = None) -> dict[str, Any]:
        return self._call(operation, payload, account_password, join_password, guest=False)

    def guest_call(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Only the guest Runner owner calls this; Human JSON retains its original manifest."""
        return self._call(operation, payload, None, None, guest=True)

    def _call(self, operation, payload, account_password, join_password, *, guest):
        secrets = (account_password, join_password)
        called = False
        mutation = None
        risky = operation == "join_submit"
        raw = bytearray()
        callback_pins = None
        secret_buffers: list[bytearray] = []
        diagnostics = None
        try:
            operations = _GUEST_OPERATIONS if guest else _FIELDS
            if type(operation) is not str or operation not in operations or type(payload) is not dict:
                raise MobileIdentityError("server.client_request_invalid")
            required, optional = (operations[operation], set()) if guest else operations[operation]
            if not required <= payload.keys() or payload.keys() - required - optional:
                raise MobileIdentityError("server.client_request_invalid")
            action = None
            if guest:
                if not _hex(payload["owner_handle"], 32):
                    raise MobileIdentityError("server.client_request_invalid")
                if operation == "guest_invoke":
                    call = payload["call"]
                    if type(call) is not dict or set(call) != {"action", "arguments"}:
                        raise MobileIdentityError("server.client_request_invalid")
                    action, arguments = call["action"], call["arguments"]
                    if (type(action) is not str or action not in _GUEST_ARGUMENTS or type(arguments) is not dict
                            or set(arguments) - ({"media_run"} if action == GUEST_PUBLISH else set()) != _GUEST_ARGUMENTS[action]):
                        raise MobileIdentityError("server.client_request_invalid")
                    if "media_run" in arguments:
                        run = arguments["media_run"]
                        if (type(run) is not dict or set(run) != {"run_id", "kind"} or run["kind"] not in ("direct", "group")
                                or type(run["run_id"]) is not str or not run["run_id"].startswith("run_")
                                or not _hex(run["run_id"][4:], 32)):
                            raise MobileIdentityError("server.client_request_invalid")
                    if action in _GUEST_MUTATIONS:
                        mutation = arguments["mutation_id"]
                        if not _hex(mutation, 32):
                            raise MobileIdentityError("server.client_request_invalid")
                        risky = True
                elif (not _hex(payload["message_id"], 32) or type(payload["part_id"]) is not str
                        or not 0 < len(payload["part_id"]) <= 128):
                    raise MobileIdentityError("server.client_request_invalid")
            if operation == "invoke":
                call = payload["call"]
                if (type(call) is not dict or set(call) != {"action", "arguments"}
                        or type(call["action"]) is not str or call["action"] not in _ACTIONS
                        or type(call["arguments"]) is not dict):
                    raise MobileIdentityError("server.client_request_invalid")
                if call["action"] in _MUTATIONS:
                    if not _hex(call["arguments"].get("mutation_id"), 32):
                        raise MobileIdentityError("server.client_request_invalid")
                    risky = True
                    mutation = call["arguments"]["mutation_id"]
            if "owner_handle" in payload and (type(payload["owner_handle"]) is not str
                    or type(payload["epoch"]) is not int or not 0 < payload["epoch"] < 2**64):
                raise MobileIdentityError("server.client_request_invalid")
            for secret, limit in zip(secrets, (512, 1024)):
                if secret is not None and (type(secret) is not bytearray or not 0 < len(secret) <= limit):
                    raise MobileIdentityError("server.client_request_invalid")
                secret_buffers.append(bytearray() if secret is None else bytearray(secret))
            if operation not in ("join_submit", "connect_password") and any(secret_buffers):
                raise MobileIdentityError("server.client_request_invalid")
            if operation == "connect_password" and secret_buffers[1]:
                raise MobileIdentityError("server.client_request_invalid")
            identity = self._identity
            with identity._lock:
                if (not identity._handle or identity._in_callback or identity._auth_operation_depth
                        or getattr(identity._appearance_callback_state, "active", False)):
                    raise MobileIdentityError("identity.host_unavailable")
                entry = identity._native.server_member_entry
                if entry is None:
                    raise MobileIdentityError("server.client_unavailable")
                handle = identity._handle
                # Keep the actual CFUNCTYPE and Java store alive through C return/free,
                # even when another local thread closes the identity meanwhile.
                callback_pins = (identity, getattr(identity, "_callback", None), getattr(identity, "_store", None))
                snapshot = None if operation == "close" else identity.status()
                request = {"op": operation, **payload}
                if snapshot is not None:
                    if snapshot.get("authenticated") is not True:
                        raise MobileIdentityError("identity.authenticated_scope_unavailable")
                    request["current"] = {key: snapshot[key] for key in _CURRENT}
            raw, buffer = identity._native.input(request)
            if len(raw) > 393_216:
                raise MobileIdentityError("server.client_request_invalid")
            first, second = ((_U8 * len(secret)).from_buffer(secret) for secret in secret_buffers)
            output, size = _PU8(), ctypes.c_size_t()
            try:
                # No Python auth/identity lock is held across native TLS I/O.
                called = True
                code = entry(handle, buffer, len(raw), first, len(secret_buffers[0]),
                    second, len(secret_buffers[1]), ctypes.byref(output), ctypes.byref(size))
                if code or not output or not 0 < size.value <= 1_048_576:
                    raise MobileIdentityError("server.client_response_invalid")
                result = json.loads(ctypes.string_at(output, size.value))
            finally:
                if output:
                    identity._native.library.yichen_identity_free(output, size.value)
            if type(result) is not dict or type(result.get("ok")) is not bool:
                raise MobileIdentityError("server.client_response_invalid")
            if "diagnostics" in result:
                diagnostics = _diagnostics(result["diagnostics"])
            if not result["ok"]:
                if (set(result) - {"ok", "error", "effect", "mutation_id", "diagnostics"}
                        or type(result.get("error")) is not str
                        or result.get("effect") not in ("no_effect", "unknown")
                        or ("mutation_id" in result and result["mutation_id"] != mutation)):
                    raise MobileIdentityError("server.client_response_invalid")
                return result
            if set(result) - {"ok", "result", "diagnostics"} or "result" not in result or type(result["result"]) is not dict:
                raise MobileIdentityError("server.client_response_invalid")
            with identity._lock:
                if handle != identity._handle:
                    raise MobileIdentityError("server.client_owner_stale")
                if snapshot is not None:
                    latest = identity.status()
                    if latest.get("authenticated") is not True or any(latest.get(key) != snapshot.get(key) for key in _FENCE):
                        raise MobileIdentityError("server.client_owner_stale")
            safe = result["result"]
            if operation != "close" and safe.get("native_generation") != snapshot["generation"]:
                raise MobileIdentityError("server.client_response_invalid")
            if operation not in ("join_prepare", "restore") and (safe.get("owner_handle") != payload.get("owner_handle") or safe.get("epoch") != payload.get("epoch")):
                raise MobileIdentityError("server.client_response_invalid")
            _verified_authentication(safe)
            if guest and action is not None:
                if (set(safe) != {"owner_handle", "epoch", "native_generation", "verified_authentication",
                        "source_workspace_id", "result"} or not _hex(safe["source_workspace_id"], 32)
                        or type(safe["result"]) is not dict or set(safe["result"]) != {"content_id", "action", "data"}
                        or safe["result"]["content_id"] != "server.conversation" or safe["result"]["action"] != action):
                    raise MobileIdentityError("server.client_response_invalid")
            elif guest and (set(safe) != {"owner_handle", "epoch", "native_generation", "verified_authentication",
                            "source_workspace_id", "media_ref", "local_path"} or not _hex(safe["source_workspace_id"], 32)
                            or type(safe["media_ref"]) is not dict or type(safe["local_path"]) is not str):
                raise MobileIdentityError("server.client_response_invalid")
            return result
        except MobileIdentityError as error:
            failure = self._failure(error.code, risky and called, mutation)
            if diagnostics is not None:
                failure["diagnostics"] = diagnostics
            return failure
        except Exception:
            failure = self._failure("server.client_response_invalid", risky and called, mutation)
            if diagnostics is not None:
                failure["diagnostics"] = diagnostics
            return failure
        finally:
            raw[:] = b"\0" * len(raw)
            for secret in secret_buffers:
                secret[:] = b"\0" * len(secret)
            for secret in secrets:
                if type(secret) is bytearray:
                    secret[:] = b"\0" * len(secret)
            callback_pins = None
