"""Explicit native settings cleanup of owned upload and delivered-audio copies.

Android PC-port supplement. No model tool, background sweep, reference rewrite
or persistent token store is installed.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from uuid import uuid4

from mobile_document_files import DocumentFiles


MAX_SELECTION = 32
PAGE_SIZE = MAX_SELECTION
MAX_SCAN = 4096
TOKEN_SECONDS = 180
MAX_PREPARATION_BYTES = 256 * 1024
MAX_CACHE_FILE_BYTES = 64 * 1024 * 1024
CACHE_SECONDS = 0.25
# AOSP HardwareRenderer's regenerable shader files only, never a whole cache tree.
_HARMLESS_CACHE = {"renderer_opengl": "com.android.opengl.shaders_cache",
                   "renderer_skia": "com.android.skia.shaders_cache"}
_ROOTS = {"uploads": ("documents", "uploads"), "speech": ("artifacts",)}
_NAMES = {"uploads": re.compile(r"[0-9a-f]{32}\.[a-z0-9]{1,10}"),
          "speech": re.compile(r"speech-[0-9a-f]{32}\.[A-Za-z0-9]{1,10}")}


class MobileStorageFileError(RuntimeError):
    def __init__(self, suffix):
        self.code = "mobile.storage.files." + suffix
        super().__init__(self.code)


@dataclass(frozen=True)
class _Target:
    identifier: str
    category: str
    name: str
    fingerprint: tuple
    size: int
    modified_at: int

    def projection(self):
        return {"id": self.identifier, "category": self.category, "name": self.name,
                "size_bytes": self.size, "modified_at_unix_ms": self.modified_at}


def _plain_directory(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise MobileStorageFileError("directory_invalid")
    if not path.is_dir():
        raise MobileStorageFileError("directory_invalid")
    return path


def _stat(directory, name):
    path, descriptor = directory
    return (os.stat(name, dir_fd=descriptor, follow_symlinks=False) if descriptor is not None
            else (path / name).lstat())


def _unlink(directory, name):
    path, descriptor = directory
    if descriptor is None:
        (path / name).unlink()
    else:
        os.unlink(name, dir_fd=descriptor)


class MobileStorageFiles:
    """A small native surface attached to the already authenticated Beichen owner."""

    def __init__(self, owner):
        self.owner = owner
        self._documents = DocumentFiles(owner.root, None)
        self._lock = threading.RLock()
        self._listed = {}
        self._preview = None

    def _authorize(self):
        owner = self.owner
        if (not owner._configuration_active or owner._close_failed or owner._runtime_cleanup_unknown
                or owner.formal_host is None or owner.formal_host._closed):
            raise MobileStorageFileError("owner_unavailable")
        owner.formal_host.identity.authorize(owner.formal_host.scope, action="mobile.storage.files")
        owner.formal_host.governance.authorize(owner.formal_host.scope, action="formal_memory.read")

    @contextmanager
    def _directory(self, category):
        path = _plain_directory(self.owner.root.joinpath(*_ROOTS[category]))
        if self._documents.supported():
            with self._documents.directory(_ROOTS[category]) as descriptor:
                yield path, descriptor
        else:
            # Host contracts use their own private fixture directory; Android
            # always takes the original pinned directory-fd implementation.
            yield path, None

    def _target(self, category, name, directory):
        if not isinstance(name, str) or _NAMES[category].fullmatch(name) is None:
            return None
        info = _stat(directory, name)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & 0x400):
            return None
        return _Target(uuid4().hex, category, name, DocumentFiles._fingerprint(info),
                       info.st_size, info.st_mtime_ns // 1_000_000)

    def _speech_names(self, offset):
        database = self.owner.app.runtime_state.response_outbox._database
        rows = database.read_all(
            "SELECT prepared_delivery FROM response_outbox WHERE status = 'delivered' "
            "AND prepared_delivery IS NOT NULL AND length(prepared_delivery) <= ? "
            "ORDER BY sent_at DESC, created_at DESC, response_id DESC LIMIT ? OFFSET ?",
            (MAX_PREPARATION_BYTES, PAGE_SIZE + 1, offset),
        )
        names = set()
        expected = self.owner.root / "artifacts"
        for row in rows[:PAGE_SIZE]:
            prepared = self.owner.app.runtime_state.response_outbox._prepared_delivery(row)
            for item in prepared.get("attachments", []) if isinstance(prepared, dict) else ():
                if not isinstance(item, dict) or item.get("media_type") != "audio":
                    continue
                for locator in item.get("locators", []):
                    if (isinstance(locator, dict) and locator.get("kind") == "local_path"
                            and not locator.get("temporary", False) and isinstance(locator.get("value"), str)):
                        path = Path(locator["value"])
                        if path.parent == expected and _NAMES["speech"].fullmatch(path.name):
                            names.add(path.name)
        return sorted(names), len(rows) > PAGE_SIZE

    def _list(self, payload):
        if set(payload) - {"category", "offset"}:
            raise MobileStorageFileError("request_invalid")
        category, offset = payload.get("category"), payload.get("offset", 0)
        if category not in _ROOTS or type(offset) is not int or not 0 <= offset < MAX_SCAN:
            raise MobileStorageFileError("request_invalid")
        self._preview = None
        self._listed.clear()
        items, more, partial = [], False, False
        try:
            with self._directory(category) as directory:
                if category == "speech":
                    names, more = self._speech_names(offset)
                    for name in names:
                        try:
                            target = self._target(category, name, directory)
                            if target is not None:
                                items.append(target)
                        except FileNotFoundError:
                            continue
                else:
                    deadline, seen = time.monotonic() + 0.25, 0
                    path, descriptor = directory
                    with os.scandir(descriptor if descriptor is not None else path) as entries:
                        for scanned, entry in enumerate(entries):
                            if scanned >= MAX_SCAN or time.monotonic() >= deadline:
                                partial = True
                                break
                            try:
                                target = self._target(category, entry.name, directory)
                            except FileNotFoundError:
                                continue
                            if target is None:
                                continue
                            seen += 1
                            if seen <= offset:
                                continue
                            if len(items) == PAGE_SIZE:
                                more = True
                                break
                            items.append(target)
        except FileNotFoundError:
            pass
        for item in items:
            self._listed[item.identifier] = item
        return {"items": [item.projection() for item in items], "category": category,
                "offset": offset, "next_offset": offset + PAGE_SIZE if more else None,
                "partial": partial, "max_selection": MAX_SELECTION}

    @contextmanager
    def _idle(self, attachment_port, snapshot, workbench_owner):
        owner, runtime = self.owner, self.owner.app.runtime
        with ExitStack() as stack:
            locks = [runtime._lock, runtime._response_publish_lock]
            coordinator = runtime._coordinator
            if not owner._started or coordinator is None:
                raise MobileStorageFileError("owner_unavailable")
            locks.append(coordinator._condition)
            if owner.speech_commands is not None:
                locks.append(owner.speech_commands._lock)
            for lock in locks:
                if not lock.acquire(blocking=False):
                    raise MobileStorageFileError("busy")
                stack.callback(lock.release)
            if (coordinator.active_count or coordinator.queued_count
                    or not owner._managed_mutation_allowed()
                    or owner.speech_commands is not None and owner.speech_commands._pending):
                raise MobileStorageFileError("busy")
            if workbench_owner is not None:
                from mobile_workbench_owner import MobileWorkbenchOwnerError
                try:
                    stack.enter_context(workbench_owner.storage_cleanup_guard())
                except MobileWorkbenchOwnerError:
                    raise MobileStorageFileError("busy") from None
            counts = owner.app.runtime_state.response_outbox.health()
            if any(counts.get(status, 0) for status in ("pending", "leased", "publication_uncertain")):
                raise MobileStorageFileError("busy")
            cache_lease = None
            for port in (attachment_port, owner.speech_port):
                if port is None:
                    continue
                begin, end = getattr(port, "beginStorageCleanupJson", None), getattr(port, "endStorageCleanup", None)
                if not callable(begin) or not callable(end):
                    raise MobileStorageFileError("owner_unavailable")
                lease = json.loads(str(begin(snapshot["auth_session_id"], snapshot["generation"])))
                if lease.get("ok") is not True or not isinstance(lease.get("token"), str):
                    raise MobileStorageFileError("busy")
                stack.callback(end, lease["token"])
                if port is attachment_port:
                    cache_lease = lease["token"]
            self._authorize()
            yield cache_lease

    def _preview_selection(self, payload):
        if set(payload) != {"selection"} or not isinstance(payload["selection"], list):
            raise MobileStorageFileError("request_invalid")
        selected = payload["selection"]
        if (not 1 <= len(selected) <= MAX_SELECTION or any(not isinstance(value, str) for value in selected)
                or len(set(selected)) != len(selected) or any(value not in self._listed for value in selected)):
            raise MobileStorageFileError("selection_invalid")
        targets = tuple(self._listed[value] for value in selected)
        for target in targets:
            with self._directory(target.category) as directory:
                if DocumentFiles._fingerprint(_stat(directory, target.name)) != target.fingerprint:
                    raise MobileStorageFileError("file_changed")
        token = uuid4().hex
        self._preview = (token, time.monotonic() + TOKEN_SECONDS, targets)
        return {"token": token, "items": [target.projection() for target in targets],
                "size_bytes": sum(target.size for target in targets), "expires_in_seconds": TOKEN_SECONDS,
                "history_references_will_be_unavailable": True}

    def _confirm(self, payload):
        if set(payload) != {"token"} or not isinstance(payload["token"], str):
            raise MobileStorageFileError("request_invalid")
        preview, self._preview = self._preview, None
        if preview is None or payload["token"] != preview[0] or time.monotonic() >= preview[1]:
            raise MobileStorageFileError("confirmation_invalid")
        deleted, failures = [], []
        for target in preview[2]:
            try:
                with self._directory(target.category) as directory:
                    current = _stat(directory, target.name)
                    if DocumentFiles._fingerprint(current) != target.fingerprint:
                        raise MobileStorageFileError("file_changed")
                    if not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
                        raise MobileStorageFileError("file_changed")
                    _unlink(directory, target.name)
                deleted.append(target)
                self._listed.pop(target.identifier, None)
            except (OSError, MobileStorageFileError) as error:
                failures.append({**target.projection(), "error_code": error.code if isinstance(error, MobileStorageFileError)
                                 else "mobile.storage.files.file_unavailable"})
        return {"deleted_count": len(deleted), "deleted_bytes": sum(item.size for item in deleted),
                "failures": failures, "partial": bool(failures), "history_references_will_be_unavailable": True}

    @contextmanager
    def _cache_directory(self, root):
        root = Path(root).absolute()
        path = root / "code_cache"
        identity = lambda info: (info.st_dev, info.st_ino, info.st_mode)
        def directory_identity(candidate):
            info = candidate.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise MobileStorageFileError("directory_invalid")
            return identity(info)
        # The native lease grants the canonical app root, not its sandboxed ancestors.
        root_identity, cache_identity = directory_identity(root), directory_identity(path)
        def current():
            if directory_identity(root) != root_identity or directory_identity(path) != cache_identity:
                raise MobileStorageFileError("file_changed")
        if DocumentFiles.supported():
            # Pin the app root and cache directory; every child lookup/unlink is dir-fd relative.
            with ExitStack() as stack:
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
                root_descriptor = os.open(root, flags)
                stack.callback(os.close, root_descriptor)
                if identity(os.fstat(root_descriptor)) != root_identity:
                    raise MobileStorageFileError("file_changed")
                descriptor = os.open("code_cache", flags, dir_fd=root_descriptor)
                stack.callback(os.close, descriptor)
                if identity(os.fstat(descriptor)) != cache_identity:
                    raise MobileStorageFileError("file_changed")
                current()
                yield (path, descriptor), current
        else:
            # Existing Windows host contracts use new private fixture directories only;
            # Android uses the pinned branch above, not this non-Android parity fallback.
            yield (path, None), current

    def _harmless_cache(self, operation, payload, attachment_port, snapshot, lease):
        if payload:
            raise MobileStorageFileError("request_invalid")
        capability = getattr(attachment_port, "storageCacheRootsJson", None)
        if lease is None or not callable(capability):
            raise MobileStorageFileError("owner_unavailable")
        try:
            raw = str(capability(lease, snapshot["auth_session_id"], snapshot["generation"]))
            if len(raw) > 4096:
                raise ValueError()
            roots = json.loads(raw)
            if (set(roots) != {"ok", "data_root", "code_cache_name"} or roots["ok"] is not True
                    or roots["code_cache_name"] != "code_cache" or not isinstance(roots["data_root"], str)):
                raise ValueError()
            root = Path(roots["data_root"])
            if not root.is_absolute() or not root.name or ".." in root.parts or "\x00" in str(root):
                raise ValueError()
        except (TypeError, ValueError, KeyError):
            raise MobileStorageFileError("cache_roots_unavailable") from None
        items, failures, deleted, deleted_bytes, eligible = [], [], 0, 0, 0
        deadline = time.monotonic() + CACHE_SECONDS
        try:
            with self._cache_directory(root) as (directory, current_directory):
                for kind, name in _HARMLESS_CACHE.items():
                    item = {"kind": kind, "size_bytes": 0, "file_count": 0, "available": True}
                    items.append(item)
                    try:
                        if time.monotonic() >= deadline:
                            raise MobileStorageFileError("cache_budget_exceeded")
                        current_directory()
                        info = _stat(directory, name)
                        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                                or getattr(info, "st_file_attributes", 0) & 0x400):
                            raise MobileStorageFileError("file_changed")
                        if not 0 <= info.st_size <= MAX_CACHE_FILE_BYTES:
                            raise MobileStorageFileError("cache_budget_exceeded")
                        fingerprint = DocumentFiles._fingerprint(info)
                        item.update(size_bytes=info.st_size, file_count=1)
                        eligible += info.st_size
                        if operation == "cache_clear":
                            self._authorize()
                            if time.monotonic() >= deadline:
                                raise MobileStorageFileError("cache_budget_exceeded")
                            current_directory()
                            latest = _stat(directory, name)
                            if (DocumentFiles._fingerprint(latest) != fingerprint or latest.st_nlink != 1
                                    or not stat.S_ISREG(latest.st_mode)
                                    or getattr(latest, "st_file_attributes", 0) & 0x400):
                                raise MobileStorageFileError("file_changed")
                            _unlink(directory, name)
                            deleted += 1
                            deleted_bytes += info.st_size
                    except FileNotFoundError:
                        continue
                    except (OSError, MobileStorageFileError) as error:
                        code = error.code if isinstance(error, MobileStorageFileError) else "mobile.storage.files.file_unavailable"
                        item.update(available=False, error_code=code)
                        failures.append({"kind": kind, "error_code": code})
        except FileNotFoundError:
            # An absent native cache directory is empty, not an invitation to create or scan another root.
            pass
        return {"items": items, "eligible_bytes": eligible, "deleted_count": deleted,
                "deleted_bytes": deleted_bytes, "failures": failures, "partial": bool(failures)}

    def request(self, operation, payload, *, attachment_port=None, workbench_owner=None):
        if operation not in {"cleanup_list", "cleanup_preview", "cleanup_confirm", "cache_snapshot", "cache_clear"} or not isinstance(payload, dict):
            raise MobileStorageFileError("request_invalid")
        with self._lock, self.owner.formal_host.identity.authenticated_operation() as snapshot:
            self._authorize()
            if operation == "cleanup_list":
                return self._list(payload)
            with self._idle(attachment_port, snapshot, workbench_owner) as cache_lease:
                if operation in {"cache_snapshot", "cache_clear"}:
                    return self._harmless_cache(operation, payload, attachment_port, snapshot, cache_lease)
                return self._preview_selection(payload) if operation == "cleanup_preview" else self._confirm(payload)
