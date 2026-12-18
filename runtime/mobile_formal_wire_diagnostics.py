"""Content-free observation of registered formal requests at the real transport.

The Core worker supplies the actual LLMRequest correlation. No request, provider
result, cancellation, retry, iterator or physical-call ownership is replaced.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import hmac
import json
import os
import time

import mobile_formal_diagnostics as diagnostic


_WORKER = ContextVar("mobile_formal_wire_worker", default=None)
_FINGERPRINT_KEY = os.urandom(32)
STREAM_PROGRESS_SECONDS = 1.0
MAX_TOOL_DETAILS = 8
MAX_ARGUMENT_NODES = 512
MAX_ARGUMENT_DEPTH = 8
MAX_ARGUMENT_PARSE_BYTES = 65536
_ROLES = ("system", "user", "assistant", "tool")
_FINISH_REASONS = frozenset({"stop", "length", "tool_calls", "function_call",
    "content_filter", "max_output_tokens", "completed", "incomplete", "failed",
    "cancelled", "end_turn", "max_tokens", "tool_use", "stop_sequence", "error"})


def _emit(phase, fields, **values):
    try:
        diagnostic.emit_formal_diagnostic(phase, **{**fields, **values})
    except Exception:
        pass


def _observer_failed(observer, point, error):
    if observer is None or not diagnostic.xingshi_detail_debug_enabled():
        return
    try:
        if point not in observer.observer_failures:
            observer.observer_failures.add(point)
            observer.emit("wire.observer.failed", reject_point=point,
                exception_type=type(error).__name__)
    except Exception:
        pass


def _new_digest(domain):
    return hmac.new(_FINGERPRINT_KEY, domain.encode("ascii"), hashlib.sha256)


def _json_measure(value, domain):
    digest, size = _new_digest(domain), 0
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    for part in encoder.iterencode(value):
        encoded = part.encode("utf-8")
        digest.update(encoded)
        size += len(encoded)
    return size, digest.hexdigest()


def _text_bytes(value):
    return len(value.encode("utf-8")) if isinstance(value, str) else 0


def _content_bytes(value):
    if isinstance(value, str):
        return _text_bytes(value)
    if isinstance(value, list):
        return sum(_text_bytes(part.get("text")) for part in value if isinstance(part, dict))
    return 0


def _content_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(part["text"] for part in value
            if isinstance(part, dict) and isinstance(part.get("text"), str))
    return ""


def _argument_shape(value):
    counts = {"key_count": 0, "scalar_count": 0, "array_count": 0, "object_count": 0}
    pending, visited, truncated = [(value, 0)], 0, False
    while pending:
        item, depth = pending.pop()
        visited += 1
        if visited > MAX_ARGUMENT_NODES or depth > MAX_ARGUMENT_DEPTH:
            truncated = True
            break
        if isinstance(item, dict):
            counts["object_count"] += 1
            counts["key_count"] += len(item)
            if len(item) + len(pending) + visited > MAX_ARGUMENT_NODES:
                truncated = True
                break
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            counts["array_count"] += 1
            if len(item) + len(pending) + visited > MAX_ARGUMENT_NODES:
                truncated = True
                break
            pending.extend((child, depth + 1) for child in item)
        else:
            counts["scalar_count"] += 1
    return counts, truncated


def _tool_summary(call):
    function = call.get("function") if isinstance(call.get("function"), dict) else call
    name, arguments = function.get("name"), function.get("arguments", {})
    parse_truncated = False
    if isinstance(arguments, str):
        if _text_bytes(arguments) <= MAX_ARGUMENT_PARSE_BYTES:
            try:
                arguments = json.loads(arguments)
            except (ValueError, TypeError):
                pass
        else:
            parse_truncated = True
    size, argument_fingerprint = _json_measure(arguments, "tool.arguments")
    digest = _new_digest("tool.call")
    if isinstance(name, str):
        digest.update(name.encode("utf-8"))
    digest.update(argument_fingerprint.encode("ascii"))
    fingerprint = digest.hexdigest()
    counts, truncated = _argument_shape(arguments)
    values = {"tool_argument_bytes": size, "tool_arguments_fingerprint": fingerprint,
        "argument_shape_truncated": truncated or parse_truncated,
        **{"tool_argument_" + key: value for key, value in counts.items()}}
    if isinstance(name, str) and name in diagnostic.TOOL_NAMES:
        values["tool_name"] = name
    return values


def _input_summary(payload):
    size, fingerprint = _json_measure(payload, "wire.input")
    messages = payload.get("messages", payload.get("input", []))
    messages = messages if isinstance(messages, list) else []
    roles = {role + "_message_count": 0 for role in _ROLES}
    text_bytes, reasoning_bytes, calls = 0, 0, []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role in _ROLES:
            roles[role + "_message_count"] += 1
        elif message.get("type") == "function_call_output":
            roles["tool_message_count"] += 1
        elif message.get("type") == "function_call":
            roles["assistant_message_count"] += 1
        text_bytes += _content_bytes(message.get("content"))
        if message.get("type") == "function_call_output":
            text_bytes += _text_bytes(message.get("output"))
        reasoning_bytes += _text_bytes(message.get("reasoning_content"))
        for call in message.get("tool_calls") or []:
            if isinstance(call, dict):
                calls.append(call)
        if message.get("type") == "function_call":
            calls.append(message)
    text_bytes += _text_bytes(payload.get("instructions"))
    tools = payload.get("tools")
    tools = tools if isinstance(tools, list) else []
    argument_counts = {"request_argument_" + key: 0 for key in (
        "bytes", "key_count", "scalar_count", "array_count", "object_count")}
    details, truncated = [], False
    for call in calls:
        detail = _tool_summary(call)
        for key in argument_counts:
            argument_counts[key] += detail[key.replace("request_argument_", "tool_argument_")]
        truncated = truncated or detail["argument_shape_truncated"]
        details.append(detail)
    values = {"provider_input_bytes": size, "input_fingerprint": fingerprint,
        "input_bytes_estimated": True, "request_message_count": len(messages),
        "request_text_bytes": text_bytes, "request_reasoning_bytes": reasoning_bytes,
        "request_tool_call_count": len(calls), "tool_schema_count": len(tools),
        "argument_shape_truncated": truncated, **roles, **argument_counts}
    names = []
    for tool in tools:
        if isinstance(tool, dict):
            function = tool.get("function") if isinstance(tool.get("function"), dict) else tool
            name = function.get("name")
            if isinstance(name, str) and name in diagnostic.TOOL_NAMES:
                names.append({"tool_name": name})
    values["output_truncated"] = len(names) > MAX_TOOL_DETAILS or len(details) > MAX_TOOL_DETAILS
    return values, names[:MAX_TOOL_DETAILS], details[-MAX_TOOL_DETAILS:]


def _usage_fields(usage):
    if usage is None:
        return {"usage_present": False}
    if not isinstance(usage, dict):
        usage = {key: getattr(usage, key, None) for key in (
            "input_tokens", "output_tokens", "total_tokens", "provider_usage")}
    values = {"usage_present": True}
    for target, keys in {
        "usage_input_tokens": ("input_tokens", "prompt_tokens", "prompt_eval_count"),
        "usage_output_tokens": ("output_tokens", "completion_tokens", "eval_count"),
        "usage_total_tokens": ("total_tokens",),
    }.items():
        for key in keys:
            count = usage.get(key)
            if type(count) is int and count >= 0:
                values[target] = count
                break
    provider_usage = usage.get("provider_usage")
    sources = [usage, provider_usage] if isinstance(provider_usage, dict) else [usage]
    for source in sources:
        for key in ("completion_tokens_details", "output_tokens_details"):
            details = source.get(key)
            if isinstance(details, dict) and type(details.get("reasoning_tokens")) is int:
                values["usage_reasoning_tokens"] = details["reasoning_tokens"]
    return values


def _error_fields(error):
    info = getattr(error, "error", error)
    values = {"failure_code": getattr(info, "code", None)}
    status = getattr(error, "status_code", None)
    if type(status) is int and 100 <= status <= 599:
        values["http_status_code"] = status
    details = getattr(info, "details", None)
    subtype = details.get("timeout_subtype") if isinstance(details, dict) else None
    if isinstance(subtype, str) and subtype in {
            "connect", "read", "write", "pool", "unknown", "total_budget"}:
        values["timeout_subtype"] = subtype
    if values["failure_code"] == "REMOTE-006" and getattr(info, "module", None) == "REMOTE":
        # Classify only adapter-owned suffixes; never copy provider text or arguments.
        message = getattr(info, "message", None)
        if isinstance(message, str) and message.endswith(" returned invalid tool arguments"):
            values["reject_point"] = "tool_arguments_invalid_json"
        elif isinstance(message, str) and message.endswith(" tool arguments must be a JSON object"):
            values["reject_point"] = "tool_arguments_not_object"
        else:
            values["reject_point"] = "provider_response_format_other"
    return values


def _raw_output(value):
    choices = value.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = choice.get("message", choice.get("delta", value.get("message")))
    if isinstance(message, dict):
        return {"text": _content_text(message.get("content")),
            "reasoning": message.get("reasoning_content", message.get("thinking")),
            "tool_calls": message.get("tool_calls") or []}
    kind = value.get("type")
    if kind in {"response.output_text.delta", "response.refusal.delta"}:
        return {"text": value.get("delta")}
    if kind in {"response.reasoning_text.delta", "response.reasoning_summary_text.delta"}:
        return {"reasoning": value.get("delta")}
    response = value.get("response") if isinstance(value.get("response"), dict) else value
    items = []
    for item in response.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            items.append({"kind": "text", "text": _content_text(item.get("content"))})
        elif item.get("type") == "reasoning":
            items.append({"kind": "reasoning", "text": _content_text(item.get("summary"))})
        elif item.get("type") == "function_call":
            items.append({"kind": "tool_call", "tool_call": item})
    return {"items": items} if items else {}


class _OutputCounter:
    def __init__(self):
        self.text_bytes = self.reasoning_bytes = self.tool_calls = 0
        self.text_digest = _new_digest("output.text")
        self.reasoning_digest = _new_digest("output.reasoning")
        self.tool_digest = _new_digest("output.tools")
        self.details = []

    def add(self, data):
        items = data.get("items")
        if isinstance(items, list):
            texts = [item.get("text") for item in items if isinstance(item, dict) and item.get("kind") == "text"]
            thoughts = [item.get("text") for item in items if isinstance(item, dict) and item.get("kind") == "reasoning"]
            calls = [item.get("tool_call") for item in items if isinstance(item, dict) and item.get("kind") == "tool_call"]
        else:
            texts, thoughts, calls = [data.get("text")], [data.get("reasoning")], data.get("tool_calls") or []
        for values, digest, attr in ((texts, self.text_digest, "text_bytes"),
                (thoughts, self.reasoning_digest, "reasoning_bytes")):
            for value in values:
                if isinstance(value, str):
                    encoded = value.encode("utf-8")
                    digest.update(encoded)
                    setattr(self, attr, getattr(self, attr) + len(encoded))
        for call in calls:
            if isinstance(call, dict):
                detail = _tool_summary(call)
                self.tool_digest.update(detail["tool_arguments_fingerprint"].encode("ascii"))
                self.tool_calls += 1
                if len(self.details) < MAX_TOOL_DETAILS:
                    self.details.append(detail)

    def summary(self):
        digest = _new_digest("output.summary")
        for item in (self.text_digest, self.reasoning_digest, self.tool_digest):
            digest.update(item.digest())
        return {"text_bytes": self.text_bytes, "reasoning_bytes": self.reasoning_bytes,
            "output_tool_call_count": self.tool_calls, "output_fingerprint": digest.hexdigest(),
            "response_empty": not (self.text_bytes or self.reasoning_bytes or self.tool_calls),
            "output_truncated": self.tool_calls > MAX_TOOL_DETAILS}


class _Worker:
    def __init__(self, request, fields):
        self.request_id = request.request_id
        self.fields = {**fields, "request_id": request.request_id}
        self.streaming = bool(request.stream)
        self.started = time.monotonic()
        self.call_index = 0
        self.observer_failures = set()
        self.output = _OutputCounter()

    def emit(self, phase, **fields):
        _emit(phase, self.fields, streaming=self.streaming, wire_call_index=self.call_index, **fields)


@contextmanager
def formal_worker_request(request, *, record=None):
    worker, token = None, None
    try:
        fields = diagnostic.lookup_request(request.request_id) if diagnostic.xingshi_detail_debug_enabled() else None
        if fields is not None:
            worker = _Worker(request, fields)
    except Exception:
        pass
    try:
        token = _WORKER.set(worker)
        if worker is not None:
            worker.emit("wire.worker.begin")
    except Exception:
        pass
    try:
        yield
    except BaseException as error:
        if worker is not None:
            worker.emit("wire.worker.failed", exception_type=type(error).__name__, outcome="failed")
        raise
    finally:
        try:
            if worker is not None:
                status = getattr(record, "status", None)
                outcome = status.value if hasattr(status, "value") else "returned"
                worker.emit("wire.worker.end", outcome=outcome,
                    duration_ms=max(0, int((time.monotonic() - worker.started) * 1000)))
                diagnostic.unregister_request(worker.request_id)
        except Exception:
            pass
        finally:
            if token is not None:
                try:
                    _WORKER.reset(token)
                except Exception:
                    pass


class _WireCall:
    def __init__(self, worker, protocol):
        self.worker, self.protocol = worker, protocol
        self.started = self.last_progress = time.monotonic()
        self.queue_started = None
        self.queue_wait_ms = 0
        self.chunks = self.response_bytes = 0
        self.terminal = self.response_error = False
        self.finish_reason = None
        self.usage = {"usage_present": False}
        self.observer_failures = set()
        self.output = _OutputCounter()
        worker.call_index += 1
        self.index = worker.call_index

    def emit(self, phase, **fields):
        _emit(phase, self.worker.fields, wire_call_index=self.index,
            streaming=self.protocol != "json", wire_protocol=self.protocol,
            duration_ms=max(0, int((time.monotonic() - self.started) * 1000)), **fields)

    def receive(self, value):
        self.chunks += 1
        size, _ = _json_measure(value, "wire.response")
        self.response_bytes += size
        if isinstance(value, dict):
            self.response_error = self.response_error or bool(value.get("error"))
            choices = value.get("choices")
            choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
            response = value.get("response") if isinstance(value.get("response"), dict) else value
            reason = choice.get("finish_reason", value.get("done_reason", response.get("status")))
            incomplete = response.get("incomplete_details")
            if response.get("status") == "incomplete" and isinstance(incomplete, dict) and incomplete.get("reason") == "max_output_tokens":
                reason = "max_output_tokens"
            if isinstance(reason, str) and reason in _FINISH_REASONS:
                self.finish_reason = reason
            if reason is not None or value.get("done") is True or value.get("type") in {
                    "response.completed", "response.failed", "response.incomplete"}:
                self.terminal = True
            self.response_error = self.response_error or bool(response.get("error")) or value.get("type") == "response.failed"
            output = _raw_output(value)
            # Responses may repeat all content in their terminal event.
            if value.get("type") not in {"response.completed", "response.incomplete"} or not (
                    self.output.text_bytes or self.output.reasoning_bytes or self.output.tool_calls):
                self.output.add(output)
            usage = response.get("usage")
            if usage is None and ("prompt_eval_count" in value or "eval_count" in value):
                usage = value
            if usage is not None:
                self.usage = _usage_fields(usage)
        self.pulse()

    def pulse(self):
        if self.protocol == "json":
            return
        now = time.monotonic()
        if self.chunks == 1 or now - self.last_progress >= STREAM_PROGRESS_SECONDS:
            self.last_progress = now
            self.emit("wire.response.first" if self.chunks == 1 else "wire.stream.progress",
                observation_kind="parsed_sse_item" if self.protocol == "sse" else "parsed_json_line",
                **self.summary())

    def summary(self):
        values = {"response_chunk_count": self.chunks, "response_bytes": self.response_bytes,
            "response_bytes_estimated": True, "first_byte_observed": False,
            "queue_wait_ms": self.queue_wait_ms, "stream_terminal_seen": self.terminal,
            "response_error_present": self.response_error, **self.usage}
        try:
            values.update(self.output.summary())
        except Exception as error:
            _observer_failed(self, "output_summary", error)
        if self.finish_reason is not None:
            values["finish_reason"] = self.finish_reason
        return values


def new_wire_call(protocol, payload):
    worker, call = None, None
    try:
        if not diagnostic.xingshi_detail_debug_enabled():
            return None
        worker = _WORKER.get()
        if worker is None:
            return None
        call = _WireCall(worker, protocol)
        if isinstance(payload, dict):
            values, names, details = _input_summary(payload)
            call.emit("wire.input", observation_kind="provider_json_payload", **values)
            for detail in names + details:
                call.emit("wire.input", observation_kind="tool_structure", **detail)
        return call
    except Exception as error:
        _observer_failed(call or worker, "input_summary", error)
        return call


def wire_event(call, phase):
    if call is None or not diagnostic.xingshi_detail_debug_enabled():
        return
    try:
        if phase == "wire.queue.wait":
            call.queue_started = time.monotonic()
        elif phase == "wire.queue.acquired" and call.queue_started is not None:
            call.queue_wait_ms = max(0, int((time.monotonic() - call.queue_started) * 1000))
        call.emit(phase, queue_wait_ms=call.queue_wait_ms)
    except Exception as error:
        _observer_failed(call, phase, error)


def wire_receive(call, value):
    if call is not None and diagnostic.xingshi_detail_debug_enabled():
        try:
            call.receive(value)
        except Exception as error:
            _observer_failed(call, "response_summary", error)
            try:
                call.pulse()
            except Exception as pulse_error:
                _observer_failed(call, "response_progress", pulse_error)


def wire_finish(call, error=None):
    if call is None:
        return
    try:
        if not diagnostic.xingshi_detail_debug_enabled():
            if error is not None:
                call.emit("wire.failed", outcome="failed", **_error_fields(error),
                    exception_type=type(error).__name__)
            return
        if error is None:
            call.emit("wire.response.end", outcome="returned" if call.protocol == "json" else "eof",
                observation_kind="json_return" if call.protocol == "json" else "iterator_end", **call.summary())
        else:
            info = getattr(error, "error", None)
            code = getattr(info, "code", None)
            outcome = "closed" if isinstance(error, GeneratorExit) else "cancelled" if code == "TASK-CANCELLED" else "failed"
            call.emit("wire.failed", outcome=outcome, **_error_fields(error),
                exception_type=type(error).__name__, **call.summary())
    except Exception as observer_error:
        _observer_failed(call, "response_terminal", observer_error)
        call.emit("wire.failed" if error is not None else "wire.response.end",
            outcome="closed" if isinstance(error, GeneratorExit) else "failed" if error is not None else "returned")


class _ObservedStream:
    def __init__(self, stream, call, receipt):
        self.stream, self.call, self.receipt = stream, call, receipt

    def __iter__(self):
        return self

    def __next__(self):
        return self._receive(next(self.stream))

    def _receive(self, item):
        if self.receipt is not None:
            self.receipt.receive(item)
        wire_receive(self.call, item)
        return item

    def __getattr__(self, name):
        if name not in {"send", "throw", "close"}:
            raise AttributeError(name)
        delegate = getattr(self.stream, name)
        if name == "close":
            return delegate
        def delegated(*args):
            return self._receive(delegate(*args))
        return delegated


def observed_stream(stream, call, receipt=None):
    return stream if call is None and receipt is None else _ObservedStream(stream, call, receipt)


def observe_core_result(request, event_type, *, provider_event=None, data=None, usage=None, error=None, **unused):
    worker = None
    try:
        kind = event_type.value if hasattr(event_type, "value") else event_type
        info = getattr(error, "error", error)
        if kind == "task.failed" and getattr(info, "code", None) == "REMOTE-006":
            # Normal chat failures also need a content-free reason when detailed logging is off.
            diagnostic.emit_formal_diagnostic("wire.worker.failed", outcome="failed",
                request_id=request.request_id, run_id=request.trace_id, **_error_fields(error))
            return
        if not diagnostic.xingshi_detail_debug_enabled():
            return
        worker = _WORKER.get()
        if worker is None or request.request_id != worker.request_id:
            return
        if provider_event is not None:
            data, usage = provider_event.data, provider_event.usage
        data = data if isinstance(data, dict) else {}
        if kind == "stream.reset":
            worker.output = _OutputCounter()
        elif kind == "stream.delta":
            worker.output.add(data)
        elif kind == "task.completed":
            if not worker.streaming or "items" in data:
                worker.output = _OutputCounter()
                worker.output.add(data)
            values = worker.output.summary()
            reason = data.get("finish_reason")
            if isinstance(reason, str) and reason in _FINISH_REASONS:
                values["finish_reason"] = reason
            worker.emit("wire.output", outcome="received", observation_kind="typed_provider_output",
                **values, **_usage_fields(usage))
            for detail in worker.output.details:
                worker.emit("wire.output", observation_kind="tool_structure", **detail)
        elif kind == "task.failed":
            worker.emit("wire.worker.failed", outcome="failed", **_error_fields(error))
    except Exception as observer_error:
        _observer_failed(worker, "typed_output", observer_error)


def forget_formal_request(request):
    try:
        request_id = request.get("request_id") if isinstance(request, dict) else request.request_id
        diagnostic.unregister_request(request_id)
    except Exception:
        pass


def observe_core_lifecycle(stage, *, record=None, **details):
    if record is None or not (stage == "request.rejected" or (
            stage == "task.cancelled" and details.get("was_running") is False)):
        return
    try:
        fields = diagnostic.lookup_request(record.request.request_id)
        if fields is not None:
            error = details.get("error")
            code = error.get("code") if isinstance(error, dict) else "TASK-CANCELLED"
            _emit("wire.worker.failed", fields, observation_kind="core_before_dispatch",
                outcome="rejected" if stage == "request.rejected" else "cancelled", failure_code=code)
            diagnostic.unregister_request(record.request.request_id)
    except Exception:
        pass
