"""Beichen Hub vision_control module.

Independent, self-contained module. YiChen registers the quick screenshot
command and invokes this module through its own bridge; no other code imports
Beichen/Desktop internals.
"""

from __future__ import annotations

from .prompts import (
    prepend_visual_prompt,
    render_active_prompt,
    render_module_prompt,
    render_passive_prompt,
)
from .input_control import (
    VisionInputControlError,
    VisionInputExecutionError,
    VisionInputRequestError,
    VisionInputTargetNotFocusedError,
    execute_input_control,
)
from .screen_capture import (
    VisionCaptureUnavailableError,
    available,
    capture_main_screen_png,
    capture_target_png,
    quick_capture_main_screen,
)
from .settings import (
    VisionControlSettings,
    VisionControlSettingsStore,
)
from .targets import (
    VisionCaptureTargetUnavailableError,
    capture_target_available,
    enumerate_capture_targets,
)

__all__ = [
    "VisionCaptureUnavailableError",
    "VisionCaptureTargetUnavailableError",
    "VisionControlSettings",
    "VisionControlSettingsStore",
    "VisionInputControlError",
    "VisionInputExecutionError",
    "VisionInputRequestError",
    "VisionInputTargetNotFocusedError",
    "available",
    "capture_main_screen_png",
    "capture_target_available",
    "capture_target_png",
    "enumerate_capture_targets",
    "execute_input_control",
    "prepend_visual_prompt",
    "quick_capture_main_screen",
    "render_active_prompt",
    "render_module_prompt",
    "render_passive_prompt",
]
