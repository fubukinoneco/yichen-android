"""APK-only original Rust .yid interoperability; synthetic memory store, no model."""
import hashlib
import json
import os
import re
import runpy
import time
from pathlib import Path


SYNTHETIC_PASSWORD = "synthetic-\u6d4b\u8bd5-\u5bc6\u7801-\u03c0-20261009"
PC_ACCOUNT = "pc-registration-fixture"
ANDROID_ACCOUNT = "android-registration-fixture"
PC_DISPLAY = "\u5408\u6210\u8eab\u4efd PC"
ANDROID_DISPLAY = "\u5408\u6210\u8eab\u4efd Android"
MAX_PACKAGE_BYTES = 1_048_576
SCOPE = "android_apk_original_rust_yid_synthetic_memory_store"
UUID_PATTERN = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"


def _plain_path(path):
    assert path.is_absolute() and path.resolve() == path, "identity_standard.path_alias"
    for parent in (path, *path.parents):
        assert not parent.is_symlink(), "identity_standard.path_symlink"


def _prepare_inputs(directory, input_directory, input_sha256):
    root, source = Path(directory), Path(input_directory)
    _plain_path(root)
    _plain_path(source)
    component = root.parent.parent
    assert root.name == "identity-standard" and component.name == "component-validation"
    assert re.fullmatch(UUID_PATTERN, root.parent.name) and root.parent.is_dir()
    assert not root.exists(), "identity_standard.root_exists"
    assert source.parent == component and re.fullmatch(
        "identity-standard-input-" + UUID_PATTERN, source.name)
    assert source.is_dir() and {item.name for item in source.iterdir()} == {
        "pc-registered.yid", "pc-registered-public.json"}
    assert re.fullmatch(r"[a-f0-9]{64}", input_sha256)
    package_path, metadata_path = source / "pc-registered.yid", source / "pc-registered-public.json"
    for path, maximum in ((package_path, MAX_PACKAGE_BYTES), (metadata_path, 4096)):
        _plain_path(path)
        assert path.is_file() and 0 < path.stat().st_size <= maximum
    package = package_path.read_bytes()
    assert 0 < len(package) <= MAX_PACKAGE_BYTES
    assert hashlib.sha256(package).hexdigest() == input_sha256, "identity_standard.input_changed"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert isinstance(metadata, dict) and set(metadata) == {
        "root_public_key", "person_id", "account_name", "display_name",
        "identity_version", "created_at_unix_ms"}
    assert metadata["account_name"] == PC_ACCOUNT and metadata["display_name"] == PC_DISPLAY
    assert isinstance(metadata["person_id"], str) and re.fullmatch(r"[a-f0-9]{64}", metadata["person_id"])
    assert isinstance(metadata["root_public_key"], str) and re.fullmatch(
        r"[a-f0-9]{64}", metadata["root_public_key"])
    assert type(metadata["identity_version"]) is int and metadata["identity_version"] == 2
    assert type(metadata["created_at_unix_ms"]) is int and metadata["created_at_unix_ms"] == 1_791_216_000_000
    root.mkdir()
    return root, package, metadata


def _public_identity(snapshot):
    assert snapshot["authenticated"] is True and snapshot["backup_confirmation_required"] is False
    return {"person_id": snapshot["formal_person_id"], "account_name": snapshot["account_name"],
        "display_name": snapshot["display_name"]}


def _export_package(snapshot, identity_root, destination):
    source = Path(snapshot["package_path"])
    _plain_path(source)
    assert source.name == "formal.yid" and source.is_relative_to(identity_root.resolve())
    assert source.is_file() and 0 < source.stat().st_size <= MAX_PACKAGE_BYTES
    package = source.read_bytes()
    assert 0 < len(package) <= MAX_PACKAGE_BYTES and SYNTHETIC_PASSWORD.encode("utf-8") not in package
    with destination.open("xb") as output:
        assert output.write(package) == len(package)
        output.flush()
        os.fsync(output.fileno())
    assert destination.read_bytes() == package
    return {"sha256": hashlib.sha256(package).hexdigest(), "bytes": len(package)}


def _unlock_roundtrip(identity, snapshot):
    from mobile_identity import MobileIdentityError

    assert identity.lock()["authenticated"] is False
    try:
        identity.unlock(snapshot["account_name"], "incorrect synthetic registration password")
    except MobileIdentityError as error:
        assert error.code == "identity.package.PackageAuthenticationFailed"
    else:
        raise AssertionError("identity_standard.wrong_password_accepted")
    assert identity.status()["authenticated"] is False
    ready = identity.unlock(snapshot["account_name"], SYNTHETIC_PASSWORD)
    assert _public_identity(ready) == _public_identity(snapshot)
    assert all(ready[key] == snapshot[key] for key in (
        "device_id", "native_principal_id", "workspace_database_key", "package_path"))
    return ready


def run_json(directory, library_path, input_directory, input_sha256):
    from mobile_identity import MobileIdentityHost
    import android_bridge

    result = {"schema_version": 1, "passed": False, "paid_calls": 0, "scope": SCOPE,
        "secret_store": "test-only-memory", "keystore_verified": False,
        "saf_ui_verified": False, "synthetic_identity_created": False}
    identities, stores = [], []
    registered = before = None
    success = False
    stage = "paths"
    deadline = time.monotonic() + 270

    def advance(next_stage):
        nonlocal stage
        stage = next_stage
        assert time.monotonic() < deadline, "identity_standard.deadline"

    try:
        root, package, metadata = _prepare_inputs(directory, input_directory, input_sha256)
        registered = android_bridge._identity
        assert registered is not None and registered.library_path == library_path
        assert Path(library_path).name == "libyichen_identity_bridge.so" and Path(library_path).is_file()
        before = registered.status()
        assert isinstance(before["local_identities"], list) and before["local_identities"], "identity_standard.registered_identity_missing"
        result["library_basename"] = Path(library_path).name
        result["input"] = {"sha256": input_sha256, "bytes": len(package)}
        memory_store = runpy.run_path(str(Path(__file__).with_name("document_harness_probe.py")))["MemorySecretStore"]

        advance("pc_import")
        imported_root = root / "pc-import" / "identity"
        imported_store = memory_store()
        stores.append(imported_store)
        imported = MobileIdentityHost(imported_root, imported_store, library_path, allow_test_store=True)
        identities.append(imported)
        ready = imported.import_identity(package, PC_ACCOUNT, SYNTHETIC_PASSWORD, "Synthetic Android import")
        assert _public_identity(ready) == {key: metadata[key] for key in (
            "person_id", "account_name", "display_name")}
        advance("pc_unlock")
        ready = _unlock_roundtrip(imported, ready)
        advance("pc_export")
        result["imported"] = {**_public_identity(ready), "unlock_verified": True,
            "wrong_password_rejected": True,
            "export": _export_package(ready, imported_root, root / "android-imported.yid")}
        assert result["imported"]["export"] == result["input"]

        advance("android_create")
        created_root = root / "android-create" / "identity"
        created_store = memory_store()
        created_store.hardware_fingerprint = "5" * 64
        stores.append(created_store)
        created = MobileIdentityHost(created_root, created_store, library_path, allow_test_store=True)
        identities.append(created)
        pending = created.create(ANDROID_ACCOUNT, ANDROID_DISPLAY, SYNTHETIC_PASSWORD, "Synthetic Android registration")
        assert pending["backup_confirmation_required"] is True and pending["authenticated"] is False
        advance("android_export")
        exported = _export_package(pending, created_root, root / "android-registered.yid")
        ready = created.confirm_backup(pending["formal_person_id"])
        advance("android_unlock")
        ready = _unlock_roundtrip(created, ready)
        assert ready["formal_person_id"] != metadata["person_id"]
        assert ready["account_name"] == ANDROID_ACCOUNT and ready["display_name"] == ANDROID_DISPLAY
        assert Path(ready["package_path"]).read_bytes() == (root / "android-registered.yid").read_bytes()
        result["created"] = {**_public_identity(ready), "unlock_verified": True,
            "wrong_password_rejected": True, "backup_confirmed": True,
            "distinct_from_pc": True, "export": exported}
        result["synthetic_identity_created"] = True
        advance("complete")
        success = True
    except Exception as error:
        code = getattr(error, "code", None)
        result.update({"stage": stage, "error_type": type(error).__name__, "error_code": code
            if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code) else None})
        trace, sites = error.__traceback__, []
        while trace is not None:
            sites.append({"source_basename": Path(trace.tb_frame.f_code.co_filename).name, "line": trace.tb_lineno})
            trace = trace.tb_next
        result["call_sites"] = sites[-6:]
    finally:
        closed, cleared = True, True
        for identity in reversed(identities):
            try:
                identity.close()
                closed &= identity._handle == 0
            except Exception:
                closed = False
        for store in stores:
            try:
                store.clear()
                cleared &= not store.values
            except Exception:
                cleared = False
        unchanged = False
        try:
            unchanged = (registered is not None and before is not None
                and android_bridge._identity is registered and registered.status() == before)
        except Exception:
            pass
        result.update({"handles_closed": closed, "memory_secrets_cleared": cleared,
            "original_registered_unchanged": unchanged, "cleanup_confirmed": closed and cleared})
        result["passed"] = success and closed and cleared and unchanged
    return json.dumps(result, ensure_ascii=True, separators=(",", ":"))
