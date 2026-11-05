"""Closed, non-authoritative projection of native appearance observations."""
from __future__ import annotations

from typing import Any

_MAX = 2**63 - 1
_HEX = frozenset(("source_digest", "session_digest", "scope_digest", "content_version", "manifest_sha256", "call_digest"))
_OPTIONAL_HEX = frozenset(("task_digest", "operation_digest", "asset_sha256", "receipt_digest"))
_COUNTS = frozenset(("native_generation", "owner_epoch", "asset_count", "sequence", "summary_count",
    "upload_call_count", "confirmed_range_count", "confirmed_payload_bytes", "verified_skip_range_count", "verified_skip_payload_bytes"))
_NULLABLE_COUNTS = frozenset(("first_missing_asset_count", "remaining_missing_asset_count", "publication_payload_bytes"))
_BOOLS = frozenset(("published", "observation_continuous", "native_scope_complete"))
_FIELDS = _HEX | _OPTIONAL_HEX | _COUNTS | _NULLABLE_COUNTS | _BOOLS | {"schema_version", "metric", "path", "call"}
_METRIC = "host_checksum_confirmed_h2_business_payload_bytes"


def _hex(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def project(value: Any) -> dict[str, Any] | None:
    """Invalid observation is unavailable, never a different business result."""
    try:
        if (type(value) is not dict or set(value) != _FIELDS or type(value["schema_version"]) is not int
                or value["schema_version"] != 1 or value["metric"] != _METRIC
                or value["path"] not in ("personal", "server")
                or value["call"] not in ("capture", "prepare", "decode", "asset", "next", "upload", "metadata")
                or any(not _hex(value[key]) for key in _HEX)
                or any(value[key] is not None and not _hex(value[key]) for key in _OPTIONAL_HEX)
                or any(type(value[key]) is not int or not 0 <= value[key] <= _MAX for key in _COUNTS)
                or any(value[key] is not None and (type(value[key]) is not int or not 0 <= value[key] <= _MAX) for key in _NULLABLE_COUNTS)
                or any(type(value[key]) is not bool for key in _BOOLS)):
            return None
        if (value["sequence"] == 0 or value["asset_count"] > 512
                or value["confirmed_range_count"] > value["upload_call_count"]
                or any(value[key] is not None and value[key] > value["asset_count"]
                    for key in ("first_missing_asset_count", "remaining_missing_asset_count"))
                or (value["summary_count"] > 0 and value["first_missing_asset_count"] is None)
                or (any(value[key] is not None for key in _OPTIONAL_HEX)
                    and any(value[key] is None for key in ("task_digest", "operation_digest", "asset_sha256")))):
            return None
        complete = value["native_scope_complete"]
        if complete:
            if (not value["published"] or not value["observation_continuous"] or value["summary_count"] == 0
                    or value["upload_call_count"] != value["confirmed_range_count"]
                    or value["publication_payload_bytes"] != value["confirmed_payload_bytes"]
                    or value["remaining_missing_asset_count"] != 0):
                return None
        elif value["publication_payload_bytes"] is not None:
            return None
        return dict(value)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def project_result(value: dict[str, Any]) -> dict[str, Any]:
    result = dict(value)
    if "appearance_observation" in result:
        observation = project(result.pop("appearance_observation"))
        # A publication keeps its owner epoch across bounded transport batches.
        if observation is not None and any(key in result and result[key] != observation[observed]
                for key, observed in (("native_generation", "native_generation"),
                    ("content_version", "content_version"), ("sha256", "asset_sha256"))):
            observation = None
        if observation is not None:
            result["appearance_observation"] = observation
    return result
