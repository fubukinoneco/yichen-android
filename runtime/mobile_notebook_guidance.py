"""Model guidance and outcome receipts over the original Xingshi Notebook."""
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
_LEDGER_COMPLETION_GUIDANCE = (
    "账本已清空，这不代表业务已完成或消息已送达。普通正文是公开回复，不是私有小结；"
    "不要因清空账本额外输出自我小结、身份清单或内部 route_id。按当前任务要求报告已确认的"
    "业务结果和未完事项，普通回复沿用原回复目标，不另发一份重复消息。确有任务要求或已有"
    "承诺的主动通知时，按现有授权、可信目标和发送回执处理；未知结果不宣称成功。"
)

_NO_REPEAT = "收到 disposition=unchanged 表示当前内容已经符合提交；无需原样重发或额外查询。"
_WRITE_GUIDANCE = {
    "xsy.notebook.ledger_write": (
        "已有可信 ledger_task_id 时直接使用。多项且目标不明确时，先 xsy_ledger_query 获取精确任务 ID。"
        "只在有实质进展时更新。" + _NO_REPEAT
    ),
    "xsy.notebook.ledger_clear": _NO_REPEAT,
    "xsy.notebook.active_note_set": (
        "仅对 temporary_memo：只记录未完成事项和必要定位、阻塞、下一步；事项完成、取消、被替代或失效后移除对应部分。"
        "set 是整槽替换，content 须保留其他未完成事项，不作永久记忆、操作历史或旧工具规则库。" + _NO_REPEAT
    ),
    "xsy.notebook.active_note_clear": (
        "仅对 temporary_memo：clear 会清空整个槽；还有其他未完成事项时，用 set 移除已结束部分并保留其余内容。"
        + _NO_REPEAT
    ),
}


def project_active_note_guidance(row):
    if row.get("field_key") != "temporary_memo":
        return row
    return {**row, "guidance": TEMPORARY_MEMO_GUIDANCE}


class MobileNotebookCapabilityProvider(NotebookV3CapabilityProvider):
    def load(self):
        registrations = []
        for item in super().load():
            detail = _WRITE_GUIDANCE.get(item.definition.capability_id)
            if detail is None:
                registrations.append(item)
                continue
            registrations.append(replace(item, definition=item.definition.model_copy(update={
                "description": item.definition.description + detail})))
        return tuple(registrations)

    def _ledger_write(self, arguments, context):
        repository = self._repository
        # Compare authoritative revisions under the same lock the original owner
        # uses for target resolution, normalization and writes.
        with repository._working_set_lock:
            ref = self._thread_ref(context)
            previous = {task.ledger_task_id: task.revision for task in repository.list_tasks(ref)}
            result = super()._ledger_write(arguments, context)
            task_id = result["task"]["ledger_task_id"]
            if task_id not in previous:
                return {**result, "disposition": "created"}
            if repository.get_task(ref, task_id).revision != previous[task_id]:
                return {**result, "disposition": "updated"}
        return {**result, "disposition": "unchanged",
            "guidance": "当前账本已符合提交的内容，无需为此原样重发或额外查询。"}

    def _ledger_clear(self, arguments, context):
        result = super()._ledger_clear(arguments, context)
        if result["cleared_count"]:
            return {**result, "disposition": "updated", "completion_summary_hint": _LEDGER_COMPLETION_GUIDANCE}
        return {**result, "disposition": "unchanged",
            "guidance": "当前账本已为空，无需再次清空或额外查询。"}

    def _active_note_set(self, arguments, context):
        return self._write_active_note(super()._active_note_set, arguments, context)

    def _active_note_clear(self, arguments, context):
        return self._write_active_note(super()._active_note_clear, arguments, context)

    def _write_active_note(self, write, arguments, context):
        repository = self._repository
        with repository._working_set_lock:
            before = repository.read_active_notes()
            result = write(arguments, context)
            key = result["field"]["field_key"]
            previous = next(field.revision for field in before if field.field_key == key)
            current = next(field.revision for field in repository.read_active_notes() if field.field_key == key)
            if current != previous:
                return {**result, "disposition": "updated"}
        return {**result, "disposition": "unchanged",
            "guidance": "主动笔记已符合本次提交，无需为此原样重发或额外查询。"}

    @staticmethod
    def _active_note_field_projection(field):
        return project_active_note_guidance(NotebookV3CapabilityProvider._active_note_field_projection(field))
