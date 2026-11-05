"""Real Android ordinary-documents I/O only, not a model/permission assertion."""
import json
import os
from pathlib import Path

from mobile_document_files import DocumentFiles, DocumentFileError


def run_json(directory, library_path):
    root = Path(directory).absolute()
    assert root.name == "ordinary-documents" and root.parent.parent.name == "component-validation"
    files = DocumentFiles(root, library_path)
    checks = 0
    def check(value):
        nonlocal checks
        assert value
        checks += 1
    def denied(operation, arguments):
        try:
            files.invoke(operation, arguments)
        except DocumentFileError:
            return
        raise AssertionError("operation_not_denied")
    check(files.invoke("list", {"path": ""})["entries"] == [])
    check(files.invoke("create_directory", {"path": "notes"})["created"])
    text = "易辰普通文档\n中文和 UTF-8：123"
    check(files.invoke("create_text", {"path": "notes/first.txt", "text": text})["created"])
    check(files.invoke("read_text", {"path": "notes/first.txt"})["text"] == text)
    denied("create_text", {"path": "notes/first.txt", "text": "not-replaced"})
    check(files.invoke("read_text", {"path": "notes/first.txt"})["text"] == text)
    denied("read_text", {"path": "../identity/formal.yid"})
    denied("read_text", {"path": "/data/user/0/com.yichen.android/files/identity/formal.yid"})
    os.symlink(root.parent, root / "outside")
    denied("list", {"path": "outside"})
    os.symlink(root / "notes/first.txt", root / "shortcut.txt")
    denied("read_text", {"path": "shortcut.txt"})
    check(all(item["name"] not in {"outside", "shortcut.txt"} for item in files.invoke("list", {"path": ""})["entries"]))
    os.mkfifo(root / "pipe")
    denied("read_text", {"path": "pipe"})
    denied("create_text", {"path": "too-big.txt", "text": "x" * 65537})
    check(not (root / "too-big.txt").exists())
    for index in range(4):
        files.invoke("create_text", {"path": f"notes/page-{index}.txt", "text": str(index)})
    page = files.invoke("list", {"path": "notes", "limit": 2, "after_name": None})
    names = [item["name"] for item in page["entries"]]
    while page["next_after_name"] is not None:
        page = files.invoke("list", {"path": "notes", "limit": 2, "after_name": page["next_after_name"]})
        names.extend(item["name"] for item in page["entries"])
    check(names == ["first.txt", "page-0.txt", "page-1.txt", "page-2.txt", "page-3.txt"])
    check(not list((root / "notes").glob(".yichen-new-*")))
    return json.dumps({"passed": True, "checks": checks, "paid_calls": 0,
        "atomic_new_file_no_replace": True, "bounded_utf8_read": True, "directory_pagination": True,
        "symlink_and_fifo_denied": True, "scope": "isolated_android_filesystem_not_harness_or_external_permissions"})


def run_delete_json(directory, library_path):
    """Fresh isolated files only; no bridge, owner, registered identity or model."""
    root = Path(directory).absolute()
    assert root.name == "ordinary-documents" and root.parent.parent.name == "component-validation"
    assert not root.is_symlink() and (not root.exists() or not any(root.iterdir()))
    files = DocumentFiles(root, library_path)
    checks = 0

    def check(value):
        nonlocal checks
        assert value
        checks += 1

    files.invoke("create_text", {"path": "delete-only.txt", "text": "owned isolated delete fixture"})
    frozen = files.prepare_delete("delete-only.txt")
    check((root / frozen.path).is_file() and len(frozen.sha256) == 64)
    deleted = files.delete_file(frozen)
    check(deleted["deleted"] and deleted["exists"] is False and deleted["sha256"] == frozen.sha256)
    check(not (root / frozen.path).exists() and not list(root.glob(".yichen-delete-*")))
    files.invoke("create_text", {"path": "changed-only.txt", "text": "initial isolated fixture"})
    changed = files.prepare_delete("changed-only.txt")
    (root / changed.path).write_text("changed isolated fixture", encoding="utf-8")
    try:
        files.delete_file(changed)
    except DocumentFileError as error:
        check(error.code == "mobile.documents.delete_source_changed" and error.known_no_effect)
    else:
        raise AssertionError("changed_delete_candidate_not_refused")
    check((root / changed.path).read_text(encoding="utf-8") == "changed isolated fixture")
    files.invoke("create_directory", {"path": "directory-only"})
    os.symlink(root / changed.path, root / "link-only.txt")
    for path in ("directory-only", "link-only.txt", "missing-delete-only.txt", "../identity/formal.yid"):
        try:
            files.prepare_delete(path)
        except DocumentFileError as error:
            check(error.known_no_effect)
        else:
            raise AssertionError("invalid_delete_candidate_not_refused")
    return json.dumps({"passed": True, "checks": checks, "paid_calls": 0,
        "single_file_delete_readback": True, "changed_delete_candidate_preserved": True,
        "delete_directory_link_missing_escape_denied": True, "registered_identity_opened": False,
        "user_content_read": False, "scope": "fresh_isolated_android_delete_filesystem_only"})
