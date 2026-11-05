"""Android adapter for the Android-maintained derived planning domain."""

from __future__ import annotations

import ctypes
import json
from pathlib import Path


class PlanningError(RuntimeError):
    def __init__(self, code, field=None, current_revision=None):
        self.code = code
        self.field = field
        self.current_revision = current_revision
        super().__init__(code)

    def as_dict(self):
        # Same categories and retryability as the desktop RPC planning/error.rs.
        categories = {
            "planning.request_invalid": ("validation", "never"),
            "planning.item_not_found": ("not_found", "never"),
            "planning.reference_not_found": ("not_found", "never"),
            "planning.storage_unavailable": ("dependency_unavailable", "manual"),
            "planning.domain_unavailable": ("dependency_unavailable", "manual"),
            "planning.storage_integrity": ("integrity", "never"),
            "planning.effect_uncertain": ("temporarily_unavailable", "manual"),
            "planning.scope_denied": ("authorization", "after_condition"),
            "planning.scope_closed": ("conflict", "after_condition"),
        }
        category, retryability = categories.get(self.code, ("conflict", "after_condition"))
        return {"code": self.code, "category": category, "retryability": retryability,
                "messageKey": "error." + self.code,
                "safeParams": {"field": self.field} if self.field is not None else {},
                "fieldErrors": [{"path": self.field or "payload", "code": "planning.field_invalid",
                                 "messageKey": "error.planning.field_invalid"}] if category == "validation" else [],
                "currentRevision": self.current_revision}


def fail(kind, field=None, current_revision=None):
    aliases = {"invalid_input": "request_invalid", "not_found": "item_not_found",
               "scope_mismatch": "scope_denied", "closed": "scope_closed"}
    raise PlanningError("planning." + aliases.get(kind, kind), field, current_revision)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class NativeDomain:
    """No Python substitute for date, currency or recurrence business rules."""

    def __init__(self, path=None):
        library = str(path) if path is not None else "libyichen_planning_domain.so"
        try:
            self._library = ctypes.CDLL(library)
            self._call = self._library.yichen_planning_domain_call
            self._call.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            self._call.restype = ctypes.c_void_p
            self._free = self._library.yichen_planning_domain_free
            self._free.argtypes = [ctypes.c_void_p]
            self._free.restype = None
        except (OSError, AttributeError):
            fail("domain_unavailable")

    def call(self, operation, payload=None, **fields):
        try:
            value = encode({"operation": operation, "payload": payload, **fields}).encode("utf-8")
        except (ValueError, TypeError, OverflowError):
            fail("invalid_input", "payload")
        if not 0 < len(value) <= 2 * 1024 * 1024:
            fail("invalid_input", "payload")
        buffer = ctypes.create_string_buffer(value)
        pointer = self._call(buffer, len(value))
        if not pointer:
            fail("storage_integrity")
        try:
            result = json.loads(ctypes.string_at(pointer).decode("utf-8"))
        except (ValueError, UnicodeError):
            fail("storage_integrity")
        finally:
            self._free(pointer)
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            fail("storage_integrity")
        if not result["ok"]:
            raise PlanningError(result.get("code", "planning.storage_integrity"),
                                result.get("field"), result.get("current_revision"))
        return result["data"]

    def validate(self, command, payload):
        return self.call("validate", payload, command=command)
