"""Read original governed profile data without constructing an execution owner."""
from __future__ import annotations

import json
from hashlib import sha256

from PIL.Image import DecompressionBombError

from core.beichen_hub.application import RuntimeHubSettingsStore
from core.beichen_hub.contracts import PersonaState
from core.beichen_hub.framework_channel import _compressed_avatar
from core.beichen_hub.prompting.persona_store import _persona_static_revision

from .contracts import fail


def framework_name(framework):
    """Read the governed name without opening a picture for a text-only operation."""
    app = getattr(framework, "application", None)
    if app is None:
        return framework.profile()["display_name"]
    persona = app.persona_store.snapshot()
    return (persona.appearance.ai_name if persona.appearance is not None
            else app.hub_settings.load_legacy_appearance()["ai_name"])


def _project_profile(host, appearance, revision):
    # Cache both a thumbnail and an undecodable result only for this local host.
    # Profile/identity errors are not optional. Only avatar conversion may degrade.
    source = appearance.get("avatar_data_url")
    avatar = None
    if isinstance(source, str) and 0 < len(source) <= 2_000_000:
        key = sha256(source.encode("utf-8")).digest()
        cached = getattr(host, "_workspace_avatar", None)
        if cached is not None and cached[0] == key:
            avatar = cached[1]
        else:
            try:
                avatar = _compressed_avatar(source)
            except (ValueError, OSError, SyntaxError, DecompressionBombError):
                avatar = None
            host._workspace_avatar = (key, avatar)
    else:
        host._workspace_avatar = None
    return {"display_name": appearance["ai_name"], "avatar_data_url": avatar, "revision": revision}


def local_profile(host, owner):
    if owner is not None:
        runtime = getattr(owner, "workspace_runtime", None)
        if runtime is None or runtime.host is not host:
            fail("execution_owner_unavailable")
        runtime._require_owner()
        persona, revision = owner.app.persona_store.snapshot_with_static_revision()
        appearance = (persona.appearance.model_dump() if persona.appearance is not None
                      else owner.app.hub_settings.load_legacy_appearance())
        return _project_profile(host, appearance, revision)
    directory = host.database.path.parent / "runtime_state" / "beichen_hub"
    path = directory / "beichen_persona.json"
    if not path.is_file():
        fail("profile_not_prepared")
    # Pure parsing of the authoritative saved persona avoids store initialization
    # defaults and does not open the model gateway or manufacture a contact.
    persona = PersonaState.model_validate_json(path.read_text("utf-8"))
    if persona.appearance is not None:
        appearance = persona.appearance.model_dump(mode="json")
    else:
        legacy = directory / "hub_settings.json"
        if not legacy.is_file():
            fail("profile_not_prepared")
        saved = json.loads(legacy.read_text("utf-8"))
        if not isinstance(saved.get("appearance"), dict) or not saved["appearance"].get("ai_name"):
            fail("profile_not_prepared")
        appearance = RuntimeHubSettingsStore(legacy).load_legacy_appearance()
    return _project_profile(host, appearance, _persona_static_revision(persona))
