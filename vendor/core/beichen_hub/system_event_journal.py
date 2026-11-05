"""Shared Beichen runtime/system-event journal."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .contracts import TraceRecord, utc_now
from .contracts.common import ensure_utc


_EVENT_REF_PREFIX = "beichen-system-event:"
_QUERY_FILTER_KEYS = frozenset({
    "run_id", "event_id", "invocation_id", "tool_call_id", "task_id",
    "trace_record_id", "name", "severity", "source_component",
})
_QUERY_SCAN_LIMIT = 5_000
_SENSITIVE_KEY_MARKERS = (
    "authorization",
    "body",
    "content",
    "cookie",
    "credential",
    "identity",
    "locator",
    "message",
    "password",
    "path",
    "payload",
    "prompt",
    "raw",
    "request",
    "response",
    "secret",
    "snapshot",
    "text",
    "token",
)


def _event_reference(
    value: dict[str, Any],
    *,
    prefix: str = _EVENT_REF_PREFIX,
) -> str:
    original = {key: item for key, item in value.items() if key != "event_ref"}
    encoded = json.dumps(
        original,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"{prefix}{hashlib.sha256(encoded).hexdigest()}"


def _valid_event_ref(value: str) -> bool:
    if not value.startswith(_EVENT_REF_PREFIX):
        return False
    digest = value.removeprefix(_EVENT_REF_PREFIX)
    return len(digest) == 64 and all(
        character in "0123456789abcdef" for character in digest
    )


def _payload_digest(value: Any) -> tuple[str, int]:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest(), len(encoded)


def _bounded_diagnostic_value(
    value: Any,
    *,
    key: str = "",
    depth: int = 0,
) -> Any:
    normalized_key = key.casefold()
    if any(marker in normalized_key for marker in _SENSITIVE_KEY_MARKERS):
        return "[redacted]"
    if depth >= 4:
        return "[depth-limited]"
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return value if len(value) <= 512 else value[:512] + "...[truncated]"
    if isinstance(value, dict):
        return {
            str(item_key)[:128]: _bounded_diagnostic_value(
                item,
                key=str(item_key),
                depth=depth + 1,
            )
            for item_key, item in list(value.items())[:32]
        }
    if isinstance(value, list | tuple):
        return [
            _bounded_diagnostic_value(item, depth=depth + 1)
            for item in value[:16]
        ]
    return f"[{type(value).__name__}]"


class SystemEventJournal:
    """Append-only JSONL runtime journal shared by Beichen components."""

    component_name = "system_event_journal"

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self._lock = threading.RLock()
        self._started = False
        self._write_failures = 0
        self._last_error: str | None = None
        self._page_indexes: dict[Path, tuple[int, int, list[int]]] = {}

    def start(self) -> None:
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            self._started = True

    def stop(self) -> None:
        with self._lock:
            self._started = False

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": (
                    "degraded"
                    if self._started and self._last_error is not None
                    else "healthy"
                    if self._started
                    else "stopped"
                ),
                "directory": str(self.directory),
                "write_failures": self._write_failures,
                "last_error": self._last_error,
            }

    def record_trace(self, record: TraceRecord) -> None:
        payload_sha256, payload_size_bytes = _payload_digest(record.payload)
        self._append(
            record.occurred_at,
            {
                "record_kind": "trace",
                "timestamp": record.occurred_at.isoformat(),
                "recorded_at": record.recorded_at.isoformat(),
                "trace_record_id": record.trace_record_id,
                "category": record.category.value,
                "name": record.name,
                "severity": record.severity.value,
                "source_component": record.source_component,
                "run_id": record.run_id,
                "invocation_id": record.invocation_id,
                "event_id": record.event_id,
                "snapshot_id": record.snapshot_id,
                "tool_call_id": record.tool_call_id,
                "task_id": record.payload.get("task_id")
                if isinstance(record.payload.get("task_id"), str)
                else None,
                "generation": record.generation,
                "payload_keys": sorted(str(key) for key in record.payload)[:64],
                "payload_sha256": payload_sha256,
                "payload_size_bytes": payload_size_bytes,
                "detail_ref": f"trace:{record.trace_record_id}",
            },
        )

    def record_operational_event(
        self,
        *,
        name: str,
        severity: str,
        source_component: str,
        payload: dict[str, Any],
    ) -> None:
        occurred_at = utc_now()
        self._append(
            occurred_at,
            {
                "record_kind": "system",
                "timestamp": occurred_at.isoformat(),
                "name": name,
                "severity": severity,
                "source_component": source_component,
                "detail": _bounded_diagnostic_value(payload),
            },
        )

    def ensure_file_for_date(self, value: date | None = None) -> Path:
        day = value or utc_now().date()
        path = self._path_for_day(day)
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=True)
        return path

    def latest(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            return []
        offset = max(0, offset)
        rows: list[dict[str, Any]] = []
        skipped = 0
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            files = sorted(
                self.directory.glob("system_events_*.jsonl"),
                reverse=True,
            )
            for path in files:
                try:
                    lines = path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                for line in reversed(lines):
                    if not line.strip():
                        continue
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(value, dict):
                        if skipped < offset:
                            skipped += 1
                            continue
                        rows.append(self._with_reference(value))
                    if len(rows) >= limit:
                        return rows
        return rows

    def _indexed_files(self) -> list[Path]:
        files = sorted(self.directory.glob("system_events_*.jsonl"), reverse=True)
        self._page_indexes = {
            path: index for path, index in self._page_indexes.items() if path in files
        }
        for path in files:
            stat = path.stat()
            cached = self._page_indexes.get(path)
            if cached is not None and cached[:2] == (stat.st_mtime_ns, stat.st_size):
                continue
            positions: list[int] = []
            with path.open("rb") as stream:
                while True:
                    position = stream.tell()
                    line = stream.readline()
                    if not line:
                        break
                    try:
                        value = json.loads(line)
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if isinstance(value, dict):
                        positions.append(position)
            self._page_indexes[path] = (stat.st_mtime_ns, stat.st_size, positions)
        return files

    def query(
        self, *, limit: int = 20, cursor: str | None = None,
        filters: dict[str, str] | None = None, after_event_ref: str | None = None,
    ) -> dict[str, Any]:
        """Seek backwards through frozen file boundaries, never through live offsets."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if filters is not None and (
            not isinstance(filters, dict) or not set(filters) <= _QUERY_FILTER_KEYS
            or any(not isinstance(v, str) or not 1 <= len(v) <= 256 for v in filters.values())
        ):
            raise ValueError("system event filters are invalid")
        if after_event_ref is not None and not _valid_event_ref(after_event_ref):
            raise ValueError("after_event_ref is invalid")
        with self._lock:
            files = [p for p in self._indexed_files() if self._date_from_path(p) is not None]
            if cursor is None:
                if len(files) > 64:
                    raise ValueError("system event retention exceeds the query snapshot limit")
                state = {
                    "files": [[self._date_from_path(p).isoformat(), p.stat().st_size,
                               p.stat().st_ino] for p in files],
                    "file_index": 0, "before": files[0].stat().st_size if files else 0,
                    "filters": filters or {}, "after_event_ref": after_event_ref,
                    "snapshot_end_ref": None,
                }
            else:
                state = self._decode_query_cursor(cursor)
                if filters is not None and filters != state["filters"]:
                    raise ValueError("cursor filters changed; start a new query without cursor")
                if after_event_ref is not None and after_event_ref != state["after_event_ref"]:
                    raise ValueError("cursor lower boundary changed")
            frozen = state["files"]
            for day, size, inode in frozen:
                path = self._path_for_day(date.fromisoformat(day))
                if path not in self._page_indexes:
                    raise ValueError("system event cursor expired: a snapshot file was removed")
                stat = path.stat()
                if stat.st_size < size or stat.st_ino != inode:
                    raise ValueError("system event cursor expired: a snapshot file was replaced")
            rows: list[dict[str, Any]] = []
            scanned = 0
            boundary_reached = state["after_event_ref"] is None
            while state["file_index"] < len(frozen):
                day, _, _ = frozen[state["file_index"]]
                path = self._path_for_day(date.fromisoformat(day))
                positions = self._page_indexes[path][2]
                index = bisect_left(positions, state["before"]) - 1
                with path.open("rb") as stream:
                    while index >= 0:
                        position = positions[index]
                        stream.seek(position)
                        record = self._with_reference(json.loads(stream.readline()))
                        state["before"] = position
                        index -= 1
                        scanned += 1
                        if state["snapshot_end_ref"] is None:
                            state["snapshot_end_ref"] = record["event_ref"]
                        if record["event_ref"] == state["after_event_ref"]:
                            boundary_reached = True
                            state["file_index"] = len(frozen)
                            break
                        detail = record.get("detail")
                        detail = detail if isinstance(detail, dict) else {}
                        if all(record.get(k, detail.get(k)) == v for k, v in state["filters"].items()):
                            rows.append(record)
                        if len(rows) == limit or scanned >= _QUERY_SCAN_LIMIT:
                            break
                if state["file_index"] == len(frozen):
                    break
                if index < 0:
                    state["file_index"] += 1
                    state["before"] = (
                        frozen[state["file_index"]][1]
                        if state["file_index"] < len(frozen) else 0
                    )
                if len(rows) == limit or scanned >= _QUERY_SCAN_LIMIT:
                    break
            has_more = state["file_index"] < len(frozen)
            if not has_more and not boundary_reached:
                raise ValueError("after_event_ref not found in retained logs; do not treat this as a complete delta")
            next_cursor = self._encode_query_cursor(state) if has_more else None
            return {
                "records": rows, "next_cursor": next_cursor,
                "snapshot_end_ref": state["snapshot_end_ref"], "order": "newest_first",
                "filters": state["filters"], "scanned_records": scanned,
                "scan_limited": scanned >= _QUERY_SCAN_LIMIT and has_more,
            }

    @staticmethod
    def _encode_query_cursor(state: dict[str, Any]) -> str:
        cursor = base64.urlsafe_b64encode(json.dumps(state, separators=(",", ":")).encode()).decode()
        if len(cursor) > 8192:
            raise ValueError("system event query cursor exceeds the supported size")
        return cursor

    @staticmethod
    def _decode_query_cursor(cursor: str) -> dict[str, Any]:
        try:
            if not isinstance(cursor, str) or not 1 <= len(cursor) <= 8192:
                raise ValueError
            state = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
            if not isinstance(state, dict) or set(state) != {
                "files", "file_index", "before", "filters", "after_event_ref", "snapshot_end_ref"
            }:
                raise ValueError
            files = state["files"]
            if not isinstance(files, list) or not 1 <= len(files) <= 64:
                raise ValueError
            previous_day = None
            for item in files:
                if not isinstance(item, list) or len(item) != 3:
                    raise ValueError
                day, size, inode = item
                if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                    raise ValueError
                if previous_day is not None and day >= previous_day:
                    raise ValueError
                previous_day = day
                if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (size, inode)):
                    raise ValueError
            file_index, before = state["file_index"], state["before"]
            if type(file_index) is not int or not 0 <= file_index < len(files):
                raise ValueError
            if type(before) is not int or not 0 <= before <= files[file_index][1]:
                raise ValueError
            filters = state["filters"]
            if not isinstance(filters, dict) or not set(filters) <= _QUERY_FILTER_KEYS:
                raise ValueError
            if any(not isinstance(v, str) or not 1 <= len(v) <= 256 for v in filters.values()):
                raise ValueError
            for key in ("after_event_ref", "snapshot_end_ref"):
                if state[key] is not None and (not isinstance(state[key], str) or not _valid_event_ref(state[key])):
                    raise ValueError
            return state
        except (ValueError, TypeError, KeyError, UnicodeError) as exc:
            raise ValueError("system event cursor is invalid; start a new query without cursor") from exc

    def page(self, *, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """Index valid JSONL records once per file revision; read only this page."""
        limit = min(100, max(1, limit))
        with self._lock:
            files = self._indexed_files()
            total = sum(len(self._page_indexes[path][2]) for path in files)
            offset = min(max(0, offset), ((max(1, total) - 1) // limit) * limit)
            skip = offset
            rows = []
            for path in files:
                positions = self._page_indexes[path][2]
                if skip >= len(positions):
                    skip -= len(positions)
                    continue
                count = min(limit - len(rows), len(positions) - skip)
                with path.open("rb") as stream:
                    for index in range(len(positions) - skip - 1, len(positions) - skip - count - 1, -1):
                        stream.seek(positions[index])
                        rows.append(self._with_reference(json.loads(stream.readline())))
                skip = 0
                if len(rows) == limit:
                    break
            return {
                "records": rows, "total": total, "offset": offset, "limit": limit,
                "next_offset": offset + limit if offset + len(rows) < total else None,
            }

    def read(self, event_ref: str) -> dict[str, Any]:
        if not _valid_event_ref(event_ref):
            raise ValueError("system event reference is invalid")
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            files = sorted(
                self.directory.glob("system_events_*.jsonl"),
                reverse=True,
            )
            for path in files:
                try:
                    lines = path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                for line in reversed(lines):
                    if not line.strip():
                        continue
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(value, dict) and event_ref == _event_reference(value):
                        return self._with_reference(value)
        raise KeyError(f"system event not found: {event_ref}")

    @staticmethod
    def _with_reference(value: dict[str, Any]) -> dict[str, Any]:
        return {**value, "event_ref": _event_reference(value)}

    def cleanup(
        self,
        *,
        now: datetime | None = None,
        retention_hours: int = 36,
    ) -> dict[str, Any]:
        current = ensure_utc(now or utc_now())
        cutoff = current - timedelta(hours=retention_hours)
        deleted: list[str] = []
        kept: list[str] = []
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.ensure_file_for_date(current.date())
            for path in self.directory.glob("system_events_*.jsonl"):
                day = self._date_from_path(path)
                if day is None:
                    kept.append(path.name)
                    continue
                day_start = datetime.combine(
                    day,
                    datetime.min.time(),
                    tzinfo=timezone.utc,
                )
                # Files are daily projections. Delete only after the entire
                # file is outside the retention window so recent rows are not
                # discarded with older rows from the same day.
                day_end = day_start + timedelta(days=1)
                if day_end <= cutoff:
                    path.unlink(missing_ok=True)
                    deleted.append(path.name)
                else:
                    kept.append(path.name)
        return {
            "status": "completed",
            "checked_at": current.isoformat(),
            "retention_hours": retention_hours,
            "deleted_files": deleted,
            "kept_files": kept,
        }

    def _append(self, occurred_at: datetime, payload: dict[str, Any]) -> None:
        with self._lock:
            if not self._started:
                return
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                path = self._path_for_day(ensure_utc(occurred_at).date())
                cached = self._page_indexes.get(path)
                previous_stat = path.stat() if cached is not None else None
                with path.open("a", encoding="utf-8", newline="\n") as file:
                    json.dump(
                        payload,
                        file,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                    file.write("\n")
                if cached is not None and previous_stat is not None and cached[:2] == (
                    previous_stat.st_mtime_ns, previous_stat.st_size
                ):
                    cached[2].append(previous_stat.st_size)
                    stat = path.stat()
                    self._page_indexes[path] = (stat.st_mtime_ns, stat.st_size, cached[2])
                self._last_error = None
            except Exception as exc:
                self._write_failures += 1
                self._last_error = type(exc).__name__

    def _path_for_day(self, day: date) -> Path:
        return self.directory / f"system_events_{day.isoformat()}.jsonl"

    @staticmethod
    def _date_from_path(path: Path) -> date | None:
        stem = path.stem
        prefix = "system_events_"
        if not stem.startswith(prefix):
            return None
        try:
            return date.fromisoformat(stem[len(prefix) :])
        except ValueError:
            return None


__all__ = ["SystemEventJournal"]
