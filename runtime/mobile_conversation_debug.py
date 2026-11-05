"""Bounded, optional display of original main-runner provider reasoning.

This ports the PC conversation_debug projector, not model policy or a trace store.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from core.beichen_hub.contracts import (
    AssistantMessageItem, EventType, ModelNextAction, ModelOutput, OutputVisibility,
)
from core.beichen_hub.sidecar_application import _conversation_diagnostics_scope_matches
from mobile_persona_commands import _binding


COT_ITEM_MAX_BYTES = 16 * 1024
COT_MESSAGE_MAX_BYTES = 64 * 1024
COT_PAGE_MAX_BYTES = 256 * 1024
COT_TRACE_LIMIT = 200
COT_TOOL_CALL_LIMIT = 64
COT_RUN_LIMIT = 64
_IDENTIFIER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,159}\Z")


@dataclass(frozen=True, slots=True)
class ConversationReasoningCandidate:
    progress: dict
    public_text: tuple[str, ...]


def project_reasoning_records(records, *, run_id, root_event_id, after=None, before=None):
    """Use only the main runner's adapted output and actual executor tool joins."""
    tool_ids = {}
    for record in records:
        payload = record.payload if isinstance(record.payload, dict) else {}
        if (record.run_id == run_id and record.event_id == root_event_id
                and record.category.value in {"tool_call", "tool_result"}
                and record.source_component == "beichen.capability_executor"
                and isinstance(payload.get("llm_name"), str) and payload["llm_name"]
                and isinstance(record.tool_call_id, str) and _IDENTIFIER.fullmatch(record.tool_call_id)):
            tool_ids.setdefault(str(record.invocation_id), set()).add(record.tool_call_id)
    candidates, seen = [], set()
    for record in reversed(records):
        if (record.run_id != run_id or record.event_id != root_event_id
                or record.category.value != "model_output" or record.name != "model.output.adapted"
                or record.source_component != "beichen.agent_runner"
                or (after is not None and record.occurred_at < after)
                or (before is not None and record.occurred_at >= before)
                or not isinstance(record.payload, dict)):
            continue
        try:
            output = ModelOutput.model_validate({key: value for key, value in record.payload.items()
                                                if key != "work_mode_id"})
        except ValueError:
            continue
        invocation_id = output.invocation_id
        if (invocation_id != record.invocation_id or not _IDENTIFIER.fullmatch(invocation_id)
                or invocation_id in seen or not isinstance(output.reasoning, str) or not output.reasoning.strip()):
            continue
        public_text = tuple(item.content for item in output.items
            if isinstance(item, AssistantMessageItem) and item.visibility == OutputVisibility.PUBLIC)
        if output.next_action == ModelNextAction.EXECUTE_TOOLS:
            joined = tool_ids.get(invocation_id, set())
            calls = [item.tool_call_id for item in output.items
                     if item.kind == "tool_call" and item.tool_call_id in joined]
            if not calls:
                continue
            scope = "tool_round"
        elif public_text:
            scope, calls = "reply", []
        else:
            continue
        try:
            encoded = output.reasoning.encode("utf-8")
        except UnicodeEncodeError:
            continue
        observed_at = int(record.occurred_at.timestamp() * 1000)
        if observed_at <= 0:
            continue
        reasoning = {"text": encoded[:COT_ITEM_MAX_BYTES].decode("utf-8", errors="ignore"),
            "invocation_id": invocation_id, "scope": scope, "tool_call_ids": calls[:COT_TOOL_CALL_LIMIT],
            "observed_at_unix_ms": observed_at,
            "truncated": len(encoded) > COT_ITEM_MAX_BYTES or len(calls) > COT_TOOL_CALL_LIMIT}
        candidates.append(ConversationReasoningCandidate(progress={
            "item_id": "reasoning:" + invocation_id, "kind": "thinking", "state": "completed",
            "label": "\u5de5\u5177\u8f6e\u601d\u8003" if calls else "\u6a21\u578b\u601d\u8003",
            "detail": None, "reasoning": reasoning}, public_text=public_text))
        seen.add(invocation_id)
    return candidates


def debug_state(application):
    settings = application.module01_runtime_settings()
    debug = getattr(settings, "conversation_debug", None)
    return {"revision": settings.revision, "cot_enabled": getattr(debug, "cot_enabled", None) is True}


def validate_debug_request(payload):
    if (not isinstance(payload, dict) or set(payload) != {"session_id", "run_ids"}
            or not isinstance(payload["session_id"], str)
            or not 1 <= len(payload["session_id"]) <= 128
            or not isinstance(payload["run_ids"], list) or len(payload["run_ids"]) > COT_RUN_LIMIT
            or any(not isinstance(item, str) or not _IDENTIFIER.fullmatch(item) for item in payload["run_ids"])
            or len(set(payload["run_ids"])) != len(payload["run_ids"])):
        raise ValueError("mobile.conversation_debug.request_invalid")


def read_conversation_debug(owner, payload):
    validate_debug_request(payload)
    state = debug_state(owner.app)
    result = {**state, "session_id": payload["session_id"], "run_ids": [], "items": [], "cot_truncated": False}
    host, repository, content = _binding(owner)
    with host.identity.authenticated_operation(repository._scope):
        content._mobile_barrier._validate()
        if not state["cot_enabled"]:
            return result
        native = owner.app.native_connector
        trusted = host.governance.trusted_host_scope(payload["session_id"])
        remaining = COT_PAGE_MAX_BYTES
        for run_id in payload["run_ids"]:
            try:
                record = owner.app.runtime.get_run_record(run_id)
                if str(record.state.run_id) != run_id or record.root_event.session.session_id != payload["session_id"]:
                    result["cot_truncated"] = True
                    continue
                sources = [record.root_event, *record.interaction_events]
                root = record.root_event
                if root.event_type != EventType.MESSAGE or not _scope_matches(root, native, trusted):
                    result["cot_truncated"] = True
                    continue
                records = owner.app.xingshi_graph.trace_repository.latest_for_run(run_id, limit=COT_TRACE_LIMIT + 1)
                result["cot_truncated"] |= len(records) > COT_TRACE_LIMIT
                records = records[:COT_TRACE_LIMIT]
                result["run_ids"].append(run_id)
                for source in sources:
                    if (source.event_type not in {EventType.MESSAGE, EventType.INTERACTION_RESPONSE}
                            or source.session.session_id != payload["session_id"]
                            or not _scope_matches(source, native, trusted)):
                        continue
                    later = [event.received_at for event in record.interaction_events
                             if event.received_at > source.received_at]
                    candidates = project_reasoning_records(records, run_id=run_id,
                        root_event_id=str(root.event_id), after=source.received_at,
                        before=min(later) if later else None)
                    message_remaining = min(remaining, COT_MESSAGE_MAX_BYTES)
                    for candidate in candidates:
                        item = {"run_id": run_id, "inbound_event_id": str(source.event_id),
                            "public_text": list(candidate.public_text), "reasoning": candidate.progress["reasoning"]}
                        size = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                        if size > message_remaining:
                            result["cot_truncated"] = True
                            continue
                        result["items"].append(item)
                        remaining -= size
                        message_remaining -= size
                        result["cot_truncated"] |= item["reasoning"]["truncated"]
            except Exception:
                # Debug projection is optional; never alter a normal reply, ACK or tool cursor.
                result["cot_truncated"] = True
        content._mobile_barrier._validate()
    return result


def _scope_matches(source, native, trusted):
    return _conversation_diagnostics_scope_matches(source,
        current_owner_person_id=trusted["owner_id"], current_workspace_id=trusted["workspace_id"],
        source_adapter=native.runtime_adapter, source_instance_id=native.runtime_instance_id,
        connector_id=native.connector_id)
