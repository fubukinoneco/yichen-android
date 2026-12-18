"""In-process Android boundary. Domain execution remains in copied Beichen code."""
from __future__ import annotations

import json
import base64
import os
import re
import threading
import sys
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import urlsplit
from mobile_sqlite_temp import prepare_android_sqlite_temp as _prepare_android_sqlite_temp

_prepare_android_sqlite_temp()

from mobile_bridge_admission import BridgeOperationAdmission

_lock = threading.RLock()
_backup_admission = BridgeOperationAdmission()
_owner = None
_identity = None
_formal_host = None
_formal_binding = None
_formal_close_failed = False
_formal_initialization_failure = None
_xingshi_migration = None
_identity_root = None
_timezone_name = "UTC"
_component_host = None
_component_binding = None
_component_port = None
_component_images = None
_planning = None
_component_workbench = None
_component_pages = None
_authored_component_ports = {}
_channel_catalog = None
_workbench_catalog = None
_workbench_owner = None
_channel_vault = None
_conversation_target_port = None
_device_read_port = None
_meme_native_port = None
_meme_library = None
_meme_binding = None
_framework_sticker_library = None
_framework_sticker_binding = None
_journal_native_call = None
_phone_alarm_port = None
_speech_port = None
_user_attachment_port = None
_sequence_execution_port = None
_automatic_task_port = None
_process_admission_port = None
_process_admission = None


def _json(value):
    return json.dumps(value, ensure_ascii=False)


@_backup_admission.entry
def media_payload_cache(command_json: str, expected_auth_session_id=None, expected_generation=None) -> str:
    from mobile_media_payload_cache import MobileMediaPayloadCache, settle_idle_runs
    if not isinstance(command_json, str) or len(command_json) > 4096:
        raise ValueError("mobile.payload_cache.invalid")
    command = json.loads(command_json)
    if not isinstance(command, dict) or not isinstance(command.get("action"), str):
        raise ValueError("mobile.payload_cache.invalid")
    with _lock:
        identity = _require_identity()
        with identity.authenticated_operation() as snapshot:
            if (expected_auth_session_id is not None or expected_generation is not None) and (
                    snapshot["auth_session_id"] != expected_auth_session_id or snapshot["generation"] != expected_generation):
                raise ValueError("mobile.attachments.scope_changed")
            if command["action"] == "close_scope" and _owner is not None:
                try:
                    settle_idle_runs(_owner)
                except Exception:
                    pass
            cache = MobileMediaPayloadCache(identity)
            action = command.pop("action")
            return _json(cache.command(action, **command))


@_backup_admission.entry
def set_speech_port(port):
    global _speech_port
    with _lock:
        if _owner is not None or (_speech_port is not None and _speech_port is not port):
            raise RuntimeError("mobile.speech.native_port_rebind_denied")
        if not all(callable(getattr(port, name, None)) for name in
                   ("sessionToken", "healthJson", "invokeJson", "cancel", "consumeMicrophoneCaptureJson",
                    "isMicrophoneCaptureCurrent", "releaseMicrophoneCapture")):
            raise ValueError("mobile.speech.native_port_invalid")
        _speech_port = port


@_backup_admission.entry
def set_user_attachment_port(port):
    global _user_attachment_port
    with _lock:
        if _owner is not None or (_user_attachment_port is not None and port is not _user_attachment_port):
            raise RuntimeError("mobile.attachments.native_port_rebind_denied")
        if not callable(getattr(port, "consumeAttachmentsJson", None)):
            raise ValueError("mobile.attachments.native_port_invalid")
        _user_attachment_port = port


@_backup_admission.entry
def set_sequence_execution_port(port):
    global _sequence_execution_port
    with _lock:
        if _owner is not None or (_sequence_execution_port is not None and _sequence_execution_port is not port):
            raise RuntimeError("mobile.sequence.native_port_rebind_denied")
        if not all(callable(getattr(port, name, None)) for name in ("execute", "cancel")):
            raise ValueError("mobile.sequence.native_port_invalid")
        _sequence_execution_port = port


@_backup_admission.entry
def submit_with_attachments(text: str, session_id: str, work_mode_override: str, tokens_json: str) -> str:
    from mobile_user_attachments import consume_user_attachments
    if not isinstance(text, str) or len(text) > 32_768 or not session_id or len(session_id) > 128:
        raise ValueError("Invalid message or session.")
    if not isinstance(work_mode_override, str) or (work_mode_override and (
        len(work_mode_override) > 4096 or not work_mode_override.isascii()
        or not work_mode_override.isdecimal() or work_mode_override[0] == "0"
    )):
        raise ValueError("mobile.work_mode.selection_invalid")
    with _lock, _require_identity().authenticated_operation() as snapshot:
        owner = _require_owner()
        owner.trusted_submission_scope(session_id)
        attachments = consume_user_attachments(_user_attachment_port, tokens_json, session_id, snapshot, owner.root)
        return _json(owner.submit(text, session_id,
            int(work_mode_override) if work_mode_override else None, attachments=attachments))


@_backup_admission.entry
def set_automatic_task_port(port):
    global _automatic_task_port
    with _lock:
        if _owner is not None or (_automatic_task_port is not None and port is not _automatic_task_port):
            raise RuntimeError("mobile.schedule.native_port_rebind_denied")
        if not all(callable(getattr(port, name, None)) for name in
                   ("armAlarmJson", "executionAdmission", "publishActivity", "takeAlarmSignalJson")):
            raise ValueError("mobile.schedule.native_port_invalid")
        _automatic_task_port = port
        workbench = _workbench_owner
    from mobile_formal_diagnostics import configure_sink
    configure_sink(getattr(port, "recordFormalDiagnosticJson", None),
        enabled=getattr(port, "isXingshiDetailDebugEnabled", None))
    if workbench is not None:
        workbench.bind_activity_port(port)


@_backup_admission.entry
def identity_initialize(data_dir: str, secret_store, timezone_name: str = "UTC", channel_vault=None,
                        conversation_target_port=None, device_read_port=None, process_admission_port=None,
                        phone_alarm_port=None) -> str:
    global _identity, _identity_root, _timezone_name, _channel_vault, _conversation_target_port, _device_read_port
    global _process_admission_port, _phone_alarm_port, _journal_native_call, _meme_native_port
    from mobile_identity import MobileIdentityHost
    root = Path(data_dir).resolve()
    with _lock:
        from mobile_upgrade_checkpoint import preflight as upgrade_preflight, confirm_opened
        upgrade_preflight(root)
        if _identity is not None and _identity_root != root:
            raise RuntimeError("Identity host already belongs to another application directory.")
        if _identity is None:
            if _process_admission_port is not None and process_admission_port is not _process_admission_port:
                raise RuntimeError("mobile.cold_start.native_admission_changed")
            _process_admission_port = process_admission_port
            _conversation_target_port = conversation_target_port
            if device_read_port is not None:
                _meme_native_port = device_read_port
                _journal_native_call = getattr(device_read_port, "journalCallJson", None)
                from mobile_device_read_tools import AndroidDeviceReadPort
                _device_read_port = AndroidDeviceReadPort(device_read_port.agentReadJson,
                    control_call=getattr(device_read_port, "agentControlJson", None),
                    cancel_call=getattr(device_read_port, "cancelRun", None),
                    uploaded_images_call=getattr(device_read_port, "agentUploadedImagesJson", None),
                    personal_context_call=getattr(device_read_port, "personalContextJson", None),
                    documents_port=device_read_port, journal_port=device_read_port)
            if phone_alarm_port is not None:
                from mobile_phone_alarm import AndroidPhoneAlarmPort
                _phone_alarm_port = AndroidPhoneAlarmPort(phone_alarm_port.agentAlarmJson,
                    cancel_call=getattr(phone_alarm_port, "cancelRun", None))
            _identity = MobileIdentityHost(root / "identity", secret_store)
            _identity_root = root
            _timezone_name = timezone_name
            if _xingshi_migration is None and os.path.lexists(root / "backup-staging"):
                from mobile_xingshi_backup_owner import _reclaim_cold_preview_inputs
                _reclaim_cold_preview_inputs(root)
            if channel_vault is not None:
                from mobile_channel_vault import AndroidChannelCredentialVault
                try:
                    _channel_vault = AndroidChannelCredentialVault(channel_vault)
                except Exception:
                    # Optional credential retention must not break identity login.
                    _channel_vault = None
            try:
                _identity.resume_login()
            except Exception:
                # One startup attempt only. Password login remains the fallback;
                # the native host owns grant expiry/revocation and safe reason codes.
                pass
        else:
            snapshot = _identity.status()
            remembered = snapshot.get("remembered_login", {})
            if (snapshot.get("authenticated") is False and isinstance(remembered, dict)
                    and remembered.get("state") == "temporarily_unavailable"
                    and remembered.get("reason_code") == "identity.resume.device_locked"):
                try:
                    _identity.resume_login()
                except Exception:
                    pass
        result = _identity_snapshot(prepare_formal=True)
        result["upgrade_checkpoint"] = confirm_opened(root)
        try:
            from mobile_sqlite_temp import startup_diagnostic
            result["private_sqlite_startup"] = startup_diagnostic()
        except Exception:
            pass
        return _json(result)


def _require_identity():
    if _identity is None:
        raise RuntimeError("The Android identity host has not been initialized.")
    return _identity


def _require_identity_change_allowed():
    if _owner is not None:
        raise RuntimeError("Close active tasks before changing identity.")
    if _workbench_owner is not None and not _workbench_owner.identity_change_allowed():
        raise RuntimeError("mobile.workbench.cleanup_not_proven")


def _discard_formal_host():
    global _formal_host, _formal_binding, _formal_close_failed, _formal_initialization_failure
    if _formal_host is not None:
        try:
            _formal_host.close()
        except BaseException:
            _formal_close_failed = True
            raise
    _formal_host = None
    _formal_binding = None
    _formal_close_failed = False
    if not (_formal_initialization_failure or {}).get("restart_required"):
        _formal_initialization_failure = None


def _ensure_formal_host():
    if _owner is not None and (not _owner._configuration_active or _owner._close_failed):
        raise RuntimeError("The previous runtime has not completed clean shutdown.")
    return _ensure_management_host()


def _ensure_management_host():
    global _formal_host, _formal_binding, _process_admission, _formal_initialization_failure
    from mobile_formal_host import MobileFormalHost
    from mobile_identity import RustCanonicalJson

    identity = _require_identity()
    with identity.authenticated_operation() as snapshot:
        binding = tuple(snapshot[field] for field in (
            "identity_directory", "formal_person_id", "workspace_database_key",
            "native_principal_id", "auth_session_id", "generation", "device_id",
        ))
        if (_formal_initialization_failure or {}).get("restart_required"):
            raise RuntimeError(_formal_initialization_failure["code"])
        if _formal_host is not None:
            if _formal_close_failed or _formal_binding != binding:
                _require_identity_change_allowed()
                _discard_formal_host()
            else:
                if _owner is not None and _owner.formal_host is not _formal_host:
                    raise RuntimeError("The model runtime belongs to another formal host.")
                _formal_host.governance.authorize(_formal_host.scope, action="governance.status")
                return _formal_host
        if _identity_root is None:
            raise RuntimeError("The Android identity directory is unavailable.")
        directory = Path(snapshot["identity_directory"]).resolve()
        try:
            # Rust may return a Windows verbatim path for the same directory.
            # Compare filesystem identity, not differing lexical path prefixes.
            identity_directory = (_identity_root / "identity").resolve()
            if not any(parent.samefile(identity_directory) for parent in directory.parents):
                raise ValueError("Identity root does not contain this directory.")
        except (OSError, ValueError) as error:
            raise RuntimeError("Identity belongs to another application directory.") from error
        domain_root = directory / "mobile_runtime"
        domain_root.mkdir(parents=True, exist_ok=True)
        from mobile_xingshi_namespace import reconcile_namespace_startup
        registry = reconcile_namespace_startup(sys.modules[__name__], domain_root, snapshot)
        formal = MobileFormalHost(domain_root, identity,
            canonical_port=RustCanonicalJson(identity.library_path), timezone_name=_timezone_name,
            namespace_registry=registry)
        if _process_admission_port is not None:
            try:
                if _process_admission is None:
                    if _owner is not None or _workbench_owner is not None:
                        raise RuntimeError("mobile.cold_start.worker_already_constructed")
                    from mobile_process_admission import NativeProcessAdmission
                    from mobile_cold_start import MobileColdStart
                    _process_admission = NativeProcessAdmission(
                        _process_admission_port, identity, formal.scope, domain_root)
                    MobileColdStart(domain_root, formal, process_admission=_process_admission).run()
                _process_admission.require_ready(formal)
            except BaseException as error:
                _formal_initialization_failure = {
                    "binding": binding, "code": _identity_failure_code(error), "restart_required": True,
                }
                try:
                    if _process_admission is not None:
                        _process_admission.fail("mobile.cold_start.initialization_failed")
                finally:
                    formal.close()
                raise
        _formal_host, _formal_binding = formal, binding
        return formal


def _identity_failure_code(error):
    for code in (str(error), getattr(error, "code", None)):
        if (isinstance(code, str) and re.fullmatch(r"[a-z][A-Za-z0-9_.-]{1,160}", code)
                and code.startswith(("identity.", "mobile.", "xingshi.", "beichen.", "governance_credential."))):
            return code
    return "mobile.identity.formal_initialization_failed"


def _identity_snapshot(*, prepare_formal=False):
    global _formal_initialization_failure
    snapshot = _require_identity().status()
    if _backup_admission._poisoned:
        failure = _formal_initialization_failure or {}
        completed = bool(failure.get("restore_completed"))
        return {**snapshot, "formal_ready": False,
                "formal_error_code": failure.get("code") if completed else "mobile.xingshi_backup.cleanup_unknown",
                "formal_restart_required": True, "formal_restore_completed": completed}
    if snapshot.get("authenticated") is True:
        binding = tuple(snapshot[field] for field in (
            "identity_directory", "formal_person_id", "workspace_database_key",
            "native_principal_id", "auth_session_id", "generation", "device_id",
        ))
        failure = _formal_initialization_failure
        if failure is not None and not failure["restart_required"] and failure["binding"] != binding:
            failure = _formal_initialization_failure = None
        if prepare_formal and failure is None:
            try:
                _ensure_formal_host()
            except Exception as error:
                failure = _formal_initialization_failure
                if failure is None:
                    failure = _formal_initialization_failure = {
                        "binding": binding, "code": _identity_failure_code(error), "restart_required": False,
                    }
                # Formal setup cannot turn a verified native session into a password failure.
                snapshot = _require_identity().status()
                if snapshot.get("authenticated") is not True:
                    return {**_identity_snapshot(), "formal_ready": False, "formal_error_code": failure["code"],
                            "formal_restart_required": failure["restart_required"]}
        ready = (failure is None and _formal_host is not None and _formal_binding == binding and not _formal_close_failed
                 and not (_owner is not None and (not _owner._configuration_active or _owner._close_failed)))
        return {**snapshot, "formal_ready": ready,
                "formal_error_code": failure["code"] if failure is not None else (
                    None if ready else "mobile.identity.formal_not_ready"),
                "formal_restart_required": failure["restart_required"] if failure is not None else False,
                "formal_restore_completed": bool((failure or {}).get("restore_completed"))}
    cleanup_failed = False
    if _workbench_owner is not None:
        try:
            _workbench_owner.revoke_for_identity_lock()
        except Exception:
            cleanup_failed = True
    for cleanup in (_stop_model_runtime, _discard_components, _discard_formal_host):
        try:
            cleanup()
        except Exception:
            cleanup_failed = True
    failure = _formal_initialization_failure or {}
    return {**snapshot, "formal_ready": False, "runtime_cleanup_warning": cleanup_failed,
            "formal_error_code": failure.get("code"),
            "formal_restart_required": bool(failure.get("restart_required")),
            "formal_restore_completed": bool(failure.get("restore_completed"))}


@_backup_admission.entry
def identity_status() -> str:
    with _lock:
        return _json(_identity_snapshot())


@_backup_admission.entry
def identity_create(account_name: str, display_name: str, password: str, device_name: str) -> str:
    with _lock:
        _require_identity_change_allowed()
        _discard_components()
        _discard_formal_host()
        _require_identity().create(account_name, display_name, password, device_name)
        return _json(_identity_snapshot(prepare_formal=True))


@_backup_admission.entry
def identity_unlock(account_name: str, password: str, remember_days: int = 0) -> str:
    if type(remember_days) is not int or remember_days not in (0, 3, 7, 30):
        raise ValueError("identity.resume.duration_invalid")
    with _lock:
        _require_identity_change_allowed()
        _discard_components()
        _discard_formal_host()
        _require_identity().unlock(account_name, password)
        snapshot = _identity_snapshot(prepare_formal=True)
        try:
            if remember_days:
                _require_identity().remember_login(remember_days)
            else:
                _require_identity().forget_remembered_login()
        except Exception:
            return _json({**_identity_snapshot(), "remember_login_warning": True})
        return _json(_identity_snapshot())


@_backup_admission.entry
def identity_import(package_base64: str, account_name: str, password: str, device_name: str) -> str:
    if not isinstance(package_base64, str) or len(package_base64) > 1_398_104:
        raise ValueError("Identity package exceeds the import limit.")
    package = base64.b64decode(package_base64, validate=True)
    if not package or len(package) > 1_048_576:
        raise ValueError("Identity package is empty or exceeds the import limit.")
    with _lock:
        _require_identity_change_allowed()
        _discard_components()
        _discard_formal_host()
        _require_identity().import_identity(package, account_name, password, device_name)
        return _json(_identity_snapshot(prepare_formal=True))


@_backup_admission.entry
def identity_confirm_backup(formal_person_id: str) -> str:
    with _lock:
        _require_identity_change_allowed()
        _require_identity().confirm_backup(formal_person_id)
        return _json(_identity_snapshot(prepare_formal=True))


@_backup_admission.entry
def identity_lock() -> str:
    with _lock:
        cleanup_failed = False
        if _workbench_owner is not None:
            try:
                _workbench_owner.revoke_for_identity_lock()
            except Exception:
                cleanup_failed = True
        for cleanup in (_stop_model_runtime, _discard_components, _discard_formal_host):
            try:
                cleanup()
            except Exception:
                # Retain failed resources for diagnostic/retry, but never retain
                # an authenticated session merely because another service failed.
                cleanup_failed = True
        try:
            _require_identity().lock()
        except Exception:
            snapshot = _require_identity().status()
            if snapshot.get("authenticated") is True:
                raise
            return _json({**snapshot, "formal_ready": False, "remember_login_warning": True,
                          "runtime_cleanup_warning": cleanup_failed})
        snapshot = _require_identity().status()
        return _json({**snapshot, "formal_ready": False, "runtime_cleanup_warning": cleanup_failed})


def _xingshi_handoff_projection(owner, value):
    formal = owner.formal_host if owner is not None else _formal_host
    registry = getattr(formal, "namespace_registry", None)
    cleanup = getattr(registry, "handoff_cleanup_status", None)
    if cleanup is None:
        return value
    return {**value, "xingshi_handoff_cleanup": dict(cleanup),
        "xingshi_handoff_cleanup_warning": cleanup["state"] == "pending"}


@_backup_admission.entry
def open(data_dir: str, config_json: str) -> str:
    global _owner
    # Keep SQLite unloaded until the process-private TEMP preparation has run.
    import sqlite3
    from mobile_component_pages import ComponentPageError
    from mobile_owner import MobileBeichenOwner, MobileOwnerConstructionError

    config = json.loads(config_json)
    if not isinstance(config, dict):
        raise ValueError("mobile.channels.configuration_invalid")
    use_catalog = config.get("catalog") is True
    local_only = config.get("local_only") is True
    if local_only and not use_catalog:
        raise ValueError("mobile.channels.local_prepare_catalog_required")
    if not use_catalog:
        if config.get("allow_nonlocal") is not True:
            raise ValueError("Nonlocal model access has not been enabled by the user.")
        if config.get("provider") != "openai":
            raise ValueError("This initial adapter supports the existing OpenAI-compatible channel only.")
        url = urlsplit(config.get("base_url", ""))
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("A valid HTTPS model endpoint is required.")
        if not config.get("model_id") or not config.get("api_key"):
            raise ValueError("Model and API key are required.")
    root = Path(data_dir).resolve()
    with _lock:
        if _owner is not None:
            raise RuntimeError("An owner is already open; close it before changing model configuration.")
        identity = _require_identity()
        snapshot = identity.status()
        if root != _identity_root or snapshot.get("authenticated") is not True:
            raise RuntimeError("Complete identity registration, backup confirmation and unlock first.")
        formal = _ensure_formal_host()
        # A formal host binds once; a stopped application must never be rebound.
        if formal.app is not None:
            _discard_formal_host()
            formal = _ensure_formal_host()
        domain_root = formal.database.path.parent
        if _process_admission_port is not None:
            _process_admission.require_ready(formal)
        owner = None
        try:
            startup_warnings = []
            _ensure_components()
            kwargs = {"component_input_resolver": _component_images, "planning_service": _ensure_planning(),
                      "conversation_target_port": _conversation_target_port,
                      "device_read_port": _device_read_port, "phone_alarm_port": _phone_alarm_port}
            if callable(getattr(_meme_native_port, "memeCallJson", None)):
                kwargs["meme_library"] = _ensure_meme_library(snapshot)
            from mobile_workbench_owner import IndependentWorkbenchTaskPort
            try:
                kwargs["component_pages"] = _ensure_component_pages()
            except (ComponentPageError, sqlite3.DatabaseError, FileNotFoundError, json.JSONDecodeError, UnicodeError):
                startup_warnings.append("component.page.startup_unavailable")
            if "component_pages" in kwargs:
                try:
                    # Start the independent owner's existing activation worker,
                    # but never join it while holding the Beichen bridge lock.
                    _ensure_workbench_owner()
                except sqlite3.DatabaseError:
                    startup_warnings.append("mobile.workbench.startup_storage_unavailable")
            kwargs["workbench_task_port"] = IndependentWorkbenchTaskPort(_require_workbench_owner,
                availability_getter=lambda: bool(_workbench_owner and _workbench_owner.available))
            if _sequence_execution_port is not None:
                kwargs["sequence_execution_port"] = _sequence_execution_port
            if _speech_port is not None:
                kwargs["speech_port"] = _speech_port
            if _automatic_task_port is not None:
                kwargs["automatic_task_port"] = _automatic_task_port
            if use_catalog:
                catalog = _ensure_channel_catalog()
                kwargs.update(channel_catalog=catalog, channel_projection=catalog.runtime_projection(allow_unconfigured=True))
            kwargs["search_service"] = _ensure_channel_catalog("beichen").search_settings.search
            kwargs["web_read_service"] = _ensure_channel_catalog("beichen").search_settings.read_webpage
            owner = MobileBeichenOwner(domain_root, config, formal_host=formal, local_only=local_only, **kwargs)
            if _process_admission_port is not None:
                _process_admission.require_ready(formal)
            owner.start()
            status = owner.status()
            if startup_warnings:
                status = {**status, "startup_warnings": startup_warnings}
            result = _json(status)
        except BaseException as error:
            if isinstance(error, MobileOwnerConstructionError):
                # __init__ did not return, but its bound resources still exist.
                _owner = error.owner
                raise
            if owner is not None:
                # Retain a failed cleanup owner so a later close can retry safely.
                _owner = owner
                owner.stop()
                _owner = None
            if formal.app is not None:
                _discard_formal_host()
            raise
        _owner = owner
        from mobile_xingshi_namespace import finish_namespace_handoff
        cleanup = finish_namespace_handoff(sys.modules[__name__], formal)
        if cleanup is not None:
            result = _json({**json.loads(result), "xingshi_handoff_cleanup": dict(cleanup),
                "xingshi_handoff_cleanup_warning": cleanup["state"] == "pending"})
        if _workbench_owner is not None:
            _workbench_owner.attach_gateway(owner.workbench_gateway)
        return result


@_backup_admission.entry
def prepare_local(data_dir: str) -> str:
    """Prepare the same authenticated local owner, without granting execution."""
    with _lock:
        if Path(data_dir).resolve() != _identity_root:
            raise RuntimeError("mobile.channels.local_prepare_root_mismatch")
        if _owner is None:
            return open(data_dir, _json({"catalog": True, "local_only": True}))
        owner = _owner
        if (_formal_initialization_failure or {}).get("restart_required"):
            raise RuntimeError(_formal_initialization_failure["code"])
        if not owner._configuration_active or owner._close_failed:
            raise RuntimeError("The previous runtime has not completed clean shutdown.")
        identity = _require_identity()
    # Preparation is admission, not a scheduler/organizer health poll. An
    # existing local transaction must not pin the bridge while this waits.
    identity.authorize(owner.formal_host.scope, action="mobile.runtime.boundary")
    with _lock:
        if (_owner is not owner or _identity is not identity or _formal_host is not owner.formal_host
                or not owner._configuration_active or owner._close_failed or _formal_close_failed):
            raise RuntimeError("mobile.channels.local_prepare_scope_changed")
        return _json(_xingshi_handoff_projection(owner, {
            "state": "cleanup_unknown" if owner._runtime_cleanup_unknown else
                "running" if owner._started else "closed",
            "local_only": owner.local_only,
        }))


@_backup_admission.entry
def prepare_speech(data_dir: str) -> str:
    """Start only the same owner's original Core gateway for speech demand."""
    with _lock:
        if Path(data_dir).resolve() != _identity_root:
            raise RuntimeError("mobile.speech.prepare_root_mismatch")
        prepare_local(data_dir)
        return _json(_require_owner().prepare_speech())


def _require_owner():
    if (_formal_initialization_failure or {}).get("restart_required"):
        raise RuntimeError(_formal_initialization_failure["code"])
    if _owner is None:
        raise RuntimeError("Beichen is not open.")
    if not _owner._configuration_active or _owner._close_failed:
        raise RuntimeError("The previous runtime has not completed clean shutdown.")
    _require_identity().authorize(_owner.formal_host.scope, action="mobile.runtime.boundary")
    return _owner


def _input_modality(value: str) -> str | None:
    if not isinstance(value, str) or value not in {"", "voice"}:
        raise ValueError("mobile.speech.input_modality_invalid")
    return value or None


@_backup_admission.entry
def automatic_tasks_signal(expected_nonce: str) -> str:
    with _lock:
        owner = _require_owner()
        if _automatic_task_port is None:
            raise RuntimeError("mobile.schedule.native_port_unavailable")
        signal = json.loads(str(_automatic_task_port.takeAlarmSignalJson(expected_nonce)))
        if not isinstance(signal, dict) or signal.get("ok") is not True:
            raise RuntimeError("mobile.schedule.native_signal_unavailable")
        # The injected native owner validates nonce, due time and live identity;
        # model arguments never supply a substitute wake ticket.
        return _json(owner.automatic_tasks_tick())


@_backup_admission.entry
def automatic_tasks_rearm() -> str:
    with _lock:
        return _json(_require_owner().automatic_tasks_rearm())


@_backup_admission.entry
def automatic_tasks_status() -> str:
    with _lock:
        return _json(_require_owner().automatic_tasks_status())


@_backup_admission.entry
def xingshi_backup_export(password: str, reason: str, document_sink) -> str:
    try:
        return _json(_ensure_xingshi_migration().export(password=password, reason=reason,
            document_sink=document_sink))
    except Exception as error:
        return _json(_xingshi_migration_failure(error, copy_only=True))
    finally:
        password = None


def _ensure_xingshi_migration():
    global _xingshi_migration
    from mobile_xingshi_migration_coordinator import MobileXingshiMigrationCoordinator
    with _lock:
        host = _ensure_management_host()
        previous = _xingshi_migration
        if previous is not None and (previous._formal is not host or previous._identity is not _identity):
            if previous._candidate is not None:
                raise RuntimeError("mobile.xingshi_migration.candidate_owner_changed")
            previous = None
        if previous is None:
            previous = _xingshi_migration = MobileXingshiMigrationCoordinator(sys.modules[__name__])
        return previous


def _xingshi_migration_failure(error, *, live_changed=False, copy_only=False):
    return {"ok": False, "state": "rejected", "code": _identity_failure_code(error),
        "runtime_stopped": False if copy_only else (_owner is None or not _owner._started),
        "cleanup_unknown": _backup_admission._poisoned, "live_changed": live_changed,
        "candidate_retained": bool(getattr(_xingshi_migration, "_candidate", None)),
        "restart_required": False if copy_only else bool((_formal_initialization_failure or {}).get("restart_required")),
        "publication_may_have_started": bool(getattr(error, "publication_may_have_started", False)),
        "cleanup_warning": getattr(_xingshi_migration, "cleanup_warning", None)}


def _xingshi_restore_completed(snapshot):
    global _formal_initialization_failure
    # This process cannot rebuild its retired cold-admission/owner graph.
    # Native authentication remains true; only a new process can take over.
    binding = tuple(snapshot[field] for field in (
        "identity_directory", "formal_person_id", "workspace_database_key", "native_principal_id",
        "auth_session_id", "generation", "device_id"))
    _formal_initialization_failure = {"binding": binding, "code": "mobile.xingshi_restore.restart_required",
        "restart_required": True, "restore_completed": True}


@_backup_admission.entry
def xingshi_backup_preview(password: str, reason: str, document_source) -> str:
    try:
        return _json(_ensure_xingshi_migration().preview(password=password, reason=reason,
            document_source=document_source))
    except Exception as error:
        return _json(_xingshi_migration_failure(error, copy_only=True))
    finally:
        password = None


@_backup_admission.entry
def xingshi_backup_cancel(candidate_ref: str) -> str:
    try:
        with _lock:
            if _xingshi_migration is None:
                raise RuntimeError("mobile.xingshi_migration.candidate_binding_invalid")
            return _json(_xingshi_migration.cancel(candidate_ref))
    except Exception as error:
        return _json(_xingshi_migration_failure(error, copy_only=True))


@_backup_admission.entry
def xingshi_backup_replace(candidate_ref: str, password: str, reason: str, confirm: bool) -> str:
    try:
        return _json(_ensure_xingshi_migration().replace(candidate_ref, password=password,
            reason=reason, confirm=confirm))
    except Exception as error:
        return _json(_xingshi_migration_failure(error,
            live_changed=bool(getattr(_xingshi_migration, "publication_may_have_started", False))))
    finally:
        password = None


@_backup_admission.entry
def submit(text: str, session_id: str, work_mode_override: str = "", input_modality: str = "") -> str:
    if not text.strip() or len(text) > 32_768 or not session_id or len(session_id) > 128:
        raise ValueError("Invalid message or session.")
    if not isinstance(work_mode_override, str) or (work_mode_override and (
        len(work_mode_override) > 4096 or not work_mode_override.isascii()
        or not work_mode_override.isdecimal() or work_mode_override[0] == "0"
    )):
        raise ValueError("mobile.work_mode.selection_invalid")
    modality = _input_modality(input_modality)
    with _lock:
        owner = _require_owner()
        kwargs = {"input_modality": modality} if modality is not None else {}
        return _json(owner.submit(text, session_id,
            int(work_mode_override) if work_mode_override else None, **kwargs))


def _voice_submission_scope(snapshot, auth_session_id, auth_generation):
    if (not isinstance(auth_session_id, str) or type(auth_generation) is not int
            or (auth_session_id, auth_generation) != (snapshot["auth_session_id"], snapshot["generation"])):
        raise ValueError("mobile.speech.identity_changed")


@_backup_admission.entry
def submit_voice_message(capture_ticket: str, session_id: str, work_mode_override: str,
                         auth_session_id: str, auth_generation: int) -> str:
    if not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
        raise ValueError("Invalid message or session.")
    if not isinstance(work_mode_override, str) or (work_mode_override and (
        len(work_mode_override) > 4096 or not work_mode_override.isascii()
        or not work_mode_override.isdecimal() or work_mode_override[0] == "0"
    )):
        raise ValueError("mobile.work_mode.selection_invalid")
    with _lock, _require_identity().authenticated_operation() as snapshot:
        _voice_submission_scope(snapshot, auth_session_id, auth_generation)
        owner = _require_owner()
        owner.trusted_submission_scope(session_id)
        with owner.voice_messages.capture(capture_ticket, session_id) as attachment:
            return _json(owner.submit("", session_id, int(work_mode_override) if work_mode_override else None,
                input_modality="voice", voice_attachment=attachment))


@_backup_admission.entry
def submit_journal_organize(source_ref: str, session_id: str, output_format: str,
                            auth_session_id: str, auth_generation: int) -> str:
    """Native reader ingress; a chat message never carries a journal grant."""
    from mobile_journal_ingress import submit_journal_organize as submit_granted
    from mobile_journal_notes import reject
    with _lock, _require_identity().authenticated_operation() as snapshot:
        if (not isinstance(auth_session_id, str) or type(auth_generation) is not int
                or snapshot["auth_session_id"] != auth_session_id or snapshot["generation"] != auth_generation):
            reject("identity_binding_changed")
        return _json(submit_granted(_require_owner(), source_ref, session_id, output_format))


@_backup_admission.entry
def read_reply_projection(session_id: str, run_id: str, response_id: str, text_sha256: str,
                          auth_session_id: str, auth_generation: int, source_ref: str = "") -> str:
    """Read-only view of one delivered local text item; never start a model to open history."""
    from mobile_reply_proof import read_projection

    with _lock, _require_identity().authenticated_operation() as snapshot:
        if (not isinstance(auth_session_id, str) or type(auth_generation) is not int
                or snapshot["auth_session_id"] != auth_session_id or snapshot["generation"] != auth_generation):
            raise ValueError("component.scope_changed")
        host = _ensure_management_host()
        return _json(read_projection(host, host.app, session_id, run_id, response_id, text_sha256, source_ref or None))


@_backup_admission.entry
def poll(receive_deliveries: bool = True, activity_cursors_json: str = "{}",
         conversation_debug_session_id: str = "", preview_session_id: str = "") -> str:
    if not isinstance(activity_cursors_json, str) or len(activity_cursors_json) > 65536:
        raise ValueError("mobile.activity.cursor_invalid")
    cursors = json.loads(activity_cursors_json)
    if not isinstance(cursors, dict):
        raise ValueError("mobile.activity.cursor_invalid")
    with _lock:
        owner = _require_owner()
        owner.validate_activity_cursors(cursors)
    # A real personality drain cannot hold the frontend lifetime lock.
    feedback = owner.governance_gateway.pump() if owner.governance_gateway is not None else None
    with _lock:
        if _require_owner() is not owner:
            raise RuntimeError("mobile.persona.owner_changed")
        result = owner.poll(receive_deliveries=receive_deliveries, activity_cursors=cursors, governance_pump=False,
            conversation_debug_session_id=conversation_debug_session_id or None,
            preview_session_id=preview_session_id or None)
        result["governance_feedback"] = feedback
        result["planning_change"] = _planning_latest_change()
        return _json(result)


@_backup_admission.entry
def ack(response_id: str, consumer_id: str, lease_id: str) -> str:
    with _lock:
        _require_owner().ack(response_id, consumer_id, lease_id)
        return _json({"ok": True})


@_backup_admission.entry
def reject_delivery(response_id: str, consumer_id: str, lease_id: str) -> str:
    with _lock:
        _require_owner().reject_delivery(response_id, consumer_id, lease_id)
        return _json({"ok": True})


@_backup_admission.entry
def frontend_delegate(run_id: str, interaction_id: str, session_id: str) -> str:
    """Native consent for this pending question; no model-supplied answer or grant."""
    with _lock:
        owner = _require_owner()
    submission = owner.app.sequence_runtime.delegate_current_input(
        owner, run_id=run_id, interaction_id=interaction_id, session_id=session_id)
    owner.record_direct_user_activity()
    return _json(submission)


@_backup_admission.entry
def interact(run_id: str, interaction_id: str, kind: str, text: str, session_id: str, decision: str = "",
             input_modality: str = "", attachment_tokens: str = "", voice_ticket: str = "",
             auth_session_id: str = "", auth_generation: int = 0) -> str:
    from contextlib import nullcontext
    from core.beichen_hub.contracts import InteractionDecision, InteractionKind
    from mobile_device_approval import phone_interaction_authority
    from mobile_document_delete import document_delete_interaction_authority
    from mobile_external_document_tools import external_document_interaction_authority
    from mobile_sequence_authority import sequence_authoring_interaction_authority
    from mobile_beichen_tool_authoring import beichen_tool_authoring_interaction_authority

    modality = _input_modality(input_modality)
    if modality is not None and kind != InteractionKind.INPUT.value:
        raise ValueError("mobile.speech.input_modality_invalid")
    if attachment_tokens and (modality is not None or kind != InteractionKind.INPUT.value):
        raise ValueError("mobile.attachments.input_kind_invalid")
    if voice_ticket and (modality != "voice" or kind != InteractionKind.INPUT.value or text or decision):
        raise ValueError("mobile.speech.input_modality_invalid")
    with _lock, _require_identity().authenticated_operation() as snapshot:
        if voice_ticket:
            _voice_submission_scope(snapshot, auth_session_id, auth_generation)
        owner = _require_owner()
        if run_id not in owner.runs:
            raise ValueError("Run does not belong to this local entry.")
        original = owner.app.runtime.get_run_record(run_id).root_event
        if session_id != original.session.session_id:
            raise ValueError("Session does not match the original run.")
        # A human answers in ordinary language. Internal structured node values
        # are formatted by the same Run, never by a JSON editor shown to users.
        if kind == InteractionKind.INPUT.value and not decision and not attachment_tokens:
            from core.beichen_hub.contracts import AgentPendingInput
            from mobile_sequence_frontend import _input_leaf
            pending = owner.app.runtime_state.agent_sessions.get(run_id).pending
            if isinstance(pending, AgentPendingInput) and pending.interaction.interaction_id == interaction_id:
                cursor = owner.app.sequence_runtime.pending_cursor(pending.tool_result)
                if cursor is not None:
                    if voice_ticket:
                        raise ValueError("mobile.speech.voice_message_text_required")
                    schema = _input_leaf(cursor).question.spec["expected_format"]
                    if schema.get("type") != "string":
                        from jsonschema import Draft202012Validator
                        try:
                            structured = json.loads(text)
                            matches = Draft202012Validator(schema).is_valid(structured)
                        except (ValueError, TypeError):
                            matches = False
                        if not matches:
                            submission = owner.app.sequence_runtime.delegate_current_input(owner,
                                run_id=run_id, interaction_id=interaction_id, session_id=session_id, human_answer=text)
                            owner.record_direct_user_activity()
                            return _json(submission)
        from mobile_user_attachments import consume_user_attachments, local_attachment_input
        attachments = consume_user_attachments(_user_attachment_port, attachment_tokens, session_id, snapshot, owner.root) if attachment_tokens else None
        model_attachments, internal_hints = local_attachment_input(attachments, owner.root)
        with (owner.voice_messages.capture(voice_ticket, session_id) if voice_ticket else nullcontext()) as voice, \
                phone_interaction_authority(owner, run_id=run_id, interaction_id=interaction_id,
                kind=kind, session_id=session_id, decision=decision), \
                document_delete_interaction_authority(owner, run_id=run_id, interaction_id=interaction_id,
                    kind=kind, session_id=session_id, decision=decision), \
                external_document_interaction_authority(owner, run_id=run_id, interaction_id=interaction_id,
                    kind=kind, session_id=session_id, decision=decision), \
                sequence_authoring_interaction_authority(owner, run_id=run_id, interaction_id=interaction_id,
                    kind=kind, session_id=session_id, decision=decision), \
                beichen_tool_authoring_interaction_authority(owner, run_id=run_id, interaction_id=interaction_id,
                    kind=kind, session_id=session_id, decision=decision):
            submission = owner.adapter.submit_interaction(
                run_id=run_id, interaction_id=interaction_id,
                interaction_kind=InteractionKind(kind),
                decision=InteractionDecision(decision) if decision else None,
                text=text, session_id=session_id,
                channel_id=owner.channel_id, model_id=owner.model_id,
                work_mode_id=original.execution.work_mode_id,
                input_modality=modality,
                attachments=[voice] if voice is not None else model_attachments,
                internal_hints=internal_hints,
                **owner.trusted_submission_scope(session_id),
            )
            from mobile_media_payload_cache import bind_local_run
            bind_local_run(owner, attachments, run_id, session_id)
            owner.record_direct_user_activity()
            return _json(submission)


@_backup_admission.entry
def cancel(run_id: str) -> str:
    with _lock:
        owner = _require_owner()
        if run_id not in owner.runs:
            raise ValueError("Run does not belong to this local entry.")
        owner.app.runtime.cancel_run(run_id, reason="android_user_cancelled")
        return _json({"ok": True})


def _stop_model_runtime(*, preserve_automatic_definitions=False):
    global _owner
    if _owner is not None:
        if preserve_automatic_definitions:
            _owner.stop(preserve_automatic_definitions=True)
        else:
            _owner.stop()
        gateway = getattr(_owner, "workbench_gateway", None)
        if _workbench_owner is not None and gateway is not None:
            _workbench_owner.detach_gateway(gateway)
        _owner = None
    if _formal_host is not None and _formal_host.app is not None:
        _discard_formal_host()


@_backup_admission.entry
def close(preserve_automatic_definitions: bool = False) -> str:
    if type(preserve_automatic_definitions) is not bool:
        raise ValueError("mobile.schedule.definition_preservation_invalid")
    with _lock:
        _stop_model_runtime(preserve_automatic_definitions=preserve_automatic_definitions)
        if _identity is not None and _identity.status().get("authenticated") is True:
            _ensure_formal_host()
        else:
            _discard_formal_host()
        return _json({"ok": True})


@_backup_admission.entry
def status(diagnostics: bool = False) -> str:
    if type(diagnostics) is not bool:
        raise ValueError("mobile.owner.diagnostics_flag_invalid")
    with _lock:
        if diagnostics:
            identity = _require_identity().status()
            runtime = {"present": _owner is not None, "local_only": None, "lifecycle": None,
                "cleanup_unknown": False, "close_failed": False, "first_cleanup_failure": None,
                "first_start_failure": None}
            if _owner is not None:
                failure = _owner._first_cleanup_failure
                runtime.update(local_only=_owner.local_only,
                    lifecycle=_owner.app.runtime.lifecycle_status.value,
                    cleanup_unknown=_owner._runtime_cleanup_unknown, close_failed=_owner._close_failed,
                    first_cleanup_failure=None if failure is None else {key: failure.get(key) for key in
                        ("event", "component_name", "exception_type", "code", "lifecycle_before", "lifecycle_after")},
                    first_start_failure=_owner._first_start_failure)
            return _json(_xingshi_handoff_projection(_owner, {"available": True,
                "identity": {key: identity.get(key) for key in ("authenticated", "state", "generation")},
                "runtime": runtime}))
        return _json(_xingshi_handoff_projection(_owner,
            _owner.status() if _owner is not None else {"state": "closed"}))


@_backup_admission.entry
def governance_status() -> str:
    with _lock:
        with _require_identity().authenticated_operation():
            return _json(_ensure_formal_host().governance.status())


@_backup_admission.entry
def inspiration_start(prompt: str) -> str:
    with _lock:
        owner = _ensure_workbench_owner()
    with owner._operations:
        return _json(owner.inspiration(new_task=True).start(prompt))


@_backup_admission.entry
def inspiration_get(round_id: str) -> str:
    with _lock:
        owner = _ensure_workbench_owner()
    return _json(owner.inspiration().get(round_id))


@_backup_admission.entry
def inspiration_cancel(round_id: str) -> str:
    with _lock:
        owner = _ensure_workbench_owner()
    return _json(owner.inspiration().cancel(round_id))


@_backup_admission.entry
def workbench_status() -> str:
    with _lock:
        owner = _ensure_workbench_owner()
    owner.ensure_ready()
    return _json(owner.status())


@_backup_admission.entry
def workbench_resume() -> str:
    with _lock:
        owner = _ensure_workbench_owner()
    return _json(owner.resume_feedback())


@_backup_admission.entry
def response_attachment_export(payload_json: str, sink) -> str:
    from mobile_response_attachment_export import export_response_attachment, failure_receipt
    try:
        with _lock:
            host = _ensure_management_host()
            documents_port = getattr(_device_read_port, "documents_port", None)
    except Exception:
        return _json(failure_receipt("scope_changed"))
    # SAF providers may block. Local reading never pins bridge/model admission.
    return _json(export_response_attachment(host, payload_json, sink, documents_port=documents_port))


def _ensure_meme_library(snapshot):
    global _meme_library, _meme_binding
    from mobile_meme_library import MobileMemeLibrary, NativeMemeStore
    binding = (snapshot["auth_session_id"], snapshot["generation"])
    if _meme_library is None or _meme_binding != binding:
        _meme_library = MobileMemeLibrary(NativeMemeStore(_meme_native_port, *binding))
        _meme_binding = binding
    return _meme_library


def _meme_scope(session, generation):
    with _require_identity().authenticated_operation() as snapshot:
        if (not isinstance(session, str) or type(generation) is not int or generation < 1
                or snapshot.get("auth_session_id") != session or snapshot.get("generation") != generation):
            raise ValueError("scope_changed")
        return snapshot


def _meme_failure(error, *, outcome_unknown=False, namespace="mobile.memes."):
    if str(error) == "mobile.chat_media.expired":
        return _json({"ok": False, "error_code": "mobile.chat_media.expired", "outcome_unknown": False})
    code = str(getattr(error, "code", str(error) if isinstance(error, ValueError) else "unavailable")).rsplit(".", 1)[-1]
    if re.fullmatch(r"[a-z][a-z0-9_]{0,79}", code) is None:
        code = "unavailable"
    return _json({"ok": False, "error_code": namespace + code,
        "outcome_unknown": bool(outcome_unknown or getattr(error, "outcome_unknown", False))})


@_backup_admission.entry
def meme_call(operation: str, arguments_json: str, session: str, generation: int) -> str:
    """Explicit local library management; no model owner or send is opened."""
    completed_mutation = False
    try:
        if (operation not in {"status", "catalog", "query", "manage", "preview"}
                or not isinstance(arguments_json, str) or len(arguments_json.encode("utf-8")) > 131_072):
            raise ValueError("arguments_invalid")
        arguments = json.loads(arguments_json)
        if not isinstance(arguments, dict):
            raise ValueError("arguments_invalid")
        with _lock:
            library = _ensure_meme_library(_meme_scope(session, generation))
        if operation in {"status", "catalog"}:
            if arguments:
                raise ValueError("arguments_invalid")
            data = library.store.status() if operation == "status" else library.catalog(refresh=True)
        elif operation == "query":
            data = library.query(arguments)
        elif operation == "manage":
            data = library.manage(arguments)
            completed_mutation = True
        else:
            if (set(arguments) - {"meme_id", "variant"} or not isinstance(arguments.get("meme_id"), str)
                    or arguments.get("variant", "small") not in {"small", "original"}):
                raise ValueError("arguments_invalid")
            value = library.get_variant(arguments["meme_id"], arguments.get("variant", "small"), for_preview=True)
            data = {key: value[key] for key in ("mime_type", "name", "width", "height", "frames", "meme")}
            data["content_base64"] = base64.b64encode(value["content"]).decode("ascii")
        _meme_scope(session, generation)
        return _json({"ok": True, "data": data})
    except Exception as error:
        return _meme_failure(error, outcome_unknown=completed_mutation)


@_backup_admission.entry
def meme_import(data, mime: str, name: str, category_id: str, tag_ids_json: str,
                expected_revision: int, session: str, generation: int) -> str:
    completed_mutation = False
    try:
        from mobile_meme_integration import MAX_MEME_BYTES
        if (isinstance(data, str) or not 0 < len(data) <= MAX_MEME_BYTES
                or not isinstance(tag_ids_json, str) or len(tag_ids_json) > 16_384):
            raise ValueError("arguments_invalid")
        tags = json.loads(tag_ids_json)
        with _lock:
            library = _ensure_meme_library(_meme_scope(session, generation))
        content = data if isinstance(data, bytes) else bytes((int(item) & 255) for item in data)
        result = library.import_bytes(content, name=name, category_id=category_id, tag_ids=tags,
            expected_revision=expected_revision, mime_type=mime)
        completed_mutation = True
        _meme_scope(session, generation)
        return _json({"ok": True, "data": result})
    except Exception as error:
        return _meme_failure(error, outcome_unknown=completed_mutation)


def _ensure_framework_stickers(snapshot):
    global _framework_sticker_library, _framework_sticker_binding
    from mobile_framework_stickers import FrameworkStickerLibrary, NativeStickerStore
    binding = (snapshot["auth_session_id"], snapshot["generation"])
    if _framework_sticker_library is None or _framework_sticker_binding != binding:
        _framework_sticker_library = FrameworkStickerLibrary(NativeStickerStore(_meme_native_port, *binding))
        _framework_sticker_binding = binding
    return _framework_sticker_library


@_backup_admission.entry
def framework_sticker_call(operation: str, arguments_json: str, session: str, generation: int) -> str:
    completed_mutation = False
    try:
        if (operation not in {"status", "catalog", "query", "manage", "preview", "prepare"}
                or not isinstance(arguments_json, str) or len(arguments_json.encode("utf-8")) > 131_072):
            raise ValueError("arguments_invalid")
        arguments = json.loads(arguments_json)
        if not isinstance(arguments, dict):
            raise ValueError("arguments_invalid")
        allowed = {"sticker_id", "original"} if operation == "preview" else {"sticker_id"}
        if operation in {"preview", "prepare"} and (set(arguments) - allowed
                or not isinstance(arguments.get("sticker_id"), str)
                or "original" in arguments and type(arguments["original"]) is not bool):
            raise ValueError("arguments_invalid")
        with _lock:
            library = _ensure_framework_stickers(_meme_scope(session, generation))
            host = _ensure_management_host() if operation == "prepare" else None
        if operation in {"status", "catalog"}:
            if arguments:
                raise ValueError("arguments_invalid")
            data = library.store.status() if operation == "status" else library.catalog(refresh=True)
        elif operation == "query":
            data = library.query(arguments)
        elif operation == "manage":
            data = library.manage(arguments)
            completed_mutation = True
        elif operation == "prepare":
            from mobile_document_files import DocumentFiles
            from mobile_media_payload_cache import for_identity
            files = DocumentFiles(host.database.path.parent / "documents", host.identity.library_path,
                payload_cache=for_identity(host.identity, scope=host.scope))
            data = library.prepare(arguments["sticker_id"], files)
        else:
            value = library.image(arguments["sticker_id"], original=arguments.get("original", False))
            data = {key: value[key] for key in ("mime_type", "width", "height", "frames")}
            data.update(tags=value["sticker"]["tags"], content_base64=base64.b64encode(value["content"]).decode("ascii"))
        _meme_scope(session, generation)
        return _json({"ok": True, "data": data})
    except Exception as error:
        return _meme_failure(error, outcome_unknown=completed_mutation, namespace="mobile.framework_stickers.")


@_backup_admission.entry
def framework_sticker_import(data, mime: str, tags_json: str, expected_revision: int, session: str, generation: int) -> str:
    completed_mutation = False
    try:
        from mobile_meme_images import MAX_ORIGINAL_BYTES
        if (isinstance(data, str) or not 0 < len(data) <= MAX_ORIGINAL_BYTES
                or not isinstance(tags_json, str) or len(tags_json) > 16_384):
            raise ValueError("arguments_invalid")
        tags = json.loads(tags_json)
        with _lock:
            library = _ensure_framework_stickers(_meme_scope(session, generation))
        content = data if isinstance(data, bytes) else bytes((int(item) & 255) for item in data)
        result = library.import_bytes(content, tags=tags, expected_revision=expected_revision)
        completed_mutation = True
        _meme_scope(session, generation)
        return _json({"ok": True, "data": result})
    except Exception as error:
        return _meme_failure(error, outcome_unknown=completed_mutation, namespace="mobile.framework_stickers.")


@_backup_admission.entry
def framework_sticker_register_local(sticker_id: str, session_id: str, session: str, generation: int) -> str:
    """Register one selected small image in the original native single-use lane."""
    try:
        if (not isinstance(sticker_id, str) or re.fullmatch(r"st_[0-9a-f]{32}", sticker_id) is None
                or not isinstance(session_id, str) or not 0 < len(session_id) <= 128):
            raise ValueError("arguments_invalid")
        with _lock:
            library = _ensure_framework_stickers(_meme_scope(session, generation))
            port = _user_attachment_port
        method = getattr(port, "registerSticker", None)
        if not callable(method):
            raise ValueError("local_attachment_unavailable")
        value = library.image(sticker_id)
        from mobile_identity import AndroidKeystoreSecretStore
        result = json.loads(str(method(AndroidKeystoreSecretStore._java_bytes(value["content"]),
            value["mime_type"], json.dumps(value["sticker"], ensure_ascii=False, separators=(",", ":")),
            session_id, session, generation)))
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise ValueError(result.get("error_code", "local_attachment_unavailable")
                if isinstance(result, dict) else "local_attachment_unavailable")
        token = result.get("data", {}).get("token")
        if not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None:
            raise ValueError("local_attachment_unavailable")
        _meme_scope(session, generation)
        return _json({"ok": True, "data": {"token": token}})
    except Exception as error:
        return _meme_failure(error, namespace="mobile.framework_stickers.")


@_backup_admission.entry
def response_attachment_available(response_id: str, attachment_id: str, session: str, generation: int) -> str:
    try:
        from mobile_response_attachment_export import ResponseAttachmentExportRequest, response_attachment_availability
        with _lock:
            _meme_scope(session, generation)
            host = _ensure_management_host()
            documents_port = getattr(_device_read_port, "documents_port", None)
        request = ResponseAttachmentExportRequest(response_id=response_id, attachment_id=attachment_id,
            expected_auth_session_id=session, expected_generation=generation)
        result = response_attachment_availability(host, request, documents_port=documents_port)
        _meme_scope(session, generation)
        return _json({"ok": True, "data": result})
    except Exception as error:
        return _meme_failure(error, namespace="mobile.response_attachment.")


@_backup_admission.entry
def response_attachment_preview(response_id: str, attachment_id: str, session: str, generation: int) -> str:
    try:
        from mobile_response_attachment_export import ResponseAttachmentExportRequest
        from mobile_response_attachment_preview import preview_response_attachment
        with _lock:
            _meme_scope(session, generation)
            host = _ensure_management_host()
        request = ResponseAttachmentExportRequest(response_id=response_id, attachment_id=attachment_id,
            expected_auth_session_id=session, expected_generation=generation)
        data = preview_response_attachment(host, request)
        _meme_scope(session, generation)
        return _json({"ok": True, "data": data})
    except Exception as error:
        return _meme_failure(error, namespace="mobile.response_attachment.")


@_backup_admission.entry
def meme_attachment_preview(response_id: str, attachment_id: str, session: str, generation: int) -> str:
    try:
        from mobile_meme_integration import MAX_MEME_BYTES, meme_snapshot
        from mobile_response_attachment_export import ResponseAttachmentExportRequest, read_response_attachment
        with _lock:
            _meme_scope(session, generation)
            host = _ensure_management_host()
        request = ResponseAttachmentExportRequest(response_id=response_id, attachment_id=attachment_id,
            expected_auth_session_id=session, expected_generation=generation)
        attachment, content = read_response_attachment(host, request, max_bytes=MAX_MEME_BYTES)
        if meme_snapshot(attachment) is None or attachment.mime_type not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
            raise ValueError("attachment_unavailable")
        _meme_scope(session, generation)
        return _json({"ok": True, "data": {"mime_type": attachment.mime_type,
            "content_base64": base64.b64encode(content).decode("ascii")}})
    except Exception as error:
        return _meme_failure(error)


@_backup_admission.entry
def beichen_token_usage(session: str, generation: int) -> str:
    """Read the current identity's counters without creating a model runtime."""
    from mobile_beichen_usage import summary
    with _lock, _require_identity().authenticated_operation() as snapshot:
        host = _formal_host
        if (not isinstance(session, str) or not session or type(generation) is not int or
                (session, generation) != (snapshot["auth_session_id"], snapshot["generation"]) or
                host is None or _formal_close_failed or host.identity is not _identity or
                (session, generation) != (host.scope.auth_session_id, host.scope.auth_generation)):
            raise ValueError("mobile.beichen_usage.scope_changed")
        result = summary(host.database.path.parent)
        ledger = getattr(_owner, "beichen_usage", None)
        result["incomplete"] = bool(ledger is not None and ledger.host is host and ledger.incomplete)
        return _json(result)


@_backup_admission.entry
def governance_set_core(enabled: bool, password: str, reason: str, expected_revision: int) -> str:
    with _lock:
        with _require_identity().authenticated_operation():
            if enabled is True:
                from mobile_core_file_access import platform_file_grant
                platform_file_grant(_require_identity(), _device_read_port)
            return _json(_ensure_formal_host().governance.set_beichen_core(
                enabled, password=password, reason=reason, expected_revision=expected_revision))


class _CurrentComponentWorkbench:
    def __init__(self, scope):
        self.scope = scope
        self.pending = set()
        self.reports = {}
        self.admission_unknown = False

    def _current(self, *, new_task=False):
        owner = _require_workbench_owner()
        workbench = owner.require_runtime(new_task=new_task)
        if workbench.scope != self.scope:
            raise PermissionError("component.workbench_scope_changed")
        return workbench

    def authorize_component(self):
        self._current().authorize_component()

    def call_component(self, payload):
        # A presentation service outlives model connections, never their credentials.
        operation = payload.get("operation")
        try:
            owner = _require_workbench_owner()
            with owner._operations if operation == "llm.task.submit" else nullcontext():
                workbench = self._current(new_task=operation == "llm.task.submit")
                result = workbench.call_component(payload)
        except BaseException:
            if operation == "llm.task.submit":
                self.admission_unknown = True
            raise
        if operation == "llm.task.submit" and result.get("execution_ref"):
            self.pending.add(result["execution_ref"])
        if operation == "llm.task.terminal-report.pull":
            for report in result.get("reports", ()):
                self.reports[report["report_ref"]] = report["execution_ref"]
        if operation == "llm.task.terminal-report.ack" and result.get("acknowledged") is True:
            self.pending.discard(self.reports.pop(payload.get("report_ref"), None))
        if operation == "llm.task.cancel" and result.get("execution_ref") == payload.get("execution_ref"):
            if result.get("error") is None or result.get("disposition") == "not_found":
                # Original reset abandons this projection, not physical completion.
                # Runtime replacement still waits for the original stop/retire path.
                self.pending.discard(payload.get("execution_ref"))
        return result


def _discard_components():
    global _component_host, _component_binding, _component_port, _component_images, _planning, _component_workbench
    global _channel_catalog, _workbench_catalog, _workbench_owner
    global _component_pages
    if _workbench_owner is not None:
        _workbench_owner.close()
        _workbench_owner = None
    for port in _authored_component_ports.values():
        port.close()
    _authored_component_ports.clear()
    if _component_pages is not None:
        _component_pages.close()
        _component_pages = None
    for service in (_workbench_catalog, _channel_catalog, _planning, _component_port, _component_images, _component_host):
        if service is not None:
            service.close()
    _planning = _component_port = _component_images = _component_host = _component_binding = None
    _component_workbench = None
    _channel_catalog = _workbench_catalog = None


def _ensure_components():
    global _component_host, _component_binding, _component_port, _component_images, _component_workbench
    from component_inspiration_port import ComponentInspirationPort, InspirationImageCatalog
    from mobile_formal_host import MobileFormalHost
    from mobile_identity import RustCanonicalJson
    identity = _require_identity()
    with identity.authenticated_operation() as snapshot:
        binding = (snapshot["auth_session_id"], snapshot["generation"], snapshot["identity_directory"])
    # Material transactions authorize while holding their store lock. Closing
    # the old store must not hold the identity lock in the opposite order.
    if _component_host is not None and _component_binding != binding:
        _discard_components()
    with identity.authenticated_operation() as snapshot:
        if binding != (snapshot["auth_session_id"], snapshot["generation"], snapshot["identity_directory"]):
            raise PermissionError("component.page.scope_changed")
        if _component_host is None:
            formal = _ensure_management_host()
            # Same formal database, separate connection lifetime from the model harness.
            host = MobileFormalHost(formal.database.path.parent, identity,
                canonical_port=RustCanonicalJson(identity.library_path), timezone_name=_timezone_name,
                namespace_registry=formal.namespace_registry)
            assets = formal.database.path.parent / "component_images"
            assets.mkdir(exist_ok=True)
            try:
                images = InspirationImageCatalog(host, assets)
                workbench = _CurrentComponentWorkbench(host.scope)
                port = ComponentInspirationPort(host, workbench, image_catalog=images)
            except BaseException:
                host.close()
                raise
            _component_host, _component_binding = host, binding
            _component_port, _component_images = port, images
            _component_workbench = workbench
        return _component_host


def _ensure_planning():
    global _planning
    from mobile_planning import MobilePlanningService
    host = _ensure_components()
    if _planning is None:
        _planning = MobilePlanningService(host.database.path.parent / "planning.sqlite3",
            host.scope, host.governance.authorize)
    return _planning


def _ensure_component_pages():
    global _component_pages
    from mobile_component_pages import MobileComponentPages
    host = _ensure_components()
    if _component_pages is None:
        _component_pages = MobileComponentPages(host.database.path.parent / "component_pages.sqlite3", host.scope)
        try:
            from mobile_component_assets import JOURNAL_PREDECESSORS, bundled_pages
            for materials in bundled_pages():
                _component_pages.install_bundled(materials, authorize=_authorize_component_page_read,
                    journal_predecessors=JOURNAL_PREDECESSORS)
        except BaseException:
            _component_pages.close()
            _component_pages = None
            raise
    return _component_pages


def _authorize_component_page_read(_action):
    host = _component_host
    if host is None or _component_pages is None or host.scope != _component_pages.scope:
        raise PermissionError("component.page.scope_changed")
    host.identity.authorize(host.scope, action="mobile.runtime.boundary")


class _AuthoredComponentWorkbench:
    def __init__(self, scope):
        self.scope = scope

    def _runtime(self, *, new_task=False):
        owner = _require_workbench_owner()
        if owner.scope != self.scope:
            raise PermissionError("component.page.scope_changed")
        return owner.require_runtime(new_task=new_task)

    def authorize_authored_component(self, component_id):
        self._runtime().authorize_authored_component(component_id)

    def call_authored_component(self, component_id, payload):
        owner = _require_workbench_owner()
        with owner._operations if payload.get("operation") == "llm.task.submit" else nullcontext():
            return self._runtime(new_task=payload.get("operation") == "llm.task.submit").call_authored_component(component_id, payload)


def _component_page_operation(operation, payload):
    from component_page_port import ComponentPageTaskPort
    from mobile_component_pages import ComponentPageError, JOURNAL_APIS
    with _lock:
        pages = _ensure_component_pages()
        host = _component_host
    # Pages may authorize from inside their transaction. Never hold an identity
    # lock across this call: tools use the same store in the opposite direction.
    if operation == "list" and not payload:
        return pages.list(authorize=_authorize_component_page_read)
    if operation == "load" and set(payload) == {"component_id"}:
        page = pages.load_page(payload["component_id"], authorize=_authorize_component_page_read)
        if payload["component_id"] == "user.journal":
            approved = _bundled_journal_materials()
            if not all(page[key] == approved[key] for key in ("manifest", "files")):
                raise ComponentPageError("journal_publication_not_approved")
            page["journal_reader"] = True
        return page
    if operation == "authorize_journal_surface" and set(payload) == {"component_id", "publication_ref", "operation"}:
        if payload["operation"] not in {"journal.sources.pick", "journal.sources.image", "journal.entries.organize"}:
            raise ComponentPageError("operation_not_allowed")
        return pages.authorize_page_call(payload["component_id"], payload["publication_ref"], payload["operation"],
            authorize=_authorize_component_page_read, approved_journal=_bundled_journal_materials())
    if operation == "upgrade_journal" and set(payload) == {"expected_revision"}:
        return pages.upgrade_journal(_bundled_journal_materials(), payload["expected_revision"],
            authorize=_authorize_component_page_read)
    if operation != "call" or set(payload) != {"component_id", "publication_ref", "operation", "request"}:
        raise ComponentPageError("operation_not_allowed")
    component_id, publication = payload["component_id"], payload["publication_ref"]
    journal = payload["operation"] in JOURNAL_APIS
    # Reject invalid material before looking up a Workbench owner or caching a
    # port. The port rechecks after readiness, which may cross a publication.
    pages.authorize_page_call(component_id, publication, payload["operation"], authorize=_authorize_component_page_read,
        approved_journal=_bundled_journal_materials() if journal else None)
    if journal:
        return _journal_page_call(pages, host, payload["operation"], payload["request"])
    with _lock:
        if pages is not _component_pages or host is not _component_host:
            raise ComponentPageError("scope_changed")
        key = (component_id, publication)
        port = _authored_component_ports.get(key)
        if port is None:
            port = ComponentPageTaskPort(host, pages, _AuthoredComponentWorkbench(host.scope), component_id, publication)
            _authored_component_ports[key] = port
    _require_workbench_owner().ensure_ready()
    return port.invoke(payload["operation"], payload["request"])


def _bundled_journal_materials():
    from mobile_component_assets import bundled_pages
    from mobile_component_pages import ComponentPageError
    materials = [value for value in bundled_pages() if value["manifest"]["component_id"] == "user.journal"]
    if len(materials) != 1:
        raise ComponentPageError("journal_materials_unavailable")
    return materials[0]


def _journal_page_call(pages, host, operation, request):
    from mobile_component_pages import ComponentPageError
    if not isinstance(request, dict) or not callable(_journal_native_call):
        raise ComponentPageError("journal_native_unavailable")
    with host.identity.authenticated_operation() as snapshot:
        binding = (snapshot["auth_session_id"], snapshot["generation"], snapshot["identity_directory"])
        if pages is not _component_pages or host is not _component_host or binding != _component_binding:
            raise ComponentPageError("scope_changed")
    # No Python identity/store lock crosses provider I/O or a native permission UI request.
    raw = _journal_native_call(binding[0], binding[1], operation, _json(request))
    with host.identity.authenticated_operation() as snapshot:
        if (pages is not _component_pages or host is not _component_host or binding !=
                (snapshot["auth_session_id"], snapshot["generation"], snapshot["identity_directory"])):
            raise ComponentPageError("scope_changed")
    try:
        if not isinstance(raw, str):
            raw = str(raw)
        if len(raw.encode("utf-8")) > 512 * 1024:
            raise ValueError()
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError()
        if value.get("ok") is True and isinstance(value.get("data"), dict):
            return value["data"]
        code = value.get("error_code", "")
        if not isinstance(code, str) or not re.fullmatch(r"mobile\.journal\.[a-z_]{1,80}", code):
            raise ValueError()
        return {"_host_error": {"code": code, "retryable": False,
            "outcome_unknown": value.get("outcome_unknown") is True}}
    except (ValueError, TypeError, UnicodeError):
        return {"_host_error": {"code": "mobile.journal.operation_unconfirmed", "retryable": False,
            "outcome_unknown": operation in {"journal.entries.save", "journal.entries.delete", "journal.entries.recover"}}}


def _ensure_channel_catalog(owner="beichen"):
    global _channel_catalog, _workbench_catalog
    from mobile_channel_catalog import MobileChannelCatalog
    host = _ensure_components()
    if owner == "beichen":
        if _channel_catalog is None:
            _channel_catalog = MobileChannelCatalog(host.database.path.parent, formal_host=host,
                credential_vault=_channel_vault)
        return _channel_catalog
    if owner == "workbench":
        if _workbench_catalog is None:
            from mobile_workbench_model_catalog import MobileWorkbenchModelCatalog
            _workbench_catalog = MobileWorkbenchModelCatalog(host.database.path.parent, formal_host=host,
                beichen_catalog=_ensure_channel_catalog("beichen"), credential_vault=_channel_vault)
        return _workbench_catalog
    raise ValueError("mobile.channels.owner_invalid")


def _require_workbench_owner():
    owner = _workbench_owner
    if owner is None:
        with _lock:
            owner = _ensure_workbench_owner()
    _require_identity().authorize(owner.scope, action="mobile.runtime.boundary")
    return owner


def _authorize_beichen_workbench(run_id, scope):
    owner = _require_owner()
    if owner.formal_host.scope != scope:
        raise PermissionError("mobile.workbench.beichen_scope_mismatch")
    owner.formal_host.trusted_run(run_id)
    if owner is not _owner:
        raise PermissionError("mobile.workbench.beichen_owner_changed")


def _ensure_workbench_owner():
    global _workbench_owner
    from mobile_workbench_owner import MobileWorkbenchOwner
    host = _ensure_components()
    if _workbench_owner is None:
        from mobile_workspace_documents import WorkspaceDocumentFiles
        _workbench_owner = MobileWorkbenchOwner(host.database.path.parent, formal_host=host,
            catalog=_ensure_channel_catalog("workbench"), input_resolver=_component_images,
            component_pages=_ensure_component_pages(),
            beichen_authorizer=_authorize_beichen_workbench, activity_port=_automatic_task_port,
            document_files=WorkspaceDocumentFiles(host.database.path.parent / "documents", host.identity.library_path,
                getattr(_device_read_port, "documents_port", None), host.scope.auth_session_id, host.scope.auth_generation))
    if _owner is not None and _owner.workbench_gateway is not None:
        _workbench_owner.attach_gateway(_owner.workbench_gateway)
    return _require_workbench_owner()


def _channel_operation(operation, payload, *, owner="beichen"):
    from mobile_channel_catalog import MobileChannelError
    if owner == "workbench" and operation not in {"search.snapshot", "search.apply"}:
        raise MobileChannelError("mobile.channels.workbench_channels_managed_by_beichen")
    catalog = _ensure_channel_catalog(owner)
    if operation in {"search.snapshot", "search.apply"}:
        settings = catalog.search_settings
        if operation == "search.snapshot":
            if payload:
                raise MobileChannelError("mobile.search.arguments_invalid")
            return settings.snapshot()
        return settings.apply(payload)
    publication = {"configuration_owner": owner, "publication_pending": False,
        "published_catalog_revision": None, "publication_error": None}
    runtime_owner = _owner
    if runtime_owner is not None:
        publication = runtime_owner.catalog_publication_status()
    if operation == "catalog.snapshot":
        return {**catalog.snapshot(), **publication,
                "search_settings": catalog.search_settings.snapshot()}
    if operation == "catalog.apply":
        original_request = dict(payload)
        remember = original_request.pop("remember_credential", None)
        mutation = original_request.get("mutation", {})
        if remember is None and isinstance(mutation, dict) and (
                mutation.get("mutation_kind") == "set_credential" or
                mutation.get("mutation_kind") == "put_channel" and mutation.get("credential_action") == "set"):
            remember = True
        result = catalog.apply(original_request, remember_credential=remember)
    elif operation == "model.bind":
        result = catalog.bind_model(**payload)
    elif operation == "model.permissions":
        result = catalog.set_model_permissions(**payload)
    elif operation == "catalog.import_legacy":
        if set(payload) != {"config", "expected_revision"}:
            raise MobileChannelError("mobile.channels.configuration_invalid")
        result = catalog.import_legacy_configuration(**payload)
    else:
        raise MobileChannelError("mobile.channels.operation_unavailable")
    workbench_publication = {}
    if result.get("changed", True) and not result.get("replayed", False):
        try:
            # Invalidate a saved choice even if its execution owner is not
            # loaded. A fresh workspace has no Workbench choice to inspect.
            workbench_path = catalog.database.path.parent.parent / "workbench-channels" / "catalog.sqlite3"
            if _workbench_catalog is not None or workbench_path.is_file():
                _ensure_channel_catalog("workbench").reconcile_model_selection()
        except Exception:
            workbench_publication["workbench_publication_error"] = "mobile.workbench.model_selection_reconciliation_failed"
    if _workbench_owner is not None:
        try:
            _workbench_owner.publish_catalog()
        except Exception:
            # Beichen's save receipt is independent of Workbench activation.
            # Workbench's live admission check still fences an old generation.
            pass
    if runtime_owner is not None:
        try:
            publication = runtime_owner.publish_catalog(result["catalog_revision"])
        except Exception:
            # The authoritative CAS save already committed. Publication failure
            # must not invite another save or claim that an issued effect failed.
            publication = {**publication, "publication_pending": True,
                "publication_error": "mobile.channels.catalog_publication_failed"}
    return {**result, "saved": True, **publication, **workbench_publication}


def _workbench_operation(owner, operation, payload):
    if operation == "model.options" and not payload:
        return owner.model_options()
    if operation == "model.select" and set(payload) == {"model_option_ref", "expected_catalog_revision"}:
        return owner.select_model(**payload)
    if operation in {"model.options", "model.select"}:
        from mobile_channel_catalog import MobileChannelError
        raise MobileChannelError("mobile.channels.request_invalid")
    if operation == "runtime.snapshot" and not payload:
        return owner.ensure_ready()
    if operation == "control.invoke":
        owner.ensure_ready()
        return owner.control(payload)
    if operation == "maintenance.run" and not payload:
        return owner.maintain()
    raise ValueError("component.workbench_operation_unavailable")


COMPONENT_REQUEST_BYTES = 10 * 1024 * 1024


@_backup_admission.entry
def server_member_invoke(operation: str, payload_json: str, account_password=None, join_password=None) -> str:
    """Private native Human lane. No component/Web/model caller or caller-provided current scope."""
    from mobile_identity import MobileIdentityError
    secrets = []
    try:
        if operation not in {"join_prepare", "join_submit", "connect_password", "connect_refresh", "restore",
                             "registration_status", "invoke", "keepalive", "media_upload", "media_download",
                             "file_upload", "file_download", "close"}:
            raise MobileIdentityError("server_member.request_invalid")
        if not isinstance(payload_json, str) or len(payload_json.encode("utf-8")) > 384 * 1024:
            raise MobileIdentityError("server_member.request_invalid")
        payload = json.loads(payload_json)
        if not isinstance(payload, dict) or any(key in payload for key in (
                "op", "current", "authenticated", "formal_person_id", "workspace_database_key", "identity_public_key",
                "password", "account_password", "join_password", "member_card", "session", "account_grant")):
            raise MobileIdentityError("server_member.request_invalid")
        for index, material in enumerate((account_password, join_password)):
            if material is None:
                secret = bytearray()
            elif isinstance(material, (bytes, bytearray)):
                secret = bytearray(material)
            elif hasattr(material, "getClass") and str(material.getClass().getName()) == "[B":
                secret = bytearray((int(item) & 255) for item in material)
            else:
                raise MobileIdentityError("server_member.request_invalid")
            secrets.append(secret)
            if len(secret) > (512 if index == 0 else 1024):
                raise MobileIdentityError("server_member.request_invalid")
        with _lock:
            identity = _require_identity()
            if _formal_host is None or (_process_admission_port is not None and _process_admission is None):
                raise MobileIdentityError("server_member.local_admission_required")
            if _process_admission is not None:
                _process_admission.require_ready(_formal_host)
        # Native owns the authenticated current binding; TLS/network runs outside the Hub/auth locks.
        return _json(identity.server_member_call(operation, payload, secrets[0] or None, secrets[1] or None))
    except MobileIdentityError as error:
        return _json({"ok": False, "error": error.code, "effect": "no_effect"})
    except Exception:
        return _json({"ok": False, "error": "server_member.operation_failed", "effect": "unknown"})
    finally:
        for secret in secrets:
            secret[:] = b"\x00" * len(secret)


@_backup_admission.entry
def server_guest_control(operation: str, owner_handle: str, epoch: int) -> str:
    """Native connection owner only. The UI cannot supply an actor, thread, body or tool."""
    from mobile_server_guest import _reply
    if operation not in ("enable", "disable", "tick", "revoke"):
        return _json(_reply("unavailable"))
    coordinates = {"owner_handle": owner_handle, "epoch": epoch}
    with _lock:
        # Retirement is local: never require an already expired login to revoke it.
        owner = _owner if operation == "revoke" else _require_owner()
        runtime = getattr(owner, "workspace_runtime", None)
        if runtime is None:
            return _json(_reply("revoked" if operation == "revoke" else "unavailable"))
        if operation != "revoke":
            if _formal_host is not owner.formal_host or (_process_admission_port is not None and _process_admission is None):
                return _json(_reply("revoked"))
            if _process_admission is not None:
                _process_admission.require_ready(_formal_host)
    # The runtime verifies the exact native owner and generation before each effect.
    return _json(runtime.server_guest_operation(operation, coordinates))


@_backup_admission.entry
def workspace_invoke(operation: str, payload_json: str) -> str:
    """Internal HubOwner port; intentionally absent from component_invoke's web allowlist."""
    from mobile_identity import MobileIdentityError
    from mobile_workspace import identity_port
    try:
        if not isinstance(operation, str) or not isinstance(payload_json, str) or len(payload_json.encode("utf-8")) > 192 * 1024:
            raise MobileIdentityError("workspace.request_invalid")
        payload = json.loads(payload_json)
        if not isinstance(payload, dict) or any(k in payload for k in (
                "current", "authenticated", "formal_person_id", "workspace_database_key", "identity_public_key")):
            raise MobileIdentityError("workspace.request_invalid")
        with _lock:
            identity = _require_identity()
        if operation == "pixel_appearance_version":
            if (set(payload) != {"manifest_json"} or not isinstance(payload["manifest_json"], str)
                    or len(payload["manifest_json"].encode("utf-8")) > 128 * 1024):
                raise MobileIdentityError("workspace.request_invalid")
            return _json(identity.pixel_appearance_version(payload["manifest_json"]))
        if operation in {"appearance_authorize", "appearance_task_capture", "appearance_prepare", "appearance_decode",
                         "appearance_retire_task", "appearance_retire_prepared"}:
            return _json(identity_port.appearance_operation(identity, operation, payload))
        if operation in {"public_credential", "verify_peer", "challenge_proof", "session_open", "session_close", "capture_issued_source", "release_issued_sources"}:
            selector_store = None
            if operation == "public_credential" and payload.get("client_version") == "yichen.pdi.client.v3":
                from mobile_workspace.store import WorkspaceStore
                with _lock:
                    selector_store = WorkspaceStore(_ensure_formal_host())
            return _json(identity_port.operation(identity, operation, payload, selector_store=selector_store))
        from mobile_workspace.runtime_port import operation as runtime_operation
        if operation in {"bind_peer", "local_profile", "receive_settings", "receive_settings_update", "receive_authorization", "claim_outbound",
                         "conversation_media_download", "conversation_media_human", "conversation_file_human",
                         "pending_acknowledgements", "settle_acknowledgements", "pending_source_reproofs", "reprove_accepted_source",
                         "pending_workbench_feedback_reproofs", "prepare_workbench_feedback",
                         "legacy_source_inventory", "activation_pause", "activation_prepare_v3", "resume_v2_admission"}:
            with _lock:
                host = _ensure_formal_host()
                owner = (_owner if operation in {"local_profile", "claim_outbound", "pending_source_reproofs", "reprove_accepted_source", "legacy_source_inventory",
                                                "pending_workbench_feedback_reproofs", "prepare_workbench_feedback",
                                                "activation_pause", "activation_prepare_v3", "resume_v2_admission"} and _owner is not None
                         and getattr(_owner, "formal_host", None) is host else None)
            return _json(runtime_operation(host, owner, operation, payload))
        with _lock:
            owner = _require_owner()
            host = owner.formal_host
        return _json(runtime_operation(host, owner, operation, payload))
    except MobileIdentityError as error:
        result = {"ok": False, "error": error.code, "message": error.code}
        if operation == "activation_prepare_v3":
            try:
                from mobile_workspace.activation_diagnostics import activation_inventory
                detail = activation_inventory(error)
                if detail is not None:
                    result["activation_inventory"] = detail
            except Exception:
                pass
        return _json(result)
    except (TypeError, ValueError, KeyError, UnicodeError):
        return _json({"ok": False, "error": "workspace.request_invalid", "message": "workspace.request_invalid"})


@_backup_admission.entry
def workspace_appearance_invoke(operation: str, payload_json: str) -> str:
    """Dedicated bounded manifest data port; never exposed to a component WebView."""
    from mobile_identity import MobileIdentityError
    from mobile_workspace import identity_port
    try:
        if (operation != "appearance_manifest_validate" or not isinstance(payload_json, str)
                or len(payload_json.encode("utf-8")) > 2 * 1024 * 1024):
            raise MobileIdentityError("workspace.request_invalid")
        payload = json.loads(payload_json)
        if type(payload) is not dict:
            raise MobileIdentityError("workspace.request_invalid")
        with _lock:
            identity = _require_identity()
        return _json(identity_port.appearance_operation(identity, operation, payload))
    except MobileIdentityError as error:
        return _json({"ok": False, "error": error.code, "message": error.code})
    except (TypeError, ValueError, KeyError, UnicodeError):
        return _json({"ok": False, "error": "workspace.request_invalid", "message": "workspace.request_invalid"})


def _require_appearance_java_object(value, name):
    from mobile_identity import MobileIdentityError
    try:
        from java import jclass
        valid = isinstance(value, jclass(name))
    except (ImportError, TypeError, ValueError):
        valid = False
    if not valid:
        raise MobileIdentityError("workspace.appearance_source_unavailable")
    return value


@_backup_admission.entry
def workspace_appearance_transport(binding, retire=False) -> str:
    """Private typed platform port. No JSON caller may choose an upload endpoint."""
    from mobile_identity import MobileIdentityError
    from mobile_workspace import identity_port
    try:
        _require_appearance_java_object(binding, "com.yichen.android.workspace.WorkspaceTransport$AppearanceTransportBinding")
        if type(retire) is not bool:
            raise MobileIdentityError("workspace.request_invalid")
        payload = json.loads(str(binding.cleanupForNative() if retire else binding.snapshotForNative()))
        with _lock:
            identity = _require_identity()
        operation = "appearance_transport_retire" if retire else "appearance_transport_capture"
        if not retire and not bool(binding.isCurrent()):
            raise MobileIdentityError("workspace.scope_changed")
        result = identity_port.appearance_operation(identity, operation, payload)
        if not retire and not bool(binding.isCurrent()):
            cleanup = {key: payload[key] for key in ("session_handle", "transport_epoch")}
            identity_port.appearance_operation(identity, "appearance_transport_retire", cleanup)
            raise MobileIdentityError("workspace.scope_changed")
        return _json(result)
    except MobileIdentityError as error:
        return _json({"ok": False, "error": error.code, "message": error.code})
    except Exception:
        return _json({"ok": False, "error": "workspace.appearance_transport_unavailable", "message": "workspace.appearance_transport_unavailable"})


@_backup_admission.entry
def workspace_appearance_recovery(binding, prepared_handle=None, response_json=None) -> str:
    """Sealed, query-only recovery; no caller manifest, source, locator or Task selector."""
    from mobile_identity import MobileIdentityError
    from mobile_workspace import identity_port
    try:
        _require_appearance_java_object(binding, "com.yichen.android.workspace.WorkspaceTransport$AppearanceTransportBinding")
        if not bool(binding.isCurrent()):
            raise MobileIdentityError("workspace.scope_changed")
        payload = json.loads(str(binding.snapshotForNative()))
        with _lock:
            identity = _require_identity()
        if prepared_handle is None and response_json is None:
            result = identity_port.appearance_recovery_prepare(identity, payload["session_handle"])
        elif (isinstance(prepared_handle, str) and isinstance(response_json, str)
              and len(response_json.encode("utf-8")) <= 128 * 1024):
            response = json.loads(response_json)
            if not isinstance(response, dict):
                raise MobileIdentityError("workspace.request_invalid")
            result = identity_port.appearance_recovery_decode(identity, payload["session_handle"], prepared_handle, response)
        else:
            raise MobileIdentityError("workspace.request_invalid")
        if not bool(binding.isCurrent()):
            raise MobileIdentityError("workspace.scope_changed")
        return _json(result)
    except MobileIdentityError as error:
        return _json({"ok": False, "error": error.code, "message": error.code})
    except Exception:
        return _json({"ok": False, "error": "workspace.appearance_recovery_unavailable", "message": "workspace.appearance_recovery_unavailable"})


@_backup_admission.entry
def server_member_appearance(owner_handle: str, epoch: int, source, asset_id=None) -> str:
    """Only the application-owned selected local source reaches the member data plane."""
    from mobile_identity import MobileIdentityError
    from mobile_server_member import MobileServerMember
    try:
        _require_appearance_java_object(source, "com.yichen.android.MobilePixelSource")
        with _lock:
            identity = _require_identity()
            if _formal_host is None or (_process_admission_port is not None and _process_admission is None):
                raise MobileIdentityError("server_member.local_admission_required")
            if _process_admission is not None:
                _process_admission.require_ready(_formal_host)
        return _json(MobileServerMember(identity).appearance(owner_handle, int(epoch), source, asset_id))
    except MobileIdentityError as error:
        return _json({"ok": False, "error": error.code, "message": error.code,
                      "effect": "unknown" if error.code == "transfer.effect_uncertain" else "no_effect"})
    except Exception:
        return _json({"ok": False, "error": "transfer.effect_uncertain", "message": "transfer.effect_uncertain"})


@_backup_admission.entry
def workspace_appearance_publication(binding, source, operation: str, payload_json: str) -> str:
    """Sealed platform source only; neither a WebView manifest nor a locator is accepted."""
    from mobile_identity import MobileIdentityError
    from mobile_workspace import identity_port
    entered = False
    try:
        _require_appearance_java_object(binding, "com.yichen.android.workspace.WorkspaceTransport$AppearanceTransportBinding")
        _require_appearance_java_object(source, "com.yichen.android.MobilePixelSource")
        shapes = {"capture": set(), "prepare": {"publication_handle", "action"},
            "decode": {"publication_handle", "request_id", "response_data"},
            "asset": {"publication_handle", "asset_id"}, "next": {"publication_handle", "task_handle"},
            "transfer_decode": {"task_handle", "prepared_handle", "response_data"}}
        if (type(operation) is not str or operation not in shapes or not isinstance(payload_json, str)
                or not 0 < len(payload_json.encode("utf-8")) <= 128 * 1024):
            raise MobileIdentityError("workspace.request_invalid")
        payload = json.loads(payload_json)
        if type(payload) is not dict or set(payload) != shapes[operation]:
            raise MobileIdentityError("workspace.request_invalid")

        def source_current():
            return bool(binding.isCurrent()) and bool(source.getCurrent().invoke())

        if not source_current():
            raise MobileIdentityError("workspace.scope_changed")
        snapshot = json.loads(str(binding.snapshotForNative()))
        payload["session_handle"] = snapshot["session_handle"]
        if operation == "capture":
            payload["manifest_json"] = str(source.manifestForNative())
        with _lock:
            identity = _require_identity()
        entered = True
        name = "appearance_decode" if operation == "transfer_decode" else "appearance_publication_" + operation
        result = identity_port.appearance_operation(identity, name, payload)
        if not source_current():
            raise MobileIdentityError("transfer.effect_uncertain" if operation in {"decode", "transfer_decode"} else "workspace.scope_changed")
        return _json(result)
    except MobileIdentityError as error:
        if entered and operation in {"decode", "transfer_decode"} and (
                error.code.startswith("identity.") or error.code in {
                    "workspace.scope_changed", "workspace.session_handle_stale", "workspace.session_expired",
                    "workspace.appearance_session_stale", "workspace.peer_handle_stale"}):
            return _json({"ok": False, "error": "transfer.effect_uncertain", "message": "transfer.effect_uncertain"})
        return _json({"ok": False, "error": error.code, "message": error.code})
    except Exception:
        code = "transfer.effect_uncertain" if entered and operation in {"decode", "transfer_decode"} else "workspace.appearance_source_unavailable"
        return _json({"ok": False, "error": code, "message": code})


@_backup_admission.entry
def workspace_appearance_upload(binding, source, task_handle: str, asset_id: str) -> str:
    """Raw bytes originate only from the current local library, never from JSON or a path."""
    from mobile_identity import MobileIdentityError
    from mobile_workspace import identity_port
    try:
        _require_appearance_java_object(binding, "com.yichen.android.workspace.WorkspaceTransport$AppearanceTransportBinding")
        _require_appearance_java_object(source, "com.yichen.android.MobilePixelSource")
        if (not isinstance(task_handle, str) or not 0 < len(task_handle) <= 256
                or not isinstance(asset_id, str) or len(asset_id) != 32
                or any(char not in "0123456789abcdef" for char in asset_id)):
            raise MobileIdentityError("workspace.request_invalid")

        def source_current():
            return bool(binding.isCurrent()) and bool(source.getCurrent().invoke())

        if not source_current():
            raise MobileIdentityError("workspace.scope_changed")
        snapshot = json.loads(str(binding.snapshotForNative()))
        with _lock:
            identity = _require_identity()
        png = bytes(source.readAsset(asset_id))
        result = identity_port.appearance_upload(identity,
            {"session_handle": snapshot["session_handle"], "task_handle": task_handle,
             "transport_epoch": snapshot["transport_epoch"]}, png, source_current)
        return _json(result)
    except MobileIdentityError as error:
        return _json({"ok": False, "error": error.code, "message": error.code})
    except Exception:
        return _json({"ok": False, "error": "workspace.appearance_source_unavailable", "message": "workspace.appearance_source_unavailable"})


def _manual_library_organizing() -> bool:
    # This is admission for human views only, never the organizer's data access.
    with _lock:
        owner, formal = _owner, _formal_host
    count = getattr(owner, "_formal_activity_count", None)
    if callable(count):
        return count() > 0
    count = getattr(formal, "formal_execution_active_count", None)
    return callable(count) and count() > 0


@_backup_admission.entry
def component_invoke(module: str, operation: str, payload_json: str) -> str:
    if module not in {"planning", "inspiration", "component_pages", "channels", "beichen_channels", "workbench_channels", "workbench", "skill", "sequence", "work_modes", "formal_memory", "memory_browser", "memory_maintenance", "persona", "runtime_policy", "notebook", "speech", "social", "storage", "automation"} or not isinstance(payload_json, str) or len(payload_json) > COMPONENT_REQUEST_BYTES:
        raise ValueError("component.invalid_request")
    try:
        if len(payload_json.encode("utf-8")) > COMPONENT_REQUEST_BYTES:
            raise ValueError("component.invalid_request")
    except UnicodeEncodeError as error:
        raise ValueError("component.invalid_request") from error
    payload = json.loads(payload_json)
    if not isinstance(payload, dict):
        raise ValueError("component.invalid_payload")
    if module == "component_pages":
        from mobile_component_pages import ComponentPageError
        try:
            return _json(_component_page_operation(operation, payload))
        except ComponentPageError as error:
            return _json({"_host_error": {"code": error.code, "retryable": False,
                "outcome_unknown": error.outcome_unknown}})
        except PermissionError as error:
            code = str(error)
            if code not in {"component.page.workbench_activation_pending", "component.page.scope_changed"}:
                code = "component.page.permission_denied"
            return _json({"_host_error": {"code": code, "retryable": False}})
    if module in {"memory_browser", "notebook", "social"}:
        try:
            organizing = _manual_library_organizing()
        except Exception:
            payload.pop("password", None)
            raise
        if organizing:
            payload.pop("password", None)
            return _json({"_host_error": {"code": "xingshi.formal.read_deferred_organizing",
                "retryable": False, "outcome_unknown": False}})
    if module in {"channels", "beichen_channels", "workbench_channels"}:
        from mobile_channel_catalog import MobileChannelError
        from mobile_identity import MobileIdentityError
        from xingshi_contracts import XingshiAccessDenied
        try:
            if operation == "model.test" and module != "workbench_channels":
                from mobile_channel_probe import test_model
                with _lock:
                    catalog = _ensure_channel_catalog("beichen")
                    speech_port = _speech_port
                # A physical diagnostic never pins the framework lock, starts
                # a Hub owner, or consumes another owner's model events.
                result = test_model(catalog, payload, speech_port=speech_port)
            else:
                with _lock:
                    result = _channel_operation(operation, payload,
                        owner="workbench" if module == "workbench_channels" else "beichen")
            return _json(result)
        except MobileChannelError as error:
            return _json({"_host_error": {"code": error.code, "retryable": False,
                **({"details": error.details} if error.details is not None else {})}})
        except MobileIdentityError:
            return _json({"_host_error": {"code": "mobile.channels.identity_unavailable", "retryable": False}})
        except XingshiAccessDenied:
            return _json({"_host_error": {"code": "mobile.channels.configuration_permission_denied", "retryable": False}})
        except (TypeError, ValueError):
            return _json({"_host_error": {"code": "mobile.channels.request_invalid", "retryable": False}})
    if module == "workbench":
        from mobile_channel_catalog import MobileChannelError
        from mobile_workbench_owner import MobileWorkbenchOwnerError
        from core.yichen_llm_workbench.v2.standard_port_contracts import StandardPortFailure
        try:
            with _lock:
                owner = _ensure_workbench_owner()
            # The original WB control/cancellation may block its own domain,
            # never bridge identity admission or another catalog's metadata.
            return _json(_workbench_operation(owner, operation, payload))
        except (MobileWorkbenchOwnerError, MobileChannelError) as error:
            return _json({"_host_error": {"code": error.code, "retryable": False}})
        except StandardPortFailure as error:
            return _json({"_host_error": {"code": error.error.code,
                "retryable": error.error.retryable, "outcome_unknown": False}})
    if module == "inspiration":
        with _lock:
            host = _ensure_components()
            port = _component_port
            binding = _component_binding
        if operation == "presentation.binding":
            with host.identity.authenticated_operation():
                return _json({"scope_key": ":".join(map(str, binding[:2])),
                    "workspace_id": host.scope.workspace_id})
        if operation == "workbench.task.submit":
            _require_workbench_owner().ensure_ready()
        return _json(port.invoke(operation, payload))
    if module in {"skill", "sequence"} and operation.startswith("managed."):
        # The owner applies the real core-admin and explicit destination gates.
        # Do not hold the bridge lock while a user-confirmed discovery is running.
        with _lock:
            owner = _require_owner()
        return _json(owner.managed_request(operation.removeprefix("managed."), payload))
    if module == "storage":
        from mobile_storage import MobileStorageError, storage_snapshot
        from mobile_storage_files import MobileStorageFileError
        try:
            if operation in {"cleanup_list", "cleanup_preview", "cleanup_confirm", "cache_snapshot", "cache_clear"}:
                # Native user-confirmed cleanup, serialized with native ingress.
                with _lock:
                    return _json(_require_owner().storage_file_request(operation, payload,
                        attachment_port=_user_attachment_port, workbench_owner=_workbench_owner))
            if operation != "snapshot" or payload:
                raise MobileStorageError("mobile.storage.request_invalid")
            with _lock:
                formal = _ensure_formal_host()
            return _json(storage_snapshot(formal, operation, payload))
        except (MobileStorageError, MobileStorageFileError) as error:
            return _json({"_host_error": {"code": error.code, "retryable": False}})
        except Exception:
            return _json({"_host_error": {"code": "mobile.storage.owner_unavailable", "retryable": False}})
    if module == "speech":
        from mobile_speech import MobileSpeechError, request_speech_settings
        from mobile_voice_wake import MobileVoiceWakeError, request_voice_wake_settings
        try:
            with _lock:
                if operation in {"wake.status", "wake.set_preferences", "wake.prepare"}:
                    formal = _ensure_formal_host()
                    owner = _owner
                    return _json(request_voice_wake_settings(formal.database.path.parent, formal, operation, payload,
                        owner=owner, speech_port=_speech_port))
                if _owner is None and operation in {"status", "set_preferences"}:
                    formal = _ensure_formal_host()
                    return _json(request_speech_settings(formal.database.path.parent, formal, operation, payload,
                                                        speech_port=_speech_port))
                owner = _require_owner()
            return _json(owner.speech_commands.request(operation, payload))
        except (MobileSpeechError, MobileVoiceWakeError) as error:
            return _json({"_host_error": {"code": error.code, "retryable": False}})
    if module == "formal_memory" and operation in {"automatic.status", "automatic.settings.update"}:
        from xingshi_contracts import XingshiError
        try:
            with _lock:
                formal = _ensure_formal_host()
            if operation == "automatic.status" and not payload:
                return _json(formal.automatic_status())
            if operation == "automatic.settings.update" and set(payload) == {"enabled", "chains", "expected_revision"}:
                result = formal.update_automatic_settings(**payload)
                if _owner is not None and _owner.local_only and _owner.formal_host is formal:
                    _owner.automatic_tasks_rearm()
                return _json(result)
            raise ValueError("component.formal_request_invalid")
        except XingshiError as error:
            return _json({"_host_error": {"code": error.code, "retryable": False}})
    if module == "formal_memory" and operation in {"snapshot", "status", "list"}:
        from xingshi_contracts import XingshiAccessDenied, XingshiError
        if operation == "list":
            if set(payload) - {"limit", "offset"}:
                raise ValueError("component.formal_request_invalid")
            limit, offset = payload.get("limit", 25), payload.get("offset", 0)
            if type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or not 0 <= offset <= 1_000_000:
                raise ValueError("component.formal_request_invalid")
        elif operation == "snapshot":
            if set(payload) - {"run_id"}:
                raise ValueError("component.formal_request_invalid")
        elif set(payload) != {"run_id"}:
            raise ValueError("component.formal_request_invalid")
        run_id = payload.get("run_id")
        if (operation == "status" or run_id is not None) and (
                not isinstance(run_id, str) or not 1 <= len(run_id) <= 128):
            raise ValueError("component.formal_request_invalid")
        try:
            with _lock:
                formal = _ensure_formal_host()
            # Original readers own authentication and SQLite guards. An ancestry
            # read must not retain the bridge lock needed by unrelated callbacks.
            if operation == "list":
                result = formal.list_manual(**payload)
            elif operation == "status":
                result = formal._data_view_for_formal_run(run_id).ensure_manual_coordinator(
                    execution=False).status(run_id)
            else:
                from mobile_formal_manual_policy import manual_ui_snapshot
                result = {"health": formal.health(), "manual": manual_ui_snapshot(formal, run_id)}
            with _lock:
                if _formal_host is not formal or _formal_close_failed or formal._closed:
                    raise XingshiAccessDenied("mobile.formal_host.scope_changed")
            return _json(result)
        except XingshiError as error:
            return _json({"_host_error": {"code": error.code, "retryable": False}})
    if module == "memory_maintenance":
        from mobile_identity import MobileIdentityError
        from xingshi_contracts import XingshiError, XingshiInvalidRequest
        with _lock:
            try:
                fields = ({"canonical_memory_id"} if operation == "target" else
                    {"canonical_memory_id", "expected_modified_at", "action", "zones", "reason", "password"})
                if operation not in {"target", "execute"} or not fields <= set(payload) or set(payload) - fields - {"source_workspace_id"}:
                    raise XingshiInvalidRequest("mobile.memory_maintenance.request_invalid")
                formal = _ensure_formal_host()
                if formal.namespace_registry is None and set(payload) != fields:
                    raise XingshiInvalidRequest("mobile.memory_maintenance.request_invalid")
                command = formal.memory_maintenance_command()
                result = command.target(payload["canonical_memory_id"], payload.get("source_workspace_id")) if operation == "target" else command.execute(payload)
                return _json(result)
            except XingshiError as error:
                return _json({"_host_error": {"code": error.code, "retryable": False}})
            except MobileIdentityError:
                return _json({"_host_error": {"code": "mobile.memory_maintenance.identity_denied", "retryable": False}})
            finally:
                payload.pop("password", None)
    if module == "memory_browser":
        from mobile_memory_browser import MobileMemoryBrowser
        from xingshi_contracts import XingshiAccessDenied, XingshiError
        try:
            dataset = MobileMemoryBrowser.validate_request(operation,
                {key: value for key, value in payload.items() if key != "source_workspace_id"})
            with _lock:
                if (_formal_initialization_failure or {}).get("restart_required"):
                    raise RuntimeError(_formal_initialization_failure["code"])
                if _owner is not None and (not _owner._configuration_active or _owner._close_failed):
                    raise RuntimeError("The previous runtime has not completed clean shutdown.")
                if _formal_close_failed:
                    raise XingshiAccessDenied("mobile.memory_browser.owner_unavailable")
                formal = _formal_host if _formal_host is not None else _ensure_formal_host()
            # Both readers retain their live identity and database-binding
            # guards; waiting for a writer must not block unrelated bridge work.
            if formal.namespace_registry is not None:
                from mobile_xingshi_namespace_tools import MobileXingshiNamespaceTools
                tools = MobileXingshiNamespaceTools(formal)
                tools.validate_human_request(operation, payload)
                result = tools.human_request(operation, payload)
            else:
                MobileMemoryBrowser.validate_request(operation, payload)
                if dataset in {"formal_memory", "formal_memory_dialogue"}:
                    browser = MobileMemoryBrowser(formal.identity, formal.scope, memory_store=formal.memory)
                else:
                    browser = MobileMemoryBrowser(formal.identity, formal.scope, business=formal.ensure_business())
                result = browser.request(operation, payload)
            with _lock:
                if _formal_host is not formal or _formal_close_failed or formal._closed:
                    raise XingshiAccessDenied("mobile.memory_browser.scope_changed")
            return _json(result)
        except XingshiError as error:
            return _json({"_host_error": {"code": error.code, "retryable": False}})
    if module == "social":
        from mobile_social_governance import MobileSocialCommandError, invoke_social, invoke_social_formal
        try:
            with _lock:
                if _owner is None:
                    return _json(invoke_social_formal(_ensure_formal_host(), operation, payload))
                owner = _require_owner()
            return _json(invoke_social(owner, operation, payload))
        except MobileSocialCommandError as error:
            return _json({"_host_error": {"code": error.code, "retryable": error.retryable}})
        finally:
            payload.pop("password", None)
    if module == "notebook":
        try:
            from mobile_notebook_commands import MobileNotebookCommandError, invoke_notebook
            try:
                with _lock:
                    owner = _require_owner()
                return _json(invoke_notebook(owner, operation, payload))
            except MobileNotebookCommandError as error:
                return _json({"_host_error": {"code": error.code, "retryable": False,
                    "outcome_unknown": error.effect_unknown}})
        finally:
            payload.pop("password", None)
    if module == "automation":
        from mobile_automation_commands import MobileAutomationError, invoke_automation
        from mobile_identity import MobileIdentityError
        from xingshi_contracts import XingshiAccessDenied
        try:
            with _lock:
                return _json(invoke_automation(_require_owner(), operation, payload))
        except MobileAutomationError as error:
            return _json({"_host_error": {"code": error.code, "retryable": False,
                "outcome_unknown": error.outcome_unknown}})
        except (MobileIdentityError, XingshiAccessDenied):
            return _json({"_host_error": {"code": "mobile.automation.authorization_failed", "retryable": False,
                "outcome_unknown": False}})
    if module == "runtime_policy":
        with _lock:
            owner = _require_owner()
        from mobile_runtime_policy import MobileRuntimePolicyError, invoke_runtime_policy
        try:
            return _json(invoke_runtime_policy(owner, operation, payload))
        except MobileRuntimePolicyError as error:
            return _json({"_host_error": {"code": error.code, "retryable": False,
                "outcome_unknown": error.outcome_unknown}})
    if module == "persona":
        with _lock:
            owner = _require_owner()
        from mobile_persona_commands import MobilePersonaCommandError, invoke_persona
        try:
            return _json(invoke_persona(owner, operation, payload))
        except MobilePersonaCommandError as error:
            return _json({"_host_error": {"code": error.code, "retryable": error.retryable}})
    if module == "work_modes":
        with _lock:
            if operation != "snapshot" or set(payload) - {"session_id"}:
                raise ValueError("mobile.work_mode.operation_unavailable")
            if "session_id" in payload and not isinstance(payload["session_id"], str):
                raise ValueError("mobile.work_mode.session_invalid")
            from mobile_work_modes import snapshot
            return _json(snapshot(_require_owner().app, payload.get("session_id")))
    with _lock:
        host = _ensure_components()
        if module == "formal_memory":
            formal = _require_owner().formal_host
            if operation == "recover" and set(payload) == {"run_id", "expected_job_revision", "expected_checkpoint_revision"}:
                if not isinstance(payload["run_id"], str) or not 1 <= len(payload["run_id"]) <= 128:
                    raise ValueError("component.formal_request_invalid")
                if any(type(payload[key]) is not int or payload[key] < 1
                        for key in ("expected_job_revision", "expected_checkpoint_revision")):
                    raise ValueError("component.formal_request_invalid")
                state = formal.recover_manual(**payload)
                driver = _require_owner().formal_manual
                if driver is not None and not state["automatic_organizing"]:
                    driver.arm(state["run_id"])
                return _json(state)
            if operation == "enqueue.current" and set(payload) == {"task_kind", "invocation_id"}:
                if any(not isinstance(payload[key], str) or not payload[key] or len(payload[key]) > 256 for key in payload):
                    raise ValueError("component.formal_request_invalid")
                if payload["task_kind"] not in formal.manual_status()["supported_manual_kinds"]:
                    raise ValueError("component.formal_task_unavailable")
                from mobile_formal_manual_current import enqueue_manual_current
                driver = _require_owner().formal_manual
                if driver is None:
                    raise ValueError("xingshi.formal.manual_background_unavailable")
                state = enqueue_manual_current(formal, payload["task_kind"], invocation_id=payload["invocation_id"])
                driver.arm(state["run_id"])
                return _json(state)
            if operation == "enqueue" and set(payload) == {"task_kind", "period_key", "invocation_id"}:
                if any(not isinstance(payload[key], str) or not payload[key] or len(payload[key]) > 256 for key in payload):
                    raise ValueError("component.formal_request_invalid")
                if payload["task_kind"] not in formal.manual_status()["supported_manual_kinds"]:
                    raise ValueError("component.formal_task_unavailable")
                state = formal.enqueue_manual(payload["task_kind"], payload["period_key"], invocation_id=payload["invocation_id"])
                driver = _require_owner().formal_manual
                if driver is not None:
                    driver.arm(state["run_id"])
                return _json(state)
            if operation in {"advance", "cancel"}:
                expected = {"run_id"} if operation == "advance" else {"run_id", "expected_job_revision"}
                fields = set(payload)
                if ((fields != expected and not (operation == "cancel" and fields == expected | {"job_id", "intent"}))
                        or not isinstance(payload.get("run_id"), str) or not 1 <= len(payload["run_id"]) <= 128):
                    raise ValueError("component.formal_request_invalid")
                if operation == "advance":
                    return _json(formal.advance_manual(payload["run_id"]))
                revision = payload["expected_job_revision"]
                if type(revision) is not int or revision < 1:
                    raise ValueError("component.formal_request_invalid")
                options = {}
                if "intent" in payload:
                    if (not isinstance(payload["intent"], str) or payload["intent"] not in {"cancel", "end_failed"}
                            or not isinstance(payload["job_id"], str) or not 1 <= len(payload["job_id"]) <= 128):
                        raise ValueError("component.formal_request_invalid")
                    options = {"intent": payload["intent"], "expected_job_id": payload["job_id"]}
                state = formal.cancel_manual(payload["run_id"], expected_job_revision=revision, **options)
                _require_owner().automatic_tasks.signal()
                return _json(state)
            raise ValueError("component.formal_operation_unavailable")
        if module in {"skill", "sequence"}:
            if operation.startswith("management."):
                from mobile_sequence_management import MobileSequenceManagementError, invoke_sequence_management
                from mobile_skill_management import invoke_skill_management
                try:
                    handler = invoke_skill_management if module == "skill" else invoke_sequence_management
                    return _json(handler(_require_owner(), operation, payload))
                except MobileSequenceManagementError as error:
                    return _json({"_host_error": {"code": error.code, "retryable": False,
                        "outcome_unknown": error.outcome_unknown}})
            if operation == "tool.definition":
                from mobile_sequence_commands import MobileSequenceDefinitionError, invoke_sequence_definition
                try:
                    return _json(invoke_sequence_definition(_require_owner(), payload))
                except MobileSequenceDefinitionError as error:
                    return _json({"_host_error": {"code": error.code, "retryable": False,
                        "outcome_unknown": False}})
            if module == "skill":
                if operation not in {"snapshot", "skill.definition"}:
                    raise ValueError("component.skill_operation_unavailable")
                from mobile_skill_management import MobileSequenceManagementError, invoke_skill_catalog
                try:
                    return _json(invoke_skill_catalog(_require_owner(), operation, payload))
                except MobileSequenceManagementError as error:
                    return _json({"_host_error": {"code": error.code, "retryable": False, "outcome_unknown": False}})
            # Historical native clients keep the original snapshot and payload contract.
            if operation != "snapshot" or payload:
                raise ValueError("component.sequence_operation_unavailable")
            from mobile_sequence import sequence_snapshot
            return _json(sequence_snapshot(_require_owner().app))
        if operation == "presentation.binding":
            with host.identity.authenticated_operation():
                return _json({"scope_key": ":".join(map(str, _component_binding[:2])),
                    "workspace_id": host.scope.workspace_id})
        if module == "planning":
            from planning_domain import PlanningError
            with host.identity.authenticated_operation():
                try:
                    service = _ensure_planning()
                    # UI-host maintenance is separate from the read-only AI service contract.
                    service._domain.validate(operation, payload)
                    _planning_host_maintenance(service, host.scope, _timezone_name)
                    return _json(service.invoke(host.scope, operation, payload))
                except PlanningError as error:
                    return _json({"_host_error": error.as_dict()})
        return _json(_component_port.invoke(operation, payload))


@_backup_admission.entry
def component_image_directory() -> str:
    with _lock:
        _ensure_components()
        return _json({"path": str(_component_images.root)})


@_backup_admission.entry
def component_execution_status() -> str:
    with _lock:
        state = _component_workbench
        owner = _workbench_owner
        planning = _planning_latest_change()
    workbench = (owner.execution_status() if owner is not None else
                 {"pending": False, "active_demand_count": 0, "phase": "off",
                  "cancellation_pending": False, "cleanup_unknown": False})
    return _json({"pending": bool(state and (state.pending or state.admission_unknown)) or workbench["pending"],
                  "workbench": workbench, "planning_change": planning})


def _planning_latest_change():
    if _planning is None or _component_host is None or _component_binding is None:
        return None
    from mobile_identity import MobileIdentityError
    from planning_domain import PlanningError
    host = _component_host
    try:
        with host.identity.authenticated_operation() as snapshot:
            binding = (snapshot["auth_session_id"], snapshot["generation"], snapshot["identity_directory"])
            if host is not _component_host or binding != _component_binding or host._closed:
                return None
            return _planning.latest_change(host.scope)
    except (MobileIdentityError, PlanningError):
        # A presentation notification must not change an already committed result.
        return None


@_backup_admission.entry
def planning_change_snapshot() -> str:
    with _lock:
        host = _ensure_components()
        with host.identity.authenticated_operation():
            return _json(_ensure_planning().change_snapshot(host.scope))


def _planning_host_maintenance(service, scope, time_zone):
    from planning_domain import PlanningError
    now = service._clock()
    today = service._domain.call("local_date", {"now": now, "time_zone": time_zone})
    try:
        service.maintain_archives(scope, now, today)
    except PlanningError as error:
        # A read-only principal gains no write authority from opening a projection.
        if error.code != "planning.scope_denied":
            raise


@_backup_admission.entry
def component_register_image(path: str, display_name: str, mime_type: str) -> str:
    import time
    with _lock:
        _ensure_components()
        return _json(_component_images.register_image(path, display_name=display_name,
            mime_type=mime_type, expires_at_unix_ms=int(time.time() * 1000) + 86_400_000))


@_backup_admission.entry
def planning_sidebar(today: str, time_zone: str) -> str:
    with _lock:
        host = _ensure_components()
        with host.identity.authenticated_operation():
            service = _ensure_planning()
            _planning_host_maintenance(service, host.scope, time_zone)
            return _json(service.sidebar_snapshot(host.scope, today, time_zone, days=6))
