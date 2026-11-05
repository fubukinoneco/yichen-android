"""Bounded, read-only projection of original harness tool evidence for Android."""
from __future__ import annotations

from typing import Any
import re

from core.beichen_hub.contracts import ToolExecutionStatus
from mobile_personal_tools_schema import WRITE_IDS


class MobileActivityReader:
    PAGE_SIZE = 32

    def __init__(self, trace_repository: Any) -> None:
        # These pinned original interfaces decode and integrity-check the same trace
        # used by the desktop sidecar. No separate execution or reasoning source.
        self.repository = trace_repository

    def page(self, run_id: str, session_id: str, after: int) -> dict[str, Any]:
        if not run_id or not session_id or type(after) is not int or not 0 <= after <= 2**63 - 1:
            raise ValueError("mobile.activity.cursor_invalid")
        rows = self.repository._database.read_all(
            "SELECT * FROM trace_records WHERE run_id=? AND row_number>? "
            "AND (category IN ('tool_call','tool_result') OR "
            "(category='runtime_event' AND name='agent.context_budget') OR "
            "(category='response' AND name='hub.response.prepared')) "
            "ORDER BY row_number ASC LIMIT ?", (run_id, after, self.PAGE_SIZE + 1),
        )
        items = []
        cursor = after
        for row in rows[:self.PAGE_SIZE]:
            record = self.repository._decode_row(row)
            if record.run_id != run_id:
                raise ValueError("mobile.activity.run_mismatch")
            cursor = row["row_number"]
            if record.category.value == "response":
                response_id = record.payload.get("response_id") if isinstance(record.payload, dict) else None
                if not isinstance(response_id, str) or not response_id or len(response_id) > 128:
                    raise ValueError("mobile.activity.response_identity_invalid")
                items.append({"position": cursor, "response_id": response_id})
                continue
            item = _project(record)
            if item is not None:
                items.append({"position": cursor, "event_id": record.trace_record_id, "item": item})
        return {"run_id": run_id, "session_id": session_id, "after": after, "cursor": cursor,
                "items": items, "more": len(rows) > self.PAGE_SIZE}


def order_page(page: dict[str, Any], claims: dict[str, Any], inspect: Any) -> tuple[dict[str, Any], list[str]]:
    """Stop before an unclaimed response, never move following tools ahead of it.

    Outbox publication and trace insertion are separate original transactions.
    A valid claim without a trace anchor is delivered at the drained page's end;
    we neither fabricate a timestamp nor wait forever for a missing trace.
    """
    items = []
    eligible = []
    cursor = page["cursor"]
    more = page["more"]
    previous = page["after"]
    for entry in page["items"]:
        response_id = entry.get("response_id")
        if response_id:
            if response_id in claims:
                response = claims[response_id].response
            else:
                result = inspect(response_id)
                response = result.response
                if response.run_id != page["run_id"]:
                    raise ValueError("mobile.activity.response_run_mismatch")
                target = response.reply_target
                native = target.adapter == "native_frontend" and target.instance_id == "native-default"
                if native and result.status.value in {"pending", "leased"}:
                    cursor, more = previous, True
                    break
                # Historical ACK, dead-letter, uncertain publication or another
                # adapter is not a new UI output and cannot hold this cursor.
                previous = entry["position"]
                continue
            if response.run_id != page["run_id"] or response.reply_target.address.get("session_id") != page["session_id"]:
                raise ValueError("mobile.activity.response_target_mismatch")
            eligible.append(response_id)
        items.append(entry)
        previous = entry["position"]
    if not more:
        for response_id, delivery in claims.items():
            if delivery.response.run_id == page["run_id"] and response_id not in eligible:
                if delivery.response.reply_target.address.get("session_id") != page["session_id"]:
                    raise ValueError("mobile.activity.response_target_mismatch")
                # Receipt order only; a replay is deduplicated by the UI store.
                eligible.append(response_id)
                items.append({"response_id": response_id, "anchor_missing": True})
    return {**page, "items": items, "cursor": cursor, "more": more}, eligible


def _project(record: Any) -> dict[str, Any] | None:
    payload = record.payload if isinstance(record.payload, dict) else {}
    category = record.category.value
    if category == "runtime_event" and record.name == "agent.context_budget":
        count, limit, remaining = (payload.get(name) for name in
                                   ("tool_call_count", "tool_call_limit", "remaining_input_tokens"))
        valid = lambda value: type(value) is int and value >= 0
        if not valid(count) or not valid(remaining):
            return None
        usage = f"{count} / {limit}" if valid(limit) else str(count)
        return {"kind": "status", "phase": "budget", "status": "notice",
                "text": f"工具调用 {usage}，估算输入余量 {remaining:,} tokens"}
    tool_name = payload.get("llm_name")
    if category not in {"tool_call", "tool_result"} or not isinstance(tool_name, str) or not tool_name or not record.tool_call_id:
        return None
    if len(tool_name) > 256 or len(str(record.tool_call_id)) > 256:
        raise ValueError("mobile.activity.tool_identity_invalid")
    result = category == "tool_result"
    succeeded = payload.get("status") == ToolExecutionStatus.SUCCEEDED.value
    confirmation = payload.get("status") == ToolExecutionStatus.CONFIRMATION_REQUIRED.value
    skipped = payload.get("status") == ToolExecutionStatus.SKIPPED.value
    diagnostics = {}
    if result and not succeeded and payload.get("error_code"):
        for key in ("error_code", "capability_id", "llm_name"):
            value = payload.get(key)
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value):
                diagnostics[key] = value
    if result and confirmation:
        phase, status = "tool_confirmation", "notice"
        capability_id = payload.get("capability_id")
        action = "保存" if isinstance(capability_id, str) and capability_id in WRITE_IDS else "执行"
        text = "等待你确认，尚未" + action + "：" + tool_name
    elif result and skipped:
        phase, status = "tool_skipped", "notice"
        text = "本批未执行：" + tool_name
    else:
        phase, status = ("tool_result", "success" if succeeded else "warning") if result else ("tool_call", "progress")
        text = (("工具已完成：" if succeeded else "工具未完成：") if result else "正在调用工具：") + tool_name
    return {"kind": "status", "phase": phase, "status": status, "text": text,
            "tool_name": tool_name, "tool_call_id": str(record.tool_call_id),
            **({"diagnostics": diagnostics} if diagnostics else {})}
