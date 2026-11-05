"""Pure bounded excerpts of already authorized, policy-filtered memory text."""
from __future__ import annotations

from collections import deque
import json


COMPRESSED_MEMORY_PRESENTATION_VERSION = "android.memory.compressed.v1"
COMPRESSION_NOTICE = (
    "\u538b\u7f29\u8bb0\u5fc6\uff0c\u5185\u5bb9\u8f83\u591a\uff0c\u5982\u9700\u8bf7\u5230\u5bf9\u5e94\u4f4d\u7f6e\u67e5\u770b\u3002"
    "\u672a\u5c55\u5f00\u90e8\u5206\u672a\u8bfb\uff1b\u9996\u5c3e\u7247\u6bb5\u4e0d\u4ee3\u8868\u5b8c\u6574\u7cbe\u8bfb\u6216\u7406\u89e3\u5168\u6587\u3002"
)


def presentation_text(value):
    """Extract only the already filtered body or safe activity summary."""
    body_key = "thought" if "thought" in value else "content" if "content" in value else None
    if body_key is not None:
        body = value[body_key]
    elif isinstance(value.get("summary"), str):
        return None, value["summary"], "activity_summary"
    elif isinstance(value.get("tools"), list):
        return None, "\n".join(item["summary"] for item in value["tools"]
            if isinstance(item, dict) and isinstance(item.get("summary"), str)), "tool_summaries"
    else:
        return None, "", "no_body"
    if isinstance(body, str):
        return body_key, body, "text"
    texts = []

    def collect(part):
        if isinstance(part, list):
            for child in part:
                collect(child)
        elif isinstance(part, dict):
            for key, child in part.items():
                if key in {"text", "content"} and isinstance(child, str):
                    texts.append(child)
                elif isinstance(child, (list, dict)):
                    collect(child)

    collect(body)
    if texts:
        return body_key, "\n".join(texts), "body_text_fields"
    return body_key, json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")), "body_json"


def edge_excerpt(text, budget):
    """Prefer three complete sentences at either end; never split UTF-8."""
    first, last, count = [], deque(maxlen=4), 0
    for index, char in enumerate(text):
        if char in "\u3002\uff01\uff1f!?" or char == "." and (index + 1 == len(text) or text[index + 1].isspace()):
            end = index + 1
            if len(first) < 3:
                first.append(end)
            last.append(end)
            count += 1
    if not last or last[-1] != len(text):
        if len(first) < 3:
            first.append(len(text))
        last.append(len(text))
        count += 1
    head_target, tail_target = first[-1], last[0] if count > 3 else 0
    used, head_end = 0, 0
    for index in range(head_target):
        size = len(text[index].encode("utf-8"))
        if used + size > budget:
            break
        used, head_end = used + size, head_end + 1
    used, tail_start = 0, len(text)
    for index in range(len(text) - 1, tail_target - 1, -1):
        size = len(text[index].encode("utf-8"))
        if used + size > budget:
            break
        used, tail_start = used + size, tail_start - 1
    if head_end >= tail_start:
        tail_start = len(text)
    sentences = (head_end == head_target and tail_start == tail_target
        and head_end < tail_start and count > 6)
    return text[:head_end], text[tail_start:], head_end, tail_start, sentences


def excerpt_metadata(text, budget):
    head, tail, head_end, tail_start, sentences = edge_excerpt(text, budget)
    return head + "\n\u2026\n" + tail, {
        "version": COMPRESSED_MEMORY_PRESENTATION_VERSION,
        "notice": COMPRESSION_NOTICE,
        "full_text_presented": False,
        "omitted_middle": head_end < tail_start,
        "excerpt_kind": "sentences" if sentences else "bounded_fragments",
    }, [[0, head_end], [tail_start, len(text)]]
