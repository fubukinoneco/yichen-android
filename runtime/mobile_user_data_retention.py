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


def _marker_bytes(initialized):
    return json.dumps({"version": 1, "initialized": sorted(initialized)},
        ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def _read_marker(marker, *, staged=False):
    info = _regular(marker, missing_allowed=True)
    if info is None:
        return frozenset()
    if info.st_size > 4096:
        _reject("marker_invalid")
    try:
        encoded = marker.read_bytes()
        value = json.loads(encoded, object_pairs_hook=_duplicate_free_pairs)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        _reject("marker_invalid")
    if (type(value) is not dict or set(value) != {"version", "initialized"}
            or type(value["version"]) is not int or value["version"] != 1
            or type(value["initialized"]) is not list or not value["initialized"]
            or any(type(item) is not str or item not in _FILES for item in value["initialized"])
            or len(value["initialized"]) != len(set(value["initialized"]))):
        _reject("marker_invalid")
    initialized = frozenset(value["initialized"])
    if staged and (info.st_nlink != 1 or encoded != _marker_bytes(initialized)):
        _reject("marker_invalid")
    return initialized


def _check_parents(root, path):
    for parent in path.parents:
        if parent == root:
            break
        if parent.is_symlink():
            _reject("state_file_invalid")


def _check_file(root, kind, *, missing_allowed):
    path = root / _FILES[kind]
    _check_parents(root, path)
    info = _regular(path, missing_allowed=missing_allowed)
    if kind in {"formal", "notebook"} and info is not None:
        try:
            with path.open("rb") as stream:
                header = stream.read(16)
        except OSError:
            _reject("state_unreadable")
        # SQLite otherwise treats an existing empty file as a new database.
        if info.st_size < 100 or header != b"SQLite format 3\x00":
            _reject(kind + "_file_invalid")


def _retained_state(root, kind):
    root, marker, pending, path = _paths(root, kind)
    initialized = _read_marker(marker)
    following = None
    if os.path.lexists(pending):
        try:
            following = _read_marker(pending, staged=True)
            if not initialized < following or len(following - initialized) != 1:
                _reject("marker_write_unknown")
            for protected in following:
                _check_file(root, protected, missing_allowed=False)
        except MobileUserDataRetentionError:
            _reject("marker_write_unknown")
    if following is None or kind not in following:
        _check_file(root, kind, missing_allowed=kind not in initialized)
    return marker, pending, path, initialized, following


def preflight(root: Path, kind: str) -> None:
    """Reject known missing data before an original store can initialize defaults."""
    _retained_state(root, kind)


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
    marker, pending, path, initialized, following = _retained_state(root, kind)
    if kind in initialized:
        return
    try:
        if following is not None:
            # Preflight protects the additional file without publishing. Only
            # the original owner of that file can confirm a successful reopen.
            if following != initialized | {kind}:
                _reject("marker_write_unknown")
            initialized = following
        else:
            _regular(path)
            with pending.open("xb") as stream:
                initialized = _read_marker(marker) | {kind}
                stream.write(_marker_bytes(initialized))
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(pending, marker)
        if _read_marker(marker) != initialized:
            _reject("marker_write_unknown")
    except MobileUserDataRetentionError:
        raise
    except OSError:
        _reject("marker_write_unknown")
