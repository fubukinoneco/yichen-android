"""Trusted Android host adapter for the ORIGINAL Rust .yid and credential core.

No Python cryptography or production plaintext secret store is provided. Java
Keystore callbacks and authoritative SQLite callbacks are injected by the host,
never accepted from model-generated tool arguments.
"""
from __future__ import annotations

import ctypes
import json
import math
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable


class MobileIdentityError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ProtectedStoreError(RuntimeError):
    def __init__(self, code: int = 3) -> None:
        self.code = code if code in (1, 2, 3, 4) else 3
        super().__init__(f"identity.protected_store.{self.code}")


class AndroidKeystoreSecretStore:
    """Wrap a host-constructed MobileIdentitySecretStore Java instance."""

    provider_name = "android-keystore-aes-gcm-v1"

    def __init__(self, java_store: Any) -> None:
        if str(java_store.providerName()) != self.provider_name or java_store.protocolVersion() != 1:
            raise MobileIdentityError("identity.protected_store_provider_invalid")
        self._java = java_store
        self.hardware_fingerprint = str(java_store.hardwareFingerprint())
        self.device_type = str(java_store.deviceType())
        self.library_path = str(java_store.nativeLibraryPath())

    @staticmethod
    def _java_bytes(value: bytes | bytearray) -> Any:
        from java import jarray, jbyte

        return jarray(jbyte)([item if item < 128 else item - 256 for item in value])

    def store_new(self, reference: str, secret: bytearray) -> None:
        material = self._java_bytes(secret)
        try:
            code = int(self._java.storeNew(reference, material))
            if code:
                raise ProtectedStoreError(code)
        finally:
            self._java.forgetSecret(material)

    def load(self, reference: str) -> bytearray:
        result = self._java.loadSecretResult(reference)
        code = int(result.getCode())
        if code:
            raise ProtectedStoreError(code)
        material = result.getSecret()
        if material is None:
            raise ProtectedStoreError(4)
        try:
            return bytearray((int(item) & 255) for item in material)
        finally:
            self._java.forgetSecret(material)

    def delete(self, reference: str) -> None:
        code = int(self._java.deleteSecret(reference))
        if code:
            raise ProtectedStoreError(code)

    def _replace_server_account_grant(self, reference: str, secret: bytearray) -> None:
        if (not _server_account_reference(reference) or type(secret) is not bytearray
                or not 0 < len(secret) <= 65_536):
            raise ProtectedStoreError(4)
        replace = getattr(self._java, "replaceServerAccountGrant", None)
        if not callable(replace):
            raise ProtectedStoreError(3)
        material = self._java_bytes(secret)
        try:
            code = int(replace(reference, material))
            if code:
                raise ProtectedStoreError(code)
        finally:
            self._java.forgetSecret(material)

    def protection_info(self) -> dict[str, Any]:
        return json.loads(str(self._java.protectionInfo()))


def _server_account_reference(reference: Any) -> bool:
    return (type(reference) is str and reference.startswith("serveraccount.")
        and len(reference) == len("serveraccount.") + 64
        and all(char in "0123456789abcdef" for char in reference[len("serveraccount."):]))


_STORE_SERVER_ACCOUNT_REPLACE = 4
_U8 = ctypes.c_ubyte
_PU8 = ctypes.POINTER(_U8)
_STORE_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
    _PU8, ctypes.c_size_t, _PU8, ctypes.c_size_t, _PU8, ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t))
_PERSIST_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, _PU8, ctypes.c_size_t)
_NULL_PERSIST = _PERSIST_CALLBACK(0)
_GOVERNANCE_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, _PU8,
    ctypes.c_size_t, _PU8, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
_APPEARANCE_SOURCE_CHECK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
_CANONICAL_MAX_INPUT_BYTES = 10_485_760
_CANONICAL_MAX_RESPONSE_BYTES = 25_165_824


class _NativeLibrary:
    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        name = os.fspath(path) if path is not None else "libyichen_identity_bridge.so"
        try:
            self.library = ctypes.CDLL(name)
            lib = self.library
            lib.yichen_identity_bridge_version.argtypes = []
            lib.yichen_identity_bridge_version.restype = ctypes.c_uint32
            if lib.yichen_identity_bridge_version() != 1:
                raise MobileIdentityError("identity.native_bridge_version_invalid")
            lib.yichen_identity_open.argtypes = [_PU8, ctypes.c_size_t, _STORE_CALLBACK, ctypes.c_void_p]
            lib.yichen_identity_open.restype = ctypes.c_uint64
            lib.yichen_identity_call.argtypes = [ctypes.c_uint64, _PU8, ctypes.c_size_t,
                _PERSIST_CALLBACK, ctypes.c_void_p, ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            lib.yichen_identity_call.restype = ctypes.c_int
            lib.yichen_identity_close.argtypes = [ctypes.c_uint64]
            lib.yichen_identity_close.restype = None
            lib.yichen_identity_free.argtypes = [_PU8, ctypes.c_size_t]
            lib.yichen_identity_free.restype = None
            lib.yichen_identity_canonical_json.argtypes = [_PU8, ctypes.c_size_t,
                ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            lib.yichen_identity_canonical_json.restype = ctypes.c_int
        except (OSError, AttributeError) as exc:
            raise MobileIdentityError("identity.native_bridge_unavailable") from exc
        # Older installed libraries remain usable for identity, but never emulate governance.
        self.governance_entry = getattr(lib, "yichen_identity_governance_call", None)
        if self.governance_entry is not None:
            self.governance_entry.argtypes = [ctypes.c_uint64, _PU8, ctypes.c_size_t,
                _GOVERNANCE_CALLBACK, ctypes.c_void_p, ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            self.governance_entry.restype = ctypes.c_int
        self.appearance_upload_entry = getattr(lib, "yichen_identity_appearance_upload", None)
        if self.appearance_upload_entry is not None:
            self.appearance_upload_entry.argtypes = [ctypes.c_uint64, _PU8, ctypes.c_size_t,
                _PU8, ctypes.c_size_t, _APPEARANCE_SOURCE_CHECK, ctypes.c_void_p,
                ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            self.appearance_upload_entry.restype = ctypes.c_int
        self.server_member_entry = getattr(lib, "yichen_identity_server_member_call", None)
        self.conversation_media_entry = getattr(lib, "yichen_identity_conversation_media_call", None)
        if self.conversation_media_entry is not None:
            self.conversation_media_entry.argtypes = [ctypes.c_uint64, _PU8, ctypes.c_size_t,
                ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            self.conversation_media_entry.restype = ctypes.c_int
        if self.server_member_entry is not None:
            self.server_member_entry.argtypes = [ctypes.c_uint64, _PU8, ctypes.c_size_t,
                _PU8, ctypes.c_size_t, _PU8, ctypes.c_size_t,
                ctypes.POINTER(_PU8), ctypes.POINTER(ctypes.c_size_t)]
            self.server_member_entry.restype = ctypes.c_int

    @staticmethod
    def input(value: Any) -> tuple[bytearray, Any]:
        raw = bytearray(json.dumps(value, ensure_ascii=False, allow_nan=False,
            separators=(",", ":")).encode("utf-8"))
        return raw, (_U8 * len(raw)).from_buffer(raw)

    def consume(self, code: int, output: _PU8, size: int, *, max_size: int = 16_777_216) -> Any:
        try:
            if code or not output or not 0 < size <= max_size:
                raise MobileIdentityError("identity.native_response_invalid")
            result = json.loads(ctypes.string_at(output, size))
            if not isinstance(result, dict) or type(result.get("ok")) is not bool:
                raise MobileIdentityError("identity.native_response_invalid")
            if not result["ok"]:
                error = result.get("error")
                raise MobileIdentityError(error if isinstance(error, str) else "identity.native_response_invalid")
            return result["result"]
        finally:
            if output:
                self.library.yichen_identity_free(output, size)


class RustCanonicalJson:
    """Exact original canonical.rs serializer, including Ryu f64 formatting."""

    def __init__(self, library_path: str | os.PathLike[str] | None = None) -> None:
        self._native = _NativeLibrary(library_path)

    @staticmethod
    def _input_size(value: Any) -> int:
        return len(json.dumps(value, ensure_ascii=False, allow_nan=False,
            separators=(",", ":")).encode("utf-8"))

    def _single(self, value: Any) -> bytes:
        raw, buffer = self._native.input(value)
        output, size = _PU8(), ctypes.c_size_t()
        try:
            if len(raw) > _CANONICAL_MAX_INPUT_BYTES:
                raise MobileIdentityError("xingshi.formal.canonical_scalar_exceeds_budget")
            code = self._native.library.yichen_identity_canonical_json(buffer, len(raw), ctypes.byref(output), ctypes.byref(size))
            result = self._native.consume(code, output, size.value, max_size=_CANONICAL_MAX_RESPONSE_BYTES)
            return result["canonical"].encode("utf-8")
        finally:
            ctypes.memset(buffer, 0, len(raw))

    def serialize(self, value: Any) -> bytes:
        sizes: dict[int, int] = {}

        def validate(item: Any, depth: int = 0) -> int:
            if depth > 120:
                raise MobileIdentityError("xingshi.formal.json_depth_invalid")
            if isinstance(item, list):
                size = 2 + max(0, len(item) - 1)
                for child in item:
                    size += validate(child, depth + 1)
                sizes[id(item)] = size
                return size
            if isinstance(item, dict) and all(isinstance(key, str) for key in item):
                size = 2 + max(0, len(item) - 1)
                for key, child in item.items():
                    size += validate(key, depth + 1) + 1 + validate(child, depth + 1)
                sizes[id(item)] = size
                return size
            if item is not None and type(item) not in (bool, int, float) and not isinstance(item, str):
                raise MobileIdentityError("xingshi.formal.json_invalid")
            if type(item) is float and not math.isfinite(item):
                raise MobileIdentityError("xingshi.formal.json_invalid")
            size = self._input_size(item)
            if size > _CANONICAL_MAX_INPUT_BYTES:
                raise MobileIdentityError("xingshi.formal.canonical_scalar_exceeds_budget")
            return size

        def input_size(item: Any) -> int:
            return sizes[id(item)] if isinstance(item, (list, dict)) else self._input_size(item)

        def append(item: Any, output: bytearray) -> None:
            if input_size(item) <= _CANONICAL_MAX_INPUT_BYTES:
                output.extend(self._single(item))
                return

            # Native canonicalization is compositional; only its container
            # delimiters are joined here. Scalars never leave the native path.
            is_object = isinstance(item, dict)
            opening, closing = (b"{", b"}") if is_object else (b"[", b"]")
            output.extend(opening)
            batch = {} if is_object else []
            batch_size, emitted = 2, False

            def separator() -> None:
                nonlocal emitted
                if emitted:
                    output.extend(b",")
                emitted = True

            def flush() -> None:
                nonlocal batch, batch_size
                if not batch:
                    return
                canonical = self._single(batch)
                if not canonical.startswith(opening) or not canonical.endswith(closing):
                    raise MobileIdentityError("identity.native_response_invalid")
                separator()
                output.extend(memoryview(canonical)[1:-1])
                batch = {} if is_object else []
                batch_size = 2

            keys = sorted(item, key=lambda key: key.encode("utf-8")) if is_object else range(len(item))
            for key in keys:
                child = item[key]
                child_size = input_size(child)
                member_size = child_size + (self._input_size(key) + 1 if is_object else 0)
                if batch_size + bool(batch) + member_size > _CANONICAL_MAX_INPUT_BYTES:
                    flush()
                if 2 + member_size > _CANONICAL_MAX_INPUT_BYTES:
                    separator()
                    if is_object:
                        output.extend(self._single(key))
                        output.extend(b":")
                    append(child, output)
                else:
                    batch_size += bool(batch) + member_size
                    if is_object:
                        batch[key] = child
                    else:
                        batch.append(child)
            flush()
            output.extend(closing)

        try:
            size = validate(value)
            if size <= _CANONICAL_MAX_INPUT_BYTES:
                return self._single(value)
            output = bytearray()
            append(value, output)
            return bytes(output)
        except MemoryError as exc:
            raise MobileIdentityError("xingshi.formal.canonical_memory_budget_exceeded") from exc
        except (UnicodeError, ValueError, OverflowError) as exc:
            raise MobileIdentityError("xingshi.formal.json_invalid") from exc


class MobileIdentityHost:
    def __init__(self, root: str | os.PathLike[str], secret_store: Any,
                 library_path: str | os.PathLike[str] | None = None, *,
                 allow_test_store: bool = False) -> None:
        if hasattr(secret_store, "providerName"):
            secret_store = AndroidKeystoreSecretStore(secret_store)
        if getattr(secret_store, "provider_name", None) != AndroidKeystoreSecretStore.provider_name:
            if not allow_test_store or getattr(secret_store, "provider_name", None) != "test-only-memory":
                raise MobileIdentityError("identity.protected_store_required")
        self._store = secret_store
        resolved = library_path or getattr(secret_store, "library_path", None)
        self.library_path = os.fspath(resolved) if resolved is not None else "libyichen_identity_bridge.so"
        self._native = _NativeLibrary(self.library_path)
        self._lock = threading.RLock()
        self._in_callback = False
        self._auth_operation_depth = 0
        self._appearance_callback_state = threading.local()
        self._handle = 0
        self._callback = _STORE_CALLBACK(self._store_call)
        raw, buffer = self._native.input({"root":str(Path(root).absolute()),
            "hardware_fingerprint":str(secret_store.hardware_fingerprint)})
        try:
            self._handle = self._native.library.yichen_identity_open(buffer, len(raw), self._callback, None)
        finally:
            raw[:] = b"\0" * len(raw)
        if not self._handle:
            raise MobileIdentityError("identity.host_open_failed")
        if isinstance(self._store, AndroidKeystoreSecretStore):
            try:
                self._resume_vault = self._store._java.resumeVault()
                if int(self._resume_vault.attach(self._handle)) != 0:
                    self._resume_vault = None
            except Exception:
                # Normal password identity remains usable; the native resume port stays unavailable.
                self._resume_vault = None

    @property
    def canonical_port(self) -> RustCanonicalJson:
        return RustCanonicalJson(self.library_path)

    @property
    def governance_supported(self) -> bool:
        return self._native.governance_entry is not None

    def governance_call(self, request: dict[str, Any], repository: Callable[[dict[str, Any]], Any]) -> Any:
        """Internal native policy entry; repository callbacks cannot reenter identity."""
        import sqlite3

        with self._lock:
            if not self._handle or self._in_callback or getattr(self._appearance_callback_state, "active", False):
                raise MobileIdentityError("identity.host_unavailable")
            entry = self._native.governance_entry
            if entry is None:
                raise MobileIdentityError("beichen.governance.native_unavailable")

            def dispatch(_context, pointer, size, output, capacity, written):
                self._in_callback = True
                try:
                    written[0] = 0
                    if not 0 < size <= 6_291_456:
                        return 2
                    operation = json.loads(ctypes.string_at(pointer, size))
                    if not isinstance(operation, dict):
                        return 2
                    result = repository(operation)
                    raw = json.dumps(result, ensure_ascii=False, allow_nan=False,
                        separators=(",", ":")).encode("utf-8")
                    if not 0 < len(raw) <= capacity:
                        return 2
                    ctypes.memmove(output, raw, len(raw))
                    written[0] = len(raw)
                    return 0
                except sqlite3.IntegrityError:
                    return 3
                except (ValueError, TypeError, KeyError, RuntimeError):
                    return 2
                except LookupError:
                    return 4
                except Exception:
                    return 1
                finally:
                    self._in_callback = False

            callback = _GOVERNANCE_CALLBACK(dispatch)
            raw, buffer = self._native.input(request)
            output, size = _PU8(), ctypes.c_size_t()
            try:
                code = entry(self._handle, buffer, len(raw), callback, None,
                    ctypes.byref(output), ctypes.byref(size))
                return self._native.consume(code, output, size.value)
            finally:
                raw[:] = b"\0" * len(raw)

    def _store_call(self, _context: Any, operation: int, reference_ptr: Any,
                    reference_size: int, input_ptr: Any, input_size: int,
                    output_ptr: Any, output_capacity: int, output_size: Any) -> int:
        material = bytearray()
        self._in_callback = True
        try:
            output_size[0] = 0
            if operation == _STORE_SERVER_ACCOUNT_REPLACE and (
                    reference_size != len("serveraccount.") + 64 or not reference_ptr
                    or not 0 < input_size <= 65_536 or not input_ptr or output_capacity != 0):
                return 4
            reference = ctypes.string_at(reference_ptr, reference_size).decode("ascii")
            if operation == 1:
                material = bytearray(ctypes.string_at(input_ptr, input_size))
                self._store.store_new(reference, material)
            elif operation == 2:
                material = self._store.load(reference)
                if not isinstance(material, bytearray) or not 0 < len(material) <= output_capacity:
                    return 4
                view = (_U8 * len(material)).from_buffer(material)
                ctypes.memmove(output_ptr, view, len(material))
                output_size[0] = len(material)
            elif operation == 3:
                self._store.delete(reference)
            elif operation == _STORE_SERVER_ACCOUNT_REPLACE:
                if not _server_account_reference(reference):
                    return 4
                if not isinstance(self._store, AndroidKeystoreSecretStore):
                    return 3
                material = bytearray(ctypes.string_at(input_ptr, input_size))
                self._store._replace_server_account_grant(reference, material)
            else:
                return 3
            return 0
        except ProtectedStoreError as exc:
            return exc.code
        except Exception:
            return 3
        finally:
            material[:] = b"\0" * len(material)
            self._in_callback = False

    def _call(self, request: dict[str, Any], persist: Callable[[Any, dict[str, Any]], None] | None = None) -> Any:
        with self._lock:
            if not self._handle or self._in_callback or getattr(self._appearance_callback_state, "active", False):
                raise MobileIdentityError("identity.host_unavailable")
            if self._auth_operation_depth and request.get("op") in {
                "lock", "create", "import", "unlock", "confirm_backup", "remember_login",
                "resume_login", "forget_remembered_login", "remember_login_status"
            }:
                raise MobileIdentityError("identity.authenticated_operation_active")
            callback_error: list[Exception] = []
            def commit(_context: Any, pointer: Any, size: int) -> int:
                self._in_callback = True
                try:
                    envelope = json.loads(ctypes.string_at(pointer, size))
                    assert persist is not None
                    persist(envelope["previous"], envelope["next"])
                    return 0
                except Exception as exc:
                    callback_error.append(exc)
                    return 1
                finally:
                    self._in_callback = False

            callback = _PERSIST_CALLBACK(commit) if persist is not None else _NULL_PERSIST
            raw, buffer = self._native.input(request)
            output, size = _PU8(), ctypes.c_size_t()
            try:
                code = self._native.library.yichen_identity_call(self._handle, buffer, len(raw), callback,
                    None, ctypes.byref(output), ctypes.byref(size))
                try:
                    result = self._native.consume(code, output, size.value)
                except MobileIdentityError as exc:
                    if callback_error:
                        raise MobileIdentityError("governance_credential.persistence_failed") from callback_error[0]
                    raise exc
                return result
            finally:
                raw[:] = b"\0" * len(raw)
                request.pop("password", None)

    def status(self) -> dict[str, Any]:
        return self._call({"op":"status"})

    def _workspace_call(self, operation: str, **payload: Any) -> dict[str, Any]:
        # Callers never supply current: it comes from the protected native session.
        with self.authenticated_operation() as snapshot:
            current = {key: snapshot[key] for key in (
                "generation", "auth_session_id", "formal_person_id", "workspace_database_key")}
            result = self._call({"op": operation, "current": current, **payload})
            if not isinstance(result, dict) or result.get("native_generation") != snapshot["generation"]:
                raise MobileIdentityError("workspace.scope_changed")
            return result

    def pixel_appearance_version(self, manifest_json: str) -> dict[str, Any]:
        """Local rendering/version data, not asset or publication authority."""
        return self._workspace_call("pixel_appearance_version", manifest_json=manifest_json)

    def workspace_appearance_capture(self, owner_session_handle: str, peer_handle: str,
                                     credential_binding: str, session: dict[str, Any]) -> dict[str, Any]:
        """Only the private successful PDI session owner supplies these original values."""
        return self._workspace_call("appearance_control_capture_private",
            owner_session_handle=owner_session_handle, peer_handle=peer_handle,
            credential_binding=credential_binding, session=session)

    def workspace_appearance_authorize(self, owner_session_handle: str,
                                       session_capture_handle: str) -> dict[str, Any]:
        return self._workspace_call("appearance_control_authorize_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle)

    def workspace_appearance_task_capture(self, owner_session_handle: str,
                                          session_capture_handle: str, binding: dict[str, Any],
                                          enqueue: dict[str, Any]) -> dict[str, Any]:
        return self._workspace_call("appearance_control_task_capture_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle,
            binding=binding, enqueue=enqueue)

    def workspace_appearance_prepare(self, owner_session_handle: str, session_capture_handle: str,
                                     task_handle: str, action: dict[str, Any]) -> dict[str, Any]:
        return self._workspace_call("appearance_control_prepare_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle,
            task_handle=task_handle, action=action)

    def workspace_appearance_decode(self, owner_session_handle: str, session_capture_handle: str,
                                    task_handle: str, prepared_handle: str,
                                    response_data: Any) -> dict[str, Any]:
        return self._workspace_call("appearance_control_decode_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle,
            task_handle=task_handle, prepared_handle=prepared_handle, response_data=response_data)

    def workspace_appearance_validate_manifest(self, owner_session_handle: str,
                                               session_capture_handle: str,
                                               expected_source_ref: dict[str, Any],
                                               expected_content_version: str,
                                               manifest_json: str) -> dict[str, Any]:
        """Pure content validation behind the original private session; no readable-asset grant."""
        return self._workspace_call("appearance_metadata_validate_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle,
            expected_source_ref=expected_source_ref, expected_content_version=expected_content_version,
            manifest_json=manifest_json)

    def workspace_appearance_retire(self, owner_session_handle: str, session_capture_handle: str,
                                    target: dict[str, Any]) -> dict[str, Any]:
        # Cleanup must still work after logout or expiry; it cannot issue permission.
        result = self._call({"op": "appearance_control_retire_private",
            "owner_session_handle": owner_session_handle,
            "session_capture_handle": session_capture_handle, "target": target})
        if (not isinstance(result, dict) or result.get("retired") is not True
                or type(result.get("native_generation")) is not int):
            raise MobileIdentityError("workspace.native_response_invalid")
        return result

    def workspace_appearance_transport_capture(self, owner_session_handle: str,
                                               session_capture_handle: str, transport_epoch: int,
                                               remote_address: dict[str, Any]) -> dict[str, Any]:
        return self._workspace_call("appearance_transport_capture_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle,
            transport_epoch=transport_epoch, remote_address=remote_address)

    def workspace_appearance_transport_retire(self, owner_session_handle: str,
                                              session_capture_handle: str, transport_epoch: int) -> dict[str, Any]:
        result = self._call({"op": "appearance_transport_retire_private",
            "owner_session_handle": owner_session_handle, "session_capture_handle": session_capture_handle,
            "transport_epoch": transport_epoch})
        if (not isinstance(result, dict) or result.get("retired") is not True
                or type(result.get("native_generation")) is not int):
            raise MobileIdentityError("workspace.native_response_invalid")
        return result

    def workspace_appearance_publication(self, operation: str, owner_session_handle: str,
                                         session_capture_handle: str, payload: dict[str, Any]) -> dict[str, Any]:
        shapes = {"capture": {"manifest_json"}, "prepare": {"publication_handle", "action"},
            "decode": {"publication_handle", "request_id", "response_data"},
            "asset": {"publication_handle", "asset_id"}, "next": {"publication_handle", "task_handle"}}
        if type(operation) is not str or operation not in shapes or type(payload) is not dict or set(payload) != shapes[operation]:
            raise MobileIdentityError("workspace.request_invalid")
        from mobile_appearance_diagnostics import project_result
        return project_result(self._workspace_call("appearance_publication_" + operation + "_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle, **payload))

    def workspace_conversation_media_call(self, owner_session_handle: str, session_capture_handle: str,
                                         transport_epoch: int, command: dict[str, Any]) -> dict[str, Any]:
        """Private original-session adapter; no caller identity or network endpoint."""
        with self._lock:
            if self._auth_operation_depth or self._in_callback:
                raise MobileIdentityError("identity.authenticated_operation_active")
            snapshot = self.status()
            if snapshot.get("authenticated") is not True:
                raise MobileIdentityError("identity.authenticated_scope_unavailable")
            entry = self._native.conversation_media_entry
            if entry is None:
                raise MobileIdentityError("workspace.media_transfer_unavailable")
            handle = self._handle
            request = {"current": {key: snapshot[key] for key in (
                "generation", "auth_session_id", "formal_person_id", "workspace_database_key")},
                "owner_session_handle": owner_session_handle, "session_capture_handle": session_capture_handle,
                "transport_epoch": transport_epoch, "command": command}
        raw, buffer = self._native.input(request)
        output, size = _PU8(), ctypes.c_size_t()
        try:
            code = entry(handle, buffer, len(raw), ctypes.byref(output), ctypes.byref(size))
            result = self._native.consume(code, output, size.value, max_size=192 * 1024)
            with self._lock:
                current = self.status()
                if (self._handle != handle or current.get("authenticated") is not True
                        or any(current.get(key) != snapshot[key] for key in (
                            "generation", "auth_session_id", "formal_person_id", "workspace_database_key"))):
                    raise MobileIdentityError("transfer.effect_uncertain")
            if not isinstance(result, dict):
                raise MobileIdentityError("identity.native_response_invalid")
            return result
        finally:
            raw[:] = b"\0" * len(raw)

    def workspace_appearance_upload(self, owner_session_handle: str, session_capture_handle: str,
                                    task_handle: str, transport_epoch: int, raw_png: bytes | bytearray,
                                    source_current: Callable[[], bool]) -> dict[str, Any]:
        """Private source owner only: network runs without Python identity/auth locks."""
        if (type(raw_png) not in (bytes, bytearray) or not 0 < len(raw_png) <= 1_400_000
                or type(transport_epoch) is not int or not 0 <= transport_epoch < 2**64
                or not callable(source_current)):
            raise MobileIdentityError("workspace.request_invalid")
        fields = ("generation", "auth_session_id", "formal_person_id", "workspace_database_key",
                  "native_principal_id", "device_id")
        with self._lock:
            if self._auth_operation_depth or self._in_callback or getattr(self._appearance_callback_state, "active", False):
                raise MobileIdentityError("identity.authenticated_operation_active")
            snapshot = self.status()
            if snapshot.get("authenticated") is not True:
                raise MobileIdentityError("identity.authenticated_scope_unavailable")
            handle = self._handle
            entry = self._native.appearance_upload_entry
            if entry is None:
                raise MobileIdentityError("workspace.appearance_upload_unavailable")
            request = {"current": {key: snapshot[key] for key in fields[:4]},
                "owner_session_handle": owner_session_handle, "session_capture_handle": session_capture_handle,
                "task_handle": task_handle, "transport_epoch": transport_epoch}

        def check(_context):
            self._appearance_callback_state.active = True
            try:
                return 0 if source_current() is True else 1
            except Exception:
                return 1
            finally:
                self._appearance_callback_state.active = False

        callback = _APPEARANCE_SOURCE_CHECK(check)
        if check(None) != 0:
            raise MobileIdentityError("workspace.scope_changed")
        raw, buffer = self._native.input(request)
        png = bytearray(raw_png)
        png_buffer = (_U8 * len(png)).from_buffer(png)
        output, size = _PU8(), ctypes.c_size_t()
        try:
            if len(raw) > 16 * 1024:
                raise MobileIdentityError("workspace.request_invalid")
            try:
                code = entry(handle, buffer, len(raw), png_buffer, len(png), callback, None,
                    ctypes.byref(output), ctypes.byref(size))
                result = self._native.consume(code, output, size.value, max_size=16 * 1024)
            except MobileIdentityError as error:
                if error.code == "identity.native_response_invalid":
                    raise MobileIdentityError("transfer.effect_uncertain") from error
                raise
            except (ValueError, TypeError, KeyError, UnicodeError, ctypes.ArgumentError) as error:
                raise MobileIdentityError("transfer.effect_uncertain") from error
            if check(None) != 0:
                raise MobileIdentityError("transfer.effect_uncertain")
            try:
                with self._lock:
                    current = self.status()
                    if (self._handle != handle or current.get("authenticated") is not True
                            or any(current.get(key) != snapshot.get(key) for key in fields)):
                        raise MobileIdentityError("transfer.effect_uncertain")
            except MobileIdentityError as error:
                raise MobileIdentityError("transfer.effect_uncertain") from error
            from mobile_appearance_diagnostics import project
            observation = project(result.pop("appearance_observation", None)) if isinstance(result, dict) else None
            # The publication owner survives release of each bounded transport batch.
            if observation is not None and (observation["native_generation"] != snapshot["generation"]
                    or observation["asset_sha256"] != result.get("sha256")):
                observation = None
            if (not isinstance(result, dict) or set(result) != {"native_generation", "task_handle", "transport_epoch", "staged", "sha256", "byte_length"}
                    or type(result.get("native_generation")) is not int or result["native_generation"] != snapshot["generation"]
                    or result.get("task_handle") != task_handle or type(result.get("transport_epoch")) is not int
                    or result["transport_epoch"] != transport_epoch or result.get("staged") is not True
                    or type(result.get("byte_length")) is not int or result["byte_length"] != len(png)
                    or not isinstance(result.get("sha256"), str) or len(result["sha256"]) != 64
                    or any(char not in "0123456789abcdef" for char in result["sha256"])):
                raise MobileIdentityError("transfer.effect_uncertain")
            if observation is not None:
                result["appearance_observation"] = observation
            return result
        finally:
            raw[:] = b"\0" * len(raw)
            png[:] = b"\0" * len(png)

    def server_member_call(self, operation: str, payload: dict[str, Any],
                           account_password: bytearray | None = None,
                           join_password: bytearray | None = None) -> dict[str, Any]:
        from mobile_server_member import MobileServerMember
        return MobileServerMember(self).call(operation, payload, account_password, join_password)

    def workspace_appearance_recovery_prepare(self, owner_session_handle: str,
                                            session_capture_handle: str) -> dict[str, Any]:
        return self._workspace_call("appearance_recovery_prepare_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle)

    def workspace_appearance_recovery_decode(self, owner_session_handle: str,
                                           session_capture_handle: str, prepared_handle: str,
                                           response_data: dict[str, Any]) -> dict[str, Any]:
        return self._workspace_call("appearance_recovery_decode_private",
            owner_session_handle=owner_session_handle, session_capture_handle=session_capture_handle,
            prepared_handle=prepared_handle, response_data=response_data)

    def workspace_public_credential(self, *, peer_handle: str | None = None,
                                    hello: dict[str, Any] | None = None,
                                    client_version: str | None = None) -> dict[str, Any]:
        payload = {} if peer_handle is None and hello is None else {"peer_handle": peer_handle, "hello": hello}
        if client_version is not None:
            payload["client_version"] = client_version
        return self._workspace_call("workspace_public_credential", **payload)

    def workspace_verify_peer(self, peer: dict[str, Any]) -> dict[str, Any]:
        return self._workspace_call("workspace_verify_peer", peer=peer)

    def workspace_authorize_peer(self, peer_handle: str) -> dict[str, Any]:
        return self._workspace_call("workspace_authorize_peer", peer_handle=peer_handle)

    def workspace_session_contract(self, peer_handle: str) -> dict[str, Any]:
        """Private native handshake evidence, never a model-provided version label."""
        return self._workspace_call("workspace_session_contract", peer_handle=peer_handle)

    def workspace_challenge_proof(self, peer_handle: str, hello: dict[str, Any],
                                  challenge: dict[str, Any]) -> dict[str, Any]:
        return self._workspace_call("workspace_challenge_proof", peer_handle=peer_handle,
                                    hello=hello, challenge=challenge)

    @contextmanager
    def authenticated_operation(self, snapshot: dict[str, Any] | None = None):
        """Pin live auth across a short owner operation; never yield inside a Rust callback."""
        with self._lock:
            current = self.status()
            if not current["authenticated"]:
                raise MobileIdentityError("identity.authenticated_scope_unavailable")
            if snapshot is not None and any(snapshot.get(name) != current[name] for name in (
                "generation", "auth_session_id", "formal_person_id", "workspace_database_key",
                "native_principal_id", "device_id"
            )):
                raise MobileIdentityError("identity.authenticated_scope_mismatch")
            self._auth_operation_depth += 1
            try:
                yield current
            finally:
                self._auth_operation_depth -= 1

    def create(self, account_name: str, display_name: str, password: str, device_name: str,
               *, device_type: str | None = None, hardware_fingerprint: str | None = None) -> dict[str, Any]:
        self._check_fingerprint(hardware_fingerprint)
        return self._call({"op":"create", "account_name":account_name, "display_name":display_name,
            "password":password, "device_name":device_name,
            "device_type":device_type or getattr(self._store, "device_type", "phone")})

    def import_identity(self, package_bytes: bytes, account_name: str, password: str, device_name: str,
                        *, device_type: str | None = None, hardware_fingerprint: str | None = None) -> dict[str, Any]:
        self._check_fingerprint(hardware_fingerprint)
        return self._call({"op":"import", "package_bytes":list(package_bytes), "account_name":account_name,
            "password":password, "device_name":device_name,
            "device_type":device_type or getattr(self._store, "device_type", "phone")})

    def _check_fingerprint(self, fingerprint: str | None) -> None:
        if fingerprint is not None and fingerprint != self._store.hardware_fingerprint:
            raise MobileIdentityError("identity.device_binding_mismatch")

    def unlock(self, account_name: str, password: str) -> dict[str, Any]:
        return self._call({"op":"unlock", "account_name":account_name, "password":password})

    def confirm_backup(self, formal_person_id: str) -> dict[str, Any]:
        return self._call({"op":"confirm_backup", "formal_person_id":formal_person_id})

    def lock(self) -> dict[str, Any]:
        return self._call({"op":"lock"})

    def remember_login(self, duration_days: int) -> dict[str, Any]:
        if type(duration_days) is not int or duration_days not in (3, 7, 30):
            raise MobileIdentityError("identity.resume.duration_invalid")
        return self._call({"op":"remember_login", "duration_days":duration_days})

    def resume_login(self) -> dict[str, Any]:
        return self._call({"op":"resume_login"})

    def remember_login_status(self) -> dict[str, Any]:
        return self._call({"op":"remember_login_status"})

    def forget_remembered_login(self) -> dict[str, Any]:
        return self._call({"op":"forget_remembered_login"})

    def forget_bootstrap_password(self) -> None:
        self._call({"op":"forget_bootstrap_password"})

    def credentials_load(self, states: list[dict[str, Any]], bound_person_id: str) -> dict[str, Any]:
        """Call only after authoritative account/principal-to-PID binding resolution."""
        return self._call({"op":"credentials_load", "states":states, "bound_person_id":bound_person_id})

    def register_credential(self, voter_person_id: str, password: str | None = None, *,
                            persist: Callable[[dict[str, Any] | None, dict[str, Any]], None]) -> dict[str, Any]:
        if not callable(persist):
            raise MobileIdentityError("governance_credential.persistence_required")
        return self._call({"op":"register_credential", "voter_person_id":voter_person_id, "password":password}, persist)

    def issue_receipt(self, password: str, *, voter_person_id: str, proposal_id: str,
                      proposal_hash: str, purpose: str, decision: str = "yes") -> dict[str, Any]:
        return self._call({"op":"issue_receipt", "password":password, "voter_person_id":voter_person_id,
            "proposal_id":proposal_id, "proposal_hash":proposal_hash, "purpose":purpose, "decision":decision})

    def verify_receipt(self, receipt: dict[str, Any], *, voter_person_id: str, proposal_id: str,
                       proposal_hash: str, purpose: str, decision: str = "yes",
                       now_unix_ms: int | None = None) -> None:
        self._call({"op":"verify_receipt", "receipt":receipt, "voter_person_id":voter_person_id,
            "proposal_id":proposal_id, "proposal_hash":proposal_hash, "purpose":purpose, "decision":decision,
            "now_unix_ms":now_unix_ms})

    def seal_xingshi_migration_container(self, *, current, receipt, operation_id,
                                         proposal_hash, input_path, input_sha256):
        """Native whole-file operation; no key or plaintext frames cross this API."""
        return self._call({"op": "seal_xingshi_migration_container", "current": current,
            "receipt": receipt, "operation_id": operation_id, "proposal_hash": proposal_hash,
            "input_path": os.fspath(input_path), "input_sha256": input_sha256})

    def open_xingshi_migration_container(self, *, current, receipt, operation_id,
                                         proposal_hash, input_path, input_sha256, authorization_proposal):
        return self._call({"op": "open_xingshi_migration_container", "current": current,
            "receipt": receipt, "operation_id": operation_id, "proposal_hash": proposal_hash,
            "input_path": os.fspath(input_path), "input_sha256": input_sha256,
            "authorization_proposal": authorization_proposal})

    def release_xingshi_migration_container(self, *, current, operation_id):
        return self._call({"op": "release_xingshi_migration_container",
                           "current": current, "operation_id": operation_id})

    def authorize(self, scope: Any, *, action: str) -> None:
        """XingshiAccessPort: every owner call checks live Rust session and generation."""
        from xingshi_contracts import XingshiAccessDenied

        try:
            self._call({"op":"authorize", "generation":scope.auth_generation,
                "auth_session_id":scope.auth_session_id, "formal_person_id":scope.person_id,
                "workspace_database_key":scope.workspace_id})
        except (MobileIdentityError, AttributeError, TypeError) as exc:
            raise XingshiAccessDenied() from exc

    def close(self) -> None:
        with self._lock:
            if self._in_callback or self._auth_operation_depth or getattr(self._appearance_callback_state, "active", False):
                raise MobileIdentityError("identity.host_unavailable")
            if self._handle:
                self._native.library.yichen_identity_close(self._handle)
                self._handle = 0

    def __enter__(self) -> MobileIdentityHost:
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()
