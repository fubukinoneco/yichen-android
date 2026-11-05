"""Fit complete text windows inside the original model tool-result envelope."""
from __future__ import annotations

import hashlib
import json

from core.beichen_hub.agent.messages import TOOL_RESULT_INLINE_MAX_BYTES


def fit_text_result(text, render):
    """Return render(prefix); the caller owns its exact continuation metadata."""
    def fits(value):
        return len(json.dumps(value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")) <= TOOL_RESULT_INLINE_MAX_BYTES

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
