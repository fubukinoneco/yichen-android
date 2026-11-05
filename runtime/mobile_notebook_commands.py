"""Original Notebook settings on one authenticated Android owner.

Human saves require the existing bound-self Notebook-purpose native receipt
and the original repository CAS. This service never replays an unknown write.
"""
from __future__ import annotations

import threading

from core.beichen_hub.contracts import HubLifecycleStatus
from core.beichen_hub.settings_projection import read_prompt_projection
from core.beichen_hub.xingshi_graph.notebook_v3 import SQLiteNotebookV3Repository
from mobile_governance import GovernanceIntegrityError
from mobile_identity import MobileIdentityError
from mobile_notebook_guidance import project_active_note_guidance
from xingshi_contracts import XingshiAccessDenied, canonical_hash


READ_OPERATION = "settings.notebook.read"
SAVE_OPERATION = "settings.notebook.save"
FIELD_KEYS = frozenset({"current_inner_state", "ideas_and_wishes", "temporary_memo",
    "self_reflection_reference", "interests_and_arrangements", "emotion_calibration"})
_AUTH_ERRORS = (MobileIdentityError, XingshiAccessDenied, GovernanceIntegrityError)
_RUST_WHITESPACE = " \t\n\r\v\f\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def _formal_trim(value):
    # Rust str::trim excludes Python's additional U+001C..U+001F controls.
    return value.strip(_RUST_WHITESPACE)


class MobileNotebookCommandError(RuntimeError):
    def __init__(self, code, *, effect_unknown=False):
        self.code, self.effect_unknown = code, effect_unknown
        super().__init__(code)


class MobileNotebookCommands:
    """One existing owner/repository binding; never a replacement Notebook store."""

    def __init__(self, owner):
        from mobile_formal_host import MobileFormalHost
        from mobile_owner import MobileBeichenOwner

        if not isinstance(owner, MobileBeichenOwner) or not isinstance(owner.formal_host, MobileFormalHost):
            raise MobileNotebookCommandError("mobile.notebook.owner_unavailable")
        self._owner, self._host, self._app = owner, owner.formal_host, owner.app
        self._identity, self._governance, self._scope = self._host.identity, self._host.governance, self._host.scope
        self._graph = self._app.xingshi_graph
        self._repository = self._graph.notebook_v3_repository
        self._lock = threading.RLock()
        self._closed = False
        with self._identity.authenticated_operation() as snapshot:
            self._snapshot = dict(snapshot)
            self._authorize()

    def _authorize(self, action=READ_OPERATION):
        owner, host, app = self._owner, self._host, self._app
        if (self._closed or host._closed or owner.formal_host is not host or owner.app is not app
                or not owner._started or not owner._configuration_active or owner._close_failed
                or host.app is not app or host.identity is not self._identity
                or host.governance is not self._governance or host.scope != self._scope
                or app.xingshi_graph is not self._graph
                or self._graph.notebook_v3_repository is not self._repository
                or not isinstance(self._repository, SQLiteNotebookV3Repository) or not self._repository.available
                or app.runtime.lifecycle_status != HubLifecycleStatus.RUNNING):
            raise MobileNotebookCommandError("mobile.notebook.owner_unavailable")
        self._identity.authorize(self._scope, action=action)
        self._governance.authorize(self._scope, action=action)

    def _read(self):
        result = {"rows": [project_active_note_guidance(item.to_dict()) for item in self._repository.read_active_notes()],
            "prompt": read_prompt_projection(self._app, section="notebook")}
        result["total"] = len(result["rows"])
        return result

    def _save(self, request):
        self._authorize(SAVE_OPERATION)
        actor = self._governance.status()["person_id"]
        content = _formal_trim(request["content"])
        reason = _formal_trim(request.get("reason") or "") or None
        candidate = canonical_hash({"schema_version": 1, "person_id": actor,
            "field_key": request["field_key"], "content": content, "reason": reason,
            "expected_revision": request["expected_revision"], "modified_by": actor}, self._host._canonical_port)
        arguments = dict(voter_person_id=actor, proposal_id="notebooksave:" + candidate[:32],
            proposal_hash=candidate, purpose="notebook_privileged_save", decision="yes")
        try:
            receipt = self._identity.issue_receipt(request.pop("password"), **arguments)
            self._identity.verify_receipt(receipt, **arguments)
            self._authorize(SAVE_OPERATION)
            if self._governance.status()["person_id"] != actor:
                raise XingshiAccessDenied()
        except _AUTH_ERRORS as error:
            raise MobileNotebookCommandError("xingshi.formal.notebook_save_reauth_failed") from error
        try:
            row = self._repository.set_active_note(request["field_key"], content=content, reason=reason,
                expected_revision=request["expected_revision"], modified_by=actor)
        except RuntimeError as error:
            if str(error) == "notebook.active_note_revision_conflict":
                raise MobileNotebookCommandError(str(error)) from error
            raise MobileNotebookCommandError("mobile.notebook.write_unknown", effect_unknown=True) from error
        except Exception as error:
            raise MobileNotebookCommandError("mobile.notebook.write_unknown", effect_unknown=True) from error
        try:
            result = self._read()
            self._authorize(SAVE_OPERATION)
            actual = next(item for item in result["rows"] if item["field_key"] == request["field_key"])
            if (actual != project_active_note_guidance(row.to_dict()) or actual["content"] != content.strip()
                    or actual["reason"] != ((reason or "").strip() or None) or actual["modified_by"] != actor):
                raise RuntimeError("notebook.saved_readback_mismatch")
            result.update(applied=True, row=actual)
            return {"result": result, "candidate_sha256": candidate, "reauth_receipt_id": receipt["receipt_id"]}
        except Exception as error:
            raise MobileNotebookCommandError("mobile.notebook.write_unknown", effect_unknown=True) from error

    def invoke(self, operation, payload):
        try:
            request = _request(operation, payload)
            with self._identity.authenticated_operation(self._snapshot), self._lock:
                if operation == "save":
                    return self._save(request)
                self._authorize()
                result = self._read()
                self._authorize()
                return result
        except MobileNotebookCommandError:
            raise
        except _AUTH_ERRORS as error:
            raise MobileNotebookCommandError("mobile.notebook.authorization_failed") from error
        except Exception as error:
            raise MobileNotebookCommandError("mobile.notebook.read_unavailable") from error
        finally:
            if "request" in locals():
                request.pop("password", None)

    def close(self):
        """Release this read binding only, not the owner, repository or model work."""
        self._closed = True


def _request(operation, payload):
    if operation not in {"read", "save"}:
        raise MobileNotebookCommandError("mobile.notebook.operation_unsupported")
    if not isinstance(payload, dict):
        raise MobileNotebookCommandError("beichen.settings_request_invalid")
    if operation == "read":
        if payload:
            raise MobileNotebookCommandError("beichen.settings_request_invalid")
        return {}
    required = {"field_key", "content", "expected_revision", "password"}
    if not required <= payload.keys() or payload.keys() - required - {"reason"}:
        raise MobileNotebookCommandError("xingshi.formal.notebook_save_invalid")
    content, reason, password, revision = payload["content"], payload.get("reason"), payload["password"], payload["expected_revision"]
    if (not isinstance(payload["field_key"], str) or payload["field_key"] not in FIELD_KEYS
            or not isinstance(content, str) or len(content) > 16384
            or reason is not None and (not isinstance(reason, str) or len(reason) > 4096)
            or not isinstance(password, str) or not 1 <= len(password) <= 1024
            or type(revision) is not int or not 0 <= revision <= (1 << 64) - 1):
        raise MobileNotebookCommandError("xingshi.formal.notebook_save_invalid")
    normalized_reason = _formal_trim(reason or "") or None
    if (payload["field_key"] == "emotion_calibration" and _formal_trim(content) and normalized_reason is None
            or payload["field_key"] != "emotion_calibration" and normalized_reason is not None):
        raise MobileNotebookCommandError("xingshi.formal.notebook_save_invalid")
    return dict(payload)


def invoke_notebook(owner, operation, payload):
    request = _request(operation, payload)
    command = None
    try:
        command = MobileNotebookCommands(owner)
        return command.invoke(operation, request)
    except MobileNotebookCommandError:
        raise
    except _AUTH_ERRORS as error:
        raise MobileNotebookCommandError("mobile.notebook.authorization_failed") from error
    finally:
        request.pop("password", None)
        if command is not None:
            command.close()
