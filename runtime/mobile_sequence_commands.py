"""Manual, version-bound read of an original tool definition, not execution."""
from __future__ import annotations

import json
import re

from core.beichen_hub.governance.contracts import HardPermission
from mobile_identity import MobileIdentityError
from mobile_persona_commands import MobilePersonaCommandError, _binding
from xingshi_contracts import XingshiAccessDenied


class MobileSequenceDefinitionError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _read_sequence_definition(owner, payload):
    if (not isinstance(payload, dict) or set(payload) != {
            "capability_id", "expected_generation", "expected_definition_hash"}
            or not isinstance(payload["capability_id"], str)
            or len(payload["capability_id"]) > 256
            or re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", payload["capability_id"]) is None
            or type(payload["expected_generation"]) is not int
            or payload["expected_generation"] < 1
            or not isinstance(payload["expected_definition_hash"], str)
            or re.fullmatch(r"[0-9a-f]{64}", payload["expected_definition_hash"]) is None):
        raise MobileSequenceDefinitionError("mobile.sequence.definition_request_invalid")
    host, repository, content = _binding(owner)
    with host.identity.authenticated_operation(repository._scope):
        content._mobile_barrier._validate()
        host.governance.authorize(host.scope, action="system.settings")
        permission = host.governance.authorize_current(
            host.governance.status()["person_id"], HardPermission.SYSTEM_SETTINGS)
        if not isinstance(permission, dict) or permission.get("allowed") is not True:
            raise MobileSequenceDefinitionError("mobile.sequence.definition_permission_denied")
        registry = owner.app.capability_registry
        # Original inspection is schema-free; its current immutable registration
        # is read here under the same registry lock, without calling its handler.
        with registry._lock:
            generation = registry._generation
            current = registry._history.get(generation)
            if not registry._started or current is None:
                raise MobileSequenceDefinitionError("mobile.sequence.definition_unavailable")
            if generation != payload["expected_generation"]:
                raise MobileSequenceDefinitionError("mobile.sequence.definition_generation_changed")
            registration = current.registrations.get(payload["capability_id"])
            if registration is None:
                raise MobileSequenceDefinitionError("mobile.sequence.definition_unavailable")
            definition_hash = registration.definition.definition_hash
            if definition_hash != payload["expected_definition_hash"]:
                raise MobileSequenceDefinitionError("mobile.sequence.definition_changed")
            definition = registration.definition.model_dump(mode="json")
            if definition["capability_id"] != payload["capability_id"]:
                raise MobileSequenceDefinitionError("mobile.sequence.definition_unavailable")
            result = {"capability_id": payload["capability_id"],
                      "registry_generation": generation,
                      "definition_hash": definition_hash, "definition": definition}
            encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            if len(encoded.encode("utf-8")) > 131072:
                raise MobileSequenceDefinitionError("mobile.sequence.definition_too_large")
            result = json.loads(encoded)
        content._mobile_barrier._validate()
        host.identity.authorize(host.scope, action="mobile.sequence.definition.read")
        return result


def invoke_sequence_definition(owner, payload):
    try:
        return _read_sequence_definition(owner, payload)
    except (MobileIdentityError, MobilePersonaCommandError, XingshiAccessDenied):
        raise MobileSequenceDefinitionError("mobile.sequence.definition_authorization_failed") from None
