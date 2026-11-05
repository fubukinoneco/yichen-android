"""Test-only read witness for new real picker copies; never imports or deletes files."""
import json
from pathlib import Path
import re


def local_document_descriptions(record):
    """Read only original connector SYSTEM_HINT parts, never JSON in user text."""
    descriptions = {}
    for part in record.root_event.payload.content:
        if part.kind != "structured" or part.content_type != "system_hint":
            continue
        metadata = part.data.get("metadata")
        if not isinstance(metadata, dict) or metadata.get("source") != "native_media_preprocessing":
            continue
        code = metadata.get("code")
        if not isinstance(code, str) or not code.startswith("android.local_document.att_"):
            continue
        token = code.removeprefix("android.local_document.att_")
        if re.fullmatch(r"[0-9a-f]{32}", token) is None or token in descriptions:
            raise ValueError("storage_acceptance.original_description_invalid")
        value = json.loads(part.data["content"])
        path = value.get("path") if isinstance(value, dict) else None
        match = re.fullmatch(r"uploads/([0-9a-f]{32})\.[a-z0-9]{1,10}", path) if isinstance(path, str) else None
        required = {"attachment_id", "storage", "path", "filename", "mime_type", "media_type", "size_bytes", "sha256", "contents_included"}
        if (not isinstance(value, dict) or value.get("attachment_id") != "att_" + token
                or value.get("storage") != "documents" or value.get("contents_included") is not False
                or match is None or match[1] != token or not required <= set(value)
                or set(value) - required - {"filename_truncated", "mime_type_truncated"}):
            raise ValueError("storage_acceptance.original_description_invalid")
        descriptions[token] = value
    return descriptions


def inspect_uploaded_json(bridge, raw):
    value = json.loads(raw)
    if set(value) != {"auth_session_id", "generation", "session_id", "run_id", "items", "missing"}:
        raise ValueError("storage_acceptance.request_invalid")
    identity = bridge._require_identity().status()
    if (not identity.get("authenticated") or identity.get("auth_session_id") != value["auth_session_id"]
            or identity.get("generation") != value["generation"]):
        raise ValueError("storage_acceptance.identity_changed")
    owner = bridge._owner
    if owner is None or owner.formal_host is None:
        raise ValueError("storage_acceptance.original_owner_missing")
    owner.formal_host.identity.authorize(owner.formal_host.scope, action="mobile.storage.files")
    root = Path(owner.root).resolve() / "documents" / "uploads"
    items = value["items"]
    if not isinstance(items, list) or not 3 <= len(items) <= 8:
        raise ValueError("storage_acceptance.new_copies_required")
    names = [item["name"] for item in items]
    if len(set(names)) != len(names) or any(re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{1,10}", name) is None for name in names):
        raise ValueError("storage_acceptance.fixture_name_invalid")
    missing = value["missing"]
    if not isinstance(missing, list) or len(missing) > 1 or any(name not in names for name in missing):
        raise ValueError("storage_acceptance.delete_scope_invalid")
    run_id = value["run_id"]
    if run_id:
        record = owner.app.runtime_state.run_repository.get(run_id)
        if record is None or record.root_event.session.session_id != value["session_id"]:
            raise ValueError("storage_acceptance.original_run_missing")
        descriptions = local_document_descriptions(record)
        for item in items:
            description = descriptions.get(item["token"])
            if description is None:
                raise ValueError("storage_acceptance.original_consume_not_proven")
            if (description.get("size_bytes") != item["size_bytes"] or description.get("sha256") != item["sha256"]
                    or description.get("path") != "uploads/" + item["name"]):
                raise ValueError("storage_acceptance.original_attachment_mismatch")
    elif missing:
        raise ValueError("storage_acceptance.consume_required_before_delete")
    for item in items:
        path = root / item["name"]
        if path.is_symlink():
            raise ValueError("storage_acceptance.fixture_changed")
        if item["name"] in missing:
            if path.exists():
                raise ValueError("storage_acceptance.selected_copy_not_deleted")
        elif not path.is_file() or path.stat().st_size != item["size_bytes"] or path.stat().st_mtime_ns // 1_000_000 != item["modified_at_unix_ms"]:
            raise ValueError("storage_acceptance.unselected_copy_changed")
    return json.dumps({"verified": True, "original_consume_verified": bool(run_id),
                       "fixture_count": len(items), "missing_count": len(missing)})
