use std::fs;
use std::io;
use std::path::Path;

#[derive(Debug)]
pub enum PublishError {
    InvalidPath,
    TargetExists,
    IoFailure(io::Error),
    RollbackFailed,
}

impl PublishError {
    pub fn errno(&self) -> i32 {
        match self {
            Self::InvalidPath => 22,
            Self::TargetExists => 17,
            Self::IoFailure(error) => error.raw_os_error().unwrap_or(5),
            Self::RollbackFailed => 5,
        }
    }
}

#[cfg(unix)]
pub fn try_lock_exclusive_file(path: &Path) -> io::Result<fs::File> {
    use std::fs::OpenOptions;
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::OpenOptionsExt;

    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
        .open(path)?;
    if !file.metadata()?.is_file() {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "lock must be a regular file"));
    }
    // Keep the inode in place; closing this File releases the kernel-owned lock.
    if unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(file)
}

pub fn publish_no_replace(source: &Path, target: &Path) -> Result<(), PublishError> {
    if !source.is_absolute() || !target.is_absolute() || source == target {
        return Err(PublishError::InvalidPath);
    }
    let metadata = fs::symlink_metadata(source).map_err(PublishError::IoFailure)?;
    if !metadata.file_type().is_file() {
        return Err(PublishError::InvalidPath);
    }
    publish_platform(source, target)
}

#[cfg(any(target_os = "android", target_os = "linux"))]
fn publish_platform(source: &Path, target: &Path) -> Result<(), PublishError> {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    use std::os::raw::{c_char, c_int, c_uint};

    unsafe extern "C" {
        fn renameat2(old_dir: c_int, old: *const c_char, new_dir: c_int, new: *const c_char, flags: c_uint) -> c_int;
    }
    let old = CString::new(source.as_os_str().as_bytes()).map_err(|_| PublishError::InvalidPath)?;
    let new = CString::new(target.as_os_str().as_bytes()).map_err(|_| PublishError::InvalidPath)?;
    // Bionic exposes renameat2 since API 30. Unsupported kernels/policies fail closed.
    let result = unsafe { renameat2(-100, old.as_ptr(), -100, new.as_ptr(), 1) };
    if result == 0 { return Ok(()); }
    let error = io::Error::last_os_error();
    if error.kind() == io::ErrorKind::AlreadyExists {
        Err(PublishError::TargetExists)
    } else {
        Err(PublishError::IoFailure(error))
    }
}

#[cfg(not(any(target_os = "android", target_os = "linux")))]
fn publish_platform(source: &Path, target: &Path) -> Result<(), PublishError> {
    if let Err(error) = fs::hard_link(source, target) {
        return Err(if target.exists() { PublishError::TargetExists } else { PublishError::IoFailure(error) });
    }
    if fs::remove_file(source).is_err() {
        fs::remove_file(target).map_err(|_| PublishError::RollbackFailed)?;
        return Err(PublishError::RollbackFailed);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};
    static NEXT: AtomicU64 = AtomicU64::new(1);
    struct Root(std::path::PathBuf);
    impl Root {
        fn new() -> Self {
            let root = std::env::temp_dir().join(format!("yichen-publish-{}-{}", std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
            fs::create_dir(&root).expect("create isolated root");
            Self(root)
        }
    }
    impl Drop for Root { fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); } }

    #[test]
    fn publication_consumes_source_and_preserves_exact_bytes() {
        let root = Root::new();
        let source = root.0.join("source.tmp");
        let target = root.0.join("target.yid");
        fs::write(&source, b"exact staged bytes").expect("stage");
        publish_no_replace(&source, &target).expect("publish");
        assert!(!source.exists());
        assert_eq!(fs::read(&target).expect("read"), b"exact staged bytes");
    }

    #[test]
    fn collision_never_replaces_target_or_consumes_source() {
        let root = Root::new();
        let source = root.0.join("source.tmp");
        let target = root.0.join("target.yid");
        fs::write(&source, b"candidate").expect("stage");
        fs::write(&target, b"existing owner data").expect("existing");
        assert!(matches!(publish_no_replace(&source, &target), Err(PublishError::TargetExists)));
        assert_eq!(fs::read(&source).expect("source"), b"candidate");
        assert_eq!(fs::read(&target).expect("target"), b"existing owner data");
    }

    #[test]
    fn missing_destination_parent_and_relative_paths_fail_without_consuming_source() {
        let root = Root::new();
        let source = root.0.join("source.tmp");
        fs::write(&source, b"preserved").expect("stage");
        assert!(publish_no_replace(&source, &root.0.join("absent/target.yid")).is_err());
        assert!(matches!(publish_no_replace(&source, Path::new("relative.yid")), Err(PublishError::InvalidPath)));
        assert_eq!(fs::read(source).expect("source"), b"preserved");
    }
}
