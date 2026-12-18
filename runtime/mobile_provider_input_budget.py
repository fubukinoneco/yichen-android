"""Read-only estimates of the provider input after continuation restoration.

Use the actual installed payload builders, without dispatching a request or
changing model parameters. Report actual bytes apart from local token estimates.
"""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass
import json
import math

from core.llm_core.contracts import Operation
from mobile_continuation_projection import project_continuation
from mobile_deepseek import MobileDeepSeekAdapter, RECEIPT_KEY as DEEPSEEK_RECEIPT
from mobile_image_token_budget import estimate_mobile_request_tokens, provider_image_adjustment
from mobile_journal_compaction import budget_journal_request_context
from mobile_minimax import MobileCompatibleReasoningAdapter, RECEIPT_KEY as COMPATIBLE_RECEIPT
from mobile_openai_adapter import MobileOpenAIAdapter
from mobile_ollama import MobileOllamaAdapter
from mobile_voice_messages import NativeVoiceChatWire, project_voice_preview, provider_voice_adjustment, voice_wire_adapter


@dataclass(frozen=True, slots=True)
class ProviderInputEstimate:
    tokens: int
    input_bytes: int


def preview_provider_input(gateway, request, *, context=None, invocation_id=None):
    """Return exact messages/tools for the Android continuation adapters.

    Neither builder performs HTTP, creates receipts, consumes history, nor changes
    the request. Voice bytes are represented by a length-equivalent placeholder.
    Authenticated continuation reads still run on each call; their
    ordinary transient database diagnostics are not persistence or history writes.
    Provenance errors intentionally fail closed before reservation.
    """
    payload, _ = _preview_provider_input(gateway, request, context=context, invocation_id=invocation_id)
    return payload


def _preview_provider_input(gateway, request, *, context, invocation_id):
    if request.operation != Operation.CHAT or request.stream:
        return None, None
    core = getattr(gateway, "_core", None)
    manager = getattr(core, "manager", None)
    adapter = getattr(manager, "_adapters", {}).get(request.route.channel_id)
    request, has_voice = project_voice_preview(core, manager, request)
    if has_voice:
        adapter = copy(voice_wire_adapter(adapter))
        adapter._mobile_voice_preview = True
    if type(adapter) is MobileDeepSeekAdapter:
        payload = adapter._chat_payload(request, stream=False)
        api_variant = None
    elif (type(adapter) in {MobileCompatibleReasoningAdapter, MobileOpenAIAdapter}
            or has_voice and isinstance(adapter, NativeVoiceChatWire)) and adapter.api_variant == "openai_chat_completions":
        if context is not None and isinstance(adapter, MobileCompatibleReasoningAdapter):
            # Bind only this synchronous preview; never mark the shared adapter
            # or add preview authority to the model request/wire payload.
            adapter = copy(adapter)
            adapter._mobile_reasoning_preview = (request, context, invocation_id)
        payload = adapter._chat_completions_payload(request, stream=False)
        api_variant = "openai_chat_completions"
    elif (type(adapter) is MobileOpenAIAdapter or has_voice and isinstance(adapter, NativeVoiceChatWire)) and adapter.api_variant == "responses":
        payload = adapter._responses_payload(request)
        return {"messages": payload["input"], "tools": payload.get("tools", [])}, "responses"
    elif type(adapter) is MobileOllamaAdapter:
        payload = adapter._chat_payload(request, stream=False)
        api_variant = "ollama"
    else:
        return None, None
    return {"messages": payload["messages"], "tools": payload.get("tools", [])}, api_variant


def estimate_provider_input(gateway, request, *, context=None, invocation_id=None):
    payload, api_variant = _preview_provider_input(gateway, request, context=context, invocation_id=invocation_id)
    if payload is None:
        return None
    size = len(json.dumps(payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8"))
    adjustment = provider_image_adjustment(payload["messages"], api_variant) + provider_voice_adjustment(payload["messages"])
    tokens = math.ceil((size + adjustment) / 3) + 256
    return ProviderInputEstimate(tokens=tokens, input_bytes=size)


@dataclass(frozen=True, slots=True)
class ProviderInputBudget:
    frozen: object
    request: object
    assembly_tokens: int
    provider_input: ProviderInputEstimate | None
    original_provider_tokens: int | None
    compacted: bool = False

    @property
    def tokens(self):
        return max(self.assembly_tokens, self.provider_input.tokens if self.provider_input else 0)


def _ordinary_chat_adapter(gateway, frozen, context):
    if (context is None or not frozen.continuation_messages or frozen.model_binding is None
            or frozen.formal_input_only or frozen.formal_task_continuation or frozen.auxiliary_attention
            or any("runtime:authorized_self_repair" in module.sources for module in frozen.modules)):
        return None
    from mobile_tool_contract_feedback import is_ordinary_prompt_input
    if not is_ordinary_prompt_input(context.root_event, context.trigger_event,
            auxiliary_attention=context.is_auxiliary_attention()):
        return None
    manager = getattr(getattr(gateway, "_core", None), "manager", None)
    adapter = getattr(manager, "_adapters", {}).get(frozen.model_binding.channel_id)
    if type(adapter) is MobileDeepSeekAdapter or (
            type(adapter) in {MobileCompatibleReasoningAdapter, MobileOpenAIAdapter}
            and adapter.api_variant == "openai_chat_completions"):
        return adapter
    return None


def budget_provider_input(gateway, manager, frozen, build_request, config, *, formal_owner=None, context=None):
    """Preview at most three whole-message views, without saving any snapshot.

    Restored reasoning can overflow even when the ordinary DTO estimate fits.
    Reuse the original whole-protocol compactor rather than shortening a thought.
    Formal ownership remains authoritative for every proposed discarded group.
    """
    adapter = _ordinary_chat_adapter(gateway, frozen, context) if formal_owner is None else None
    receipt = {MobileDeepSeekAdapter: DEEPSEEK_RECEIPT, MobileCompatibleReasoningAdapter: COMPATIBLE_RECEIPT}.get(type(adapter))

    def preview(projected):
        if adapter is not None:
            projected = project_continuation(manager, projected, receipt_key=receipt)
        assembly = manager.assemble_frozen(projected, persist_snapshot=False)
        request = build_request(assembly)
        provider = (estimate_provider_input(gateway, request) if context is None else
                    estimate_provider_input(gateway, request, context=context, invocation_id=assembly.snapshot.invocation_id))
        return ProviderInputBudget(projected, request,
            estimate_mobile_request_tokens(assembly.messages, assembly.snapshot.capability_catalog.tools),
            provider, provider.tokens if provider else None)

    initial = preview(frozen)
    best = initial
    if initial.provider_input is None or initial.tokens <= config.max_context_tokens:
        return best
    transcript = [*frozen.prior_messages, *frozen.continuation_messages]
    overhead = max(0, initial.provider_input.tokens - initial.assembly_tokens)
    pressure_limits = (max(1, config.max_context_tokens - overhead), 1)
    previous = frozen
    # One pressure candidate and one minimal suffix bound the extra provider
    # reads. The original compactor always retains the newest complete group.
    for limit in pressure_limits:
        budget = budget_journal_request_context(fixed_messages=frozen.fixed_messages,
            transcript=transcript, tools=frozen.capability_catalog.tools,
            max_context_tokens=limit, reserved_output_tokens=config.reserved_output_tokens,
            max_transcript_bytes=config.max_transcript_bytes,
            target_ratio=config.compaction_target_ratio)
        if not budget.compaction.removed_messages:
            continue
        if formal_owner is None:
            marker, *suffix = budget.compaction.messages
            retained_prior = max(0, len(frozen.prior_messages) - budget.compaction.removed_messages)
            # The current fixed user message separates prior and continuation
            # history. Retained prior groups must stay before that message.
            prior = [marker, *suffix[:retained_prior]] if retained_prior else []
            continuation = suffix[retained_prior:] if retained_prior else [marker, *suffix]
            projected = manager.bind_compacted_history(frozen, prior, continuation)
        else:
            projected = formal_owner.bind_budgeted_history(context, frozen, budget, manager)
        if projected is frozen:
            continue
        retained = [*projected.prior_messages, *projected.continuation_messages]
        projected = manager.trim_context_to_fit(projected,
            lambda messages: estimate_mobile_request_tokens([*messages, *retained],
                projected.capability_catalog.tools) <= config.max_context_tokens)
        if (projected.fixed_messages == previous.fixed_messages
                and projected.prior_messages == previous.prior_messages
                and projected.continuation_messages == previous.continuation_messages):
            continue
        previous = projected
        candidate = preview(projected)
        if candidate.tokens < best.tokens:
            best = ProviderInputBudget(candidate.frozen, candidate.request, candidate.assembly_tokens,
                candidate.provider_input, initial.provider_input.tokens, compacted=True)
        if best.tokens <= config.max_context_tokens:
            break
    return best
