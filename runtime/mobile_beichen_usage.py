"""Private, daily Beichen counters. Never persist a prompt, model name or request identifier."""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta


_COLUMNS = (
    "requests", "usage_requests", "input_requests", "output_requests",
    "input_tokens", "output_tokens", "total_tokens", "cached_tokens", "cache_input_tokens",
    "cache_requests", "reasoning_tokens", "reasoning_requests",
)
_MAX = (1 << 63) - 1
_DATABASE = "beichen_usage.sqlite3"


def _today():
    from mobile_sqlite_temp import is_android
    if is_android():
        # The embedded Python process need not share the device's libc time zone.
        from java import jclass
        return date.fromisoformat(str(jclass("java.time.LocalDate").now()))
    return date.today()


def _number(value):
    return value if type(value) is int and 0 <= value <= _MAX else None


def _field(data, *keys):
    for key in keys:
        count = _number(data.get(key))
        if count is not None:
            return count
    return None


def _detail(data, field, *keys):
    for key in keys:
        details = data.get(key)
        if isinstance(details, dict) and _number(details.get(field)) is not None:
            return details[field]
    return None


def _counts(data):
    prompt = _field(data, "prompt_tokens", "input_tokens", "prompt_eval_count")
    output = _field(data, "completion_tokens", "output_tokens", "eval_count")
    hit = _field(data, "prompt_cache_hit_tokens", "cached_tokens")
    miss = _field(data, "prompt_cache_miss_tokens")
    detail = _detail(data, "cached_tokens", "prompt_tokens_details", "input_tokens_details")
    # DeepSeek can send the same hit count in two fields. Never sum aliases,
    # or include providers which don't report cache usage in the denominator.
    if hit is None:
        hit = detail
    if prompt is None and hit is not None and miss is not None:
        prompt = _number(hit + miss)
    if hit is None and prompt is not None and miss is not None:
        hit = _number(prompt - miss)
    if (prompt is None or hit is None or hit > prompt or
            (detail is not None and detail != hit) or (miss is not None and hit + miss != prompt)):
        hit = None
    reasoning = _detail(data, "reasoning_tokens", "completion_tokens_details", "output_tokens_details")
    if reasoning is None:
        reasoning = _field(data, "reasoning_tokens")
    if output is not None and reasoning is not None and reasoning > output:
        reasoning = None
    total = _field(data, "total_tokens")
    if total is None and prompt is not None and output is not None:
        total = _number(prompt + output)
    return dict(requests=1, usage_requests=int(total is not None),
        input_requests=int(prompt is not None), output_requests=int(output is not None),
        input_tokens=prompt or 0, output_tokens=output or 0, total_tokens=total or 0,
        cached_tokens=hit or 0, cache_input_tokens=prompt if hit is not None else 0,
        cache_requests=int(hit is not None), reasoning_tokens=reasoning or 0,
        reasoning_requests=int(reasoning is not None))


class UsageReceipt:
    """One transport attempt, including retries. Streaming usage is a snapshot, not a delta."""

    def __init__(self, ledger):
        self.ledger = ledger
        self.counts = None

    def receive(self, value):
        if not isinstance(value, dict):
            return
        response = value.get("response")
        data = (response if isinstance(response, dict) else value).get("usage")
        if not isinstance(data, dict) and ("prompt_eval_count" in value or "eval_count" in value):
            data = value
        if isinstance(data, dict) and data:
            self.counts = _counts(data)

    def finish(self):
        try:
            self.ledger.record(self.counts or _counts({}))
        except Exception:
            # A storage failure must not turn a completed provider call into a retry.
            self.ledger.incomplete = True


_SCHEMA = "CREATE TABLE IF NOT EXISTS daily(day TEXT PRIMARY KEY," + ",".join(
    f"{key} INTEGER NOT NULL CHECK(typeof({key})='integer' AND {key}>=0)" for key in _COLUMNS) + ")"
_ADD = ("INSERT INTO daily(day," + ",".join(_COLUMNS) + ") VALUES(?," + ",".join("?" for _ in _COLUMNS) +
        ") ON CONFLICT(day) DO UPDATE SET " + ",".join(f"{key}={key}+excluded.{key}" for key in _COLUMNS))


class BeichenUsage:
    def __init__(self, root, host):
        self.root = root
        self.host = host
        self.incomplete = False

    def record(self, counts):
        import sqlite3
        day = _today().isoformat()
        path = self.root / _DATABASE
        scope = self.host.scope
        with self.host.identity.authenticated_operation() as current:
            if (current["auth_session_id"], current["generation"]) != (scope.auth_session_id, scope.auth_generation):
                return
            if path.is_symlink():
                raise ValueError("mobile.beichen_usage.invalid_store")
            with closing(sqlite3.connect(path, timeout=0.25)) as db, db:
                db.execute(_SCHEMA)
                db.execute(_ADD, (day, *(counts[key] for key in _COLUMNS)))


def summary(root):
    import sqlite3
    from urllib.parse import quote
    path = root / _DATABASE
    result = {period: dict.fromkeys(_COLUMNS, 0) for period in ("today", "last_7_days", "all_time")}
    if path.is_symlink():
        raise ValueError("mobile.beichen_usage.invalid_store")
    if not path.exists():
        return result
    today = _today()
    start = (today - timedelta(days=6)).isoformat()
    end = today.isoformat()
    sums = ",".join(f"COALESCE(SUM({key}),0)" for key in _COLUMNS)
    # Take one read snapshot across all periods, even if a new receipt arrives.
    # Rust can return a Windows verbatim path, not a file:// authority.
    uri = "file:" + quote(str(path), safe="/:") if str(path).startswith("\\\\?\\") else path.as_uri()
    with closing(sqlite3.connect(uri + "?mode=ro", uri=True, timeout=0.25)) as db:
        db.execute("BEGIN")
        for period, clause, params in (("today", "WHERE day=?", (end,)),
                                       ("last_7_days", "WHERE day BETWEEN ? AND ?", (start, end)),
                                       ("all_time", "", ())):
            values = db.execute(f"SELECT {sums} FROM daily {clause}", params).fetchone()
            if any(_number(count) is None for count in values):
                raise ValueError("mobile.beichen_usage.invalid_counts")
            result[period] = dict(zip(_COLUMNS, values))
    return result
