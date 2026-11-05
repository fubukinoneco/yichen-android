#[cfg(target_os = "android")]
use std::ffi::c_void;
use std::path::Path;
use std::slice;

#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_publish_file_no_replace(
    source: *const u8, source_len: usize, target: *const u8, target_len: usize,
) -> i32 {
    if source.is_null() || target.is_null() || !(1..4096).contains(&source_len) || !(1..4096).contains(&target_len) {
        return 22;
    }
    let source = unsafe { slice::from_raw_parts(source, source_len) };
    let target = unsafe { slice::from_raw_parts(target, target_len) };
    let (Ok(source), Ok(target)) = (std::str::from_utf8(source), std::str::from_utf8(target)) else { return 22; };
    match yichen_android_file_publisher::publish_no_replace(Path::new(source), Path::new(target)) {
        Ok(()) => 0,
        Err(error) => error.errno(),
    }
}

#[cfg(target_os = "android")]
unsafe extern "C" {
    fn yichen_android_jni_publish(env: *mut c_void, receiver: *mut c_void, source: *mut c_void, target: *mut c_void) -> i32;
}

#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
pub unsafe extern "system" fn Java_com_yichen_android_MobileIdentityFilePublisher_publishNoReplace(
    env: *mut c_void, receiver: *mut c_void, source: *mut c_void, target: *mut c_void,
) -> i32 {
    unsafe { yichen_android_jni_publish(env, receiver, source, target) }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ffi_rejects_null_and_oversized_paths_before_reading() {
        assert_eq!(unsafe { yichen_identity_publish_file_no_replace(std::ptr::null(), 1, std::ptr::null(), 1) }, 22);
        let byte = 0u8;
        assert_eq!(unsafe { yichen_identity_publish_file_no_replace(&byte, 4096, &byte, 1) }, 22);
    }
}
