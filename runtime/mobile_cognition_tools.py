"""Normal Beichen business tools over the existing scoped SQLite owners.

The original gateway owns request normalization and response validation. Memory
recall keeps its original M01 cursor adapter; business reads reuse only the
browser's pure query/projection helpers, never its human authority.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import traceback
from contextlib import contextmanager
from dataclasses import replace

from core.beichen_hub.capabilities.yichen_gateway import (
    XINGSHI_BUSINESS_GET_OPERATION, XINGSHI_BUSINESS_MUTATE_OPERATION,
    XINGSHI_BUSINESS_QUERY_OPERATION,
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
    normalize_business_mutation, person_create_branch, validate_person_create_response,
    adapt_business_mutation_schema,
)
from mobile_formal_diagnostics import xingshi_detail_debug_enabled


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
            result = self.delegate.execute(arguments, context)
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


class _CognitionMutationHandler:
    def __init__(self, delegate, diagnostic):
        self.delegate, self.diagnostic = delegate, diagnostic

    def execute(self, arguments, context):
        from xingshi_business_direct import normalize_reference_channels
        try:
            if arguments.get("dataset") != "event_records":
                from core.beichen_hub.capabilities import yichen_gateway as gateway
                payload = normalize_business_mutation(normalize_reference_channels(arguments))
                response = gateway._request_host_gateway(self.delegate._bridge, str(context.run_id),
                    XINGSHI_BUSINESS_MUTATE_OPERATION, payload)
                if payload["dataset"] == "relationship_records" and payload["action"] == "create":
                    return validate_person_create_response(response, payload)
                return gateway._validate_xingshi_business_mutation_response(response, payload)
            return self.delegate.execute(normalize_reference_channels(arguments), context)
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
    schema = copy.deepcopy(item.definition.input_schema)
    schema["oneOf"].append(person_create_branch())
    schema = adapt_business_mutation_schema(schema)
    for branch in schema["oneOf"]:
        if branch["properties"]["dataset"].get("const") != "relationship_records":
            continue
        channels = branch["properties"]["payload"]["properties"].get("channel_identities")
        if channels is None:
            continue
        channels["description"] = "已知渠道账号的认知登记；可仅给 channel=qq/wechat 等渠道名，不需要机器人端点或已接入渠道。"
        patch = channels["items"]
        patch["properties"]["channel"] = {"type": "string", "minLength": 1, "maxLength": 128,
            "description": "渠道名称，例如 qq、wechat；认知记录不授予登录、权限或连接器认证。"}
        patch["required"] = ["action", "channel_account_id"]
        patch["oneOf"] = [
            {"required": ["channel"], "not": {"anyOf": [{"required": ["ingress_domain"]}, {"required": ["stable_endpoint"]}]}},
            {"required": ["ingress_domain", "stable_endpoint"], "not": {"required": ["channel"]}},
        ]
    description = (
        "直接创建、更新、删除或停用非记忆认知业务；北辰不需要开启核心管理员资格，不必启动整理任务。"
        "正式记忆只读，治理权限、原生登录绑定及派生索引不可通过本工具修改。"
        "按 dataset/action 的真实参数提交；更新使用 person_id（人物）或 record_id，"
        "可复用当前上下文中 query/get 或上次成功修改回执的 ID 和 modified_at，原样填入 expected_modified_at。"
        "get 精读统一用 record_id，人物 update 只用 person_id，不回传完整读取对象。"
        "事件 source_refs 至少一项；其他业务可省略或用[]。提供引用时必须逐字使用星识记忆查询/读取返回的 memory_id 或 canonical_memory_id，"
        "或查询明确返回的可解析来源别名；不能用 info_ 信息 ID、Run ID 或渠道消息 ID。"
        "非事件业务不为凑引用搜索或回查。"
        "历史摘要中旧引用也可能已失效；source_not_found 时不保留或猜造坏ID。"
        "事件或确需出处时按内容定向查询真实来源；非事件若该引用并非必要可省略，不为补ID继续搜索。"
        "人物关系支持 create/update；用户明确陈述的普通人物可直接 create，无需整理任务或人物审核。"
        "create 的 objective_identity_attributes 仅含已知键，全部未知可保持空对象；其他认识字段按 schema 可选，未知字段省略；"
        "宿主分配真实 PID_，未知账号保持空。"
        "不伪造完整身份，不授予登录或权限。先查询避免重复人物；已有 PID_ 使用 update。"
        "人物 update 可仅提交关系字段，不要求 objective_identity_attributes；其他数据集 update 仍遵守各自必填 payload。"
        "姓名、性别、国籍等使用 objective_identity_attributes 按键合并。"
        "QQ/微信等账号使用 payload.channel_identities，例如 [{action:'upsert',channel:'qq',channel_account_id:'用户提供的QQ号'}]。"
        "这是普通认知记录，不要求机器人端点、渠道已经连接或用户另行授权；宿主计算记录键。"
        "旧 ingress_domain+stable_endpoint 写法仍兼容，不与 channel 混填。认知登记不产生登录或管理权限。"
        "person_relationships 替换全部出向关系，使用已获得的目标真实 PID_，缺少时再查询；保留无关边，省略保留，[] 清空。"
        "query 只有边数量，整体替换前须已有完整边，缺少时 get 精读并保留无关边；成功后只有具体内容疑点才 get 核对，不固定追加回查。"
        "delete/retire 不传 payload。"
        "modified_at_conflict 表示版本变化，必须重新查询并重新评估修改，不原样重试。"
        "本工具 status=succeeded 且返回与请求动作匹配的 disposition、mutation_id 的真实成功回执表示该次动作已落库，不是准备中；"
        "这不等于新增记录，按 disposition 区分该次新增、更新、删除或退役等结果。"
        "据此推进后续或报告，不重放同一成功写入，也不把口头计划当作已执行。"
        "没有具体新疑点时不重复同一查询或最后核实；失败或效果未知仍按真实错误处理。"
    )
    return replace(item, definition=item.definition.model_copy(update={"input_schema": schema,
        "description": description}), handler=_CognitionMutationHandler(item.handler, diagnostic))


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

    def request(self, operation, payload, *, beichen_run_id, now_unix_ms):
        if operation == XINGSHI_BUSINESS_QUERY_OPERATION:
            return self.query(payload)
        if operation == XINGSHI_BUSINESS_GET_OPERATION:
            return self.get(payload)
        if operation == XINGSHI_BUSINESS_MUTATE_OPERATION:
            return self.business.mutate_business(self.scope, payload,
                beichen_run_id=beichen_run_id, now_unix_ms=now_unix_ms)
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
