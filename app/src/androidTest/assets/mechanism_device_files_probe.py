"""Android/Bionic file-layer probes only; no real owner or model authority."""
import hashlib
import json
from pathlib import Path
from uuid import uuid4
import zipfile

from mobile_document_files import DocumentFiles
from mobile_storage_files import MobileStorageFiles


def zip_json(directory):
    root = Path(directory)
    assert root.is_absolute() and root.parent.parent.name == "maintenance-validation"
    assert not root.exists() and not any(p.is_symlink() for p in root.parents)
    root.mkdir(mode=0o700)
    (root / "uploads").mkdir(mode=0o700)
    source = "uploads/" + uuid4().hex + ".zip"
    text = "\ufeff" + ("长行\\\"内容" * 16000) + "\r\n末尾\r\n"
    original = text.encode("utf-8")
    assert len(original) > 200 * 1024
    path = root / source
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("long.txt", original)
    archive_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    documents = DocumentFiles(root, None)
    assert documents.supported()
    offset, pages, chunks, largest = 0, 0, [], 0
    while True:
        result = documents.invoke("archive_read_text_page_v1", {
            "path": source, "member": "long.txt", "byte_offset": offset, "max_chars": 1800})
        data = result["content"].encode("utf-8")
        assert result["byte_offset"] == offset and result["chunk_bytes"] == len(data) and data
        assert result["chunk_sha256"] == hashlib.sha256(data).hexdigest()
        assert result["member_sha256"] == hashlib.sha256(original).hexdigest()
        assert result["archive_sha256"] == archive_hash
        wire = json.dumps({"status": "succeeded", "output": result}, ensure_ascii=False,
            sort_keys=True, separators=(",", ":")).encode("utf-8")
        assert len(wire) <= 24 * 1024
        largest = max(largest, len(wire))
        chunks.append(data)
        pages += 1
        assert pages < 100
        if result["next_offset"] is None:
            break
        assert result["next_offset"] == offset + len(data)
        offset = result["next_offset"]
    assert b"".join(chunks) == original
    assert hashlib.sha256(path.read_bytes()).hexdigest() == archive_hash
    # Only names created above are removed; no recursive sweep.
    path.unlink()
    (root / "uploads").rmdir()
    root.rmdir()
    return json.dumps({"passed": True, "paid_calls": 0, "pages": pages,
        "original_bytes": len(original), "max_envelope_bytes": largest, "root_cleaned": True,
        "coverage": "actual_android_bionic_zip_fd_not_provider_cursor_or_runner_authority"})


def cache_json(port, lease, auth, generation, directory, operation):
    root = Path(directory)
    assert root.is_absolute() and root.parent.parent.name == "maintenance-validation"
    if operation == "prepare":
        assert root.is_dir() and (root / "code_cache").is_dir()
        for name in ("com.android.opengl.shaders_cache", "com.android.skia.shaders_cache"):
            with (root / "code_cache" / name).open("xb") as sink:
                sink.write(b"NEW_TEST_SHADER_CACHE" * 50)
        with (root / "code_cache" / "protected-unknown.bin").open("xb") as sink:
            sink.write(b"MUST_REMAIN")
        return "{}"
    class FileLayerProbe(MobileStorageFiles):
        def _authorize(self):
            # Labelled file-layer fixture, not authenticated_operation or owner proof.
            self.authorization_checks += 1
    target = object.__new__(FileLayerProbe)
    target.authorization_checks = 0
    result = target._harmless_cache(operation, {}, port,
        {"auth_session_id": auth, "generation": generation}, lease)
    assert (root / "code_cache" / "protected-unknown.bin").read_bytes() == b"MUST_REMAIN"
    assert DocumentFiles.supported()
    if operation == "cache_clear":
        assert result["deleted_count"] == 2 and result["deleted_bytes"] == len(b"NEW_TEST_SHADER_CACHE") * 100
        assert not result["partial"] and target.authorization_checks == 2
    return json.dumps(result)
