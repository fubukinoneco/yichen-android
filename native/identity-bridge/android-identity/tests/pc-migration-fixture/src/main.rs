//! Synthetic, host-only independent PC fixture producer/verifier.
//! Neither the desktop application nor Android business schemas are exercised.

use std::error::Error;
use std::fs::{self, File, OpenOptions};
use std::io::{Cursor, Read, Write};
use std::path::{Component, Path, PathBuf};

use sha2::{Digest, Sha256};
use yichen_identity::{
    FormalIdentityPackageService, IdentityPackageErrorKind, KdfParameters,
    MIGRATION_PLAINTEXT_FRAME_BYTES, MigrationResourceBudget, SecretInput, UnlockedFormalIdentity,
};
use zeroize::Zeroizing;

#[path = "../../../../../../../yichen/apps/yichen-desktop/src-tauri/src/xingshi_migration_package.rs"]
mod authoritative_package;

use authoritative_package::{MaterialDescriptor, PackageBudget, PreparedMaterial};

type Result<T> = std::result::Result<T, Box<dyn Error>>;
const ACCOUNT: &str = "migration-fixture";
const PASSWORD: &str = "synthetic migration fixture password";
const REGISTRATION_PASSWORD: &str = "synthetic-\u{6d4b}\u{8bd5}-\u{5bc6}\u{7801}-\u{03c0}-20261009";
const MATERIAL_NAME: &str = "Android container interoperability fixture";
const PAYLOAD: &[u8] =
    br#"{"fixture":"labelled synthetic standard material","unknown_field":{"preserve":true}}"#;
const GUIDE: &[u8] = b"# Rebuild\nPreserve the complete synthetic material and unknown fields.\n";
const SIZES: [usize; 5] = [0, 1, 1_048_576, 1_048_577, 2_097_152];

fn main() -> Result<()> {
    let mut arguments = std::env::args_os().skip(1);
    let operation = arguments.next().ok_or("fixture operation required")?;
    let requested = PathBuf::from(
        arguments
            .next()
            .ok_or("Android fixture directory required")?,
    );
    if arguments.next().is_some() {
        return Err("unexpected fixture argument".into());
    }
    let root = fixture_path(&requested)?;
    match operation.to_str() {
        Some("generate") => {
            fs::create_dir(&root)?;
            create_registered_identity(&root)?;
            let identity = create_identity(&root)?;
            for size in SIZES {
                export_vector(&identity, &root, "pc", size)?;
            }
            export_standard(&identity, &root)?;
            println!("synthetic PC core and standard container fixtures generated");
        }
        Some("verify-core") => {
            let identity = unlock_identity(&root)?;
            for size in SIZES {
                verify_vector(&identity, &root, size)?;
            }
            println!("actual PC core verified all Android boundary vectors and physical EOF");
        }
        Some("verify-standard") => {
            verify_standard(&unlock_identity(&root)?, &root)?;
            println!(
                "actual PC core and standard container verified exact Android synthetic material"
            );
        }
        Some("verify-identity") => {
            verify_registered_identity(&root)?;
            println!(
                "actual PC core verified newly registered Android identity and wrong-password refusal"
            );
        }
        Some("verify-device-identity") => {
            verify_device_identity(&root)?;
            println!("actual PC core verified APK native standard identity exports");
        }
        _ => return Err("unknown fixture operation".into()),
    }
    Ok(())
}

fn fixture_path(requested: &Path) -> Result<PathBuf> {
    let source_root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(5)
        .ok_or("Android root unavailable")?;
    let android = source_root.canonicalize()?;
    let cache = android.join(".cache").canonicalize()?;
    if !cache.starts_with(&android) {
        return Err("fixture cache outside Android".into());
    }
    let base = source_root.join(".cache/identity-migration-fixtures");
    if !requested.is_absolute()
        || requested
            .components()
            .any(|part| matches!(part, Component::ParentDir | Component::CurDir))
        || !requested
            .file_name()
            .and_then(|name| name.to_str())
            .is_some_and(|name| {
                !name.is_empty()
                    && name.len() <= 64
                    && name
                        .bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() || byte == b'-')
            })
    {
        return Err("fixture directory must be a new direct child of Android cache".into());
    }
    fs::create_dir_all(&base)?;
    let base = base.canonicalize()?;
    if !base.starts_with(&android)
        || requested
            .parent()
            .ok_or("fixture parent unavailable")?
            .canonicalize()?
            != base
        || (requested.exists() && !requested.canonicalize()?.starts_with(&base))
    {
        return Err("fixture directory outside Android".into());
    }
    Ok(base.join(requested.file_name().ok_or("fixture name unavailable")?))
}

fn create_identity(root: &Path) -> Result<UnlockedFormalIdentity> {
    let service = FormalIdentityPackageService::with_kdf_parameters(KdfParameters {
        memory_kib: 19_456,
        iterations: 1,
        parallelism: 1,
    })?;
    let password = SecretInput::from_utf8(PASSWORD.to_owned())?;
    let mut created = service.create_at_path(
        &root.join("root.yid"),
        ACCOUNT,
        "Synthetic PC Migration",
        &password,
        1_791_216_000_000,
    )?;
    created.confirm_backup();
    Ok(created.into_unlocked()?)
}

fn unlock_identity(root: &Path) -> Result<UnlockedFormalIdentity> {
    let password = SecretInput::from_utf8(PASSWORD.to_owned())?;
    Ok(FormalIdentityPackageService::new().unlock_path(
        &root.join("root.yid"),
        ACCOUNT,
        &password,
    )?)
}

fn public_identity(identity: &UnlockedFormalIdentity) -> serde_json::Value {
    let value = identity.identity();
    serde_json::json!({
        "root_public_key": hex::encode(value.identity_public_key().as_bytes()),
        "person_id": value.person_id().as_str(), "account_name": value.account_name(),
        "display_name": value.display_name(), "identity_version": value.identity_version(),
        "created_at_unix_ms": value.created_at_unix_ms(),
    })
}

fn create_registered_identity(root: &Path) -> Result<()> {
    let service = FormalIdentityPackageService::new();
    let password = SecretInput::from_utf8(REGISTRATION_PASSWORD.to_owned())?;
    let path = root.join("pc-registered.yid");
    let mut created = service.create_at_path(
        &path,
        "pc-registration-fixture",
        "\u{5408}\u{6210}\u{8eab}\u{4efd} PC",
        &password,
        1_791_216_000_000,
    )?;
    created.confirm_backup();
    let identity = created.into_unlocked()?;
    if service.inspect_path(&path)?.kdf_parameters() != KdfParameters::v1_default() {
        return Err("PC registration changed original default KDF".into());
    }
    let mut metadata = new_file(&root.join("pc-registered-public.json"))?;
    metadata.write_all(&serde_json::to_vec(&public_identity(&identity))?)?;
    metadata.sync_all()?;
    Ok(())
}

fn verify_registered_identity(root: &Path) -> Result<()> {
    let service = FormalIdentityPackageService::new();
    let path = root.join("android-registered.yid");
    if service.inspect_path(&path)?.kdf_parameters() != KdfParameters::v1_default() {
        return Err("Android registration changed original default KDF".into());
    }
    let password = SecretInput::from_utf8(REGISTRATION_PASSWORD.to_owned())?;
    let identity = service.unlock_path(&path, "android-registration-fixture", &password)?;
    let expected: serde_json::Value =
        serde_json::from_slice(&fs::read(root.join("android-registered-public.json"))?)?;
    if public_identity(&identity) != expected {
        return Err("PC unlock disagrees with original Android public identity".into());
    }
    let wrong = SecretInput::from_utf8("incorrect synthetic registration password".to_owned())?;
    if service
        .unlock_path(&path, "android-registration-fixture", &wrong)
        .err()
        .ok_or("PC accepted incorrect registration password")?
        .kind()
        != IdentityPackageErrorKind::PackageAuthenticationFailed
    {
        return Err("PC wrong-password failure changed original contract".into());
    }
    Ok(())
}

fn device_fixture_bytes(root: &Path, name: &str, maximum: u64) -> Result<Vec<u8>> {
    let path = root.join(name);
    let metadata = fs::symlink_metadata(&path)?;
    if !metadata.file_type().is_file() || metadata.len() == 0 || metadata.len() > maximum {
        return Err("device fixture is not a bounded regular file".into());
    }
    let mut bytes = Vec::new();
    File::open(&path)?.take(maximum + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 != metadata.len() {
        return Err("device fixture changed while being read".into());
    }
    Ok(bytes)
}

fn verify_device_identity(root: &Path) -> Result<()> {
    let source = device_fixture_bytes(root, "pc-registered.yid", 1_048_576)?;
    let imported = device_fixture_bytes(root, "android-imported.yid", 1_048_576)?;
    let created = device_fixture_bytes(root, "android-registered.yid", 1_048_576)?;
    let source_public: serde_json::Value = serde_json::from_slice(&device_fixture_bytes(
        root, "pc-registered-public.json", 4096,
    )?)?;
    let proof: serde_json::Value = serde_json::from_slice(&device_fixture_bytes(
        root, "device-identity-proof.json", 24_576,
    )?)?;
    if proof["scope"].as_str() != Some("android_apk_original_rust_yid_synthetic_memory_store")
        || proof["secret_store"].as_str() != Some("test-only-memory")
        || proof["library_basename"].as_str() != Some("libyichen_identity_bridge.so")
        || proof["paid_calls"].as_u64() != Some(0)
        || proof["keystore_verified"].as_bool() != Some(false)
        || proof["saf_ui_verified"].as_bool() != Some(false)
    {
        return Err("APK native identity proof has the wrong scope".into());
    }
    for field in [
        "passed", "original_registered_unchanged", "handles_closed", "memory_secrets_cleared",
        "cleanup_confirmed", "synthetic_identity_created", "apk_process",
        "native_library_from_registered_adapter",
    ] {
        if proof[field].as_bool() != Some(true) {
            return Err("APK native identity proof is incomplete".into());
        }
    }
    for (section, bytes) in [("input", &source), ("imported", &imported), ("created", &created)] {
        let export = if section == "input" { &proof[section] } else { &proof[section]["export"] };
        if export["sha256"].as_str() != Some(hex::encode(Sha256::digest(bytes)).as_str())
            || export["bytes"].as_u64() != Some(bytes.len() as u64)
        {
            return Err("APK identity export bytes disagree with the device receipt".into());
        }
        if section != "input"
            && (proof[section]["unlock_verified"].as_bool() != Some(true)
                || proof[section]["wrong_password_rejected"].as_bool() != Some(true))
        {
            return Err("APK identity unlock proof is incomplete".into());
        }
    }
    if imported != source || proof["created"]["distinct_from_pc"].as_bool() != Some(true)
        || proof["created"]["backup_confirmed"].as_bool() != Some(true)
    {
        return Err("APK identity import or fresh registration is not independent".into());
    }

    let service = FormalIdentityPackageService::new();
    let password = SecretInput::from_utf8(REGISTRATION_PASSWORD.to_owned())?;
    let wrong = SecretInput::from_utf8("incorrect synthetic registration password".to_owned())?;
    let mut identities = Vec::new();
    for (section, filename, account) in [
        ("imported", "android-imported.yid", "pc-registration-fixture"),
        ("created", "android-registered.yid", "android-registration-fixture"),
    ] {
        let path = root.join(filename);
        if service.inspect_path(&path)?.kdf_parameters() != KdfParameters::v1_default() {
            return Err("APK identity changed the original default KDF".into());
        }
        let identity = service.unlock_path(&path, account, &password)?;
        let public = public_identity(&identity);
        for field in ["person_id", "account_name", "display_name"] {
            if !public[field].is_string() || public[field] != proof[section][field] {
                return Err("PC original unlock disagrees with the APK public identity".into());
            }
        }
        if section == "imported" && public != source_public {
            return Err("APK imported identity differs from the original PC fixture".into());
        }
        if service.unlock_path(&path, account, &wrong).err()
            .ok_or("PC accepted an incorrect synthetic password")?.kind()
            != IdentityPackageErrorKind::PackageAuthenticationFailed
        {
            return Err("PC wrong-password refusal changed the original contract".into());
        }
        identities.push(identity);
    }
    if identities[0].identity().identity_public_key().as_bytes() == identities[1].identity().identity_public_key().as_bytes()
        || identities[0].identity().person_id().as_str() == identities[1].identity().person_id().as_str()
    {
        return Err("APK fresh registration reused the PC root identity".into());
    }
    let receipt = serde_json::json!({
        "schema_version": 1, "passed": true, "original_pc_inspect_and_unlock": true,
        "default_kdf_preserved": true, "both_wrong_passwords_rejected": true,
        "pc_import_export_exact": true, "android_registration_independent": true,
        "device_bytes_verified": true, "keystore_verified": false, "saf_ui_verified": false,
    });
    let mut output = new_file(&root.join("pc-device-identity-proof.json"))?;
    output.write_all(&serde_json::to_vec(&receipt)?)?;
    output.sync_all()?;
    Ok(())
}

fn crypto_budget(bytes: u64) -> Result<MigrationResourceBudget> {
    let frames = bytes
        .div_ceil(u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES))
        .max(1);
    Ok(MigrationResourceBudget::new(
        bytes,
        bytes + frames * 16,
        u32::try_from(frames)?,
    )?)
}

fn new_file(path: &Path) -> Result<File> {
    Ok(OpenOptions::new().write(true).create_new(true).open(path)?)
}

fn export_vector(
    identity: &UnlockedFormalIdentity,
    root: &Path,
    prefix: &str,
    size: usize,
) -> Result<()> {
    let data = Zeroizing::new(vec![0x71; size]);
    let mut stream = identity.begin_migration_export(size as u64, crypto_budget(size as u64)?)?;
    let mut header = new_file(&root.join(format!("{prefix}-core-{size}.header.json")))?;
    header.write_all(stream.header_bytes())?;
    header.sync_all()?;
    // This file is a raw primitive test vector, not an alternative package format.
    let mut frames = new_file(&root.join(format!("{prefix}-core-{size}.frames")))?;
    let mut remaining = data.as_slice();
    while remaining.len() > MIGRATION_PLAINTEXT_FRAME_BYTES as usize {
        let (next, rest) = remaining.split_at(MIGRATION_PLAINTEXT_FRAME_BYTES as usize);
        frames.write_all(&stream.encrypt_next(next)?)?;
        remaining = rest;
    }
    frames.write_all(&stream.encrypt_last(remaining)?)?;
    frames.sync_all()?;
    Ok(())
}

fn verify_vector(identity: &UnlockedFormalIdentity, root: &Path, size: usize) -> Result<()> {
    let header = fs::read(root.join(format!("android-core-{size}.header.json")))?;
    let mut stream = identity.open_migration_import(&header, crypto_budget(size as u64)?)?;
    let mut source = File::open(root.join(format!("android-core-{size}.frames")))?;
    let mut remaining = size as u64;
    for frame in 0..stream.frame_count() {
        let bytes = remaining.min(u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES)) as usize;
        let mut ciphertext = vec![0_u8; bytes + 16];
        source.read_exact(&mut ciphertext)?;
        remaining -= bytes as u64;
        if frame + 1 == stream.frame_count() {
            let (plaintext, marker) = stream.decrypt_last(&ciphertext)?;
            if plaintext.as_bytes().len() != bytes
                || plaintext.as_bytes().iter().any(|byte| *byte != 0x71)
            {
                return Err("Android final primitive plaintext mismatch".into());
            }
            let completion = marker.verify_physical_eof(&mut source)?;
            if completion.plaintext_bytes() != size as u64 || remaining != 0 {
                return Err("Android primitive totals mismatch".into());
            }
        } else {
            let plaintext = stream.decrypt_next(&ciphertext)?;
            if plaintext.as_bytes().len() != bytes
                || plaintext.as_bytes().iter().any(|byte| *byte != 0x71)
            {
                return Err("Android next primitive plaintext mismatch".into());
            }
        }
    }
    Ok(())
}

fn package_budget() -> PackageBudget {
    PackageBudget {
        archive_bytes: 4_194_304,
        material_bytes: 1_048_576,
        materials: 4,
        inventory_bytes: 65_536,
        guide_bytes: 65_536,
    }
}

fn export_standard(identity: &UnlockedFormalIdentity, root: &Path) -> Result<()> {
    let descriptor = MaterialDescriptor {
        material_id: hex::encode(Sha256::digest(MATERIAL_NAME.as_bytes())),
        logical_name: MATERIAL_NAME.to_owned(),
        media_type: "application/octet-stream".to_owned(),
        owner: "xingshi.android.sqlite".to_owned(),
        revision: "fixture-1".to_owned(),
        captured_at_unix_ms: 1_791_216_000_000,
        bytes: PAYLOAD.len() as u64,
        sha256: hex::encode(Sha256::digest(PAYLOAD)),
    };
    let mut materials = [PreparedMaterial {
        descriptor,
        reader: Cursor::new(PAYLOAD),
    }];
    let mut archive = authoritative_package::write_archive(
        Cursor::new(Vec::new()),
        &mut materials,
        GUIDE,
        package_budget(),
        &mut || Ok(()),
    )?;
    let stream = identity.begin_migration_export(
        archive.get_ref().len() as u64,
        crypto_budget(archive.get_ref().len() as u64)?,
    )?;
    let mut output = new_file(&root.join("pc-standard.yxm"))?;
    authoritative_package::encrypt_archive(
        &mut archive,
        &mut output,
        stream,
        package_budget(),
        &mut || Ok(()),
    )?;
    output.sync_all()?;
    Ok(())
}

fn verify_standard(identity: &UnlockedFormalIdentity, root: &Path) -> Result<()> {
    let mut source = File::open(root.join("android-standard.yxm"))?;
    let header = authoritative_package::read_container_header(&mut source)?;
    let stream =
        identity.open_migration_import(&header, crypto_budget(package_budget().archive_bytes)?)?;
    let quarantine = authoritative_package::decrypt_archive(
        &mut source,
        Cursor::new(Vec::new()),
        stream,
        package_budget(),
        &mut || Ok(()),
    )?;
    let verified = quarantine.verify(
        package_budget(),
        &mut |_| Ok(Cursor::new(Vec::new())),
        &mut || Ok(()),
    )?;
    let expected_id = hex::encode(Sha256::digest(MATERIAL_NAME.as_bytes()));
    let entry = format!("materials/{expected_id}.bin");
    if verified.inventory.materials.len() != 1 || verified.entries.len() != 3 {
        return Err("Android standard inventory shape mismatch".into());
    }
    let descriptor = &verified.inventory.materials[0];
    if descriptor.material_id != expected_id
        || descriptor.logical_name != MATERIAL_NAME
        || descriptor.media_type != "application/octet-stream"
        || descriptor.owner != "xingshi.android.sqlite"
        || descriptor.revision != "fixture-1"
        || descriptor.captured_at_unix_ms != 1_791_216_000_000
        || verified
            .entries
            .get(&entry)
            .ok_or("Android material missing")?
            .get_ref()
            != PAYLOAD
        || verified
            .entries
            .get("guide.md")
            .ok_or("Android guide missing")?
            .get_ref()
            != GUIDE
    {
        return Err("Android standard synthetic material mismatch".into());
    }
    Ok(())
}
