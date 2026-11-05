"""Android native Ollama continuations with authenticated, bounded originals.

The shared DTO has no thinking field. Opaque receipts refer to the actual native
assistant message in the existing ModelOutput trace, not to request-supplied CoT.
Native tool IDs are optional; result names are resolved inside one protocol group.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import threading
from uuid import uuid4

from core.llm_core.contracts import ChatMessage, ChatOutput, ContentPart, ErrorInfo
from core.llm_core.remote_call.base import ProviderError
from core.llm_core.remote_call.providers.ollama.adapter import OllamaAdapter
from mobile_deepseek import (
    _binding as _bound_request, _canonical, _handoff_chain, _message_key, _read_exact_trace,
    _read_original_output, MAX_REASONING_BYTES, MAX_RECEIPTS, MAX_RETAINED_BYTES,
)


RECEIPT_KEY = "android_ollama_continuation"
RAW_KEY = "android_ollama_original"


def _reject():
    raise ProviderError(ErrorInfo(code="ANDROID-OLLAMA-001", module="REMOTE",
        message="Ollama continuation provenance is unavailable or invalid; start a new Run.", retryable=False))


def _binding(request):
    if request.trace_id is None and not (isinstance(request.reply_to, dict) and request.reply_to.get("beichen_hub")):
        return request.request_id, request.request_id
    try:
        return _bound_request(request)
    except Exception:
        _reject()


def _route_key(channel, model_id):
    models = [model for model in channel.models if model.model_id == model_id]
    if channel.adapter != "ollama" or len(models) != 1:
        _reject()
    value = {"provider_id": channel.provider_id, "adapter": channel.adapter,
        "base_url": channel.base_url, "provider_model": models[0].provider_model,
        "default_parameters": models[0].default_parameters}
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _valid_pointer(pointer):
    return (isinstance(pointer, dict) and set(pointer) == {
        "receipt", "run_id", "invocation_id", "channel_id", "model_id", "route_sha256"}
        and all(isinstance(value, str) and 0 < len(value) <= 256 for value in pointer.values()))


def _raw_size(raw):
    if (not isinstance(raw, dict) or set(raw) - {"role", "content", "thinking", "tool_calls"}
            or raw.get("role") != "assistant"
            or any(key in raw and not isinstance(raw[key], str) for key in ("content", "thinking"))
            or ("tool_calls" in raw and not isinstance(raw["tool_calls"], list))):
        _reject()
    for call in raw.get("tool_calls", []):
        if (not isinstance(call, dict) or set(call) - {"id", "type", "function"}
                or ("id" in call and not isinstance(call["id"], str))
                or ("type" in call and call["type"] != "function")):
            _reject()
        function = call.get("function")
        if (not isinstance(function, dict) or set(function) - {"index", "name", "arguments"}
                or not isinstance(function.get("name"), str) or not function["name"]
                or ("index" in function and (type(function["index"]) is not int or function["index"] < 0))):
            _reject()
    try:
        size = len(_canonical(raw).encode("utf-8"))
    except (TypeError, ValueError):
        _reject()
    if size > MAX_REASONING_BYTES:
        _reject()
    return size


def _assistant(output):
    return ChatMessage(role="assistant", content=[ContentPart(type="text", text=item.text)
        for item in output.items if item.kind == "text" and item.text],
        tool_calls=[item.tool_call for item in output.items if item.kind == "tool_call"])


@dataclass(frozen=True)
class _Receipt:
    pointer: dict
    message_key: str
    text_key: str
    raw: dict
    size: int


class MobileOllamaAdapter(OllamaAdapter):
    def _initialize_mobile(self, host_runtime=None):
        self._mobile_host_runtime = host_runtime
        self._mobile_local = threading.local()
        self._mobile_lock = threading.RLock()
        self._mobile_receipts = {}
        self._mobile_retained_bytes = 0

    def __init__(self, channel, runtime, artifacts):
        super().__init__(channel, runtime, artifacts)
        self._initialize_mobile()

    @classmethod
    def adopt(cls, original, runtime):
        replacement = object.__new__(cls)
        replacement.__dict__.update(original.__dict__)
        replacement._initialize_mobile(runtime)
        return replacement

    def _chat_output(self, message, response):
        output = super()._chat_output(message, response)
        if not (message.get("tool_calls") or "thinking" in message):
            return output
        raw = {"role": message.get("role", "assistant")}
        for key in ("content", "thinking"):
            if key in message:
                raw[key] = deepcopy(message[key])
        if "tool_calls" in message:
            # Retain native fields (including index/real ID), never remote-authored
            # host receipts or arbitrary metadata masquerading as provenance.
            raw["tool_calls"] = []
            for call in message["tool_calls"] or []:
                original = {key: deepcopy(call[key]) for key in ("id", "type") if key in call}
                original["function"] = {key: deepcopy(call["function"][key])
                    for key in ("index", "name", "arguments") if key in call.get("function", {})}
                raw["tool_calls"].append(original)
        _raw_size(raw)
        self._mobile_local.raw = raw
        return output

    def execute(self, request, progress=None, resume_state=None):
        self._mobile_local.raw = None
        try:
            result = super().execute(request, progress=progress, resume_state=resume_state)
            raw = self._mobile_local.raw
            if raw is None:
                return result
            output = ChatOutput.model_validate({key: result.data[key] for key in (
                "items", "finish_reason", "provider_response_id", "status", "provider_metadata") if key in result.data})
            if not any(item.kind == "tool_call" or (item.kind == "text" and item.text) for item in output.items):
                # Thinking-only is not an assistant continuation or a public answer.
                # The shared Runner classifies a valid length finish separately.
                return result
            run_id, invocation = _binding(request)
            pointer = {"receipt": uuid4().hex, "run_id": run_id, "invocation_id": invocation,
                "channel_id": request.route.channel_id, "model_id": request.route.model_id,
                "route_sha256": _route_key(self.channel, request.route.model_id)}
            message = _assistant(output)
            receipt = _Receipt(pointer, _message_key(message), _message_key(message, omit_calls=True), raw, _raw_size(raw))
            with self._mobile_lock:
                if len(self._mobile_receipts) >= MAX_RECEIPTS or self._mobile_retained_bytes + receipt.size > MAX_RETAINED_BYTES:
                    _reject()
                self._mobile_receipts[pointer["receipt"]] = receipt
                self._mobile_retained_bytes += receipt.size
            for call in message.tool_calls:
                call.metadata[RECEIPT_KEY] = dict(pointer)
            output.provider_metadata[RECEIPT_KEY] = dict(pointer)
            output.provider_metadata[RAW_KEY] = deepcopy(raw)
            result.data = output.to_event_data()
            return result
        finally:
            self._mobile_local.raw = None

    def _checked_raw(self, raw, message):
        _raw_size(raw)
        try:
            original = _assistant(OllamaAdapter._chat_output(self, raw, {}))
            stripped = not message.tool_calls
            if _message_key(original, omit_calls=stripped) != _message_key(message):
                _reject()
        except Exception:
            _reject()
        result = deepcopy(raw)
        if not message.tool_calls:
            result.pop("tool_calls", None)
        return result

    def _chat_payload(self, request, *, stream):
        payload = super()._chat_payload(request, stream=stream)
        messages = request.input.messages or []
        # Typed messages own input; model/request options cannot inject thinking.
        payload["messages"] = [self._chat_message(message) for message in messages]
        retained, outstanding = 0, {}
        for message, wire in zip(messages, payload["messages"], strict=True):
            if message.role == "tool":
                source = outstanding.pop(message.tool_call_id, None)
                if source is None:
                    _reject()
                wire["tool_name"] = source[0]
                if source[1]:
                    wire["tool_call_id"] = source[1]
                continue
            if outstanding:
                _reject()
            if message.role != "assistant":
                continue
            raw = self._continuation(request, message)
            if raw is not None:
                retained += _raw_size(raw)
                if retained > MAX_RETAINED_BYTES:
                    _reject()
                wire.clear()
                wire.update(raw)
            if message.tool_calls:
                if raw is None:
                    _reject()
                for call, native in zip(message.tool_calls, raw.get("tool_calls", []), strict=True):
                    outstanding[call.call_id] = (call.name, native.get("id"))
        if outstanding:
            _reject()
        return payload

    def _continuation(self, request, message):
        pointers = [call.metadata.get(RECEIPT_KEY) for call in message.tool_calls]
        pointer = pointers[0] if pointers else None
        if pointers and (not _valid_pointer(pointer) or any(value != pointer for value in pointers)):
            _reject()
        if pointer is None and not request.trace_id:
            return None
        if pointer is None and any(part.type != "text" for part in message.content):
            return None
        run_id, invocation = _binding(request)
        key = _message_key(message)
        with self._mobile_lock:
            receipt = self._mobile_receipts.get(pointer.get("receipt")) if pointer else None
            if pointer is None and not message.tool_calls:
                matches = [value for value in self._mobile_receipts.values()
                    if value.text_key == key and value.pointer["run_id"] == run_id
                    and value.pointer["model_id"] == request.route.model_id]
                if len(matches) > 1:
                    _reject()
                receipt = matches[0] if matches else None
            if receipt is not None:
                if (receipt.pointer["run_id"] == run_id and receipt.pointer["invocation_id"] != invocation
                        and receipt.pointer["channel_id"] == request.route.channel_id
                        and receipt.pointer["model_id"] == request.route.model_id
                        and receipt.pointer["route_sha256"] == _route_key(self.channel, request.route.model_id)
                        and (receipt.message_key == key or (not message.tool_calls and receipt.text_key == key))
                        and (pointer is None or pointer == receipt.pointer)):
                    return self._checked_raw(receipt.raw, message)
        resolver = getattr(self._mobile_host_runtime, "_mobile_ollama_resolver", None)
        if callable(resolver):
            try:
                raw = resolver(request, message, pointer)
                return None if raw is None else self._checked_raw(raw, message)
            except Exception:
                _reject()
        if pointer is not None or message.tool_calls:
            _reject()
        return None

    def discard_run(self, run_id):
        with self._mobile_lock:
            for identifier, receipt in tuple(self._mobile_receipts.items()):
                if receipt.pointer["run_id"] == run_id:
                    self._mobile_retained_bytes -= receipt.size
                    del self._mobile_receipts[identifier]

    def close(self):
        with self._mobile_lock:
            self._mobile_receipts.clear()
            self._mobile_retained_bytes = 0
        super().close()


def bind_mobile_ollama_continuation(runtime, formal_host):
    def resolve(request, message, pointer):
        run_id, invocation = _binding(request)
        with formal_host.identity.authenticated_operation():
            target = formal_host.trusted_run(run_id, read_only=True)
            app = formal_host.app
            session = app.runtime_state.agent_sessions.get(run_id)
            if not session.handoff_source_run_id:
                if pointer is not None or message.tool_calls:
                    _reject()
                return None
            comparable = message.model_dump(mode="json", exclude={"context_source_information_id"})
            if sum(item.model_dump(mode="json", exclude={"context_source_information_id"}) == comparable
                    for item in session.prior_history) != 1:
                _reject()
            database = app.xingshi_graph.trace_repository._database
            chain = _handoff_chain(app, formal_host, database, target, session)
            adapter = runtime.manager._adapters.get(request.route.channel_id)
            if not isinstance(adapter, MobileOllamaAdapter):
                _reject()
            matches = []
            for source, previous_invocation in chain:
                if pointer is not None and pointer["run_id"] != source.state.run_id:
                    continue
                source_invocation = pointer["invocation_id"] if pointer else previous_invocation
                decoded = _read_original_output(database, source, source_invocation, allow_missing=pointer is None)
                if decoded is None:
                    continue
                output, original = decoded
                candidate = output.provider_metadata.get(RECEIPT_KEY)
                if candidate is None and pointer is None:
                    continue
                stripped = pointer is None and not message.tool_calls
                if _message_key(original, omit_calls=stripped) != _message_key(message):
                    if pointer is not None:
                        _reject()
                    continue
                if (not _valid_pointer(candidate) or (pointer is not None and candidate != pointer)
                        or candidate["run_id"] != source.state.run_id or candidate["invocation_id"] != source_invocation
                        or candidate["invocation_id"] == invocation
                        or (candidate["channel_id"], candidate["model_id"]) != (request.route.channel_id, request.route.model_id)
                        or candidate["route_sha256"] != _route_key(adapter.channel, request.route.model_id)
                        or any(call.metadata.get(RECEIPT_KEY) != candidate for call in original.tool_calls)):
                    _reject()
                route, _ = _read_exact_trace(database, run_id=source.state.run_id, invocation_id=source_invocation,
                    category="llm_request", name="llm.request.submitting", component="beichen.llm_gateway")
                if (not isinstance(route, dict) or route.get("trace_id") != source.state.run_id
                        or route.get("route") != {"channel_id": candidate["channel_id"], "model_id": candidate["model_id"]}):
                    _reject()
                raw = output.provider_metadata.get(RAW_KEY)
                _raw_size(raw)
                if (raw.get("thinking") or None) != output.reasoning:
                    _reject()
                matches.append(adapter._checked_raw(raw, message))
            if len(matches) == 1:
                return matches[0]
            if pointer is not None or message.tool_calls or matches:
                _reject()
            return None
    runtime._mobile_ollama_resolver = resolve


def install_mobile_ollama_adapters(runtime):
    for identifier, adapter in tuple(runtime.manager._adapters.items()):
        if type(adapter) is OllamaAdapter:
            runtime.manager._adapters[identifier] = MobileOllamaAdapter.adopt(adapter, runtime)


def discard_mobile_ollama_run(runtime, run_id):
    if runtime is None or getattr(runtime, "manager", None) is None:
        return
    for adapter in runtime.manager._adapters.values():
        if isinstance(adapter, MobileOllamaAdapter):
            adapter.discard_run(run_id)
