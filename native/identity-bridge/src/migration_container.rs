//! Native whole-file owner around the unchanged PC package profile.
//! The host verifies the current binding and purpose-specific password receipt first.
use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use sha2::{Digest, Sha256};
use yichen_identity::{IdentityCrypto, MigrationResourceBudget, UnlockedFormalIdentity};
use zeroize::Zeroizing;

use crate::migration_package::{
    PackageBudget, PackageInventory, PreparedMaterial, crypto_error, decrypt_archive,
    encrypt_archive, inventory_sha256, read_container_header, write_archive,
};

type Result<T> = std::result::Result<T, &'static str>;
const COPY_BYTES: usize = 65_536;
const IO_FAILED: &str = "xingshi.migration.io_failed";
const PRIVATE_INVALID: &str = "xingshi.migration.private_staging_invalid";
const ARTIFACT_CHANGED: &str = "xingshi.migration.artifact_changed";

pub(crate) struct PrivateMigrationStorage {
    root: PathBuf,
    identity: FileIdentity,
}

impl PrivateMigrationStorage {
    /// `identity_root` is the root retained by Host::new, never a request field.
    pub(crate) fn from_identity_root(identity_root: &Path) -> Result<Self> {
        let identity_root = plain_path(identity_root, true)?;
        let parent = identity_root.parent().ok_or(PRIVATE_INVALID)?;
        let root = parent.join("backup-staging");
        create_private_directory(&root, true)?;
        let root = plain_path(&root, true)?;
        if root.parent() != Some(parent) {
            return Err(PRIVATE_INVALID);
        }
        let identity = FileIdentity::at_directory(&root)?;
        Ok(Self { root, identity })
    }

    fn recheck(&self) -> Result<()> {
        if plain_path(&self.root, true)? != self.root
            || FileIdentity::at_directory(&self.root)? != self.identity
        {
            return Err(ARTIFACT_CHANGED);
        }
        Ok(())
    }

    /// Only a composition-issued complete private candidate can be admitted here.
    pub(crate) fn open_staged_input(&self, path: &Path, maximum_bytes: u64) -> Result<File> {
        self.recheck()?;
        let path = plain_path(path, false)?;
        if !path.starts_with(&self.root) || path == self.root {
            return Err(PRIVATE_INVALID);
        }
        let before = fs::symlink_metadata(&path).map_err(io_error)?;
        if !before.is_file() || before.len() == 0 || before.len() > maximum_bytes {
            return Err("xingshi.migration.package_limit_exceeded");
        }
        let file = File::open(&path).map_err(io_error)?;
        let identity = FileIdentity::of_file(&file, true)?;
        let reopened = File::open(&path).map_err(io_error)?;
        if FileIdentity::of_file(&reopened, true)? != identity
            || plain_path(&path, false)? != path
            || file.metadata().map_err(io_error)?.len() != before.len()
        {
            return Err(ARTIFACT_CHANGED);
        }
        self.recheck()?;
        Ok(file)
    }

    fn operation(&self) -> Result<OwnedArtifacts> {
        self.recheck()?;
        let random = IdentityCrypto::new()
            .random_identifier::<16>()
            .map_err(|_| "xingshi.migration.random_unavailable")?;
        let directory = self
            .root
            .join(format!("native-migration-{}", hex::encode(random)));
        create_private_directory(&directory, false)?;
        let identity = FileIdentity::at_directory(&directory)?;
        let artifacts = OwnedArtifacts {
            directory,
            identity,
            files: Vec::new(),
        };
        artifacts.recheck()?;
        self.recheck()?;
        Ok(artifacts)
    }
}

#[derive(Clone)]
pub(crate) struct PrivateArtifact {
    path: PathBuf,
    identity: FileIdentity,
    bytes: u64,
    sha256: String,
}

impl PrivateArtifact {
    pub(crate) fn path(&self) -> Result<&Path> {
        self.recheck()?;
        Ok(&self.path)
    }

    pub(crate) fn bytes(&self) -> u64 {
        self.bytes
    }
    pub(crate) fn sha256(&self) -> &str {
        &self.sha256
    }

    fn recheck(&self) -> Result<()> {
        plain_path(&self.path, false)?;
        let file = File::open(&self.path).map_err(io_error)?;
        if FileIdentity::of_file(&file, true)? != self.identity
            || file.metadata().map_err(io_error)?.len() != self.bytes
        {
            return Err(ARTIFACT_CHANGED);
        }
        Ok(())
    }
}

pub(crate) struct SealedNativeExport {
    pub(crate) package_id: String,
    pub(crate) inventory_sha256: String,
    pub(crate) archive_bytes: u64,
    pub(crate) encrypted: PrivateArtifact,
    artifacts: OwnedArtifacts,
}

impl SealedNativeExport {
    pub(crate) fn cleanup(mut self) -> Result<()> {
        self.artifacts.cleanup_owned()
    }
}

pub(crate) struct VerifiedNativeImport {
    pub(crate) package_id: String,
    pub(crate) container_sha256: String,
    pub(crate) inventory: PackageInventory,
    pub(crate) entries: BTreeMap<String, PrivateArtifact>,
    artifacts: OwnedArtifacts,
}

impl VerifiedNativeImport {
    pub(crate) fn cleanup(mut self) -> Result<()> {
        self.artifacts.cleanup_owned()
    }
}

pub(crate) fn seal_native_export(
    root: &UnlockedFormalIdentity,
    storage: &PrivateMigrationStorage,
    materials: &mut [PreparedMaterial<File>],
    guide: &[u8],
    budget: PackageBudget,
    check_authority: &mut impl FnMut() -> Result<()>,
) -> Result<SealedNativeExport> {
    let budget = budget.validate()?;
    let mut check = || {
        storage.recheck()?;
        check_authority()
    };
    check()?;
    for material in &mut *materials {
        FileIdentity::of_file(&material.reader, true)?;
        if material.reader.metadata().map_err(io_error)?.len() != material.descriptor.bytes {
            return Err(ARTIFACT_CHANGED);
        }
        material.reader.rewind().map_err(io_error)?;
    }
    let inventory_sha256 = inventory_sha256(
        &materials
            .iter()
            .map(|material| material.descriptor.clone())
            .collect::<Vec<_>>(),
        guide,
        budget,
    )?;
    let mut artifacts = storage.operation()?;
    let mut archive = artifacts.create()?;
    write_archive(&mut archive, materials, guide, budget, &mut check)?;
    let archive_ref = archive.seal(budget.archive_bytes, &mut check)?;
    check()?;
    let stream = root
        .begin_migration_export(archive_ref.bytes, crypto_budget(budget)?)
        .map_err(crypto_error)?;
    let mut encrypted = artifacts.create()?;
    let package_id = encrypt_archive(&mut archive, &mut encrypted, stream, budget, &mut check)?;
    let encrypted_ref = encrypted.seal(container_budget(budget)?, &mut check)?;
    check()?;
    drop(archive);
    artifacts.remove_owned(&archive_ref)?;
    drop(encrypted);
    encrypted_ref.recheck()?;
    Ok(SealedNativeExport {
        package_id,
        inventory_sha256,
        archive_bytes: archive_ref.bytes,
        encrypted: encrypted_ref,
        artifacts,
    })
}

pub(crate) fn open_native_import(
    root: &UnlockedFormalIdentity,
    storage: &PrivateMigrationStorage,
    source: &mut File,
    expected_container_sha256: &str,
    budget: PackageBudget,
    check_authority: &mut impl FnMut() -> Result<()>,
) -> Result<VerifiedNativeImport> {
    let budget = budget.validate()?;
    if !is_sha256(expected_container_sha256) {
        return Err("xingshi.migration.inventory_invalid");
    }
    let mut check = || {
        storage.recheck()?;
        check_authority()
    };
    check()?;
    let source_identity = FileIdentity::of_file(source, true)?;
    let source_bytes = source.metadata().map_err(io_error)?.len();
    if source_bytes == 0 || source_bytes > container_budget(budget)? {
        return Err("xingshi.migration.package_limit_exceeded");
    }
    source.rewind().map_err(io_error)?;
    let mut input = HashingReader::new(source, container_budget(budget)?);
    let header = read_container_header(&mut input)?;
    let stream = root
        .open_migration_import(&header, crypto_budget(budget)?)
        .map_err(crypto_error)?;
    let mut artifacts = storage.operation()?;
    let archive = artifacts.create()?;
    let archive_ref = archive.reference.clone();
    let quarantine = decrypt_archive(&mut input, archive, stream, budget, &mut check)?;
    let (container_sha256, read_bytes) = input.finish();
    if container_sha256 != expected_container_sha256
        || read_bytes != source_bytes
        || FileIdentity::of_file(source, true)? != source_identity
        || source.metadata().map_err(io_error)?.len() != source_bytes
    {
        return Err(ARTIFACT_CHANGED);
    }
    let verified = quarantine.verify(budget, &mut |_| artifacts.create(), &mut check)?;
    let mut entries = BTreeMap::new();
    for (name, mut file) in verified.entries {
        let reference = file.seal(budget.archive_bytes, &mut check)?;
        drop(file);
        reference.recheck()?;
        entries.insert(name, reference);
    }
    check()?;
    artifacts.remove_owned(&archive_ref)?;
    Ok(VerifiedNativeImport {
        package_id: verified.package_id,
        container_sha256,
        inventory: verified.inventory,
        entries,
        artifacts,
    })
}

fn crypto_budget(budget: PackageBudget) -> Result<MigrationResourceBudget> {
    let frames = budget
        .archive_bytes
        .div_ceil(u64::from(yichen_identity::MIGRATION_PLAINTEXT_FRAME_BYTES))
        .max(1);
    let ciphertext = budget
        .archive_bytes
        .checked_add(
            frames
                .checked_mul(16)
                .ok_or("xingshi.migration.budget_invalid")?,
        )
        .ok_or("xingshi.migration.budget_invalid")?;
    MigrationResourceBudget::new(budget.archive_bytes, ciphertext, frames as u32)
        .map_err(crypto_error)
}

pub(crate) fn container_budget(budget: PackageBudget) -> Result<u64> {
    let budget = budget.validate()?;
    let frames = budget
        .archive_bytes
        .div_ceil(u64::from(yichen_identity::MIGRATION_PLAINTEXT_FRAME_BYTES))
        .max(1);
    // Includes every frame tag/length, the fixed magic and the bounded header.
    budget
        .archive_bytes
        .checked_add(
            frames
                .checked_mul(20)
                .ok_or("xingshi.migration.budget_invalid")?,
        )
        .and_then(|bytes| bytes.checked_add(4_200))
        .ok_or("xingshi.migration.budget_invalid")
}

struct OwnedArtifacts {
    directory: PathBuf,
    identity: FileIdentity,
    files: Vec<PrivateArtifact>,
}

impl OwnedArtifacts {
    fn recheck(&self) -> Result<()> {
        if plain_path(&self.directory, true)? != self.directory
            || FileIdentity::at_directory(&self.directory)? != self.identity
        {
            return Err(ARTIFACT_CHANGED);
        }
        Ok(())
    }

    fn create(&mut self) -> Result<PrivateFile> {
        self.recheck()?;
        let path = self
            .directory
            .join(format!("artifact-{:04}.tmp", self.files.len()));
        let mut options = OpenOptions::new();
        options.read(true).write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let file = options.open(&path).map_err(io_error)?;
        let reference = PrivateArtifact {
            identity: FileIdentity::of_file(&file, true)?,
            path,
            bytes: 0,
            sha256: String::new(),
        };
        self.files.push(reference.clone());
        self.recheck()?;
        Ok(PrivateFile { file, reference })
    }

    fn remove_owned(&mut self, reference: &PrivateArtifact) -> Result<()> {
        self.recheck()?;
        if reference.path.parent() != Some(self.directory.as_path())
            || !self
                .files
                .iter()
                .any(|file| file.path == reference.path && file.identity == reference.identity)
        {
            return Err(PRIVATE_INVALID);
        }
        remove_matching_file(reference)?;
        self.files.retain(|file| file.path != reference.path);
        Ok(())
    }

    fn cleanup_owned(&mut self) -> Result<()> {
        if self.files.is_empty() && !self.directory.exists() {
            return Ok(());
        }
        self.recheck()?;
        let mut failed = false;
        self.files.retain(|file| {
            let unresolved = remove_matching_file(file).is_err();
            failed |= unresolved;
            unresolved
        });
        if !failed && fs::remove_dir(&self.directory).is_ok() {
            return Ok(());
        }
        Err("xingshi.migration.cleanup_unresolved")
    }
}

impl Drop for OwnedArtifacts {
    fn drop(&mut self) {
        let _ = self.cleanup_owned();
    }
}

struct PrivateFile {
    file: File,
    reference: PrivateArtifact,
}

impl PrivateFile {
    fn seal(
        &mut self,
        maximum: u64,
        check: &mut impl FnMut() -> Result<()>,
    ) -> Result<PrivateArtifact> {
        check()?;
        self.file.flush().map_err(io_error)?;
        self.file.sync_all().map_err(io_error)?;
        let bytes = self.file.metadata().map_err(io_error)?.len();
        if bytes > maximum || FileIdentity::of_file(&self.file, true)? != self.reference.identity {
            return Err(ARTIFACT_CHANGED);
        }
        self.file.rewind().map_err(io_error)?;
        let mut hash = Sha256::new();
        let mut buffer = Zeroizing::new(vec![0; COPY_BYTES]);
        let mut read_bytes = 0_u64;
        loop {
            check()?;
            let read = self.file.read(&mut buffer).map_err(io_error)?;
            if read == 0 {
                break;
            }
            read_bytes = read_bytes
                .checked_add(read as u64)
                .ok_or(ARTIFACT_CHANGED)?;
            if read_bytes > maximum {
                return Err(ARTIFACT_CHANGED);
            }
            hash.update(&buffer[..read]);
        }
        if read_bytes != bytes {
            return Err(ARTIFACT_CHANGED);
        }
        let mut permissions = self.file.metadata().map_err(io_error)?.permissions();
        permissions.set_readonly(true);
        self.file.set_permissions(permissions).map_err(io_error)?;
        self.reference.bytes = bytes;
        self.reference.sha256 = hex::encode(hash.finalize());
        self.reference.recheck()?;
        check()?;
        Ok(self.reference.clone())
    }
}

impl Read for PrivateFile {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        self.file.read(buffer)
    }
}
impl Write for PrivateFile {
    fn write(&mut self, buffer: &[u8]) -> io::Result<usize> {
        self.file.write(buffer)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.file.flush()
    }
}
impl Seek for PrivateFile {
    fn seek(&mut self, position: SeekFrom) -> io::Result<u64> {
        self.file.seek(position)
    }
}

struct HashingReader<'a> {
    source: &'a mut File,
    hash: Sha256,
    bytes: u64,
    maximum: u64,
}
impl<'a> HashingReader<'a> {
    fn new(source: &'a mut File, maximum: u64) -> Self {
        Self {
            source,
            hash: Sha256::new(),
            bytes: 0,
            maximum,
        }
    }
    fn finish(self) -> (String, u64) {
        (hex::encode(self.hash.finalize()), self.bytes)
    }
}
impl Read for HashingReader<'_> {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let read = self.source.read(buffer)?;
        self.bytes = self
            .bytes
            .checked_add(read as u64)
            .ok_or_else(|| io::Error::other("migration container budget exceeded"))?;
        if self.bytes > self.maximum {
            return Err(io::Error::other("migration container budget exceeded"));
        }
        self.hash.update(&buffer[..read]);
        Ok(read)
    }
}

fn plain_path(path: &Path, directory: bool) -> Result<PathBuf> {
    if !path.is_absolute() {
        return Err(PRIVATE_INVALID);
    }
    for part in path.ancestors() {
        let metadata = fs::symlink_metadata(part).map_err(io_error)?;
        if metadata.file_type().is_symlink() || reparse_point(&metadata) {
            return Err(PRIVATE_INVALID);
        }
    }
    let metadata = fs::symlink_metadata(path).map_err(io_error)?;
    if (directory && !metadata.is_dir()) || (!directory && !metadata.is_file()) {
        return Err(PRIVATE_INVALID);
    }
    path.canonicalize().map_err(io_error)
}

fn create_private_directory(path: &Path, allow_existing: bool) -> Result<()> {
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    match builder.create(path) {
        Ok(()) => Ok(()),
        Err(error) if allow_existing && error.kind() == io::ErrorKind::AlreadyExists => {
            plain_path(path, true).map(|_| ())
        }
        Err(error) => Err(io_error(error)),
    }
}

fn remove_matching_file(reference: &PrivateArtifact) -> Result<()> {
    let metadata = match fs::symlink_metadata(&reference.path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(io_error(error)),
    };
    if !metadata.is_file() || metadata.file_type().is_symlink() || reparse_point(&metadata) {
        return Err(ARTIFACT_CHANGED);
    }
    let file = File::open(&reference.path).map_err(io_error)?;
    if FileIdentity::of_file(&file, true)? != reference.identity {
        return Err(ARTIFACT_CHANGED);
    }
    drop(file);
    #[cfg(windows)]
    if metadata.permissions().readonly() {
        let mut permissions = metadata.permissions();
        permissions.set_readonly(false);
        fs::set_permissions(&reference.path, permissions).map_err(io_error)?;
    }
    fs::remove_file(&reference.path).map_err(io_error)
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct FileIdentity(u64, u64);

#[cfg(unix)]
impl FileIdentity {
    fn of_file(file: &File, regular: bool) -> Result<Self> {
        use std::os::unix::fs::MetadataExt;
        let metadata = file.metadata().map_err(io_error)?;
        if (regular && (!metadata.is_file() || metadata.nlink() != 1))
            || (!regular && !metadata.is_dir())
        {
            return Err(PRIVATE_INVALID);
        }
        Ok(Self(metadata.dev(), metadata.ino()))
    }
    fn at_directory(path: &Path) -> Result<Self> {
        Self::of_file(&File::open(path).map_err(io_error)?, false)
    }
}

#[cfg(windows)]
impl FileIdentity {
    fn of_file(file: &File, regular: bool) -> Result<Self> {
        use std::os::windows::io::AsRawHandle;
        #[repr(C)]
        #[derive(Default)]
        struct Information {
            attributes: u32,
            creation: [u32; 2],
            access: [u32; 2],
            write: [u32; 2],
            volume: u32,
            size_high: u32,
            size_low: u32,
            links: u32,
            index_high: u32,
            index_low: u32,
        }
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetFileInformationByHandle(
                handle: *mut std::ffi::c_void,
                info: *mut Information,
            ) -> i32;
        }
        let mut information = Information::default();
        if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut information) } == 0 {
            return Err(IO_FAILED);
        }
        let is_directory = information.attributes & 0x10 != 0;
        if information.attributes & 0x400 != 0
            || regular == is_directory
            || (regular && information.links != 1)
        {
            return Err(PRIVATE_INVALID);
        }
        Ok(Self(
            u64::from(information.volume),
            (u64::from(information.index_high) << 32) | u64::from(information.index_low),
        ))
    }
    fn at_directory(path: &Path) -> Result<Self> {
        use std::os::windows::fs::OpenOptionsExt;
        let file = OpenOptions::new()
            .read(true)
            .custom_flags(0x0200_0000 | 0x0020_0000)
            .open(path)
            .map_err(io_error)?;
        Self::of_file(&file, false)
    }
}

#[cfg(windows)]
fn reparse_point(metadata: &fs::Metadata) -> bool {
    use std::os::windows::fs::MetadataExt;
    metadata.file_attributes() & 0x400 != 0
}
#[cfg(not(windows))]
fn reparse_point(_: &fs::Metadata) -> bool {
    false
}

fn is_sha256(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}
fn io_error(_: io::Error) -> &'static str {
    IO_FAILED
}

#[cfg(test)]
#[path = "migration_container_tests.rs"]
mod tests;
