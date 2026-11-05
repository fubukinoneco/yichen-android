"""Android storage boundary for the unmodified formal-task DTOs.

Proposal serialization comes from the original Python owner. The extra checks
below mirror Rust source.rs: hashes, whole-record P0 coverage and local-time
selection are storage invariants, not model instructions.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from core.beichen_hub.xingshi_graph import formal_analysis as original
from xingshi_contracts import (
    ExactIntegerCanonicalJson, XingshiIntegrityError, XingshiInvalidRequest,
    canonical_bytes, canonical_hash, checked_hash, checked_int,
)

MODEL_KINDS = tuple(item.value for item in original.XingshiFormalTaskKind
                    if item.value != "monthly_backup")
DAILY_KINDS = MODEL_KINDS[:3]
BUSINESS_STEP = {kind: kind + "_write" if kind.endswith("journal") else kind
                 for kind in MODEL_KINDS}
COMMIT_STEP = "contribution_commit"
TERMINAL = frozenset(("completed", "completed_noop", "blocked", "failed", "cancelled"))
SUCCESS = frozenset(("completed", "completed_noop"))
DATASETS = {
    "events": ("event_records", "record_id"),
    "cognitions": ("cognition_records", "cognition_id"),
    "temporary_knowledge": ("temporary_knowledge_records", "knowledge_id"),
    "relationships": ("relationship_records", "record_id"),
    "organizations": ("social_organizations", "organization_id"),
    "weekly_journals": ("weekly_journals", "journal_id"),
    "monthly_journals": ("monthly_journals", "journal_id"),
    "yearly_journals": ("yearly_journals", "journal_id"),
    "cognition_revision_ledger": ("cognition_revision_ledger", "revision_id"),
}
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:/-]{1,160}\Z")
_PORT = ExactIntegerCanonicalJson()


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise XingshiInvalidRequest("xingshi.formal.invalid_identifier")
    return value


def source_ref(value: Any) -> str:
    from xingshi_projection import validate_canonical_memory_id
    try:
        validate_canonical_memory_id(value)
    except XingshiInvalidRequest:
        identifier(value)
    return value


def sha_parts(*parts: str) -> str:
    return original._sha256_parts(*parts)


def dto(model: Any, value: Any, port: Any = None) -> dict[str, Any]:
    try:
        parsed = model.model_validate_json(canonical_bytes(value, port or _PORT), strict=True)
        return parsed.model_dump(mode="json")
    except (ValueError, TypeError) as exc:
        raise XingshiInvalidRequest("xingshi.formal.invalid_dto") from exc


def proposal(value: Any, port: Any = None) -> tuple[dict[str, Any], str]:
    return original.proposal_payload(validate_proposal(value, port))


def validate_proposal(value: Any, port: Any = None) -> Any:
    """Validate business fields without re-proving an internal serialized body."""
    try:
        from mobile_formal_business_contract import proposal_model
        return proposal_model(value).model_validate_json(
            canonical_bytes(value, port or _PORT), strict=True)
    except (ValueError, TypeError) as exc:
        raise XingshiInvalidRequest("xingshi.formal.invalid_proposal") from exc


def resolve_local(local: datetime, zone: ZoneInfo) -> datetime:
    candidates = []
    for fold in (0, 1):
        item = local.replace(tzinfo=zone, fold=fold)
        if item.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) == local:
            candidates.append(item)
    if candidates:
        return min(candidates, key=lambda item: item.timestamp())
    # Rust uses the nearest earlier valid offset for a nonexistent local time.
    for minutes in range(1, 48 * 60 + 1):
        probe = local - timedelta(minutes=minutes)
        valid = []
        for fold in (0, 1):
            item = probe.replace(tzinfo=zone, fold=fold)
            if item.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) == probe:
                valid.append(item)
        if valid:
            offset = min(valid, key=lambda item: item.timestamp()).utcoffset()
            return (local - offset).replace(tzinfo=timezone.utc).astimezone(zone)
    raise XingshiInvalidRequest("xingshi.formal.invalid_local_datetime")


def period_window(kind: str, period: str, timezone_name: str) -> tuple[int, int]:
    try:
        typed = original.XingshiFormalTaskKind(kind)
        original._validate_period_key(typed, period)
        zone = ZoneInfo(timezone_name)
        if kind in DAILY_KINDS:
            start = date.fromisoformat(period)
            end = start + timedelta(days=1)
        elif kind == "weekly_journal":
            year, week = period.split("-W")
            start = date.fromisocalendar(int(year), int(week), 1)
            end = start + timedelta(days=7)
        elif kind in ("monthly_journal", "monthly_backup"):
            year, month = (int(item) for item in period.split("-"))
            start = date(year, month, 1)
            end = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
        else:
            start, end = date(int(period), 1, 1), date(int(period) + 1, 1, 1)
        result = tuple(int(resolve_local(datetime.combine(item, time.min), zone).timestamp() * 1000)
                       for item in (start, end))
        if result[0] < 1 or result[1] <= result[0]:
            raise ValueError("window")
        return result
    except (ValueError, TypeError, KeyError) as exc:
        raise XingshiInvalidRequest("xingshi.formal.invalid_period_window") from exc


def normalize_selection(value: Any, run: dict[str, Any]) -> tuple[dict[str, Any] | None, int, int]:
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - {"start_at", "end_before", "source_ids"}:
        raise XingshiInvalidRequest("xingshi.formal.invalid_source_selection")
    selection: dict[str, Any] = {}
    for key in ("start_at", "end_before"):
        if value.get(key) is None:
            continue
        try:
            parsed = datetime.fromisoformat(value[key].replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = resolve_local(parsed, ZoneInfo(run["timezone_name"]))
            stamp = int(parsed.timestamp() * 1000)
            checked_int(stamp, minimum=1)
            selection[key] = datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat(
                timespec="milliseconds").replace("+00:00", "Z")
        except (ValueError, TypeError, AttributeError) as exc:
            raise XingshiInvalidRequest("xingshi.formal.invalid_source_selection") from exc
    ids = value.get("source_ids", [])
    if not isinstance(ids, list) or len(ids) > 100000:
        raise XingshiInvalidRequest("xingshi.formal.invalid_source_selection")
    ids = sorted(set(source_ref(item) for item in ids))
    if run["task_kind"] not in ("monthly_journal", "yearly_journal"):
        from xingshi_projection import validate_canonical_memory_id
        for item in ids:
            validate_canonical_memory_id(item)
    selection["source_ids"] = ids
    start = int(datetime.fromisoformat(selection["start_at"].replace("Z", "+00:00")).timestamp() * 1000) if "start_at" in selection else (0 if run["task_kind"] in DAILY_KINDS else run["window_start_unix_ms"])
    end = int(datetime.fromisoformat(selection["end_before"].replace("Z", "+00:00")).timestamp() * 1000) if "end_before" in selection else run["window_end_exclusive_unix_ms"]
    if end <= start or (run["task_kind"] not in DAILY_KINDS and
                       (start < run["window_start_unix_ms"] or end > run["window_end_exclusive_unix_ms"])):
        raise XingshiInvalidRequest("xingshi.formal.source_selection_outside_period")
    return (selection if ids or len(selection) > 1 else None), start, end


def validate_internal_reading_fragments(value: dict[str, Any]) -> None:
    """Validate whole-version descriptor groups produced by the owned builder.

    A maintained memory can have multiple versions with the same record id.
    Each version is contiguous and wholly inside one batch; do not combine
    their fragment numbers or reload their already-validated source bodies.
    """
    for batch in value["batches"]:
        fragments, offset = batch["fragments"], 0
        while offset < len(fragments):
            first = fragments[offset]
            count, start = first["fragment_count"], 0
            if count < 1 or count > len(fragments) - offset:
                raise XingshiInvalidRequest("xingshi.formal.incomplete_record_coverage")
            group = fragments[offset:offset + count]
            for index, fragment in enumerate(group, 1):
                if (fragment["record_id"] != first["record_id"]
                        or fragment["fragment_count"] != count
                        or fragment["fragment_index"] != index
                        or fragment["char_start"] != start):
                    raise XingshiInvalidRequest("xingshi.formal.incomplete_record_coverage")
                start = fragment["char_end_exclusive"]
            offset += count


def validate_reading_view(value: Any, expected_ref: str, expected_hash: str,
                          port: Any, *, coverage_validator=None) -> dict[str, Any]:
    fields = {"schema_version", "projection_policy_id", "input_ref", "input_sha256",
              "projection_ref", "projection_sha256", "fragment_max_bytes", "batches",
              "allowed_source_refs", "total_chars", "non_tool_chars", "tool_chars",
              "tool_activity_present", "tool_chain_count", "suppressed_chain_count",
              "tool_record_count", "suppressed_tool_record_count", "tool_ratio_micros",
              "target_ratio_micros", "hard_limit_ratio_micros", "receipt_sha256"}
    if not isinstance(value, dict) or set(value) != fields:
        raise XingshiInvalidRequest("xingshi.formal.invalid_reading_view")
    for key in ("projection_policy_id", "input_ref", "projection_ref"):
        identifier(value[key])
    for key in ("input_sha256", "projection_sha256", "receipt_sha256"):
        checked_hash(value[key])
    for key in fields - {"schema_version", "projection_policy_id", "input_ref", "input_sha256", "projection_ref", "projection_sha256", "batches", "allowed_source_refs", "tool_activity_present", "receipt_sha256"}:
        checked_int(value[key], minimum=0)
    if (value["schema_version"] != 2 or value["projection_policy_id"] != "xingshi.p0.restricted_reading.v1"
            or value["input_ref"] != expected_ref or value["input_sha256"] != expected_hash
            or value["fragment_max_bytes"] != original.MAX_FORMAL_EVIDENCE_FRAGMENT_BYTES
            or value["target_ratio_micros"] != 50000 or value["hard_limit_ratio_micros"] != 100000
            or value["non_tool_chars"] + value["tool_chars"] != value["total_chars"]
            or value["tool_ratio_micros"] != (value["tool_chars"] * 1000000 // value["total_chars"] if value["total_chars"] else 0)
            or value["tool_ratio_micros"] > 100000
            or value["suppressed_chain_count"] > value["tool_chain_count"]
            or value["suppressed_tool_record_count"] > value["tool_record_count"]
            or type(value["tool_activity_present"]) is not bool
            or value["tool_activity_present"] != bool(value["tool_chars"] or value["tool_chain_count"] or value["tool_record_count"])):
        raise XingshiInvalidRequest("xingshi.formal.invalid_reading_view")
    refs, batches = value["allowed_source_refs"], value["batches"]
    if not isinstance(refs, list) or len(refs) > 100000 or refs != sorted(set(refs)):
        raise XingshiInvalidRequest("xingshi.formal.invalid_reading_view_refs")
    for ref in refs:
        source_ref(ref)
    if not isinstance(batches, list) or len(batches) > 100000:
        raise XingshiInvalidRequest("xingshi.formal.invalid_reading_view_batches")
    batch_refs, batch_hashes, fragments_by_record = set(), set(), {}
    for ordinal, batch in enumerate(batches, 1):
        if set(batch) != {"ordinal", "batch_ref", "batch_sha256", "stored_bytes", "record_count", "char_count", "tier", "fragments"}:
            raise XingshiInvalidRequest("xingshi.formal.invalid_reading_view_batches")
        identifier(batch["batch_ref"])
        checked_hash(batch["batch_sha256"])
        for key in ("ordinal", "stored_bytes", "record_count", "char_count"):
            checked_int(batch[key], minimum=1)
        if (batch["ordinal"] != ordinal or batch["tier"] != "p0" or batch["stored_bytes"] > 48 * 1024
                or batch["batch_ref"] in batch_refs or batch["batch_sha256"] in batch_hashes
                or not isinstance(batch["fragments"], list) or not batch["fragments"]):
            raise XingshiInvalidRequest("xingshi.formal.invalid_reading_view_batches")
        batch_refs.add(batch["batch_ref"])
        batch_hashes.add(batch["batch_sha256"])
        ids, chars, utf8 = set(), 0, 0
        for fragment in batch["fragments"]:
            if set(fragment) != {"record_id", "fragment_index", "fragment_count", "char_start", "char_end_exclusive", "utf8_bytes"}:
                raise XingshiInvalidRequest("xingshi.formal.invalid_source_fragment")
            source_ref(fragment["record_id"])
            for key in set(fragment) - {"record_id"}:
                checked_int(fragment[key], minimum=0 if key == "char_start" else 1)
            length = fragment["char_end_exclusive"] - fragment["char_start"]
            if (fragment["fragment_index"] > fragment["fragment_count"] or length <= 0
                    or length > fragment["utf8_bytes"] or fragment["utf8_bytes"] > value["fragment_max_bytes"]):
                raise XingshiInvalidRequest("xingshi.formal.invalid_source_fragment")
            ids.add(fragment["record_id"])
            chars += length
            utf8 += fragment["utf8_bytes"]
            fragments_by_record.setdefault(fragment["record_id"], []).append(fragment)
        separators = len(batch["fragments"]) - 1
        if len(ids) != batch["record_count"] or chars + separators != batch["char_count"] or utf8 + separators > batch["stored_bytes"]:
            raise XingshiInvalidRequest("xingshi.formal.invalid_reading_view_batches")
    if coverage_validator is None:
        for fragments in fragments_by_record.values():
            start = 0
            for index, fragment in enumerate(sorted(fragments, key=lambda item: item["fragment_index"]), 1):
                if fragment["fragment_count"] != len(fragments) or fragment["fragment_index"] != index or fragment["char_start"] != start:
                    raise XingshiInvalidRequest("xingshi.formal.incomplete_record_coverage")
                start = fragment["char_end_exclusive"]
    else:
        # Only the Python owner selects version-aware structural validation;
        # a renderer/DTO cannot change this policy.
        coverage_validator(value)
    if canonical_hash({key: item for key, item in value.items() if key != "receipt_sha256"}, port) != value["receipt_sha256"]:
        raise XingshiInvalidRequest("xingshi.formal.reading_view_hash_mismatch")
    return value
