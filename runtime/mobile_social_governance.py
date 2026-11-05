"""Authenticated Android social settings over the existing native governance owner.

Actor, workspace, canonical candidate and password receipts are host-owned.
Administrator enrollment is deliberately not exposed pending the PC standard.
"""
from __future__ import annotations

import re

from core.beichen_hub.contracts import HubLifecycleStatus
from core.beichen_hub.governance.contracts import ASSIGNABLE_HARD_PERMISSIONS
from mobile_governance_repository import MobileGovernanceRepository
from mobile_identity import MobileIdentityError
from mobile_persona import require_unpinned_entry
from mobile_persona_commands import _keys, _password, _payload
from xingshi_contracts import XingshiAccessDenied


_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,127}$")
_OPERATIONS = frozenset({"snapshot", "page", "save"})


class MobileSocialCommandError(RuntimeError):
    def __init__(self, code):
        self.code, self.retryable = code, False
        super().__init__(code)


def _authorize_binding(host, repository):
    if (host is None or getattr(host, "_closed", True)
            or not isinstance(repository, MobileGovernanceRepository)
            or repository.database is not host.database or repository.identity is not host.identity):
        raise MobileSocialCommandError("mobile.social.owner_unavailable")
    require_unpinned_entry(host.identity)
    with host.identity.authenticated_operation(repository._scope):
        host.governance.authorize(host.scope, action="governance.social")
    return host, repository


def _binding(owner):
    host = getattr(owner, "formal_host", None)
    repository = getattr(owner, "governance_repository", None)
    app = getattr(owner, "app", None)
    if app is None or app.runtime.lifecycle_status != HubLifecycleStatus.RUNNING:
        raise MobileSocialCommandError("mobile.social.owner_unavailable")
    return _authorize_binding(host, repository)


def _request(host, repository, operation, payload):
    if operation == "snapshot":
        _keys(payload, ())
        status = host.governance.status()
        return {**status, "assignable_permissions": sorted(permission.value for permission in ASSIGNABLE_HARD_PERMISSIONS),
            "groups": repository.call({"op": "social_page", "dataset": "groups", "limit": 100, "offset": 0})}
    if operation == "page":
        _keys(payload, ("dataset",), ("limit", "offset"))
        limit, offset = payload.get("limit", 32), payload.get("offset", 0)
        if (payload["dataset"] not in {"groups", "persons", "admins"}
                or type(limit) is not int or not 1 <= limit <= 100
                or type(offset) is not int or not 0 <= offset <= 9_007_199_254_740_991):
            raise MobileSocialCommandError("mobile.social.request_invalid")
        return repository.call({"op": "social_page", "dataset": payload["dataset"], "limit": limit, "offset": offset})
    _keys(payload, ("mutation", "password"))
    if not isinstance(payload["mutation"], dict):
        raise MobileSocialCommandError("mobile.social.request_invalid")
    password = _password(payload["password"])
    with host.identity.authenticated_operation(repository._scope):
        candidate = repository.call({"op": "settings_candidate", "mutation": payload["mutation"]})
        receipt = host.identity.issue_receipt(password, voter_person_id=host.governance.status()["person_id"],
            proposal_id=candidate["proposal_id"], proposal_hash=candidate["candidate_sha256"],
            purpose="business_privileged_save", decision="yes")
        return repository.call({"op": "settings_save", "mutation": payload["mutation"], "receipt": receipt})


def _validated_payload(operation, payload):
    if operation not in _OPERATIONS:
        raise MobileSocialCommandError("mobile.social.operation_unsupported")
    return _payload(payload)


def _invoke(owner, operation, payload):
    payload = _validated_payload(operation, payload)
    host, repository = _binding(owner)
    result = _request(host, repository, operation, payload)
    _binding(owner)
    return result


def _invoke_formal(host, operation, payload):
    from mobile_formal_host import MobileFormalHost

    payload = _validated_payload(operation, payload)
    if (not isinstance(host, MobileFormalHost) or host._closed or host.app is not None):
        raise MobileSocialCommandError("mobile.social.owner_unavailable")
    require_unpinned_entry(host.identity)
    with host.identity.authenticated_operation():
        host.governance.authorize(host.scope, action="governance.social")
    host.ensure_business()
    repository = MobileGovernanceRepository(host.database, host.identity)
    try:
        _authorize_binding(host, repository)
        result = _request(host, repository, operation, payload)
        _authorize_binding(host, repository)
        return result
    finally:
        repository.close()


def _command(invoke, binding, operation, payload):
    try:
        return invoke(binding, operation, payload)
    except MobileSocialCommandError:
        raise
    except (MobileIdentityError, XingshiAccessDenied) as error:
        code = getattr(error, "code", None)
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            code = "mobile.social.authorization_failed"
        raise MobileSocialCommandError(code) from error
    except Exception as error:
        code = getattr(error, "code", None)
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            code = "mobile.social.request_invalid" if isinstance(error, (TypeError, ValueError)) else "mobile.social.operation_unknown"
        raise MobileSocialCommandError(code) from error


def invoke_social(owner, operation, payload):
    """One explicit action over a running owner, with no unknown-result replay."""
    return _command(_invoke, owner, operation, payload)


def invoke_social_formal(host, operation, payload):
    """Local settings over the real logged-in host, without a model runtime."""
    return _command(_invoke_formal, host, operation, payload)
