use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use crate::IdentityCrypto;
use crate::encoding::hex;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum AtomicFileErrorKind {
    InvalidPath,
    TargetExists,
    TooLarge,
    IoFailure,
    RandomUnavailable,
    RollbackFailed,
}

pub(crate) fn validate_new_target(
    target: &Path,
    expected_extension: &str,
) -> Result<(), AtomicFileErrorKind> {
    if !target.is_absolute()
        || target
            .extension()
            .and_then(|extension| extension.to_str())
            .is_none_or(|extension| !extension.eq_ignore_ascii_case(expected_extension))
        || target.file_name().is_none()
        || target.parent().is_none_or(|parent| !parent.is_dir())
    {
        return Err(AtomicFileErrorKind::InvalidPath);
    }
    if target.exists() {
        return Err(AtomicFileErrorKind::TargetExists);
    }
    Ok(())
}

pub(crate) fn write_new_atomically(
    target: &Path,
    expected_extension: &str,
    max_bytes: u64,
    bytes: &[u8],
    crypto: &IdentityCrypto,
) -> Result<(), AtomicFileErrorKind> {
    stage_new_file(target, expected_extension, max_bytes, bytes, crypto)?.commit()
}

pub(crate) struct StagedNewFile {
    temporary_path: PathBuf,
    target: PathBuf,
    committed: bool,
}

impl StagedNewFile {
    pub(crate) fn commit(mut self) -> Result<(), AtomicFileErrorKind> {
        if let Err(commit_error) = commit_new_file_no_replace(&self.temporary_path, &self.target) {
            return match self.abort() {
                Ok(()) => Err(commit_error),
                Err(error) => Err(error),
            };
        }
        self.committed = true;
        Ok(())
    }

    pub(crate) fn abort(mut self) -> Result<(), AtomicFileErrorKind> {
        self.cleanup()
    }

    fn cleanup(&mut self) -> Result<(), AtomicFileErrorKind> {
        match fs::remove_file(&self.temporary_path) {
            Ok(()) => self.committed = true,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => self.committed = true,
            Err(_) => return Err(AtomicFileErrorKind::RollbackFailed),
        }
        Ok(())
    }
}

pub(crate) fn commit_new_file_no_replace(
    temporary_path: &Path,
    target: &Path,
) -> Result<(), AtomicFileErrorKind> {
    // Android app domains can reject hard links; publication must still never replace.
    yichen_android_file_publisher::publish_no_replace(temporary_path, target).map_err(|error| {
        use yichen_android_file_publisher::PublishError;
        match error {
            PublishError::TargetExists => AtomicFileErrorKind::TargetExists,
            PublishError::RollbackFailed => AtomicFileErrorKind::RollbackFailed,
            PublishError::InvalidPath | PublishError::IoFailure(_) => AtomicFileErrorKind::IoFailure,
        }
    })
}

impl Drop for StagedNewFile {
    fn drop(&mut self) {
        if !self.committed {
            let _ = fs::remove_file(&self.temporary_path);
        }
    }
}

pub(crate) fn stage_new_file(
    target: &Path,
    expected_extension: &str,
    max_bytes: u64,
    bytes: &[u8],
    crypto: &IdentityCrypto,
) -> Result<StagedNewFile, AtomicFileErrorKind> {
    validate_new_target(target, expected_extension)?;
    if u64::try_from(bytes.len()).unwrap_or(u64::MAX) > max_bytes {
        return Err(AtomicFileErrorKind::TooLarge);
    }
    let random = crypto
        .random_identifier::<16>()
        .map_err(|_| AtomicFileErrorKind::RandomUnavailable)?;
    let mut temporary_name = OsString::from(".");
    temporary_name.push(target.file_name().ok_or(AtomicFileErrorKind::InvalidPath)?);
    temporary_name.push(".");
    temporary_name.push(hex(&random));
    temporary_name.push(".tmp");
    let temporary_path = target
        .parent()
        .ok_or(AtomicFileErrorKind::InvalidPath)?
        .join(temporary_name);
    let mut file = match OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary_path)
    {
        Ok(file) => file,
        Err(_) => return Err(AtomicFileErrorKind::IoFailure),
    };
    if file
        .write_all(bytes)
        .and_then(|()| file.sync_all())
        .is_err()
    {
        drop(file);
        return match fs::remove_file(&temporary_path) {
            Ok(()) => Err(AtomicFileErrorKind::IoFailure),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                Err(AtomicFileErrorKind::IoFailure)
            }
            Err(_) => Err(AtomicFileErrorKind::RollbackFailed),
        };
    }
    Ok(StagedNewFile {
        temporary_path,
        target: target.to_path_buf(),
        committed: false,
    })
}
