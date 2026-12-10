"""Specialist-only projection into the original Android personality boundary."""
from __future__ import annotations

from types import MethodType

from core.beichen_hub.model_roles import MODEL_ROLE_OPERATIONS
from core.beichen_hub.personality_model import PersonalityModelReadStatus


def _configured_personality_binding(settings, roles, routes):
    if settings._personality_model is None:
        return roles
    snapshot = settings._personality_model.read()
    values = dict(roles)
    if snapshot.status != PersonalityModelReadStatus.READY or snapshot.binding is None:
        values["primary_chat"] = None
        return values
    binding = {"enabled": True, "channel_id": snapshot.binding.channel_id, "model_id": snapshot.binding.model_id}
    if settings._find_route("primary_chat", binding, routes) is not None:
        binding = settings._validate_binding("primary_chat", binding, routes, require_runnable=False)
    # The saved personality selection is metadata, never a runnable fallback.
    values["primary_chat"] = binding
    return values


def install_mobile_model_role_projection(settings):
    from mobile_channel_catalog import _REMOTE_ADAPTERS

    with settings._lock:
        settings._with_personality_binding = MethodType(_configured_personality_binding, settings)
        original = settings._route_provider

        def role_routes():
            # The Android role sends a real Chat request for these adapters;
            # don't advertise a new standalone operation to LLMCore or Workbench.
            return [{**route, "operations": sorted({*route["operations"], "image_understanding"})}
                if route.get("adapter") in _REMOTE_ADAPTERS and "chat" in route.get("operations", ()) else route
                for route in original()]

        settings._route_provider = role_routes


def project_specialist_roles(settings, bindings):
    """Keep the unique primary authority, including an unconfigured primary."""
    if not isinstance(bindings, dict) or set(bindings) - (set(MODEL_ROLE_OPERATIONS) - {"primary_chat"}):
        raise ValueError("mobile.model_roles.specialist_projection_invalid")
    with settings._lock:
        routes = settings._route_provider()
        roles = settings._with_personality_binding(settings._normalize(settings._read(), routes), routes)
        for role, binding in bindings.items():
            previous = roles.get(role)
            if (isinstance(previous, dict) and isinstance(binding, dict)
                    and (previous["channel_id"], previous["model_id"]) == (binding.get("channel_id"), binding.get("model_id"))):
                # Catalog eligibility is not the user's feature switch. A
                # metadata refresh keeps the saved enable flag and role options.
                continue
            # An explicitly chosen vision role remains enabled if its channel
            # becomes unavailable; do not turn that into consent to send pixels
            # to the primary model instead.
            roles[role] = settings._validate_binding(role, binding, routes, require_runnable=role != "vision")
        return settings._commit_update({"roles": bindings}, roles)
