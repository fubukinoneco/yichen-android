"""OpenAI-only wire adaptation on the Android-owned continuation adapter."""

from __future__ import annotations

from copy import deepcopy
import json

from core.llm_core.contracts import ChatOutput, ErrorInfo, Operation
from core.llm_core.remote_call.base import (
    ProviderError, ProviderEvent, ProviderResult, dynamic_http_timeout_seconds,
)
from core.llm_core.remote_call.providers.openai.adapter import OpenAIAdapter
from mobile_minimax import MobileCompatibleReasoningAdapter
from mobile_openai_wire import (
    RESPONSES_REPLAY_KEY, adapt_chat_parameters, is_official_openai_url,
    project_tool_schema, responses_replay_items, responses_replay_metadata,
)
from mobile_voice_messages import NativeVoiceChatWire


def _safe_response_details(data):
    status = data.get("status")
    known_statuses = {"completed", "failed", "incomplete", "cancelled", "queued", "in_progress"}
    result = {"status": status if isinstance(status, str) and status in known_statuses
        else "missing" if status is None else "unrecognized"}
    error = data.get("error")
    if error:
        code = error.get("code") if isinstance(error, dict) else None
        known_codes = {"server_error", "rate_limit_exceeded", "invalid_prompt", "invalid_request_error",
            "content_filter", "authentication_error", "permission_denied", "not_found", "insufficient_quota"}
        result["provider_error_code"] = code if isinstance(code, str) and code in known_codes else "unrecognized"
    details = data.get("incomplete_details")
    if details:
        reason = details.get("reason") if isinstance(details, dict) else None
        result["incomplete_reason"] = reason if isinstance(reason, str) and reason in {
            "max_output_tokens", "content_filter"} else "unrecognized"
    return result


class MobileOpenAIAdapter(NativeVoiceChatWire, MobileCompatibleReasoningAdapter):
    """Keep the original transport, routes, budgets and compatible Chat receipts."""

    def _tool_projection(self, tool, request):
        return project_tool_schema(tool.parameters, tool.strict, fine_tuned=(
            is_official_openai_url(self.channel.base_url)
            and self._model(request).provider_model.startswith("ft:")
        ))

    def _project_payload_tools(self, payload, request, *, responses):
        tools = {tool.name: tool for tool in request.tools}
        for wire in payload.get("tools", []):
            function = wire if responses else wire.get("function", {})
            tool = tools.get(function.get("name"))
            if tool is None or not (responses or tool.strict is True):
                continue
            projection = self._tool_projection(tool, request)
            function.update(parameters=projection.parameters, strict=projection.strict)

    def _adapt_parameters(self, payload, request, *, responses):
        try:
            return adapt_chat_parameters(payload, model=self._model(request).provider_model,
                responses=responses, has_tools=bool(request.tools),
                official_model_rules=is_official_openai_url(self.channel.base_url))
        except ValueError as error:
            raise self._unsupported(str(error)) from error

    def _chat_completions_payload(self, request, *, stream):
        payload = super()._chat_completions_payload(request, stream=stream)
        self._project_payload_tools(payload, request, responses=False)
        return self._adapt_parameters(payload, request, responses=False)

    def _responses_payload(self, request):
        payload = super()._responses_payload(request)
        if is_official_openai_url(self.channel.base_url):
            payload.setdefault("store", False)
        payload["input"] = self._response_input(request.input.messages or [], request=request)
        self._project_payload_tools(payload, request, responses=True)
        return self._adapt_parameters(payload, request, responses=True)

    def _restore_tool_arguments(self, output, request, *, responses):
        tools = {tool.name: tool for tool in request.tools}
        for item in output.items:
            if item.kind != "tool_call":
                continue
            tool = tools.get(item.tool_call.name)
            if tool is not None and (responses or tool.strict is True):
                item.tool_call.arguments = self._tool_projection(tool, request).restore_arguments(item.tool_call.arguments)

    def _chat_completions(self, request):
        result = super()._chat_completions(request)
        output = ChatOutput.model_validate({key: result.data[key] for key in (
            "items", "finish_reason", "provider_response_id", "status", "provider_metadata") if key in result.data})
        self._restore_tool_arguments(output, request, responses=False)
        result.data = output.to_event_data()
        return result

    def _chat(self, request):
        if self.api_variant == "openai_chat_completions":
            return self._chat_completions(request)
        data = self.transport.request_json("POST", "/responses",
            json_body=self._responses_payload(request), timeout_seconds=dynamic_http_timeout_seconds(
                request, self.runtime.retry.timeout_seconds,
                hard_ceiling=self.runtime.retry.timeout_is_hard_ceiling,
                fixed_budget=self.runtime.retry.timeout_is_fixed_budget))
        if not isinstance(data, dict):
            raise self._bad_response("OpenAI returned a non-JSON response")
        self._validate_responses_status(data)
        output = self._chat_output(data)
        self._restore_tool_arguments(output, request, responses=True)
        binding = {"text": "".join(item.text for item in output.items if item.kind == "text"),
            "calls": [{"call_id": item.tool_call.call_id, "name": item.tool_call.name,
                "arguments": item.tool_call.arguments} for item in output.items if item.kind == "tool_call"]}
        for item in output.items:
            if item.kind == "tool_call":
                call = item.tool_call
                call.metadata[RESPONSES_REPLAY_KEY] = responses_replay_metadata(
                    data.get("output", []), base_url=self.channel.base_url,
                    model=self._model(request).provider_model, call_id=call.call_id,
                    name=call.name, arguments=call.arguments, message=binding)
        return ProviderResult(data=output.to_event_data(), usage=self._responses_usage(data.get("usage")))

    def _validate_responses_status(self, data):
        status = data.get("status")
        if status == "completed" or status is None and not is_official_openai_url(self.channel.base_url):
            return
        details = _safe_response_details(data)
        raise ProviderError(ErrorInfo(code="REMOTE-006", module="REMOTE",
            message=f"OpenAI Responses did not complete successfully: {details['status']}", details=details))

    def _response_input(self, messages, *, request=None):
        if request is None:
            return super()._response_input(messages)
        result = []
        for message in messages:
            replay, seen = [], set()
            calls = {(call.call_id, call.name) for call in message.tool_calls}
            if message.role == "assistant":
                binding = {"text": "".join(part.text or "" for part in message.content if part.type == "text"),
                    "calls": [{"call_id": call.call_id, "name": call.name, "arguments": call.arguments}
                        for call in message.tool_calls]}
                for call in message.tool_calls:
                    for item in responses_replay_items(call.metadata.get(RESPONSES_REPLAY_KEY),
                            base_url=self.channel.base_url, model=self._model(request).provider_model,
                            call_id=call.call_id, name=call.name, arguments=call.arguments, message=binding):
                        if item.get("type") == "function_call" and (item.get("call_id"), item.get("name")) not in calls:
                            continue
                        identity = json.dumps(item, sort_keys=True, ensure_ascii=False)
                        if identity not in seen:
                            replay.append(item)
                            seen.add(identity)
            generic = super()._response_input([message])
            if not replay:
                # Endpoint/model changes must not reuse a provider-local item ID.
                for item, call in zip((item for item in generic if item.get("type") == "function_call"), message.tool_calls):
                    if RESPONSES_REPLAY_KEY in call.metadata:
                        item.pop("id", None)
                result.extend(generic)
                continue
            result.extend(deepcopy(replay))
            replay_calls = {item.get("call_id") for item in replay if item.get("type") == "function_call"}
            for item in generic:
                if item.get("type") == "function_call" and item.get("call_id") not in replay_calls:
                    item.pop("id", None)
                    result.append(item)
        return result

    def stream(self, request):
        if self.api_variant == "openai_chat_completions" or request.operation != Operation.CHAT or request.tools:
            yield from super().stream(request)
            return
        self._require_key()
        payload = self._responses_payload(request)
        payload["stream"] = True
        completed = None
        usage = None
        for event in self.transport.stream_sse("POST", "/responses", json_body=payload,
                timeout_seconds=dynamic_http_timeout_seconds(request, self.runtime.retry.timeout_seconds,
                    hard_ceiling=self.runtime.retry.timeout_is_hard_ceiling,
                    fixed_budget=self.runtime.retry.timeout_is_fixed_budget)):
            kind = event.get("type", "")
            if kind in {"response.output_text.delta", "response.refusal.delta"}:
                yield ProviderEvent(kind="delta", data={"text": event.get("delta", "")})
            elif kind in {"response.reasoning_text.delta", "response.reasoning_summary_text.delta"}:
                yield ProviderEvent(kind="delta", data={"reasoning": event.get("delta", "")})
            elif kind == "response.completed":
                response = event.get("response") or {}
                self._validate_responses_status(response)
                usage = self._responses_usage(response.get("usage"))
                completed = {"provider_response_id": response.get("id"), "status": response.get("status")}
            elif kind in {"response.failed", "response.incomplete", "error"}:
                response = event.get("response") or {}
                if kind != "error":
                    self._validate_responses_status({**response, "status": kind.removeprefix("response.")})
                raise ProviderError(ErrorInfo(code="REMOTE-004", module="REMOTE",
                    message="OpenAI streaming response failed", retryable=True,
                    details=_safe_response_details({"error": event.get("error") or response.get("error")})))
        if completed is None:
            raise self._bad_response("OpenAI stream ended without response.completed")
        yield ProviderEvent(kind="completed", data=completed, usage=usage)


def install_mobile_openai_adapters(runtime):
    for identifier, adapter in tuple(runtime.manager._adapters.items()):
        if (type(adapter) in {OpenAIAdapter, MobileCompatibleReasoningAdapter}
                and adapter.api_variant in {"openai_chat_completions", "responses"}):
            runtime.manager._adapters[identifier] = MobileOpenAIAdapter.adopt(adapter, runtime)
