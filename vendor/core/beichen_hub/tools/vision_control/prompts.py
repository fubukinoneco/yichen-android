"""Vision module - prompt content.

The module owns the prompt wording. YiChen/Beichen only inserts the rendered
block above the next user input; it never interprets the content.
"""

from __future__ import annotations

from .settings import VisionControlSettings


CONTROL_MODE_SHORTCUTS = (
    "\n【控制模式快捷指令】控制模式会话已由用户开启。需要操作时直接调用 "
    "yichen.vision_control.pointer_click / pointer_move / scroll / text_input / hotkey。"
    "鼠标 x、y 必须属于最近截图坐标系，并同时传 frame_width、frame_height；"
    "允许统一使用 1000x1000 归一化坐标系（x、y 为 0..999）；"
    "不得提供全局坐标、窗口句柄或路径。窗口未在前台时工具会拒绝，绝不要求自动聚焦。"
)


def render_passive_prompt(settings: VisionControlSettings) -> str:
    configured = (settings.passive_prompt or "").strip()
    if configured:
        return configured
    return (
        "【视觉上下文】当前对话已自动附带你当前屏幕的视觉快照。"
        "请以当前视觉内容为准，结合用户文字回答问题；若快照缺失请明确指出。"
    )


def render_active_prompt(settings: VisionControlSettings) -> str:
    configured = (settings.active_prompt or "").strip()
    if configured:
        return configured
    return (
        "【视觉主动轮询】这是模块按计划发起的一次自动轮询，不是用户发言。"
        "以下视觉快照是所选目标的当前画面；请自行判断是否需要处理，"
        "只有确有必要时才通知用户，无需通知时保持静默。若快照缺失请记录本次无法轮询。"
    )


def render_module_prompt(
    settings: VisionControlSettings,
    *,
    active: bool = False,
) -> str:
    """Render the module dynamic prompt block that YiChen inserts above user input."""
    if not settings.enabled:
        return ""
    body = render_active_prompt(settings) if active else render_passive_prompt(settings)
    if settings.effective_mode == "full_control":
        body = f"{body}{CONTROL_MODE_SHORTCUTS}"
    return f"[视觉模块动态提示]\n{body}"


def render_conversation_prompt(
    settings: VisionControlSettings,
    *,
    has_snapshot: bool,
) -> str:
    """Simpler entry used when YiChen sends a normal user conversation.

    User conversations always capture a fresh image at the conversation
    resolution; the active sentinel loop is an optional extra and never replaces
    this flow.
    """
    return prepend_visual_prompt(
        "",
        settings=settings,
        active=False,
        has_snapshot=has_snapshot,
    )


def prepend_visual_prompt(
    user_text: str,
    *,
    settings: VisionControlSettings,
    active: bool = False,
    has_snapshot: bool,
) -> str:
    """Return user text with the module dynamic prompt inserted above it.

    The snapshot hint is always present so the model treats the attached image
    as the current visual content. When no snapshot is attached the prompt still
    says so explicitly instead of silently implying current visuals.
    """
    module_block = render_module_prompt(settings, active=active)
    if not module_block:
        return user_text
    snapshot_note = (
        "当前已附视觉快照，请以该快照作为当前视觉内容。"
        if has_snapshot
        else "本次未附带视觉快照；若用户问题需要当前画面，请说明缺少截图。"
    )
    trimmed = (user_text or "").strip()
    return f"{module_block}\n{snapshot_note}\n\n用户输入：{trimmed}".strip() if trimmed else f"{module_block}\n{snapshot_note}".strip()
