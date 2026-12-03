"""Shorten ordinary wire descriptions without changing registered tool definitions."""
from core.beichen_hub.contracts import FrozenPromptContext, PromptModuleId
from mobile_notebook_guidance import _NO_REPEAT
from mobile_search_query_guidance import BEICHEN_SEARCH_PROVIDER_DESCRIPTION
from mobile_tool_navigation import navigation_provider_description
from mobile_web_reader_tools import PROVIDER_DESCRIPTION as WEB_READER_DESCRIPTION


_REQUEST_INPUT_DESCRIPTION = (
    "只查有望填补当前缺口的可信来源；仍缺少只有用户能提供的必要信息时，单独调用本工具。"
    "已有账本先在前一轮更新并保留。用户补充后沿同一 Run 和逻辑线程恢复；不用最终回复代替，不索取认证秘密。"
)
_NOTEBOOK_WRITE_TOOLS = frozenset({"xsy_ledger_write", "xsy_ledger_clear", "xsy_active_note_set", "xsy_active_note_clear"})
_SOFTWARE_TOOLS = frozenset("android_documents_" + name
    for name in ("list", "read_text", "read_document", "create_text", "deliver_file"))
_SOFTWARE_GUIDANCE = (
    " 仅获系统全文件授权的本机北辰核心管理员可管理当前身份的普通软件业务卷；"
    "software:引用沿根列表原样使用，撤权或换身份失效。受保护数据走原专用入口。"
)
_SCREEN_GUIDANCE = (
    " 普通模式首次确认后共享10分钟空闲许可；实际操作刷新不累加，超时或身份/权限/环境变化须重确认。"
    "有效核心授权免逐次确认，系统与图片视觉授权仍独立。"
)


def _shorten_tail(description, marker, guidance):
    prefix, matched, _ = description.rpartition(marker)
    return prefix + guidance if matched else description


def _description(tool, *, can_describe):
    name, original = tool.name, tool.description
    if name == "beichen_request_input":
        return _REQUEST_INPUT_DESCRIPTION
    if name == "xsy_network_search" and can_describe:
        return BEICHEN_SEARCH_PROVIDER_DESCRIPTION
    if name == "xsy_network_read_webpage":
        return WEB_READER_DESCRIPTION
    if name in _NOTEBOOK_WRITE_TOOLS:
        return original.removesuffix(_NO_REPEAT)
    if name in _SOFTWARE_TOOLS:
        root = " 根引用见software_business_root。" if name == "android_documents_list" else ""
        return _shorten_tail(original, " 已获系统所有文件授权的本机北辰核心管理员", _SOFTWARE_GUIDANCE + root)
    if name in {"android_device_screenshot", "android_device_ui_observe"}:
        return _shorten_tail(original, " 屏幕操作授权：", _SCREEN_GUIDANCE)
    return navigation_provider_description(name) or original


def project_provider_tool_descriptions(frozen):
    if (frozen.formal_input_only or frozen.formal_task_continuation or frozen.auxiliary_attention
            or any(module.module_id == PromptModuleId.TOOL_NAVIGATION
                and "runtime:authorized_self_repair" in module.sources for module in frozen.modules)):
        return frozen
    catalog = frozen.capability_catalog
    can_describe = any(tool.name == "beichen_describe_capability" for tool in catalog.tools)
    tools = []
    for tool in catalog.tools:
        description = _description(tool, can_describe=can_describe)
        tools.append(tool if description == tool.description else tool.model_copy(update={"description": description}))
    if tools == catalog.tools:
        return frozen
    # Keep definition hashes, capability IDs, and grants on the original catalog.
    projected = catalog.model_copy(update={"tools": tools,
        "provider_tools_hash": catalog.calculate_provider_tools_hash(
            provider_capability_ids=catalog.provider_capability_ids, tools=tools)})
    return FrozenPromptContext.model_validate(frozen.model_copy(update={
        "capability_catalog": projected, "source_fingerprint": None}))
