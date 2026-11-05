"""Keep readable work directories and path-only sandbox ancestor handles.

Android allows traversing sandbox ancestors without listing their contents.
Keep the original ancestor pinning, inode checks and physical writer flock;
Only traversal-only ancestors need Linux O_PATH. Business directories also
serve the original bounded catalog reads, so keep their readable descriptors.
"""
from __future__ import annotations

import errno
import os
import stat

from core.yichen_llm_workbench.v2.store import store as _store


def _open_path_directory(path):
    if _store.TaskExecutionStore._is_redirected_path(path):
        raise _store.LedgerCorruptionError("directory authority root contains a redirected path")
    before = path.lstat()
    if not stat.S_ISDIR(before.st_mode):
        raise _store.LedgerCorruptionError("directory authority contains a non-directory")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        descriptor = os.open(path, os.O_RDONLY | flags)
    except PermissionError as error:
        if error.errno not in {errno.EACCES, errno.EPERM}:
            raise
        descriptor = os.open(path, os.O_PATH | flags)
    try:
        current = os.fstat(descriptor)
        if (not stat.S_ISDIR(current.st_mode)
                or (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino)):
            raise _store.LedgerCorruptionError("directory identity changed during open")
        return descriptor, _store._DirectoryIdentity(current.st_dev, current.st_ino)
    except BaseException:
        os.close(descriptor)
        raise


def install_posix_directory_handles():
    if os.name != "posix":
        return False
    if any(not hasattr(os, name) for name in ("O_PATH", "O_DIRECTORY", "O_NOFOLLOW", "O_CLOEXEC")):
        raise _store.StoreUnavailableError("Android directory identity handle flags are unavailable")
    current = _store._PinnedDirectoryAuthority._open_directory
    if current is _open_path_directory:
        return True
    if current.__module__ != _store.__name__ or current.__name__ != "_open_directory":
        raise _store.StoreUnavailableError("Workbench directory adapter was already replaced")
    _store._PinnedDirectoryAuthority._open_directory = staticmethod(_open_path_directory)
    return True
