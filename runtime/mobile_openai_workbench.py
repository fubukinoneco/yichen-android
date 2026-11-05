"""OpenAI wire adaptation on the original Android Workbench transport.

V2 owns its ordinary-message proposal protocol and decoder. This layer does not
introduce native tools, remote conversation state, or cached reasoning replay.
"""

from __future__ import annotations

from mobile_openai_wire import adapt_chat_parameters, is_official_openai_url
from workbench_inspiration_budget import InspirationBudgetProviderClient
from core.yichen_llm_workbench.providers import ProviderExecutionError


class OpenAIWorkbenchWireMixin:
    """Adapt only the final OpenAI generation body, including settings probes."""

    def _request_json(self, method, path, payload, *, wait_for_output=False,
                      maximum_response_bytes=None):
        openai_chat = (self.channel.adapter == "openai" and method == "POST"
                       and path in {"chat/completions", "responses"} and wait_for_output)
        if openai_chat:
            try:
                payload = adapt_chat_parameters(
                    payload, model=payload["model"], responses=path == "responses",
                    has_tools=bool(payload.get("tools")),
                    official_model_rules=is_official_openai_url(self.channel.base_url),
                )
            except ValueError as error:
                raise ProviderExecutionError("llm.request_invalid", str(error), retryable=False) from error
        data = super()._request_json(method, path, payload, wait_for_output=wait_for_output,
            maximum_response_bytes=maximum_response_bytes)
        if not openai_chat:
            return data
        if data.get("error") is not None:
            raise ProviderExecutionError("llm.provider_response_failed",
                "OpenAI response reported a provider error.", retryable=False)
        if path == "responses":
            if "status" not in data and is_official_openai_url(self.channel.base_url):
                raise ProviderExecutionError("llm.provider_response_invalid.status",
                    "OpenAI response does not contain a completion status.", retryable=False)
        else:
            choices = data.get("choices")
            choice = choices[0] if isinstance(choices, list) and choices else None
            if isinstance(choice, dict) and isinstance(choice.get("message"), dict):
                finish_reason = choice.get("finish_reason")
                if (finish_reason is not None and not isinstance(finish_reason, str)
                        or finish_reason is None and is_official_openai_url(self.channel.base_url)):
                    raise ProviderExecutionError("llm.provider_response_invalid.finish_reason",
                        "OpenAI response contains an invalid completion reason.", retryable=False)
                if finish_reason in ("length", "content_filter"):
                    raise ProviderExecutionError("llm.provider_response_incomplete",
                        "OpenAI response ended before completing the requested output.", retryable=False)
        return data


class MobileOpenAIWorkbenchProvider(OpenAIWorkbenchWireMixin, InspirationBudgetProviderClient):
    """Keep the existing queue, cancellation, receipts, and task output policy."""
