"""Remember successful Android user-data initialization without changing its schema."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat


_MARKER = ".user-data-retention.json"
_FILES = {
    "formal": Path("xingshi_formal.sqlite3"),
    "persona": Path("runtime_state/beichen_hub/beichen_persona.json"),
    "notebook": Path("runtime_state/beichen_hub/xingshi_graph/notebook.sqlite3"),
}


class MobileUserDataRetentionError(RuntimeError):
    def __init__(self, reason: str):
        self.code = "mobile.user_data_retention." + reason
        super().__init__(self.code)


def _reject(reason):
    raise MobileUserDataRetentionError(reason)


def _paths(root, kind):
    if kind not in _FILES:
        _reject("kind_invalid")
    root = Path(root).resolve()
    return root, root / _MARKER, root / (_MARKER + ".next"), root / _FILES[kind]


def _regular(path, *, missing_allowed=False):
    try:
        value = path.lstat()
    except FileNotFoundError:
        if missing_allowed:
            return None
        _reject("initialized_file_missing")
    except OSError:
        _reject("state_unreadable")
    if not stat.S_ISREG(value.st_mode):
        _reject("state_file_invalid")
    return value


def _duplicate_free_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            _reject("marker_invalid")
        value[key] = item
    return value


def _read_marker(marker):
    info = _regular(marker, missing_allowed=True)
    if info is None:
        return frozenset()
    if info.st_size > 4096:
        _reject("marker_invalid")
    try:
        value = json.loads(marker.read_bytes(), object_pairs_hook=_duplicate_free_pairs)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        _reject("marker_invalid")
    if (type(value) is not dict or set(value) != {"version", "initialized"}
            or type(value["version"]) is not int or value["version"] != 1
            or type(value["initialized"]) is not list or not value["initialized"]
            or any(type(item) is not str or item not in _FILES for item in value["initialized"])
            or len(value["initialized"]) != len(set(value["initialized"]))):
        _reject("marker_invalid")
    return frozenset(value["initialized"])


def _check_parents(root, path):
    for parent in path.parents:
        if parent == root:
            break
        if parent.is_symlink():
            _reject("state_file_invalid")


def preflight(root: Path, kind: str) -> None:
    """Reject known missing data before an original store can initialize defaults."""
    root, marker, pending, path = _paths(root, kind)
    if os.path.lexists(pending):
        _reject("marker_write_unknown")
    initialized = _read_marker(marker)
    _check_parents(root, path)
    info = _regular(path, missing_allowed=kind not in initialized)
    if kind in {"formal", "notebook"} and info is not None:
        try:
            with path.open("rb") as stream:
                header = stream.read(16)
        except OSError:
            _reject("state_unreadable")
        # SQLite otherwise treats an existing empty file as a new database.
        if info.st_size < 100 or header != b"SQLite format 3\x00":
            _reject(kind + "_file_invalid")


def retained_xingshi_config(root: Path):
    """Pass this exact original config to the application, without a second load."""
    from core.beichen_hub.xingshi_graph.config import XingshiConfigStore

    root = Path(root).resolve()
    config = XingshiConfigStore().load()
    directory = Path(config.data_directory)
    if not directory.is_absolute():
        directory = root / directory
    expected = root / _FILES["notebook"]
    _check_parents(root, expected)
    actual = (directory / config.notebook_database).resolve()
    if (directory.resolve() != expected.parent.resolve()
            or config.notebook_database != expected.name
            or actual != expected.resolve() or not actual.is_relative_to(root)):
        _reject("xingshi_path_migration_required")
    return config.model_copy(update={"data_directory": str(expected.parent)})


def confirm_initialized(root: Path, kind: str) -> None:
    """Call only after the original store has successfully validated its state."""
    preflight(root, kind)
    root, marker, pending, path = _paths(root, kind)
    _regular(path)
    initialized = _read_marker(marker)
    if kind in initialized:
        return
    try:
        # An unfinished publication is retained, never replayed as a new first run.
        with pending.open("xb") as stream:
            initialized = _read_marker(marker) | {kind}
            payload = json.dumps({"version": 1, "initialized": sorted(initialized)},
                ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, marker)
        if _read_marker(marker) != initialized:
            _reject("marker_write_unknown")
    except MobileUserDataRetentionError:
        raise
    except OSError:
        _reject("marker_write_unknown")
