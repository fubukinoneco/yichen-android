"""Android OpenAI-compatible reasoning envelopes and exact provider continuations.

Only a response content string beginning at offset zero with <think> is an
envelope. Display policy never changes model generation or thought persistence.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import threading
from uuid import uuid4

from core.llm_core.contracts import ChatMessage, ChatOutput, ContentPart, ErrorInfo
from core.llm_core.remote_call.base import ProviderError, ProviderEvent
from core.llm_core.remote_call.providers.openai.adapter import OpenAIAdapter
from mobile_deepseek import (
    _binding as _bound_request, _canonical, _handoff_chain, _message_key, _read_exact_trace,
    _read_original_output, MAX_REASONING_BYTES, MAX_RECEIPTS, MAX_RETAINED_BYTES,
)


RECEIPT_KEY = "android_compat_reasoning_continuation"
RAW_KEY = "android_compat_reasoning_original"


def _binding(request):
    if request.trace_id is None and not (isinstance(request.reply_to, dict) and request.reply_to.get("beichen_hub")):
        return request.request_id, request.request_id
    return _bound_request(request)


def _reject():
    raise ProviderError(ErrorInfo(code="ANDROID-COT-002", module="REMOTE",
        message="Provider continuation provenance is unavailable or invalid; start a new Run.", retryable=False))


def _envelope_error():
    raise ProviderError(ErrorInfo(code="ANDROID-COT-001", module="REMOTE",
        message="Provider returned an incomplete, nested or oversized thinking envelope.", retryable=False))


def split_thinking_prefix(content):
    if not isinstance(content, str) or not content.startswith("<think>"):
        return None
    end = content.find("</think>", 7)
    if end < 0 or "<think>" in content[7:end]:
        _envelope_error()
    thought = content[7:end]
    if len(thought.encode("utf-8")) > MAX_REASONING_BYTES:
        _envelope_error()
    return thought, content[end + 8:]


def _route_key(channel, model_id):
    models = [model for model in channel.models if model.model_id == model_id]
    if channel.adapter != "openai" or len(models) != 1:
        _reject()
    value = {"provider_id": channel.provider_id, "adapter": channel.adapter,
        "base_url": channel.base_url, "provider_model": models[0].provider_model,
        "api_variant": channel.options.get("api_variant") or "openai_chat_completions"}
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _valid_pointer(pointer):
    return (isinstance(pointer, dict) and set(pointer) == {
        "receipt", "run_id", "invocation_id", "channel_id", "model_id", "route_sha256"}
        and all(isinstance(value, str) and 0 < len(value) <= 256 for value in pointer.values()))


def _raw_size(raw):
    if (not isinstance(raw, dict) or set(raw) - {"content", "reasoning_content"}
            or "content" not in raw):
        _reject()
    size = len(_canonical(raw).encode("utf-8"))
    if size > MAX_REASONING_BYTES:
        _envelope_error()
    return size


@dataclass(frozen=True)
class _Receipt:
    pointer: dict
    message_key: str
    text_key: str
    raw: dict
    size: int


class MobileCompatibleReasoningAdapter(OpenAIAdapter):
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

    def _chat_completions_output_items(self, message):
        split = split_thinking_prefix(message.get("content"))
        normalized = dict(message)
        if split is not None:
            normalized["content"] = split[1]
            normalized["reasoning_content"] = split[0] + str(message.get("reasoning_content") or "")
        items = super()._chat_completions_output_items(normalized)
        for item in items:
            if item.kind == "tool_call":
                item.tool_call.metadata.pop(RECEIPT_KEY, None)
        if split is not None or message.get("reasoning_content"):
            raw = {"content": deepcopy(message.get("content"))}
            if "reasoning_content" in message:
                raw["reasoning_content"] = deepcopy(message["reasoning_content"])
            _raw_size(raw)
            self._mobile_local.raw = raw
        return items

    def _chat_output(self, data):
        output = super()._chat_output(data)
        details = data.get("incomplete_details")
        if (data.get("status") == "incomplete" and isinstance(details, dict)
                and details.get("reason") == "max_output_tokens"):
            output.finish_reason = "max_output_tokens"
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
                return result
            run_id, invocation = _binding(request)
            pointer = {"receipt": uuid4().hex, "run_id": run_id, "invocation_id": invocation,
                "channel_id": request.route.channel_id, "model_id": request.route.model_id,
                "route_sha256": _route_key(self.channel, request.route.model_id)}
            calls = [item.tool_call for item in output.items if item.kind == "tool_call"]
            message = ChatMessage(role="assistant", content=[ContentPart(type="text", text=item.text)
                for item in output.items if item.kind == "text" and item.text], tool_calls=calls)
            receipt = _Receipt(pointer, _message_key(message), _message_key(message, omit_calls=True), raw, _raw_size(raw))
            with self._mobile_lock:
                if len(self._mobile_receipts) >= MAX_RECEIPTS or self._mobile_retained_bytes + receipt.size > MAX_RETAINED_BYTES:
                    _reject()
                self._mobile_receipts[pointer["receipt"]] = receipt
                self._mobile_retained_bytes += receipt.size
            for call in calls:
                call.metadata[RECEIPT_KEY] = dict(pointer)
            output.provider_metadata[RECEIPT_KEY] = pointer
            output.provider_metadata[RAW_KEY] = raw
            result.data = output.to_event_data()
            return result
        finally:
            self._mobile_local.raw = None

    def _chat_completions_payload(self, request, *, stream):
        payload = super()._chat_completions_payload(request, stream=stream)
        retained = 0
        for message, wire in zip(request.input.messages or (), payload["messages"], strict=True):
            if message.role != "assistant":
                continue
            raw = self._continuation(request, message)
            if raw is not None:
                retained += _raw_size(raw)
                if retained > MAX_RETAINED_BYTES:
                    _reject()
                wire.update(deepcopy(raw))
        return payload

    def _continuation(self, request, message):
        pointers = [call.metadata.get(RECEIPT_KEY) for call in message.tool_calls]
        pointer = next((value for value in pointers if value is not None), None)
        if pointer is not None and (not _valid_pointer(pointer) or any(value != pointer for value in pointers)):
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
                if (receipt.pointer["run_id"] != run_id
                        or receipt.pointer["invocation_id"] == invocation
                        or receipt.pointer["channel_id"] != request.route.channel_id
                        or receipt.pointer["model_id"] != request.route.model_id
                        or receipt.pointer["route_sha256"] != _route_key(self.channel, request.route.model_id)
                        or (receipt.message_key != key and (message.tool_calls or receipt.text_key != key))
                        or (pointer is not None and pointer != receipt.pointer)):
                    receipt = None
                else:
                    return deepcopy(receipt.raw)
        resolver = getattr(self._mobile_host_runtime, "_mobile_compat_reasoning_resolver", None)
        if callable(resolver):
            try:
                preview = getattr(self, "_mobile_reasoning_preview", None)
                if preview is not None:
                    return resolver(request, message, pointer, preview=preview)
                return resolver(request, message, pointer)
            except Exception:
                _reject()
        if pointer is not None:
            _reject()
        return None

    def _stream_chat_completions(self, request):
        # The main gateway is non-streaming. Preserve ordinary low-level streams,
        # but never leak a recognized envelope while streaming support is absent.
        pending, decided = "", False
        for event in super()._stream_chat_completions(request):
            text = event.data.get("text") if event.kind == "delta" else None
            if not decided and isinstance(text, str):
                pending += text
                if pending.startswith("<think>"):
                    raise ProviderError(ErrorInfo(code="ANDROID-COT-003", module="REMOTE",
                        message="Streaming thinking envelopes are not supported; use non-streaming chat.", retryable=False))
                if "<think>".startswith(pending):
                    continue
                decided = True
                yield ProviderEvent(kind="delta", data={"text": pending})
                pending = ""
            else:
                if event.kind == "completed" and pending:
                    yield ProviderEvent(kind="delta", data={"text": pending})
                    pending = ""
                yield event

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


def _plain_scheduled_request(runtime, formal_host, request, run_id, invocation, preview=None):
    """Prove a current local plan has no cross-run private material to restore."""
    from core.beichen_hub.contracts import HubRunPhase, HubRunStatus
    from core.beichen_hub.processor import RunContext
    from mobile_automatic_tasks import match_original_automatic_run
    from mobile_conversation_routes import MobileConversationRouter

    app = formal_host.app
    if formal_host._closed or app is None or app.llm_core_runtime is not runtime:
        return False
    state = app.runtime_state
    record = state.run_repository.get(run_id)
    if not MobileConversationRouter.is_scheduled_run(record):
        return False
    formal_host.governance.authorize(formal_host.scope, action="formal_memory.read")
    router = getattr(app.runtime, "_scheduled_response_router", None)
    session = state.agent_sessions.get(run_id)
    if session.handoff_source_run_id is not None:
        return False
    pending = session.pending
    if preview is not None:
        preview_request, context, invocation = preview
        if (preview_request is not request or type(context) is not RunContext
                or context.run_state.run_id != run_id or context.root_event != record.root_event
                or context.generation != record.execution_generation):
            _reject()
        expected_phase = HubRunPhase.RENDERING_PROMPT
    else:
        expected_phase = HubRunPhase.CALLING_MODEL
        if (pending is None or pending.kind != "model_invocation" or pending.invocation_id != invocation
                or pending.channel_id != request.route.channel_id or pending.model_id != request.route.model_id):
            _reject()
    if (type(router) is not MobileConversationRouter or router.host is not formal_host or router.owner.app is not app
            or app.runtime._repository is not state.run_repository
            or any(repository._database is not state._database
                   for repository in (state.run_repository, state.schedules, state.agent_sessions))
            or record.state.run_id != run_id or record.state.status != HubRunStatus.RUNNING
            or record.state.phase != expected_phase or record.state.current_invocation_id != invocation
            or not record.execution_lease_id or session.last_generation != record.execution_generation
            or session.run_id != run_id or session.root_event_id != record.root_event.event_id or session.prior_history):
        _reject()
    occurrence = match_original_automatic_run(state.schedules, state.run_repository, record)
    if occurrence is None or occurrence.status.value not in {"claimed", "submitted"}:
        _reject()
    # Reuse the original creator/current-owner proof, without resolving a
    # destination, sending a message, or obtaining any private continuation.
    router._scheduled_target(record)
    return True


def bind_mobile_compatible_reasoning(runtime, formal_host):
    def resolve(request, message, pointer, *, preview=None):
        run_id, invocation = _binding(request)
        with formal_host.identity.authenticated_operation():
            if pointer is None and _plain_scheduled_request(runtime, formal_host, request, run_id, invocation, preview):
                return None
            target = formal_host.trusted_run(run_id, read_only=True)
            app = formal_host.app
            session = app.runtime_state.agent_sessions.get(run_id)
            if not session.handoff_source_run_id:
                if pointer is not None:
                    _reject()
                return None
            comparable = message.model_dump(mode="json", exclude={"context_source_information_id"})
            if sum(item.model_dump(mode="json", exclude={"context_source_information_id"}) == comparable
                    for item in session.prior_history) != 1:
                if pointer is not None:
                    _reject()
                return None
            database = app.xingshi_graph.trace_repository._database
            chain = _handoff_chain(app, formal_host, database, target, session)
            adapter = runtime.manager._adapters.get(request.route.channel_id)
            if not isinstance(adapter, MobileCompatibleReasoningAdapter):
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
                matches.append(raw)
            if len(matches) == 1:
                return deepcopy(matches[0])
            if pointer is not None or matches:
                _reject()
            return None
    runtime._mobile_compat_reasoning_resolver = resolve


def install_mobile_compatible_reasoning(runtime):
    for identifier, adapter in tuple(runtime.manager._adapters.items()):
        if type(adapter) is OpenAIAdapter and adapter.api_variant in {"openai_chat_completions", "responses"}:
            runtime.manager._adapters[identifier] = MobileCompatibleReasoningAdapter.adopt(adapter, runtime)


def discard_mobile_compatible_reasoning_run(runtime, run_id):
    if runtime is None or getattr(runtime, "manager", None) is None:
        return
    for adapter in runtime.manager._adapters.values():
        if isinstance(adapter, MobileCompatibleReasoningAdapter):
            adapter.discard_run(run_id)
