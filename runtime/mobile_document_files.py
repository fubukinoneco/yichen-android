"""Explicit, bounded ordinary-document access, never the installation root."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import codecs
import ctypes
import errno
import hashlib
import io
import mimetypes
import os
from pathlib import Path
import re
import stat
import struct
import threading
import unicodedata
from uuid import uuid4
import zipfile
import zlib


MAX_TEXT_BYTES = 65536
MAX_ENTRIES = 1000
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_ENTRY_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_EXPANDED_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 256
MAX_ARCHIVE_NODES = 512
MAX_ARCHIVE_DIRECTORY_BYTES = 256 * 1024
MAX_ARCHIVE_RATIO = 100
ARCHIVE_BUFFER_BYTES = 65536
MAX_DELETE_FILE_BYTES = 100 * 1024 * 1024
_ZIP_END = struct.Struct("<4s4H2IH")
_ZIP_CENTRAL = struct.Struct("<4s6H3I5H2I")
_DELIVERY_PAYLOAD_LOCK = threading.RLock()


class DocumentFileError(RuntimeError):
    def __init__(self, code, *, known_no_effect=False, message=None, details=None):
        self.code = "mobile.documents." + code
        self.known_no_effect = known_no_effect
        self.details = details
        super().__init__(message or self.code)


def _archive_error(code, stage, reason, *, member_index=None, known_no_effect=False):
    details = {"archive_stage": stage, "archive_reason": reason}
    if member_index is not None:
        details["member_index"] = member_index
    return DocumentFileError(code, known_no_effect=known_no_effect, details=details)


def _archive_exception(error, stage, *, known_no_effect=False):
    if isinstance(error, NotImplementedError):
        code, reason = "archive_format_unsupported", "unsupported_zip_feature"
    elif isinstance(error, UnicodeError):
        code, reason = "archive_invalid", "invalid_metadata_encoding"
    elif isinstance(error, (zipfile.BadZipFile, zlib.error, EOFError)):
        code, reason = "archive_invalid", "invalid_zip_data"
    elif isinstance(error, OSError):
        code, reason = "archive_io_failed", "io_unavailable"
    else:
        return DocumentFileError("archive_io_failed", known_no_effect=known_no_effect)
    return _archive_error(code, stage, reason, known_no_effect=known_no_effect)


@dataclass(frozen=True)
class DocumentDeleteCandidate:
    path: str
    parent_identity: tuple
    fingerprint: tuple
    sha256: str
    size_bytes: int


def relative_parts(value, *, root_allowed=False, _archive_member_index=None):
    def invalid(reason):
        if _archive_member_index is not None:
            return _archive_error("archive_path_invalid", "member_path", reason, member_index=_archive_member_index)
        return DocumentFileError("path_invalid")

    if not isinstance(value, str):
        raise invalid("invalid_type")
    if value == "" and root_allowed:
        return ()
    parts = value.split("/")
    try:
        valid_encoding = len(value.encode("utf-8")) <= 512 and all(len(part.encode("utf-8")) <= 120 for part in parts)
    except UnicodeError:
        valid_encoding = False
    if not value:
        raise invalid("empty_segment")
    if not valid_encoding:
        raise invalid("path_byte_limit_or_encoding")
    if len(parts) > 8:
        raise invalid("path_depth_limit")
    if value.startswith("/"):
        raise invalid("absolute_path")
    if any(not part for part in parts):
        raise invalid("empty_segment")
    if any(part.startswith(".") for part in parts):
        raise invalid("dot_or_parent_segment")
    if "\\" in value:
        raise invalid("backslash_separator")
    if ":" in value:
        raise invalid("colon_in_path")
    if any(ord(character) < 32 for character in value):
        raise invalid("control_character")
    return tuple(parts)


class DocumentFiles:
    """Pinned dir-fd authority on Android; unsupported platforms fail closed."""

    def __init__(self, root, library_path, *, payload_cache=None):
        self.root = Path(root).absolute()
        self.library_path = library_path
        self._lock = threading.RLock()
        self._publisher = None
        self._directory_publisher = None
        self.payload_cache = payload_cache
        self._payload_owner = threading.local()

    @contextmanager
    def payload_owner(self, cache, lease, scope):
        previous = getattr(self._payload_owner, "value", None)
        self._payload_owner.value = (cache, lease, scope)
        try:
            yield
        finally:
            self._payload_owner.value = previous

    @contextmanager
    def _payload_publication(self, target_name, *, sha256=None, size_bytes=None, attachment_id=None):
        owner = getattr(self._payload_owner, "value", None)
        if owner is None and self.payload_cache is not None and attachment_id is not None:
            owner = (self.payload_cache, "prepared:" + attachment_id.removeprefix("att_"),
                "prepared:" + attachment_id.removeprefix("att_"))
        measured = {"sha256": sha256, "size_bytes": size_bytes}
        # Serializes identical SHA writers in this process. Across processes,
        # create_new owns the fixed stage; a failed creator never removes it.
        with _DELIVERY_PAYLOAD_LOCK:
            if owner is not None:
                cache, lease, scope = owner
                cache.reserve("deliveries/" + target_name, lease, scope, **measured)
            yield measured
            if owner is not None:
                cache.commit("deliveries/" + target_name, lease, **measured)

    @staticmethod
    def supported():
        return os.name == "posix" and all(hasattr(os, flag) for flag in ("O_NOFOLLOW", "O_DIRECTORY", "O_CLOEXEC"))

    @contextmanager
    def directory(self, parts):
        if not self.supported():
            raise DocumentFileError("platform_unavailable")
        with self._lock:
            self.root.mkdir(mode=0o700, exist_ok=True)
            descriptor = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                for part in parts:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=descriptor)
                    os.close(descriptor)
                    descriptor = child
                yield descriptor
            finally:
                os.close(descriptor)

    def _publish(self, descriptor, source, target):
        if self._publisher is None:
            library = ctypes.CDLL(self.library_path)
            publish = library.yichen_identity_publish_file_no_replace
            publish.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t]
            publish.restype = ctypes.c_int
            self._publisher = publish
        source = f"/proc/self/fd/{descriptor}/{source}".encode("utf-8")
        target = f"/proc/self/fd/{descriptor}/{target}".encode("utf-8")
        result = int(self._publisher(source, len(source), target, len(target)))
        if result:
            raise DocumentFileError("already_exists" if result == errno.EEXIST else "publication_failed")

    @staticmethod
    def _unlink_owned_stage(descriptor, name, created):
        try:
            current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino) and stat.S_ISREG(current.st_mode):
                os.unlink(name, dir_fd=descriptor)
        except FileNotFoundError:
            pass

    def _publish_directory(self, descriptor, source, target):
        # The identity publisher deliberately accepts regular files only.
        # Bionic API 30+ exposes the same no-replace syscall for directories.
        if self._directory_publisher is None:
            try:
                publish = ctypes.CDLL(None, use_errno=True).renameat2
            except AttributeError:
                raise DocumentFileError("platform_unavailable") from None
            publish.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            publish.restype = ctypes.c_int
            self._directory_publisher = publish
        if self._directory_publisher(descriptor, source.encode("utf-8"), descriptor, target.encode("utf-8"), 1):
            code = ctypes.get_errno()
            raise DocumentFileError("already_exists" if code == errno.EEXIST else "publication_failed")

    @contextmanager
    def _child_directory(self, descriptor, parts):
        current = os.dup(descriptor)
        try:
            for part in parts:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=current)
                os.close(current)
                current = child
            yield current
        finally:
            os.close(current)

    @staticmethod
    def _checkpoint(cancelled):
        if cancelled():
            raise DocumentFileError("cancelled")

    @staticmethod
    def _fingerprint(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    def _archive_preflight(self, stream, size, cancelled):
        if size > MAX_ARCHIVE_BYTES:
            raise DocumentFileError("archive_budget_exceeded")
        stream.seek(0)
        signature = stream.read(4)
        if len(signature) != 4:
            raise DocumentFileError("archive_invalid")
        if signature not in {b"PK\x03\x04", b"PK\x05\x06"}:
            raise _archive_error("archive_format_unsupported", "central_directory", "not_supported_zip")
        if size < _ZIP_END.size:
            raise DocumentFileError("archive_invalid")
        stream.seek(max(0, size - 65535 - _ZIP_END.size))
        tail = stream.read(65535 + _ZIP_END.size)
        offset = tail.rfind(b"PK\x05\x06")
        if offset < 0 or len(tail) - offset < _ZIP_END.size:
            raise DocumentFileError("archive_invalid")
        end = _ZIP_END.unpack_from(tail, offset)
        end_offset = size - len(tail) + offset
        if offset + _ZIP_END.size + end[7] != len(tail):
            raise DocumentFileError("archive_invalid")
        if end[1] or end[2] or end[3] != end[4] or end[4] == 65535 or end[5] == 0xffffffff or end[6] == 0xffffffff:
            raise _archive_error("archive_format_unsupported", "central_directory", "unsupported_zip_feature")
        if end[5] + end[6] != end_offset:
            raise DocumentFileError("archive_invalid")
        if end[4] > MAX_ARCHIVE_ENTRIES or end[5] > MAX_ARCHIVE_DIRECTORY_BYTES:
            raise DocumentFileError("archive_budget_exceeded")
        # Bound actual central records before ZipFile allocates ZipInfo objects;
        # a forged small EOCD count must not conceal thousands of tiny entries.
        position, count = end[6], 0
        while position < end_offset:
            self._checkpoint(cancelled)
            stream.seek(position)
            header = stream.read(_ZIP_CENTRAL.size)
            if len(header) != _ZIP_CENTRAL.size:
                raise DocumentFileError("archive_invalid")
            record = _ZIP_CENTRAL.unpack(header)
            if record[0] != b"PK\x01\x02":
                raise _archive_error("archive_invalid", "central_directory", "invalid_zip_data", member_index=count + 1)
            if record[13] != 0:
                raise _archive_error("archive_format_unsupported", "central_directory", "unsupported_zip_feature", member_index=count + 1)
            if record[10] > 512 or record[11] > 256 or record[12] > 256:
                raise DocumentFileError("archive_budget_exceeded")
            position += _ZIP_CENTRAL.size + sum(record[10:13])
            count += 1
            if count > MAX_ARCHIVE_ENTRIES:
                raise DocumentFileError("archive_budget_exceeded")
        if count != end[4] or position != end_offset:
            raise DocumentFileError("archive_invalid")
        return count, end[6]

    def _archive_plan(self, archive, count, central_offset, cancelled):
        values = archive.infolist()
        if len(values) != count:
            raise DocumentFileError("archive_invalid")
        entries, explicit, nodes = [], set(), {}
        total, compressed = 0, 0
        for index, info in enumerate(values, 1):
            self._checkpoint(cancelled)
            if info.flag_bits & (1 | 0x40 | 0x2000):
                raise _archive_error("archive_encrypted", "central_directory", "encrypted_member", member_index=index)
            if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise _archive_error("archive_format_unsupported", "central_directory", "unsupported_compression", member_index=index)
            if info.flag_bits & ~0x080e:
                raise _archive_error("archive_format_unsupported", "central_directory", "unsupported_zip_feature", member_index=index)
            extra, position = info.extra, 0
            while position < len(extra):
                if len(extra) - position < 4:
                    raise DocumentFileError("archive_invalid")
                tag, length = struct.unpack_from("<HH", extra, position)
                position += 4 + length
                if position > len(extra):
                    raise DocumentFileError("archive_invalid")
                if tag not in {0x5455, 0x7875, 0x7075, 0x6375}:
                    raise _archive_error("archive_format_unsupported", "central_directory", "unsupported_zip_feature", member_index=index)
            name = info.orig_filename
            kind = "directory" if name.endswith("/") else "file"
            parts = relative_parts(name[:-1] if kind == "directory" else name, _archive_member_index=index)
            mode = stat.S_IFMT(info.external_attr >> 16)
            if (mode not in {0, stat.S_IFDIR if kind == "directory" else stat.S_IFREG}
                    or info.external_attr & (0x08 | 0x400)):
                raise _archive_error("archive_entry_unsupported", "central_directory", "unsupported_entry_type", member_index=index)
            path = "/".join(parts)
            key = unicodedata.normalize("NFC", path).casefold()
            if key in explicit:
                raise _archive_error("archive_duplicate_path", "member_path", "duplicate_path", member_index=index)
            explicit.add(key)
            for depth in range(1, len(parts) + 1):
                node = parts[:depth]
                node_key = unicodedata.normalize("NFC", "/".join(node)).casefold()
                node_kind = kind if depth == len(parts) else "directory"
                previous = nodes.get(node_key)
                if previous is not None and previous != (node, node_kind):
                    raise _archive_error("archive_path_conflict", "member_path", "conflicting_path", member_index=index)
                nodes[node_key] = (node, node_kind)
            if len(nodes) > MAX_ARCHIVE_NODES:
                raise DocumentFileError("archive_budget_exceeded")
            if (info.header_offset < 0 or info.header_offset + 30 + info.compress_size > central_offset
                    or kind == "directory" and info.file_size != 0):
                raise _archive_error("archive_invalid", "central_directory", "invalid_member_layout", member_index=index)
            if info.file_size > MAX_ARCHIVE_ENTRY_BYTES:
                raise DocumentFileError("archive_budget_exceeded")
            total += info.file_size
            compressed += info.compress_size
            if (total > MAX_ARCHIVE_EXPANDED_BYTES or info.file_size > max(1024 * 1024, MAX_ARCHIVE_RATIO * info.compress_size)
                    or total > max(1024 * 1024, MAX_ARCHIVE_RATIO * compressed)):
                raise DocumentFileError("archive_budget_exceeded")
            entries.append((info, parts, kind))
        return sorted(entries, key=lambda item: item[1]), nodes, total

    @staticmethod
    def _open_archive_member(archive, info):
        try:
            return archive.open(info, "r")
        except (zipfile.BadZipFile, UnicodeError, NotImplementedError, OSError, EOFError, zlib.error) as error:
            raise _archive_exception(error, "member_header") from None

    def _cleanup_archive_stage(self, parent, staged, descriptor, identity, created):
        info = os.stat(staged, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != identity:
            raise DocumentFileError("archive_cleanup_unknown")
        for parts, (node_identity, kind) in sorted(created.items(), key=lambda item: len(item[0]), reverse=True):
            with self._child_directory(descriptor, parts[:-1]) as current:
                node = os.stat(parts[-1], dir_fd=current, follow_symlinks=False)
                if (node.st_dev, node.st_ino) != node_identity or (
                    not stat.S_ISDIR(node.st_mode) if kind == "directory" else not stat.S_ISREG(node.st_mode) or node.st_nlink != 1
                ):
                    raise DocumentFileError("archive_cleanup_unknown")
                if kind == "directory":
                    os.rmdir(parts[-1], dir_fd=current)
                else:
                    os.unlink(parts[-1], dir_fd=current)
        info = os.stat(staged, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != identity:
            raise DocumentFileError("archive_cleanup_unknown")
        os.rmdir(staged, dir_fd=parent)
        os.fsync(parent)

    def _extract_archive(self, archive, entries, nodes, total, target, unchanged, cancelled):
        for _, parts, _ in entries:
            try:
                relative_parts("/".join((*target, *parts)))
            except DocumentFileError:
                raise _archive_error("archive_path_invalid", "destination_path", "combined_path_rejected",
                    known_no_effect=True) from None
        with self.directory(target[:-1]) as parent:
            try:
                os.stat(target[-1], dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise DocumentFileError("already_exists", known_no_effect=True)
            staged = ".yichen-unpack-" + uuid4().hex
            os.mkdir(staged, mode=0o700, dir_fd=parent)
            descriptor, identity = None, None
            created, published = {}, False
            try:
                info = os.stat(staged, dir_fd=parent, follow_symlinks=False)
                identity = (info.st_dev, info.st_ino)
                descriptor = os.open(staged, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
                opened = os.fstat(descriptor)
                if not stat.S_ISDIR(opened.st_mode) or (opened.st_dev, opened.st_ino) != identity:
                    raise DocumentFileError("archive_cleanup_unknown")
                for parts, kind in sorted(nodes.values(), key=lambda item: (len(item[0]), item[0])):
                    if kind != "directory":
                        continue
                    self._checkpoint(cancelled)
                    with self._child_directory(descriptor, parts[:-1]) as current:
                        os.mkdir(parts[-1], mode=0o700, dir_fd=current)
                        node = os.stat(parts[-1], dir_fd=current, follow_symlinks=False)
                        created[parts] = ((node.st_dev, node.st_ino), kind)
                expanded = 0
                for info, parts, kind in entries:
                    self._checkpoint(cancelled)
                    with self._open_archive_member(archive, info) as source:
                        if kind == "directory":
                            if source.read(1):
                                raise DocumentFileError("archive_invalid")
                            continue
                        with self._child_directory(descriptor, parts[:-1]) as current:
                            handle = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                                0o600, dir_fd=current)
                            node = os.fstat(handle)
                            created[parts] = ((node.st_dev, node.st_ino), kind)
                            with os.fdopen(handle, "wb") as sink:
                                size = 0
                                while True:
                                    self._checkpoint(cancelled)
                                    data = source.read(ARCHIVE_BUFFER_BYTES)
                                    self._checkpoint(cancelled)
                                    if not data:
                                        break
                                    size += len(data)
                                    expanded += len(data)
                                    if size > min(info.file_size, MAX_ARCHIVE_ENTRY_BYTES) or expanded > MAX_ARCHIVE_EXPANDED_BYTES:
                                        raise DocumentFileError("archive_budget_exceeded")
                                    sink.write(data)
                                if size != info.file_size:
                                    raise DocumentFileError("archive_invalid")
                                sink.flush()
                                os.fsync(sink.fileno())
                if expanded != total or not unchanged():
                    raise DocumentFileError("archive_source_changed")
                for parts, kind in sorted(nodes.values(), key=lambda item: len(item[0]), reverse=True):
                    if kind == "directory":
                        with self._child_directory(descriptor, parts) as current:
                            os.fsync(current)
                os.fsync(descriptor)
                self._checkpoint(cancelled)
                if not unchanged():
                    raise DocumentFileError("archive_source_changed")
                current = os.stat(staged, dir_fd=parent, follow_symlinks=False)
                if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != identity:
                    raise DocumentFileError("archive_cleanup_unknown")
                self._publish_directory(parent, staged, target[-1])
                published = True
                os.fsync(parent)
                return {"target_directory": "/".join(target), "created": True, "entry_count": len(entries),
                    "file_count": sum(kind == "file" for _, _, kind in entries),
                    "directory_count": sum(kind == "directory" for _, kind in nodes.values()),
                    "expanded_size_bytes": expanded, "contents_included": False}
            except Exception as error:
                if not published:
                    try:
                        self._cleanup_archive_stage(parent, staged, descriptor, identity, created)
                    except Exception:
                        raise DocumentFileError("archive_cleanup_unknown") from None
                    if isinstance(error, DocumentFileError):
                        raise DocumentFileError(error.code.removeprefix("mobile.documents."),
                            known_no_effect=True, details=error.details) from None
                    raise _archive_exception(error, "extraction", known_no_effect=True) from None
                raise DocumentFileError("publication_unknown") from None
            finally:
                if descriptor is not None:
                    os.close(descriptor)

    def _archive_text_page(self, archive, selected, arguments, archive_size, archive_sha256, cancelled):
        offset, max_chars = arguments.get("byte_offset", 0), arguments.get("max_chars", 16384)
        if (type(offset) is not int or not 0 <= offset <= selected.file_size
                or type(max_chars) is not int or not 1 <= max_chars <= 32768):
            raise DocumentFileError("arguments_invalid")
        digest, size, window = hashlib.sha256(), 0, bytearray()
        decoder = codecs.getincrementaldecoder("utf-8")("strict")
        with self._open_archive_member(archive, selected) as raw:
            while True:
                self._checkpoint(cancelled)
                data = raw.read(ARCHIVE_BUFFER_BYTES)
                self._checkpoint(cancelled)
                try:
                    decoded = decoder.decode(data, final=not data)
                except UnicodeDecodeError:
                    raise _archive_error("file_not_readable_text", "member_text", "invalid_utf8") from None
                if "\x00" in decoded:
                    raise _archive_error("file_not_readable_text", "member_text", "nul_in_text")
                if not data:
                    break
                begin, size = size, size + len(data)
                if size > min(selected.file_size, MAX_ARCHIVE_ENTRY_BYTES):
                    raise DocumentFileError("archive_budget_exceeded")
                digest.update(data)
                left, right = max(begin, offset), min(size, offset + MAX_TEXT_BYTES)
                if left < right:
                    window.extend(data[left - begin:right - begin])
        if size != selected.file_size:
            raise DocumentFileError("archive_invalid")
        try:
            text = codecs.getincrementaldecoder("utf-8")("strict").decode(bytes(window),
                final=offset + len(window) == size)[:max_chars]
        except UnicodeError:
            raise DocumentFileError("archive_byte_offset_invalid") from None
        data = text.encode("utf-8")
        end = offset + len(data)
        return {"path": arguments["path"], "member": arguments["member"], "content": text,
            "page_version": 1, "offset_unit": "bytes", "encoding": "utf-8",
            "byte_offset": offset, "chunk_bytes": len(data), "chunk_sha256": hashlib.sha256(data).hexdigest(),
            "next_offset": end if end < size else None, "size_bytes": size,
            "archive_size_bytes": archive_size, "archive_sha256": archive_sha256,
            "member_sha256": digest.hexdigest(), "member_crc32": f"{selected.CRC:08x}",
            "untrusted_content": True}

    def _archive_action(self, operation, arguments, parts, cancelled):
        if len(parts) != 2 or parts[0] != "uploads" or re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{1,10}", parts[1]) is None:
            raise DocumentFileError("archive_source_invalid", known_no_effect=True)
        target = relative_parts(arguments["target_directory"]) if operation == "archive_extract" else None
        limit, after = arguments.get("limit", 20), arguments.get("after_path")
        if operation == "archive_list" and (type(limit) is not int or not 1 <= limit <= 50):
            raise DocumentFileError("arguments_invalid")
        if after is not None:
            relative_parts(after)
        entered_extract, stage = False, "source"
        try:
            with self.directory(parts[:-1]) as descriptor:
                handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
                with os.fdopen(handle, "rb") as stream:
                    before = os.fstat(stream.fileno())
                    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                        raise DocumentFileError("archive_source_invalid")
                    stage = "central_directory"
                    count, central = self._archive_preflight(stream, before.st_size, cancelled)
                    with zipfile.ZipFile(stream, "r") as archive:
                        entries, nodes, total = self._archive_plan(archive, count, central, cancelled)
                        unchanged = lambda: self._fingerprint(os.fstat(stream.fileno())) == self._fingerprint(before)
                        if operation == "archive_extract":
                            entered_extract, stage = True, "extraction"
                            result = self._extract_archive(archive, entries, nodes, total, target, unchanged, cancelled)
                            return {"path": arguments["path"], **result}
                        if operation in {"archive_read_text", "archive_read_text_page_v1"}:
                            member = arguments["member"]
                            relative_parts(member)
                            selected = next((item for item, path, kind in entries
                                if "/".join(path) == member and kind == "file"), None)
                            if selected is None:
                                raise DocumentFileError("archive_member_unavailable")
                            stage = "member_data"
                            if operation == "archive_read_text_page_v1":
                                stage = "source"
                                stream.seek(0)
                                digest, source_size = hashlib.sha256(), 0
                                while True:
                                    self._checkpoint(cancelled)
                                    data = stream.read(ARCHIVE_BUFFER_BYTES)
                                    if not data:
                                        break
                                    source_size += len(data)
                                    if source_size > min(before.st_size, MAX_ARCHIVE_BYTES):
                                        raise DocumentFileError("archive_source_changed")
                                    digest.update(data)
                                if source_size != before.st_size or not unchanged():
                                    raise DocumentFileError("archive_source_changed")
                                stage = "member_data"
                                result = self._archive_text_page(archive, selected, arguments,
                                    source_size, digest.hexdigest(), cancelled)
                                stage = "source"
                                self._checkpoint(cancelled)
                                if (not unchanged() or self._fingerprint(os.stat(parts[-1], dir_fd=descriptor,
                                        follow_symlinks=False)) != self._fingerprint(before)):
                                    raise DocumentFileError("archive_source_changed")
                                return result
                            start, max_lines = arguments.get("start_line", 1), arguments.get("max_lines", 500)
                            if type(start) is not int or start < 1 or type(max_lines) is not int or not 1 <= max_lines <= 10000:
                                raise DocumentFileError("arguments_invalid")
                            lines, used, next_line = [], 0, None
                            try:
                                with self._open_archive_member(archive, selected) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as text:
                                    for number, line in enumerate(text, 1):
                                        self._checkpoint(cancelled)
                                        if "\x00" in line:
                                            raise _archive_error("file_not_readable_text", "member_text", "nul_in_text")
                                        size = len(line.encode("utf-8"))
                                        if size > MAX_TEXT_BYTES:
                                            raise DocumentFileError("text_requires_page_v1")
                                        if number < start:
                                            continue
                                        if len(lines) >= max_lines or used + size > MAX_TEXT_BYTES:
                                            next_line = number
                                            break
                                        lines.append(line)
                                        used += size
                            except UnicodeDecodeError:
                                raise _archive_error("file_not_readable_text", "member_text", "invalid_utf8") from None
                            if not unchanged():
                                raise DocumentFileError("archive_source_changed")
                            return {"path": arguments["path"], "member": member, "content": "".join(lines),
                                "start_line": start, "next_start_line": next_line, "limit_reached": next_line is not None,
                                "size_bytes": selected.file_size, "untrusted_content": True}
                        selected = [(info, path, kind) for info, path, kind in entries if after is None or "/".join(path) > after]
                        self._checkpoint(cancelled)
                        if not unchanged():
                            raise DocumentFileError("archive_source_changed")
                        page = [{"path": "/".join(path), "kind": kind, "size_bytes": info.file_size,
                            "compressed_size_bytes": info.compress_size, "crc32": f"{info.CRC:08x}"}
                            for info, path, kind in selected[:limit]]
                        return {"path": arguments["path"], "format": "zip", "entries": page,
                            "entry_count": len(entries), "expanded_size_bytes": total, "contents_included": False,
                            "next_after_path": page[-1]["path"] if len(selected) > limit else None}
        except DocumentFileError as error:
            if not entered_extract:
                error.known_no_effect = True
            raise
        except (zipfile.BadZipFile, UnicodeError, NotImplementedError, OSError, EOFError, zlib.error) as error:
            raise _archive_exception(error, stage, known_no_effect=not entered_extract) from None

    def _deliver_file(self, arguments, parts, cancelled):
        try:
            with self._source_stream(parts) as source:
                return self.deliver_stream(arguments, parts, source, cancelled=cancelled)
        except OSError:
            raise DocumentFileError("filesystem_unavailable", known_no_effect=True) from None

    @contextmanager
    def _source_stream(self, parts):
        with self.directory(parts[:-1]) as descriptor:
            handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
            with os.fdopen(handle, "rb") as stream:
                yield stream

    def deliver_stream(self, arguments, parts, source, *, cancelled=lambda: False, unchanged=lambda: True,
            expected_sha256=None):
        """Keep SAF and private sources on the same bounded private delivery snapshot path."""
        from core.beichen_hub.contracts import AttachmentLocator, AttachmentReference
        media_type = arguments.get("media_type", "file")
        filename = arguments.get("filename", parts[-1])
        if (media_type not in {"file", "image", "audio", "video"} or not isinstance(filename, str)
                or len(relative_parts(filename)) != 1):
            raise DocumentFileError("arguments_invalid", known_no_effect=True)
        from mobile_office_formats import OFFICE_MIMES
        from mobile_note_drafts import DRAFT_MIMES
        suffix = filename.rpartition(".")[2].casefold()
        mime_type = None
        if media_type == "file" and "." in filename:
            mime_type = DRAFT_MIMES["docx"] if suffix == "docx" else OFFICE_MIMES.get(suffix)
        mime_type = mime_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        attachment_id = "att_" + uuid4().hex
        target_name = attachment_id + ".bin"
        staged = ".yichen-delivery-" + hashlib.sha256(target_name.encode("utf-8")).hexdigest()[:32]
        published, publication_entered = False, False
        try:
            with self._payload_publication(target_name) as measured, self.directory(()) as root:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_ARCHIVE_ENTRY_BYTES:
                    raise DocumentFileError("delivery_file_invalid")
                try:
                    os.mkdir("deliveries", mode=0o700, dir_fd=root)
                except FileExistsError:
                    pass
                with self._child_directory(root, ("deliveries",)) as target:
                    attachment = AttachmentReference(attachment_id=attachment_id, media_type=media_type, filename=filename,
                        mime_type=mime_type,
                        size_bytes=before.st_size, locators=[AttachmentLocator(kind="local_path",
                            value=str(self.root / "deliveries" / (staged + ".bin")), temporary=True)])
                    fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=target)
                    stage_identity = os.fstat(fd)
                    size, digest = 0, hashlib.sha256()
                    try:
                        with os.fdopen(fd, "wb") as destination:
                            while chunk := source.read(ARCHIVE_BUFFER_BYTES):
                                self._checkpoint(cancelled)
                                size += len(chunk)
                                if size > MAX_ARCHIVE_ENTRY_BYTES:
                                    raise DocumentFileError("delivery_file_too_large")
                                digest.update(chunk)
                                destination.write(chunk)
                            destination.flush()
                            os.fsync(destination.fileno())
                        self._checkpoint(cancelled)
                        failed_check = None
                        if size != before.st_size:
                            failed_check = "length_changed"
                        elif self._fingerprint(os.fstat(source.fileno())) != self._fingerprint(before):
                            failed_check = "descriptor_changed"
                        elif not unchanged():
                            failed_check = "source_reproof_changed"
                        if failed_check:
                            raise DocumentFileError("delivery_source_changed",
                                details={"delivery_check": failed_check}, message=
                                "The source did not remain stable during attachment preparation. No attachment was published. "
                                "Do not retry the unchanged request repeatedly; inspect the source or ask the user to resolve it.")
                        hexdigest = digest.hexdigest()
                        if expected_sha256 is not None and hexdigest != expected_sha256:
                            raise DocumentFileError("delivery_source_changed",
                                details={"delivery_check": "saved_content_changed"},
                                message="文件内容与已校验保存的版本不同，未发送附件。请用户核对，不要替换为其他文件。")
                        publication_entered = True
                        self._publish(target, staged, target_name)
                        published = True
                        os.fsync(target)
                        measured.update(sha256=hexdigest, size_bytes=size)
                        attachment = attachment.model_copy(update={"locators": [AttachmentLocator(kind="local_path",
                            value=str(self.root / "deliveries" / target_name), temporary=True)],
                            "metadata": {"sha256": hexdigest, "source": "android_ordinary_document"}})
                        return {"status": "queued_for_delivery", "filename": filename, "size_bytes": size,
                            "sha256": hexdigest, "_response_attachments": [attachment.model_dump(mode="json")]}
                    finally:
                        self._unlink_owned_stage(target, staged, stage_identity)
        except (DocumentFileError, OSError, RuntimeError) as error:
            if published or publication_entered:
                raise DocumentFileError("publication_unknown") from None
            code = error.code.removeprefix("mobile.documents.") if isinstance(error, DocumentFileError) else "filesystem_unavailable"
            if code == "delivery_source_changed" and isinstance(error, DocumentFileError):
                raise DocumentFileError(code, known_no_effect=True, message=str(error), details=error.details) from None
            raise DocumentFileError(code, known_no_effect=True) from None

    def publish_delivery_bytes(self, content, *, sha256, mime_type, filename, metadata=None, kind="meme"):
        """Freeze owned generated media in the existing delivery-file namespace."""
        from core.beichen_hub.contracts import AttachmentLocator, AttachmentReference
        if (not isinstance(content, bytes) or not 0 < len(content) <= MAX_ARCHIVE_ENTRY_BYTES
                or not isinstance(sha256, str) or re.fullmatch(r"[0-9a-f]{64}", sha256) is None
                or mime_type not in {"image/png", "image/jpeg", "image/gif", "image/webp"}
                or not isinstance(filename, str) or len(relative_parts(filename)) != 1 or kind not in {"meme", "sticker", "file", "system_image"}
                or kind == "file" and (mime_type != "image/png" or hashlib.sha256(content).hexdigest() != sha256)
                or kind == "system_image" and (mime_type != "image/jpeg" or len(content) > 256 * 1024
                    or not content.startswith(b"\xff\xd8") or not content.endswith(b"\xff\xd9")
                    or hashlib.sha256(content).hexdigest() != sha256
                    or getattr(self._payload_owner, "value", None) is None)):
            raise DocumentFileError("delivery_file_invalid", known_no_effect=True)
        attachment_id = "att_" + uuid4().hex
        # Reuse the native cache's file namespace without relaxing chart PNGs.
        target_name = ("file" if kind == "system_image" else kind) + "-" + sha256 + ".bin"
        staged = ".yichen-delivery-" + hashlib.sha256(target_name.encode("utf-8")).hexdigest()[:32]
        with self._payload_publication(target_name, sha256=sha256, size_bytes=len(content),
                attachment_id=attachment_id), self.directory(()) as root:
            try:
                os.mkdir("deliveries", mode=0o700, dir_fd=root)
            except FileExistsError:
                pass
            with self._child_directory(root, ("deliveries",)) as target:
                try:
                    handle = os.open(target_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                        dir_fd=target)
                except FileNotFoundError:
                    handle = None
                if handle is not None:
                    with os.fdopen(handle, "rb") as existing:
                        info = os.fstat(existing.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(content):
                            raise DocumentFileError("delivery_file_invalid", known_no_effect=True)
                        if kind in {"file", "system_image"} and hashlib.sha256(existing.read(len(content) + 1)).hexdigest() != sha256:
                            raise DocumentFileError("delivery_file_invalid", known_no_effect=True)
                else:
                    if hashlib.sha256(content).hexdigest() != sha256:
                        raise DocumentFileError("delivery_file_invalid", known_no_effect=True)
                    handle = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                        0o600, dir_fd=target)
                    stage_identity = os.fstat(handle)
                    try:
                        with os.fdopen(handle, "wb") as destination:
                            destination.write(content)
                            destination.flush()
                            os.fsync(destination.fileno())
                        self._publish(target, staged, target_name)
                        os.fsync(target)
                    finally:
                        self._unlink_owned_stage(target, staged, stage_identity)
        return AttachmentReference(attachment_id=attachment_id, media_type="image", filename=filename,
            mime_type=mime_type, size_bytes=len(content), locators=[AttachmentLocator(kind="local_path",
                value=str(self.root / "deliveries" / target_name), temporary=False)],
            metadata={**dict(metadata or {}), "sha256": sha256, "source": "android_" + kind + "_delivery"})

    def _delete_digest(self, stream, cancelled):
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise DocumentFileError("delete_file_invalid", known_no_effect=True)
        if before.st_size > MAX_DELETE_FILE_BYTES:
            raise DocumentFileError("delete_file_too_large", known_no_effect=True)
        size, digest = 0, hashlib.sha256()
        while True:
            self._checkpoint(cancelled)
            data = stream.read(ARCHIVE_BUFFER_BYTES)
            if not data:
                break
            size += len(data)
            if size > min(before.st_size, MAX_DELETE_FILE_BYTES):
                raise DocumentFileError("delete_source_changed", known_no_effect=True)
            digest.update(data)
        self._checkpoint(cancelled)
        if size != before.st_size or self._fingerprint(before) != self._fingerprint(os.fstat(stream.fileno())):
            raise DocumentFileError("delete_source_changed", known_no_effect=True)
        return before, digest.hexdigest()

    def prepare_delete(self, path, *, cancelled=lambda: False):
        """Freeze the exact regular-file version before informed confirmation."""
        try:
            parts = relative_parts(path)
            self._checkpoint(cancelled)
            with self.directory(parts[:-1]) as descriptor:
                parent = os.fstat(descriptor)
                selected = os.stat(parts[-1], dir_fd=descriptor, follow_symlinks=False)
                if not stat.S_ISREG(selected.st_mode) or selected.st_nlink != 1:
                    raise DocumentFileError("delete_file_invalid")
                handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
                with os.fdopen(handle, "rb") as stream:
                    info, digest = self._delete_digest(stream, cancelled)
                    if self._fingerprint(os.stat(parts[-1], dir_fd=descriptor, follow_symlinks=False)) != self._fingerprint(info):
                        raise DocumentFileError("delete_source_changed")
                return DocumentDeleteCandidate(path, (parent.st_dev, parent.st_ino), self._fingerprint(info), digest, info.st_size)
        except DocumentFileError as error:
            error.known_no_effect = True
            raise
        except OSError as error:
            code = "file_not_found" if isinstance(error, FileNotFoundError) else "delete_file_invalid" if error.errno == errno.ELOOP else "filesystem_unavailable"
            raise DocumentFileError(code, known_no_effect=True) from None

    def delete_file(self, candidate, *, cancelled=lambda: False):
        """Capture by atomic rename, verify, then unlink only the frozen inode.

        A stat/unlink pair would delete a replacement pathname. The reserved
        hidden capture is never an agent-addressable path; failed verification
        restores it without overwriting any concurrently created replacement.
        """
        if not isinstance(candidate, DocumentDeleteCandidate):
            raise DocumentFileError("delete_candidate_invalid", known_no_effect=True)
        parts = relative_parts(candidate.path)
        captured, removed, capture_entered = False, False, False
        staged = ".yichen-delete-" + uuid4().hex
        try:
            with self.directory(parts[:-1]) as descriptor:
                try:
                    self._checkpoint(cancelled)
                    parent = os.fstat(descriptor)
                    if (parent.st_dev, parent.st_ino) != candidate.parent_identity:
                        raise DocumentFileError("delete_source_changed")
                    handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
                    with os.fdopen(handle, "rb") as source:
                        info, digest = self._delete_digest(source, cancelled)
                        if (self._fingerprint(info) != candidate.fingerprint or digest != candidate.sha256
                                or self._fingerprint(os.stat(parts[-1], dir_fd=descriptor, follow_symlinks=False)) != candidate.fingerprint):
                            raise DocumentFileError("delete_source_changed")
                        self._checkpoint(cancelled)
                        capture_entered = True
                        self._publish_directory(descriptor, parts[-1], staged)
                        captured = True
                        handle = os.open(staged, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
                        with os.fdopen(handle, "rb") as held:
                            current, digest = self._delete_digest(held, cancelled)
                            # Rename changes ctime, not the inode/content version.
                            if self._fingerprint(current)[:4] != candidate.fingerprint[:4] or digest != candidate.sha256:
                                raise DocumentFileError("delete_source_changed")
                            self._checkpoint(cancelled)
                            if self._fingerprint(os.stat(staged, dir_fd=descriptor, follow_symlinks=False)) != self._fingerprint(current):
                                raise DocumentFileError("delete_source_changed")
                            try:
                                os.stat(parts[-1], dir_fd=descriptor, follow_symlinks=False)
                            except FileNotFoundError:
                                pass
                            else:
                                raise DocumentFileError("delete_source_changed")
                            os.unlink(staged, dir_fd=descriptor)
                            removed = True
                    os.fsync(descriptor)
                    for name in (staged, parts[-1]):
                        try:
                            os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        raise DocumentFileError("delete_outcome_unknown")
                    return {"path": candidate.path, "deleted": True, "exists": False,
                        "sha256": candidate.sha256, "size_bytes": candidate.size_bytes}
                except Exception as error:
                    if removed:
                        raise DocumentFileError("delete_outcome_unknown") from None
                    if captured:
                        try:
                            self._publish_directory(descriptor, staged, parts[-1])
                            os.fsync(descriptor)
                        except Exception:
                            # Preserve both objects; never delete a replacement.
                            raise DocumentFileError("delete_outcome_unknown") from None
                    elif capture_entered:
                        try:
                            os.stat(staged, dir_fd=descriptor, follow_symlinks=False)
                        except FileNotFoundError:
                            pass
                        else:
                            raise DocumentFileError("delete_outcome_unknown") from None
                    code = error.code.removeprefix("mobile.documents.") if isinstance(error, DocumentFileError) else (
                        "file_not_found" if isinstance(error, FileNotFoundError) else "delete_source_changed" if isinstance(error, OSError) and error.errno == errno.ELOOP else "filesystem_unavailable")
                    raise DocumentFileError(code, known_no_effect=True) from None
        except OSError as error:
            code = "file_not_found" if isinstance(error, FileNotFoundError) else "filesystem_unavailable"
            raise DocumentFileError(code, known_no_effect=True) from None

    def invoke(self, operation, arguments, *, cancelled=lambda: False):
        if not isinstance(arguments, dict):
            raise DocumentFileError("arguments_invalid")
        expected = ({"path", "after_name", "limit"} if operation == "list" else {"path", "after_path", "limit"}
            if operation == "archive_list" else {"path", "text"} if operation == "create_text" else {"path", "target_directory"}
            if operation == "archive_extract" else {"path", "member", "start_line", "max_lines"}
            if operation == "archive_read_text" else {"path", "member", "byte_offset", "max_chars"}
            if operation == "archive_read_text_page_v1" else {"path", "media_type", "filename"} if operation == "deliver_file" else
            {"path", "offset", "max_chars", "encoding", "page"} if operation in {"read_text_page", "read_document"} else {"path"})
        if (operation not in {"list", "read_text", "read_text_page", "read_document", "create_text", "create_directory", "archive_list", "archive_read_text", "archive_read_text_page_v1", "archive_extract", "deliver_file"} or "path" not in arguments
                or set(arguments) - expected or operation not in {"list", "read_text_page", "read_document", "archive_list", "archive_read_text", "archive_read_text_page_v1", "deliver_file"} and set(arguments) != expected
                or operation in {"archive_read_text", "archive_read_text_page_v1"} and "member" not in arguments):
            raise DocumentFileError("arguments_invalid")
        parts = relative_parts(arguments["path"], root_allowed=operation == "list")
        if operation == "create_text":
            from mobile_office_formats import requires_document_writer
            if requires_document_writer(parts[-1]):
                raise DocumentFileError("text_format_unsupported", known_no_effect=True)
        if cancelled():
            raise DocumentFileError("cancelled")
        try:
            if operation in {"archive_list", "archive_read_text", "archive_read_text_page_v1", "archive_extract"}:
                return self._archive_action(operation, arguments, parts, cancelled)
            if operation == "deliver_file":
                return self._deliver_file(arguments, parts, cancelled)
            if operation == "list":
                limit, after = arguments.get("limit", 20), arguments.get("after_name")
                if type(limit) is not int or not 1 <= limit <= 50:
                    raise DocumentFileError("arguments_invalid")
                if after is not None and len(relative_parts(after)) != 1:
                    raise DocumentFileError("arguments_invalid")
                with self.directory(parts) as descriptor:
                    entries, names = [], []
                    with os.scandir(descriptor) as values:
                        for index, value in enumerate(values):
                            if index >= MAX_ENTRIES:
                                raise DocumentFileError("directory_too_large")
                            if value.name.startswith("."):
                                continue
                            try:
                                relative_parts(value.name)
                            except DocumentFileError:
                                continue
                            if after is None or value.name > after:
                                names.append(value.name)
                    next_name = None
                    for name in sorted(names):
                        info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                        kind = "directory" if stat.S_ISDIR(info.st_mode) else "file" if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else None
                        if kind is not None:
                            if len(entries) == limit:
                                next_name = entries[-1]["name"]
                                break
                            entries.append({"name": name, "kind": kind, "size_bytes": info.st_size if kind == "file" else None})
                    return {"path": arguments["path"], "entries": entries, "next_after_name": next_name}
            with self.directory(parts[:-1]) as descriptor:
                if operation == "create_directory":
                    os.mkdir(parts[-1], mode=0o700, dir_fd=descriptor)
                    os.fsync(descriptor)
                    return {"path": arguments["path"], "created": True}
                if operation in {"read_text", "read_text_page", "read_document"}:
                    handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
                    with os.fdopen(handle, "rb") as stream:
                        info = os.fstat(stream.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            raise DocumentFileError("file_not_readable_text")
                        if operation == "read_text":
                            if info.st_size > MAX_TEXT_BYTES: raise DocumentFileError("file_not_readable_text")
                            data = stream.read(MAX_TEXT_BYTES + 1)
                            if len(data) > MAX_TEXT_BYTES: raise DocumentFileError("text_too_large")
                            return {"path": arguments["path"], "text": data.decode("utf-8", errors="strict"), "size_bytes": len(data)}
                        from mobile_document_readers import read_stream_page
                        result = read_stream_page(stream, Path(parts[-1]).suffix if operation == "read_document" else ".txt",
                            offset=arguments.get("offset", 0), max_chars=arguments.get("max_chars", 16000),
                            page=arguments.get("page", 1), encoding=arguments.get("encoding", "auto"), cancelled=cancelled)
                        if self._fingerprint(info) != self._fingerprint(os.fstat(stream.fileno())):
                            raise DocumentFileError("document_source_changed")
                        self._checkpoint(cancelled)
                        return {"path": arguments["path"], "size_bytes": info.st_size, **result}
                text = arguments["text"]
                if not isinstance(text, str):
                    raise DocumentFileError("arguments_invalid")
                data = text.encode("utf-8")
                if len(data) > MAX_TEXT_BYTES:
                    raise DocumentFileError("text_too_large")
                staged = ".yichen-new-" + uuid4().hex
                handle = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=descriptor)
                try:
                    with os.fdopen(handle, "wb") as stream:
                        stream.write(data); stream.flush(); os.fsync(stream.fileno())
                    if cancelled():
                        raise DocumentFileError("cancelled")
                    self._publish(descriptor, staged, parts[-1])
                    os.fsync(descriptor)
                    return {"path": arguments["path"], "created": True, "size_bytes": len(data)}
                finally:
                    try:
                        os.unlink(staged, dir_fd=descriptor)
                    except FileNotFoundError:
                        pass
        except (UnicodeError, OSError) as error:
            code = "already_exists" if isinstance(error, FileExistsError) else "filesystem_unavailable"
            raise DocumentFileError(code) from None
