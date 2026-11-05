"""Load the immutable Workbench baseline with its Android-owned overlays."""

from __future__ import annotations

import importlib
from importlib.machinery import PathFinder
from pathlib import Path
import sys
import threading


_LOCK = threading.RLock()
_OVERLAID = ("provider_runtime_host", "task_runtime_kernel", "task_runtime_ports")


def bootstrap_workbench() -> None:
    """Extend package paths before import; never replace live canonical classes.

    Host tests use upstream_workbench/core beside runtime. APK sourceSets may
    merge that core tree with vendor/core; the normal package path then suffices.
    The overlay directory must also be included in the runtime sourceSet.
    """
    with _LOCK:
        runtime_root = Path(__file__).resolve().parent
        overlay_package = importlib.import_module("workbench_overlays.v2")
        overlay_paths = list(overlay_package.__path__)
        if not all(PathFinder.find_spec(name, overlay_paths) is not None for name in _OVERLAID):
            raise RuntimeError("Android Workbench overlays are not packaged")
        for name in _OVERLAID:
            loaded = sys.modules.get("core.yichen_llm_workbench.v2." + name)
            if loaded is not None and str(Path(loaded.__file__).parent) not in overlay_paths:
                raise RuntimeError("Workbench was imported before Android bootstrap: " + name)
        core = importlib.import_module("core")
        snapshot_core = runtime_root.parent / "upstream_workbench" / "core"
        if snapshot_core.is_dir() and str(snapshot_core) not in core.__path__:
            core.__path__.append(str(snapshot_core))
        package = importlib.import_module("core.yichen_llm_workbench.v2")
        for overlay in reversed(overlay_paths):
            if overlay not in package.__path__:
                package.__path__.insert(0, overlay)

