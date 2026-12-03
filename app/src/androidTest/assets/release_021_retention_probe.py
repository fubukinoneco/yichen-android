"""Read-only, redacted comparison of the same labelled code83/code84 install."""
from contextlib import closing
from hashlib import file_digest, sha256
import json
from pathlib import Path
import stat


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def _digest(value):
    return sha256(_encode(value)).hexdigest()


def _regular(root, relative, *, optional=False):
    path = root / relative
    if not path.exists() and not path.is_symlink() and optional:
        return None
    status = path.lstat()
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1 or path.resolve() != path:
        raise AssertionError("attachment_regression.retention_path_untrusted")
    return path


def _typed(value):
    if type(value) is bytes:
        return {"blob_bytes": len(value), "blob_sha256": sha256(value).hexdigest()}
    return value


def _database(root, relative, tables, *, optional=False):
    import sqlite3  # MainActivity must initialize SQLite spill handling first.

    path = _regular(root, relative, optional=optional)
    if path is None:
        return None
    result = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        for entry in tables:
            name, fields = (entry, "*") if isinstance(entry, str) else entry
            cursor = db.execute(f'SELECT {fields} FROM "{name}" LIMIT 4097')
            rows = []
            size = 0
            for row in cursor:
                encoded = _encode([_typed(value) for value in row])
                size += len(encoded)
                if len(rows) >= 4096 or size > 32 * 1024 * 1024:
                    raise AssertionError("attachment_regression.retention_budget_exceeded")
                rows.append(sha256(encoded).hexdigest())
            result[name] = {"count": len(rows), "sha256": _digest([
                [column[0] for column in cursor.description], sorted(rows)])}
    return result


def _files(root, relatives):
    result = {}
    for relative in relatives:
        path = _regular(root, relative, optional=True)
        if path is not None and path.stat().st_size > 4 * 1024 * 1024:
            raise AssertionError("attachment_regression.retention_budget_exceeded")
        result[relative] = sha256(path.read_bytes()).hexdigest() if path is not None else None
    return result


def _tree(root, relative):
    directory = root / relative
    if not directory.exists() and not directory.is_symlink():
        return None
    if not directory.is_dir() or directory.resolve() != directory:
        raise AssertionError("attachment_regression.retention_path_untrusted")
    files = {}
    size = 0
    for child in directory.rglob("*"):
        if child.is_dir() and not child.is_symlink():
            continue
        path = _regular(directory, child.relative_to(directory))
        size += path.stat().st_size
        if len(files) >= 1024 or size > 128 * 1024 * 1024:
            raise AssertionError("attachment_regression.retention_budget_exceeded")
        with path.open("rb") as stream:
            files[child.relative_to(directory).as_posix()] = file_digest(stream, "sha256").hexdigest()
    return {"count": len(files), "sha256": _digest(files)}


def capture(app_files, identity_root, no_backup, vault, synthetic_key):
    import sqlite3

    app, identity, private = (Path(value).resolve(strict=True) for value in (app_files, identity_root, no_backup))
    if app == identity or not identity.is_relative_to(app) or private.parent != app.parent:
        raise AssertionError("attachment_regression.retention_scope_mismatch")
    domain = identity / "mobile_runtime"
    state = domain / "runtime_state/beichen_hub"
    ui = ("ui_meta", ("ui_conversations", "session_id,sequence,label,hidden,draft,message_offset,created_at"),
        "ui_messages", "ui_deliveries")
    channels = ("mobile_channel_state", "mobile_channels", "mobile_channel_bindings", "mobile_channel_protected_credentials")
    result = {
        "global_conversations": _database(app, "ui/conversations.sqlite3", ui),
        "identity_conversations": _database(identity, "ui/conversations.sqlite3", ui),
        "beichen_channels": _database(domain, "shared-channels/catalog.sqlite3", channels),
        "workbench_channels": _database(domain, "workbench-channels/catalog.sqlite3", channels, optional=True),
        "formal": _database(domain, "xingshi_formal.sqlite3", (
            "mobile_installation_root", "mobile_person_registry", "mobile_governance_state", "mobile_permission_groups",
            "formal_memory_records", "formal_memory_revisions", "formal_memory_source_receipts", "event_records",
            "cognition_records", "temporary_knowledge_records", "relationship_records", "relationship_account_bindings",
            "social_organizations", "social_organization_memberships", "weekly_journals", "monthly_journals", "yearly_journals")),
        "planning": _database(domain, "planning.sqlite3", (
            "planning_meta", "items", "recurrence_series", "recurrence_segments", "occurrences", "finance_records",
            "finance_categories", "finance_budgets", "finance_settings", "finance_budget_defaults")),
        "notes": _database(state, "xingshi_graph/notebook.sqlite3", (
            "active_note_fields", "active_note_field_revisions", "thread_ledger_containers", "thread_ledger_tasks")),
        "private_sequence": _database(state, "sequence_authoring.sqlite3", (
            "sequence_authoring_operations", "sequence_authoring_publications", "sequence_activation_heads")),
        "private_sequence_material": _tree(state, "sequence_protocol_packages"),
        "preferences": _files(identity, ("native_preferences/chat_appearance/head.json",
            "native_preferences/chat_background/head.json", "native_preferences/desktop_pet_display.json",
            "native_preferences/desktop_pets/catalog.json")),
        "settings": _files(domain, (".user-data-retention.json", "runtime_state/beichen_hub/beichen_persona.json",
            "runtime_state/beichen_hub/hub_settings.json")),
        "identity_vault": _tree(private, "identity-protected-secrets-v1"),
        "channel_vault": _tree(private, "channels-protected-secrets-v1"),
    }
    if not all((result["global_conversations"]["ui_messages"]["count"], result["identity_conversations"]["ui_messages"]["count"],
            result["beichen_channels"]["mobile_channels"]["count"], result["formal"]["formal_memory_records"]["count"],
            result["planning"]["items"]["count"], result["notes"]["active_note_fields"]["count"],
            result["private_sequence"]["sequence_authoring_publications"]["count"],
            (result["private_sequence_material"] or {}).get("count"), (result["identity_vault"] or {}).get("count"),
            (result["channel_vault"] or {}).get("count"))):
        raise AssertionError("attachment_regression.retention_nonempty_fixture_required")
    catalog = _regular(domain, "shared-channels/catalog.sqlite3")
    with closing(sqlite3.connect(catalog.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        ref = db.execute("SELECT vault_ref FROM mobile_channel_protected_credentials WHERE channel_id=?",
            ("LABELLED-retained-channel",)).fetchone()
    if not ref:
        raise AssertionError("attachment_regression.retention_labelled_credential_missing")
    secret = vault.loadSecret(ref[0])
    try:
        if bytes(int(value) & 255 for value in secret) != synthetic_key.encode():
            raise AssertionError("attachment_regression.retention_labelled_credential_changed")
    finally:
        vault.forgetSecret(secret)
    return _encode(result).decode()
