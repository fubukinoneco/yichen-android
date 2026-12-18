"""Keep stable memory prefixes and reuse intact sources in ordinary Android chat."""
from __future__ import annotations

from collections import Counter
import json


_CREATE = "android_documents_create_text"
_READ = {"android_documents_read_text", "android_documents_read_document",
         "android_documents_read_text_for_update"}
_MIN_CHARACTERS = 2048
MEMORY_ORDER_SOURCE = "runtime:android.memory_display_order.v1"


def stable_memory_content(context, content):
    """Reorder only the stock displayed blocks, never retrieval or eviction order."""
    from core.beichen_hub.prompting.modules.memory_context import (
        FORMAL_MEMORY_GUIDE, NOTEBOOK_GUIDE, _retrieved_data_record, render_memory_context,
    )

    clocks = [item for item in context.selected if item.fragment.category == "current_time"]
    if len(clocks) != 1 or clocks[0].truncated or clocks[0].fragment.provider_id != "xingshi.notebook.v3":
        return content
    clock = "\n\n当前时间：\n" + _retrieved_data_record(clocks[0])
    if clock + "\n\n" + FORMAL_MEMORY_GUIDE not in content or content != render_memory_context(context):
        return content

    # The host retrieves recent-first. Appending a new turn should leave the
    # previous complete records together ahead of the rapidly changing clock.
    selected = list(context.selected)
    indices = [i for i, item in enumerate(selected) if item.fragment.category == "formal_memory"]
    offsets = []
    for index in indices:
        item = selected[index]
        fragment = item.fragment
        selection = fragment.metadata.get("selection") or {}
        if (item.truncated or fragment.provider_id != "xingshi.host_formal_memory"
                or fragment.provenance != "memory:sqlite_formal" or not isinstance(selection, dict)
                or selection.get("selected_whole_segment") is not True
                or type(selection.get("source_offset")) is not int):
            return content
        offsets.append(selection["source_offset"])
    if offsets != sorted(set(offsets)):
        return content
    if len(indices) > 1:
        for i, j in zip(indices, reversed(indices)):
            selected[i] = context.selected[j]
        content = render_memory_context(context.model_copy(update={"selected": selected}))
    # A ledger update used to invalidate the entire dialogue prefix. The stock
    # renderer puts each untrusted record on a single JSON line (embedded newlines
    # are escaped). Move only whole host-delimited blocks, including ledger notices.
    before, _, rest = content.partition(clock)
    head, guide, live_notes = before.partition("\n\n" + NOTEBOOK_GUIDE)
    if not guide or not rest.startswith("\n\n" + FORMAL_MEMORY_GUIDE):
        return content.replace(clock, "", 1) + clock
    return head + guide + rest + live_notes + clock


def _success(message):
    if len(message.content) != 1:
        return None
    try:
        result = json.loads(message.content[0].text)
    except (TypeError, ValueError, RecursionError):
        return None
    if (not isinstance(result, dict) or result.get("status") != "succeeded"
            or any(key in result for key in ("error", "error_code", "confirmation"))
            or not isinstance(result.get("output"), dict) or result["output"].get("truncated")):
        return None
    return result


def _document_reference(call, result, created, reads):
    output = result["output"]
    path, requested = output.get("path"), call.arguments.get("path")
    if not isinstance(path, str) or not path.startswith(("workfolder:", "uploads/")):
        return None
    if call.name == _CREATE:
        text = call.arguments.get("text")
        if (path.startswith("workfolder:") and "/" in path and requested in (path, path.split("/", 1)[1])
                and output.get("created", True) is True and isinstance(text, str)
                and len(text) >= _MIN_CHARACTERS and output.get("size_bytes") == len(text.encode("utf-8"))):
            created[path] = (call.call_id, text)
        return None

    text = output.get("text")
    if (requested != path or not isinstance(text, str) or len(text) < _MIN_CHARACTERS
            or "text_same_as" in output or type(output.get("offset")) is not int
            or output["offset"] != (call.arguments.get("offset") or 0)
            or "page" in output and type(output["page"]) is not int
            or "next_offset" not in output or output.get("warning") or output.get("recovery_paths")):
        return None
    if call.name == "android_documents_read_text_for_update" and (
            output.get("state") != "ready" or output.get("read_source") != "current"
            or not output.get("revision")):
        return None

    # A create argument describes a whole UTF-8 body, not an extracted page.
    # Never normalize whitespace, Unicode, encodings or line endings.
    original = created.get(path)
    if (original and output.get("offset") == 0 and output["next_offset"] is None
            and output.get("offset_unit") == "bytes" and output.get("format") == "utf-8"
            and output.get("size_bytes") == len(text.encode("utf-8")) and text == original[1]):
        source, field = original[0], "arguments.text"
    else:
        # Repeated reads must also agree on source version and page boundaries.
        key = (call.name, path, output.get("page"), output["offset"])
        previous = reads.get(key)
        if not previous or previous[1] != output:
            reads[key] = (call.call_id, output)
            return None
        source, field = previous[0], "output.text"
    del output["text"]
    output["text_same_as"] = {"tool_call_id": source, "field": field, "characters": len(text),
        "note": "本次读回文字与所指正文逐字相同，直接沿用。"}
    return json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _activity_sources(frozen):
    sources = {}
    for item in frozen.context.selected:
        fragment = item.fragment
        metadata = fragment.metadata
        key = metadata.get("android_live_tool_key")
        source = metadata.get("source_information_id")
        if (key and not item.truncated and fragment.category == "formal_memory"
                and fragment.provider_id == "xingshi.host_formal_memory" and fragment.provenance == "memory:sqlite_formal"
                and metadata.get("eligible_for_live_source_dedup") is True and metadata.get("whole_segment") is True
                and isinstance(source, str) and source.startswith("model-thought:")):
            sources[key] = source if key not in sources else None
    return sources


def _live_source(frozen, calls, sources, receipt_key):
    from mobile_memory_presentation import live_tool_key

    pointer = calls[0].metadata.get(receipt_key)
    if (not isinstance(pointer, dict) or pointer.get("run_id") != frozen.run_id
            or not pointer.get("invocation_id") or not pointer.get("receipt")
            or any(call.metadata.get(receipt_key) != pointer for call in calls)):
        return None
    key = live_tool_key(frozen.run_id, pointer["invocation_id"],
        [(call.call_id, call.name, call.arguments) for call in calls])
    return sources.get(key)


def project_continuation(manager, frozen, *, receipt_key=None):
    """Use only complete, unambiguous tool groups from the retained continuation.

    The original session, executor returns, assistant arguments and continuation
    receipts stay intact. A fresh candidate after compaction starts from scratch.
    """
    messages = list(frozen.continuation_messages)
    history = [*frozen.prior_messages, *messages]
    calls_seen = Counter(call.call_id for msg in history for call in msg.tool_calls)
    results_seen = Counter(msg.tool_call_id for msg in history if msg.role == "tool")
    sources = _activity_sources(frozen) if receipt_key else {}
    created, reads = {}, {}
    changed = False
    for index, assistant in enumerate(messages):
        calls = assistant.tool_calls
        if not calls or (not sources and not any(c.name == _CREATE or c.name in _READ for c in calls)):
            continue
        group = messages[index + 1:index + 1 + len(calls)]
        if len(group) != len(calls) or any(
                msg.role != "tool" or msg.tool_call_id != call.call_id
                or calls_seen[call.call_id] != 1 or results_seen[call.call_id] != 1
                for call, msg in zip(calls, group)):
            continue
        results = [_success(msg) for msg in group]
        if not all(results):
            continue
        if sources and not assistant.content and assistant.context_source_information_id is None:
            source = _live_source(frozen, calls, sources, receipt_key)
            if source:
                # Reuse the manager's own live-source filter. The selected
                # record remains available if its live group leaves the view.
                messages[index] = assistant.model_copy(update={"context_source_information_id": source})
                changed = True
        for position, (call, result) in enumerate(zip(calls, results), index + 1):
            if call.name != _CREATE and call.name not in _READ:
                continue
            text = _document_reference(call, result, created, reads)
            if text is not None:
                message = messages[position]
                part = message.content[0].model_copy(update={"text": text})
                messages[position] = message.model_copy(update={"content": [part]})
                changed = True
    return manager.bind_compacted_history(frozen, frozen.prior_messages, messages) if changed else frozen
