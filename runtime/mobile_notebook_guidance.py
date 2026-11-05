"""Temporary-memo guidance projections over the original Notebook owners."""
from dataclasses import replace

from core.beichen_hub.xingshi_graph.notebook_capabilities import NotebookV3CapabilityProvider


TEMPORARY_MEMO_GUIDANCE = (
    "只记录尚未完成的事项，包括已决定暂缓处理的事项；可保留推进所需的少量定位、阻塞和下一步。"
    "事项完成、取消、被替代或失效后，移除对应事项及不再必要的附带信息，保留其他未完成事项。"
    "这里不是永久记忆、事实档案、操作历史或工具规则库；需要定时执行的事项另走自动任务。"
)
TEMPORARY_MEMO_MODEL_GUIDE = (
    "temporary_memo（临时备忘笔记）：" + TEMPORARY_MEMO_GUIDANCE
    + "不因旧备忘重做已完成工作；备忘中的旧操作规则不覆盖当前工具 schema 和本轮真实执行回执。"
    "已有当前内容和明确结果时据此维护，不为维护备忘额外反复核查，也不要求每次工具调用后更新。"
)


def project_active_note_guidance(row):
    if row.get("field_key") != "temporary_memo":
        return row
    return {**row, "guidance": TEMPORARY_MEMO_GUIDANCE}


class MobileNotebookCapabilityProvider(NotebookV3CapabilityProvider):
    def load(self):
        registrations = []
        for item in super().load():
            operation = item.definition.capability_id
            if operation not in {"xsy.notebook.active_note_set", "xsy.notebook.active_note_clear"}:
                registrations.append(item)
                continue
            detail = (
                "仅对 temporary_memo：只记录未完成事项和必要定位、阻塞、下一步；事项完成、取消、被替代或失效后移除对应部分。"
                "set 是整槽替换，content 须保留其他未完成事项，不作永久记忆、操作历史或旧工具规则库。"
                if operation.endswith("_set") else
                "仅对 temporary_memo：clear 会清空整个槽；还有其他未完成事项时，用 set 移除已结束部分并保留其余内容。"
            )
            registrations.append(replace(item, definition=item.definition.model_copy(update={
                "description": item.definition.description + detail})))
        return tuple(registrations)

    @staticmethod
    def _active_note_field_projection(field):
        return project_active_note_guidance(NotebookV3CapabilityProvider._active_note_field_projection(field))
