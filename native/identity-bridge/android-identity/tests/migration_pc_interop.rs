//! Actual PC core vectors are mandatory; no Android self-roundtrip substitutes
//! for this gate. Run the separate read-only PC fixture producer first.

use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

use yichen_identity::{
    FormalIdentityPackageService, IdentityPackageErrorKind, KdfParameters,
    MIGRATION_PLAINTEXT_FRAME_BYTES, MigrationCryptoErrorKind, MigrationResourceBudget,
    SecretInput, UnlockedFormalIdentity,
};
use zeroize::Zeroizing;

const ACCOUNT: &str = "migration-fixture";
const PASSWORD: &str = "synthetic migration fixture password";
const REGISTRATION_PASSWORD: &str = "synthetic-\u{6d4b}\u{8bd5}-\u{5bc6}\u{7801}-\u{03c0}-20261009";
const SIZES: [usize; 5] = [0, 1, 1_048_576, 1_048_577, 2_097_152];

fn fixture_root() -> PathBuf {
    let requested = PathBuf::from(
        std::env::var_os("YICHEN_PC_MIGRATION_FIXTURE_DIR")
            .expect("run the actual PC fixture producer and set its Android-private directory"),
    );
    let android = Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .unwrap()
        .canonicalize()
        .unwrap();
    let root = requested
        .canonicalize()
        .expect("actual PC fixture directory must exist");
    assert!(
        root.starts_with(
            android
                .join(".cache/identity-migration-fixtures")
                .canonicalize()
                .unwrap()
        )
    );
    root
}

fn fixture_identity(root: &Path) -> UnlockedFormalIdentity {
    let password = SecretInput::from_utf8(PASSWORD.to_owned()).unwrap();
    FormalIdentityPackageService::new()
        .unlock_path(&root.join("root.yid"), ACCOUNT, &password)
        .unwrap()
}

fn budget(size: usize) -> MigrationResourceBudget {
    let bytes = size as u64;
    let frames = bytes
        .div_ceil(u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES))
        .max(1);
    MigrationResourceBudget::new(bytes, bytes + frames * 16, u32::try_from(frames).unwrap())
        .unwrap()
}

fn new_output(root: &Path, filename: &str) -> File {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(root.join(filename))
        .unwrap()
}

fn public_identity(identity: &UnlockedFormalIdentity) -> serde_json::Value {
    let value = identity.identity();
    let public_key = value
        .identity_public_key()
        .as_bytes()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect::<String>();
    serde_json::json!({
        "root_public_key": public_key, "person_id": value.person_id().as_str(),
        "account_name": value.account_name(), "display_name": value.display_name(),
        "identity_version": value.identity_version(), "created_at_unix_ms": value.created_at_unix_ms(),
    })
}

#[test]
fn pc_migration_registered_yid_unlocks_and_android_new_registration_is_independent() {
    let root = fixture_root();
    let service = FormalIdentityPackageService::new();
    let password = SecretInput::from_utf8(REGISTRATION_PASSWORD.to_owned()).unwrap();
    let pc_path = root.join("pc-registered.yid");
    assert_eq!(
        service.inspect_path(&pc_path).unwrap().kdf_parameters(),
        KdfParameters::v1_default()
    );
    let pc = service
        .unlock_path(&pc_path, "pc-registration-fixture", &password)
        .unwrap();
    let expected: serde_json::Value =
        serde_json::from_slice(&fs::read(root.join("pc-registered-public.json")).unwrap()).unwrap();
    assert_eq!(public_identity(&pc), expected);
    let wrong =
        SecretInput::from_utf8("incorrect synthetic registration password".to_owned()).unwrap();
    assert_eq!(
        service
            .unlock_path(&pc_path, "pc-registration-fixture", &wrong)
            .err()
            .unwrap()
            .kind(),
        IdentityPackageErrorKind::PackageAuthenticationFailed
    );

    // Register a fresh Android root through the original API; never copy or
    // re-export the PC .yid as evidence of Android registration.
    let android_path = root.join("android-registered.yid");
    let mut created = service
        .create_at_path(
            &android_path,
            "android-registration-fixture",
            "\u{5408}\u{6210}\u{8eab}\u{4efd} Android",
            &password,
            1_791_216_000_000,
        )
        .unwrap();
    created.confirm_backup();
    let android = created.into_unlocked().unwrap();
    assert_ne!(
        android.identity().identity_public_key().as_bytes(),
        pc.identity().identity_public_key().as_bytes()
    );
    assert_ne!(
        android.identity().person_id().as_str(),
        pc.identity().person_id().as_str()
    );
    assert_eq!(
        service
            .inspect_path(&android_path)
            .unwrap()
            .kdf_parameters(),
        KdfParameters::v1_default()
    );
    let mut metadata = new_output(&root, "android-registered-public.json");
    metadata
        .write_all(&serde_json::to_vec(&public_identity(&android)).unwrap())
        .unwrap();
    metadata.sync_all().unwrap();
}

#[test]
fn pc_migration_vectors_import_and_export_between_independent_cores() {
    let root = fixture_root();
    let identity = fixture_identity(&root);
    for size in SIZES {
        let header = fs::read(root.join(format!("pc-core-{size}.header.json"))).unwrap();
        let mut stream = identity
            .open_migration_import(&header, budget(size))
            .unwrap();
        let mut source = File::open(root.join(format!("pc-core-{size}.frames"))).unwrap();
        let mut remaining = size as u64;
        let count = stream.frame_count();
        for frame in 0..count {
            let length = remaining.min(u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES)) as usize;
            let mut ciphertext = vec![0_u8; length + 16];
            source.read_exact(&mut ciphertext).unwrap();
            remaining -= length as u64;
            if frame + 1 == count {
                let (plaintext, marker) = stream.decrypt_last(&ciphertext).unwrap();
                assert_eq!(plaintext.as_bytes().len(), length);
                assert!(plaintext.as_bytes().iter().all(|byte| *byte == 0x71));
                let completion = marker.verify_physical_eof(&mut source).unwrap();
                assert_eq!(completion.plaintext_bytes(), size as u64);
                assert_eq!(
                    completion.ciphertext_bytes(),
                    size as u64 + u64::from(count) * 16
                );
                assert_eq!(completion.frame_count(), count);
                assert_eq!(remaining, 0);
            } else {
                let plaintext = stream.decrypt_next(&ciphertext).unwrap();
                assert_eq!(plaintext.as_bytes().len(), length);
                assert!(plaintext.as_bytes().iter().all(|byte| *byte == 0x71));
            }
        }

        let data = Zeroizing::new(vec![0x71; size]);
        let mut stream = identity
            .begin_migration_export(size as u64, budget(size))
            .unwrap();
        let mut header = new_output(&root, &format!("android-core-{size}.header.json"));
        header.write_all(stream.header_bytes()).unwrap();
        header.sync_all().unwrap();
        // Raw primitive test vectors only. Product packages use the PC outer.
        let mut output = new_output(&root, &format!("android-core-{size}.frames"));
        let mut remaining = data.as_slice();
        while remaining.len() > MIGRATION_PLAINTEXT_FRAME_BYTES as usize {
            let (next, rest) = remaining.split_at(MIGRATION_PLAINTEXT_FRAME_BYTES as usize);
            output
                .write_all(&stream.encrypt_next(next).unwrap())
                .unwrap();
            remaining = rest;
        }
        output
            .write_all(&stream.encrypt_last(remaining).unwrap())
            .unwrap();
        output.sync_all().unwrap();
    }
}

#[test]
fn pc_migration_vectors_reject_other_root_tampering_truncation_and_physical_tail() {
    let root = fixture_root();
    let identity = fixture_identity(&root);
    let header = fs::read(root.join("pc-core-1.header.json")).unwrap();
    let ciphertext = fs::read(root.join("pc-core-1.frames")).unwrap();
    let password = SecretInput::from_utf8("synthetic unrelated Android root".to_owned()).unwrap();
    let mut creation = FormalIdentityPackageService::with_kdf_parameters(KdfParameters {
        memory_kib: 19_456,
        iterations: 1,
        parallelism: 1,
    })
    .unwrap()
    .create_at_path(
        &root.join("outsider.yid"),
        "outsider",
        "Unrelated Synthetic Root",
        &password,
        1_000,
    )
    .unwrap();
    creation.confirm_backup();
    let outsider = creation.into_unlocked().unwrap();
    assert_eq!(
        outsider
            .open_migration_import(&header, budget(1))
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::RootMismatch
    );

    let mut changed = ciphertext.clone();
    *changed.last_mut().unwrap() ^= 1;
    let mut altered = identity.open_migration_import(&header, budget(1)).unwrap();
    assert_eq!(
        altered.decrypt_last(&changed).err().unwrap().kind(),
        MigrationCryptoErrorKind::AuthenticationFailed
    );
    assert_eq!(
        altered.decrypt_last(&ciphertext).err().unwrap().kind(),
        MigrationCryptoErrorKind::StreamClosed
    );
    for incomplete in [&ciphertext[..ciphertext.len() - 1], &[][..]] {
        let mut imported = identity.open_migration_import(&header, budget(1)).unwrap();
        assert_eq!(
            imported.decrypt_last(incomplete).err().unwrap().kind(),
            MigrationCryptoErrorKind::FrameLengthMismatch
        );
        assert_eq!(
            imported.decrypt_last(&ciphertext).err().unwrap().kind(),
            MigrationCryptoErrorKind::StreamClosed
        );
    }

    let mut output = new_output(&root, "pc-trailing-vector.frames");
    output.write_all(&ciphertext).unwrap();
    output.write_all(&[0x01]).unwrap();
    output.sync_all().unwrap();
    drop(output);
    let mut source = File::open(root.join("pc-trailing-vector.frames")).unwrap();
    let mut actual = vec![0_u8; ciphertext.len()];
    source.read_exact(&mut actual).unwrap();
    let mut imported = identity.open_migration_import(&header, budget(1)).unwrap();
    let (_, marker) = imported.decrypt_last(&actual).unwrap();
    assert_eq!(
        marker
            .verify_physical_eof(&mut source)
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::TrailingData
    );

    // This isolated negative is a labelled reader fault, not a physical source.
    struct FailedReader;
    impl Read for FailedReader {
        fn read(&mut self, _buffer: &mut [u8]) -> std::io::Result<usize> {
            Err(std::io::Error::other("synthetic EOF read failure"))
        }
    }
    let mut imported = identity.open_migration_import(&header, budget(1)).unwrap();
    let (_, marker) = imported.decrypt_last(&ciphertext).unwrap();
    assert_eq!(
        marker
            .verify_physical_eof(&mut FailedReader)
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::IoFailure
    );
}

#[test]
fn pc_migration_vectors_apply_all_caller_budgets_before_import() {
    let root = fixture_root();
    let identity = fixture_identity(&root);
    let size = u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES) + 1;
    let header = fs::read(root.join(format!("pc-core-{size}.header.json"))).unwrap();
    for limits in [
        MigrationResourceBudget::new(size - 1, size + 32, 2).unwrap(),
        MigrationResourceBudget::new(size, size + 31, 2).unwrap(),
        MigrationResourceBudget::new(size, size + 32, 1).unwrap(),
    ] {
        assert_eq!(
            identity
                .open_migration_import(&header, limits)
                .err()
                .unwrap()
                .kind(),
            MigrationCryptoErrorKind::ResourceBudgetExceeded
        );
    }
}
