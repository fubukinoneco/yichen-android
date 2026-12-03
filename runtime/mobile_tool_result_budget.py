"""Android Beichen model projection budgets and lossless text windows."""
from __future__ import annotations

import hashlib
import json

from core.beichen_hub.agent.messages import TOOL_RESULT_INLINE_MAX_BYTES
from core.beichen_hub.contracts import CapabilityTargetKind, ToolExecutionStatus
from mobile_skill_contract import DESCRIBE_ID, GUIDANCE_READER_ID, HISTORICAL_DESCRIBE_IDS, HISTORICAL_GUIDANCE_READER_ID


MODEL_TOOL_RESULT_MAX_BYTES = 64 * 1024
COMPLETE_DEFINITION_MAX_BYTES = 128 * 1024
GUIDANCE_RESULT_MAX_BYTES = 24 * 1024
DESCRIBE_PROTOCOL_IDS = HISTORICAL_DESCRIBE_IDS | {DESCRIBE_ID}
_VENDOR_SUMMARY_KEYS = {"summary", "beginning", "ending", "truncated"}


def serialized_output_bytes(value):
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8"))


def model_output_limit(result):
    if result.capability_id in (GUIDANCE_READER_ID, HISTORICAL_GUIDANCE_READER_ID):
        return GUIDANCE_RESULT_MAX_BYTES
    output = result.output
    if result.status == ToolExecutionStatus.SUCCEEDED and isinstance(output, dict):
        if result.capability_id in DESCRIBE_PROTOCOL_IDS or (
                result.capability_id == "beichen.describe_capability"
                and output.get("target_kind") in (CapabilityTargetKind.TOOL.value,
                    CapabilityTargetKind.ABILITY_PROTOCOL.value, "skill", "mcp")
                and isinstance(output.get("definition"), dict)):
            return COMPLETE_DEFINITION_MAX_BYTES
    return MODEL_TOOL_RESULT_MAX_BYTES


def restore_inline_tool_output(result, payload):
    """Restore only trusted executor output replaced by the vendor renderer."""
    projected = payload.get("output")
    if (not isinstance(projected, dict) or projected.get("truncated") is not True
            or projected.keys() != _VENDOR_SUMMARY_KEYS):
        return False
    limit = model_output_limit(result)
    if limit <= TOOL_RESULT_INLINE_MAX_BYTES:
        return False
    if TOOL_RESULT_INLINE_MAX_BYTES < serialized_output_bytes(result.output) <= limit:
        payload["output"] = result.output
        return True
    return False


def fit_text_result(text, render):
    """Return render(prefix); the caller owns its exact continuation metadata."""
    # Existing text producers keep their smaller lossless page contract.
    def fits(value):
        return serialized_output_bytes(value) <= TOOL_RESULT_INLINE_MAX_BYTES

    result = render(text)
    if fits(result):
        return result
    low, high, best = 1, len(text) - 1, None
    while low <= high:
        length = (low + high) // 2
        candidate = render(text[:length])
        if fits(candidate):
            best, low = candidate, length + 1
        else:
            high = length - 1
    if best is None:
        raise ValueError("mobile.tool_result_envelope_exceeds_inline_budget")
    return best


def bounded_model_chunk(result):
    """Keep the lossless record hash, advancing only the complete visible bytes."""
    def render(text):
        raw = text.encode("utf-8")
        end = result["byte_offset"] + len(raw)
        value = {**result, "chunk_text": text, "chunk_bytes": len(raw),
            "next_offset": end if end < result["total_bytes"] else None}
        if "chunk_sha256" in value:
            value["chunk_sha256"] = hashlib.sha256(raw).hexdigest()
        return value

    return fit_text_result(result["chunk_text"], render)
