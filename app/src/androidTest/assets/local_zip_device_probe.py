"""Real DocumentFiles/Bionic ZIP I/O on a newly allocated synthetic test root.

run_json(<canonical files>/component-validation/<new batch>/local-zip, library)
is callable independently by the shared test APK. No fake publisher, identity,
TaskPort or model is used; this proves the Android filesystem layer only.
"""
import json
import os
from pathlib import Path
import stat
from uuid import uuid4
import zipfile

from mobile_document_files import DocumentFiles, DocumentFileError, MAX_ARCHIVE_BYTES


def _require(value, code):
    if not value:
        raise RuntimeError("probe.local_zip." + code)


def _cleanup(root, identity):
    """Only this newly allocated root; pinned no-follow descent, no rmtree."""
    info = os.lstat(root)
    _require(stat.S_ISDIR(info.st_mode) and (info.st_dev, info.st_ino) == identity, "cleanup_root_changed")
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    count = 0
    def clear(parent):
        nonlocal count
        with os.scandir(parent) as stream:
            names = [entry.name for entry in stream]
        for name in names:
            count += 1
            _require(count <= 2048 and name not in {".", ".."} and "/" not in name, "cleanup_budget_or_name")
            before = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISDIR(before.st_mode):
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
                try:
                    opened = os.fstat(child)
                    _require((opened.st_dev, opened.st_ino) == (before.st_dev, before.st_ino), "cleanup_child_changed")
                    clear(child)
                finally:
                    os.close(child)
                after = os.stat(name, dir_fd=parent, follow_symlinks=False)
                _require(stat.S_ISDIR(after.st_mode) and (after.st_dev, after.st_ino) == (before.st_dev, before.st_ino), "cleanup_child_changed")
                os.rmdir(name, dir_fd=parent)
            else:
                _require(stat.S_ISREG(before.st_mode) or stat.S_ISLNK(before.st_mode), "cleanup_special_node")
                after = os.stat(name, dir_fd=parent, follow_symlinks=False)
                _require((after.st_dev, after.st_ino) == (before.st_dev, before.st_ino), "cleanup_file_changed")
                os.unlink(name, dir_fd=parent)
    try:
        opened = os.fstat(descriptor)
        _require((opened.st_dev, opened.st_ino) == identity, "cleanup_root_changed")
        clear(descriptor)
    finally:
        os.close(descriptor)
    after = os.lstat(root)
    _require(stat.S_ISDIR(after.st_mode) and (after.st_dev, after.st_ino) == identity, "cleanup_root_changed")
    os.rmdir(root)


def run_json(directory, library_path):
    root = Path(directory).absolute()
    result = {"passed": False, "paid_calls": 0, "checks": 0, "root_cleaned": False,
        "scope": "synthetic_android_zip_file_io_not_model_task_authority_or_user_picker"}
    identity = None
    def check(value, code):
        _require(value, code)
        result["checks"] += 1
    def upload(entries, *, compression=zipfile.ZIP_STORED):
        relative = "uploads/" + uuid4().hex + ".zip"
        with (root / relative).open("xb") as source:
            with zipfile.ZipFile(source, "w", compression=compression) as archive:
                for name, data in entries:
                    archive.writestr(name, data)
        return relative
    def denied(files, source, target, expected=None, *, cancelled=lambda: False):
        try:
            files.invoke("archive_extract", {"path": source, "target_directory": target}, cancelled=cancelled)
        except DocumentFileError as error:
            if expected is not None:
                check(error.code == "mobile.documents." + expected, "unexpected_denial")
            check(error.known_no_effect, "denial_not_known_no_effect")
        else:
            raise RuntimeError("probe.local_zip.rejection_missing")
        check(not (root / target).exists() and not list(root.glob(".yichen-unpack-*")), "rejection_left_public_or_stage")
        check((root / source).is_file(), "rejection_lost_source")
    try:
        check(Path(directory).is_absolute() and root.name == "local-zip" and root.parent.parent.name == "component-validation",
            "isolated_layout_invalid")
        check(root.parent.is_dir() and not root.exists() and not root.is_symlink(), "isolated_root_not_new")
        check(not any(path.is_symlink() for path in root.parents), "isolated_ancestor_symlink")
        check(DocumentFiles.supported(), "platform_unavailable")
        root.mkdir(mode=0o700)
        info = os.lstat(root)
        identity = (info.st_dev, info.st_ino)
        files = DocumentFiles(root, library_path)
        files.invoke("create_directory", {"path": "uploads"})
        source = upload([("notes/readme.txt", b"exact Android local ZIP text"), ("opaque.bin", b"\x00\xff\x02")])
        first = files.invoke("archive_list", {"path": source, "limit": 1})
        second = files.invoke("archive_list", {"path": source, "limit": 1, "after_path": first["next_after_path"]})
        check([page["entries"][0]["path"] for page in (first, second)] == ["notes/readme.txt", "opaque.bin"], "metadata_pagination")
        check(all(page["contents_included"] is False for page in (first, second)), "metadata_included_contents")
        extracted = files.invoke("archive_extract", {"path": source, "target_directory": "unpacked"})
        check(extracted["created"] and extracted["file_count"] == 2 and extracted["contents_included"] is False, "extract_receipt")
        check(files.invoke("read_text", {"path": "unpacked/notes/readme.txt"})["text"] == "exact Android local ZIP text", "explicit_text_read")
        check((root / "unpacked/opaque.bin").read_bytes() == b"\x00\xff\x02", "actual_binary_file")
        try:
            files.invoke("archive_extract", {"path": source, "target_directory": "unpacked"})
        except DocumentFileError as error:
            check(error.code.endswith("already_exists") and error.known_no_effect, "existing_directory_not_denied")
        else:
            raise RuntimeError("probe.local_zip.existing_directory_replaced")
        check(files.invoke("read_text", {"path": "unpacked/notes/readme.txt"})["text"] == "exact Android local ZIP text", "existing_content_changed")

        # Exercise the real atomic ABI at the collision itself, not a fake race.
        with files.directory(()) as parent:
            os.mkdir(".probe-publication", mode=0o700, dir_fd=parent)
            try:
                files._publish_directory(parent, ".probe-publication", "unpacked")
            except DocumentFileError as error:
                check(error.code.endswith("already_exists"), "bionic_no_replace_failed")
            else:
                raise RuntimeError("probe.local_zip.bionic_replaced_directory")
            check((root / ".probe-publication").is_dir(), "bionic_collision_consumed_source")
            os.rmdir(".probe-publication", dir_fd=parent)

        for name in ("../outside.txt", "/absolute.txt", "nested/../../outside.txt", "C:/drive.txt"):
            denied(files, upload([(name, b"must not publish")]), "denied-path", "archive_path_invalid")
        raw = upload([("badXname.txt", b"must not publish")])
        path = root / raw
        path.write_bytes(path.read_bytes().replace(b"badXname.txt", b"bad\\name.txt"))
        denied(files, raw, "denied-backslash", "archive_path_invalid")
        denied(files, upload([("Same.txt", b"one"), ("same.txt", b"two")]), "denied-duplicate", "archive_duplicate_path")
        link = zipfile.ZipInfo("link")
        link.create_system, link.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
        denied(files, upload([(link, b"../outside.txt")]), "denied-link", "archive_entry_unsupported")
        shortcut = "uploads/" + uuid4().hex + ".zip"
        os.symlink(root / source, root / shortcut)
        denied(files, shortcut, "denied-symlink-source", "archive_invalid")
        bomb = upload([("bomb.bin", b"\0" * (1024 * 1024 + 1))], compression=zipfile.ZIP_DEFLATED)
        denied(files, bomb, "denied-ratio", "archive_budget_exceeded")
        huge = upload([])
        with (root / huge).open("r+b") as handle:
            handle.truncate(MAX_ARCHIVE_BYTES + 1)
        denied(files, huge, "denied-source-budget", "archive_budget_exceeded")
        crc = upload([("first.txt", b"first valid member"), ("last.txt", b"second member unique payload")])
        path = root / crc
        path.write_bytes(path.read_bytes().replace(b"second member unique payload", b"broken member unique payload"))
        denied(files, crc, "denied-crc", "archive_invalid")
        stream = upload([("payload.bin", b"a" * (3 * 65536))])
        def cancel_after_real_chunk():
            return any((stage / "payload.bin").is_file() and (stage / "payload.bin").stat().st_size >= 65536
                for stage in root.glob(".yichen-unpack-*"))
        denied(files, stream, "denied-cancel", "cancelled", cancelled=cancel_after_real_chunk)
        check(not list(root.glob(".yichen-unpack-*")), "staging_leak")
        result.update(passed=True, atomic_directory_no_replace=True, real_dir_fd=True,
            metadata_only_then_explicit_text=True, unsafe_and_budget_denied=True, actual_stream_cancelled=True)
    except Exception as error:
        result["error_type"] = type(error).__name__
        code = getattr(error, "code", None)
        result["error_code"] = code if isinstance(code, str) else str(error) if str(error).startswith("probe.local_zip.") else None
    finally:
        if identity is not None:
            try:
                _cleanup(root, identity)
                result["root_cleaned"] = True
            except Exception as error:
                result["passed"] = False
                result["cleanup_error_type"] = type(error).__name__
    return json.dumps(result, separators=(",", ":"))
