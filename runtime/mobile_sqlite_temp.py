"""Prepare one app-private SQLite spill directory before Python SQLite loads.

This establishes initialization order, not evidence of actual VFS spill. The
Chaquopy platform candidate still needs its own native TEMP-path acceptance.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import sys
import threading


_CHILD = "yichen-sqlite-spill"
_lock = threading.RLock()
_prepared = None
_failure = None
_FAILURE_CODES = frozenset({
    "inventory_sqlite_initialization_unverifiable", "inventory_temp_storage_unverifiable",
    "inventory_temp_context_unverifiable", "inventory_temp_cache_path_unverifiable",
    "inventory_temp_uid_unverifiable", "inventory_temp_cache_stat_unverifiable",
    "inventory_temp_cache_kind_unverifiable", "inventory_temp_cache_owner_unverifiable",
    "inventory_temp_spill_create_unverifiable", "inventory_temp_spill_stat_unverifiable",
    "inventory_temp_spill_kind_unverifiable", "inventory_temp_spill_owner_unverifiable",
    "inventory_temp_spill_mode_unverifiable", "inventory_temp_spill_canonical_unverifiable",
    "inventory_temp_environment_unverifiable", "inventory_temp_spill_identity_unverifiable",
    "inventory_temp_spill_setgid_unverifiable",
})


class PrivateSqliteTempUnavailable(RuntimeError):
    pass


def is_android():
    return callable(getattr(sys, "getandroidapilevel", None))


def _unavailable(code="inventory_temp_storage_unverifiable"):
    if type(code) is not str or code not in _FAILURE_CODES:
        code = "inventory_temp_storage_unverifiable"
    raise PrivateSqliteTempUnavailable(code) from None


def _failure_code(error, fallback="inventory_temp_storage_unverifiable"):
    if isinstance(error, PrivateSqliteTempUnavailable) and len(error.args) == 1:
        code = error.args[0]
        if type(code) is str and code in _FAILURE_CODES:
            return code
    if type(fallback) is str and fallback in _FAILURE_CODES:
        return fallback
    return "inventory_temp_storage_unverifiable"


def _cache_root():
    try:
        from android.app import Application
        from java.android import context

        if not isinstance(context, Application):
            _unavailable("inventory_temp_context_unverifiable")
    except PrivateSqliteTempUnavailable:
        raise
    except Exception:
        _unavailable("inventory_temp_context_unverifiable")
    try:
        root = Path(str(context.getCacheDir().getCanonicalPath()))
        if not root.is_absolute() or root.resolve(strict=True) != root:
            _unavailable("inventory_temp_cache_path_unverifiable")
        return root
    except PrivateSqliteTempUnavailable:
        raise
    except Exception:
        _unavailable("inventory_temp_cache_path_unverifiable")


def _current_uid():
    try:
        uid = os.getuid()
    except Exception:
        _unavailable("inventory_temp_uid_unverifiable")
    if type(uid) is not int or uid <= 0:
        _unavailable("inventory_temp_uid_unverifiable")
    return uid


def _directory(path, uid, *, private):
    kind = "spill" if private else "cache"
    try:
        info = path.lstat()
    except Exception:
        _unavailable("inventory_temp_" + kind + "_stat_unverifiable")
    if type(uid) is not int or uid <= 0:
        _unavailable("inventory_temp_uid_unverifiable")
    if not stat.S_ISDIR(info.st_mode):
        _unavailable("inventory_temp_" + kind + "_kind_unverifiable")
    if info.st_uid != uid:
        _unavailable("inventory_temp_" + kind + "_owner_unverifiable")
    if private:
        mode = stat.S_IMODE(info.st_mode)
        # Inherited cache SGID adds no group/other access to owner-only rwx.
        if mode not in (0o700, 0o2700):
            _unavailable("inventory_temp_spill_mode_unverifiable")
    return info


def _require_prepared():
    if _failure is not None:
        _unavailable(_failure)
    if _prepared is None:
        _unavailable("inventory_sqlite_initialization_unverifiable")
    root, path, uid, device, inode = _prepared
    if _cache_root() != root:
        _unavailable("inventory_temp_cache_path_unverifiable")
    if _current_uid() != uid:
        _unavailable("inventory_temp_uid_unverifiable")
    try:
        if os.environ.get("SQLITE_TMPDIR") != str(path):
            _unavailable("inventory_temp_environment_unverifiable")
    except PrivateSqliteTempUnavailable:
        raise
    except Exception:
        _unavailable("inventory_temp_environment_unverifiable")
    _directory(root, uid, private=False)
    info = _directory(path, uid, private=True)
    if (info.st_dev, info.st_ino) != (device, inode):
        _unavailable("inventory_temp_spill_identity_unverifiable")
    return path


def prepare_android_sqlite_temp():
    """One normal bridge-start attempt; failure only disables this reader."""
    global _prepared, _failure
    if not is_android():
        return
    with _lock:
        stage = "inventory_sqlite_initialization_unverifiable"
        try:
            if _prepared is not None or _failure is not None:
                _require_prepared()
                return
            if "_sqlite3" in sys.modules or "sqlite3" in sys.modules:
                _unavailable("inventory_sqlite_initialization_unverifiable")
            stage = "inventory_temp_context_unverifiable"
            root = _cache_root()
            stage = "inventory_temp_uid_unverifiable"
            uid = _current_uid()
            stage = "inventory_temp_cache_stat_unverifiable"
            _directory(root, uid, private=False)
            path = root / _CHILD
            stage = "inventory_temp_environment_unverifiable"
            existing = os.environ.get("SQLITE_TMPDIR")
            if existing is not None and existing != str(path):
                _unavailable(stage)
            stage = "inventory_temp_spill_create_unverifiable"
            try:
                path.mkdir(mode=0o700)
            except FileExistsError:
                pass
            stage = "inventory_temp_spill_stat_unverifiable"
            info = _directory(path, uid, private=True)
            stage = "inventory_temp_spill_canonical_unverifiable"
            if path.resolve(strict=True) != path:
                _unavailable(stage)
            stage = "inventory_sqlite_initialization_unverifiable"
            if "_sqlite3" in sys.modules or "sqlite3" in sys.modules:
                _unavailable(stage)
            stage = "inventory_temp_environment_unverifiable"
            if os.environ.setdefault("SQLITE_TMPDIR", str(path)) != str(path):
                _unavailable(stage)
            _prepared = root, path, uid, info.st_dev, info.st_ino
        except Exception as error:
            _failure = _failure_code(error, stage)


def require_android_sqlite_temp():
    """Recheck, never recreate or repair, the original process preparation."""
    with _lock:
        try:
            return _require_prepared()
        except Exception as error:
            _unavailable(_failure_code(error))


def startup_diagnostic():
    """Historical preparation only; no current storage or SQLite VFS claim."""
    with _lock:
        failure = _failure
        if failure is not None and (type(failure) is not str or failure not in _FAILURE_CODES):
            failure = "inventory_temp_storage_unverifiable"
        return {
            "android_runtime": is_android(),
            "prepared_once": _prepared is not None,
            "failure_code": failure,
        }
