"""Original read tools over the fixed, native-attested DATA namespaces.

M01 sequences are source-local. Model recall visits one source per page, using
that source's original descending cursor; it is not a global chronology.
Human pages retain the original browser's time/key order. Exact IDs must have
one owner, because the unchanged model gateway has no source-selector field.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
from dataclasses import replace
import hashlib
import json

from core.beichen_hub.capabilities.yichen_gateway import (
    XINGSHI_BUSINESS_GET_OPERATION, XINGSHI_BUSINESS_QUERY_OPERATION,
)
from mobile_cognition_tools import GET_DATASETS, QUERY_DATASETS, SqliteCognitionToolAdapter
from mobile_memory_browser import (
    DEFAULT_READ_MATERIAL_BYTES, MAX_SAFE_INTEGER, MobileMemoryBrowser,
    _BUSINESS_DATASETS, _HISTORY_DATASETS, _MEMORY_DATASETS, _diagnostic,
    _get_request, _payload, _query_request, _resolve_date_range,
)
from xingshi_contracts import (
    XingshiAccessDenied, XingshiIntegrityError, XingshiInvalidRequest,
    XingshiNotFound, XingshiSourceConflict, canonical_bytes, checked_int, checked_text,
)
from xingshi_business_contracts import identifier
from xingshi_self_identity import BEICHEN_SELF_PERSON_ID
from xingshi_tools import SqliteXingshiToolAdapter


def namespace_tool_registrations(registrations):
    """Change descriptions only; retain the original schemas, handlers and guards."""
    descriptions = {
        "beichen.xingshi.query_business": (
            "Query verified DATA sources under the current installation's authority. "
            "formal_memory/formal_memory_dialogue return one source per page: current-write first, "
            "then certificate historical order, each with its original M01 sequence descending. "
            "source_workspace_id/source_scope_id identify record provenance; sequences and snapshot_high_watermark "
            "are source-local, not global time or sequence. Follow next_cursor unchanged with the same "
            "dataset/query_text and offset=0; omit cursor to refresh. query_text is one literal substring. "
            "Other datasets retain original key ordering and next_offset. Use read_dataset/record_id/modified_at "
            "for exact reads; duplicate raw IDs across sources are ambiguous, not implicitly selected. "
            "Operational lifecycle/delivery-failure records are excluded from model recall."
        ),
        "beichen.xingshi.get_business": (
            "Read one exact business record in original UTF-8 chunks under current-installation authority. "
            "Use the query's read_dataset, unchanged record_id and modified_at; follow next_offset until null. "
            "The raw ID must have one owner across verified DATA sources; collisions fail explicitly. "
            "formal_memory_dialogue maps to formal_memory. Original record IDs, paths and content are not rewritten. "
            "Operational lifecycle/delivery-failure records are excluded from model recall."
        ),
        "beichen.xingshi.get_cognition": (
            "Read an exact cognition in original UTF-8 chunks using cognition_id and modified_at; "
            "follow next_offset until null. Ordinary Runs resolve a unique source owner among verified DATA scopes; "
            "duplicate raw IDs fail explicitly. Formal task-bound Runs retain their exact bound DATA source. "
            "The current installation, not a historical source, owns authorization."
        ),
        "beichen.xingshi.audit_cognition": (
            "Query or read the original cognition revision ledger for a concrete audit reason. "
            "The original selectors must match at most one verified DATA source; ambiguous source ownership fails. "
            "Query pages retain original created-time ordering and numeric next_offset; exact reads retain UTF-8 chunks. "
            "Formal task-bound Runs stay on their exact bound DATA source. Historical DATA never supplies native authority."
        ),
    }
    return tuple(replace(item, definition=item.definition.model_copy(update={"description": descriptions[item.definition.capability_id]}))
        if item.definition.capability_id in descriptions else item for item in registrations)


class _NamespaceHumanBrowser(MobileMemoryBrowser):
    """Only the authority binding differs from the original human browser."""

    def __init__(self, owner, scope, business=None):
        self.owner, self.identity, self.scope = owner, owner.host.identity, scope
        self.business, self.memory = business, owner.host.memory
        self.database, self._canonical = self.memory.database, self.memory._canonical
        self.max_read_material_bytes = DEFAULT_READ_MATERIAL_BYTES
        self.available_query_datasets = (self.query_datasets if business is not None
                                         else tuple(sorted(_MEMORY_DATASETS)))
        self.available_get_datasets = (self.get_datasets if business is not None
                                       else tuple(sorted(_MEMORY_DATASETS)))

    @contextmanager
    def _read(self):
        with self.owner._read_all((self.scope,), human=True) as db:
            yield db


class MobileXingshiNamespaceTools:
    """A read-only adapter, not an identity, execution, or permission owner.

    Call prepare() before acquiring an identity guard for model business reads.
    It invokes the host's existing lazy DATA facets without reversing its lock
    order. Human reads perform their own preparation outside the native guard.
    """

    def __init__(self, host):
        from mobile_formal_host import MobileFormalHost
        from mobile_xingshi_namespace import MobileXingshiNamespaceRegistry, NamespaceMemoryStore
        registry = getattr(host, "namespace_registry", None)
        if (not isinstance(host, MobileFormalHost)
                or type(registry) is not MobileXingshiNamespaceRegistry
                or registry.identity is not host.identity or registry.target_scope != host.scope
                or type(host.memory) is not NamespaceMemoryStore or host.memory.registry is not registry):
            raise XingshiAccessDenied("mobile.xingshi_restore.tool_binding_invalid")
        self.host, self.registry = host, registry
        self.database, self.memory = host.database, host.memory
        self._canonical = self.memory._canonical
        self._memory_tools = SqliteXingshiToolAdapter(self.memory)
        self._scopes()

    def _scopes(self):
        if self.host._closed:
            raise XingshiAccessDenied("mobile.xingshi_restore.tool_owner_unavailable")
        self.registry.require_active()
        indexed = {(scope.workspace_id, scope.source_scope_id): scope for scope in self.registry.scopes}
        binding = self.registry.binding
        keys = [(binding["write_workspace_id"], binding["target_source_scope_id"])]
        keys.extend((item["workspace_id"], item["source_scope_id"]) for item in binding["historical_scopes"])
        if len(set(keys)) != len(keys) or set(keys) != set(indexed):
            raise XingshiIntegrityError("mobile.xingshi_restore.tool_scope_binding_invalid")
        return tuple(indexed[key] for key in keys)

    def _source(self, workspace):
        checked_text(workspace, max_bytes=160)
        matches = [scope for scope in self._scopes() if scope.workspace_id == workspace]
        if len(matches) != 1:
            raise XingshiAccessDenied("mobile.xingshi_restore.data_scope_not_owned")
        return matches[0]

    def _business(self, scope):
        business = self.host.cognition_view(scope)._business_store
        if business is None or business.database is not self.database or business.memory_store is not self.memory:
            raise XingshiAccessDenied("mobile.formal_host.business_unavailable")
        return business

    def _prepare_scopes(self, scopes):
        for scope in scopes:
            self.host.cognition_view(scope).ensure_business()

    @_diagnostic
    def prepare(self, operation, payload):
        if not isinstance(payload, dict):
            raise XingshiInvalidRequest()
        if operation in {XINGSHI_BUSINESS_QUERY_OPERATION, XINGSHI_BUSINESS_GET_OPERATION}:
            dataset = payload.get("dataset")
            available = QUERY_DATASETS if operation == XINGSHI_BUSINESS_QUERY_OPERATION else GET_DATASETS
            if not isinstance(dataset, str) or dataset not in available:
                raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
            if dataset in _MEMORY_DATASETS:
                return
        elif operation not in {"xingshi.cognition.get", "xingshi.cognition.audit"}:
            raise XingshiInvalidRequest("xingshi.formal.android_operation_unavailable")
        self._prepare_scopes(self._scopes())

    @contextmanager
    def _guard(self, scopes, *, action="formal_memory.read", human=False):
        with self.host.identity.authenticated_operation(self.registry.snapshot):
            owned = self._scopes()
            if any(scope not in owned for scope in scopes):
                raise XingshiAccessDenied("mobile.xingshi_restore.data_scope_not_owned")
            for scope in scopes:
                self.registry.storage_authority(scope).authorize(scope, action=action)
            if human:
                self.host.identity.authorize(self.host.scope, action="xingshi.formal.human_browser.read")
            yield
            self._scopes()
            for scope in scopes:
                self.registry.storage_authority(scope).authorize(scope, action=action)
            if human:
                self.host.identity.authorize(self.host.scope, action="xingshi.formal.human_browser.read")

    @contextmanager
    def _read_all(self, scopes, *, human=False, business=False):
        with self._guard(scopes, human=human):
            if business:
                for scope in scopes:
                    self._business(scope)._authorize(scope, "read_business")
            with self.database.transaction(write=False) as db:
                for scope in scopes:
                    self.memory._binding(db, scope)
                yield db
                for scope in scopes:
                    self.memory._binding(db, scope)
                    if business:
                        self._business(scope)._authorize(scope, "read_business")

    @staticmethod
    def _provenance(record, scope):
        return {**record, "source_workspace_id": scope.workspace_id, "source_scope_id": scope.source_scope_id}

    def _namespace_hash(self):
        return hashlib.sha256(canonical_bytes(self.registry.certificate, self._canonical)).hexdigest()

    def _memory_cursor(self, value, *, scopes, dataset, text):
        if value is None:
            return None
        def strict_object(pairs):
            result = {}
            for key, item in pairs:
                if key in result:
                    raise ValueError("duplicate cursor key")
                result[key] = item
            return result
        try:
            if not isinstance(value, str) or not 1 <= len(value.encode("utf-8")) <= 32768:
                raise ValueError("cursor bounds")
            cursor = json.loads(value, object_pairs_hook=strict_object)
            if (type(cursor) is not dict or set(cursor) != {
                    "version", "namespace_sha256", "dataset", "query_text", "sources", "source_index", "before_seq"}
                    or type(cursor["version"]) is not int or cursor["version"] != 1
                    or cursor["namespace_sha256"] != self._namespace_hash()
                    or cursor["dataset"] != dataset or cursor["query_text"] != text
                    or type(cursor["sources"]) is not list or len(cursor["sources"]) != len(scopes)):
                raise ValueError("cursor binding")
            for source, scope in zip(cursor["sources"], scopes):
                if (type(source) is not dict or set(source) != {"workspace_id", "source_scope_id", "high_watermark"}
                        or source["workspace_id"] != scope.workspace_id or source["source_scope_id"] != scope.source_scope_id):
                    raise ValueError("cursor source binding")
                checked_int(source["high_watermark"])
            index = checked_int(cursor["source_index"], maximum=len(scopes) - 1)
            if cursor["before_seq"] is not None:
                checked_int(cursor["before_seq"], minimum=1, maximum=cursor["sources"][index]["high_watermark"])
            return cursor
        except (TypeError, ValueError, UnicodeError, XingshiInvalidRequest) as error:
            raise XingshiInvalidRequest("mobile.xingshi_restore.invalid_recall_cursor") from error

    def _encode_cursor(self, dataset, text, sources, index, before):
        value = json.dumps({"version": 1, "namespace_sha256": self._namespace_hash(),
            "dataset": dataset, "query_text": text, "sources": sources,
            "source_index": index, "before_seq": before}, ensure_ascii=False, separators=(",", ":"))
        if len(value.encode("utf-8")) > 32768:
            raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
        return value

    def _query_memory(self, payload):
        request = _payload(payload, {"dataset", "query_text", "cursor", "limit", "offset", "max_output_bytes"}, {"dataset"})
        dataset, text = request["dataset"], request.get("query_text")
        if text == "":
            text = None
        if text is not None and (not isinstance(text, str) or len(text) > 4096):
            raise XingshiInvalidRequest()
        if text is not None:
            text.encode("utf-8")
        limit = checked_int(request.get("limit", 20), minimum=1, maximum=50)
        if checked_int(request.get("offset", 0), maximum=10000) != 0:
            raise XingshiInvalidRequest("xingshi.formal_memory.recall_requires_cursor_not_offset")
        budget = checked_int(request.get("max_output_bytes", 24576), minimum=1024, maximum=40960)
        scopes = self._scopes()
        position = self._memory_cursor(request.get("cursor"), scopes=scopes, dataset=dataset, text=text)
        with self._guard(scopes, action="formal_memory.query"), self.database.lock:
            with self.database.transaction(write=False) as db:
                current = []
                for scope in scopes:
                    self.memory._binding(db, scope)
                    current.append(self.memory._verified_heads(db, scope.workspace_id)[0])
            sources = (copy.deepcopy(position["sources"]) if position else [
                {"workspace_id": scope.workspace_id, "source_scope_id": scope.source_scope_id, "high_watermark": high}
                for scope, high in zip(scopes, current)])
            if any(source["high_watermark"] > high for source, high in zip(sources, current)):
                raise XingshiSourceConflict("xingshi.formal_memory.recall_snapshot_unavailable")
            start, before = (position["source_index"], position["before_seq"]) if position else (0, None)

            def page(index, count, before_seq=None):
                high, scope = sources[index]["high_watermark"], scopes[index]
                if before_seq is None and current[index] != high:
                    raise XingshiSourceConflict("xingshi.formal_memory.recall_snapshot_unavailable")
                local = None if before_seq is None else json.dumps({"version": 1,
                    "workspace_id": scope.workspace_id, "dataset": dataset, "query_text": text,
                    "high_watermark": high, "before_seq": before_seq}, ensure_ascii=False, separators=(",", ":"))
                return self._memory_tools.query_business(scope, {"dataset": dataset, "query_text": text,
                    "limit": count, "offset": 0, "max_output_bytes": budget if count != 1 else 40960, "cursor": local})

            selected, original, source_index = [], None, start
            for source_index in range(start, len(scopes)):
                original = page(source_index, limit, before if source_index == start else None)
                if original["records"]:
                    selected = [self._provenance(record, scopes[source_index]) for record in original["records"]]
                    break
            later = None
            if selected and not original["truncated"]:
                later = next((index for index in range(source_index + 1, len(scopes)) if page(index, 1)["records"]), None)
            while True:
                local_more = bool(selected) and (original["truncated"] or len(selected) < len(original["records"]))
                next_cursor = (self._encode_cursor(dataset, text, sources, source_index, selected[-1]["origin_m01_seq"])
                    if local_more else self._encode_cursor(dataset, text, sources, later, None) if later is not None else None)
                result = {"dataset": dataset, "records": selected, "limit": limit, "offset": 0,
                    "next_offset": None, "output_bytes": len(canonical_bytes(selected, self._canonical)),
                    "truncated": next_cursor is not None, "next_cursor": next_cursor,
                    "snapshot_high_watermark": sources[source_index]["high_watermark"], "restore_error_count": 0}
                if len(canonical_bytes(result, self._canonical)) <= budget - 256:
                    return result
                if len(selected) <= 1:
                    raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
                selected.pop()

    def _union_keys(self, db, readers, dataset, text, organization_id=None, *, browser_filter=None):
        selects, values, columns, order = [], [], None, None
        for index, reader in enumerate(readers):
            table, where, params, source_order, source_columns = reader._query_plan(db, dataset, text, organization_id,
                **(browser_filter or {}))
            if columns is not None and (columns != source_columns or order != source_order):
                raise XingshiIntegrityError("mobile.xingshi_restore.query_plan_mismatch")
            columns, order = source_columns, source_order
            if dataset == "relationship_records" and reader.scope != self.registry.write_scope:
                # The reserved software identity always belongs to current DATA.
                where, params = f"({where}) AND record_id<>?", (*params, BEICHEN_SELF_PERSON_ID)
            extra = ",experienced_at_unix_ms" if dataset in _MEMORY_DATASETS else ",revision" if dataset in _HISTORY_DATASETS else ""
            selects.append(f"SELECT {columns}{extra},{index} AS namespace_source_index FROM {table} WHERE {where}")
            values.extend(params)
        return " UNION ALL ".join(selects), values, columns.split(","), order + ",namespace_source_index"

    def _query_business(self, payload):
        request = _payload(payload, {"dataset", "query_text", "limit", "offset", "max_output_bytes"},
                           {"dataset", "limit", "offset", "max_output_bytes"})
        dataset = request["dataset"]
        if dataset not in QUERY_DATASETS or dataset in _MEMORY_DATASETS:
            raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
        limit = checked_int(request["limit"], minimum=1, maximum=50)
        offset = checked_int(request["offset"], maximum=10000)
        budget = checked_int(request["max_output_bytes"], minimum=1024, maximum=40960)
        text = request.get("query_text") or None
        if text is not None:
            checked_text(text, max_bytes=4096)
        scopes = self._scopes()
        readers = [SqliteCognitionToolAdapter(self._business(scope), scope) for scope in scopes]
        with self._read_all(scopes, business=True) as db:
            union, values, fields, order = self._union_keys(db, readers, dataset, text)
            rows = db.execute(f"SELECT * FROM ({union}) ORDER BY {order} LIMIT ? OFFSET ?", (*values, limit + 1, offset)).fetchall()
            records = []
            for row in rows[:limit]:
                index = row["namespace_source_index"]
                record = self._provenance(readers[index]._listing(db, dataset, tuple(row[field] for field in fields)), scopes[index])
                if len(canonical_bytes([*records, record], self._canonical)) > budget - 512:
                    break
                records.append(record)
            if rows and not records:
                raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            truncated = len(records) < len(rows)
            next_offset = offset + len(records) if truncated else None
            if next_offset is not None and next_offset > 10000:
                raise XingshiInvalidRequest("xingshi.formal.business_page_requires_narrower_query")
            result = {"dataset": dataset, "records": records, "limit": limit, "offset": offset,
                "next_offset": next_offset, "truncated": truncated, "output_bytes": len(canonical_bytes(records, self._canonical))}
            if len(canonical_bytes(result, self._canonical)) > budget - 256:
                raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            return result

    @staticmethod
    def _unique(scopes):
        if len(scopes) > 1:
            raise XingshiSourceConflict("mobile.xingshi_restore.record_scope_ambiguous")
        if not scopes:
            raise XingshiNotFound()
        return scopes[0]

    def _record_scope(self, dataset, record_id, scopes):
        matches = []
        with self._read_all(scopes, business=dataset not in _MEMORY_DATASETS) as db:
            for scope in scopes:
                if (dataset == "relationship_records" and record_id == BEICHEN_SELF_PERSON_ID
                        and scope != self.registry.write_scope):
                    continue
                if dataset in _MEMORY_DATASETS:
                    identities = db.execute("SELECT canonical_memory_id FROM formal_memory_identity_registry WHERE workspace_id=? AND canonical_memory_id=? UNION SELECT canonical_memory_id FROM formal_memory_identity_aliases WHERE workspace_id=? AND alias_id=? LIMIT 2",
                        (scope.workspace_id, record_id, scope.workspace_id, record_id)).fetchall()
                    if len(identities) > 1:
                        raise XingshiIntegrityError()
                    present = bool(identities)
                else:
                    native = _BUSINESS_DATASETS.get(dataset) or _HISTORY_DATASETS[dataset]
                    present = self._business(scope)._entity(db, scope, native, record_id) is not None
                if present:
                    matches.append(scope)
        return self._unique(matches)

    @_diagnostic
    def request(self, operation, payload, *, beichen_run_id, now_unix_ms):
        if not isinstance(payload, dict):
            raise XingshiInvalidRequest()
        dataset = payload.get("dataset")
        if operation == XINGSHI_BUSINESS_QUERY_OPERATION:
            if not isinstance(dataset, str) or dataset not in QUERY_DATASETS:
                raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
            return self._query_memory(payload) if dataset in _MEMORY_DATASETS else self._query_business(payload)
        if operation != XINGSHI_BUSINESS_GET_OPERATION:
            raise XingshiInvalidRequest("xingshi.formal.android_operation_unavailable")
        if not isinstance(dataset, str) or dataset not in GET_DATASETS:
            raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
        record_id = checked_text(payload.get("record_id"), max_bytes=256)
        scopes = self._scopes()
        with self._guard(scopes), self.database.lock:
            scope = self._record_scope(dataset, record_id, scopes)
            if dataset in _MEMORY_DATASETS:
                return self._memory_tools.get_business(scope, payload)
            return SqliteCognitionToolAdapter(self._business(scope), scope).request(operation, payload,
                beichen_run_id=beichen_run_id, now_unix_ms=now_unix_ms)

    @_diagnostic
    def cognition_read(self, operation, payload):
        if not isinstance(payload, dict):
            raise XingshiInvalidRequest()
        scopes = self._scopes()
        with self._guard(scopes), self.database.lock:
            if operation == "xingshi.cognition.get":
                cognition_id = identifier(payload.get("cognition_id"))
                scope = self._record_scope("cognition_records", cognition_id, scopes)
                return self._business(scope).get_cognition_chunk(scope, payload)
            if operation != "xingshi.cognition.audit":
                raise XingshiInvalidRequest("xingshi.formal.android_operation_unavailable")
            if payload.get("action") == "read":
                revision_id = identifier(payload.get("revision_id"))
                scope = self._record_scope("cognition_revision_ledger", revision_id, scopes)
            else:
                probe = {**payload, "limit": 1, "offset": 0, "max_output_bytes": 40960}
                matches = [scope for scope in scopes if self._business(scope).audit_cognition(scope, probe)["records"]]
                scope = self._unique(matches) if matches else scopes[0]
            return self._business(scope).audit_cognition(scope, payload)

    @staticmethod
    @_diagnostic
    def validate_human_request(operation, payload):
        if not isinstance(payload, dict):
            raise XingshiInvalidRequest()
        request = dict(payload)
        source = request.pop("source_workspace_id", None)
        if source is not None:
            checked_text(source, max_bytes=160)
        return MobileMemoryBrowser.validate_request(operation, request)

    def _human_inputs(self, payload):
        request = dict(payload)
        source = request.pop("source_workspace_id", None)
        scopes = self._scopes() if source is None else (self._source(source),)
        if request["dataset"] not in _MEMORY_DATASETS:
            self._prepare_scopes(scopes)
        readers = [_NamespaceHumanBrowser(self, scope, None if request["dataset"] in _MEMORY_DATASETS else self._business(scope))
                   for scope in scopes]
        return request, scopes, readers

    @_diagnostic
    def human_query(self, payload):
        self.validate_human_request("business_query", payload)
        request, scopes, readers = self._human_inputs(payload)
        _, dataset, limit, offset, budget, text, organization = _query_request(request)
        with self._read_all(scopes, human=True, business=dataset not in _MEMORY_DATASETS) as db:
            date_range = _resolve_date_range(db, self.host.cognition_scope.workspace_id, request.get("date_range"))
            union, values, fields, order = self._union_keys(db, readers, dataset, text, organization,
                browser_filter={"date_range": date_range, "content_view": request.get("content_view")})
            total = checked_int(db.execute(f"SELECT count(*) FROM ({union})", values).fetchone()[0], maximum=MAX_SAFE_INTEGER)
            if (total == 0 and offset != 0) or (total > 0 and offset >= total):
                raise XingshiInvalidRequest("xingshi.formal.business_page_offset_out_of_range")
            rows = db.execute(f"SELECT * FROM ({union}) ORDER BY {order} LIMIT ? OFFSET ?", (*values, limit, offset)).fetchall()
            records = [self._provenance(readers[row["namespace_source_index"]]._listing(db, dataset,
                tuple(row[field] for field in fields), human=True), scopes[row["namespace_source_index"]]) for row in rows]
            expected = min(total - offset, limit)
            if len(records) != expected:
                raise XingshiIntegrityError("mobile.memory_browser.page_incomplete")
            has_more = offset + expected < total
            result = {"dataset": dataset, "records": records, "limit": limit, "offset": offset,
                "output_bytes": len(canonical_bytes(records, self._canonical)), "total": total,
                "page_count": (total + limit - 1) // limit, "page_size": expected, "has_more": has_more,
                "page_complete": True, "next_offset": offset + expected if has_more else None, "truncated": has_more}
            if date_range is not None:
                result["date_range"] = date_range
            if len(canonical_bytes(result, self._canonical)) > budget:
                raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            return result

    @_diagnostic
    def human_get(self, payload):
        self.validate_human_request("business_get", payload)
        request, scopes, readers = self._human_inputs(payload)
        _, dataset, record_id, _, _, _ = _get_request(request)
        with self._guard(scopes, human=True), self.database.lock:
            scope = scopes[0] if len(scopes) == 1 else self._record_scope(dataset, record_id, scopes)
            return readers[scopes.index(scope)].get(request)

    def human_request(self, operation, payload):
        self.validate_human_request(operation, payload)
        if operation in {"business_query", "xingshi.formal.business.query"}:
            return self.human_query(payload)
        return self.human_get(payload)
