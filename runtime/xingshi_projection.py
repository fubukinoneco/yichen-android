"""Lossless Rust organizer.rs M01 -> seven-zone projection (schema version 1)."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from xingshi_contracts import (
    CanonicalJsonPort, FORMAL_MEMORY_SOURCE, INGEST_RENDERER_VERSION, MAX_I64,
    MAX_TEXT_BYTES, M01Entry, PROJECTION_VERSION, XingshiInvalidRequest,
    canonical_bytes, canonical_hash, checked_int, checked_text, hash_without_field,
)

ORDINAL_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
MAX_LOCAL_DATE_ORDINAL = (1 << 50) - 1
_CATEGORIES = {
    "human_message", "beichen_expression", "beichen_thought", "interaction_response",
    "automation_wakeup", "workbench_callback", "tool_event", "repair_event",
    "sensor_observation", "system_notification",
}
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def timezone_for_name(name: str) -> ZoneInfo:
    checked_text(name)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise XingshiInvalidRequest("xingshi.formal.timezone_unavailable") from exc


def timestamp_millis(text: str) -> int:
    if not isinstance(text, str) or re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})", text
    ) is None:
        raise XingshiInvalidRequest()
    try:
        value = datetime.fromisoformat(text.replace("z", "+00:00").replace("Z", "+00:00"))
        delta = value.astimezone(timezone.utc) - _EPOCH
        millis = (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000
    except (ValueError, OverflowError) as exc:
        raise XingshiInvalidRequest() from exc
    return checked_int(millis, minimum=1)


def public_timestamp(millis: int) -> str:
    checked_int(millis, minimum=1)
    try:
        return (_EPOCH + timedelta(milliseconds=millis)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError) as exc:
        raise XingshiInvalidRequest() from exc


def canonical_memory_identity(experienced_at_unix_ms: int, timezone_name: str,
                              ordinal: int) -> tuple[str, str]:
    checked_int(experienced_at_unix_ms, minimum=1)
    checked_int(ordinal, minimum=1, maximum=MAX_LOCAL_DATE_ORDINAL)
    try:
        local = (_EPOCH + timedelta(milliseconds=experienced_at_unix_ms)).astimezone(timezone_for_name(timezone_name))
    except (ValueError, OverflowError) as exc:
        raise XingshiInvalidRequest() from exc
    offset = local.utcoffset()
    if offset is None or offset.microseconds or offset.total_seconds() % 60:
        raise XingshiInvalidRequest()
    offset_minutes = int(offset.total_seconds()) // 60
    hours, minutes = divmod(abs(offset_minutes), 60)
    if hours > 23:
        raise XingshiInvalidRequest()
    local_date = f"{local.year:04d}{local.month:02d}{local.day:02d}"
    ordinal_text = "".join(ORDINAL_ALPHABET[(ordinal >> shift) & 31] for shift in range(45, -1, -5))
    value = (f"{local_date}-{local.hour:02d}{local.minute:02d}{local.second:02d}"
             f"{local.microsecond // 1000:03d}{'+' if offset_minutes >= 0 else '-'}"
             f"{hours:02d}{minutes:02d}-{ordinal_text}")
    validate_canonical_memory_id(value)
    return value, local_date


def validate_canonical_memory_id(value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch(
        r"[0-9]{8}-[0-9]{9}[+-][0-9]{4}-[0-9A-HJKMNP-TV-Z]{10}", value
    ) is None:
        raise XingshiInvalidRequest()
    try:
        datetime.strptime(value[:8] + value[9:15], "%Y%m%d%H%M%S")
        if int(value[19:21]) > 23 or int(value[21:23]) > 59:
            raise ValueError()
        ordinal = 0
        for digit in value[24:]:
            ordinal = ordinal * 32 + ORDINAL_ALPHABET.index(digit)
        if not 1 <= ordinal <= MAX_LOCAL_DATE_ORDINAL:
            raise ValueError()
    except (ValueError, IndexError) as exc:
        raise XingshiInvalidRequest() from exc
    return value


def _processing_annotations(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    extensions = snapshot.get("extensions", [])
    if not isinstance(extensions, list):
        raise XingshiInvalidRequest()
    result: list[dict[str, Any]] = []
    for extension in extensions:
        if not isinstance(extension, dict):
            raise XingshiInvalidRequest()
        if (extension.get("namespace") != "beichen.connector"
                or extension.get("type_name") != "inbound_handling"):
            continue
        value = extension.get("value")
        if (extension.get("version") != "1" or extension.get("visibility") != "model_eligible"
                or not isinstance(value, dict) or set(value) != {"main_prompt_eligible", "annotations"}
                or type(value.get("main_prompt_eligible")) is not bool):
            raise XingshiInvalidRequest()
        annotations = value["annotations"]
        if not isinstance(annotations, list) or len(annotations) > 8:
            raise XingshiInvalidRequest()
        for annotation in annotations:
            if not isinstance(annotation, dict) or set(annotation) != {"code", "note", "reason", "policy_revision"}:
                raise XingshiInvalidRequest()
            for field in ("code", "note", "reason", "policy_revision"):
                text = checked_text(annotation[field], max_bytes=128 if field == "policy_revision" else 64)
                if any(unicodedata.category(char) == "Cc" for char in text):
                    raise XingshiInvalidRequest()
                if field != "note" and re.fullmatch(r"[A-Za-z0-9._:\-@/]+", text) is None:
                    raise XingshiInvalidRequest()
            result.append(dict(annotation))
    return result


def zones_from_m01(memory_id: str, entry: M01Entry, port: CanonicalJsonPort, *, allow_segmented: bool = False) -> dict[str, Any]:
    validate_canonical_memory_id(memory_id)
    snapshot = entry.inline_snapshot
    path = snapshot["path"]
    path_zone = {name: checked_text(path.get(name), max_bytes=1024)
                 for name in ("ingress_domain", "stable_endpoint", "activity_scope")}
    memory_type = (checked_text(snapshot.get("direction"), max_bytes=1024) + "."
                   + checked_text(snapshot.get("category"), max_bytes=1024))
    if memory_type.count(".") != 1 or not isinstance(snapshot.get("actor"), dict):
        raise XingshiInvalidRequest()
    missing = {name for name in ("source_proof", "raw_evidence", "source_revision", "identity")
               if name not in snapshot}
    body = snapshot["content"]
    if not body or any(not isinstance(part, dict) for part in body):
        raise XingshiInvalidRequest()
    if "relations" not in snapshot:
        missing.add("relations")
    relations = snapshot.get("relations", [])
    if not isinstance(relations, list) or any(not isinstance(item, dict) for item in relations):
        raise XingshiInvalidRequest()
    relations = list(relations)
    runtime = snapshot.get("runtime")
    if isinstance(runtime, dict):
        for name in ("automation_id", "interaction_id", "responsibility_id", "run_id", "step_id", "tool_call_id", "workbench_id"):
            target = runtime.get(name)
            if isinstance(target, str) and target:
                relations.append({"relation_type": "runtime_correlation", "correlation_kind": name, "target_id": target})
    completeness = snapshot.get("completeness")
    if "completeness" not in snapshot:
        missing.add("completeness")
        source_status, reasons = None, []
    elif isinstance(completeness, dict):
        source_status = checked_text(completeness.get("status"))
        reasons = completeness.get("reasons")
        if not isinstance(reasons, list) or any(not isinstance(reason, str) for reason in reasons):
            raise XingshiInvalidRequest()
    else:
        raise XingshiInvalidRequest()
    mapping = {"complete": "complete", "degraded": "partial", "conflict": "conflict", "damaged_placeholder": "damaged", None: "partial"}
    if source_status not in mapping:
        raise XingshiInvalidRequest()
    state = mapping[source_status]
    if state == "complete" and missing:
        state = "partial"
    report = None if state == "complete" else {
        "source_completeness_status": source_status, "reasons": reasons, "missing_fields": sorted(missing),
    }
    zones = {
        "zone_schema_version": 1, "canonical_memory_id": memory_id, "path": path_zone,
        "memory_type": memory_type,
        "source_identity": {
            "actor": snapshot["actor"],
            "source": {"information_id": entry.information_id, "final_hash": entry.final_hash,
                       "source_revision": snapshot.get("source_revision"), "source_proof": snapshot.get("source_proof"),
                       "raw_evidence": snapshot.get("raw_evidence"), "runtime": runtime,
                       "processing_annotations": _processing_annotations(snapshot)},
            "identity_snapshot": snapshot.get("identity"),
        },
        "body_parts": body, "relations": relations,
        "memory_status": {"state": state, "objective_report": report},
    }
    from mobile_memory_segments import MAX_LOGICAL_FIELD_BYTES, m01_budget_source, preflight_logical_bytes
    zone_bytes = canonical_bytes(zones, port)
    if allow_segmented and len(zone_bytes) > MAX_LOGICAL_FIELD_BYTES:
        preflight_logical_bytes(zone_bytes, field="zones",
            source=m01_budget_source(entry, canonical_bytes(snapshot, port)))
    if len(zone_bytes) > (MAX_LOGICAL_FIELD_BYTES if allow_segmented else MAX_TEXT_BYTES):
        raise XingshiInvalidRequest("xingshi.formal_memory_content_invalid")
    from mobile_information_journal import storage_policy
    excluded = storage_policy(entry.source_evidence).get("filtered_response_errors", [])
    if excluded:
        zones["body_parts"] = [part for index, part in enumerate(body) if index not in excluded]
    if storage_policy(entry.source_evidence).get("tool_summary") is True:
        from mobile_memory_presentation import frozen_tool_summaries
        summaries = frozen_tool_summaries(zones)
        parts = []
        for index, summary in enumerate(summaries):
            fields = summary.get("business_result", {})
            output = fields.get("value") if set(fields) == {"value"} else {}
            if isinstance(output, dict):
                for name, value in fields.items():
                    if name.startswith("business_result."):
                        output.setdefault("business_result", {})[name.split(".", 1)[1]] = value
                    elif name.startswith(("context.", "cleanup.")):
                        section, key = name.split(".", 1)
                        output.setdefault("output", {}).setdefault("outcome", {}).setdefault("data", {}).setdefault(section, {})[key] = value
                    else:
                        output[name] = value
            parts.append({"kind": "structured", "part_id": "android-tool-summary:" + str(index),
                "content_type": "android.tool.memory.summary.v1", "data": {
                    "llm_name": summary["tool"], "tool_call_id": summary.get("tool_call_id"),
                    "state": summary["state"], "summary": summary["summary"],
                    "status": summary.get("transport_state"), "error_code": summary.get("error_code"), "output": output,
                    "details_source": {"information_id": entry.information_id, "final_hash": entry.final_hash,
                        "origin_m01_seq": entry.origin_m01_seq, "journal_content_hash": entry.journal_content_hash}}})
        zones["body_parts"] = parts
    return zones


def model_visible(zones: dict[str, Any]) -> bool:
    if zones["memory_type"] != "internal.system_notification" or len(zones["body_parts"]) != 1:
        return True
    part = zones["body_parts"][0]
    if part.get("kind") != "structured":
        return True
    proof = zones["source_identity"]["source"].get("source_proof")
    if not isinstance(proof, dict):
        return True
    binding = (proof.get("connector_id"), proof.get("adapter"), proof.get("protocol"))
    return not (
        binding == ("beichen.runtime.lifecycle", "beichen.runtime", "runtime-lifecycle-v1")
        and part.get("content_type") in {
            "beichen.runtime.lifecycle.waiting", "beichen.runtime.lifecycle.cancelled", "beichen.runtime.lifecycle.failed",
            "beichen.runtime.lifecycle.timed_out", "beichen.runtime.lifecycle.safe_boundary_checkpoint", "beichen.runtime.lifecycle.safe_boundary_handoff",
        }
        or binding == ("beichen.response_delivery", "beichen.runtime.outbox", "response-outbox-v1")
        and part.get("content_type") == "beichen.response_delivery.dead_letter"
    )


def audit_source(snapshot: dict[str, Any]) -> tuple[str, tuple[str, str] | None] | None:
    """Preserve the original formal-audit exclusion, including parent binding."""
    path = snapshot.get("path", {})
    if path.get("ingress_domain") != "system_internal" or path.get("stable_endpoint") != "module:xingshi_graph":
        return None
    activity = path.get("activity_scope")
    if not isinstance(activity, str) or re.fullmatch(r"activity:xjob_[0-9a-f]{32}", activity) is None:
        return None
    job = activity[len("activity:"):]
    extensions = snapshot.get("extensions")
    if not isinstance(extensions, list):
        return None
    markers = [item for item in extensions if isinstance(item, dict) and item.get("namespace") == "beichen.xingshi" and item.get("type_name") == "formal_audit"]
    if len(markers) != 1 or markers[0] != {"namespace": "beichen.xingshi", "type_name": "formal_audit", "version": "1", "visibility": "fact_only", "value": {"job_id": job}}:
        return None
    proof = snapshot.get("source_proof")
    if not isinstance(proof, dict):
        return None
    binding = (snapshot.get("direction"), snapshot.get("category"), proof.get("adapter"), proof.get("connector_id"), proof.get("protocol"))
    if binding == ("inbound", "automation_wakeup", "xingshi_formal", "xingshi_graph", "xingshi_formal"):
        external = proof.get("external_message_id")
        parts = external.split(":") if isinstance(external, str) else []
        if (len(parts) != 5 or parts[:2] != ["xsf", job] or not 1 <= len(parts[2]) <= 128
                or not parts[2].isascii() or re.fullmatch(r"a[0-9]+", parts[3]) is None
                or not 1 <= int(parts[3][1:]) <= (1 << 32) - 1 or re.fullmatch(r"[0-9a-f]{64}", parts[4]) is None):
            return None
        return job, None
    if binding not in {
        ("outbound", "beichen_expression", "xingshi_formal", "xingshi_formal", "xingshi_formal"),
        ("internal", "system_notification", "beichen.runtime", "beichen.runtime.lifecycle", "runtime-lifecycle-v1"),
        ("internal", "beichen_thought", "beichen.model_output_adapter", "beichen.llm_gateway", "provider-reasoning-output-v1"),
        ("internal", "system_notification", "beichen.runtime.outbox", "beichen.response_delivery", "response-outbox-v1"),
    }:
        return None
    relations = snapshot.get("relations")
    parents = [item for item in relations if isinstance(item, dict) and item.get("kind") == "reply"] if isinstance(relations, list) else []
    if len(parents) != 1:
        return None
    parent_id, revision = parents[0].get("reference_id"), parents[0].get("reference_revision")
    if not isinstance(parent_id, str) or not 1 <= len(parent_id.encode("utf-8")) <= 512 or not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{64}", revision) is None:
        return None
    return job, (parent_id, revision)


@dataclass(frozen=True)
class PreparedM01Entry:
    entry: M01Entry
    snapshot_bytes: bytes
    experienced_at_unix_ms: int
    content: str
    context: dict[str, Any]
    source_path_ref: str
    audit: tuple[str, tuple[str, str] | None] | None


def prepare_entry(entry: M01Entry, port: CanonicalJsonPort, *, allow_segmented: bool = False) -> PreparedM01Entry:
    entry.validate()
    raw = canonical_bytes(entry.inline_snapshot, port)
    from mobile_memory_segments import MAX_LOGICAL_FIELD_BYTES, m01_budget_source, preflight_logical_bytes
    if allow_segmented and len(raw) > MAX_LOGICAL_FIELD_BYTES:
        preflight_logical_bytes(raw, field="final_standard_information_json",
            source=m01_budget_source(entry, raw), segmented=len(raw) > MAX_TEXT_BYTES)
    if len(raw) > (MAX_LOGICAL_FIELD_BYTES if allow_segmented else MAX_TEXT_BYTES):
        raise XingshiInvalidRequest()
    # Snapshot ownership ends at the source boundary; callers cannot mutate a
    # queued dict while a page is being atomically ingested.
    snapshot = json.loads(raw)
    evidence = json.loads(canonical_bytes(entry.source_evidence, port)) if entry.source_evidence is not None else None
    entry = M01Entry(entry.origin_m01_seq, entry.information_id, entry.final_hash, entry.journal_content_hash, snapshot, evidence)
    category = snapshot.get("category")
    if category not in _CATEGORIES:
        raise XingshiInvalidRequest()
    boundary = [snapshot[name] for name in ("received_at", "sent_at", "observed_at") if isinstance(snapshot.get(name), str)]
    if len(boundary) != 1:
        raise XingshiInvalidRequest()
    experienced = timestamp_millis(boundary[0])
    fragments: list[str] = []
    from mobile_information_journal import storage_policy
    excluded = storage_policy(entry.source_evidence).get("filtered_response_errors", [])
    for index, part in enumerate(snapshot["content"]):
        if index in excluded:
            continue
        if not isinstance(part, dict):
            raise XingshiInvalidRequest()
        kind = part.get("kind")
        fragment = None
        if kind == "text":
            fragment = part.get("text")
        elif kind == "attachment":
            value = part.get("filename") if isinstance(part.get("filename"), str) else part.get("media_type")
            fragment = f"[attachment:{value}]" if isinstance(value, str) else None
        elif kind == "mention":
            value = part.get("display_name_snapshot") if isinstance(part.get("display_name_snapshot"), str) else part.get("channel_account_id")
            fragment = f"[mention:{value}]" if isinstance(value, str) else None
        elif kind == "reference":
            value = part.get("reference_kind")
            fragment = part.get("excerpt") if isinstance(part.get("excerpt"), str) else f"[reference:{value}]" if isinstance(value, str) else None
        elif kind == "structured":
            value = part.get("content_type")
            fragment = f"[structured:{value}]" if isinstance(value, str) else None
        else:
            raise XingshiInvalidRequest()
        if isinstance(fragment, str) and fragment.strip():
            fragments.append(fragment)
    content = "\n".join(fragments) if fragments else f"[{snapshot.get('direction', 'unknown')}:{category}]"
    from mobile_information_journal import storage_policy
    if storage_policy(entry.source_evidence).get("tool_summary") is True:
        from mobile_memory_presentation import frozen_tool_summaries
        tool_zones = {"body_parts": snapshot["content"], "source_identity": {"source": {"runtime": snapshot.get("runtime")}}}
        content = "\n".join(item["summary"] for item in frozen_tool_summaries(tool_zones))
    content_bytes = content.encode("utf-8")
    if (not allow_segmented and len(content) > 65536
            or len(content_bytes) > (MAX_LOGICAL_FIELD_BYTES if allow_segmented else MAX_TEXT_BYTES)):
        if allow_segmented:
            preflight_logical_bytes(content_bytes, field="content",
                source=m01_budget_source(entry, raw), segmented=True)
        raise XingshiInvalidRequest("xingshi.formal_memory_content_invalid")
    context = {"schema_version": 1, "source": FORMAL_MEMORY_SOURCE, "origin_m01_seq": entry.origin_m01_seq,
               "information_id": entry.information_id, "final_hash": entry.final_hash,
               "category": category, "direction": snapshot.get("direction"), "boundary_at": boundary[0],
               **{key: snapshot.get(key) for key in ("experience_order", "path", "actor", "target", "audience", "runtime", "source_revision")}}
    return PreparedM01Entry(entry, raw, experienced, content, context,
                            "m01-path:" + canonical_hash(snapshot["path"], port), audit_source(snapshot))


def initial_closure(workspace_id: str, memory_id: str, entry: M01Entry,
                    zones: dict[str, Any], now: int, port: CanonicalJsonPort) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    checked_int(now, minimum=1)
    receipt = {"receipt_schema_version": 1, "canonical_memory_id": memory_id, "workspace_id": workspace_id,
               "origin_m01_seq": entry.origin_m01_seq, "information_id": entry.information_id,
               "final_hash": entry.final_hash, "journal_content_hash": entry.journal_content_hash,
               "received_at_unix_ms": now}
    receipt["receipt_sha256"] = hash_without_field(receipt, "receipt_sha256", port)
    organizer_input = {"input_schema_version": 1, "input_revision": now, "canonical_memory_id": memory_id,
                       "origin_m01_seq": entry.origin_m01_seq, "information_id": entry.information_id,
                       "final_hash": entry.final_hash, "journal_content_hash": entry.journal_content_hash,
                       "final_standard_information": entry.inline_snapshot, "zones": zones,
                       "renderer_version": INGEST_RENDERER_VERSION, "projection_version": PROJECTION_VERSION}
    organizer_input["input_sha256"] = hash_without_field(organizer_input, "input_sha256", port)
    revision = {"revision_schema_version": 1, "canonical_memory_id": memory_id, "revision": now,
                "organizer_input_revision": now, "organizer_input_sha256": organizer_input["input_sha256"],
                "zones_sha256": canonical_hash(zones, port), "created_at_unix_ms": now}
    return receipt, organizer_input, revision
