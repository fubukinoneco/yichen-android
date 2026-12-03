"""Normal Beichen business tools over the existing scoped SQLite owners.

The original gateway owns request normalization and response validation. Memory
recall keeps its original M01 cursor adapter; business reads reuse only the
browser's pure query/projection helpers, never its human authority.
"""
from __future__ import annotations

import copy
import json
import re
import traceback
from contextlib import contextmanager
from dataclasses import replace

from core.beichen_hub.capabilities.yichen_gateway import (
    XINGSHI_BUSINESS_GET_OPERATION, XINGSHI_BUSINESS_MUTATE_OPERATION,
    XINGSHI_BUSINESS_QUERY_OPERATION, _GatewayHandler,
)
from mobile_memory_browser import (
    DEFAULT_READ_MATERIAL_BYTES, MobileMemoryBrowser, _BUSINESS_DATASETS,
    _DETAIL_DATASETS, _INDEX_DATASETS, _MEMORY_DATASETS, _payload,
)
from xingshi_contracts import (
    XingshiIntegrityError, XingshiInvalidRequest, canonical_bytes, checked_int,
    checked_text,
)
from xingshi_tools import only_formal_memory_registrations
from core.beichen_hub.errors import HubRuntimeError, HUB_CAPABILITY_HANDLER_FAILED
from xingshi_contracts import XingshiError
from mobile_business_mutation_contract import (
    business_mutation_input_schema, business_mutation_output_schema, normalize_business_mutation,
    validate_business_mutation_response,
)
from mobile_business_guidance import BUSINESS_MUTATION_GUIDE, BUSINESS_WRITE_SHAPES, PERSON_CREATE_GUIDE
from mobile_formal_diagnostics import xingshi_detail_debug_enabled
from xingshi_business_contracts import identifier, sha_parts


OPERATIONS = frozenset((XINGSHI_BUSINESS_QUERY_OPERATION,
                        XINGSHI_BUSINESS_GET_OPERATION,
                        XINGSHI_BUSINESS_MUTATE_OPERATION))
QUERY_DATASETS = tuple(sorted(_MEMORY_DATASETS | _BUSINESS_DATASETS.keys() | _INDEX_DATASETS))
GET_DATASETS = tuple(sorted(_DETAIL_DATASETS))


def install_cognition_read_metadata():
    from core.beichen_hub.capabilities import packages
    packages.D0_CAPABILITY_IDS = packages.D0_CAPABILITY_IDS | {
        "beichen.xingshi.query_business", "beichen.xingshi.get_business"}


def _emit_cognition_diagnostic(sink, operation, context, arguments, *, result=None, details=None, error=None):
    detailed = xingshi_detail_debug_enabled()
    if sink is None or (operation == "read_result_observed" and not detailed):
        return
    try:
        record = {"category": "cognition", "operation": operation,
            "run_id": str(context.run_id), "invocation_id": str(context.invocation_id), **(details or {})}
        if detailed:
            record.update(dataset=arguments.get("dataset"), action=arguments.get("action"))
            if isinstance(result, dict):
                record.update(record_count=len(result["records"]) if isinstance(result.get("records"), list) else None,
                    has_next=result.get("next_cursor") is not None or result.get("next_offset") is not None)
                for key in ("byte_offset", "chunk_bytes", "total_bytes", "truncated", "output_bytes"):
                    if type(result.get(key)) in (int, bool):
                        record[key] = result[key]
            if error is not None:
                record["frames"] = [
                    f"{frame.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{frame.name}:{frame.lineno}"
                    for frame in traceback.extract_tb(error.__traceback__)[-6:]]
        sink(json.dumps(record, ensure_ascii=False))
    except Exception:
        pass


class _CognitionReadHandler:
    def __init__(self, delegate, diagnostic):
        self.delegate, self.diagnostic = delegate, diagnostic

    def execute(self, arguments, context):
        try:
            delegate = self.delegate
            event = getattr(context, "root_event", None)
            if type(delegate) is _GatewayHandler and event is not None:
                from core.beichen_hub.contracts import EventType
                if (event.event_type == EventType.SCHEDULED_TASK_TRIGGER
                        and event.source.adapter == "beichen_internal"):
                    # The original gateway still normalizes input and validates
                    # output. Only this handler invocation carries the context.
                    delegate = copy.copy(delegate)
                    delegate._bridge = _ScheduledReadBridge(delegate._bridge, context)
            result = delegate.execute(arguments, context)
            _emit_cognition_diagnostic(self.diagnostic, "read_result_observed", context, arguments, result=result)
            return result
        except HubRuntimeError:
            raise
        except Exception as error:
            code = getattr(error, "code", "mobile.xingshi.read_failed")
            if isinstance(error, XingshiError) and re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", str(error)):
                code = str(error)
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code):
                code = "mobile.xingshi.read_failed"
            details = {"dependency_code": code, "exception_type": type(error).__name__}
            _emit_cognition_diagnostic(self.diagnostic, "read_business", context, arguments, details=details, error=error)
            raise HubRuntimeError(HUB_CAPABILITY_HANDLER_FAILED,
                f"星识读取未完成：{code}。按具体错误检查来源、版本或分页位置，不换同义词盲目重试。",
                retryable=False, details=details) from error


class _ScheduledReadBridge:
    def __init__(self, host, context):
        self.host, self.context = host, context

    def request(self, run_id, operation, payload):
        return self.host.request(run_id, operation, payload, scheduled_read_context=self.context)


class _CognitionMutationHandler:
    def __init__(self, delegate, diagnostic):
        self.delegate, self.diagnostic = delegate, diagnostic

    def execute(self, arguments, context):
        try:
            payload = normalize_business_mutation(arguments)
            run_id = identifier(str(context.run_id))
            execution = identifier(getattr(context, "current_execution_id", None))
            mutation_id = "business_" + sha_parts("xingshi.android.business-invocation.v1", run_id, execution)[:32]
            response = self.delegate._bridge.request(run_id, XINGSHI_BUSINESS_MUTATE_OPERATION,
                payload, business_mutation_id=mutation_id)
            receipt = validate_business_mutation_response(response, payload)
            if receipt["mutation_id"] != mutation_id:
                raise XingshiIntegrityError("xingshi.business.mutation_receipt_binding_mismatch")
            return receipt
        except Exception as error:
            code = getattr(error, "code", "mobile.xingshi.mutation_failed")
            if isinstance(error, XingshiError) and re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", str(error)):
                code = str(error)
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code):
                code = "mobile.xingshi.mutation_failed"
            details = {"dependency_code": code, "exception_type": type(error).__name__}
            conflict = code in {"xingshi.formal.business.modified_at_conflict", "xingshi.formal.business_revision_conflict"}
            if conflict:
                details.update(recovery_action="query_current_record_then_reassess")
            _emit_cognition_diagnostic(self.diagnostic, "mutate_business", context, arguments, details=details, error=error)
            if isinstance(error, HubRuntimeError):
                raise
            raise HubRuntimeError(HUB_CAPABILITY_HANDLER_FAILED,
                f"星识写入未完成：{code}。" + (
                    "记录版本已变化；重新查询当前记录取得最新 modified_at，重新评估修改后再提交，不能原样重试。"
                    if conflict else "按具体错误检查来源、记录版本或写入状态，不把它当作字段权限被禁止。"),
                retryable=False, details=details) from error


def _mutation_registration(item, diagnostic):
    return replace(item, definition=item.definition.model_copy(update={
        "input_schema": business_mutation_input_schema(),
        "output_schema": business_mutation_output_schema(),
        "description": BUSINESS_MUTATION_GUIDE + PERSON_CREATE_GUIDE + BUSINESS_WRITE_SHAPES,
    }), handler=_CognitionMutationHandler(item.handler, diagnostic))


def cognition_tool_registrations(registrations, *, diagnostic=None):
    """Reuse original reads and mutations, with Android contact-reference input."""
    registrations = tuple(registrations)
    install_cognition_read_metadata()
    memory_definitions = {item.definition.capability_id: item.definition
                          for item in only_formal_memory_registrations(registrations)}
    result = []
    for item in registrations:
        capability = item.definition.capability_id
        if capability == "beichen.xingshi.mutate_business":
            result.append(_mutation_registration(item, diagnostic))
            continue
        if capability not in memory_definitions:
            continue
        definition = memory_definitions[capability]
        input_schema = copy.deepcopy(definition.input_schema)
        output_schema = copy.deepcopy(definition.output_schema)
        datasets = QUERY_DATASETS if capability.endswith("query_business") else GET_DATASETS
        input_schema["properties"]["dataset"]["enum"] = list(datasets)
        if "dataset" in output_schema.get("properties", {}):
            output_schema["properties"]["dataset"]["enum"] = list(datasets)
        result.append(replace(item, definition=definition.model_copy(update={
            "input_schema": input_schema, "output_schema": output_schema,
            "description": definition.description + (
                " Other allowlisted datasets use scoped business reads and numeric offsets. "
                "Use cognition_records for complete cognition records; derived indexes are read-only."
            ),
        }), handler=_CognitionReadHandler(item.handler, diagnostic)))
    return tuple(result)


class SqliteCognitionToolAdapter:
    """Business authority is the same current native scope, not the speaker role."""

    _query_plan = MobileMemoryBrowser._query_plan
    _listing = MobileMemoryBrowser._listing
    _index_listing = MobileMemoryBrowser._index_listing
    _indexed_json = MobileMemoryBrowser._indexed_json
    _preflight_json = MobileMemoryBrowser._preflight_json
    _material_size = MobileMemoryBrowser._material_size
    _entity = MobileMemoryBrowser._entity
    def get(self, payload):
        from mobile_tool_result_budget import bounded_model_chunk
        return bounded_model_chunk(MobileMemoryBrowser.get(self, payload))

    def __init__(self, business, scope):
        scope.validate()
        if business.memory_store.database is not business.database:
            raise XingshiIntegrityError("xingshi.formal.database_owner_mismatch")
        self.scope, self.business = scope, business
        self.memory, self.database = business.memory_store, business.database
        self._canonical = business._canonical
        self.max_read_material_bytes = DEFAULT_READ_MATERIAL_BYTES
        self.available_get_datasets = tuple(dataset for dataset in GET_DATASETS
                                            if dataset not in _MEMORY_DATASETS)

    @contextmanager
    def _read(self):
        with self.business._transaction(self.scope, "read_business", write=False) as db:
            yield db

    def request(self, operation, payload, *, beichen_run_id, now_unix_ms, business_mutation_id=None):
        if operation == XINGSHI_BUSINESS_QUERY_OPERATION:
            return self.query(payload)
        if operation == XINGSHI_BUSINESS_GET_OPERATION:
            return self.get(payload)
        if operation == XINGSHI_BUSINESS_MUTATE_OPERATION:
            return self.business.mutate_business(self.scope, payload,
                beichen_run_id=beichen_run_id, now_unix_ms=now_unix_ms, mutation_id=business_mutation_id)
        raise XingshiInvalidRequest("xingshi.formal.android_operation_unavailable")

    def query(self, payload):
        request = _payload(payload,
            {"dataset", "query_text", "limit", "offset", "max_output_bytes"},
            {"dataset", "limit", "offset", "max_output_bytes"})
        dataset = request["dataset"]
        if not isinstance(dataset, str) or dataset not in QUERY_DATASETS or dataset in _MEMORY_DATASETS:
            raise XingshiInvalidRequest("xingshi.formal.android_dataset_unavailable")
        limit = checked_int(request["limit"], minimum=1, maximum=50)
        offset = checked_int(request["offset"], maximum=10000)
        budget = checked_int(request["max_output_bytes"], minimum=1024, maximum=40960)
        text = request.get("query_text") or None
        if text is not None:
            checked_text(text, max_bytes=4096)
        with self._read() as db:
            table, where, values, order, columns = self._query_plan(db, dataset, text, None)
            rows = db.execute(f"SELECT {columns} FROM {table} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                              (*values, limit + 1, offset)).fetchall()
            records = []
            for row in rows[:limit]:
                candidate = self._listing(db, dataset, row)
                if len(canonical_bytes([*records, candidate], self._canonical)) > budget - 512:
                    break
                records.append(candidate)
            if rows and not records:
                raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            truncated = len(records) < len(rows)
            next_offset = offset + len(records) if truncated else None
            if next_offset is not None and next_offset > 10000:
                raise XingshiInvalidRequest("xingshi.formal.business_page_requires_narrower_query")
            result = {"dataset": dataset, "records": records, "limit": limit,
                      "offset": offset, "next_offset": next_offset,
                      "output_bytes": len(canonical_bytes(records, self._canonical)),
                      "truncated": truncated}
            if len(canonical_bytes(result, self._canonical)) > budget - 256:
                raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
            return result
