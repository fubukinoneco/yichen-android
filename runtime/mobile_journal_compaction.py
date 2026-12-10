"""Keep the latest authorized journal projection with its native tool turn."""
import json
import math
import re
from types import FunctionType

from core.beichen_hub.agent import messages as core
from core.beichen_hub.contracts import canonical_json_hash
from core.llm_core import ChatMessage, ContentPart
from mobile_image_token_budget import estimate_mobile_messages_tokens, message_image_adjustment
from mobile_journal_skill import IMAGE_MARKER, PAGE_ID_PATTERN, READ_PAGE_ID


_READ_PAGE = READ_PAGE_ID.replace(".", "_")


def journal_page_projections(messages, *, captioned=None):
    pages = []
    for message in messages:
        actual = [(part.media.metadata.get("page_id"), part.media.metadata.get("image_sha256"))
            for part in message.content
            if part.media is not None and part.media.metadata.get(IMAGE_MARKER) is True]
        if not actual and captioned and message.role == "user":
            bound = captioned.get(canonical_json_hash(message.model_dump(mode="json")))
            if bound is not None:
                actual.append(bound)
        pages.extend(actual)
    return tuple(pages)


def _latest_page_batch(groups, *, captioned=None):
    pages = [(index, group, identities) for index, group in enumerate(groups)
        if (identities := journal_page_projections(group, captioned=captioned))]
    if len(pages) != 1:
        return None
    index, page_message, identities = pages[0]
    if len(page_message) != 1 or page_message[0].role != "user" or len(identities) != 1:
        return None
    page_id, image_sha = identities[0]
    if (not isinstance(page_id, str) or re.fullmatch(PAGE_ID_PATTERN, page_id) is None
            or not isinstance(image_sha, str) or re.fullmatch(r"[0-9a-f]{64}", image_sha) is None):
        return None
    start = next((pos for pos in range(len(groups) - 1, -1, -1)
        if groups[pos][0].role == "assistant"), None)
    if start is None or start >= index:
        return None
    assistant, *replies = groups[start]
    calls = {call.call_id: call for call in assistant.tool_calls}
    if len(replies) != len(calls) or {reply.tool_call_id for reply in replies} != calls.keys():
        return None
    for reply in replies:
        call = calls[reply.tool_call_id]
        if call.name != _READ_PAGE or call.arguments.get("page_id") != page_id or len(reply.content) != 1:
            continue
        try:
            payload = json.loads(reply.content[0].text)
        except (TypeError, ValueError, RecursionError):
            continue
        output = payload.get("output") if isinstance(payload, dict) else None
        if (not isinstance(output, dict) or payload.get("status") != "succeeded"
                or output.get("state") != "queued_for_model"
                or output.get("page_id") != page_id or output.get("image_sha256") != image_sha
                or output.get("region") != call.arguments.get("region")):
            continue
        return start, call.call_id
    return None


def _journal_protocol_groups(messages):
    groups = core._protocol_groups(messages)
    match = _latest_page_batch(groups)
    if match is None:
        return groups
    start, _ = match
    # Keep the pending turn as the newest whole group, including any
    # companion image or continuation prompt the Runner appended to it.
    return [*groups[:start], [message for group in groups[start:] for message in group]]


def _bind_local(function, **replacements):
    if function.__closure__ is not None:
        raise RuntimeError("mobile.journal.compaction_contract_changed")
    namespace = dict(function.__globals__)
    for name, (original, replacement) in replacements.items():
        if name not in function.__code__.co_names or namespace.get(name) is not original:
            raise RuntimeError("mobile.journal.compaction_contract_changed")
        namespace[name] = replacement
    local = FunctionType(function.__code__, namespace, function.__name__, function.__defaults__)
    local.__kwdefaults__ = function.__kwdefaults__
    return local


_unweighted_compact = _bind_local(core.compact_transcript,
    _protocol_groups=(core._protocol_groups, _journal_protocol_groups))
_unweighted_budget = _bind_local(core.budget_request_context,
    compact_transcript=(core.compact_transcript, _unweighted_compact))
minimum_recent_journal_transcript_tokens = _bind_local(
    core.minimum_recent_transcript_tokens,
    _protocol_groups=(core._protocol_groups, _journal_protocol_groups),
    estimate_messages_tokens=(core.estimate_messages_tokens, estimate_mobile_messages_tokens))


def _compact_visual_groups(messages, adjustments, *, current_tokens, max_tokens, max_bytes, target_ratio):
    # Real JSON size and token-equivalent bytes set independent limits. The
    # Core compactor uses a single byte measure for both and cannot do this.
    groups = _journal_protocol_groups(messages)
    target_tokens = max(1, int(max_tokens * target_ratio))
    target_bytes = max(1, int(max_bytes * target_ratio))
    start = len(messages)
    retained_adjustment = 0
    retained_bytes = 2
    for group in reversed(groups):
        cut = start - len(group)
        has_retained = start < len(messages)
        candidate_bytes = core.transcript_size_bytes(group) + retained_bytes - 2 + int(has_retained)
        candidate_adjustment = retained_adjustment + sum(adjustments[cut:start])
        if has_retained and (candidate_bytes > target_bytes
                or math.ceil((candidate_bytes + candidate_adjustment) / 3) > target_tokens):
            break
        start = cut
        retained_bytes, retained_adjustment = candidate_bytes, candidate_adjustment
    if not start:
        return core.TranscriptCompaction(list(messages), current_tokens)

    summary = core._compaction_summary(messages[:start], start)
    size = retained_bytes + core.transcript_size_bytes([summary]) - 1
    tokens = math.ceil((size + retained_adjustment) / 3)
    if size > max_bytes or tokens > max_tokens:
        summary = ChatMessage(role="user", content=[ContentPart(type="text", text=(
            f"{core.TRANSCRIPT_COMPACTION_MARKER}\n"
            f"已省略 {start} 条较早消息；保留最近的完整对话。"
        ))])
        size = retained_bytes + core.transcript_size_bytes([summary]) - 1
        tokens = math.ceil((size + retained_adjustment) / 3)
    return core.TranscriptCompaction([summary, *messages[start:]], tokens, removed_messages=start)


def compact_journal_transcript(messages, *, max_tokens, max_bytes, target_ratio):
    adjustments = list(map(message_image_adjustment, messages))
    if not any(adjustments):
        return _unweighted_compact(messages, max_tokens=max_tokens, max_bytes=max_bytes, target_ratio=target_ratio)
    size = core.transcript_size_bytes(messages)
    tokens = math.ceil((size + sum(adjustments)) / 3)
    if size <= max_bytes and tokens <= max_tokens:
        return core.TranscriptCompaction(list(messages), tokens)
    return _compact_visual_groups(messages, adjustments, current_tokens=tokens,
        max_tokens=max_tokens, max_bytes=max_bytes, target_ratio=target_ratio)


def budget_journal_request_context(*, fixed_messages, transcript, tools, max_context_tokens,
        reserved_output_tokens, max_transcript_bytes, target_ratio):
    fixed_adjustment = sum(map(message_image_adjustment, fixed_messages))
    # Retaining a suffix reuses these weights inside this estimate; do not keep
    # source objects, image bytes, or a cache across candidate/provider requests.
    adjustments = list(map(message_image_adjustment, transcript))
    has_adjustment = any(adjustments)
    if not fixed_adjustment and not has_adjustment:
        return _unweighted_budget(fixed_messages=fixed_messages, transcript=transcript, tools=tools,
            max_context_tokens=max_context_tokens, reserved_output_tokens=reserved_output_tokens,
            max_transcript_bytes=max_transcript_bytes, target_ratio=target_ratio)

    fixed_bytes = core._request_size_bytes(fixed_messages, tools) + fixed_adjustment
    fixed_tokens = math.ceil(fixed_bytes / 3) + 256
    budget = max(1, max_context_tokens - reserved_output_tokens - fixed_tokens)
    size = core.transcript_size_bytes(transcript)

    def total(transcript_size, has_transcript):
        return math.ceil((fixed_bytes + transcript_size - 2 + int(bool(fixed_messages) and has_transcript)) / 3) + 256

    transcript_adjustment = sum(adjustments)
    tokens = math.ceil((size + transcript_adjustment) / 3) if transcript else 0
    estimated = total(size + transcript_adjustment, bool(transcript))
    if size <= max_transcript_bytes and estimated <= max_context_tokens:
        compacted = core.TranscriptCompaction(list(transcript), tokens)
        budget = max(budget, tokens)
    else:
        if has_adjustment:
            compacted = _compact_visual_groups(transcript, adjustments, current_tokens=tokens,
                max_tokens=budget, max_bytes=max_transcript_bytes, target_ratio=target_ratio)
        else:
            compacted = _unweighted_compact(transcript, max_tokens=budget,
                max_bytes=max_transcript_bytes, target_ratio=target_ratio)
        if compacted.removed_messages:
            estimated = total(core.transcript_size_bytes(compacted.messages)
                + sum(adjustments[compacted.removed_messages:]), bool(compacted.messages))
    return core.RequestContextBudget(compacted, max_context_tokens, fixed_tokens, budget, estimated)


def journal_page_request_is_paired(messages, *, expected, frozen, max_bytes, pending_deliveries, run_id, captioned=None):
    actual = journal_page_projections(messages, captioned=captioned)
    if actual != expected:
        return False
    if not actual:
        return True
    match = _latest_page_batch(core._protocol_groups(messages), captioned=captioned)
    if (match is None or core.transcript_size_bytes([*frozen.prior_messages, *frozen.continuation_messages]) > max_bytes):
        return False
    # Only the original Runner may acknowledge delivery; this guard decides
    # whether the pending projection and tool turn may be dispatched at all.
    return any(item.provider_call_id == match[1] and item.source_run_id == run_id
        for item in core.tool_result_delivery_sources(messages, pending_deliveries))
