"""Android-only DeepSeek parameters and exact, provider-owned continuations.

The upstream message schema intentionally has no provider reasoning field.
An opaque receipt survives in the existing tool metadata; reasoning itself is
never accepted from request options or copied into a new persistence owner.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import threading
from uuid import uuid4
import zlib

from core.llm_core.contracts import ChatOutput, ErrorInfo, ToolCallOutputItem
from core.llm_core.remote_call.base import ProviderError
from core.llm_core.remote_call.providers.deepseek.adapter import DeepSeekAdapter


THINKING_OPTION = "android_deepseek_thinking_mode"
RECEIPT_KEY = "android_deepseek_continuation"
MAX_REASONING_BYTES = 2 * 1024 * 1024
MAX_RETAINED_BYTES = 16 * 1024 * 1024
MAX_RECEIPTS = 512
MAX_TRACE_BYTES = 4 * 1024 * 1024
MAX_HANDOFF_HOPS = 8


def thinking_mode(channel):
    if channel.adapter != "deepseek":
        return None
    value = channel.options.get(THINKING_OPTION)
    if value is None or value == "default":
        return None
    if value not in ("enabled", "disabled"):
        raise ValueError("mobile.channels.deepseek_thinking_invalid")
    return value


def _reject():
    raise ProviderError(ErrorInfo(code="ANDROID-DS-001", module="REMOTE",
        message="DeepSeek continuation provenance is unavailable or invalid; start a new Run.",
        retryable=False))


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _message_key(message, *, omit_calls=False):
    if message.role != "assistant" or any(part.type != "text" for part in message.content):
        _reject()
    value = {"text": "".join(part.text or "" for part in message.content), "calls": []}
    if not omit_calls:
        value["calls"] = [{"id": call.call_id, "name": call.name, "arguments": call.arguments}
                          for call in message.tool_calls]
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _binding(request):
    envelope = request.reply_to.get("beichen_hub") if isinstance(request.reply_to, dict) else None
    invocation = envelope.get("invocation_id") if isinstance(envelope, dict) else request.request_id
    run_id = request.trace_id
    if (not isinstance(run_id, str) or not run_id or not isinstance(invocation, str) or not invocation
            or (isinstance(envelope, dict) and envelope.get("run_id") != run_id)):
        _reject()
    return run_id, invocation


def _valid_pointer(pointer):
    return (isinstance(pointer, dict) and set(pointer) == {
        "receipt", "run_id", "invocation_id", "channel_id", "model_id", "route_sha256"}
        and all(isinstance(value, str) and 0 < len(value) <= 256 for value in pointer.values()))


def _route_sha256(channel, model_id):
    models = [model for model in channel.models if model.model_id == model_id]
    if channel.adapter != "deepseek" or len(models) != 1:
        _reject()
    value = {"provider_id": channel.provider_id, "adapter": channel.adapter,
             "base_url": channel.base_url, "provider_model": models[0].provider_model}
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Receipt:
    pointer: dict
    message_key: str
    text_key: str
    reasoning: str | None


class MobileDeepSeekAdapter(DeepSeekAdapter):
    def _initialize_mobile(self, host_runtime=None):
        self._mobile_host_runtime = host_runtime
        self._mobile_lock = threading.RLock()
        self._mobile_receipts = {}
        self._mobile_retained_bytes = 0

    def __init__(self, channel, runtime, artifacts):
        super().__init__(channel, runtime, artifacts)
        self._initialize_mobile()

    @classmethod
    def adopt(cls, original, host_runtime):
        replacement = object.__new__(cls)
        replacement.__dict__.update(original.__dict__)
        replacement._initialize_mobile(host_runtime)
        return replacement

    def _chat_payload(self, request, *, stream):
        payload = super()._chat_payload(request, stream=stream)
        mode = thinking_mode(self.channel)
        if mode is not None:
            payload["thinking"] = {"type": mode}
        # A channel override never rewrites stored model defaults. With no
        # override the original adapter's parameter precedence stays intact.
        thinking = payload.get("thinking")
        if not request.tools or (isinstance(thinking, dict) and thinking.get("type") == "disabled"):
            return payload
        retained = 0
        for message, wire in zip(request.input.messages or (), payload["messages"], strict=True):
            if message.role != "assistant":
                continue
            reasoning = self._continuation(request, message)
            if reasoning is None:
                continue
            retained += len(reasoning.encode("utf-8"))
            if retained > MAX_RETAINED_BYTES:
                _reject()
            wire["reasoning_content"] = reasoning
        return payload

    def execute(self, request, progress=None, resume_state=None):
        result = super().execute(request, progress=progress, resume_state=resume_state)
        if not request.tools:
            return result
        output = ChatOutput.model_validate({key: result.data[key] for key in (
            "items", "finish_reason", "provider_response_id", "status", "provider_metadata") if key in result.data})
        if not any(item.kind == "tool_call" or (item.kind == "text" and item.text) for item in output.items):
            return result
        calls = [item.tool_call for item in output.items if isinstance(item, ToolCallOutputItem)]
        for call in calls:
            call.metadata.pop(RECEIPT_KEY, None)
        has_reasoning = any(item.kind == "reasoning" for item in output.items)
        reasoning = "".join(item.text for item in output.items if item.kind == "reasoning") if has_reasoning else None
        if not has_reasoning:
            # The original merge decides API-default/request/model precedence.
            # An authenticated absence receipt is not an empty thought.
            mode = thinking_mode(self.channel)
            thinking = super()._chat_payload(request, stream=False).get("thinking") if mode is None else {"type": mode}
            if isinstance(thinking, dict) and thinking.get("type") == "disabled":
                result.data = output.to_event_data()
                return result
        size = len((reasoning or "").encode("utf-8"))
        if size > MAX_REASONING_BYTES:
            _reject()
        run_id, invocation = _binding(request)
        pointer = {"receipt": uuid4().hex, "run_id": run_id, "invocation_id": invocation,
                   "channel_id": request.route.channel_id, "model_id": request.route.model_id,
                   "route_sha256": _route_sha256(self.channel, request.route.model_id)}
        from core.llm_core.contracts import ChatMessage, ContentPart
        message = ChatMessage(role="assistant", content=[ContentPart(type="text", text=item.text)
            for item in output.items if item.kind == "text" and item.text], tool_calls=calls)
        receipt = _Receipt(pointer, _message_key(message), _message_key(message, omit_calls=True), reasoning)
        with self._mobile_lock:
            if len(self._mobile_receipts) >= MAX_RECEIPTS or self._mobile_retained_bytes + size > MAX_RETAINED_BYTES:
                _reject()
            self._mobile_receipts[pointer["receipt"]] = receipt
            self._mobile_retained_bytes += size
        for call in calls:
            call.metadata[RECEIPT_KEY] = dict(pointer)
        # The complete original ModelOutput trace also retains this pointer for
        # final/no-tool output; it is not a new reasoning store.
        output.provider_metadata[RECEIPT_KEY] = dict(pointer)
        result.data = output.to_event_data()
        return result

    def _continuation(self, request, message):
        run_id, _ = _binding(request)
        pointers = [call.metadata.get(RECEIPT_KEY) for call in message.tool_calls]
        pointer = pointers[0] if pointers else None
        if pointers and (not _valid_pointer(pointer) or any(value != pointer for value in pointers)):
            _reject()
        key = _message_key(message)
        with self._mobile_lock:
            receipt = self._mobile_receipts.get(pointer.get("receipt")) if isinstance(pointer, dict) else None
            if receipt is None and not message.tool_calls:
                matches = [value for value in self._mobile_receipts.values()
                    if value.text_key == key and value.pointer["run_id"] == run_id
                    and value.pointer["model_id"] == request.route.model_id]
                if len(matches) == 1:
                    receipt = matches[0]
            if (receipt is not None and receipt.pointer["run_id"] == run_id
                    and receipt.pointer["channel_id"] == request.route.channel_id
                    and receipt.pointer["model_id"] == request.route.model_id
                    and receipt.pointer["route_sha256"] == _route_sha256(self.channel, request.route.model_id)
                    and (receipt.message_key == key or (not message.tool_calls and receipt.text_key == key))
                    and (pointer is None or pointer == receipt.pointer)):
                return receipt.reasoning
        host = self._mobile_host_runtime
        resolver = getattr(host, "_mobile_deepseek_resolver", None)
        if not callable(resolver):
            _reject()
        try:
            return resolver(request, message, pointer)
        except ProviderError:
            raise
        except Exception:
            _reject()

    def discard_run(self, run_id):
        with self._mobile_lock:
            for identifier, receipt in tuple(self._mobile_receipts.items()):
                if receipt.pointer["run_id"] == run_id:
                    self._mobile_retained_bytes -= len((receipt.reasoning or "").encode("utf-8"))
                    del self._mobile_receipts[identifier]

    def close(self):
        with self._mobile_lock:
            self._mobile_receipts.clear()
            self._mobile_retained_bytes = 0
        super().close()


def _decode_trace_row(row):
    if row["bounded_payload"] is None:
        _reject()
    data = bytes(row["bounded_payload"])
    if row["payload_codec"] == "json+zlib":
        decoder = zlib.decompressobj()
        data = decoder.decompress(data, MAX_TRACE_BYTES + 1)
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            _reject()
    elif row["payload_codec"] != "json":
        _reject()
    if (len(data) != row["payload_bytes"] or len(data) > MAX_TRACE_BYTES
            or hashlib.sha256(data).hexdigest() != row["payload_sha256"]):
        _reject()
    return json.loads(data)


def _read_exact_trace(database, *, run_id, invocation_id, category, name, component, allow_missing=False):
    # SQL guards precede fetching potentially corrupted/unbounded BLOBs. The
    # source codec's decode does not verify SHA256, so verify it here as well.
    rows = database.read_all("""SELECT event_id, payload_codec, payload_sha256, payload_bytes,
        CASE WHEN typeof(payload)='blob' AND length(payload)<=? AND payload_bytes BETWEEN 0 AND ?
             THEN payload ELSE NULL END AS bounded_payload
        FROM trace_records WHERE run_id=? AND invocation_id=? AND category=? AND name=?
            AND source_component=? LIMIT 2""",
        (MAX_TRACE_BYTES, MAX_TRACE_BYTES, run_id, invocation_id, category, name, component))
    if not rows and allow_missing:
        return None, None
    if len(rows) != 1:
        _reject()
    row = rows[0]
    return _decode_trace_row(row), row["event_id"]


def _read_handoff_event(database, *, target_run_id, target_event_id, thread):
    # This original fixed-shape event is below the source codec's 4096-byte
    # compression threshold. Never enumerate trace history to find a thought.
    rows = database.read_all("""WITH bounded AS (
        SELECT payload_codec, payload_sha256, payload_bytes,
            CASE WHEN payload_codec='json' AND typeof(payload)='blob' AND length(payload)<=4096
                AND payload_bytes BETWEEN 0 AND 4096 THEN payload ELSE NULL END AS bounded_payload
        FROM trace_records WHERE category='runtime_event'
            AND name='agent.same_path_safe_boundary_handoff' AND source_component='beichen.observer'
    ), valid AS (SELECT *, CASE WHEN json_valid(CAST(bounded_payload AS TEXT))
        THEN CAST(bounded_payload AS TEXT) ELSE NULL END AS document FROM bounded)
    SELECT * FROM valid WHERE json_extract(document,'$.target_run_id')=? AND json_extract(document,'$.target_event_id')=?
        AND json_extract(document,'$.logical_work_thread_id')=?
        AND json_extract(document,'$.logical_work_thread_generation')=? LIMIT 2""",
        (target_run_id, target_event_id, thread.thread_id, thread.generation))
    if not rows:
        return None
    if len(rows) != 1:
        _reject()
    proof = _decode_trace_row(rows[0])
    if (not isinstance(proof, dict) or proof.get("event") != "agent.same_path_safe_boundary_handoff"
            or proof.get("target_run_id") != target_run_id or proof.get("target_event_id") != target_event_id
            or proof.get("logical_work_thread_id") != thread.thread_id
            or proof.get("logical_work_thread_generation") != thread.generation
            or any(not isinstance(proof.get(key), str) or not proof[key] or len(proof[key]) > 256
                for key in ("source_run_id", "source_invocation_id"))):
        _reject()
    return proof


def _handoff_chain(app, formal_host, database, target, session):
    if not session.handoff_source_run_id:
        _reject()
    threads = app.runtime_state.logical_work_thread_repository
    target_id = target.state.run_id
    target_thread = threads.get_for_run(target_id)
    if target_thread is None:
        _reject()
    current, seen, chain = target, {target_id}, []
    while True:
        proof = _read_handoff_event(database, target_run_id=current.state.run_id,
            target_event_id=current.root_event.event_id, thread=target_thread.ref)
        if proof is None:
            if not chain:
                _reject()
            return chain
        if len(chain) >= MAX_HANDOFF_HOPS or proof["source_run_id"] in seen:
            _reject()
        if not chain and proof["source_run_id"] != session.handoff_source_run_id:
            _reject()
        source = formal_host.trusted_run(proof["source_run_id"], read_only=True)
        source_id = source.state.run_id
        source_thread = threads.get_for_run(source_id)
        if (source.scheduling_key != target.scheduling_key
                or source.root_event.session.session_id != target.root_event.session.session_id
                or source_thread is None or source_thread.ref != target_thread.ref):
            _reject()
        chain.append((source, proof["source_invocation_id"]))
        seen.add(source_id)
        current = source


def _read_original_output(database, source, invocation, *, allow_missing=False):
    raw, event_id = _read_exact_trace(database, run_id=source.state.run_id, invocation_id=invocation,
        category="model_output", name="model.output.adapted", component="beichen.agent_runner",
        allow_missing=allow_missing)
    if raw is None and allow_missing:
        # A boundary before model completion has no candidate thought. Its
        # original event still links inherited history to the preceding Run.
        return None
    if (not isinstance(raw, dict) or event_id != source.root_event.event_id
            or raw.get("invocation_id") != invocation):
        _reject()
    raw.pop("work_mode_id", None)
    from core.beichen_hub.contracts import ModelOutput
    from core.beichen_hub.agent.messages import model_output_to_assistant_message
    output = ModelOutput.model_validate(raw)
    return output, model_output_to_assistant_message(output)


def bind_mobile_deepseek_continuation(runtime, formal_host):
    """Bind the existing authenticated host; no new history or grants are made."""
    def resolve(request, message, pointer):
        run_id, _ = _binding(request)
        with formal_host.identity.authenticated_operation():
            target = formal_host.trusted_run(run_id, read_only=True)
            app = formal_host.app
            session = app.runtime_state.agent_sessions.get(run_id)
            comparable = message.model_dump(mode="json", exclude={"context_source_information_id"})
            if sum(item.model_dump(mode="json", exclude={"context_source_information_id"}) == comparable
                    for item in session.prior_history) != 1:
                _reject()
            database = app.xingshi_graph.trace_repository._database
            stripped = pointer is None and not message.tool_calls
            chain = _handoff_chain(app, formal_host, database, target, session)
            sources = {source.state.run_id: source for source, _ in chain}
            adapter = runtime.manager._adapters.get(request.route.channel_id)
            if not isinstance(adapter, MobileDeepSeekAdapter):
                _reject()

            def verify(source, candidate_pointer, decoded):
                source_id = source.state.run_id
                if (not _valid_pointer(candidate_pointer) or candidate_pointer["run_id"] != source_id
                        or (candidate_pointer["channel_id"], candidate_pointer["model_id"]) != (
                            request.route.channel_id, request.route.model_id)
                        or candidate_pointer["route_sha256"] != _route_sha256(adapter.channel, request.route.model_id)):
                    _reject()
                route, _ = _read_exact_trace(database, run_id=source_id,
                    invocation_id=candidate_pointer["invocation_id"], category="llm_request",
                    name="llm.request.submitting", component="beichen.llm_gateway")
                if not isinstance(route, dict) or route.get("trace_id") != source_id or route.get("route") != {
                        "channel_id": candidate_pointer["channel_id"], "model_id": candidate_pointer["model_id"]}:
                    _reject()
                output, original = decoded
                if (output.invocation_id != candidate_pointer["invocation_id"]
                        or output.provider_metadata.get(RECEIPT_KEY) != candidate_pointer
                        or _message_key(original, omit_calls=stripped) != _message_key(message)
                        or any(call.metadata.get(RECEIPT_KEY) != candidate_pointer for call in original.tool_calls)
                        or (output.reasoning is not None and (not isinstance(output.reasoning, str)
                            or len(output.reasoning.encode("utf-8")) > MAX_REASONING_BYTES))):
                    _reject()
                return output.reasoning

            if stripped:
                matches = []
                for source, invocation in chain:
                    decoded = _read_original_output(database, source, invocation, allow_missing=True)
                    if decoded is None:
                        continue
                    output, original = decoded
                    if original.tool_calls and _message_key(original, omit_calls=True) == _message_key(message):
                        matches.append(verify(source, output.provider_metadata.get(RECEIPT_KEY), decoded))
                # Equal text is not authority to choose one of several thoughts.
                if len(matches) != 1:
                    _reject()
                return matches[0]
            if not _valid_pointer(pointer):
                _reject()
            source = sources.get(pointer["run_id"])
            if source is None:
                _reject()
            return verify(source, pointer, _read_original_output(database, source, pointer["invocation_id"]))
    runtime._mobile_deepseek_resolver = resolve


def install_mobile_deepseek_adapters(runtime):
    for identifier, adapter in tuple(runtime.manager._adapters.items()):
        if type(adapter) is DeepSeekAdapter:
            runtime.manager._adapters[identifier] = MobileDeepSeekAdapter.adopt(adapter, runtime)


def discard_mobile_deepseek_run(runtime, run_id):
    if runtime is None or getattr(runtime, "manager", None) is None:
        return
    for adapter in runtime.manager._adapters.values():
        if isinstance(adapter, MobileDeepSeekAdapter):
            adapter.discard_run(run_id)
