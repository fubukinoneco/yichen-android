"""Read-only human Xingshi projection, separate from model recall and task runs.

The PC business_query/business_get payloads are retained. This version-bound
adapter uses the existing SQLite business and maintained-memory owners; it does
not initialize a schema, start a model, or reinterpret a preview as evidence.
"""
from __future__ import annotations

import copy
import json
import re
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps

from mobile_storage_authority import MobileStorageAuthority
from xingshi_business_contracts import DATASETS as STORE_DATASETS, identifier
from xingshi_business_memory import MaintainedXingshiMemoryStore
from xingshi_contracts import (
    XingshiError, XingshiIntegrityError, XingshiInvalidRequest,
    XingshiNotFound, XingshiSourceConflict, canonical_bytes, checked_int,
    checked_text,
)
from xingshi_projection import public_timestamp, timestamp_millis, timezone_for_name
from mobile_memory_segments import logical_field_expression


MAX_SAFE_INTEGER = (1 << 53) - 1
MAX_RECORD_BYTES = 536_870_912
DEFAULT_READ_MATERIAL_BYTES = 8 * 1024 * 1024
MAX_READ_MATERIAL_BYTES = 32 * 1024 * 1024
_MEMORY_DATASETS = frozenset(("formal_memory", "formal_memory_dialogue"))
_BUSINESS_DATASETS = {
    "event_records": "events", "daily_events": "events",
    "cognition_records": "cognitions", "temporary_knowledge": "temporary_knowledge",
    "relationship_records": "relationships", "social_organizations": "organizations",
    "weekly_journals": "weekly_journals", "monthly_journals": "monthly_journals",
    "yearly_journals": "yearly_journals",
}
_HISTORY_DATASETS = {"cognition_revision_ledger": "cognition_revision_ledger"}
_INDEX_DATASETS = frozenset((
    "cognition_fast_map", "relationship_account_bindings",
    "relationship_person_edges", "social_organization_memberships",
))
_QUERY_DATASETS = _MEMORY_DATASETS | _BUSINESS_DATASETS.keys() | _INDEX_DATASETS | _HISTORY_DATASETS.keys()
_DETAIL_DATASETS = _MEMORY_DATASETS | _BUSINESS_DATASETS.keys()
_HUMAN_DETAIL_DATASETS = _DETAIL_DATASETS | _HISTORY_DATASETS.keys()
_QUERY_FIELDS = frozenset((
    "dataset", "query_text", "organization_id", "activity_scope",
    "limit", "offset", "max_output_bytes",
    "date_range", "content_view",
))
_GET_FIELDS = frozenset((
    "dataset", "record_id", "modified_at", "byte_offset", "max_output_bytes",
))
_SEARCH_FIELDS = {
    "events": ("summary", "notes"),
    "cognitions": ("content", "notes", "classification_basis", "short_summary", "domain", "action_hint", "tags"),
    "temporary_knowledge": ("content", "classification_basis", "notes", "tags"),
    "relationships": ("person_id", "objective_identity_attributes", "objective_relationships", "subjective_relationships", "long_term_summary", "temporary_notes"),
    "organizations": ("title", "organization_kind", "perception", "member_notes", "acquaintance_notes", "memo", "tags"),
    "weekly_journals": ("title", "content"),
    "monthly_journals": ("title", "content"),
    "yearly_journals": ("title", "content"),
    "cognition_revision_ledger": ("revision_id", "new_cognition_id", "all_old_refs", "operations",
                                  "model_judgment", "model_reasoning", "origin_run_id", "commit_id"),
}
_DIALOGUE_PREDICATE = """memory_type IN (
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
_MEMORY_TEXT_COLUMNS = (
    "content", "context_json", "source_refs_json", "final_standard_information_json",
    "path_json", "source_identity_json", "body_parts_json", "relations_json", "status_report_json",
)

# Human browsing only: body-bearing records and their exact complement.
_BODY_PREDICATE = """EXISTS(SELECT 1 FROM json_each(xingshi_memory_field(workspace_id,canonical_memory_id,origin_m01_seq,revision,'body_parts_json',body_parts_json)) AS part WHERE
    (json_extract(part.value,'$.kind')='text' AND trim(coalesce(json_extract(part.value,'$.text'),''))<>'') OR
    json_extract(part.value,'$.kind') IN ('attachment','mention','reference') OR
    (json_extract(part.value,'$.kind')='structured' AND (
      (json_extract(part.value,'$.content_type')='emoji' AND trim(coalesce(json_extract(part.value,'$.data.content'),''))<>'') OR
      (json_extract(part.value,'$.content_type') IN ('beichen.interaction.input_request','beichen.interaction.confirmation_request')
        AND trim(coalesce(json_extract(part.value,'$.data.prompt'),''))<>''))))"""


def _validate_date_range(value):
    if not isinstance(value, dict):
        raise XingshiInvalidRequest("mobile.memory_browser.invalid_date_range")
    if value == {"mode": "today"}:
        return
    if set(value) != {"mode", "start_date", "end_date"} or value["mode"] != "custom":
        raise XingshiInvalidRequest("mobile.memory_browser.invalid_date_range")
    try:
        dates = [date.fromisoformat(value[name]) for name in ("start_date", "end_date")]
        if any(value[name] != day.isoformat() for name, day in zip(("start_date", "end_date"), dates)):
            raise ValueError()
        if dates[0] > dates[1] or dates[0].year < 1970 or dates[1].year > 9998:
            raise ValueError()
    except (ValueError, TypeError, OverflowError) as error:
        raise XingshiInvalidRequest("mobile.memory_browser.invalid_date_range") from error


def _resolve_date_range(db, workspace_id, spec, *, now=None):
    if spec is None:
        return None
    row = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?", (workspace_id,)).fetchone()
    if row is None:
        raise XingshiIntegrityError("mobile.memory_browser.timezone_missing")
    zone = timezone_for_name(row["timezone_name"])
    today = (now or datetime.now(timezone.utc)).astimezone(zone).date()
    start = today if spec["mode"] == "today" else date.fromisoformat(spec["start_date"])
    end = today if spec["mode"] == "today" else date.fromisoformat(spec["end_date"])
    return {"mode": spec["mode"], "start_date": start.isoformat(), "end_date": end.isoformat(),
            "today_date": today.isoformat(), "timezone_name": row["timezone_name"],
            "experienced_from": int(datetime.combine(start, time.min, zone).timestamp() * 1000),
            "experienced_before": int(datetime.combine(end + timedelta(days=1), time.min, zone).timestamp() * 1000)}


def _human_memory_preview(record):
    fragments, preview_kind = [], "runtime"
    for part in record["body_parts"]:
        kind, value = part.get("kind"), None
        if kind == "text":
            value = part.get("text")
        elif kind == "attachment":
            value = part.get("filename")
            preview_kind = "attachment"
        elif kind == "mention":
            value = part.get("display_name_snapshot") or part.get("channel_account_id")
            preview_kind = "mention"
        elif kind == "reference":
            value = part.get("excerpt")
            preview_kind = "reference"
        elif kind == "structured":
            content_type = part.get("content_type")
            data = part.get("data") if isinstance(part.get("data"), dict) else {}
            if content_type == "emoji":
                value = data.get("content")
            elif content_type in {"beichen.interaction.input_request", "beichen.interaction.confirmation_request"}:
                value = data.get("prompt")
            elif content_type == "beichen.response.error":
                preview_kind = "response_error"
        if isinstance(value, str) and value.strip():
            fragments.append(value.strip())
    content = "\n".join(fragments)
    return {"content_preview": content[:512], "content_preview_truncated": len(content) > 512,
            "preview_kind": "body" if content else preview_kind,
            "sender_kind": record["source_identity"]["actor"].get("kind")}


def _payload(value, allowed, required):
    if not isinstance(value, dict) or set(value) - allowed or not required <= set(value):
        raise XingshiInvalidRequest("xingshi.formal.business.invalid_request")
    return copy.deepcopy(value)


def _query_request(payload):
    request = _payload(payload, _QUERY_FIELDS, {"dataset", "limit", "offset", "max_output_bytes"})
    dataset = request["dataset"]
    if not isinstance(dataset, str) or dataset not in _QUERY_DATASETS:
        raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
    if "date_range" in request or "content_view" in request:
        if dataset not in _MEMORY_DATASETS:
            raise XingshiInvalidRequest("mobile.memory_browser.filter_dataset_unavailable")
        if "date_range" in request:
            _validate_date_range(request["date_range"])
        if "content_view" in request and request["content_view"] not in ("body", "runtime"):
            raise XingshiInvalidRequest("mobile.memory_browser.invalid_content_view")
    limit = checked_int(request["limit"], minimum=1, maximum=100)
    offset = checked_int(request["offset"], maximum=MAX_SAFE_INTEGER)
    budget = checked_int(request["max_output_bytes"], minimum=1024, maximum=40960)
    if offset % limit:
        raise XingshiInvalidRequest("xingshi.formal.business.invalid_request")
    query_text = request.get("query_text")
    if query_text is not None:
        if not isinstance(query_text, str) or "\x00" in query_text:
            raise XingshiInvalidRequest()
        try:
            if len(query_text.encode("utf-8")) > 4096:
                raise XingshiInvalidRequest()
        except UnicodeError as error:
            raise XingshiInvalidRequest() from error
    organization_id = request.get("organization_id")
    if organization_id is not None:
        identifier(organization_id)
        if dataset != "social_organization_memberships":
            raise XingshiInvalidRequest()
    if request.get("activity_scope") is not None:
        raise XingshiInvalidRequest()
    return request, dataset, limit, offset, budget, query_text, organization_id


def _get_request(payload):
    request = _payload(payload, _GET_FIELDS, _GET_FIELDS)
    dataset = request["dataset"]
    if not isinstance(dataset, str) or dataset not in _HUMAN_DETAIL_DATASETS:
        raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
    record_id = checked_text(request["record_id"], max_bytes=256)
    if dataset not in _MEMORY_DATASETS:
        identifier(record_id)
    try:
        expected = timestamp_millis(request["modified_at"])
    except XingshiInvalidRequest as error:
        raise XingshiInvalidRequest("xingshi.formal.business.invalid_content_time") from error
    offset = checked_int(request["byte_offset"], maximum=MAX_RECORD_BYTES)
    budget = checked_int(request["max_output_bytes"], minimum=1024, maximum=32768)
    return request, dataset, record_id, expected, offset, budget


def _public_record(value):
    result = copy.deepcopy(value)
    result.pop("workspace_id", None)
    revisions = [result.pop(name) for name in ("revision", "cognition_revision", "updated_at_unix_ms")
                 if name in result]
    if revisions:
        for revision in revisions:
            checked_int(revision, minimum=1)
        result["modified_at"] = public_timestamp(max(revisions))
    for name in tuple(result):
        if name.endswith("_unix_ms"):
            base = name[:-8]
            public_name = base if base.endswith("_at") else base + "_at"
            value = result.pop(name)
            result[public_name] = None if value is None else public_timestamp(value)
    return result


def _preview(value, maximum):
    return value[:maximum] if isinstance(value, str) else value


def _person_label(value):
    from xingshi_self_identity import BEICHEN_SELF_PERSON_ID, SELF_DISPLAY_NAME

    attributes = value.get("objective_identity_attributes") or {}
    if value["person_id"] == BEICHEN_SELF_PERSON_ID:
        label = attributes.get("display_name")
        return label[:256] if isinstance(label, str) and label.strip() else SELF_DISPLAY_NAME
    for name in ("real_name", "name"):
        label = attributes.get(name)
        if isinstance(label, str) and label.strip():
            return label[:256]
    return value["person_id"]


def _human_metadata(value):
    version = value.get("revision", value.get("cognition_revision", value["updated_at_unix_ms"]))
    result = {"version": checked_int(version, minimum=1)}
    for name in ("origin_run_id", "origin_step_id", "origin_item_index", "commit_id",
                 "mutation_id", "mutation_origin_run_id", "mutation_origin_step_id"):
        if name in value:
            result[name] = _preview(value[name], 256)
    if "source_refs" in value:
        result["source_ref_count"] = len(value["source_refs"])
    return result


def _diagnostic(method):
    @wraps(method)
    def invoke(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except XingshiError as error:
            detail = str(error)
            if re.fullmatch(r"(?:mobile|xingshi)\.[a-z0-9_.]{1,160}", detail):
                error.code = detail
            raise
    return invoke


class MobileMemoryBrowser:
    """Trusted local human reader; construction never creates a database owner.

    Compose after host.ensure_business(), outside an identity guard, because
    business installation has its own lock order. Every read then pins the
    current native identity before acquiring the existing shared database lock.
    """

    query_datasets = tuple(sorted(_QUERY_DATASETS))
    get_datasets = tuple(sorted(_HUMAN_DETAIL_DATASETS))

    def __init__(self, identity, scope, business=None, *, memory_store=None,
                 max_read_material_bytes=DEFAULT_READ_MATERIAL_BYTES):
        scope.validate()
        self.max_read_material_bytes = checked_int(max_read_material_bytes, minimum=1024,
                                                   maximum=MAX_READ_MATERIAL_BYTES)
        memory = memory_store if memory_store is not None else getattr(business, "memory_store", None)
        if not isinstance(memory, MaintainedXingshiMemoryStore):
            raise XingshiIntegrityError("mobile.memory_browser.maintained_owner_required")
        if business is not None and (memory is not business.memory_store or memory.database is not business.database):
            raise XingshiIntegrityError("xingshi.formal.database_owner_mismatch")
        self.identity, self.scope, self.business = identity, scope, business
        self.memory, self.database = memory, memory.database
        self._canonical = memory._canonical
        self.available_query_datasets = self.query_datasets if business is not None else tuple(sorted(_MEMORY_DATASETS))
        self.available_get_datasets = self.get_datasets if business is not None else tuple(sorted(_MEMORY_DATASETS))
        self._authority = MobileStorageAuthority(identity, scope)
        with self._authority.authenticated_operation():
            self._authority.authorize(scope, action="xingshi.formal.human_browser.bind")

    @contextmanager
    def _read(self):
        with self._authority.authenticated_operation():
            self._authority.authorize(self.scope, action="xingshi.formal.human_browser.read")
            with self.database.transaction(write=False) as db:
                self.memory._binding(db, self.scope)
                yield db
                self._authority.authorize(self.scope, action="xingshi.formal.human_browser.read")
                self.memory._binding(db, self.scope)

    def request(self, operation, payload):
        self.validate_request(operation, payload)
        if operation in {"business_query", "xingshi.formal.business.query"}:
            return self.query(payload)
        if operation in {"business_get", "xingshi.formal.business.get"}:
            return self.get(payload)
        raise XingshiInvalidRequest("mobile.memory_browser.operation_unavailable")

    @classmethod
    @_diagnostic
    def validate_request(cls, operation, payload):
        """Pure validation before host/business installation; returns the dataset."""
        if not isinstance(operation, str):
            raise XingshiInvalidRequest("mobile.memory_browser.operation_unavailable")
        if operation in {"business_query", "xingshi.formal.business.query"}:
            return _query_request(payload)[1]
        if operation in {"business_get", "xingshi.formal.business.get"}:
            return _get_request(payload)[1]
        raise XingshiInvalidRequest("mobile.memory_browser.operation_unavailable")

    @_diagnostic
    def query(self, payload):
        request, dataset, limit, offset, budget, query_text, organization_id = _query_request(payload)
        if dataset not in self.available_query_datasets:
            raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
        with self._read() as db:
            date_range = _resolve_date_range(db, self.scope.workspace_id, request.get("date_range"))
            table, where, params, order, columns = self._query_plan(db, dataset, query_text, organization_id,
                date_range=date_range, content_view=request.get("content_view"))
            total = checked_int(db.execute(f"SELECT count(*) FROM {table} WHERE {where}", params).fetchone()[0],
                                maximum=MAX_SAFE_INTEGER)
            if (total == 0 and offset != 0) or (total > 0 and offset >= total):
                raise XingshiInvalidRequest("xingshi.formal.business_page_offset_out_of_range")
            rows = db.execute(f"SELECT {columns} FROM {table} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                              (*params, limit, offset)).fetchall()
            records = []
            for row in rows:
                record = self._listing(db, dataset, row, human=True)
                records.append(record)
                if len(canonical_bytes(records, self._canonical)) > budget:
                    raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            expected = min(total - offset, limit)
            if len(records) != expected:
                raise XingshiIntegrityError("mobile.memory_browser.page_incomplete")
            has_more = offset + expected < total
            result = {"dataset": dataset, "records": records, "limit": limit, "offset": offset,
                      "output_bytes": len(canonical_bytes(records, self._canonical)),
                      "total": total, "page_count": (total + limit - 1) // limit,
                      "page_size": expected, "has_more": has_more, "page_complete": True,
                      "next_offset": offset + expected if has_more else None, "truncated": has_more}
            if date_range is not None:
                result["date_range"] = date_range
            if len(canonical_bytes(result, self._canonical)) > budget:
                raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
        return result

    def _query_plan(self, db, dataset, query_text, organization_id, *, date_range=None, content_view=None):
        literal_query = (None if query_text is None else
            query_text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"))
        where, params = "workspace_id=?", [self.scope.workspace_id]
        if dataset in _MEMORY_DATASETS:
            high, _ = self.memory._verified_heads(db, self.scope.workspace_id)
            where += " AND origin_m01_seq<=?"
            params.append(high)
            if dataset == "formal_memory_dialogue":
                where += " AND " + _DIALOGUE_PREDICATE
            if date_range is not None:
                where += " AND experienced_at_unix_ms>=? AND experienced_at_unix_ms<?"
                params.extend((date_range["experienced_from"], date_range["experienced_before"]))
            if content_view is not None:
                where += " AND " + ("NOT " if content_view == "runtime" else "") + _BODY_PREDICATE
            if query_text is not None:
                search_columns = ("content", "memory_kind", "context_json")
                if content_view is not None:
                    search_columns += ("body_parts_json",)
                where += " AND (" + " OR ".join(f"xingshi_lower({logical_field_expression(name)}) LIKE ? ESCAPE '\\'"
                    for name in search_columns) + ")"
                params.extend(["%" + literal_query + "%"] * len(search_columns))
            return "formal_memory_records", where, params, "experienced_at_unix_ms,canonical_memory_id", "canonical_memory_id"
        if dataset in _BUSINESS_DATASETS or dataset in _HISTORY_DATASETS:
            native = _BUSINESS_DATASETS.get(dataset) or _HISTORY_DATASETS[dataset]
            table, key = STORE_DATASETS[native]
            fields = _SEARCH_FIELDS[native]
            if query_text is not None:
                where += " AND (" + " OR ".join(
                    f"xingshi_lower(coalesce(json_extract(record_json,'$.{name}'),'')) LIKE ? ESCAPE '\\'"
                    for name in fields) + ")"
                params.extend(["%" + literal_query + "%"] * len(fields))
            order = "revision DESC,revision_id" if dataset in _HISTORY_DATASETS else key
            return table, where, params, order, key
        table = dataset
        order = {"cognition_fast_map": "cognition_id", "relationship_account_bindings": "account_key",
                 "relationship_person_edges": "source_record_id,target_record_id",
                 "social_organization_memberships": "organization_id,person_record_id"}[dataset]
        if organization_id is not None:
            where += " AND organization_id=?"
            params.append(organization_id)
        if query_text is not None:
            if dataset == "relationship_account_bindings":
                fields = ("account_key", "account_value", "record_id", "person_id")
                where += " AND (" + " OR ".join(f"xingshi_lower({name}) LIKE ? ESCAPE '\\'" for name in fields) + ")"
                params.extend(["%" + literal_query + "%"] * len(fields))
            else:
                where += " AND xingshi_lower(record_json) LIKE ? ESCAPE '\\'"
                params.append("%" + literal_query + "%")
        # Large exact payloads are fetched only for the selected, bounded keys.
        return table, where, params, order, order

    def _memory_row(self, db, memory_id):
        # SQLite returns a scalar length, never the oversized source/proof JSON.
        expression = " + ".join(f"coalesce(length(CAST({name} AS BLOB)),0)" for name in _MEMORY_TEXT_COLUMNS)
        for table, field in (("formal_memory_source_receipts", "receipt_json"),
                             ("formal_memory_organizer_inputs", "organizer_input_json"),
                             ("formal_memory_revisions", "revision_json"),
                             ("xingshi_memory_maintenance_proofs", "proof_json")):
            expression += f" + (SELECT coalesce(sum(length(CAST({field} AS BLOB))),0) FROM {table} AS related WHERE related.workspace_id=memory.workspace_id AND related.canonical_memory_id=memory.canonical_memory_id)"
        expression += " + (SELECT coalesce(sum(byte_size),0) FROM formal_memory_segment_manifests AS segmented WHERE segmented.workspace_id=memory.workspace_id AND segmented.object_id=memory.canonical_memory_id)"
        size = db.execute(f"SELECT {expression} FROM formal_memory_records AS memory WHERE workspace_id=? AND canonical_memory_id=?",
                          (self.scope.workspace_id, memory_id)).fetchone()
        if size is None:
            raise XingshiIntegrityError()
        self._material_size(size[0])
        record = self.memory._read_verified(db, self.scope.workspace_id, memory_id)
        row = db.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?",
                         (self.scope.workspace_id, memory_id)).fetchone()
        if row is None:
            raise XingshiIntegrityError()
        return record, self.memory._storage_row(db, row)

    def _material_size(self, size):
        if size > self.max_read_material_bytes:
            raise XingshiInvalidRequest("mobile.memory_browser.read_material_exceeds_budget")

    def _preflight_json(self, db, table, names, keys):
        where = " AND ".join(name + "=?" for name in names)
        size = db.execute(f"SELECT length(CAST(record_json AS BLOB)) FROM {table} WHERE workspace_id=? AND {where}",
                          (self.scope.workspace_id, *keys)).fetchone()
        if size is not None:
            self._material_size(size[0])

    def _entity(self, db, native, record_id):
        table, key = STORE_DATASETS[native]
        self._preflight_json(db, table, (key,), (record_id,))
        return self.business._entity(db, self.scope, native, record_id)

    def _listing(self, db, dataset, key, *, human=False):
        if dataset in _MEMORY_DATASETS:
            record, row = self._memory_row(db, key[0])
            path, actor = record["path"], record["source_identity"]["actor"]
            label = actor.get("display_name_snapshot") or actor.get("channel_account_id")
            result = {"record_id": record["canonical_memory_id"], "read_dataset": "formal_memory",
                    "source_path_ref": row["memory_channel_scope_id"], "memory_kind": row["memory_kind"],
                    "content_preview": row["content"][:512], "content_preview_truncated": len(row["content"]) > 512,
                    "source_channel": (path["ingress_domain"] + " / " + path["stable_endpoint"])[:512],
                    "source_activity_scope": path["activity_scope"][:1024], "sender_label": _preview(label, 256),
                    "memory_type": record["memory_type"], "memory_status": record["memory_status"]["state"],
                    "importance": row["importance"], "is_core": bool(row["is_core"]),
                    "source_thread_id": row["source_thread_id"], "experienced_at": record["experienced_at"],
                    "origin_m01_seq": row["origin_m01_seq"], "origin_m01_information_id": row["origin_m01_information_id"],
                    "modified_at": public_timestamp(max(row["revision"], row["updated_at_unix_ms"]))}
            if human:
                result.update(_human_memory_preview(record))
            return result
        if dataset not in _BUSINESS_DATASETS and dataset not in _HISTORY_DATASETS:
            return self._index_listing(db, dataset, key, human=human)
        native = _BUSINESS_DATASETS.get(dataset) or _HISTORY_DATASETS[dataset]
        value = self._entity(db, native, key[0])
        if value is None:
            raise XingshiIntegrityError()
        result = {"record_id": key[0], "revision": value["revision"], "updated_at_unix_ms": value["updated_at_unix_ms"]}
        if native == "events":
            fields = ("summary", "score", "occurred_week", "start_memory_ref", "cutoff_date", "experienced_start_unix_ms", "experienced_end_unix_ms")
            result.update({name: _preview(value.get(name), 1024) for name in fields})
        elif native in {"cognitions", "temporary_knowledge"}:
            sizes = ({"content": 1024, "notes": 1024, "classification_basis": 512, "short_summary": 512,
                      "domain": 256, "action_hint": 512} if native == "cognitions"
                     else {"content": 512, "classification_basis": 512, "notes": 512})
            result.update({name: _preview(value.get(name), size) for name, size in sizes.items()})
            result.update(tags=value.get("tags"), source_ref_count=len(value.get("source_refs", [])),
                          created_at_unix_ms=value["created_at_unix_ms"])
            if native == "cognitions":
                result["score"] = value.get("score")
            else:
                result["recorded_at_unix_ms"] = value["recorded_at_unix_ms"]
        elif native == "organizations":
            result.update({name: value.get(name) for name in ("organization_kind", "title", "created_at_unix_ms")})
            result["perception"] = _preview(value.get("perception"), 512)
            result["member_count"] = db.execute("SELECT count(*) FROM social_organization_memberships WHERE workspace_id=? AND organization_id=?", (self.scope.workspace_id, key[0])).fetchone()[0]
        elif native == "relationships":
            self.business._check_accounts(db, self.scope, value)
            result.update({name: value.get(name) for name in ("person_id", "objective_identity_attributes", "permission_group_id", "occurred_week")})
            result["beichen_relationship"] = {
                name: sorted(value.get(name) or [], key=lambda item: canonical_bytes(item, self._canonical))[:8]
                for name in ("objective_relationships", "subjective_relationships")}
            result["beichen_relationship"]["subjective_affinity"] = value.get("subjective_affinity")
            result["long_term_summary"] = _preview(value.get("long_term_summary"), 512)
            result["outgoing_person_relationship_count"] = len(value.get("person_relationships") or [])
            result["organization_count"] = db.execute("SELECT count(*) FROM social_organization_memberships WHERE workspace_id=? AND person_record_id=?", (self.scope.workspace_id, key[0])).fetchone()[0]
            if human:
                result["person_label"] = _person_label(value)
        elif native == "cognition_revision_ledger":
            result.update({name: value.get(name) for name in ("revision_id", "new_cognition_id", "created_at_unix_ms")})
            result["model_judgment"] = _preview(value.get("model_judgment"), 128)
            result["model_reasoning_summary"] = _preview(value.get("model_reasoning"), 512)
            result["old_ref_count"] = len(value["all_old_refs"])
            result["operation_kinds"] = sorted({operation["kind"] for operation in value["operations"]})
        else:
            result.update({name: value.get(name) for name in ("title", "period_start", "period_end")})
            result["content"] = _preview(value["content"], 1024)
        if human:
            result.update(_human_metadata(value))
        return _public_record(result)

    def _indexed_json(self, db, table, names, keys):
        self._preflight_json(db, table, names, keys)
        where = " AND ".join(name + "=?" for name in names)
        row = db.execute(f"SELECT * FROM {table} WHERE workspace_id=? AND {where}",
                         (self.scope.workspace_id, *keys)).fetchone()
        if row is None:
            raise XingshiIntegrityError()
        value = json.loads(row["record_json"])
        if value.get("workspace_id") != self.scope.workspace_id or any(value.get(name) != key for name, key in zip(names, keys)):
            raise XingshiIntegrityError("mobile.memory_browser.index_mismatch")
        return row, value

    def _index_listing(self, db, dataset, key, *, human=False):
        if dataset == "cognition_fast_map":
            row, value = self._indexed_json(db, dataset, ("cognition_id",), tuple(key))
            current = self._entity(db, "cognitions", key[0])
            if current is None or value.get("cognition_revision") != row["cognition_revision"] or row["cognition_revision"] != current["revision"]:
                raise XingshiIntegrityError("mobile.memory_browser.cognition_projection_mismatch")
            value = {name: current.get(name) for name in ("cognition_id", "short_summary", "tags", "domain", "action_hint", "revision", "updated_at_unix_ms")}
            value["short_summary"] = _preview(value["short_summary"], 1024)
            if human:
                value.update(_human_metadata(current))
            return _public_record(value)
        if dataset == "relationship_account_bindings":
            row = db.execute("SELECT * FROM relationship_account_bindings WHERE workspace_id=? AND account_key=?", (self.scope.workspace_id, key[0])).fetchone()
            person = self._entity(db, "relationships", row["record_id"])
            if person is None:
                raise XingshiIntegrityError("mobile.memory_browser.account_owner_missing")
            self.business._check_accounts(db, self.scope, person)
            result = {"record_id": row["account_key"], "account_key": row["account_key"],
                "account_value": row["account_value"], "relationship_record_id": row["record_id"],
                "person_id": row["person_id"], "created_at_unix_ms": row["created_at_unix_ms"],
                "updated_at_unix_ms": row["updated_at_unix_ms"], "derived": True}
            if human:
                result.update(_human_metadata(dict(row)), person_label=_person_label(person))
            return _public_record(result)
        names = (("source_record_id", "target_record_id") if dataset == "relationship_person_edges"
                 else ("organization_id", "person_record_id"))
        _, value = self._indexed_json(db, dataset, names, tuple(key))
        if dataset == "relationship_person_edges":
            source = self._entity(db, "relationships", key[0])
            target = self._entity(db, "relationships", key[1])
            if source is None or target is None:
                raise XingshiIntegrityError("mobile.memory_browser.edge_owner_missing")
            value.update(record_id="relationship_edge:" + key[0] + ":" + key[1],
                         source_person_id=source["person_id"], target_person_id=target["person_id"])
            if human:
                value.update(source_person_label=_person_label(source), target_person_label=_person_label(target))
        else:
            organization = self._entity(db, "organizations", key[0])
            person = self._entity(db, "relationships", key[1])
            if organization is None or person is None:
                raise XingshiIntegrityError("mobile.memory_browser.membership_owner_missing")
            value.update(record_id="membership:" + key[0] + ":" + key[1],
                         organization_title=organization["title"], person_id=person["person_id"],
                         objective_identity_attributes=person["objective_identity_attributes"])
            if human:
                value["person_label"] = _person_label(person)
            value["notes"] = _preview(value.get("notes"), 1024)
            other = []
            for row in db.execute("SELECT organization_id FROM social_organization_memberships WHERE workspace_id=? AND person_record_id=? AND organization_id<>? ORDER BY organization_id", (self.scope.workspace_id, key[1], key[0])):
                group = self._entity(db, "organizations", row[0])
                if group is None:
                    raise XingshiIntegrityError()
                _, membership = self._indexed_json(db, dataset, ("organization_id", "person_record_id"), (row[0], key[1]))
                other.append({"organization_id": row[0], "title": group["title"], "relation_label": membership["relation_label"]})
                if len(canonical_bytes(other, self._canonical)) > 40960:
                    raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            value["other_organizations"] = sorted(other, key=lambda item: (item["title"], item["organization_id"]))
        if human:
            value.update(_human_metadata(value))
        return _public_record(value)

    @_diagnostic
    def get(self, payload):
        request, dataset, record_id, expected, offset, budget = _get_request(payload)
        if dataset not in self.available_get_datasets:
            raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
        with self._read() as db:
            if dataset in _MEMORY_DATASETS:
                self.memory._verified_heads(db, self.scope.workspace_id)
                identities = db.execute("SELECT canonical_memory_id FROM formal_memory_identity_registry WHERE workspace_id=? AND canonical_memory_id=? UNION SELECT canonical_memory_id FROM formal_memory_identity_aliases WHERE workspace_id=? AND alias_id=? LIMIT 2", (self.scope.workspace_id, record_id, self.scope.workspace_id, record_id)).fetchall()
                if not identities:
                    raise XingshiNotFound()
                if len(identities) != 1:
                    raise XingshiIntegrityError()
                record, row = self._memory_row(db, identities[0][0])
                actual = max(row["revision"], row["updated_at_unix_ms"])
                value = self._memory_detail(record, row, db)
                dataset = "formal_memory"
            else:
                native = _BUSINESS_DATASETS.get(dataset) or _HISTORY_DATASETS[dataset]
                value = self._entity(db, native, record_id)
                if value is None:
                    raise XingshiNotFound()
                actual = max(value["revision"], value["updated_at_unix_ms"])
                if dataset == "relationship_records":
                    self.business._check_accounts(db, self.scope, value)
                value = _public_record({**value, "record_id": record_id})
            if actual != expected:
                raise XingshiSourceConflict("xingshi.formal.business.modified_at_conflict")
            raw = canonical_bytes(value, self._canonical)
            self._material_size(len(raw))
            if len(raw) > MAX_RECORD_BYTES:
                raise XingshiInvalidRequest("mobile.memory_browser.record_exceeds_read_limit")
            if offset >= len(raw) or raw[offset] & 0xC0 == 0x80:
                raise XingshiInvalidRequest("xingshi.formal.business.invalid_utf8_offset")
            end = min(len(raw), offset + budget)
            while end < len(raw) and raw[end] & 0xC0 == 0x80:
                end -= 1
            chunk = raw[offset:end]
            if not chunk:
                raise XingshiInvalidRequest()
            result = {"dataset": dataset, "record_id": record_id, "modified_at": request["modified_at"],
                      "byte_offset": offset, "chunk_text": chunk.decode("utf-8"), "chunk_bytes": len(chunk),
                      "total_bytes": len(raw), "next_offset": end if end < len(raw) else None}
        return result

    def _memory_detail(self, record, row, db):
        return {"record_id": record["canonical_memory_id"], "source_path_ref": row["memory_channel_scope_id"],
                "experienced_at": record["experienced_at"], "memory_kind": row["memory_kind"], "content": row["content"],
                "context": json.loads(row["context_json"]), "source_refs": json.loads(row["source_refs_json"]),
                "importance": row["importance"], "is_core": bool(row["is_core"]),
                "source_thread_id": row["source_thread_id"], "source_run_id": row["source_run_id"], "source_event_id": row["source_event_id"],
                "origin_m01_seq": row["origin_m01_seq"], "origin_m01_information_id": row["origin_m01_information_id"],
                "origin_m01_final_hash": row["origin_m01_final_hash"], "origin_m01_journal_content_hash": row["origin_m01_journal_content_hash"],
                "final_standard_information": self.memory._log_snapshot(db, row),
                "created_at": public_timestamp(row["created_at_unix_ms"]),
                "modified_at": public_timestamp(max(row["revision"], row["updated_at_unix_ms"])),
                **{name: record[name] for name in ("canonical_memory_id", "zone_schema_version", "path", "memory_type", "source_identity", "body_parts", "relations", "memory_status")}}
