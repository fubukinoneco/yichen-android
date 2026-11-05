"""Test-only observation of the existing native identity and protected read paths.

The capture payload stays in an app-private checkpoint, never in an acceptance
report. No identity, scope, owner, key, password or model response is created.
"""
import json

import android_bridge as bridge
from mobile_identity import MobileIdentityError

_BINDING_FIELDS = ("formal_person_id", "native_principal_id", "device_id",
                   "workspace_database_key", "auth_session_id", "generation")
_DEADLINE_FIELDS = ("duration_days", "issued_at_unix_ms", "expires_at_unix_ms",
                    "issued_at_elapsed_ms", "expires_at_elapsed_ms")
_NATIVE_CODES = {"identity.resume.device_locked", "identity.resume.not_found",
                 "identity.resume.keystore_unavailable", "identity.resume.material_invalid",
                 "identity.resume.binding_invalid", "identity.resume.expired",
                 "identity.resume.clock_invalid", "identity.authenticated_scope_unavailable"}


class ProbeError(Exception):
    pass


def _check(value, code):
    if not value:
        raise ProbeError(code)


def _capture(snapshot):
    _check(snapshot.get("authenticated") is True
           and snapshot.get("auth_method") == "protected_resume", "resume.protected_session_required")
    _check(all(isinstance(snapshot.get(name), str) and snapshot[name] for name in _BINDING_FIELDS[:-1])
           and type(snapshot.get("generation")) is int and snapshot["generation"] >= 1, "resume.native_scope_invalid")
    remembered = snapshot.get("remembered_login", {})
    _check(remembered.get("enabled") is True and remembered.get("state") == "active"
           and remembered.get("duration_days") in (3, 7, 30)
           and all(type(remembered.get(name)) is int for name in _DEADLINE_FIELDS), "resume.deadline_unavailable")
    return {"binding": {name: snapshot[name] for name in _BINDING_FIELDS},
            "deadline": {name: remembered[name] for name in _DEADLINE_FIELDS}}


def _verify(identity, baseline, same_session):
    _check(type(same_session) is bool and isinstance(baseline, dict)
           and set(baseline) == {"binding", "deadline"}, "resume.checkpoint_invalid")
    with identity.authenticated_operation() as snapshot:
        current = _capture(snapshot)
        original = baseline["binding"]
        fields = _BINDING_FIELDS if same_session else _BINDING_FIELDS[:-2]
        _check(all(current["binding"][name] == original[name] for name in fields), "resume.native_scope_changed")
        _check(same_session or current["binding"]["auth_session_id"] != original["auth_session_id"],
               "resume.cold_session_reused")
        comparisons = {name + "_unchanged": current["deadline"][name] == baseline["deadline"][name]
                       for name in _DEADLINE_FIELDS}
        _check(all(comparisons.values()), "resume.deadline_changed")
        host = bridge._formal_host
        _check(host is not None and host.identity is identity, "resume.original_formal_host_unavailable")
        identity.authorize(host.scope, action="governance.status")
        # This production API performs native auth and an actual readonly SQLite governance read.
        governance = json.loads(bridge.governance_status())
        _check(isinstance(governance, dict) and type(governance.get("governance_revision")) is int
               and type(governance.get("beichen_core_enabled")) is bool, "resume.protected_read_invalid")
        _check(_capture(identity.status()) == current, "resume.native_scope_changed_during_read")
        return {"native_status_authenticated": True, "native_authorized": True,
                "protected_read": True, "auth_method": "protected_resume",
                "native_binding_unchanged": True, "deadline_unchanged": True,
                "same_auth_session": same_session, **comparisons}


def probe_json(operation, baseline_json="", same_session=True):
    try:
        with bridge._lock:
            if operation == "ready":
                result = {"initialized": bridge._identity is not None}
            else:
                identity = bridge._require_identity()
                if operation == "capture":
                    result = {"baseline": _capture(identity.status())}
                elif operation == "verify":
                    result = _verify(identity, json.loads(baseline_json), same_session)
                elif operation == "cold_locked":
                    before = identity.status()
                    _check(before.get("authenticated") is False, "resume.cold_already_authenticated")
                    try:
                        identity.resume_login()
                    except MobileIdentityError as error:
                        _check(error.code == "identity.resume.device_locked", "resume.cold_wrong_error")
                    else:
                        raise ProbeError("resume.cold_restore_succeeded_while_locked")
                    after = identity.status()
                    remembered = after.get("remembered_login", {})
                    _check(after.get("authenticated") is False
                           and remembered.get("state") == "temporarily_unavailable"
                           and remembered.get("reason_code") == "identity.resume.device_locked",
                           "resume.cold_lock_state_invalid")
                    result = {"locked_authentication_rejected": True, "cold_authenticated": False,
                              "cold_error_code": "identity.resume.device_locked"}
                else:
                    raise ProbeError("resume.invalid_operation")
            return json.dumps({"ok": True, **result}, ensure_ascii=True, allow_nan=False)
    except Exception as error:
        code = (error.args[0] if isinstance(error, ProbeError) else
                error.code if isinstance(error, MobileIdentityError) and error.code in _NATIVE_CODES else
                "resume.native_probe_failed")
        return json.dumps({"ok": False, "error_code": code}, ensure_ascii=True, allow_nan=False)
