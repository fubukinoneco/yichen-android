"""Task-local provider forms; registered capabilities and grants stay intact."""
from __future__ import annotations

from copy import deepcopy

from core.beichen_hub.contracts import PromptModuleId
from core.llm_core import ContentPart


TASK_COLLECTIONS = {
    "daily_event": ("events",),
    "daily_cognition_and_temporary_knowledge": ("cognitions", "temporary_knowledge"),
    "daily_relationship_and_organization": ("relationships", "organizations", "organization_memberships"),
    "weekly_journal": ("journals",),
    "monthly_journal": ("journals",),
    "yearly_journal": ("journals",),
}
COGNITION_TASK = "daily_cognition_and_temporary_knowledge"
_COGNITION_TOOLS = frozenset({"xingshi_formal_cognition", "xingshi_formal_reflection"})
_MONTHLY_FIELDS = frozenset({"last_month_plan_review", "new_month_plan"})


def _task_schema(schema, collections, task_kind):
    projected = deepcopy(schema)
    branches = []
    for branch in projected.get("oneOf", []):
        properties = branch.get("properties", {})
        collection = properties.get("collection", {})
        if "const" in collection and collection["const"] not in collections:
            continue
        if "enum" in collection:
            collection["enum"] = [item for item in collection["enum"] if item in collections]
            if not collection["enum"]:
                continue
        if task_kind != "monthly_journal" and collection.get("const") == "journals":
            for key in _MONTHLY_FIELDS:
                properties.pop(key, None)
            if "required" in branch:
                branch["required"] = [key for key in branch["required"] if key not in _MONTHLY_FIELDS]
        branches.append(branch)
    if "oneOf" in projected:
        if not branches:
            raise ValueError("mobile.formal.task_form_projection_empty")
        projected["oneOf"] = branches
    return projected


def _project_tool(tool, task_kind):
    collections = TASK_COLLECTIONS[task_kind]
    if tool.name == "xingshi_formal_source":
        description = (
            "读取本任务冻结来源与适用表单。action=overview 查看概览，page 按页读取，read 按实际 source_alias 精读，"
            "table 查看当前表单及冻结旧条目；collection 仅使用本链集合。初始页已提供时不必原样重读；"
            "有具体问题时仍可按精确定位回读。长来源沿 next_page 继续，单条 read 的末页不代表整个任务结束。"
        )
    elif tool.name == "xingshi_formal_stage":
        description = (
            "只暂存本链 " + ", ".join(collections) + " 的业务成果。action=upsert/remove，业务字段放顶层，不包装 item。"
            "理解已有内容后决定新增、修正或清理；来源、目标与可见版本按适用表单填写，任务和步骤元数据由宿主处理。"
        )
        description += ("事件保留少量实际关键来源定位。" if task_kind == "daily_event"
            else "source_refs 可省略，通常不填，不为引用回查。")
    elif tool.name == "xingshi_formal_finish" and task_kind != COGNITION_TASK:
        return tool.model_copy(update={"description": (
            "本链业务成果满足合同后结束模型任务；无参数。本链不进行人格或工作状态反思。"
            "成功不等于宿主已正式提交；已有本任务账本时清账，未启用账本时直接简短报告真实结果。"
        )})
    else:
        return tool
    return tool.model_copy(update={"description": description,
        "parameters": _task_schema(tool.parameters, collections, task_kind)})


def project_formal_tools(context, frozen, manager):
    root = context.root_event
    metadata = root.source.metadata
    if root.source.adapter != "xingshi_formal" or metadata.get("tool_policy") != "formal_long_task":
        return frozen
    task_kind = metadata.get("formal_task_kind")
    if task_kind not in TASK_COLLECTIONS:
        raise ValueError("mobile.formal.task_projection_kind_invalid")
    catalog = frozen.capability_catalog
    if not catalog.capabilities:
        return frozen
    hidden = _COGNITION_TOOLS if task_kind != COGNITION_TASK else frozenset()
    definitions = {item.capability_id: item for item in catalog.capabilities}
    provider_ids = [identifier for identifier in catalog.provider_capability_ids
        if definitions[identifier].llm_name not in hidden]
    visible_names = {definitions[identifier].llm_name for identifier in provider_ids}
    tools = [tool for tool in catalog.tools if tool.name in visible_names]
    # Only the provider projection changes. Definition hashes and invocation
    # grants continue to reference the original complete authorized catalog.
    projected = catalog.model_copy(update={"provider_capability_ids": provider_ids, "tools": tools,
        "provider_tools_hash": catalog.calculate_provider_tools_hash(
            provider_capability_ids=provider_ids, tools=tools)})
    for identifier in provider_ids:
        tool = next(item for item in projected.tools if item.name == definitions[identifier].llm_name)
        selected = _project_tool(tool, task_kind)
        if selected is not tool:
            projected = projected.with_provider_tool_projection(capability_id=identifier, tool=selected)
    navigation = (
        "本任务适用工具已直接提供，按本轮 tools 的真实动作、字段和返回结果工作，不必先查目录或猜测额外工具。\n"
        "适用工具：" + ", ".join(tool.name for tool in projected.tools)
    )
    modules = []
    for module in frozen.modules:
        if module.module_id == PromptModuleId.TOOL_NAVIGATION:
            module = module.model_copy(update={"rendered_content": navigation,
                "rendered_block": manager._module_block(module.module_id, navigation),
                "content_hash": manager._hash_text(navigation),
                "sources": [*module.sources, "code:mobile_formal_tool_projection"]})
        modules.append(module)
    system = "\n\n".join(module.rendered_block for module in modules)
    system_message = frozen.fixed_messages[0].model_copy(update={
        "content": [ContentPart(type="text", text=system)]})
    return manager._seal_frozen_context(frozen.model_copy(update={"capability_catalog": projected,
        "modules": modules, "fixed_messages": [system_message, frozen.fixed_messages[1]]}))
