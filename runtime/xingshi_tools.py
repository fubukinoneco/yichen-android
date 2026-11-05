"""Native-host compatible formal-memory tools, using the original gateway.

No cognition/event/organization dataset is advertised before its storage chain
exists. The caller must hold the native authenticated_operation boundary across
scope resolution AND this entire request, not just cache a once-valid scope.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from typing import Any, Iterable

from core.beichen_hub.capabilities.provider import CapabilityRegistration
from core.beichen_hub.capabilities.yichen_gateway import (
    MAX_XINGSHI_LEDGER_RECORD_BYTES, XINGSHI_BUSINESS_GET_OPERATION,
    XINGSHI_BUSINESS_QUERY_OPERATION, _is_xingshi_modified_at,
)
from xingshi_contracts import (
    AuthenticatedXingshiScope, MAX_I64, XingshiIntegrityError, XingshiInvalidRequest,
    XingshiNotFound, XingshiSourceConflict, canonical_bytes, checked_int, checked_text,
)
from xingshi_projection import public_timestamp, timestamp_millis
from xingshi_sqlite import XingshiMemoryStore
from mobile_memory_segments import logical_field_expression

DATASETS = ("formal_memory", "formal_memory_dialogue")


def only_formal_memory_registrations(registrations: Iterable[CapabilityRegistration]) -> tuple[CapabilityRegistration, ...]:
    result = []
    for registration in registrations:
        definition = registration.definition
        if definition.capability_id not in {"beichen.xingshi.query_business", "beichen.xingshi.get_business"}:
            continue
        input_schema, output_schema = copy.deepcopy(definition.input_schema), copy.deepcopy(definition.output_schema)
        input_schema["properties"]["dataset"]["enum"] = list(DATASETS)
        if "dataset" in output_schema.get("properties", {}):
            output_schema["properties"]["dataset"]["enum"] = list(DATASETS)
        if definition.capability_id == "beichen.xingshi.query_business":
            description = (
                "Query the current authenticated workspace's formal memory. Use formal_memory_dialogue for dialogue-only recall. "
                "The first page pins the M01 admission high watermark; follow next_cursor from newest to oldest with the same "
                "dataset/query_text and offset=0. Omit cursor to refresh. Use read_dataset, record_id and modified_at for an exact read. "
                "This is deliberate memory research: formal_memory includes ordinary thought/tool records even when their details "
                "are omitted from automatic context; dialogue-only recall excludes those categories."
            )
        else:
            description = (
                "Read one current authenticated workspace formal-memory record in exact UTF-8 chunks. "
                "Use the query's read_dataset, record_id and modified_at; follow next_offset until null. "
                "formal_memory_dialogue maps to formal_memory. Ordinary body/reasoning remains complete in this version-bound read. "
                "Legacy tool records retain their prior shape; newly admitted tool records contain observed summaries and a log-only "
                "source pointer, not the raw payload. Typed user-delivery errors likewise stay in source logs, not the memory body. "
                "A log pointer does not grant source-log access. Operational lifecycle/delivery-failure "
                "and formal-process audit records remain excluded, with no intent override."
            )
        result.append(replace(registration, definition=definition.model_copy(update={
            "input_schema": input_schema, "output_schema": output_schema, "description": description,
        })))
    return tuple(result)


class SqliteXingshiToolAdapter:
    def __init__(self, store: XingshiMemoryStore) -> None:
        self._store = store

    def request(self, scope: AuthenticatedXingshiScope, operation: str,
                payload: dict[str, Any]) -> dict[str, Any]:
        if operation == XINGSHI_BUSINESS_QUERY_OPERATION:
            return self.query_business(scope, payload)
        if operation == XINGSHI_BUSINESS_GET_OPERATION:
            return self.get_business(scope, payload)
        raise XingshiInvalidRequest("xingshi.formal.android_operation_unavailable")

    @staticmethod
    def _cursor(value: Any, scope: AuthenticatedXingshiScope, dataset: str,
                query_text: str | None) -> dict[str, Any] | None:
        if value is None:
            return None
        if not isinstance(value, str) or not 1 <= len(value.encode("utf-8")) <= 32768:
            raise XingshiInvalidRequest("xingshi.formal_memory.invalid_recall_cursor")
        def strict_object(pairs):
            result = {}
            for key, item in pairs:
                if key in result:
                    raise XingshiInvalidRequest("xingshi.formal_memory.invalid_recall_cursor")
                result[key] = item
            return result
        try:
            cursor = json.loads(value, object_pairs_hook=strict_object)
        except (ValueError, TypeError) as exc:
            raise XingshiInvalidRequest("xingshi.formal_memory.invalid_recall_cursor") from exc
        if (not isinstance(cursor, dict) or set(cursor) != {"version", "workspace_id", "dataset", "query_text", "high_watermark", "before_seq"}
                or type(cursor["version"]) is not int or cursor["version"] != 1
                or cursor["workspace_id"] != scope.workspace_id or cursor["dataset"] != dataset
                or cursor["query_text"] != query_text):
            raise XingshiInvalidRequest("xingshi.formal_memory.invalid_recall_cursor")
        checked_int(cursor["high_watermark"])
        checked_int(cursor["before_seq"], minimum=1, maximum=cursor["high_watermark"])
        return cursor

    def query_business(self, scope: AuthenticatedXingshiScope,
                       payload: dict[str, Any]) -> dict[str, Any]:
        self._store._authorize(scope, "formal_memory.query")
        if not isinstance(payload, dict) or set(payload) - {"dataset", "query_text", "cursor", "limit", "offset", "max_output_bytes"}:
            raise XingshiInvalidRequest()
        dataset = payload.get("dataset")
        if dataset not in DATASETS:
            raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
        query_text = payload.get("query_text")
        if query_text == "":
            query_text = None
        if query_text is not None:
            if not isinstance(query_text, str) or len(query_text) > 4096:
                raise XingshiInvalidRequest()
            query_text.encode("utf-8")
        limit = checked_int(payload.get("limit", 20), minimum=1, maximum=50)
        if checked_int(payload.get("offset", 0), maximum=10000) != 0:
            raise XingshiInvalidRequest("xingshi.formal_memory.recall_requires_cursor_not_offset")
        budget = checked_int(payload.get("max_output_bytes", 24576), minimum=1024, maximum=40960)
        position = self._cursor(payload.get("cursor"), scope, dataset, query_text)
        records = []
        with self._store.database.transaction(write=False) as connection:
            self._store._binding(connection, scope)
            current_high, _ = self._store._verified_heads(connection, scope.workspace_id)
            high = current_high if position is None else position["high_watermark"]
            if high > current_high:
                raise XingshiSourceConflict("xingshi.formal_memory.recall_snapshot_unavailable")
            where = "workspace_id=? AND is_model_visible=1 AND origin_m01_seq<=?"
            values: list[Any] = [scope.workspace_id, high]
            if position is not None:
                where += " AND origin_m01_seq<?"
                values.append(position["before_seq"])
            if dataset == "formal_memory_dialogue":
                where += """ AND memory_type IN (
                    'inbound.human_message','outbound.human_message','internal.human_message',
                    'inbound.beichen_expression','outbound.beichen_expression','internal.beichen_expression',
                    'inbound.interaction_response','outbound.interaction_response','internal.interaction_response')
                    AND EXISTS(SELECT 1 FROM json_each(xingshi_memory_field(workspace_id,canonical_memory_id,origin_m01_seq,revision,'body_parts_json',body_parts_json)) AS part WHERE
                        (json_extract(part.value,'$.kind')='text' AND trim(coalesce(json_extract(part.value,'$.text'),''))<>'') OR
                        (json_extract(part.value,'$.kind')='attachment' AND trim(coalesce(json_extract(part.value,'$.durable_reference'),''))<>'') OR
                        (json_extract(part.value,'$.kind')='mention' AND trim(coalesce(json_extract(part.value,'$.channel_account_id'),''))<>'') OR
                        (json_extract(part.value,'$.kind')='reference' AND trim(coalesce(json_extract(part.value,'$.reference_id'),''))<>'') OR
                        (json_extract(part.value,'$.kind')='structured' AND json_extract(part.value,'$.content_type')='emoji'
                            AND trim(coalesce(json_extract(part.value,'$.data.content'),''))<>''))"""
            if query_text is not None:
                where += " AND (" + " OR ".join(f"xingshi_lower({logical_field_expression(field)}) LIKE ? ESCAPE '\\'" for field in ("content", "memory_kind", "context_json")) + ")"
                literal = query_text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                values.extend(["%" + literal + "%"] * 3)
            authority = self._store._process_eligibility(connection, scope)
            keys, scan_before = [], None
            while len(keys) <= limit:
                scan_where = where + (" AND origin_m01_seq<?" if scan_before is not None else "")
                scan_values = [*values, scan_before] if scan_before is not None else values
                batch = connection.execute(f"SELECT canonical_memory_id,origin_m01_seq FROM formal_memory_records WHERE {scan_where} ORDER BY origin_m01_seq DESC LIMIT ?", (*scan_values, limit + 1)).fetchall()
                for key in batch:
                    if authority.source_eligible(key["canonical_memory_id"]):
                        keys.append(key)
                        if len(keys) > limit:
                            break
                if len(keys) > limit or len(batch) < limit + 1:
                    break
                scan_before = batch[-1]["origin_m01_seq"]
            for key in keys[:limit]:
                record = authority.read_verified(key["canonical_memory_id"])
                row = connection.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, key["canonical_memory_id"])).fetchone()
                row = self._store._storage_row(connection, row)
                actor, path = record["source_identity"]["actor"], record["path"]
                label = actor.get("display_name_snapshot") or actor.get("channel_account_id")
                if not isinstance(label, str):
                    label = None
                records.append({
                    "record_id": record["record_id"], "read_dataset": "formal_memory", "memory_kind": row["memory_kind"],
                    "content_preview": row["content"][:512], "content_preview_truncated": len(row["content"]) > 512,
                    "source_channel": (path["ingress_domain"] + " / " + path["stable_endpoint"])[:512],
                    "source_activity_scope": path["activity_scope"][:1024], "sender_label": label[:256] if label is not None else None,
                    "memory_type": record["memory_type"], "memory_status": record["memory_status"]["state"],
                    "importance": row["importance"], "is_core": bool(row["is_core"]), "source_thread_id": row["source_thread_id"],
                    "experienced_at": record["experienced_at"], "origin_m01_seq": row["origin_m01_seq"], "modified_at": record["modified_at"],
                })
        selected = []
        output_bytes = 2
        for record in records:
            trial = output_bytes + len(canonical_bytes(record, self._store._canonical)) + int(bool(selected))
            if trial > budget:
                break
            selected.append(record)
            output_bytes = trial
        if not selected and keys:
            raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
        while True:
            truncated = len(selected) < len(keys)
            cursor = None
            if truncated:
                if not selected:
                    raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
                # This is the ORIGINAL opaque cursor schema and insertion order.
                cursor = json.dumps({"version": 1, "workspace_id": scope.workspace_id, "dataset": dataset,
                                     "query_text": query_text, "high_watermark": high,
                                     "before_seq": selected[-1]["origin_m01_seq"]}, ensure_ascii=False, separators=(",", ":"))
            result = {"dataset": dataset, "records": selected, "limit": limit, "offset": 0, "next_offset": None,
                      "output_bytes": len(canonical_bytes(selected, self._store._canonical)), "truncated": truncated,
                      "next_cursor": cursor, "snapshot_high_watermark": high, "restore_error_count": 0}
            # Same original reserve for the gateway's model-facing guidance.
            if len(canonical_bytes(result, self._store._canonical)) <= budget - 256:
                return result
            if len(selected) <= 1:
                raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            selected.pop()

    def get_business(self, scope: AuthenticatedXingshiScope,
                     payload: dict[str, Any]) -> dict[str, Any]:
        self._store._authorize(scope, "formal_memory.read")
        if not isinstance(payload, dict) or set(payload) - {"dataset", "record_id", "modified_at", "byte_offset", "max_output_bytes"}:
            raise XingshiInvalidRequest()
        dataset = payload.get("dataset")
        if dataset not in DATASETS:
            raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
        dataset = "formal_memory"
        requested_id = checked_text(payload.get("record_id"), max_bytes=256)
        modified_at = payload.get("modified_at")
        if not _is_xingshi_modified_at(modified_at):
            raise XingshiInvalidRequest("xingshi.formal.business.invalid_content_time")
        expected_revision = timestamp_millis(modified_at)
        byte_offset = checked_int(payload.get("byte_offset", 0), maximum=MAX_XINGSHI_LEDGER_RECORD_BYTES)
        budget = checked_int(payload.get("max_output_bytes", 8192), minimum=1024, maximum=32768)
        with self._store.database.transaction(write=False) as connection:
            self._store._binding(connection, scope)
            self._store._verified_heads(connection, scope.workspace_id)
            identities = connection.execute("SELECT canonical_memory_id FROM formal_memory_identity_registry WHERE workspace_id=? AND canonical_memory_id=? UNION SELECT canonical_memory_id FROM formal_memory_identity_aliases WHERE workspace_id=? AND alias_id=? LIMIT 2", (scope.workspace_id, requested_id, scope.workspace_id, requested_id)).fetchall()
            if not identities:
                raise XingshiNotFound()
            if len(identities) != 1:
                raise XingshiIntegrityError()
            memory_id = identities[0][0]
            row = connection.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, memory_id)).fetchone()
            if row is None:
                raise XingshiIntegrityError()
            if expected_revision != max(row["revision"], row["updated_at_unix_ms"]):
                raise XingshiSourceConflict("xingshi.formal.business.modified_at_conflict")
            authority = self._store._process_eligibility(connection, scope)
            record = authority.read_verified(memory_id)
            if not row["is_model_visible"] or not authority.process_eligible(record):
                raise XingshiNotFound("xingshi.formal_memory.operational_record_excluded")
            row = self._store._storage_row(connection, row)
            value = {
                "record_id": memory_id, "source_path_ref": row["memory_channel_scope_id"],
                "experienced_at": record["experienced_at"], "memory_kind": row["memory_kind"], "content": row["content"],
                "context": json.loads(row["context_json"]), "source_refs": json.loads(row["source_refs_json"]),
                "importance": row["importance"], "is_core": bool(row["is_core"]),
                "source_thread_id": row["source_thread_id"], "source_run_id": row["source_run_id"], "source_event_id": row["source_event_id"],
                "origin_m01_seq": row["origin_m01_seq"], "origin_m01_information_id": row["origin_m01_information_id"],
                "origin_m01_final_hash": row["origin_m01_final_hash"], "origin_m01_journal_content_hash": row["origin_m01_journal_content_hash"],
                "final_standard_information": self._store._log_snapshot(connection, row),
                "created_at": public_timestamp(row["created_at_unix_ms"]), "modified_at": record["modified_at"],
                **{name: record[name] for name in ("canonical_memory_id", "zone_schema_version", "path", "memory_type", "source_identity", "body_parts", "relations", "memory_status")},
            }
            raw = canonical_bytes(value, self._store._canonical)
        if not 0 <= byte_offset < len(raw) or byte_offset and raw[byte_offset] & 0xC0 == 0x80:
            raise XingshiInvalidRequest("xingshi.formal.business.invalid_utf8_offset")
        end = min(len(raw), byte_offset + budget)
        while end < len(raw) and raw[end] & 0xC0 == 0x80:
            end -= 1
        chunk = raw[byte_offset:end]
        if not chunk:
            raise XingshiInvalidRequest()
        from mobile_tool_result_budget import bounded_model_chunk
        return bounded_model_chunk({"dataset": dataset, "record_id": requested_id, "modified_at": modified_at,
                "byte_offset": byte_offset, "chunk_text": chunk.decode("utf-8"), "chunk_bytes": len(chunk),
                "total_bytes": len(raw), "next_offset": end if end < len(raw) else None,
                "chunk_sha256": hashlib.sha256(chunk).hexdigest(), "record_sha256": hashlib.sha256(raw).hexdigest()})
