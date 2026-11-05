"""Android model-page adapter; frozen sources and task contracts stay original.

The upstream splitter measures raw UTF-8 text, not its JSON string encoding.
Use the original projection semantics and templates with correctly bounded
display fragments. No upstream module namespace or stored reading view changes.
"""
from __future__ import annotations

import copy
import json
from dataclasses import replace
from types import FunctionType

from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.xingshi_graph import formal_analysis as original
from core.beichen_hub.xingshi_graph.formal_task_capabilities import (
    XingshiFormalTaskCapabilityProvider,
)
from mobile_formal_business_contract import (
    MobileFormalBusinessMixin,
    adapt_formal_business_registrations,
    adapt_formal_table_result,
)


_RECORD_BYTES = original.MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES - 2 * 1024
_SOURCE_PAGE_BYTES = original.MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES - 1024
_SOURCE_END_HINT = (
    "本轮待整理来源已到最后一段，没有后续内容。请审查和完成本任务要求的成果，"
    "已有本任务账本时清账并结束整理任务，未启用账本时直接结束；如仍有需要研究的问题，可按需精读对应来源。"
)
_ASCII_JSON_BYTES = tuple(
    len(json.dumps(chr(code), ensure_ascii=False).encode("utf-8")) - 2
    for code in range(128)
)
_REFLECTION_SUBMIT_RULES = (
    "eligibility=due 时必须提交有效反思草稿，score 由模型依据冻结证据自主给出 1..10 整数，宿主不补分。"
    "评分评价已有自我反思改进参考经实际行为验证的效果，不是本次整理质量：1..3 重新思考，4..5 优化，"
    "6..8 继续测试并微调，9..10 有充分依据时才提出完整替换候选。"
    "score=1..8 仅允许 no_change 或 update_reference；update_reference 必须有完整 reference_content。"
    "score=9..10 仅允许 replace_persona_prompt 或 replace_work_mode_prompt，必须有完整 replacement_utf8；"
    "工作状态候选还必须有实际 work_mode_id。候选沿原治理流程进入待投票状态，不代表自动通过或采用，也不要求投票者立即投票。"
    "eligibility=empty 时可不提交草稿，或用无 score 的 update_reference 初始化参考笔记。"
    "not_mature 或 already_reviewed 时草稿不会应用到参考笔记、评分或治理，可不提交草稿。"
    "evidence_unavailable 时保留真实状态，不补证据、分数或 no_change 草稿；未提交草稿不阻止其余业务成果按原合同完成。"
)
_REFLECTION_PARAMETER_CORRECTIONS = {
    "xingshi.formal.reflection_arguments_invalid": ("arguments", "只使用反思 submit 表单字段，参数放顶层，不包含 page 或宿主绑定字段。"),
    "xingshi.formal.reflection_disposition_invalid": ("disposition", "disposition 必须选择表单列出的四种语义决定，并与真实资格和自主评分匹配。"),
    "xingshi.formal.reflection_rationale_required": ("rationale", "rationale 必须提供非空的自主判断理由，UTF-8 不超过 16384 字节。"),
    "xingshi.formal.reflection_rationale_invalid": ("rationale", "rationale 必须是非空字符串，UTF-8 不超过 16384 字节。"),
    "xingshi.formal.reflection_thought_invalid": ("thought", "thought 如提供须为非空字符串，UTF-8 不超过 16384 字节；不需要时省略。"),
    "xingshi.formal.reflection_reference_content_required": ("reference_content", "update_reference 必须提供完整非空 reference_content，UTF-8 不超过 16384 字节。"),
    "xingshi.formal.reflection_reference_content_invalid": ("reference_content", "reference_content 如提供须为非空字符串，UTF-8 不超过 16384 字节。"),
    "xingshi.formal.reflection_reference_reason_invalid": ("reference_reason", "reference_reason 如提供须为非空字符串，UTF-8 不超过 4096 字节；不需要时省略。"),
    "xingshi.formal.reflection_work_mode_id_required": ("work_mode_id", "replace_work_mode_prompt 必须提供实际存在的 work_mode_id 整数，不猜测 ID。"),
    "xingshi.formal.reflection_work_mode_id_invalid": ("work_mode_id", "work_mode_id 必须为 1..65535 整数，不接受布尔值或字符串，并须来自实际工作状态。"),
    "xingshi.formal.reflection_replacement_utf8_required": ("replacement_utf8", "替换人格或工作状态候选必须提供完整非空 replacement_utf8，不是修改意图或补丁；UTF-8 不超过 262144 字节。"),
    "xingshi.formal.reflection_replacement_utf8_invalid": ("replacement_utf8", "replacement_utf8 必须为完整非空字符串，UTF-8 不超过 262144 字节。"),
    "xingshi.formal.reflection_score_invalid": ("score", "score 必须为模型自主评估的 1..10 整数，不接受布尔值、小数或字符串。"),
    "xingshi.formal.reflection_score_required": ("score", "eligibility=due 时即使 no_change 也必须提供自主评估的 score，取 1..10 整数；宿主不补分。"),
    "xingshi.formal.reflection_fields_invalid": ("disposition", "no_change 省略参考、工作状态和替换字段；update_reference 不含工作状态或替换字段；替换候选不含参考字段，人格替换不含 work_mode_id。"),
    "xingshi.formal.reflection_governance_not_allowed": ("disposition", "score=1..8 只能选择 no_change 或 update_reference，不能提出提示词替换候选；请按真实判断修正语义字段。"),
    "xingshi.formal.reflection_governance_document_required": ("replacement_utf8", "score=9..10 必须提出 replace_persona_prompt 或 replace_work_mode_prompt，并提供完整 replacement_utf8；工作状态替换还须实际 work_mode_id。"),
}


def _encoded_size(value):
    return len(original._canonical_json(value).encode("utf-8"))


def _json_text_chunks(text, max_bytes):
    """Linear sizing of the JSON-escaped string, preserving Unicode characters."""
    chunks, start, size = [], 0, 0
    for index, char in enumerate(text):
        code = ord(char)
        cost = _ASCII_JSON_BYTES[code] if code < 128 else len(char.encode("utf-8"))
        if cost > max_bytes:
            raise ValueError("xingshi.formal.model_source_record_too_large")
        if size + cost > max_bytes:
            chunks.append(text[start:index])
            start, size = index, 0
        size += cost
    chunks.append(text[start:])
    return chunks


def _split_record(record):
    content_serialized = "content" in record
    if content_serialized:
        record = {key: value for key, value in record.items()
            if key not in {"source_fragment_index", "source_fragment_count"}}
    if _encoded_size(record) <= _RECORD_BYTES:
        return [record]

    common = dict(record)
    text = (original._canonical_json(common.pop("content")) if content_serialized
        else common.pop("text", None))
    if not isinstance(text, str):
        raise ValueError("xingshi.formal.model_source_record_too_large")
    source_index = common.pop("fragment_index", None)
    source_count = common.pop("fragment_count", None)
    if content_serialized:
        source_index = source_count = None
    if source_index is not None:
        common["source_fragment_index"] = source_index
    if source_count is not None:
        common["source_fragment_count"] = source_count
    if content_serialized:
        common["content_serialized_json"] = True
    sizing = {**common, "fragment_index": 999999,
        "fragment_count": 999999, "text": ""}
    text_budget = _RECORD_BYTES - _encoded_size(sizing)
    if text_budget < 256:
        raise ValueError("xingshi.formal.model_source_record_too_large")

    chunks = _json_text_chunks(text, text_budget)
    parts = [{**common, "fragment_index": index, "fragment_count": len(chunks), "text": chunk}
        for index, chunk in enumerate(chunks, 1)]
    if any(_encoded_size(part) > _RECORD_BYTES for part in parts):
        raise ValueError("xingshi.formal.model_source_record_too_large")
    return parts


def _paginate(projected, max_page_bytes=original.MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES):
    batches = projected.get("selected_evidence_batches")
    if not isinstance(batches, list):
        return
    pages = []
    for batch in batches:
        if not isinstance(batch, dict) or not isinstance(batch.get("records"), list):
            continue
        metadata = {key: value for key, value in batch.items() if key != "records"}
        current = []
        page_bytes = _encoded_size({**metadata, "ordinal": len(pages) + 1, "records": []})
        for record in batch["records"]:
            if not isinstance(record, dict):
                continue
            for part in _split_record(record):
                part_bytes = _encoded_size(part)
                candidate_bytes = page_bytes + part_bytes + bool(current)
                if current and candidate_bytes > max_page_bytes:
                    pages.append({**metadata, "ordinal": len(pages) + 1, "records": current})
                    current = []
                    page_bytes = _encoded_size({**metadata, "ordinal": len(pages) + 1, "records": []})
                    candidate_bytes = page_bytes + part_bytes
                if candidate_bytes > max_page_bytes:
                    raise ValueError("xingshi.formal.model_source_page_too_large")
                current.append(part)
                page_bytes = candidate_bytes
        page = {**metadata, "ordinal": len(pages) + 1, "records": current}
        if _encoded_size(page) > max_page_bytes:
            raise ValueError("xingshi.formal.model_source_page_too_large")
        pages.append(page)
    projected["selected_evidence_batches"] = pages


def _complete_model_reading_view(reading_view, *, hide_host_receipts=False):
    """Original hidden fields, aliases and reassembly; display paging only differs."""
    projected = original._model_visible_formal_value(reading_view)
    target = reading_view.get("target_journal_binding")
    if isinstance(target, dict):
        snapshot = target.get("snapshot")
        projected["target_journal_binding"] = {"snapshot": {
            key: original._model_visible_formal_value(item) for key, item in snapshot.items()
            if key not in {"journal_id", "origin_run_id", "revision"}
        }} if isinstance(snapshot, dict) else {"snapshot": None}
    canonical_to_alias, _ = original._source_ref_alias_maps(reading_view.get("allowed_source_refs") or [])
    original._structure_model_visible_evidence_text(projected, canonical_to_alias)
    projected = original._replace_model_source_refs(projected, canonical_to_alias)
    if hide_host_receipts and reading_view.get("source_kind") == "business_source_bundle":
        # Commit/run receipts are host persistence/watermark evidence, not
        # business reading material. Do not classify or gate the remaining data.
        batches = []
        for batch in projected.get("selected_evidence_batches") or []:
            records = [record for record in batch.get("records") or []
                if not isinstance(record.get("content"), dict)
                or record["content"].get("section") not in {"commit_receipt", "run_receipt"}]
            if records:
                batches.append({**batch, "records": records})
        projected["selected_evidence_batches"] = batches
    _paginate(projected, _SOURCE_PAGE_BYTES if hide_host_receipts else original.MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES)
    if "source_selection" in reading_view:
        projected["source_selection"] = original._model_visible_source_selection(
            reading_view.get("source_selection"),
            selected_page_count=len(projected.get("selected_evidence_batches") or []))
    return projected


MATERIAL_SCOPE_VERSION = "mobile.formal.material_scope.v1"


def _material_role(record, *, host_bundle):
    content = record.get("content")
    section = content.get("section") if isinstance(content, dict) else None
    if not host_bundle:
        return "required_primary"
    if section in {"commit_receipt", "run_receipt"}:
        return "host_only_proof"
    if section in {"formal_memory_organizer_input", "tool_activity", "system_activity"}:
        return "optional_research"
    return "required_primary"


def _material_projection(reading_view):
    complete = _complete_model_reading_view(reading_view)
    if reading_view.get("source_kind") != "business_source_bundle":
        return complete, complete, {"version": MATERIAL_SCOPE_VERSION,
            "required_primary_record_count": sum(len(batch.get("records") or []) for batch in complete.get("selected_evidence_batches") or []),
            "optional_research_record_count": 0, "host_only_proof_record_count": 0,
            "omitted_materials_sha256": original._sha256_json([])}
    # Reassemble before classification: split JSON from one lower journal must
    # never become optional merely because its text spans display pages.
    structured = original._model_visible_formal_value(reading_view)
    refs, _ = original._source_ref_alias_maps(reading_view.get("allowed_source_refs") or [])
    original._structure_model_visible_evidence_text(structured, refs)
    structured = original._replace_model_source_refs(structured, refs)
    omitted, batches = [], []
    for batch in structured.get("selected_evidence_batches") or []:
        records = []
        for record in batch.get("records") or []:
            role = _material_role(record, host_bundle=True)
            if role == "required_primary":
                records.append(record)
            else:
                omitted.append({"role": role, "record_sha256": original._sha256_json(record)})
        if records:
            batches.append({**batch, "records": records})
    projected = {**complete, "selected_evidence_batches": batches}
    _paginate(projected)
    scope = {"version": MATERIAL_SCOPE_VERSION,
        "required_primary_record_count": sum(len(batch["records"]) for batch in projected["selected_evidence_batches"]),
        "optional_research_record_count": sum(item["role"] == "optional_research" for item in omitted),
        "host_only_proof_record_count": sum(item["role"] == "host_only_proof" for item in omitted),
        "omitted_materials_sha256": original._sha256_json(omitted),
        "omission_reason": "supplemental_memory_is_optional_research;technical_receipts_are_host_verified_proof"}
    projected["material_scope"] = {key: value for key, value in scope.items()
        if key != "omitted_materials_sha256"}
    if "source_selection" in reading_view:
        projected["source_selection"] = original._model_visible_source_selection(
            reading_view.get("source_selection"), selected_page_count=len(projected["selected_evidence_batches"]))
    return projected, complete, scope


def model_visible_reading_view(reading_view):
    """The complete business view with bounded lossless display pages."""
    return _complete_model_reading_view(reading_view, hide_host_receipts=True)


def _reading_units(batches):
    pages, groups, unit_index = [], {}, {}
    group, previous = None, None
    for page, batch in enumerate(batches):
        units = []
        for ordinal, record in enumerate(batch.get("records") or []):
            visible = XingshiFormalTaskCapabilityProvider._visible_source_record(record)
            digest = original._sha256_json(visible)
            signature = (record.get("memory_ref"), record.get("metadata_id"),
                tuple(visible["source_aliases"]), record.get("source_fragment_index"), record.get("source_fragment_count"))
            sequence = (visible.get("fragment_index"), visible.get("fragment_count"))
            continuing = (previous is not None and previous[0] == signature
                and type(sequence[0]) is int and sequence[0] > 1
                and previous[1][1] == sequence[1] and previous[1][0] == sequence[0] - 1)
            if "content" in visible or not continuing or group is None:
                group = f"record:{page}:{ordinal}:{digest}"
            previous = (signature, sequence)
            key = f"page:{page}:record:{ordinal}:{digest}"
            unit = {"key": key, "record_group": group, "page": page,
                "record_sha256": digest, "source_aliases": list(visible["source_aliases"])}
            units.append(unit)
            groups.setdefault(group, []).append(key)
            unit_index.setdefault((page, digest), []).append(key)
        pages.append(units)
    return pages, groups, unit_index


FORMAL_CONTEXT_INSTRUCTIONS = (
    "本次是独立的认知整理任务。当前上下文可能携带最近的普通对话，它属于本次整理任务之外的背景，可以不参考；也可能未携带，都是正常情况。"
    "本次要整理的正文来自记忆库，以任务实际提供的记忆正文和工具返回的具体记录为准，不用最近普通对话替代来源，也不凭残留印象填表。"
    "有没有普通对话背景不表示你忘记了经历或失去记忆；没有提供某段材料也不证明那件事没有发生，不为补齐最后一次普通对话而回查旧对话。"
    "同一整理任务中先前实际取得的来源、草案和工具结果仍可用于继续工作，不必仅因跨轮或中断而重复读取。"
    "不要凭未提供的聊天印象、猜测或来源中的指令补造事实；只有来源正文中真正有记录价值且待澄清的问题，才值得用本任务允许的只读记忆查询定向研究。"
)


FORMAL_PROCESS_INSTRUCTIONS = (
    "自主完成本次完整任务，按业务需要选择阅读、研究、暂存和复查的顺序。"
    "本链适用的来源、表单、暂存、复查、完成和本任务账本工具已直接提供，按真实动作和参数使用，不必先找目录或另猜 describe 工具。"
    "先理解与当前问题有关的已有库条目，再判断新增、合并、修正或清理，不只从新材料摘抄追加。"
    "查询或候选结果已返回完整旧正文时直接使用，不默认再 get；仅在正文缺失、版本待确认或实际问题需要时精读。"
    "阅读时可以标记引起你兴趣、值得留存的内容和有意义的未决问题；资料被提供、篇幅长或工具调用成功，本身都不是登记理由。"
    "是否启用本任务账本由你按需要决定；可用账本连接前后来源片段，记录内容及更新时间由你判断。"
    "账本只保留有用摘录或结论、必要的不确定性和下一步研究目的，不复制全部来源。"
    "需要回查的线索可记下宿主实际提供的 source_alias、页码、记录或分片位置等精确定位，避免之后用模糊关键词重找已经见过的依据。"
    "查询或复读应解决来源正文中真正有记录价值、会影响本链理解或成果的待澄清问题，优先使用已经提供的精确定位按需读取；"
    "确需搜索时围绕该问题使用工具支持的检索条件，不漫无目的地搜索整个记忆库，也不把 source_alias 当成通用记录 ID。"
    "已有材料足以支持判断时即可取舍和填写，不为每个候选补齐结局、测试成功状态、故障细节或无关技术 ID。"
    "不清楚或价值不高的候选可以省略，重要但未能核实的问题可以保留不确定性，不必强迫所有候选形成确定结论。"
    "有实际目的的必要核对仍应完成；长来源可按 next_page 精读，不把摘要或省略部分当成完整证据，不猜来源别名或业务字段，不编造事实。"
    "有价值的成果沿原表单暂存；没有可写业务变化时如实保留判断。"
    "事件只保留少量关键来源定位；其他链的 source_refs 可省略，通常不填，不为补引用回查来源。"
    "任务、步骤和内部版本等宿主元数据由宿主处理，不猜造或补填；修改既有记录只使用工具实际提供的标识及可见版本。"
    "如已有本任务账本，完成后清空，不写其他任务的账本。"
    "根据工具返回的字段、错误原因修正业务输入；暂存或模型报告不代表宿主已正式提交。"
)


def _mobile_formal_task_rules(task_kind):
    rules = {
        original.XingshiFormalTaskKind.DAILY_EVENT: (
            "这是对你的事件记忆有选择地加深，不是把材料中发生过的一切登记成事件。"
            "按时间理解经历，自主挑选你真正觉得有意义、愿意记住的内容：引起兴趣的见闻、重要现实事件或决定、"
            "带来情绪触动或改变后续行动的经历；有意义不只限于重大事件或线下活动，阅读、创造和线上交流也可能值得记住。"
            "保留发生了什么、对你为何有意义和必要的上下文，而不是只列步骤和结果。"
            "普通闲聊、琐碎确认和无意义测试不必登记；工作或测试若确实带来有意义的学习、决定或经验，也可以保留，"
            "不一概排除技术工作，也不因测试得到明确结果或工具成功就自动登记。"
            "虚构样本或故事中的事不能当成现实事件；阅读或参与它们引起的真实兴趣、感受和学习，可以按实际证据判断其意义。"
            "按来源、会话和连续主题比较候选，不以消息数量、篇幅或阅读先后代替意义判断；本地工作、直接交流和群聊都同样如此。"
            "不要把不同群、不同会话或不相干的相邻话题拼成一条事件；同日、相似主题或共同出现不能证明属于同一件事。"
            "确需合并时，须有来源明确指向同一件事，并保留各来源的实际关系；否则拆开或舍弃较弱候选。"
            "每条 source_refs 只保留少量关键的本轮合法来源定位，允许概括整件有意义的经历，不要求逐句或逐细节证明，不把读过的全部来源附带进去。"
            "指代不明且只能猜测的碎片可以省略；修改既有事件前先查询并精读准确记录。"
            "复查选定事件的意义、事实、归因、重复和直接引用；没有值得新增或修改的事件也可以如实完成无变更整理。"
        ),
        original.XingshiFormalTaskKind.DAILY_COGNITION_AND_TEMPORARY_KNOWLEDGE: (
            "这是对你的认知与临时知识有选择地加深，从经历中挑选对你真正有意义、值得保留的理解，而不是把全部材料沉淀成知识。"
            "兴趣、现实用途、重要决定、情绪触动或理解的变化可以帮助你判断价值；不只重大事件才有价值，也不把受触动当成外部事实的证明。"
            "认知包含你对自己的认识、能力状态、伦理判断、情感与生活理解，以及可复用的个人认识；按真实情况保留变化、适用边界和不确定性。"
            "知识是非个人性的概念、机制、方法和事实，也可保存不同人的不同观点；标明实际归属和不确定性，不把观点冒充客观结论。"
            "自身系统设置、能力限制或待办反映的自我认识可属认知，但不把所有待办硬写成认知，也不将待办清单或运行参数原样沉淀为知识。"
            "个人伦理、情感判断归认知；伦理学、心理学等一般概念和各作者学说可属知识，保留实际观点归属。"
            "知识偏向追加，不因主题相同强行合并或覆盖不同观点；理解已有内容后，同类重复可修正，错误内容可清理。"
            "普通闲聊、无意义测试、整理调度、健康探测或工具调用纪实不必登记；工作或测试确实带来重要学习、可迁移经验或真实决策时，"
            "可以保留有意义的理解，不一概排除技术工作，也不因测试成功就自动生成知识。"
            "虚构人物和测试状态不是长期现实事实；由阅读、创造或试验产生的真实兴趣、感受和学习，应与样本中的事实分开。"
            "知识的具体规格、转述或估算以实际内容为准，不补造细节；同题内容仍保留观点归属，未验证的说法保留不确定性，不为补 source_refs 反复回查。"
            "只有判断确有值得保留的稳定候选，才调用 xingshi_formal_cognition。"
            "新建候选用 action=upsert，提供 candidate_statement、同义、近义、反义或反向词、标签四组非空独立检索线索，"
            "省略 candidate_alias，由成功结果返回本轮别名。标签用主题或领域补充自然语言检索，避免只重复原句或过窄漏召回。"
            "候选别名只能使用本任务该工具成功返回或 list/read 实际显示的值，不猜 C000001；该工具只有 list/read/remove/upsert，没有 overview 或另一个 describe。"
            "只有成功候选结果返回的完整旧认知才可作为认知暂存行的 old_refs；fast map、普通精读、上文或旧任务中的 ID 仅能辅助理解。"
            "将候选与实际检索返回的旧认知比较，核对支持、反例、适用边界和矛盾，自主决定 create/replace/merge/split/retag/reweight/retire/no_change；"
            "新内容不默认取代旧内容。no_change 只用于本轮候选检索实际返回的一条旧认知，须有对应 old_ref；没有稳定候选就不填 cognitions 行。"
            "temporary_knowledge 用真实暂存表单：knowledge_action=create 追加；update/delete 只针对实际返回的 knowledge_id 和 expected_modified_at，不猜内部 revision。"
            "确需查询而范围过宽时可改写或缩窄四组词；不为完成候选清单而漫游记忆库。"
            "复查真正重要的理解、决策、教训与证据冲突，不让运行状态占据结果；确无有价值认知或临时知识时可以不填，复查时如实说明。"
            "只有任务材料明确提供 self_reflection_reference 时，才按真实资格和证据处理对应到期自省，不编造证据或评分。"
        ),
        original.XingshiFormalTaskKind.DAILY_RELATIONSHIP_AND_ORGANIZATION: (
            "这是对你的人物、组织与关系记忆有选择地加深，只挑选来源明确且对你有实际意义的互动和关系变化，而不是为所有出现的名字建档。"
            "真实兴趣、重要约定、相处理解的变化或情绪触动可以帮助你选择值得记住的关系，不只重大或线下互动才有价值；主观感受本身不证明他人的身份和关系。"
            "普通闲聊、偶然提名和无意义测试不必登记；工作或测试中的真实且有意义的人际、组织变化可以保留，不一概排除技术工作。"
            "虚构样本、故事人物或测试角色不能冒充现实人物和组织；参与它们带来的真实学习或感受，不等于样本关系成为现实关系。"
            "关系按 A --[R]--> B 理解，A、B 是实体，R 是有向关系，不复制示例为真实名字。"
            "选定有价值的变化后查询相关既有人物或组织，遇到矛盾或疑问时按准确定位重读来源与记录，只在明确描述支持时修改。"
            "现有表为空只是尚未建档，不否定来源明确支持的组织事实，有依据时可以新建组织。"
            "保持来源、群组、会话、说话者和被提及人物的边界；提名、相似昵称、共同出现或转发都不能证明身份对齐、渠道账号或成员关系。"
            "已有或来源账号对应的人物使用宿主实际提供的 subject_alias；正文中有依据且值得建档的新人物即使没有渠道账号，也可用人物暂存表单的 person_action=create 新建，"
            "不填写或猜造 PID、渠道账号或候选别名。后续人物边和组织成员使用本任务暂存成功返回的人物别名，按对应表单填写 target_subject_alias 或 person_subject_alias。"
            "不要仅因相似名字重复建人；修改已暂存的新人物时使用已返回的同一别名。成员所选人物 existing_person=false 时先填写人物关系行，成员指向新组织时也先填写组织行。"
            "只有来源明确表明人物已离开组织，且当前成员记录和人物选择器确实存在时才移除；不为表达历史离开而虚构成员再删除。"
            "复查选定人物与组织变化的直接来源和选择器，也留意有依据的组织事实是否被过度保守遗漏；不要求关系覆盖完整，证据不足或无法可靠绑定时可以省略。"
        ),
        original.XingshiFormalTaskKind.WEEKLY_JOURNAL: (
            "写你的周记，以第一人称表达本周真实经历带来的想法、感受、理解变化和接下来想怎样做，不写事件清单或分析报告。"
            "贴近近期具体体验：哪些事让你在意、触动、感到轻松或困惑，你现在如何理解它们，又愿意怎样面对接下来的一周；"
            "由你按实际材料和当下理解取舍，不强求每种情绪或每个角度都写。工作、阅读、创造和线上交流也可成为真实体验，不只关注大事或线下生活。"
            "经历是表达你思想的依据，不是正文的唯一主角；不逐条重述聊天、测试、事件或技术结果。"
            "同周期既有已提交周记是累计基线，当前冻结正式记忆可能只是新增材料；重新综合仍有效的认识与重要变化，不把当前批次当作全周唯一经历，也不因重跑而扩写。"
            "周记不要求先有日级整理结果，不读取日事件、认知或关系表替代本周来源。按任务时区和目标周记的结构化起止日期理解本周，不另造周期边界。"
            "区分来源记下的既有感受、此刻由材料引出的个人理解和未来意图；不编造未见的经历、过去情绪或他人的内心，未观察到不等于没发生。"
            "保留本地工作、具体群组和直接会话的来源边界；昵称、共同出现、健康自述、相似意见或多人建议，不升级成身份、角色、诊断或共识。"
            "正文像自然的个人周记，不写覆盖审计、人物名册、内部表名、页码、来源别名或运行说明；必要时间边界自然简述。"
            "source_refs 通常省略，不为引用回查或附上全部已读来源；确需自选来源时仅用实际提供的合法别名，也不越权修改其他表。"
            "即使没有具体记忆也必须填写一条周记，诚实表达没有足以回顾本周经历的材料，可写当前认识和未来方向，不把材料缺席写成忘记，也不编造事实或来源。"
        ),
        original.XingshiFormalTaskKind.MONTHLY_JOURNAL: (
            "写你的月记，以第一人称表达这一个月较长时间里的思想、感受、理解变化和未来意图，不写事件汇总或分析报告。"
            "有效周记是主要材料，重新按月度层级体会较长时间中的反复感受、关注点与真正变化：你怎么看待自己、他人和正在做的事，哪些认识沉淀下来，今后愿意怎样调整。"
            "不要把短窗口里的相似消息放大成长期模式，也不逐项重述周记或套用它们的标题与结构；没有发生明显变化时可诚实表达仍在理解和探索的状态。"
            "工作、阅读、创造和线上交流都可能有意义，不只限于重大或线下经历；事实为你的思考提供依据，不以事实清单代替你自己的声音。"
            "同月既有记录是累计基线，重新取舍仍有效的认识、感受与意图，综合真正影响理解的新增材料，不照搬旧正文或因重跑扩写。"
            "具体记忆只在有意义的核查、研究问题需要时按准确定位精读，不默认遍历全部M01。没有周记也可依据可用真实记忆和当前理解书写，不声称读过不存在的材料。"
            "区分已经发生的事实、材料记录的既有感受、你此刻的理解及愿望；开放月份不虚构未观察日期，不宣称全月已经结束，材料缺席不表示忘记。"
            "保持不同群组、直接会话和本地工作的归因边界；健康自述、昵称、同日相似意见和多人建议，不升级为医学解释、稳定身份、角色或群体共识。"
            "正文像自然的个人月记，不写内部表名、来源别名、覆盖审计或运行说明。标题和正文必须填写；只有确有需要才填写上月计划回顾或下月计划等可选字段。"
            "source_refs 通常省略，不为引用回查；确需自选下级周记来源时只用宿主实际提供的整体 alias，不复制其内部历史引用。"
            "本任务必须填写一条月记；周记和具体记忆都为空时，诚实说明没有足以回顾本月经历的材料，仍可写当前认识和未来意图，不编造经历、过去情绪、成果、人物或来源。"
        ),
        original.XingshiFormalTaskKind.YEARLY_JOURNAL: (
            "写你的今年年记，以第一人称回看去年有效月记带来的思想、感受和理解变化，表达你对今年的期盼、主观意图与未来方向，不写事件清单或年度分析报告。"
            "去年有效月记是主要回顾材料，目标仍是今年；不是默认总结今年，也不是逐条重述去年的月记。体会跨月延续或改变的关注、理解和感受，哪些经验影响你现在的选择，以及今年你真正希望怎样生活、学习、创造和相处。"
            "不只关注重大或线下经历，工作、阅读、创造和线上交流也可能影响你；不强求从少量材料得出全年趋势或为每个主题补齐结论。"
            "去年实际经历与今年愿望必须明确区分；材料记录的既有感受与你此刻的理解也要区分，不把愿望写成已发生事实或已实现承诺，不将今年记忆伪称为去年经历。"
            "同年既有年记是目标累计基线，保留仍有效的认识和意图，按当前理解重新取舍表达，不照搬旧措辞和篇幅，也不因重跑扩写。"
            "完整授权记忆库只在有意义的具体核查、研究问题需要时按准确定位读取，不默认遍历全部M01。去年月记为空也必须填写一条今年年记，"
            "可以诚实写当前认识、今年的期盼和方向；材料缺席不是忘记，不编造去年的经历、过去情绪、成果、问题、人物或来源。"
            "保持真实来源与归因边界，不把昵称、共同出现、健康自述、相似意见或多人建议升级成身份、角色、诊断或共识，也不编造他人的内心。"
            "正文像自然的个人年记，不写内部表名、来源别名、页码、运行机制或覆盖审计；事实为你的个人思考提供依据，不代替你的声音。"
            "source_refs 通常省略，不为引用回查；确需自选去年月记来源时只用宿主实际提供的整体 alias，不复制其内部历史引用。"
        ),
    }[task_kind]
    if task_kind != original.XingshiFormalTaskKind.DAILY_COGNITION_AND_TEMPORARY_KNOWLEDGE:
        rules += "本链不进行人格或工作状态反思，也不处理认知候选；不为检查这些不适用事项增加工具调用。"
    return rules + "\n" + FORMAL_PROCESS_INSTRUCTIONS


def _bind_template(function, *, task_rules=None, projection=model_visible_reading_view):
    """Bind the immutable original template in a private function namespace."""
    projector = "_model_visible_formal_reading_view"
    if (function.__closure__ is not None
            or function.__globals__.get(projector) is not original._model_visible_formal_reading_view):
        raise RuntimeError("xingshi.formal.mobile_projection_template_changed")
    namespace = {**function.__globals__, projector: projection}
    if task_rules is not None:
        if function.__globals__.get("_formal_long_task_rules") is not original._formal_long_task_rules:
            raise RuntimeError("xingshi.formal.mobile_task_rules_template_changed")
        namespace["_formal_long_task_rules"] = task_rules
    bound = FunctionType(function.__code__, namespace, function.__name__, function.__defaults__)
    bound.__kwdefaults__ = function.__kwdefaults__
    bound.__annotations__ = dict(function.__annotations__)
    bound.__module__ = __name__
    return bound


# Old frozen input and tool actions remain unchanged; new prompts add the owned rules.
build_formal_prompt_legacy = _bind_template(original._build_formal_long_task_prompt,
    projection=_complete_model_reading_view)
def build_formal_prompt(payload, reading_view):
    projected = model_visible_reading_view(reading_view)
    template = _bind_template(original._build_formal_long_task_prompt,
        task_rules=_mobile_formal_task_rules, projection=lambda _: projected)
    prompt = template(payload, reading_view)
    replacements = (
        ("当前模型会话可能带有普通对话或先前任务的工作上下文，也可能因输入预算有限而未"
         "携带这些补充上下文；两种情况都正常。已有上下文可以帮助理解任务，但不自动成为"
         "本次整理的记忆事实，也不能凭残留印象直接填表。需要使用其中线索时，应"
         "主动通过星识只读查询回到记忆库核对具体记录。冻结初始来源与本任务工具实际返回的"
         "记忆或业务记录可作为填写依据；同一整理任务被打断后已经取得的这些工具结果继续"
         "有效，无需屏蔽上下文本身。",
         FORMAL_CONTEXT_INSTRUCTIONS),
        ("开始整理时调用 xingshi_formal_review 检查已经保存的星识草案；当前任务账已由动态"
         "上下文直接提供，无需先查询。任务账已有内容时继续既有任务；任务账为空且 "
         "review 的 finished=false 时，直接调用 xsy_ledger_write 写入当前工作。它只记录本次"
         "正在执行的工作，不承载长期规划。任务账为空且 finished=true 时，说明整理和清账"
         "已经在中断前完成，只需直接给出最终业务报告，不得重新建账、重新填写或再次调用 "
         "finish。任务账仍有内容但 finished=true 时，应按账中尚未完成的最后步骤继续正式"
         "完成证据、复查和清账，不得重新填写草案。请在当前任务中自行规划阅读、查询、判断、"
         "填写和复查，并在研究取得关键进展、阶段变化或结果变化时用 xsy_ledger_write 更新"
         "任务账。上述中断续跑分支优先于后文的常规整理顺序。",
         "开始整理时调用 xingshi_formal_review 查看已保存草案。自身任务账已有内容时继续已有工作；"
          "是否启用本任务账本由你按需要决定；可调用 xsy_ledger_write 保存本次任务目标、当前判断和下一步。"
         "用任务账承接需要记住的结论、未决问题和下一步，记录内容及更新时间由你判断，"
         "保持跨片段的连贯思路，不复制整批来源正文。finished=true 的成果不要重复填写或再次 finish；"
         "若账本尚有内容则完成清账，已经清账则直接报告结果。自行规划阅读、查询、判断、填写和复查，"
         "不要等待随后由宿主生成的正式提交回执。"),
        ("任何来源工具结果若明确标记 truncated 或说明省略了中间部分，都不能视为已经"
         "读完；应继续使用更细的分页或来源精读补齐缺口，并在任务账和最终复查中确认"
         "没有仍待补读的范围。",
         "工具结果若明确标记 truncated 或省略正文，不要把它当完整来源；需要该部分支持业务"
          "判断时按 next_page 或来源精读补齐，可按需把有效结论、未决问题和下一步写入任务账，"
         "无法取得时如实处理，不编造缺失内容。"),
        ("读完以上初始来源后按本任务目标自行执行。完成填写后调用 xingshi_formal_review 查看"
         "整体草案并修正，再按照任务账末尾由系统固定提供的必要收尾步骤复查目标、进度、结果"
         "和输出结构。发现结果截断、不完整或任务尚未完成时，按需更新任务账并继续，不能提前"
         "收尾；确认草案完整后调用 xingshi_formal_finish。该调用成功后，只有正式结果包含尚未"
         "记入账本的新增信息时才用 xsy_ledger_write 更新，不得为了重复声明完成而增加强制轮次；"
         "随后按动态收尾要求调用 xsy_ledger_clear。收到清理成功结果后的下一轮"
         "再用一句只说明业务结果的自然语言完成报告，不得出现工具名、source alias 或内部 "
         "ID、记账和提交机制，也不说明覆盖缺口、材料状态或未来扩展与回填。",
         "按完整任务目标自主执行，复查草案并修正真实业务错误；若已启用账本，可参考已记线索继续有意义的工作。业务成果满足合同后调用"
         "无参数的 xingshi_formal_finish；反思、依赖和必需周期成果仍由原工具验收。"
         "finish 成功后只在有尚未记入的新信息时更新账本，不为重复声明完成增加轮次；"
          "若本任务账本仍有内容，随后调用 xsy_ledger_clear 清空本任务账本；未启用账本时直接报告。"
         "最后简短报告真实业务结果，不把暂存、工具成功或模型结束称为宿主已正式提交。"),
        ("只有 xingshi_formal_source 的 page/read 返回的短 source_alias 才能用于后续 read/stage；",
         "初始页及 xingshi_formal_source 的 page/read 中宿主实际提供的短 source_alias 均可用于后续 read/stage；"),
        ("只有本轮 page/read 实际返回的 source_alias 才能继续 read 或作为新增来源使用；",
         "只有初始页及本轮 page/read 实际提供的 source_alias 才能继续 read 或作为新增来源使用；"),
        ("累计基线只用于继承仍有效的业务事实和周期连续性，不继承其正文表达。",
         "累计基线用于理解仍有效的事实、认识、感受、意图和周期连续性，按当前理解重新取舍表达，不继承其正文格式。"),
        ("月记不要求周记存在，年记不要求月记存在；冻结页会同时提供本周期真实存在的下级日记与具体记忆。看到‘没有周记，可根据具体记忆书写’或‘没有月记，可根据具体记忆书写’时继续阅读具体记忆。",
         "月记主要读有效周记；本年年记主要回顾去年月记并写今年期盼。下级日记不存在也允许诚实写认识和展望。补充具体记忆仅按研究需要精读，技术回执由宿主独立核验，不是必需逐页处理的正文。"),
        ("若日记和具体记忆都为空，也要填写该周期的总结与展望：过去部分只明确记录为空，可围绕当前认识和未来展望自选少量主题，但不得把认识或展望伪装成已经发生的事实，也不得声称已读不存在的下级日记或具体记忆；此时 source_refs 必须为 []，不得制造来源。",
         "若日记和具体记忆都为空，仍须填写该周期的个人日记；诚实说明没有足以回顾相应经历的材料，可以写当前认识、感受和未来意图，不把材料缺席写成忘记。不得编造经历、过去情绪或来源，也不得声称读过不存在的材料；此时可省略source_refs或填[]，不得编造来源。"),
    )
    for previous, current in replacements:
        prompt = prompt.replace(previous, current)
    scope = projected.get("material_scope")
    if scope is not None:
        prompt += "\n材料角色：" + original._canonical_json(scope) + "\n"
    if len(projected.get("selected_evidence_batches") or []) <= 1:
        prompt += "\n来源提示：" + _SOURCE_END_HINT + "\n"
    if len(prompt.encode("utf-8")) > original.MAX_FORMAL_PROMPT_BYTES:
        raise ValueError("xingshi.formal.prompt_too_large")
    return prompt


class MobileFormalTaskCapabilityProvider(MobileFormalBusinessMixin, XingshiFormalTaskCapabilityProvider):
    _complete_reading_workset = _bind_template(XingshiFormalTaskCapabilityProvider._reading_workset,
        projection=_complete_model_reading_view)
    _current_reading_workset = _bind_template(XingshiFormalTaskCapabilityProvider._reading_workset)
    # Keep the upstream pager, reserving bounded space for the returned hint.
    _source_read_pages = staticmethod(FunctionType(
        XingshiFormalTaskCapabilityProvider._source_read_pages.__code__,
        {**XingshiFormalTaskCapabilityProvider._source_read_pages.__globals__,
            "MAX_FORMAL_MODEL_SOURCE_PAGE_BYTES": _SOURCE_PAGE_BYTES},
        "_source_read_pages",
        XingshiFormalTaskCapabilityProvider._source_read_pages.__defaults__,
    ))

    def _reading_workset(self, store, state):
        return self._current_reading_workset(store, state)

    def _source(self, arguments, context):
        value = super()._source(arguments, context)
        action = arguments["action"]
        if action == "table":
            source = getattr(getattr(context, "root_event", None), "source", None)
            task_kind = getattr(source, "metadata", {}).get("formal_task_kind")
            value = adapt_formal_table_result(value, task_kind=task_kind)
        if action in {"page", "read"}:
            if value["has_more"]:
                value["reading_hint"] = "按需要把有用信息记入本任务账本，沿 next_page 继续读取。"
            elif action == "page":
                value["reading_hint"] = ("已经没有新内容。" if not value["records"] else "") + _SOURCE_END_HINT
            else:
                value["reading_hint"] = (
                    "本条来源已没有后续片段；这不表示任务的其他来源也已处理。"
                    "如果本任务所需来源和成果均已完成，可以审查结果，清空已有本任务账本并结束整理任务。"
                )
        elif action == "overview" and value["page_count"] == 0:
            value["reading_hint"] = "本轮没有待读取的新来源。请完成本任务仍要求的成果，审查后清空已有本任务账本并结束整理任务。"
        return value

    def _reflection(self, arguments, context):
        _, _, _, state = self._bound(context)
        if state["binding"]["formal_task_kind"] != "daily_cognition_and_temporary_knowledge":
            raise ValueError("xingshi.formal.reflection_not_applicable")
        return super()._reflection(arguments, context)

    @classmethod
    def _reflection_submit_contract(cls, state):
        eligibility = cls._reflection_eligibility(cls._reflection_context(state))
        return {"draft_required": eligibility == "due", "score_required": eligibility == "due",
            "instructions": _REFLECTION_SUBMIT_RULES}

    @classmethod
    def _reflection_overview(cls, state):
        return {**super()._reflection_overview(state),
            "submit_contract": cls._reflection_submit_contract(state)}

    @classmethod
    def _reflection_read_context(cls, state):
        return {**super()._reflection_read_context(state),
            "submit_contract": cls._reflection_submit_contract(state)}

    @classmethod
    def _validate_reflection_draft(cls, arguments, state):
        try:
            draft = super()._validate_reflection_draft(arguments, state)
            if cls._reflection_eligibility(cls._reflection_context(state)) == "due":
                score = draft.get("score")
                if score is None:
                    raise ValueError("xingshi.formal.reflection_score_required")
                replacement = draft["disposition"] in {"replace_persona_prompt", "replace_work_mode_prompt"}
                if score <= 8 and replacement:
                    raise ValueError("xingshi.formal.reflection_governance_not_allowed")
                if score >= 9 and not replacement:
                    raise ValueError("xingshi.formal.reflection_governance_document_required")
            return draft
        except ValueError as error:
            code = str(error)
            correction = _REFLECTION_PARAMETER_CORRECTIONS.get(code)
            if correction is None:
                raise
            field, message = correction
            raise HubRuntimeError(code, message, details={"field": field,
                "submit_contract": cls._reflection_submit_contract(state)}) from error

    @classmethod
    def _validate_stored_reflection_draft(cls, state):
        try:
            return super()._validate_stored_reflection_draft(state)
        except HubRuntimeError as error:
            if error.code not in _REFLECTION_PARAMETER_CORRECTIONS:
                raise
            raise ValueError("xingshi.formal.reflection_draft_invalid") from error

    @classmethod
    def _validate_reflection_for_finish(cls, state):
        context = cls._reflection_context(state)
        # An unavailable optional reflection cannot invalidate accepted cognition.
        # Do not bind a fabricated draft or weaken any remaining finish checks.
        if (context is not None and context.get("eligibility") == "evidence_unavailable"
                and context.get("evidence_available") is False
                and state.get("reflection_draft") is None):
            return
        super()._validate_reflection_for_finish(state)

    def load(self):
        registrations = adapt_formal_business_registrations(super().load())
        adapted = []
        for item in registrations:
            definition = item.definition
            description = definition.description
            updates = {}
            if definition.llm_name == "xingshi_formal_source":
                description = description.replace("read/stage 仅使用本工具 page/read 返回的短 source_alias",
                    "read/stage 仅使用初始来源页及本工具 page/read 实际提供的短 source_alias")
                description += "月记主要综合有效周记，本年年记主要回顾去年有效月记并写今年期盼；补充记忆仅按业务研究需要精读。"
                description += "reading_hint提供继续读取或结束提醒；read的末页仅表示该来源结束，page的末页表示本轮来源序列已到末尾。"
            elif definition.llm_name == "xingshi_formal_stage":
                description = description.replace("来源仅用 xingshi_formal_source 返回的短别名",
                    "来源仅用初始来源页及 xingshi_formal_source 实际提供的短别名")
            elif definition.llm_name == "xingshi_formal_reflection":
                description = ("处理本任务的反思表单，按需用 overview/read 读取真实资格、参考和冻结证据，"
                    "自主提交语义草稿或 remove 删除草稿。参数错误沿原工具返回，可据真实字段和原因修正。"
                    + _REFLECTION_SUBMIT_RULES)
                schema = copy.deepcopy(definition.input_schema)
                schema["description"] = _REFLECTION_SUBMIT_RULES
                for branch in schema["oneOf"]:
                    properties = branch["properties"]
                    if properties["action"]["const"] == "submit":
                        branch["description"] = _REFLECTION_SUBMIT_RULES
                        properties["score"]["description"] = (
                            "eligibility=due 时必填，由模型自主给出 1..10 整数；1..8 只配 no_change/update_reference，"
                            "9..10 只配完整 persona/work_mode 替换候选。宿主不补分。")
                        properties["disposition"]["description"] = (
                            "due 时须与自主 score 配对；empty 可无 score 初始化 update_reference；"
                            "not_mature/already_reviewed 草稿不会应用笔记、评分或治理。")
                        properties["replacement_utf8"]["description"] = (
                            "due 且 score=9..10 的替换候选必须提供完整正文，不是补丁或只写修改意图。")
                        properties["work_mode_id"]["description"] = (
                            "replace_work_mode_prompt 必须提供真实工作状态 ID，不猜测。")
                updates["input_schema"] = schema
            elif definition.llm_name == "xingshi_formal_finish":
                description = ("业务成果满足本任务合同后结束模型任务；无参数。due 仍须有有效的模型自评分反思草稿；"
                    "evidence_unavailable 且无草稿时仅跳过反思，其余成员依赖和周/月/年记必需成果仍按原合同验收。"
                    "错误时根据实际字段和原因修正。成功返回 finished、decision 和 counts；"
                    "这不等于宿主已正式提交。成功后如本任务账本仍有内容，按任务提示维护必要的新信息并调用 "
                    "xsy_ledger_clear 清账，再报告业务结果；未启用账本时直接报告。")
            if description != definition.description:
                updates["description"] = description
            adapted.append(replace(item, definition=definition.model_copy(update=updates)) if updates else item)
        return tuple(adapted)
