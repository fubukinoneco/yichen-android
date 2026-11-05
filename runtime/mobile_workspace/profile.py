"""Read original governed profile data without constructing an execution owner."""
from __future__ import annotations

import json

from core.beichen_hub.application import RuntimeHubSettingsStore
from core.beichen_hub.contracts import PersonaState
from core.beichen_hub.framework_channel import _compressed_avatar
from core.beichen_hub.prompting.persona_store import _persona_static_revision

from .contracts import fail


def local_profile(host, owner):
    if owner is not None:
        runtime = getattr(owner, "workspace_runtime", None)
        if runtime is None or runtime.host is not host:
            fail("execution_owner_unavailable")
        runtime._require_owner()
        return owner.app.framework_channel.profile()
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
    return {"display_name": appearance["ai_name"], "avatar_data_url": _compressed_avatar(appearance.get("avatar_data_url")),
        "revision": _persona_static_revision(persona)}
