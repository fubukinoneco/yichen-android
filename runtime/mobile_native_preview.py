"""Transient, local primary-chat projection; never an alternative delivery path."""

from __future__ import annotations

import json
import re
import threading
import time

# Same public body grammar as Beichen's native_text_stream. Anything ambiguous
# waits for the normal gateway, adapter and final authenticated delivery.
PUBLIC_WEB_CITATION_MARKER = re.compile(r"\[\[cite:web-source:[a-f0-9]{64}\]\]")
_PREVIEW_BYTES = 64 * 1024
_EXPRESSION_SOURCE_CHARS = 16_384
_EXPRESSION_FENCE = "```yc1"
_FENCE_OPEN = re.compile(r"```yc1[ \t]*\r?\n\Z")
_FENCE_CLOSE = re.compile(r"```[ \t]*\r?\n\Z")
_UNRESOLVED_MARKUP = re.compile(r"[<{\[`~\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029]|\r(?!\n)")
_COMMAND_START = re.compile(r"[ \t]*/")
_CITATION_EXAMPLE = re.compile(r"`" + PUBLIC_WEB_CITATION_MARKER.pattern + r"`(?=[^`])")
_CITATION_TAIL_CHARS = 128
_CITATION_PREVIEW = "\u2026"
_EXPRESSION_TYPES = frozenset({
    "bar", "line", "pie", "scatter", "function", "drawing", "table", "timeline",
    "tree", "flow", "network", "columns", "sum", "quiz", "experiment", "group",
})
_CONTROL_KEYS = frozenset({"action", "channel", "reasoning", "reasoning_content", "tool_calls"})


def _strict_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs) or {"action", "channel"} <= result.keys():
        raise ValueError("ambiguous expression object")
    return result


def _reject_constant(_):
    raise ValueError("nonfinite expression value")


def _public_expression_envelope(source: str) -> bool:
    if len(source) > _EXPRESSION_SOURCE_CHARS:
        return False
    try:
        obj = json.loads(source, object_pairs_hook=_strict_json_object, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return False
    # The native expression parser remains the authority for component
    # schemas. Candidates there never have a raw-source fallback while live.
    return (isinstance(obj, dict) and isinstance(obj.get("type"), str)
            and obj["type"] in _EXPRESSION_TYPES and not (_CONTROL_KEYS & obj.keys())
            and ("version" not in obj or type(obj["version"]) is int and obj["version"] == 1))


class _PublicBody:
    """Release stable prose and whole closed expression fences, never controls."""

    def __init__(self) -> None:
        self._line_start = True
        self._line_blank = True
        self._pending_cr = False
        self._after_backslash = False
        self._markup_tail = ""
        self._fence: str | None = None
        self._opening_end = 0
        self._fence_line_start = 0
        self._deferred = False

    def feed(self, text: str) -> str:
        if self._deferred:
            return ""
        if self._pending_cr:
            text = "\r" + text
        self._pending_cr = text.endswith("\r")
        if self._pending_cr:
            text = text[:-1]
        output: list[str] = []
        lines = text.split("\n")
        for index, line in enumerate(lines):
            if index < len(lines) - 1:
                line += "\n"
            if not line:
                continue
            if self._fence is None:
                fence_opening = self._feed_prose(line, output)
                if self._deferred:
                    break
                if fence_opening is None:
                    continue
                line = fence_opening
                self._fence, self._opening_end, self._fence_line_start = "", 0, 0

            # Buffer the possible fence from its first backtick. Unsupported
            # fences / oversized ambiguous input remain terminal-only.
            self._fence += line
            if len(self._fence) > _EXPRESSION_SOURCE_CHARS + 256:
                self._fence, self._deferred = None, True
                break
            if not self._opening_end:
                if not line.endswith("\n"):
                    lead = self._fence.rstrip(" \t\r")
                    if not _EXPRESSION_FENCE.startswith(lead):
                        self._fence, self._deferred = None, True
                        break
                elif _FENCE_OPEN.fullmatch(self._fence):
                    self._opening_end = self._fence_line_start = len(self._fence)
                else:
                    self._fence, self._deferred = None, True
                    break
                continue

            if line.endswith("\n"):
                if _FENCE_CLOSE.fullmatch(self._fence[self._fence_line_start:]):
                    if not _public_expression_envelope(self._fence[self._opening_end:self._fence_line_start]):
                        self._fence, self._deferred = None, True
                        break
                    output.append(self._fence)
                    self._fence = None
                    self._line_start = self._line_blank = True
                else:
                    self._fence_line_start = len(self._fence)
        return "".join(output)

    def _feed_prose(self, line: str, output: list[str]) -> str | None:
        """Append visible prose, or return the rest of a possible fence opener."""
        line = self._markup_tail + line
        self._markup_tail = ""
        offset = 0
        while offset < len(line):
            if self._line_blank and _COMMAND_START.match(line, offset):
                # All configured meme command prefixes start with slash.
                self._deferred = True
                break
            marker = _UNRESOLVED_MARKUP.search(line, offset)
            start = marker.start() if marker else len(line)
            if start > offset:
                prose = line[offset:start]
                output.append(prose)
                self._line_start = prose.endswith("\n")
                self._line_blank = self._line_start or self._line_blank and not prose.strip(" \t")
                self._after_backslash = prose.endswith("\\")
            if marker is None:
                break

            lead = marker[0]
            if not self._after_backslash and lead in "[`":
                if lead == "`" and start + 1 == len(line):
                    # The next byte distinguishes a fence from the inline example.
                    self._markup_tail = "`"
                    break
                example = line.startswith("`[", start)
                if lead == "`" and not example and self._line_start:
                    return line[start:]
                if lead == "[" or example:
                    pattern = _CITATION_EXAMPLE if example else PUBLIC_WEB_CITATION_MARKER
                    citation = pattern.match(line, start)
                    if citation is not None:
                        # Shape alone proves nothing. Keep a non-markup boundary
                        # without disclosing the source or numbering it here.
                        output.append(_CITATION_PREVIEW)
                        self._line_start = False
                        offset = citation.end()
                        continue
                    if not line.endswith("\n") and len(line) - start <= _CITATION_TAIL_CHARS:
                        self._markup_tail = line[start:]
                        break
            self._deferred = True
            break
        return None


class NativePreview:
    """One invocation, one visible content item; no cross-run mutable history."""

    def __init__(self, session_id, channel_id, provider_model, path):
        self.session_id = session_id
        self.channel_id = channel_id
        self.provider_model = provider_model
        self.path = path
        self._lock = threading.Lock()
        self._started = time.monotonic()
        self._body = _PublicBody()
        self._bytes = 0
        self._text = []
        self._joined = ""
        self._item = None
        self._closed = False
        self._first = None
        self._first_response_bytes_ms = None
        self._observed = 0
        self._frames = 0
        self._attempted = False
        self.on_first_public = None

    @classmethod
    def for_request(cls, request, adapter, session_id):
        if not session_id or adapter is None:
            return None
        channel = adapter.channel
        if (channel.channel_id != request.route.channel_id or channel.channel_role != "chat"
                or channel.adapter not in {"openai", "volcengine", "deepseek", "qwen", "glm"}):
            return None
        variant = getattr(adapter, "api_variant", "openai_chat_completions")
        path = {"responses": "/responses", "openai_chat_completions": "/chat/completions"}.get(variant)
        if not path:
            return None
        models = [model for model in channel.models if model.model_id == request.route.model_id]
        if len(models) != 1 or "streaming" not in models[0].capabilities:
            return None
        return cls(session_id, channel.channel_id, models[0].provider_model, path)

    def accepts(self, channel_id, method, path, body):
        return (channel_id == self.channel_id and method == "POST" and path == self.path
                and type(body) is dict and body.get("model") == self.provider_model
                and body.get("stream", False) is False)

    def start(self):
        with self._lock:
            if self._attempted:
                return False
            self._attempted = True
            return True

    def observe_first_response_bytes(self, elapsed_ms):
        with self._lock:
            self._first_response_bytes_ms = elapsed_ms

    def feed(self, index, text):
        notify = None
        with self._lock:
            if self._closed or self._bytes >= _PREVIEW_BYTES or self._frames >= 4096:
                return
            if self._item is None:
                self._item = index
            if self._item != index:
                return
            self._bytes += len(text.encode("utf-8"))
            if self._bytes > _PREVIEW_BYTES:
                return
            self._frames += 1
            visible = self._body.feed(text)
            if visible:
                if self._first is None and visible.strip():
                    self._first = time.monotonic()
                    notify, self.on_first_public = self.on_first_public, None
                self._text.append(visible)
        if notify is not None:
            try:
                notify()
            except Exception:
                # A display hint must never affect the provider attempt.
                pass

    def snapshot(self, session_id, invocation_id):
        with self._lock:
            if self._closed or self._first is None or session_id != self.session_id:
                return None
            if self._text:
                self._joined = "".join((self._joined, *self._text))
                self._observed += len(self._text)
                self._text.clear()
            return {"invocation_id": invocation_id, "sequence": self._observed, "text": self._joined}

    def close(self, outcome):
        with self._lock:
            self._closed = True
            self._text.clear()
            self._joined = ""
            self._body = None
            self.on_first_public = None
            return {"category": "beichen_native_stream", "schema_version": 1,
                    "protocol": "responses" if self.path == "/responses" else "chat",
                    "outcome": outcome, "public_frames": self._frames, "observed_sequence": self._observed,
                    "first_response_bytes_ms": self._first_response_bytes_ms,
                    "first_public_ms": None if self._first is None else int((self._first - self._started) * 1000),
                    "duration_ms": int((time.monotonic() - self._started) * 1000)}
