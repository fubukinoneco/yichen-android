"""Android projections and manual priority over the original scoped mode state.

Callers supply an already authenticated, identity-bound application. This
module does not create modes, edit static persona, or replace its state owner.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any
from contextvars import ContextVar
from dataclasses import replace
from functools import wraps
import inspect

from core.beichen_hub.contracts import ResolvedWorkMode, WorkModeSelectionSource
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.prompting import work_mode_scope_key

if TYPE_CHECKING:
    from core.beichen_hub.application import BeichenApplication


ANDROID_GLOBAL_WORK_MODE_SESSION_ID = "android-global-work-mode"
MANUAL_OVERRIDE_ACTIVE = "mobile.work_mode.manual_override_active"
_MANUAL_PROMPT_MODE = ContextVar("android_manual_work_mode_prompt", default=None)


def _scope(app, session_id):
    connector = app.native_connector
    information = connector.text_information(
        text="settings",
        channel_id="",
        model_id="",
        session_id=session_id,
        work_mode_id=None,
    )
    return work_mode_scope_key(connector.bridge.to_inbound_event(information))


def global_scope(app: BeichenApplication) -> str:
    """Retain the reserved persona-settings scope, without admitting a Run."""
    return _scope(app, ANDROID_GLOBAL_WORK_MODE_SESSION_ID)


def conversation_scope(app, session_id):
    if (not isinstance(session_id, str) or not 1 <= len(session_id) <= 128
            or session_id.strip() != session_id or any(ord(char) < 32 for char in session_id)
            or session_id == ANDROID_GLOBAL_WORK_MODE_SESSION_ID):
        raise ValueError("mobile.work_mode.session_invalid")
    return _scope(app, session_id)


def _mode_id(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("mobile.work_mode.selection_invalid")
    return value


def snapshot(app: BeichenApplication, session_id: str | None = None) -> dict[str, Any]:
    """Project one original static snapshot; do not resolve or persist a mode."""
    scope_key = global_scope(app) if session_id is None else conversation_scope(app, session_id)
    state, revision = app.persona_store.snapshot_with_static_revision()
    global_mode_id = _mode_id(state.active_work_modes.get(scope_key, 1))
    modes = sorted(state.work_modes, key=lambda item: item.mode_id)
    if global_mode_id not in {item.mode_id for item in modes}:
        raise ValueError("mobile.work_mode.global_selection_invalid")
    directory = {
        "scope_key": scope_key,
        "basic_persona_revision": revision,
        "ai_name": (state.appearance.ai_name if state.appearance is not None
                    else app.hub_settings.load_legacy_appearance()["ai_name"]),
        "work_modes": [{"mode_id": item.mode_id, "mode_id_text": str(item.mode_id), "title": item.title}
            for item in modes],
    }
    if session_id is None:
        return {**directory, "global_mode_id": global_mode_id, "global_mode_id_text": str(global_mode_id)}
    definition = next(item for item in modes if item.mode_id == global_mode_id)
    return {**directory, "session_id": session_id, "model_mode_id": global_mode_id,
        "model_mode_id_text": str(global_mode_id), "model_mode_title": definition.title,
        "model_mode_source": "session" if scope_key in state.active_work_modes else "default"}


def resolve_mode(app: BeichenApplication, override: int | None = None) -> int:
    """Validate an explicit native choice or read the legacy settings selection.

    Default conversation admission uses None, not this legacy global reader.
    """
    if override is None:
        scope_key = global_scope(app)
        mode_id = _mode_id(app.persona_store.snapshot().active_work_modes.get(scope_key, 1))
    else:
        mode_id = _mode_id(override)
    definition = app.persona_store.get_work_mode(mode_id)
    if definition.mode_id != mode_id:
        raise ValueError("mobile.work_mode.definition_mismatch")
    return mode_id


def manual_mode_for_event(app, event):
    connector = app.native_connector
    if (event.source.adapter != connector.runtime_adapter
            or event.source.instance_id != connector.runtime_instance_id
            or not event.direct_user_interaction or event.execution is None
            or event.execution.work_mode_id is None):
        return None
    return _mode_id(event.execution.work_mode_id)


def manual_prompt_mode(frozen):
    active = _MANUAL_PROMPT_MODE.get()
    if (active is not None and active[:2] == (frozen.run_id, frozen.root_event_id)
            and frozen.work_mode.source == WorkModeSelectionSource.EXPLICIT_EVENT
            and frozen.work_mode.definition.mode_id == active[2]):
        return active[2]
    return None


class _ForcedPersonaView:
    def __init__(self, store, scope_key, mode_id):
        self.store, self.scope_key, self.mode_id = store, scope_key, mode_id

    def __getattr__(self, name):
        return getattr(self.store, name)

    def resolve_work_mode(self, scope_key, requested_mode_id=None):
        if scope_key != self.scope_key:
            raise RuntimeError("mobile.work_mode.prompt_scope_mismatch")
        return ResolvedWorkMode(scope_key=scope_key, definition=self.store.get_work_mode(self.mode_id),
            source=WorkModeSelectionSource.EXPLICIT_EVENT)


class _PromptModeView:
    def __init__(self, manager, store):
        self.manager, self.persona_store = manager, store

    def __getattr__(self, name):
        return getattr(self.manager, name)


def install_native_work_mode_priority(app):
    """Reuse the actual resolver without persisting a temporary manual choice."""
    manager = app.prompt_manager
    original = manager.resolve_capability_context
    if getattr(original, "android_manual_work_mode_priority", False):
        return
    if (tuple(inspect.signature(original).parameters) != (
            "root_event", "trigger_event", "apply_requested_work_mode")
            or not hasattr(original, "__func__")):
        raise RuntimeError("mobile.work_mode.prompt_contract_changed")

    @wraps(original)
    def resolve(*, root_event, trigger_event, apply_requested_work_mode=True):
        forced = manual_mode_for_event(app, root_event)
        if forced is None:
            return original(root_event=root_event, trigger_event=trigger_event,
                apply_requested_work_mode=apply_requested_work_mode)
        store = _ForcedPersonaView(app.persona_store, work_mode_scope_key(root_event), forced)
        return original.__func__(_PromptModeView(manager, store), root_event=root_event,
            trigger_event=trigger_event, apply_requested_work_mode=apply_requested_work_mode)

    resolve.android_manual_work_mode_priority = True
    manager.resolve_capability_context = resolve
    original_freeze = manager.freeze

    @wraps(original_freeze)
    def freeze(**kwargs):
        event = kwargs["root_event"]
        forced = manual_mode_for_event(app, event)
        active = None if forced is None else (kwargs["run_id"], event.event_id, forced)
        token = _MANUAL_PROMPT_MODE.set(active)
        try:
            return original_freeze(**kwargs)
        finally:
            _MANUAL_PROMPT_MODE.reset(token)

    manager.freeze = freeze


class _MobileSwitchWorkModeHandler:
    def __init__(self, delegate, app):
        self.delegate, self.app = delegate, app

    def execute(self, arguments, context):
        if manual_mode_for_event(self.app, context.root_event) is not None:
            raise HubRuntimeError(MANUAL_OVERRIDE_ACTIVE,
                "This conversation has a manually forced work mode for this Run. "
                "Clear the manual work-mode selection before a later submission to allow model-driven switching.")
        return self.delegate.execute(arguments, context)


def wrap_mode_registration(registration, app):
    if registration.definition.capability_id != "beichen.switch_work_mode":
        return registration
    return replace(registration, handler=_MobileSwitchWorkModeHandler(registration.handler, app))
