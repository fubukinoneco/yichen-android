use std::fs;
use std::io::Cursor;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

use super::*;
use crate::{FormalIdentityPackageService, KdfParameters, SecretInput, UnlockedFormalIdentity};

static SEQUENCE: AtomicU64 = AtomicU64::new(0);
struct TestIdentity {
    root: PathBuf,
    identity: UnlockedFormalIdentity,
}

impl TestIdentity {
    fn new() -> Self {
        let root = std::env::temp_dir().join(format!(
            "yichen-migration-{}-{}",
            std::process::id(),
            SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir_all(&root).unwrap();
        let password =
            SecretInput::from_utf8("synthetic migration fixture password".into()).unwrap();
        let mut created =
            FormalIdentityPackageService::with_kdf_parameters(KdfParameters::testing())
                .unwrap()
                .create_at_path(
                    &root.join("identity.yid"),
                    "fixture-account",
                    "Fixture Person",
                    &password,
                    1_000,
                )
                .unwrap();
        created.confirm_backup();
        Self {
            root,
            identity: created.into_unlocked().unwrap(),
        }
    }
}

impl Drop for TestIdentity {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.root).unwrap();
    }
}

fn budget(bytes: u64) -> MigrationResourceBudget {
    let frames = frame_count(bytes).unwrap();
    MigrationResourceBudget::new(bytes, ciphertext_bytes(bytes, frames).unwrap(), frames).unwrap()
}

fn sealed(identity: &UnlockedFormalIdentity, data: &[u8]) -> (Vec<u8>, Vec<Vec<u8>>) {
    let mut encryptor = identity
        .begin_migration_export(data.len() as u64, budget(data.len() as u64))
        .unwrap();
    let header = encryptor.header_bytes().to_vec();
    let mut frames = Vec::new();
    let mut remaining = data;
    while remaining.len() > MIGRATION_PLAINTEXT_FRAME_BYTES as usize {
        let (next, rest) = remaining.split_at(MIGRATION_PLAINTEXT_FRAME_BYTES as usize);
        frames.push(encryptor.encrypt_next(next).unwrap());
        remaining = rest;
    }
    frames.push(encryptor.encrypt_last(remaining).unwrap());
    assert_eq!(
        encryptor.encrypt_last(&[]).err().unwrap().kind(),
        MigrationCryptoErrorKind::StreamClosed
    );
    (header, frames)
}

#[test]
fn empty_and_exact_frame_boundaries_require_final_tag_totals_and_physical_eof() {
    let fixture = TestIdentity::new();
    for size in [
        0,
        1,
        MIGRATION_PLAINTEXT_FRAME_BYTES as usize,
        MIGRATION_PLAINTEXT_FRAME_BYTES as usize + 1,
        2 * MIGRATION_PLAINTEXT_FRAME_BYTES as usize,
    ] {
        let data = vec![0x71; size];
        let (header, frames) = sealed(&fixture.identity, &data);
        assert!(!String::from_utf8_lossy(&header).contains("fixture-account"));
        assert!(!String::from_utf8_lossy(&header).contains("Fixture Person"));
        let mut decryptor = fixture
            .identity
            .open_migration_import(&header, budget(size as u64))
            .unwrap();
        let mut quarantined = Zeroizing::new(Vec::new());
        for frame in &frames[..frames.len() - 1] {
            quarantined.extend_from_slice(decryptor.decrypt_next(frame).unwrap().as_bytes());
        }
        let (last, final_frame) = decryptor.decrypt_last(frames.last().unwrap()).unwrap();
        quarantined.extend_from_slice(last.as_bytes());
        let completion = final_frame
            .verify_physical_eof(&mut Cursor::new([]))
            .unwrap();
        assert_eq!(completion.plaintext_bytes(), size as u64);
        assert_eq!(
            completion.ciphertext_bytes(),
            frames.iter().map(|frame| frame.len() as u64).sum::<u64>()
        );
        assert_eq!(completion.frame_count(), frames.len() as u32);
        assert_eq!(
            completion.header_sha256(),
            &<[u8; 32]>::from(Sha256::digest(&header))
        );
        assert_eq!(quarantined.as_slice(), data);
        assert_eq!(
            decryptor
                .decrypt_last(frames.last().unwrap())
                .err()
                .unwrap()
                .kind(),
            MigrationCryptoErrorKind::StreamClosed
        );
    }
}

#[test]
fn an_independently_unlocked_copy_can_import_but_another_root_cannot() {
    let fixture = TestIdentity::new();
    let password = SecretInput::from_utf8("synthetic migration fixture password".into()).unwrap();
    let copy = FormalIdentityPackageService::new()
        .unlock_path(
            &fixture.root.join("identity.yid"),
            "fixture-account",
            &password,
        )
        .unwrap();
    let (header, frames) = sealed(&fixture.identity, b"retained source memory material");
    let mut imported = copy.open_migration_import(&header, budget(31)).unwrap();
    let (data, marker) = imported.decrypt_last(&frames[0]).unwrap();
    assert_eq!(data.as_bytes(), b"retained source memory material");
    marker.verify_physical_eof(&mut Cursor::new([])).unwrap();
    let outsider = TestIdentity::new();
    assert_eq!(
        outsider
            .identity
            .open_migration_import(&header, budget(31))
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::RootMismatch
    );
}

#[test]
fn header_parsing_and_resource_budgets_fail_before_a_stream_is_created() {
    let fixture = TestIdentity::new();
    let (header, _) = sealed(&fixture.identity, &[0x31; 17]);
    for (bytes, expected) in [
        (
            vec![b' '; MIGRATION_MAX_HEADER_BYTES + 1],
            MigrationCryptoErrorKind::HeaderTooLarge,
        ),
        (
            serde_json::to_vec_pretty(
                &serde_json::from_slice::<serde_json::Value>(&header).unwrap(),
            )
            .unwrap(),
            MigrationCryptoErrorKind::InvalidHeader,
        ),
    ] {
        assert_eq!(
            fixture
                .identity
                .open_migration_import(&bytes, budget(17))
                .err()
                .unwrap()
                .kind(),
            expected
        );
    }
    let mut wire: HeaderWire = serde_json::from_slice(&header).unwrap();
    wire.algorithm = "unknown-crypto".into();
    assert_eq!(
        fixture
            .identity
            .open_migration_import(&serde_json::to_vec(&wire).unwrap(), budget(17))
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::UnsupportedAlgorithm
    );
    for (change, expected) in [
        (0, MigrationCryptoErrorKind::UnsupportedVersion),
        (1, MigrationCryptoErrorKind::InvalidHeader),
        (2, MigrationCryptoErrorKind::InvalidHeader),
    ] {
        let mut wire: HeaderWire = serde_json::from_slice(&header).unwrap();
        match change {
            0 => wire.schema_version = 2,
            1 => wire.frame_count += 1,
            _ => wire.plaintext_frame_bytes += 1,
        }
        assert_eq!(
            fixture
                .identity
                .open_migration_import(&serde_json::to_vec(&wire).unwrap(), budget(17))
                .err()
                .unwrap()
                .kind(),
            expected
        );
    }
    let mut unknown: serde_json::Value = serde_json::from_slice(&header).unwrap();
    unknown["account_name"] = serde_json::Value::String("must-not-be-in-header".into());
    assert_eq!(
        fixture
            .identity
            .open_migration_import(&serde_json::to_vec(&unknown).unwrap(), budget(17))
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::InvalidHeader
    );
    for (plain, cipher, frames) in [(0, 16, 0), (0, 15, 1)] {
        assert_eq!(
            MigrationResourceBudget::new(plain, cipher, frames)
                .err()
                .unwrap()
                .kind(),
            MigrationCryptoErrorKind::InvalidBudget
        );
    }
    for limits in [
        MigrationResourceBudget::new(16, 33, 1).unwrap(),
        MigrationResourceBudget::new(17, 32, 1).unwrap(),
    ] {
        assert_eq!(
            fixture
                .identity
                .open_migration_import(&header, limits)
                .err()
                .unwrap()
                .kind(),
            MigrationCryptoErrorKind::ResourceBudgetExceeded
        );
    }
    let two_frames = u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES) + 1;
    let one_frame_budget =
        MigrationResourceBudget::new(two_frames, ciphertext_bytes(two_frames, 2).unwrap(), 1)
            .unwrap();
    assert_eq!(
        fixture
            .identity
            .begin_migration_export(two_frames, one_frame_budget)
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::ResourceBudgetExceeded
    );
    let mut wire: HeaderWire = serde_json::from_slice(&header).unwrap();
    wire.plaintext_bytes = two_frames;
    wire.frame_count = 2;
    assert_eq!(
        fixture
            .identity
            .open_migration_import(&serde_json::to_vec(&wire).unwrap(), one_frame_budget)
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::ResourceBudgetExceeded
    );
    assert_eq!(
        fixture
            .identity
            .begin_migration_export(17, budget(16))
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::ResourceBudgetExceeded
    );
    assert_eq!(
        fixture
            .identity
            .begin_migration_export(
                u64::MAX,
                MigrationResourceBudget::new(u64::MAX, u64::MAX, u32::MAX).unwrap()
            )
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::ResourceBudgetExceeded
    );
    let mut encryptor = fixture
        .identity
        .begin_migration_export(17, budget(17))
        .unwrap();
    assert_eq!(
        encryptor
            .encrypt_last(&vec![0_u8; MIGRATION_PLAINTEXT_FRAME_BYTES as usize + 1])
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::FrameLengthMismatch
    );
    assert_eq!(
        encryptor.encrypt_last(&[0_u8; 17]).err().unwrap().kind(),
        MigrationCryptoErrorKind::StreamClosed
    );
}

#[test]
fn aad_tampering_cross_package_splicing_reordering_and_replay_poison_import() {
    let fixture = TestIdentity::new();
    let size = 3 * MIGRATION_PLAINTEXT_FRAME_BYTES as usize;
    let data = vec![0x52; size];
    let (header, frames) = sealed(&fixture.identity, &data);
    let (_, other_frames) = sealed(&fixture.identity, &data);
    for first in [&other_frames[0], &frames[1]] {
        let mut decryptor = fixture
            .identity
            .open_migration_import(&header, budget(size as u64))
            .unwrap();
        assert_eq!(
            decryptor.decrypt_next(first).err().unwrap().kind(),
            MigrationCryptoErrorKind::AuthenticationFailed
        );
        assert_eq!(
            decryptor.decrypt_next(&frames[0]).err().unwrap().kind(),
            MigrationCryptoErrorKind::StreamClosed
        );
    }
    let mut decryptor = fixture
        .identity
        .open_migration_import(&header, budget(size as u64))
        .unwrap();
    decryptor.decrypt_next(&frames[0]).unwrap();
    assert_eq!(
        decryptor.decrypt_next(&frames[0]).err().unwrap().kind(),
        MigrationCryptoErrorKind::AuthenticationFailed
    );
    let mut wire: HeaderWire = serde_json::from_slice(&header).unwrap();
    wire.package_id = encode(&[0x91; 16]);
    let mut altered = fixture
        .identity
        .open_migration_import(&serde_json::to_vec(&wire).unwrap(), budget(size as u64))
        .unwrap();
    assert_eq!(
        altered.decrypt_next(&frames[0]).err().unwrap().kind(),
        MigrationCryptoErrorKind::AuthenticationFailed
    );
}

#[test]
fn missing_truncated_wrong_final_frames_and_trailing_bytes_never_complete() {
    let fixture = TestIdentity::new();
    let size = 3 * MIGRATION_PLAINTEXT_FRAME_BYTES as usize;
    let (header, frames) = sealed(&fixture.identity, &vec![0x61; size]);
    for last in [&frames[2][..frames[2].len() - 1], &frames[1][..], &[][..]] {
        let mut decryptor = fixture
            .identity
            .open_migration_import(&header, budget(size as u64))
            .unwrap();
        decryptor.decrypt_next(&frames[0]).unwrap();
        decryptor.decrypt_next(&frames[1]).unwrap();
        assert!(decryptor.decrypt_last(last).is_err());
        assert_eq!(
            decryptor.decrypt_last(&frames[2]).err().unwrap().kind(),
            MigrationCryptoErrorKind::StreamClosed
        );
    }
    let mut early = fixture
        .identity
        .open_migration_import(&header, budget(size as u64))
        .unwrap();
    assert_eq!(
        early.decrypt_last(&frames[0]).err().unwrap().kind(),
        MigrationCryptoErrorKind::FrameOrderMismatch
    );
    let mut decryptor = fixture
        .identity
        .open_migration_import(&header, budget(size as u64))
        .unwrap();
    decryptor.decrypt_next(&frames[0]).unwrap();
    decryptor.decrypt_next(&frames[1]).unwrap();
    let (_, marker) = decryptor.decrypt_last(&frames[2]).unwrap();
    assert_eq!(
        marker
            .verify_physical_eof(&mut Cursor::new([0x01]))
            .err()
            .unwrap()
            .kind(),
        MigrationCryptoErrorKind::TrailingData
    );
    let (small_header, mut small_frames) = sealed(&fixture.identity, b"one frame");
    let last_byte = small_frames[0].len() - 1;
    small_frames[0][last_byte] ^= 1;
    let mut altered = fixture
        .identity
        .open_migration_import(&small_header, budget(9))
        .unwrap();
    assert_eq!(
        altered.decrypt_last(&small_frames[0]).err().unwrap().kind(),
        MigrationCryptoErrorKind::AuthenticationFailed
    );
}
