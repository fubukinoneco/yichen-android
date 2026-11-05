use super::*;
use std::io::Cursor;

use crate::migration_package::MaterialDescriptor;
use yichen_identity::{FormalIdentityPackageService, KdfParameters, SecretInput};

const PASSWORD: &str = "synthetic migration fixture password";
const ACCOUNT: &str = "migration-fixture";
const LOGICAL_NAME: &str = "Android container interoperability fixture";
const GUIDE: &[u8] = b"# Rebuild\nPreserve the complete synthetic material and unknown fields.\n";
const PAYLOAD: &[u8] =
    br#"{"fixture":"labelled synthetic standard material","unknown_field":{"preserve":true}}"#;

fn digest(bytes: &[u8]) -> String {
    hex::encode(Sha256::digest(bytes))
}
fn budget() -> PackageBudget {
    PackageBudget {
        archive_bytes: 16_777_216,
        material_bytes: 8_388_608,
        materials: 32,
        inventory_bytes: 65_536,
        guide_bytes: 65_536,
    }
}
fn descriptor(bytes: &[u8]) -> MaterialDescriptor {
    MaterialDescriptor {
        material_id: digest(LOGICAL_NAME.as_bytes()),
        logical_name: LOGICAL_NAME.to_owned(),
        media_type: "application/octet-stream".to_owned(),
        owner: "xingshi.android.sqlite".to_owned(),
        revision: "fixture-1".to_owned(),
        captured_at_unix_ms: 1_791_216_000_000,
        bytes: bytes.len() as u64,
        sha256: digest(bytes),
    }
}

struct Fixture {
    directory: PathBuf,
    identity: UnlockedFormalIdentity,
    storage: PrivateMigrationStorage,
}
impl Fixture {
    fn directories() -> (PathBuf, PrivateMigrationStorage) {
        let base =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(".cache/tmp/native-standard-migration");
        fs::create_dir_all(&base).expect("Android-only test scratch");
        let random = IdentityCrypto::new()
            .random_identifier::<16>()
            .expect("fixture ID");
        let directory = base
            .canonicalize()
            .expect("fixture base")
            .join(format!("fixture-{}", hex::encode(random)));
        fs::create_dir(&directory).expect("create-only fixture");
        let identity_root = directory.join("identity");
        fs::create_dir(&identity_root).expect("trusted host identity root");
        let storage = PrivateMigrationStorage::from_identity_root(&identity_root)
            .expect("fixed private staging root");
        (directory, storage)
    }
    fn new() -> Self {
        let (directory, storage) = Self::directories();
        let password = SecretInput::from_utf8(PASSWORD.to_owned()).expect("fixture secret");
        let service = FormalIdentityPackageService::with_kdf_parameters(KdfParameters {
            memory_kib: 19_456,
            iterations: 1,
            parallelism: 1,
        })
        .expect("labelled fixture KDF");
        let mut created = service
            .create_at_path(
                &directory.join("identity/root.yid"),
                ACCOUNT,
                "Labelled native container fixture",
                &password,
                1_791_216_000_000,
            )
            .expect("actual encrypted identity");
        created.confirm_backup();
        Self {
            directory,
            storage,
            identity: created.into_unlocked().expect("backup confirmed"),
        }
    }
    fn from_pc(root_package: &Path) -> Self {
        let (directory, storage) = Self::directories();
        let password = SecretInput::from_utf8(PASSWORD.to_owned()).expect("fixture secret");
        let identity = FormalIdentityPackageService::new()
            .unlock_path(root_package, ACCOUNT, &password)
            .expect("independent current PC identity fixture");
        Self {
            directory,
            identity,
            storage,
        }
    }
    fn input(&self, name: &str, bytes: &[u8]) -> PathBuf {
        let path = self.storage.root.join(name);
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .expect("composition-issued labelled test input");
        file.write_all(bytes).expect("complete synthetic input");
        file.sync_all().expect("complete input");
        path
    }
    fn material(&self) -> PreparedMaterial<File> {
        let path = self.input("material.zip", PAYLOAD);
        PreparedMaterial {
            descriptor: descriptor(PAYLOAD),
            reader: self
                .storage
                .open_staged_input(&path, budget().material_bytes)
                .expect("trusted private input"),
        }
    }
    fn operation_count(&self) -> usize {
        fs::read_dir(&self.storage.root)
            .expect("staging directory")
            .map(|entry| entry.expect("entry"))
            .filter(|entry| {
                entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with("native-migration-")
            })
            .count()
    }
    fn encrypted_archive(&self, archive: &[u8]) -> Vec<u8> {
        let stream = self
            .identity
            .begin_migration_export(
                archive.len() as u64,
                crypto_budget(budget()).expect("bounded core"),
            )
            .expect("current actual formal root");
        let mut output = Vec::new();
        encrypt_archive(
            &mut Cursor::new(archive),
            &mut output,
            stream,
            budget(),
            &mut || Ok(()),
        )
        .expect("actual standard encrypted container");
        output
    }
    fn import_bytes(
        &self,
        name: &str,
        bytes: &[u8],
        expected_hash: &str,
    ) -> Result<VerifiedNativeImport> {
        let path = self.input(name, bytes);
        let mut input = self
            .storage
            .open_staged_input(&path, container_budget(budget()).unwrap())?;
        open_native_import(
            &self.identity,
            &self.storage,
            &mut input,
            expected_hash,
            budget(),
            &mut || Ok(()),
        )
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let base =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(".cache/tmp/native-standard-migration");
        if base
            .canonicalize()
            .is_ok_and(|base| self.directory.parent() == Some(base.as_path()))
        {
            let _ = fs::remove_dir_all(&self.directory);
        }
    }
}

#[test]
fn complete_native_file_roundtrip_preserves_inputs_and_releases_only_owned_artifacts() {
    let fixture = Fixture::new();
    let mut material = [fixture.material()];
    let exported = seal_native_export(
        &fixture.identity,
        &fixture.storage,
        &mut material,
        GUIDE,
        budget(),
        &mut || Ok(()),
    )
    .expect("native whole-file encryption");
    assert_eq!(fixture.operation_count(), 1);
    let encrypted_path = exported
        .encrypted
        .path()
        .expect("sealed complete file")
        .to_owned();
    let mut source = fixture
        .storage
        .open_staged_input(&encrypted_path, container_budget(budget()).unwrap())
        .expect("complete private file input");
    let imported = open_native_import(
        &fixture.identity,
        &fixture.storage,
        &mut source,
        exported.encrypted.sha256(),
        budget(),
        &mut || Ok(()),
    )
    .expect("final, physical EOF, outer inventory and all digests");
    assert_eq!(fixture.operation_count(), 2);
    assert_eq!(imported.package_id, exported.package_id);
    assert_eq!(imported.container_sha256, exported.encrypted.sha256());
    assert_eq!(imported.inventory.materials.len(), 1);
    let payload = &imported.entries[&format!("materials/{}.bin", digest(LOGICAL_NAME.as_bytes()))];
    assert_eq!(payload.bytes(), PAYLOAD.len() as u64);
    assert_eq!(payload.sha256(), digest(PAYLOAD));
    assert_eq!(fs::read(payload.path().unwrap()).unwrap(), PAYLOAD);
    assert_eq!(
        fs::read(imported.entries["guide.md"].path().unwrap()).unwrap(),
        GUIDE
    );
    assert!(imported.entries.values().all(|entry| {
        fs::metadata(entry.path().unwrap())
            .unwrap()
            .permissions()
            .readonly()
    }));
    let payload_path = payload.path().unwrap().to_owned();
    imported
        .cleanup()
        .expect("delete only this imported operation");
    assert!(!payload_path.exists());
    assert_eq!(fixture.operation_count(), 1);
    assert!(encrypted_path.exists());
    drop(source);
    exported
        .cleanup()
        .expect("delete only this encrypted output");
    assert_eq!(fixture.operation_count(), 0);
    assert_eq!(
        fs::read(fixture.storage.root.join("material.zip")).unwrap(),
        PAYLOAD
    );
}

#[test]
fn failed_final_eof_inventory_or_authorized_hash_removes_native_quarantine_not_input() {
    let fixture = Fixture::new();
    let archive = write_archive(
        Cursor::new(Vec::new()),
        &mut [PreparedMaterial {
            descriptor: descriptor(PAYLOAD),
            reader: Cursor::new(PAYLOAD),
        }],
        GUIDE,
        budget(),
        &mut || Ok(()),
    )
    .unwrap()
    .into_inner();
    let standard = fixture.encrypted_archive(&archive);
    let mut tail = standard.clone();
    tail.push(0x41);
    assert!(
        fixture
            .import_bytes("tail.yxm", &tail, &digest(&tail))
            .is_err()
    );
    assert_eq!(fixture.operation_count(), 0);
    assert!(
        fixture
            .import_bytes("digest-mismatch.yxm", &standard, &"0".repeat(64))
            .is_err()
    );
    assert_eq!(fixture.operation_count(), 0);
    let mut malformed = archive.clone();
    let mut zip = zip::ZipArchive::new(Cursor::new(&archive)).unwrap();
    let offset = zip.by_name("guide.md").unwrap().data_start() as usize;
    malformed[offset] ^= 1;
    let invalid_inventory = fixture.encrypted_archive(&malformed);
    assert!(
        fixture
            .import_bytes(
                "inventory.yxm",
                &invalid_inventory,
                &digest(&invalid_inventory)
            )
            .is_err()
    );
    assert_eq!(fixture.operation_count(), 0);
    for name in ["tail.yxm", "digest-mismatch.yxm", "inventory.yxm"] {
        assert!(
            fixture.storage.root.join(name).exists(),
            "human-selected inputs are not cleanup-owned"
        );
    }
}

#[test]
fn cancelled_authority_never_returns_a_file_owner_and_cleans_partially_extracted_entries() {
    let fixture = Fixture::new();
    let mut material = [fixture.material()];
    let exported = seal_native_export(
        &fixture.identity,
        &fixture.storage,
        &mut material,
        GUIDE,
        budget(),
        &mut || Ok(()),
    )
    .unwrap();
    let input_path = exported.encrypted.path().unwrap().to_owned();
    let mut input = fixture
        .storage
        .open_staged_input(&input_path, container_budget(budget()).unwrap())
        .unwrap();
    let mut saw_extraction = false;
    let result = open_native_import(
        &fixture.identity,
        &fixture.storage,
        &mut input,
        exported.encrypted.sha256(),
        budget(),
        &mut || {
            let extracting = fs::read_dir(&fixture.storage.root)
                .unwrap()
                .map(|entry| entry.unwrap().path())
                .filter(|path| path.is_dir())
                .any(|path| fs::read_dir(path).unwrap().count() >= 3);
            if extracting {
                saw_extraction = true;
                Err("identity.authenticated_scope_mismatch")
            } else {
                Ok(())
            }
        },
    );
    assert!(matches!(
        result,
        Err("identity.authenticated_scope_mismatch")
    ));
    assert!(saw_extraction);
    assert_eq!(fixture.operation_count(), 1);
    assert!(input_path.exists());
}

#[test]
fn untrusted_path_hardlink_and_collision_are_refused_without_touching_other_data() {
    let fixture = Fixture::new();
    let outside = fixture.directory.join("owner-data.bin");
    fs::write(&outside, b"untouched owner data").unwrap();
    assert!(matches!(
        fixture.storage.open_staged_input(&outside, 1024),
        Err(PRIVATE_INVALID)
    ));
    let linked = fixture.storage.root.join("linked.bin");
    fs::hard_link(&outside, &linked).unwrap();
    assert!(matches!(
        fixture.storage.open_staged_input(&linked, 1024),
        Err(PRIVATE_INVALID)
    ));
    let mut operation = fixture.storage.operation().unwrap();
    let collision = operation.directory.join("artifact-0000.tmp");
    fs::write(&collision, b"not allocated by native file owner").unwrap();
    assert!(operation.create().is_err());
    assert!(operation.cleanup_owned().is_err());
    assert_eq!(
        fs::read(&collision).unwrap(),
        b"not allocated by native file owner"
    );
    assert_eq!(fs::read(&outside).unwrap(), b"untouched owner data");
}

#[test]
fn cleanup_refuses_a_replaced_leaf_instead_of_removing_user_data() {
    let fixture = Fixture::new();
    let mut operation = fixture.storage.operation().unwrap();
    let mut file = operation.create().unwrap();
    file.write_all(b"temporary native output").unwrap();
    let reference = file.seal(1024, &mut || Ok(())).unwrap();
    drop(file);
    let renamed = reference.path.with_extension("retained");
    fs::rename(&reference.path, &renamed).unwrap();
    fs::write(&reference.path, b"replacement user data").unwrap();
    assert!(operation.cleanup_owned().is_err());
    assert_eq!(fs::read(&reference.path).unwrap(), b"replacement user data");
    assert_eq!(fs::read(&renamed).unwrap(), b"temporary native output");
    #[cfg(windows)]
    {
        let mut permissions = fs::metadata(&renamed).unwrap().permissions();
        permissions.set_readonly(false);
        fs::set_permissions(&renamed, permissions).unwrap();
    }
}

#[cfg(unix)]
#[test]
fn symlink_input_and_staging_ancestor_are_refused() {
    use std::os::unix::fs::symlink;
    let fixture = Fixture::new();
    let input = fixture.input("input.bin", b"complete labelled input");
    let linked = fixture.storage.root.join("symlink.bin");
    symlink(&input, &linked).unwrap();
    assert!(matches!(
        fixture.storage.open_staged_input(&linked, 1024),
        Err(PRIVATE_INVALID)
    ));
    let alias = fixture.directory.join("linked-identity");
    symlink(fixture.directory.join("identity"), &alias).unwrap();
    assert!(matches!(
        PrivateMigrationStorage::from_identity_root(&alias),
        Err(PRIVATE_INVALID)
    ));
}

#[test]
#[ignore = "requires the independent real PC producer, run once by the consolidated root gate"]
fn independent_pc_outer_to_android_native_and_android_outer_fixture_to_pc() {
    let directory = PathBuf::from(
        std::env::var_os("YICHEN_MIGRATION_FIXTURE_DIR")
            .expect("root assigns the Android-owned independent PC fixture directory"),
    );
    let directory = plain_path(&directory, true).expect("trusted fixture directory");
    let fixture = Fixture::from_pc(&directory.join("root.yid"));
    let pc_container =
        fs::read(directory.join("pc-standard.yxm")).expect("independently PC-produced container");
    let imported = fixture
        .import_bytes("pc-standard.yxm", &pc_container, &digest(&pc_container))
        .expect("actual PC outer to Android whole-file final/EOF/inventory");
    assert_eq!(imported.inventory.materials.len(), 1);
    let material = &imported.inventory.materials[0];
    assert_eq!(material.material_id, digest(LOGICAL_NAME.as_bytes()));
    assert_eq!(material.logical_name, LOGICAL_NAME);
    assert_eq!(material.media_type, "application/octet-stream");
    assert_eq!(material.owner, "xingshi.android.sqlite");
    assert_eq!(material.revision, "fixture-1");
    assert_eq!(material.captured_at_unix_ms, 1_791_216_000_000);
    assert_eq!(material.bytes, PAYLOAD.len() as u64);
    assert_eq!(material.sha256, digest(PAYLOAD));
    assert_eq!(
        fs::read(imported.entries["guide.md"].path().unwrap()).unwrap(),
        GUIDE
    );
    assert_eq!(
        fs::read(
            imported.entries[&format!("materials/{}.bin", material.material_id)]
                .path()
                .unwrap()
        )
        .unwrap(),
        PAYLOAD
    );
    imported.cleanup().unwrap();
    let mut material = [fixture.material()];
    let exported = seal_native_export(
        &fixture.identity,
        &fixture.storage,
        &mut material,
        GUIDE,
        budget(),
        &mut || Ok(()),
    )
    .expect("actual Android whole-file outer export");
    let mut input = File::open(exported.encrypted.path().unwrap()).unwrap();
    let mut output = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(directory.join("android-standard.yxm"))
        .expect("fresh root-owned Android output for independent PC verification");
    io::copy(&mut input, &mut output).expect("persist synthetic independent exchange vector");
    output.sync_all().unwrap();
    drop(input);
    exported.cleanup().unwrap();
}
