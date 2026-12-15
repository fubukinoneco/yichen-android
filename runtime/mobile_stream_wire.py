"""Bounded SSE assemblers, ported from Yichen core/openai_wire.py (2026-12-14).

Only the public delta callback is projected. Completed provider objects still
go through the original Android adapters, AgentRunner and outbox.
"""

from hashlib import sha256
import json
from time import monotonic_ns


_MAX_BYTES = 32 * 1024 * 1024
_MAX_ITEMS = 128
_LIVE_CHARS = 32 * 1024
_LIVE_INTERVAL_NS = 50_000_000


class InvalidStream(ValueError):
    pass


class StreamCapacityExceeded(InvalidStream):
    pass


def _message_text(item):
    return "".join(part.get("text", part.get("refusal", "")) for part in item.get("content", ())
                   if type(part) is dict and isinstance(part.get("text", part.get("refusal", "")), str))


ASSISTANT_MESSAGE_PHASES = ("commentary", "partial_answer", "final_answer")


def _channel(item):
    phase = item.get("phase")
    return {"channel": phase} if phase in ASSISTANT_MESSAGE_PHASES else {}


class ResponsesStream:
    def __init__(self, *, emit=None, report_usage=None, item_added=None, item_completed=None, emit_public_text=None):
        self.emit = emit
        self.report_usage = report_usage
        self.item_added = item_added
        self.item_completed = item_completed
        self.emit_public_text = emit_public_text
        self.response = None
        self.items = {}
        self.live = {}
        self.bytes = 0
        self.lines = []
        self.frame_bytes = 0
        self.first_ns = None
        self.last_ns = None
        self.last_emit_ns = None

    @staticmethod
    def iter_lines(chunks, *, allow_unterminated=False):
        """Bound the decompressed stream before an unterminated line allocates."""
        pending = bytearray()
        total = 0
        for chunk in chunks:
            total += len(chunk)
            if total > _MAX_BYTES:
                raise StreamCapacityExceeded("Responses event stream too large")
            start = 0
            while (end := chunk.find(b"\n", start)) >= 0:
                pending.extend(chunk[start:end])
                try:
                    yield pending.rstrip(b"\r").decode("utf-8", "strict")
                except UnicodeError:
                    raise InvalidStream("Responses stream is not UTF-8") from None
                pending.clear()
                start = end + 1
            pending.extend(chunk[start:])
        if pending and allow_unterminated:
            try:
                yield pending.decode("utf-8", "strict")
            except UnicodeError:
                raise InvalidStream("provider stream is not UTF-8") from None
        elif pending:
            raise InvalidStream("unterminated Responses event")

    def feed(self, line: str, *, wire_size: int | None = None) -> bool:
        """Consume a line and report a complete protocol terminal frame."""
        if not line:
            if self.lines:
                try:
                    event = json.loads("\n".join(self.lines), parse_constant=lambda _: self._invalid())
                except (ValueError, RecursionError):
                    raise InvalidStream("invalid Responses event") from None
                self.lines.clear()
                self.frame_bytes = 0
                self._event(event)
                return self.response is not None
            return False
        field, _, value = line.partition(":")
        size = len(line.encode("utf-8")) + 1 if wire_size is None else wire_size
        self.bytes += size
        self.frame_bytes += size
        if self.bytes > _MAX_BYTES or self.frame_bytes > _MAX_BYTES:
            raise StreamCapacityExceeded("Responses event stream too large")
        if field == "data":
            self.lines.append(value.removeprefix(" "))
        return False

    @staticmethod
    def _invalid():
        raise InvalidStream("nonfinite Responses number")

    @staticmethod
    def _observe_phase(expected, item):
        phase = _channel(item).get("channel")
        if phase is not None:
            if expected.get("channel", phase) != phase:
                raise InvalidStream("Responses item changed explicit phase")
            expected["channel"] = phase

    def _event(self, event):
        if type(event) is not dict:
            raise InvalidStream("invalid Responses event")
        kind = event.get("type")
        if kind == "error":
            raise InvalidStream("Responses stream reported an error")
        if self.response is not None:
            raise InvalidStream("event after terminal Responses event")
        if kind in ("response.completed", "response.incomplete", "response.failed"):
            response = event.get("response")
            if type(response) is not dict or response.get("status") != kind.split(".")[1]:
                raise InvalidStream("invalid terminal Responses event")
            self.response = response
            if self.report_usage is not None and isinstance(response.get("usage"), dict):
                self.report_usage(response["usage"])
            return
        if kind == "response.output_item.added":
            index, item = event.get("output_index"), event.get("item")
            if (type(index) is not int or not 0 <= index < _MAX_ITEMS or index in self.items or type(item) is not dict):
                raise InvalidStream("invalid Responses item identity")
            if not isinstance(item.get("id"), str) or not 0 < len(item["id"]) <= 256:
                raise InvalidStream("invalid Responses item id")
            if self.item_completed is not None and any(row["id"] == item["id"] for row in self.items.values()):
                raise InvalidStream("repeated Responses item id")
            self.items[index] = {"type": item.get("type"), "id": item.get("id"), **_channel(item)}
            if self.emit_public_text is not None:
                self.items[index]["public_text"] = (
                    item.get("type") == "message" and item.get("role") == "assistant"
                    and item.get("phase") in (None, "partial_answer", "final_answer")
                )
            if self.first_ns is None and item.get("type") in ("message", "reasoning", "function_call"):
                self.first_ns = monotonic_ns()
            if self.item_added is not None and item.get("type") in ("message", "reasoning"):
                self.item_added(index, {"item_type": "assistant_message" if item["type"] == "message" else "reasoning",
                                        **(_channel(item) if item["type"] == "message" else {})})
            return
        if kind == "response.output_item.done":
            index, item = event.get("output_index"), event.get("item")
            expected = self.items.get(index) if type(index) is int else None
            if (expected is None or type(item) is not dict or expected["id"] != item.get("id")
                    or expected["type"] != item.get("type")):
                raise InvalidStream("completed Responses item changed identity")
            if self.item_completed is not None and expected["type"] == "message":
                if expected.get("done"):
                    raise InvalidStream("repeated completed Responses item")
                expected["done"] = True
                self._observe_phase(expected, item)
                if (expected.get("channel") == "commentary" and item.get("role") == "assistant"
                        and item.get("status") in (None, "completed") and (body := _message_text(item))):
                    expected["completed_text_sha256"] = sha256(body.encode()).digest()
                    self.item_completed(index, {"item_type": "assistant_message", "channel": "commentary", "text": body})
            return
        if kind not in ("response.output_text.delta", "response.refusal.delta", "response.function_call_arguments.delta",
                        "response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
            return
        index, delta = event.get("output_index"), event.get("delta")
        item = self.items.get(index) if type(index) is int else None
        if item is None or item["id"] != event.get("item_id") or type(delta) is not str:
            raise InvalidStream("Responses delta has no exact output item")
        if item.get("done"):
            raise InvalidStream("Responses delta followed item completion")
        if not delta:
            return
        self.last_ns = monotonic_ns()
        if (self.emit_public_text is not None and item.get("public_text")
                and kind in ("response.output_text.delta", "response.refusal.delta")
                and type(part := event.get("content_index", 0)) is int and part == 0):
            self.emit_public_text(index, delta)
        if self.emit is None or item["type"] != "message" or kind not in ("response.output_text.delta", "response.refusal.delta"):
            return
        if index not in self.live and len(self.live) >= 8:
            return
        old = self.live.get(index, "")
        if len(old) >= _LIVE_CHARS:
            return
        self.live[index] = old + delta[:_LIVE_CHARS - len(old)]
        if old and self.last_emit_ns is not None and self.last_ns - self.last_emit_ns < _LIVE_INTERVAL_NS:
            return
        self.last_emit_ns = self.last_ns
        self.emit({key: {"item_type": "assistant_message", "text": text,
                         **({"channel": self.items[key]["channel"]} if "channel" in self.items[key] else {})}
                   for key, text in self.live.items()})

    def finish(self) -> dict:
        if self.response is None or self.lines:
            raise InvalidStream("Responses stream has no terminal response")
        output = self.response.get("output", [])
        if type(output) is not list or len(output) > _MAX_ITEMS:
            raise InvalidStream("invalid terminal Responses items")
        if self.item_completed is not None:
            ids = [row["id"] for row in output if type(row) is dict and isinstance(row.get("id"), str)]
            if len(ids) != len(set(ids)):
                raise InvalidStream("repeated terminal Responses item id")
        for index, item in self.items.items():
            if (index >= len(output) or type(output[index]) is not dict or output[index].get("id") != item["id"]
                    or output[index].get("type") != item["type"]):
                raise InvalidStream("terminal Responses item changed identity")
            if self.item_completed is not None and item["type"] == "message":
                terminal = output[index]
                self._observe_phase(item, terminal)
                if (digest := item.get("completed_text_sha256")) is not None and (
                        terminal.get("role") != "assistant" or terminal.get("status") not in (None, "completed")
                        or sha256(_message_text(terminal).encode()).digest() != digest):
                    raise InvalidStream("terminal Responses item changed completed commentary")
                if "channel" in item and not _channel(terminal):
                    output[index] = {**terminal, "phase": item["channel"]}
        return self.response

    def timings(self, started: int, elapsed: int) -> dict:
        first = self.first_ns
        return {"elapsed_ms": elapsed, "first_token_ms": None if first is None else (first - started) // 1_000_000,
                # Transport events do not delimit provider decoding time.
                "decode_ms": None}


class ChatStream(ResponsesStream):
    """Normalize true Chat Completions SSE without publishing reasoning text."""

    def __init__(self, *, emit=None, report_usage=None, item_added=None, emit_public_text=None):
        super().__init__(emit=emit, report_usage=report_usage, item_added=item_added, emit_public_text=emit_public_text)
        self.text = []
        self.reasoning = []
        self.calls = {}
        self.usage = None
        self.finish_reason = None
        self.done = False
        self.response_id = None
        self.public_text = True

    def feed(self, line, *, wire_size=None):
        if not line and self.lines == ["[DONE]"]:
            self.lines.clear()
            self.frame_bytes = 0
            if self.done or self.finish_reason is None:
                raise InvalidStream("premature terminal Chat event")
            self.done = True
            if self.report_usage is not None and self.usage is not None:
                self.report_usage(self.usage)
            return True
        return super().feed(line, wire_size=wire_size)

    def _record_progress(self):
        self.last_ns = monotonic_ns()
        if self.first_ns is None:
            self.first_ns = self.last_ns

    def _event(self, event):
        if self.done or type(event) is not dict or event.get("error"):
            raise InvalidStream("invalid Chat event")
        identity = event.get("id")
        if isinstance(identity, str):
            if self.response_id is not None and identity != self.response_id:
                raise InvalidStream("Chat response changed identity")
            self.response_id = identity
        usage = event.get("usage")
        if isinstance(usage, dict):
            self.usage = usage
        choices = event.get("choices")
        if not choices:
            if self.report_usage is not None and self.finish_reason is not None and isinstance(usage, dict):
                self.report_usage(usage)
            return
        if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
            raise InvalidStream("ambiguous Chat choices")
        choice = choices[0]
        delta = choice.get("delta")
        if choice.get("index", 0) != 0 or type(delta) is not dict or self.finish_reason is not None:
            raise InvalidStream("invalid Chat choice")
        text = delta.get("content")
        thought = delta.get("reasoning_content")
        calls = delta.get("tool_calls")
        if self.emit_public_text is not None and (calls or delta.get("role") not in (None, "assistant")):
            self.public_text = False
        progress = bool(isinstance(text, str) and text or isinstance(thought, str) and thought)
        if progress:
            self._record_progress()
        if isinstance(thought, str) and thought:
            if not self.reasoning and self.item_added is not None:
                self.item_added(1, {"item_type": "reasoning"})
            self.reasoning.append(thought)
        if isinstance(text, str) and text:
            if not self.text and self.item_added is not None:
                self.item_added(0, {"item_type": "assistant_message"})
            self.text.append(text)
            if self.emit_public_text is not None and self.public_text:
                self.emit_public_text(0, text)
            previous = self.live.get(0, "")
            if self.emit is not None and len(previous) < _LIVE_CHARS:
                self.live[0] = previous + text[:_LIVE_CHARS - len(previous)]
                if self.last_emit_ns is None or self.last_ns - self.last_emit_ns >= _LIVE_INTERVAL_NS:
                    self.last_emit_ns = self.last_ns
                    self.emit({0: {"item_type": "assistant_message", "text": self.live[0]}})
        if calls is not None:
            if type(calls) is not list:
                raise InvalidStream("invalid Chat tool delta")
            tool_progress = False
            for call in calls:
                if type(call) is not dict or type(call.get("index")) is not int or not 0 <= call["index"] < 32:
                    raise InvalidStream("invalid Chat tool index")
                item = self.calls.setdefault(call["index"], {"id": None, "type": "function",
                                                              "function": {"name": "", "arguments": ""}})
                if "id" in call:
                    if not isinstance(call["id"], str) or item["id"] not in (None, call["id"]):
                        raise InvalidStream("Chat tool id changed")
                    tool_progress = tool_progress or bool(call["id"] and item["id"] is None)
                    item["id"] = call["id"]
                function = call.get("function", {})
                if call.get("type", "function") != "function" or type(function) is not dict:
                    raise InvalidStream("invalid Chat function delta")
                for key in ("name", "arguments"):
                    if key not in function:
                        continue
                    fragment = function[key]
                    if type(fragment) is not str or len(item["function"][key]) + len(fragment) > 64 * 1024:
                        raise InvalidStream("invalid or oversized Chat function delta")
                    item["function"][key] += fragment
                    tool_progress = tool_progress or bool(fragment)
            if tool_progress and not progress:
                self._record_progress()
        finish_reason = choice.get("finish_reason")
        if finish_reason is not None:
            if not isinstance(finish_reason, str):
                raise InvalidStream("invalid Chat finish reason")
            self.finish_reason = finish_reason
            if self.report_usage is not None and isinstance(usage, dict):
                self.report_usage(usage)

    def finish(self):
        if not self.done or self.lines:
            raise InvalidStream("Chat stream has no terminal event")
        calls = [self.calls[index] for index in sorted(self.calls)]
        identified = [item for item in calls if item["id"] and item["function"]["name"]]
        if self.finish_reason in ("length", "content_filter"):
            calls = identified
        elif calls and (self.finish_reason != "tool_calls" or len(identified) != len(calls)):
            raise InvalidStream("Chat tool call did not complete")
        message = {"content": "".join(self.text),
                   "reasoning_content": "".join(self.reasoning),
                   "tool_calls": calls}
        return {"id": self.response_id, "usage": self.usage,
                "choices": [{"message": message, "finish_reason": self.finish_reason}]}
