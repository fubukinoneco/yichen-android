"""Trusted Android settings commands for the original persona governance.

No renderer-supplied principal, receipt, candidate path/hash or native op is
accepted. Passwords issue original receipts internally and never enter output.
Actual effects use the bound production owner outside every identity/SQL lock.
"""

from __future__ import annotations

import json
import hashlib
import re

from pydantic import ValidationError

from core.beichen_hub.contracts import HubLifecycleStatus
from mobile_governance_repository import MobileGovernanceRepository
from mobile_identity import MobileIdentityError
from mobile_persona import MobilePersonaContentOwner, require_unpinned_entry
from xingshi_contracts import XingshiAccessDenied


_OPERATIONS = frozenset({"snapshot", "proposals", "proposal", "candidate", "prompt", "create", "vote", "apply"})
_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,127}$")


class MobilePersonaCommandError(RuntimeError):
    def __init__(self, code, *, retryable=False):
        self.code, self.retryable = code, bool(retryable)
        super().__init__(code)


def _reject(code="mobile.persona.request_invalid"):
    raise MobilePersonaCommandError(code)


def _binding(owner):
    host = getattr(owner, "formal_host", None)
    repository = getattr(owner, "governance_repository", None)
    content = getattr(owner, "persona_content", None)
    app = getattr(owner, "app", None)
    if (host is None or not isinstance(repository, MobileGovernanceRepository)
            or not isinstance(content, MobilePersonaContentOwner) or app is None
            or repository.database is not host.database or repository.identity is not host.identity
            or repository._content_owner is not content or repository._app is not app
            or content._persona_store is not app.persona_store
            or not content._mobile_barrier.matches(repository, app)
            or app.runtime.lifecycle_status != HubLifecycleStatus.RUNNING):
        _reject("mobile.persona.owner_unavailable")
    require_unpinned_entry(host.identity)
    with host.identity.authenticated_operation(repository._scope):
        host.governance.authorize(host.scope, action="governance.persona")
        content._mobile_barrier._validate()
    return host, repository, content


def _payload(value):
    if not isinstance(value, dict):
        _reject()
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 4 * 1024 * 1024:
            _reject()
        return json.loads(encoded)
    except (TypeError, ValueError, UnicodeError):
        _reject()


def _keys(value, required, optional=()):
    if not set(required) <= set(value) or set(value) - set(required) - set(optional):
        _reject()


def _proposal_id(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 128
            or value.strip() != value or any(ord(char) < 32 for char in value)):
        _reject()
    return value


def _password(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 4096:
        _reject()
    return value


def _issue(host, repository, proposal, password, *, purpose, decision):
    # The current bound self comes from the authoritative registered relation,
    # never the formal identity ID or any renderer/model principal field.
    with host.identity.authenticated_operation(repository._scope):
        host.governance.authorize(host.scope, action="governance.persona")
        person_id = host.governance.status()["person_id"]
        return host.identity.issue_receipt(password, voter_person_id=person_id,
            proposal_id=proposal["proposal_id"], proposal_hash=proposal["candidate_sha256"],
            purpose=purpose, decision=decision)


def verify_applied_readback(content, proposal):
    """Confirm actual static fields independently after the owner's receipt."""
    if proposal["state"] != "applied":
        return proposal
    candidate = content.read_frozen_candidate(**{key: proposal[key] for key in (
        "candidate_ref", "candidate_sha256", "candidate_byte_length")})
    current = content.snapshot()
    for key in ("personality", "appearance", "work_mode_selection"):
        expected = candidate.get(key)
        actual = current[key]
        if key == "appearance" and key in candidate:
            from core.beichen_hub.contracts.work_mode import PersonaAppearance
            expected = PersonaAppearance.model_validate(expected).model_dump(mode="json")
            actual = PersonaAppearance.model_validate(actual).model_dump(mode="json")
        if key in candidate and expected != actual:
            _reject("mobile.persona.applied_readback_mismatch")
    ordered = lambda values: sorted(values, key=lambda value: value["mode_id"])
    if ordered(candidate["work_modes"]) != ordered(current["work_modes"]):
        _reject("mobile.persona.applied_readback_mismatch")
    return proposal


def reconcile_applied_reflection(owner, proposal):
    """Original Notebook acknowledgement, only after native and owner readback."""
    if proposal.get("state") != "applied":
        return
    _, repository, content = _binding(owner)
    receipt = repository.call({"op": "read_receipt", "proposal_id": proposal["proposal_id"]})
    if (not isinstance(receipt, dict) or receipt.get("applied") is not True
            or receipt.get("proposal_id") != proposal["proposal_id"]
            or receipt.get("candidate_sha256") != proposal["candidate_sha256"]
            or receipt.get("governance_revision") != proposal["governance_revision"]):
        _reject("mobile.persona.application_receipt_mismatch")
    verify_applied_readback(content, proposal)
    from core.beichen_hub.governance.content_apply import GovernanceApplyCommand
    command = GovernanceApplyCommand.model_validate({key: proposal[key] for key in (
        "proposal_id", "kind", "candidate_ref", "candidate_sha256", "candidate_byte_length",
        "base_revision", "governance_revision")})
    # Exact original sidecar _reconcile_applied_reflection authority contract.
    authority = hashlib.sha256(json.dumps(command.model_dump(mode="json"),
        sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    owner.app.xingshi_graph.notebook_v3_repository.reconcile_reflection_proposal_application(
        proposal_id=command.proposal_id, candidate_sha256=command.candidate_sha256,
        approval_receipt_sha256=authority)


def _invoke(owner, operation, payload):
    if operation not in _OPERATIONS:
        _reject("mobile.persona.operation_unsupported")
    payload = _payload(payload)
    host, repository, content = _binding(owner)
    if operation == "snapshot":
        _keys(payload, ())
        return content.snapshot()
    if operation == "proposals":
        _keys(payload, (), ("limit", "offset", "collection"))
        limit, offset = payload.get("limit", 32), payload.get("offset", 0)
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            _reject()
        if "collection" in payload:
            if not isinstance(payload["collection"], str) or payload["collection"] not in {"active", "history"}:
                _reject()
            return repository.persona_page(collection=payload["collection"], limit=limit, offset=offset)
        return repository.call({"op": "page", "limit": limit, "offset": offset})
    if operation == "prompt":
        _keys(payload, ("section",), ("source", "work_mode_id"))
        mode_id = payload.get("work_mode_id", 1)
        if (type(mode_id) is not int or mode_id < 1
                or payload["section"] not in {"personality", "tool_navigation", "notebook"}
                or payload.get("source", "configuration") not in {"configuration", "latest"}):
            _reject()
        from core.beichen_hub.settings_projection import read_prompt_projection
        return read_prompt_projection(owner.app, section=payload["section"],
            source=payload.get("source", "configuration"), work_mode_id=mode_id)
    if operation == "create":
        _keys(payload, ("reason", "basic_persona"))
        reason = payload["reason"]
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2048:
            _reject()
        if not isinstance(payload["basic_persona"], dict):
            _reject()
        frozen = content.freeze_candidate(kind="persona_update", basic_persona=payload["basic_persona"])
        return repository.call({"op": "create", "kind": "persona_update", "reason": reason.strip(), **frozen})
    if operation == "proposal":
        _keys(payload, ("proposal_id",))
        return repository.call({"op": "get", "proposal_id": _proposal_id(payload["proposal_id"])})
    if operation == "candidate":
        _keys(payload, ("proposal_id",))
        proposal = repository.call({"op": "get", "proposal_id": _proposal_id(payload["proposal_id"])})
        return content.read_frozen_candidate(**{key: proposal[key] for key in (
            "candidate_ref", "candidate_sha256", "candidate_byte_length")})
    if operation == "vote":
        _keys(payload, ("proposal_id", "password", "decision"))
        if payload["decision"] not in {"yes", "no"}:
            _reject()
        proposal = repository.call({"op": "get", "proposal_id": _proposal_id(payload["proposal_id"])})
        receipt = _issue(host, repository, proposal, _password(payload["password"]),
            purpose="vote", decision=payload["decision"])
        result = repository.call({"op": "cast_vote", "receipt": receipt})
        if result["state"] == "approved":
            # PC governance_credential_cast_vote performs the first authorized
            # adoption, but never retries an unknown effect automatically.
            try:
                result = repository.apply(result["proposal_id"])
            except Exception:
                result = repository.call({"op": "get", "proposal_id": result["proposal_id"]})
            return verify_applied_readback(content, result)
        return result
    _keys(payload, ("proposal_id",), ("password",))
    proposal_id = _proposal_id(payload["proposal_id"])
    if "password" not in payload:
        return verify_applied_readback(content, repository.apply(proposal_id))
    proposal = repository.call({"op": "get", "proposal_id": proposal_id})
    if proposal["state"] != "pending":
        _reject("mobile.persona.override_requires_pending")
    receipt = _issue(host, repository, proposal, _password(payload["password"]),
        purpose="override_content_adopt", decision="yes")
    return verify_applied_readback(content, repository.apply(proposal_id, override_receipt=receipt))


def invoke_persona(owner, operation, payload):
    """A single command; never automatically retry create/vote/effect failures."""
    try:
        result = _invoke(owner, operation, payload)
        _binding(owner)
        if operation in {"vote", "apply"} and isinstance(result, dict) and result.get("state") == "applied":
            reconcile_applied_reflection(owner, result)
        return result
    except MobilePersonaCommandError:
        raise
    except ValidationError as error:
        raise MobilePersonaCommandError("mobile.persona.candidate_invalid") from error
    except (MobileIdentityError, XingshiAccessDenied) as error:
        code = getattr(error, "code", None)
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            code = "mobile.persona.authorization_failed"
        raise MobilePersonaCommandError(code) from error
    except ValueError as error:
        code = str(error)
        if not _CODE.fullmatch(code) or not code.startswith(("beichen.governance.", "mobile.work_mode.")):
            code = "mobile.persona.request_invalid"
        raise MobilePersonaCommandError(code) from error
    except Exception as error:
        code = getattr(error, "code", None)
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            code = "mobile.persona.operation_unknown"
        raise MobilePersonaCommandError(code, retryable=bool(getattr(error, "retryable", False))) from error
