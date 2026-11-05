"""Retained text-only prototype port, not the current full component UI.

The current mobile UI uses the original TypeScript controller. This older port
still owns persisted rounds and must not pull or ACK them after cold abandonment.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import json
import threading
import time
import uuid
from copy import deepcopy

import jsonschema

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.v2.contracts import TerminalDisposition
from core.yichen_llm_workbench.v2.standard_port_contracts import (
    StandardTaskCancelRequest,
    StandardTaskCancelResponse,
    StandardTaskSubmitResponse,
    StandardTaskTerminalReportAckRequest,
    StandardTaskTerminalReportAckResponse,
    StandardTaskTerminalReportPullResponse,
    TerminalReport,
)
from mobile_inspiration_restart import (
    ensure_no_active_inspiration_round,
    lookup_cold_start_inspiration,
)


TASK_PORT_REF = "port:component-inspiration"
_JS_WHITESPACE = "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


FIELDS = (
    {"field_id": "character_name", "label": "角色名", "explanation": "符合文化原型但不要直接挪用现实姓名。", "required": True, "max_length": 80, "missing_value": "不允许缺失"},
    {"field_id": "core_desire", "label": "核心欲望", "explanation": "角色最想得到或守住的东西，以及它为何重要。", "required": True, "max_length": 240, "missing_value": "不允许缺失"},
    {"field_id": "inner_conflict", "label": "内在矛盾", "explanation": "让角色的愿望、责任或自我认识彼此拉扯。", "required": True, "max_length": 240, "missing_value": "不允许缺失"},
)
ROWS = ({"row_entry_id": "tidal_port", "label": "潮汐港邦", "description": "群岛贸易、航海行会与潮汐历法。"},)
INSTRUCTIONS = "\n".join((
    "自主完成以下整轮灵感生成任务，并在完成前自行检查结果。",
    "本任务的完整输入位于 context.task_input，业务 JSON schema 的准确位置是 context.task_input.response_schema。",
    "遵守工作台外层 kind/proposal 协议。完成时选择 kind=terminal，将完整灵感表 JSON 序列化为字符串，填写在 proposal.summary 中；工作台会将这个字符串原样作为 result_summary 交给组件。不要创建名为 result_summary 的协议字段。",
    '双层编码示例：若业务结果为 {"rows":[]}，外层的 summary 字段应写成 "summary":"{\\"rows\\":[]}"。这只是编码示例，实际必须填写全部规定的根字段、行和字段，不能交付这个空示例。',
    "proposal.summary 字符串内部只能是完整业务 JSON，不要 Markdown 代码围栏、解释或‘已生成’的完成声明。业务 JSON 自己的 schema_version 必须保留。",
    "在提交 completed 前，对你实际准备返回的 proposal.summary 字符串进行逐项自检：能够解析，身份和轮次准确，全部行和字段齐全。自检不能指向未交付的草稿，也不能只说‘之后会生成’或‘已经检查’。未实际生成完整内容时继续当前任务，不要宣称成功。",
    "完整 proposal.summary 不得超过 16384 个字符。",
    "严格使用输入中的 row_entry_id 和 field_id，不得增删、重命名或改写身份。",
    "必填字段必须填写实际内容；可选字段没有可用内容时只写唯一字符串“暂无”。",
    '正例：可选字段没有内容时写 {"field_id":"暂无"}。典型反例：省略字段，或写 null、"null"、""、[]、{}。',
))


def _utf16_length(value):
    try:
        return len(value.encode("utf-16-le")) // 2
    except UnicodeEncodeError as error:
        raise ValueError("inspiration.invalid_unicode") from error


def _contains_control(value):
    return any(ord(char) <= 8 or ord(char) in (11, 12, 127)
               or 14 <= ord(char) <= 31 for char in value)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _contract(contract, value):
    # JSON-mode validation retains upstream strict tuple/enum semantics.
    return contract.model_validate_json(_json(value))


def _serialized_operation(method):
    @wraps(method)
    def serialized(self, *args, **kwargs):
        with self._operation_lock:
            return method(self, *args, **kwargs)
    return serialized


def batch_request(prompt, generation_id, round_id):
    if (not isinstance(prompt, str) or not prompt.strip(_JS_WHITESPACE)
            or _utf16_length(prompt) > 4096 or _contains_control(prompt)):
        raise ValueError("inspiration.prompt_invalid")
    values = {field["field_id"]: {"type": "string", "minLength": 1, "maxLength": field["max_length"]} for field in FIELDS}
    properties = {
        "schema_version": {"const": "1"}, "generation_session_id": {"const": generation_id},
        "round_id": {"const": round_id}, "round_index": {"type": "integer", "const": 1},
        "rows": {"type": "array", "minItems": len(ROWS), "maxItems": len(ROWS), "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"row_entry_id": {"enum": [row["row_entry_id"] for row in ROWS]},
                           "values": {"type": "object", "additionalProperties": False, "properties": values, "required": list(values)}},
            "required": ["row_entry_id", "values"]}},
    }
    schema = {"type": "object", "additionalProperties": False, "properties": properties, "required": list(properties)}
    return {
        "schema_version": "2.0", "operation": "llm.task.submit", "caller_idempotency_key": "inspiration:" + round_id,
        "external_task_ref": "inspiration:" + round_id, "task_port_ref": TASK_PORT_REF,
        "goal": "为小说角色模板生成第 1 轮完整灵感表，并按指定 JSON schema 交付。",
        "acceptance_contract": {"summary": "生成并自行复核一张身份、字段和数量均符合输入 schema 的完整灵感表。",
            "criteria": ["覆盖全部 row_entry_id，且每行只出现一次。", "每行包含全部 field_id，值为满足长度要求的非空字符串。", "proposal.summary 实际包含完全符合 response_schema 的完整 JSON 字符串，不是完成声明。"],
            "forbidden_outcomes": ["不得输出 Markdown 代码围栏或 JSON 外解释。", "不得省略、增添或改写行和字段身份。"]},
        "context": {"instructions": INSTRUCTIONS, "task_input": {
            "template_name": "小说角色生成模板", "template_revision": 1,
            "task_instruction": "请根据每条文化原型分别设计一个可用于小说的完整角色。文化影响命名、身份、信念、服饰、行为和说话方式，但不要把文化写成刻板印象。每一行必须彼此独立、具体可写、具有可推动剧情的矛盾。",
            "row_axis": {"axis_id": "culture_archetype", "label": "文化原型", "entries": deepcopy(list(ROWS))},
            "fields": deepcopy(list(FIELDS)), "combination_pattern": "{角色名}｜{文化原型}\n{核心欲望}\n{内在矛盾}",
            "generation_session_id": generation_id, "round_id": round_id, "round_index": 1, "response_schema": schema,
        }, "prompt_parts": [{"type": "text", "text": prompt.strip(_JS_WHITESPACE)}]},
        "asset_bindings": [], "business_input": {"generation_session_id": generation_id, "round_id": round_id,
            "template_revision": 1, "row_count": len(ROWS), "field_count": len(FIELDS), "has_images": False},
    }


def validate_batch(raw, request):
    if not isinstance(raw, str) or _utf16_length(raw) > 16_384:
        raise ValueError("inspiration.result_size_invalid")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("inspiration.duplicate_json_key")
            result[key] = value
        return result

    def reject_constant(_value):
        raise ValueError("inspiration.nonfinite_json")

    try:
        value = json.loads(raw.strip(_JS_WHITESPACE), object_pairs_hook=unique_object,
                           parse_constant=reject_constant)
    except RecursionError as error:
        raise ValueError("inspiration.invalid_json") from error
    schema = request["context"]["task_input"]["response_schema"]
    jsonschema.Draft202012Validator(schema).validate(value)
    rows = {row["row_entry_id"]: row for row in value["rows"]}
    expected = request["context"]["task_input"]["row_axis"]["entries"]
    if len(rows) != len(expected) or set(rows) != {row["row_entry_id"] for row in expected}:
        raise ValueError("inspiration.row_identity_mismatch")
    for row in rows.values():
        for field in request["context"]["task_input"]["fields"]:
            text = row["values"][field["field_id"]]
            trimmed = text.strip(_JS_WHITESPACE)
            if trimmed == "暂无":
                if text != "暂无" or field["required"]:
                    raise ValueError("inspiration.required_field_missing")
                row["values"][field["field_id"]] = ""
                continue
            if not trimmed or trimmed.lower() == "null" or _contains_control(text):
                raise ValueError("inspiration.field_value_invalid")
            if _utf16_length(text) > field["max_length"]:
                raise ValueError("inspiration.field_too_long")
            row["values"][field["field_id"]] = trimmed
    value["rows"] = [rows[row["row_entry_id"]] for row in expected]
    return value


class MobileInspiration:
    def __init__(self, formal_host, workbench):
        self.formal_host, self.workbench = formal_host, workbench
        self.database = formal_host.database
        self.scope = formal_host.scope
        # Serialize component decisions, not native authority or physical calls.
        self._operation_lock = threading.RLock()
        self.database.initialize_schema("mobile_inspiration", 1, (
            "CREATE TABLE mobile_inspiration_rounds (round_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, request_json TEXT NOT NULL, execution_ref TEXT UNIQUE, status TEXT NOT NULL, result_json TEXT, report_json TEXT, ack_disposition TEXT, acked INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL)",
        ))
        self.database.initialize_schema("mobile_inspiration_cancel", 1, (
            "ALTER TABLE mobile_inspiration_rounds ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1))",
            "ALTER TABLE mobile_inspiration_rounds ADD COLUMN cancel_idempotency_key TEXT",
        ))

    def _authorize(self):
        self.formal_host.governance.authorize(self.scope, action="inspiration.component")
        self.workbench.authorize_component()

    @contextmanager
    def _authorized_store(self):
        with self.formal_host.identity.authenticated_operation():
            self._authorize()
            yield

    def _recover_interrupted_admissions(self):
        # Reopen never replays submit: a lost response may already have queued work.
        with self.database.transaction() as db:
            db.execute("UPDATE mobile_inspiration_rounds SET status='admission_unknown' "
                "WHERE workspace_id=? AND status='submitting' AND execution_ref IS NULL "
                "AND result_json IS NULL AND report_json IS NULL AND acked=0", (self.scope.workspace_id,))

    def _read(self, round_id):
        with self.database.transaction(write=False) as db:
            record = db.execute("SELECT * FROM mobile_inspiration_rounds WHERE round_id=? AND workspace_id=?", (round_id, self.scope.workspace_id)).fetchone()
            if record is None:
                raise ValueError("inspiration.round_not_found")
            return dict(record)

    @staticmethod
    def _view(record, abandonment=None):
        value = {"round_id": record["round_id"], "execution_ref": record["execution_ref"], "status": record["status"],
                 "result": json.loads(record["result_json"]) if record["result_json"] else None,
                 "acknowledged": bool(record["acked"])}
        if abandonment is not None:
            value["cold_start_abandonment"] = {
                key: abandonment[key] for key in ("disposition", "reason_code", "unknown_effects")
            }
        return value

    @staticmethod
    def _bind_report(report, record, request):
        if (report.execution_ref != record["execution_ref"]
                or report.external_task_ref != request["external_task_ref"]
                or report.task_port_ref != TASK_PORT_REF
                or request.get("task_port_ref", TASK_PORT_REF) != TASK_PORT_REF):
            raise ValueError("inspiration.delivery_scope_mismatch")
        if report.terminal_disposition is TerminalDisposition.COMPLETED and not all((
                report.acceptance_coverage_verified, report.required_evidence_committed,
                report.structured_self_review_committed)):
            raise ValueError("inspiration.delivery_evidence_missing")

    @staticmethod
    def _ack_request(record, report, disposition):
        value = {"schema_version": "2.0", "operation": "llm.task.terminal-report.ack",
                 "caller_idempotency_key": "inspiration-ack:" + record["round_id"],
                 "report_ref": report.report_ref, "disposition": disposition}
        if disposition == "dropped":
            value["reason"] = ("component_generation_stopped" if record["status"] == "stopped"
                               else "component_structure_validation_failed")
        return _contract(StandardTaskTerminalReportAckRequest, value).model_dump(mode="json", exclude_none=True)

    def _commit_report(self, record, report, request):
        status, result, disposition = "stopped" if record["cancel_requested"] else "failed", None, "accepted"
        if report.terminal_disposition is TerminalDisposition.COMPLETED:
            if record["cancel_requested"]:
                disposition = "dropped"
            else:
                try:
                    result = validate_batch(report.result_summary, request)
                    status = "succeeded"
                except (ValueError, jsonschema.ValidationError):
                    status, disposition = "validation_failed", "dropped"
        self._ack_request({**record, "status": status}, report, disposition)
        report_json = _json(report.model_dump(mode="json"))
        result_json = _json(result) if result is not None else None
        # Adopted result and its exact delivery decision are indivisible and precede ACK.
        with self.database.transaction() as db:
            changed = db.execute("UPDATE mobile_inspiration_rounds SET status=?,result_json=?,report_json=?,ack_disposition=? WHERE round_id=? AND workspace_id=? AND execution_ref=? AND status IN ('running','cancelling') AND cancel_requested=? AND report_json IS NULL AND acked=0",
                                 (status, result_json, report_json, disposition, record["round_id"], self.scope.workspace_id, record["execution_ref"], record["cancel_requested"])).rowcount
            if changed != 1:
                raise ValueError("inspiration.delivery_commit_conflict")

    def _ack_committed(self, record, report):
        completed = report.terminal_disposition is TerminalDisposition.COMPLETED
        stopped = record["status"] == "stopped" and record["cancel_requested"]
        expected = "dropped" if record["status"] == "validation_failed" or (stopped and completed) else "accepted"
        if (record["status"] not in ("succeeded", "failed", "validation_failed", "stopped")
                or record["ack_disposition"] != expected
                or (not stopped and completed != (record["status"] != "failed"))
                or (record["status"] == "stopped" and not stopped)
                or bool(record["cancel_requested"]) != (record["status"] == "stopped")
                or (record["result_json"] is not None) != (record["status"] == "succeeded")):
            raise ValueError("inspiration.delivery_state_invalid")
        request = self._ack_request(record, report, expected)
        ack = _contract(StandardTaskTerminalReportAckResponse, self.workbench.call_component(request))
        if (ack.caller_idempotency_key != request["caller_idempotency_key"]
                or ack.report_ref != report.report_ref or ack.disposition.value != expected):
            raise ValueError("inspiration.ack_scope_mismatch")
        if ack.acknowledged:
            with self._authorized_store():
                with self.database.transaction() as db:
                    changed = db.execute("UPDATE mobile_inspiration_rounds SET acked=1 WHERE round_id=? AND workspace_id=? AND execution_ref=? AND report_json=? AND ack_disposition=? AND status=?",
                                         (record["round_id"], self.scope.workspace_id, record["execution_ref"], record["report_json"], expected, record["status"])).rowcount
                    if changed != 1:
                        raise ValueError("inspiration.ack_commit_conflict")

    @_serialized_operation
    def start(self, prompt):
        with self._authorized_store():
            round_id, generation = uuid.uuid4().hex, uuid.uuid4().hex
            request = batch_request(prompt, generation, round_id)
            self._recover_interrupted_admissions()
            isolated = ensure_no_active_inspiration_round(self.formal_host)
            with self.database.transaction() as db:
                cursor = ""
                while True:
                    rows = db.execute("SELECT round_id,status FROM mobile_inspiration_rounds "
                        "WHERE workspace_id=? AND round_id>? AND status IN ('submitting','running','cancelling') "
                        "ORDER BY round_id LIMIT 128", (self.scope.workspace_id, cursor)).fetchall()
                    if not rows:
                        break
                    for row in rows:
                        audit = isolated.get(row["round_id"])
                        if audit is None or audit["current_status"] != row["status"]:
                            raise RuntimeError("inspiration.already_running")
                        cursor = row["round_id"]
                db.execute("INSERT INTO mobile_inspiration_rounds(round_id,workspace_id,request_json,status,created_at) VALUES (?,?,?,'submitting',?)", (round_id, self.scope.workspace_id, _json(request), int(time.time() * 1000)))
        try:
            response = _contract(StandardTaskSubmitResponse, self.workbench.call_component(request))
            with self._authorized_store():
                if (response.caller_idempotency_key != request["caller_idempotency_key"]
                        or response.task_port_ref != TASK_PORT_REF):
                    raise ValueError("inspiration.admission_scope_mismatch")
                with self.database.transaction() as db:
                    changed = db.execute("UPDATE mobile_inspiration_rounds SET execution_ref=?,status=? WHERE round_id=? AND workspace_id=? AND status='submitting' AND execution_ref IS NULL",
                                         (response.execution_ref, "running" if response.admitted else "rejected", round_id, self.scope.workspace_id)).rowcount
                    if changed != 1:
                        raise ValueError("inspiration.admission_commit_conflict")
        except BaseException:
            try:
                with self._authorized_store():
                    with self.database.transaction() as db:
                        db.execute("UPDATE mobile_inspiration_rounds SET status='admission_unknown' WHERE round_id=? AND workspace_id=? AND status='submitting' AND execution_ref IS NULL", (round_id, self.scope.workspace_id))
            except Exception:
                # Reopen recovers an uncommitted admission without resubmitting.
                pass
            raise
        with self._authorized_store():
            return self._view(self._read(round_id))

    @_serialized_operation
    def cancel(self, round_id):
        with self._authorized_store():
            record = self._read(round_id)
            abandonment = lookup_cold_start_inspiration(self.formal_host, round_id)
            if abandonment is not None:
                return self._view(record, abandonment)
            if record["status"] == "submitting" and record["execution_ref"] is None:
                self._recover_interrupted_admissions()
                record = self._read(round_id)
            if record["status"] not in ("running", "cancelling") or record["report_json"]:
                return self._view(record)
            key = "inspiration-cancel:" + round_id
            if record["cancel_idempotency_key"] not in (None, key):
                raise ValueError("inspiration.cancel_state_invalid")
            request = _contract(StandardTaskCancelRequest, {
                "schema_version": "2.0", "operation": "llm.task.cancel",
                "caller_idempotency_key": key, "execution_ref": record["execution_ref"],
                "reason": "灵感组件已结束或清空本次生成，不再接收该任务结果。",
            }).model_dump(mode="json")
            # User stop wins any later completion, even if cancellation transport fails.
            with self.database.transaction() as db:
                changed = db.execute("UPDATE mobile_inspiration_rounds SET cancel_requested=1,cancel_idempotency_key=?,status='cancelling' WHERE round_id=? AND workspace_id=? AND execution_ref=? AND status IN ('running','cancelling') AND report_json IS NULL",
                                     (key, round_id, self.scope.workspace_id, record["execution_ref"])).rowcount
                if changed != 1:
                    raise ValueError("inspiration.cancel_commit_conflict")
        response = _contract(StandardTaskCancelResponse, self.workbench.call_component(request))
        with self._authorized_store():
            if (response.caller_idempotency_key != key
                    or response.execution_ref != record["execution_ref"]):
                raise ValueError("inspiration.cancel_scope_mismatch")
            # Even already_terminal/not_found is not a component terminal report.
            return self._view(self._read(round_id))

    @_serialized_operation
    def get(self, round_id, *, refresh=True):
        with self._authorized_store():
            record = self._read(round_id)
            abandonment = lookup_cold_start_inspiration(self.formal_host, round_id)
            if abandonment is not None:
                return self._view(record, abandonment)
            if record["status"] == "submitting" and record["execution_ref"] is None:
                self._recover_interrupted_admissions()
                record = self._read(round_id)
        if refresh and record["execution_ref"] and not record["acked"]:
            request = json.loads(record["request_json"])
            if record["report_json"]:
                report = TerminalReport.model_validate_json(record["report_json"])
            else:
                pulled = _contract(StandardTaskTerminalReportPullResponse, self.workbench.call_component({"schema_version": "2.0", "operation": "llm.task.terminal-report.pull", "execution_ref": record["execution_ref"], "limit": 1}))
                if len(pulled.reports) > 1:
                    raise ValueError("inspiration.delivery_limit_exceeded")
                report = next(iter(pulled.reports), None)
            if report is not None:
                with self._authorized_store():
                    self._bind_report(report, record, request)
                    if not record["report_json"]:
                        self._commit_report(record, report, request)
                        record = self._read(round_id)
                self._ack_committed(record, report)
        with self._authorized_store():
            return self._view(self._read(round_id))
