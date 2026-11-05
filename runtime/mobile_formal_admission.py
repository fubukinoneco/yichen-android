"""Trusted source-time bounds for new Android formal requests only."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from xingshi_business_contracts import normalize_selection, period_window
from xingshi_contracts import XingshiInvalidRequest, checked_int


MEMORY_PERIOD_KINDS = frozenset({"weekly_journal", "monthly_journal"})


def first_memory_at(db, workspace_id):
    # Logical deletion retains identity history and a damaged record placeholder.
    row = db.execute("SELECT experienced_at_unix_ms FROM formal_memory_records "
        "WHERE workspace_id=? AND is_model_visible=1 AND memory_status<>'damaged' "
        "ORDER BY experienced_at_unix_ms,canonical_memory_id LIMIT 1",
        (workspace_id,)).fetchone()
    return checked_int(row[0], minimum=1) if row is not None else None


def memory_period_key(task_kind, first_memory_at_unix_ms, timezone_name):
    day = datetime.fromtimestamp(checked_int(first_memory_at_unix_ms, minimum=1) / 1000,
        ZoneInfo(timezone_name)).date()
    if task_kind == "weekly_journal":
        year, week, _ = day.isocalendar()
        return f"{year:04d}-W{week:02d}"
    if task_kind == "monthly_journal":
        return f"{day.year:04d}-{day.month:02d}"
    raise XingshiInvalidRequest("xingshi.formal.memory_period_kind_invalid")


def memory_period_reason(task_kind, period_key, timezone_name, first_memory_at_unix_ms):
    if task_kind not in MEMORY_PERIOD_KINDS:
        return None
    if first_memory_at_unix_ms is None:
        return "xingshi.formal.first_memory_missing"
    earliest = memory_period_key(task_kind, first_memory_at_unix_ms, timezone_name)
    if period_window(task_kind, period_key, timezone_name)[1] < period_window(task_kind, earliest, timezone_name)[1]:
        return "xingshi.formal.period_before_first_memory"
    return None


def admit_memory_period(task_kind, period_key, timezone_name, first_memory_at_unix_ms):
    reason = memory_period_reason(task_kind, period_key, timezone_name, first_memory_at_unix_ms)
    if reason is not None:
        raise XingshiInvalidRequest(reason)


def admit_new_formal_request(task_kind, period_key, timezone_name, source_selection, now):
    captured = checked_int(now, minimum=1)
    start, end = period_window(task_kind, period_key, timezone_name)
    if task_kind in {"weekly_journal", "monthly_journal"} and end > captured:
        raise XingshiInvalidRequest("xingshi.formal.period_not_complete")
    if start > captured:
        raise XingshiInvalidRequest("xingshi.formal.period_not_started")
    run = {"task_kind": task_kind, "timezone_name": timezone_name,
        "window_start_unix_ms": start, "window_end_exclusive_unix_ms": end}
    selection, _, selected_end = normalize_selection(source_selection, run)
    cutoff = min(selected_end, captured + 1, end)
    bounded = {**(selection or {}), "end_before": datetime.fromtimestamp(
        cutoff / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")}
    selection, _, cutoff = normalize_selection(bounded, run)
    return selection, {"schema_version": 1, "captured_at_unix_ms": captured,
        "cutoff_end_exclusive_unix_ms": cutoff}
