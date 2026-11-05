use std::ffi::c_void;

use serde_json::Value;
use yichen_android_governance_core::{Repository, RepositoryRequest, XingshiFormalError, repository_failure};

pub type GovernanceCallback = unsafe extern "C" fn(
    *mut c_void, *const u8, usize, *mut u8, usize, *mut usize,
) -> i32;

pub struct CallbackRepository {
    callback: GovernanceCallback,
    context: *mut c_void,
}

impl CallbackRepository {
    pub fn new(callback: GovernanceCallback, context: *mut c_void) -> Self {
        Self { callback, context }
    }
}

impl Repository for CallbackRepository {
    fn call(&mut self, request: &RepositoryRequest<'_>) -> Result<Value, XingshiFormalError> {
        let input = serde_json::to_vec(request).map_err(|_| repository_failure(2))?;
        let mut output = vec![0; 8 * 1024 * 1024];
        let mut size = 0;
        let code = unsafe {
            (self.callback)(self.context, input.as_ptr(), input.len(), output.as_mut_ptr(), output.len(), &mut size)
        };
        if code != 0 { return Err(repository_failure(code)); }
        if size == 0 || size > output.len() { return Err(repository_failure(2)); }
        serde_json::from_slice(&output[..size]).map_err(|_| repository_failure(2))
    }
}
