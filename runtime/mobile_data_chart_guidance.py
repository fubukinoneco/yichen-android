"""Bounded, on-demand chart authoring guidance; no source-data inference."""
from __future__ import annotations

from copy import deepcopy


COMMON_TEXT_FIELDS = ("title", "note_id", "audience", "question", "prototype", "object", "angle", "purpose", "source", "limits")
ROLE_FIELDS = ("object", "angle", "purpose")
NAVIGATE_FIELDS = ("need", "trigger_evidence", "expected_gain")

STAGE_GUIDE = (
    "先复用本轮仍有效的材料、表单及已披露且授权仍有效的同版本完整工具定义，不为确认而重复describe/read/form。"
    "同阶段、参数已知且互不依赖的调用可在现有工具批次中提交；依赖前一步返回值的调用必须等待结果，不合并阶段。"
    "后续步骤失败不重做已成功步骤；发送结果未知不得重试。"
    "navigate必须给trigger、need、trigger_evidence、expected_gain；persistent_confusion另给prior_explanation_refs和confusion_evidence。"
    "select只需session和selection；单图推荐仅{id:'bars',branch:'bar.general.v2'}，id是自定实例名，branch才是导航完整类型标识。"
    "多图另给各图object/angle/purpose、single_insufficient、pairwise全部图对差异。"
    "submit提交registrations；已选branch/type及角色字段省略即可继承，若重填必须原文一致。"
    "form只读单一branch的完整表单和模板，不创建会话、不出图。exit给reason。"
)

REGISTRATION_GUIDE = (
    "模板不是可直接执行的数据：空字符串/null/空数组须按真实材料填全，不能用模板值捏造事实。"
    "需有id、title、note_id、正整数note_version、audience、question、prototype、object、angle、purpose、source、limits、semantics、data。"
    "source明确实录/计划/模拟及来源；缺乏事实或分支语义时先澄清/退出。"
    "submit中已选定的branch/type和object/angle/purpose可省略继承，若填写必须原文一致。"
)

_DATA_TEMPLATES = {
    "text_custom": {"document": {"paragraphs": [{"id": "p_title", "text": ""}, {"id": "p_body", "text": ""}]},
        "canvas": {"width": 960, "height": 1280}, "blocks": [
            {"id": "title", "order": 1, "refs": ["p_title"], "x": 44, "y": 36, "width": 872, "height": 120, "role": "title"},
            {"id": "body", "order": 2, "refs": ["p_body"], "x": 44, "y": 180, "width": 872, "height": 1040, "role": "body"}]},
    "text_reading": {"document": {"paragraphs": [{"id": "p_title", "text": ""}, {"id": "p_body", "text": ""}]},
        "locator_kind": "paragraph", "title_ref": "p_title", "sections": [{"id": "section_1", "paragraphs": [{"ref": "p_body", "role": "body"}]}]},
    "table": {"width": 960, "columns": [{"id": "label", "label": "", "width": 2, "align": "left"},
        {"id": "value", "label": "", "width": 1, "align": "right"}], "rows": [{"id": "row_1", "cells": ["", None]}], "notes": []},
    "architecture": {"components": [{"id": "component_1", "label": "", "type": None}], "connections": []},
    "workflow": {"lanes": [{"id": "lane_1", "label": ""}],
        "nodes": [{"id": "step_1", "label": "", "type": None, "lane": "lane_1", "col": 0}], "edges": []},
    "sequence": {"participants": [{"id": "actor_1", "label": "", "type": None},
        {"id": "actor_2", "label": "", "type": None}], "messages": [{"from": "actor_1", "to": "actor_2", "label": ""}]},
    "dataflow": {"stages": [{"label": ""}, {"label": ""}],
        "nodes": [{"id": "node_1", "label": "", "type": None, "stage": 0, "row": 0},
            {"id": "node_2", "label": "", "type": None, "stage": 1, "row": 0}],
        "flows": [{"from": "node_1", "to": "node_2", "label": ""}]},
    "lifecycle": {"states": [{"id": "state_1", "label": "", "type": None}, {"id": "state_2", "label": "", "type": None}],
        "mainPath": ["state_1", "state_2"], "transitions": [{"from": "state_1", "to": "state_2", "label": ""}]},
    "erd": {"entities": [{"id": "entity_1", "label": ""}], "relationships": []},
    "class": {"types": [{"id": "class_1", "label": "", "kind": None}], "relationships": []},
    "tree": {"nodes": [{"id": "root", "label": ""}, {"id": "child_1", "label": "", "parent": "root"}]},
    "timeline": {"meta": {"timezone": "", "evidence": ""}, "events": [{"id": "event_1", "at": "", "title": ""}]},
    "waterfall": {"meta": {"unit": "", "evidence": ""}, "spans": [{"id": "span_1", "name": "", "start": None, "duration": None}]},
    "mindmap": {"id": "root", "label": "", "intro": "", "basis": {"type": "", "logic": "", "why": ""},
        "children": [{"id": "leaf_1", "label": "", "intro": "", "basis": None, "children": []}]},
    "line": {"source": "", "unit": "", "xLabel": "", "yLabel": "", "xType": "",
        "values": [{"x": None, "y": None}]},
    "bar": {"source": "", "unit": "", "xLabel": "", "yLabel": "", "values": [{"x": "", "y": None}]},
    "pie": {"source": "", "unit": "", "denominator": {"label": "", "value": None},
        "exhaustive": None, "mutuallyExclusive": None, "values": [{"x": "", "y": None}]},
}

_DATA_HINTS = {
    "text_custom": {"minimum": "一次提交完整document与blocks，逐段原样引用且各一次、顺序不变。模型决定块数/位置/尺寸/比例，不是固定模板。只支持文本块，实际测量越界/重叠/溢出集中反馈，不暗改字或缩字号。"},
    "text_reading": {"locator_kind": ["time", "paragraph"],
        "minimum": "仅排版已成稿文字；有真实时间用time，没有时间的文章用可核验原文段落paragraph，source_ref可回查；无证据不补时间。优先一长图，测量超限才两张，仍超限明确失败、不截文。普通回答不自动转图。"},
    "table": {"minimum": "独立结构化表格，columns/rows/cells按原数据；null保持空白，精确数值建议字符串。列宽为比例，整行分页并保留表头，最多两张，不嵌图。"},
    "architecture": {"components[].type": ["frontend", "backend", "database", "external", "security"],
        "minimum": "至少1个component；connections两端引用已有id。"},
    "workflow": {"nodes[].type": ["frontend", "backend", "database", "cloud", "security", "messagebus", "external"],
        "edges[].role": ["main", "branch", "async", "return", "error"], "minimum": "至少1个lane和node，lane引用已列id，col为0至5整数。"},
    "sequence": {"participants[].type": ["external", "frontend", "backend"],
        "messages[].variant": ["default", "return"], "minimum": "至少2个participant和1条message；顺序即消息顺序，y由工具补。"},
    "dataflow": {"nodes[].type": ["external", "backend", "database"],
        "minimum": "2至5个stage，至少2个node；stage是从0开始的阶段索引，row为非负整数。"},
    "lifecycle": {"states[].type": ["start", "active", "waiting", "decision", "success", "failure", "neutral", "external"],
        "minimum": "至少2个state和2个mainPath引用；mainPath相邻状态须有transition。"},
    "erd": {"relationships[].fromCardinality": ["one", "many"], "relationships[].toCardinality": ["one", "many"],
        "minimum": "至少1个entity；概念级可无attributes。若填FK，references须为实体.属性。"},
    "class": {"types[].kind": ["class", "abstract", "interface", "enum", "record"],
        "relationships[].kind": ["dependency", "association", "inheritance", "realization", "composition", "aggregation"],
        "minimum": "至少1个type；关系两端引用已有id，inheritance方向为具体类到一般类。"},
    "tree": {"minimum": "至少1个节点，恰好1个无parent的根；其余parent引用已有节点，连通无环。"},
    "timeline": {"meta.evidence": ["observed", "illustrative"],
        "minimum": "至少1个event；at为带Z或时区偏移的完整ISO日期时间；不把只有年份的材料补造为精确时间。"},
    "waterfall": {"meta.evidence": ["measured", "illustrative"],
        "minimum": "至少1个span，start和duration须非负同单位；不是财务累计瀑布图。"},
    "mindmap": {"minimum": "data直接为根节点；非叶basis填type/logic/why，叶basis=null。ID全图唯一，不捏造MECE结论。"},
    "line": {"xType": ["temporal", "quantitative", "ordinal"],
        "minimum": "y为有限数或null；保留缺失值，不补0；日期递增，日期时间有时区。"},
    "bar": {"minimum": "y须有限数，null不能删除或补0；说明真实缺失情况并澄清。"},
    "pie": {"minimum": "分母>0；各值非负且合计等于分母；互斥、穷尽须有解释，不用默认true代替证据。"},
}


def registration_template(selected, form):
    value = {"id": selected["id"], "branch": selected["branch"], "type": selected["type"],
        **{field: "" for field in COMMON_TEXT_FIELDS if field not in selected}, "note_version": None,
        "semantics": {key: "" for key in form["semanticFields"]}, "data": deepcopy(_DATA_TEMPLATES[selected["type"]])}
    return value


def locked_fields(selected):
    return {"id": selected["id"], "fields": ["branch", "type", *(key for key in ROLE_FIELDS if key in selected)],
        "rule": "模板已省略选型时填写的角色字段；沿用已选值。若自行重填锁定字段，必须原文一致，不能换同义词。"}


def data_hints(chart_type):
    return deepcopy(_DATA_HINTS[chart_type])


def next_call(tool, request):
    return {"tool": "beichen_data_chart_" + tool, "arguments": {"request": request}}


def form_output(entry, form, branch, session, tool):
    item = next(item for item in entry["navigation"] if item["id"] == branch)
    selected = {"id": "chart_1", "branch": branch, "type": item["type"]}
    request = {"session": session, "registration": registration_template(selected, form)}
    return {"stage": "form", "branch": branch, "type": item["type"], "form": form,
        "registration": entry["registration"], "input_guide": REGISTRATION_GUIDE,
        "data_hints": data_hints(item["type"]),
        "template_is_not_data": True, "template_policy": "示意节点ID/空容器只展示结构，不代表事实；按真实材料增删节点并填全，不得直接执行。明确模拟测试才可造模拟数据并标注来源。",
        "session_changed": False,
        "next_call_requires_definition": ["beichen.data_chart.render"] if tool == "design_stage" else [],
        "next_call": next_call("render", request),
        "next": ("填写模板中的真实材料后调用render；这次只读没有开始会话。若类型未定先navigate，不必重复读取同一份表单。"
            + ('尚未披露render时先调用beichen_describe_capability，参数'
                '{"name":"beichen.data_chart.render","target_kind":"tool"}；已读则不重复。'
                if tool == "design_stage" else ""))}


def delivery_guidance(chart_refs, idempotency_key):
    return {"next_action": "send_if_needed", "next_call_optional": True,
        "next_call_requires_definition": ["beichen.data_chart.send"],
        "next_call": {"tool": "beichen_data_chart_send", "arguments": {
            "chart_refs": chart_refs, "idempotency_key": idempotency_key}},
        "next": ("生成已完成但未发送。只有决定发送时才执行next_call，不自动调用；"
            "尚未精读send工具定义时先调用beichen_describe_capability，参数"
            '{"name":"beichen.data_chart.send","target_kind":"tool"}；已读且授权仍有效则不重复。'
            "send的chart_refs和idempotency_key是顶层参数，不包在request/registration中，也不再调用render。"
            "此键由本次chart_refs固定派生，同次发送重试复用原键，不另取新键；结果未知不得重试。"
            "可先讲解再send，也可send后继续讲解；prepared仅表示已交原回复链，不能声称已送达。")}


def repair_payload(code, issues=None, *, tool=None):
    suffix = code.removeprefix("mobile.data_chart.")
    known = {
        "selection_identity_invalid": ({"path": "request.selection[].branch", "rule": "使用navigation的完整类型标识，例如bar.general.v2；不是bar/general。实例id另取bars等无点号的名字，且彼此唯一。"},),
        "invalid_instance": ({"path": "request.selection[].id", "rule": "会话/实例标识必须以小写字母开头，只用小写字母、数字、下划线、连字符，最多64字符；类型标识填branch。"},),
        "selected_role_changed": ({"path": "request.registrations[].object|angle|purpose", "rule": "选型已锁定该字段；删去重复字段即可沿用原值，或逐字复用，不要同义改写。"},),
        "registration_identity_changed": ({"path": "request.registrations[].branch|type", "rule": "省略即可沿用选型结果，不要改类型。"},),
        "unselected_instance": ({"path": "request.registrations[].id", "rule": "原样使用select返回的实例id，一张已选图对应一份登记。"},),
        "explicit_chart_type_required": ({"path": "request.registration.branch|type", "rule": "指定一种有效图型；完整表单可先用render的action=form和branch读取，不必创建三阶段会话。"},),
        "one_registration_per_selected_chart": ({"path": "request.registrations", "rule": "每张已选图提交一份登记，id对应select结果，不增删实例。"},),
        "pairwise_required": ({"path": "request.pairwise", "rule": "多图为每一对不同实例填写一条{ids:[实例id,实例id],distinction:解释任务差异}，不得遗漏或重复。"},),
        "duplicate_explanatory_role": ({"path": "request.selection[].object|angle|purpose", "rule": "多图须有不同解释任务；对象、角度、目的至少一项不同，否则只画一张。"},),
        "registration_fields_invalid": ({"path": "request.registrations[]", "rule": "只提交公开registration字段，不添加脚本或未知字段；按返回模板填写。"},),
        "session_exists_or_expired": ({"path": "request.session", "rule": "不要盲目换会话重画。已开始用原会话继续下一阶段；已过期或结果未知不重放。"},),
        "session_expired_or_missing": ({"path": "request.session", "rule": "原会话缺失或过期；不可用旧提交盲重放。只读form无需已创建会话。"},),
    }
    if not issues:
        issues = list(known.get(suffix, ()))
    next_step = "只修正列出的输入条件并沿原会话继续；不猜造数据、不重新发送已成功附件。结果未知或过期时不得重放。"
    if tool == "render" and issues:
        next_step += ("render只读表单或生成图片，不发送。若已有status=completed且有效images，"
            "发送应沿该结果的可选next_call另行调用beichen_data_chart_send；不要在registration中填图片引用或重做已成功生成。")
    return {"error_code": code, "issues": list(issues), "next": next_step}
