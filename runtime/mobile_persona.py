"""Android-only original content owner and authenticated runtime barrier.

No store, identity, signing key or permission state is recreated here. The only
candidate DTO adaptation is the fixed Android global scope; original limits,
CAS, history, active-mode protection and receipt algorithms remain in vendor.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError

from core.beichen_hub.contracts import HubLifecycleStatus
from core.beichen_hub.governance import content_apply as original
from core.beichen_hub.runtime import BeichenHubRuntime
from mobile_identity import MobileIdentityError
from mobile_work_modes import global_scope


def require_unpinned_entry(identity):
    owned = getattr(identity._lock, "_is_owned", None)
    if owned is None or owned():
        raise MobileIdentityError("beichen.governance.identity_pin_during_drain")


class MobilePersonaBarrier:
    """A lease of the real runtime fence; native scope is repinned AFTER drain."""

    def __init__(self, repository, app):
        if not isinstance(app.runtime, BeichenHubRuntime):
            raise MobileIdentityError("beichen.governance.content_owner_binding_mismatch")
        self.repository, self.identity, self.app, self.runtime = repository, repository.identity, app, app.runtime
        self.scope = dict(repository._scope)
        with self.runtime._lock:
            self.generation = self.runtime.generation
            self.coordinator = self.runtime._coordinator
        self.scope_key = global_scope(app)
        self._pin = None
        self._thread = None
        self._phase = None
        self._release_failed = False

    def matches(self, repository, app):
        return (self.repository is repository and self.identity is repository.identity
            and self.app is app and self.runtime is app.runtime and self.scope == repository._scope)

    def available(self):
        # This method can run inside the native repository callback: no native reentry.
        with self.runtime._lock:
            return (not self.repository._closed and not self._release_failed
                and self.runtime.lifecycle_status == HubLifecycleStatus.RUNNING
                and self.runtime.generation == self.generation and self.coordinator is not None
                and self.runtime._coordinator is self.coordinator)

    def _validate(self):
        if not self.available() or global_scope(self.app) != self.scope_key:
            raise MobileIdentityError("beichen.governance.content_owner_epoch_unavailable")

    @contextmanager
    def effect(self):
        require_unpinned_entry(self.identity)
        if self._phase is not None:
            raise MobileIdentityError("beichen.governance.content_apply_busy")
        with self.identity.authenticated_operation(self.scope):
            self._validate()
        # The real drain may require formal observers on OTHER threads to acquire identity.
        self.coordinator.begin_personality_model_switch(
            timeout_seconds=self.runtime.config.personality_switch_drain_timeout_seconds)
        self._phase, self._thread = "drained", threading.get_ident()
        try:
            pin = self.identity.authenticated_operation(self.scope)
            pin.__enter__()
            self._pin = pin
            self._validate()
            yield
        finally:
            self.finish_personality_model_switch()

    def begin_personality_model_switch(self):
        if self._phase != "drained" or self._thread != threading.get_ident() or self._pin is None:
            raise MobileIdentityError("beichen.governance.content_effect_lease_required")
        # Original owner calls begin immediately before CAS. Recheck actual native expiry here too.
        with self.identity.authenticated_operation(self.scope):
            self._validate()
        self._phase = "applying"

    def finish_personality_model_switch(self):
        if self._phase is None:
            return
        if self._thread != threading.get_ident():
            raise MobileIdentityError("beichen.governance.content_effect_thread_mismatch")
        pin, self._pin = self._pin, None
        self._phase = self._thread = None
        try:
            if pin is not None:
                pin.__exit__(None, None, None)
        finally:
            try:
                # Runtime's forwarding method resolves the CURRENT coordinator. Release
                # the actual generation that we acquired, even if the runtime has stopped.
                self.coordinator.finish_personality_model_switch()
            except Exception:
                self._release_failed = True
                raise

    def recover_release(self):
        """Unknown release cannot be retried without a lease token in the original API."""
        if self._release_failed:
            raise MobileIdentityError("beichen.governance.content_fence_reset_required")


class _MobileWorkModeSelection(original._WorkModeSelection):
    @field_validator("scope_key")
    @classmethod
    def validate_desktop_scope(cls, value: str, info: ValidationInfo) -> str:
        expected = None if info.context is None else info.context.get("android_global_scope")
        if expected is None or value != expected:
            raise PydanticCustomError("context_scope_mismatch", "Android context changed")
        return value


class _MobileBasicInput(original._BasicPersonaInput):
    work_mode_selection: _MobileWorkModeSelection


class _MobileStaticTarget(original._PersonaStaticTarget):
    work_mode_selection: _MobileWorkModeSelection | None = None


class MobilePersonaContentOwner(original.ContentApplyOwner):
    def __init__(self, repository, app, *, reconcile_self=None):
        with repository.identity.authenticated_operation(repository._scope):
            if app.project_root.resolve() != repository.database.path.parent.resolve():
                raise MobileIdentityError("beichen.governance.content_owner_binding_mismatch")
            barrier = MobilePersonaBarrier(repository, app)
            super().__init__(candidate_root=original.default_governance_candidate_root(app.project_root),
                persona_store=app.persona_store, switch_barrier=barrier)
        self._mobile_barrier = barrier
        self._reconcile_self = reconcile_self

    def reconcile_applied_appearance(self):
        if self._reconcile_self is not None:
            self._reconcile_self(self._mobile_barrier.app)

    def _context(self):
        return {"android_global_scope": self._mobile_barrier.scope_key}

    def _parse_persona_static_target(self, payload):
        try:
            return _MobileStaticTarget.model_validate(payload, context=self._context())
        except ValidationError as error:
            raise original._ContentApplyRejected("beichen.governance.persona_candidate_invalid") from error

    def freeze_candidate(self, *, kind, personality=None, work_mode_id=None, work_mode_prompt=None,
                         work_mode_title=None, expected_prompt_sha256=None, basic_persona=None):
        with self._mobile_barrier.identity.authenticated_operation(self._mobile_barrier.scope):
            self._mobile_barrier._validate()
            if basic_persona is None:
                return super().freeze_candidate(kind=kind, personality=personality, work_mode_id=work_mode_id,
                    work_mode_prompt=work_mode_prompt, work_mode_title=work_mode_title,
                    expected_prompt_sha256=expected_prompt_sha256)
            if kind != "persona_update" or any(value is not None for value in (
                personality, work_mode_id, work_mode_prompt, work_mode_title, expected_prompt_sha256)):
                raise ValueError("beichen.governance.candidate_input_invalid")
            unified = _MobileBasicInput.model_validate(basic_persona, context=self._context())
            _current, revision = self._persona_store.snapshot_with_static_revision()
            if unified.expected_base_revision != revision:
                raise ValueError("beichen.governance.base_revision_mismatch")
            target = _MobileStaticTarget.model_validate({"schema_version": "2.0",
                **unified.model_dump(mode="json", exclude={"expected_base_revision"})}, context=self._context())
            content = json.dumps(target.model_dump(mode="json", exclude_none=True), ensure_ascii=False,
                sort_keys=True, separators=(",", ":")).encode("utf-8")
            if not content or len(content) > 3 * 1024 * 1024:
                raise ValueError("beichen.governance.candidate_too_large")
            digest = hashlib.sha256(content).hexdigest()
            relative = Path("governance") / "candidates" / f"{digest}.json"
            path = self._candidate_root.joinpath(*relative.parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.parent.is_symlink() or path.is_symlink():
                raise ValueError("beichen.governance.candidate_ref_invalid")
            try:
                with path.open("xb") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
            except FileExistsError:
                if path.read_bytes() != content:
                    raise ValueError("beichen.governance.candidate_integrity_conflict")
            return {"candidate_ref": relative.as_posix(), "candidate_sha256": digest,
                "candidate_byte_length": len(content), "base_revision": revision}

    def read_frozen_candidate(self, **binding):
        with self._mobile_barrier.identity.authenticated_operation(self._mobile_barrier.scope):
            self._mobile_barrier._validate()
            return super().read_frozen_candidate(**binding)

    def snapshot(self):
        with self._mobile_barrier.identity.authenticated_operation(self._mobile_barrier.scope):
            self._mobile_barrier._validate()
            state, revision = self._persona_store.snapshot_with_static_revision()
            selection = state.active_work_modes.get(self._mobile_barrier.scope_key, 1)
            if selection not in {mode.mode_id for mode in state.work_modes}:
                raise ValueError("mobile.work_mode.global_selection_invalid")
            appearance = (state.appearance.model_dump(mode="json") if state.appearance is not None
                else self._mobile_barrier.app.hub_settings.load_legacy_appearance())
            return {"appearance": appearance, "personality": state.personality,
                "work_modes": [{"mode_id": mode.mode_id, "title": mode.title, "prompt": mode.prompt}
                    for mode in state.work_modes],
                "work_mode_selection": {"scope_key": self._mobile_barrier.scope_key, "mode_id": selection},
                "expected_base_revision": revision}


def bind_content_owner(repository, app, *, reconcile_self=None):
    owner = MobilePersonaContentOwner(repository, app, reconcile_self=reconcile_self)
    repository.bind_content_owner(owner, app)
    return owner


def recover_content(repository, *, limit=32):
    """Explicit bounded recovery of existing original commands; no re-create/password retry."""
    if repository._content_owner is None:
        raise MobileIdentityError("beichen.governance.content_apply_unavailable")
    repository._content_owner._switch_barrier.recover_release()
    output = []
    for proposal in repository.call({"op": "recoverable", "limit": limit}):
        proposal_id = proposal["proposal_id"]
        output.append(repository.apply(proposal_id))
    return output
