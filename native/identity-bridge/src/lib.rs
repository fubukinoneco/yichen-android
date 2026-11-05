mod host;
mod server_member_client;
mod server_member_abi;
mod conversation_media_client;
mod conversation_media_binary;
mod media_payload_cache;
mod workspace_proof;
mod pixel_appearance;
mod pixel_appearance_facade;
#[allow(dead_code)]
mod appearance_metadata;
#[allow(dead_code)]
mod appearance_transfer;
#[allow(dead_code)]
mod appearance_upload;
#[allow(dead_code)]
mod appearance_publish;
mod appearance_publication_owner;
mod appearance_upload_flow;
mod appearance_observation;
mod migration_package;
mod migration_container;
mod xingshi_archive;
mod governance_port;
#[allow(dead_code)]
mod resume;
mod file_publication;
mod semantic_score;
#[allow(dead_code)]
mod canonical_upstream;

use std::collections::BTreeMap;
use std::ffi::c_void;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::ptr;
use std::slice;
use std::sync::{Arc, Mutex, OnceLock};
use std::sync::atomic::{AtomicU64, Ordering};

use serde_json::{Value, json};
use yichen_identity::{ExternalCoreAdminCredentialState, GovernanceCredentialError, GovernanceCredentialErrorKind, ProtectedSecretRef, ProtectedSecretStore, ProtectedSecretStoreError, ProtectedSecretStoreErrorKind, SecretBytes};
use zeroize::Zeroizing;

// The copied canonical.rs module needs only its original integrity error names.
pub struct XingshiFormalError;
pub enum XingshiFormalErrorKind { StorageIntegrity }
impl XingshiFormalError { pub fn new(_: XingshiFormalErrorKind) -> Self { Self } }

pub type StoreCallback = unsafe extern "C" fn(*mut c_void, u32, *const u8, usize, *const u8, usize, *mut u8, usize, *mut usize) -> i32;
pub type PersistCallback = unsafe extern "C" fn(*mut c_void, *const u8, usize) -> i32;

pub struct CallbackStore { callback: StoreCallback, context: usize }

impl CallbackStore {
    fn call(&self, op: u32, reference: &ProtectedSecretRef, input: &[u8], output: &mut [u8]) -> std::result::Result<usize, ProtectedSecretStoreError> {
        let mut written = 0;
        let code = unsafe { (self.callback)(self.context as *mut c_void, op, reference.as_str().as_ptr(), reference.as_str().len(), input.as_ptr(), input.len(), output.as_mut_ptr(), output.len(), &mut written) };
        let kind = match code {
            0 if written <= output.len() => return Ok(written),
            1 => ProtectedSecretStoreErrorKind::NotFound,
            2 => ProtectedSecretStoreErrorKind::AlreadyExists,
            4 => ProtectedSecretStoreErrorKind::InvalidSecret,
            _ => ProtectedSecretStoreErrorKind::Unavailable,
        };
        Err(ProtectedSecretStoreError::new(kind))
    }
}

impl ProtectedSecretStore for CallbackStore {
    fn store_new(&self, reference: &ProtectedSecretRef, secret: &SecretBytes) -> std::result::Result<(), ProtectedSecretStoreError> {
        self.call(1, reference, secret.expose(), &mut []).map(|_| ())
    }
    fn load(&self, reference: &ProtectedSecretRef) -> std::result::Result<SecretBytes, ProtectedSecretStoreError> {
        let mut output = Zeroizing::new(vec![0; 65_536]);
        let size = self.call(2, reference, &[], &mut output)?;
        SecretBytes::from_bytes(output[..size].to_vec()).map_err(|_| ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::InvalidSecret))
    }
    fn delete(&self, reference: &ProtectedSecretRef) -> std::result::Result<(), ProtectedSecretStoreError> {
        self.call(3, reference, &[], &mut []).map(|_| ())
    }
}

const STORE_SERVER_ACCOUNT_REPLACE: u32 = 4;

/// Physical storage only; the Server client must retain its original current scope.
#[allow(dead_code)]
pub(crate) struct ServerAccountGrantStore { store: Arc<CallbackStore> }

#[allow(dead_code)]
impl ServerAccountGrantStore {
    pub(crate) fn new(store: Arc<CallbackStore>) -> Self { Self { store } }

    fn require_reference(reference: &ProtectedSecretRef) -> std::result::Result<(), &'static str> {
        let Some(digest) = reference.as_str().strip_prefix("serveraccount.") else {
            return Err("server.account_credential_binding_invalid");
        };
        if digest.len() != 64 || !digest.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)) {
            return Err("server.account_credential_binding_invalid");
        }
        Ok(())
    }
}

impl yichen_interconnect::client::AccountGrantStore for ServerAccountGrantStore {
    fn load(&self, reference: &ProtectedSecretRef) -> std::result::Result<Option<SecretBytes>, &'static str> {
        Self::require_reference(reference)?;
        match self.store.load(reference) {
            Ok(secret) => Ok(Some(secret)),
            Err(error) if error.kind() == ProtectedSecretStoreErrorKind::NotFound => Ok(None),
            Err(_) => Err("server.account_credential_store_unavailable"),
        }
    }

    fn replace(&self, reference: &ProtectedSecretRef, secret: &SecretBytes) -> std::result::Result<(), &'static str> {
        Self::require_reference(reference)?;
        if !(1..=65_536).contains(&secret.expose().len()) {
            return Err("server.account_credential_store_unavailable");
        }
        self.store.call(STORE_SERVER_ACCOUNT_REPLACE, reference, secret.expose(), &mut [])
            .map(|_| ()).map_err(|_| "server.account_credential_store_unavailable")
    }

    fn delete(&self, reference: &ProtectedSecretRef) -> std::result::Result<(), &'static str> {
        Self::require_reference(reference)?;
        match self.store.delete(reference) {
            Ok(()) => Ok(()),
            Err(error) if error.kind() == ProtectedSecretStoreErrorKind::NotFound => Ok(()),
            Err(_) => Err("server.account_credential_store_unavailable"),
        }
    }
}

#[cfg(test)]
mod server_account_store_tests {
    use super::*;
    use yichen_interconnect::client::AccountGrantStore;

    #[derive(Default)]
    struct State {
        values: BTreeMap<String, Vec<u8>>,
        calls: Vec<u32>,
        old_provider: bool,
        fail_replace_after_publish: bool,
    }

    unsafe extern "C" fn callback(context: *mut c_void, op: u32,
        reference: *const u8, reference_size: usize, input: *const u8, input_size: usize,
        output: *mut u8, capacity: usize, written: *mut usize) -> i32 {
        let state = unsafe { &*(context as *const Mutex<State>) };
        let mut state = state.lock().unwrap();
        state.calls.push(op);
        unsafe { ptr::write(written, 0); }
        let reference = std::str::from_utf8(unsafe { slice::from_raw_parts(reference, reference_size) }).unwrap();
        match op {
            1 | STORE_SERVER_ACCOUNT_REPLACE => {
                if op == STORE_SERVER_ACCOUNT_REPLACE && state.old_provider { return 3; }
                if op == 1 && state.values.contains_key(reference) { return 2; }
                state.values.insert(reference.to_owned(), unsafe { slice::from_raw_parts(input, input_size) }.to_vec());
                if op == STORE_SERVER_ACCOUNT_REPLACE && state.fail_replace_after_publish { 3 } else { 0 }
            }
            2 => {
                let Some(value) = state.values.get(reference) else { return 1; };
                if value.len() > capacity { return 4; }
                unsafe { ptr::copy_nonoverlapping(value.as_ptr(), output, value.len()); ptr::write(written, value.len()); }
                0
            }
            3 => if state.values.remove(reference).is_some() { 0 } else { 1 },
            _ => 3,
        }
    }

    fn fixture(state: &Mutex<State>) -> Arc<CallbackStore> {
        Arc::new(CallbackStore { callback, context: state as *const _ as usize })
    }

    fn reference() -> ProtectedSecretRef {
        yichen_interconnect::client::credential_reference(&"a".repeat(64), &"b".repeat(32), &"c".repeat(32), "member").unwrap()
    }

    #[test]
    fn original_three_operations_and_atomic_grant_upsert_keep_their_contracts() {
        let state = Mutex::new(State::default());
        let store = fixture(&state);
        let device = ProtectedSecretRef::new("device.original").unwrap();
        let original = SecretBytes::from_bytes(b"original-device-secret".to_vec()).unwrap();
        store.store_new(&device, &original).unwrap();
        assert_eq!(store.load(&device).unwrap().expose(), original.expose());
        assert_eq!(store.store_new(&device, &original).unwrap_err().kind(), ProtectedSecretStoreErrorKind::AlreadyExists);
        store.delete(&device).unwrap();
        let grant_store = ServerAccountGrantStore::new(store);
        let reference = reference();
        assert!(grant_store.load(&reference).unwrap().is_none());
        grant_store.replace(&reference, &original).unwrap();
        let next = SecretBytes::from_bytes(b"next-grant".to_vec()).unwrap();
        grant_store.replace(&reference, &next).unwrap();
        assert_eq!(grant_store.load(&reference).unwrap().unwrap().expose(), next.expose());
        grant_store.delete(&reference).unwrap();
        grant_store.delete(&reference).unwrap();
        assert_eq!(state.lock().unwrap().calls, [1, 2, 1, 3, 2, 4, 4, 2, 3, 3]);
    }

    #[test]
    fn grant_adapter_rejects_other_namespaces_and_oversized_secrets_before_callback() {
        let state = Mutex::new(State::default());
        let store = ServerAccountGrantStore::new(fixture(&state));
        let secret = SecretBytes::from_bytes(vec![7; 32]).unwrap();
        for value in ["device.original".to_owned(), "serveraccount.short".to_owned(),
            format!("serveraccount.{}", "g".repeat(64)), format!("serveraccount.{}.extra", "a".repeat(64))] {
            let reference = ProtectedSecretRef::new(value).unwrap();
            assert!(store.load(&reference).is_err());
            assert!(store.replace(&reference, &secret).is_err());
            assert!(store.delete(&reference).is_err());
        }
        assert!(store.replace(&reference(), &SecretBytes::from_bytes(vec![7; 65_537]).unwrap()).is_err());
        assert!(state.lock().unwrap().calls.is_empty());
    }

    #[test]
    fn unsupported_old_callback_never_falls_back_to_delete_and_store_new() {
        let state = Mutex::new(State { old_provider: true, ..State::default() });
        let store = ServerAccountGrantStore::new(fixture(&state));
        let reference = reference();
        state.lock().unwrap().values.insert(reference.as_str().to_owned(), b"old-grant".to_vec());
        assert!(store.replace(&reference, &SecretBytes::from_bytes(b"new-grant".to_vec()).unwrap()).is_err());
        let state = state.lock().unwrap();
        assert_eq!(state.calls, [4]);
        assert_eq!(state.values.get(reference.as_str()).unwrap(), b"old-grant");
    }

    #[test]
    fn post_publication_failure_keeps_new_value_without_compensating_delete() {
        let state = Mutex::new(State { fail_replace_after_publish: true, ..State::default() });
        let store = ServerAccountGrantStore::new(fixture(&state));
        let reference = reference();
        let secret = SecretBytes::from_bytes(b"new-grant".to_vec()).unwrap();
        assert!(store.replace(&reference, &secret).is_err());
        let state = state.lock().unwrap();
        assert_eq!(state.calls, [4]);
        assert_eq!(state.values.get(reference.as_str()).unwrap(), secret.expose());
    }
}

static HOSTS: OnceLock<Mutex<BTreeMap<u64, host::Host>>> = OnceLock::new();
static NEXT_HANDLE: AtomicU64 = AtomicU64::new(1);
fn hosts() -> &'static Mutex<BTreeMap<u64, host::Host>> { HOSTS.get_or_init(|| Mutex::new(BTreeMap::new())) }

fn persistence(callback: PersistCallback, context: usize) -> host::Persistence {
    Box::new(move |previous: Option<&ExternalCoreAdminCredentialState>, next: &ExternalCoreAdminCredentialState| {
        let bytes = serde_json::to_vec(&json!({"previous":previous, "next":next})).map_err(|_| GovernanceCredentialError::new(GovernanceCredentialErrorKind::StateUnavailable))?;
        if unsafe { callback(context as *mut c_void, bytes.as_ptr(), bytes.len()) } != 0 {
            return Err(GovernanceCredentialError::new(GovernanceCredentialErrorKind::StateUnavailable));
        }
        Ok(())
    })
}

unsafe fn input_bytes<'a>(input: *const u8, size: usize) -> Option<&'a [u8]> {
    unsafe { input_bytes_with_limit(input, size, 6_291_456) }
}

unsafe fn input_bytes_with_limit<'a>(input: *const u8, size: usize, limit: usize) -> Option<&'a [u8]> {
    if input.is_null() || size == 0 || size > limit { None } else { Some(unsafe { slice::from_raw_parts(input, size) }) }
}

const CANONICAL_MAX_INPUT_BYTES: usize = 10_485_760;
const CANONICAL_MAX_RESPONSE_BYTES: usize = 25_165_824;

unsafe fn response(result: host::Result<Value>, output: *mut *mut u8, size: *mut usize) -> i32 {
    unsafe { response_with_limit(result, output, size, None) }
}

unsafe fn response_with_limit(result: host::Result<Value>, output: *mut *mut u8, size: *mut usize, limit: Option<(usize, &str)>) -> i32 {
    if output.is_null() || size.is_null() { return 1; }
    unsafe { ptr::write(output, ptr::null_mut()); ptr::write(size, 0); }
    let mut envelope = match result { Ok(value) => json!({"ok":true,"result":value}), Err(code) => json!({"ok":false,"error":code}) };
    let mut bytes = match serde_json::to_vec(&envelope) { Ok(bytes) => bytes, Err(_) => return 1 };
    if let Some((limit, error_code)) = limit {
        if bytes.len() > limit {
            // Optional observation must never turn a formerly fitting business result into failure.
            if let Some(value) = envelope.get_mut("result").and_then(Value::as_object_mut) {
                if value.remove("appearance_observation").is_some() {
                    value.insert("appearance_observation".into(), Value::Null);
                    bytes = match serde_json::to_vec(&envelope) { Ok(bytes) => bytes, Err(_) => return 1 };
                    if bytes.len() > limit {
                        if let Some(value) = envelope.get_mut("result").and_then(Value::as_object_mut) {
                            value.remove("appearance_observation");
                        }
                        bytes = match serde_json::to_vec(&envelope) { Ok(bytes) => bytes, Err(_) => return 1 };
                    }
                }
            }
        }
        if bytes.len() > limit {
            bytes = match serde_json::to_vec(&json!({"ok":false,"error":error_code})) { Ok(bytes) => bytes, Err(_) => return 1 };
        }
    }
    let bytes = bytes.into_boxed_slice();
    let length = bytes.len();
    unsafe { ptr::write(output, Box::into_raw(bytes) as *mut u8); ptr::write(size, length); }
    0
}

#[unsafe(no_mangle)]
pub extern "C" fn yichen_identity_bridge_version() -> u32 { 1 }

/// Private current-claim adapter. Network never holds HOSTS or Python auth locks.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_conversation_media_call(handle:u64,input:*const u8,size:usize,
    output:*mut *mut u8,output_size:*mut usize)->i32 {
    let result=catch_unwind(AssertUnwindSafe(|| {
        let bytes=unsafe {input_bytes_with_limit(input,size,128*1024)}.ok_or("workspace.request_invalid")?;
        let request:conversation_media_client::Request=serde_json::from_slice(bytes).map_err(|_|"workspace.request_invalid")?;
        if let conversation_media_client::Command::Binary {task_handle}=&request.command {
            let task=hosts().lock().map_err(|_|"identity.host_unavailable")?.get_mut(&handle).ok_or("identity.host_unavailable")?
                .conversation_media_begin_binary(&request,task_handle)?;
            let result=conversation_media_binary::execute(handle,&request,&task);
            hosts().lock().map_err(|_|"transfer.effect_uncertain")?.get_mut(&handle).ok_or("transfer.effect_uncertain")?
                .conversation_media_end_binary(&request,task_handle,&task,result)
        } else {
            hosts().lock().map_err(|_|"identity.host_unavailable")?.get_mut(&handle).ok_or("identity.host_unavailable")?.conversation_media_control(&request)
        }
    })).unwrap_or_else(|_|Err("transfer.effect_uncertain".into()));
    unsafe {response_with_limit(result,output,output_size,Some((192*1024,"transfer.effect_uncertain")))}
}

/// Callback pointers must remain alive until close, and must not reenter this library.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_open(input: *const u8, size: usize, callback: Option<StoreCallback>, context: *mut c_void) -> u64 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(bytes) = (unsafe { input_bytes(input, size) }) else { return 0 };
        let Some(callback) = callback else { return 0 };
        let Ok(config) = serde_json::from_slice::<host::Configuration>(bytes) else { return 0 };
        let store = Arc::new(CallbackStore {callback, context:context as usize});
        let Ok(mut host) = host::Host::new(config, store.clone()) else { return 0 };
        host.bind_server_store(Arc::new(ServerAccountGrantStore::new(store)));
        let handle = NEXT_HANDLE.fetch_add(1, Ordering::Relaxed);
        if handle == 0 { return 0; }
        let Ok(mut hosts) = hosts().lock() else { return 0 };
        hosts.insert(handle, host);
        handle
    })).unwrap_or(0)
}

/// Persistence callbacks synchronously commit authoritative public state before returning 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_call(handle: u64, input: *const u8, size: usize, persist: Option<PersistCallback>, context: *mut c_void, output: *mut *mut u8, output_size: *mut usize) -> i32 {
    let result = catch_unwind(AssertUnwindSafe(|| {
        let bytes = unsafe { input_bytes(input, size) }.ok_or_else(|| "identity.request_invalid".to_owned())?;
        let input = Zeroizing::new(bytes.to_vec());
        let request = serde_json::from_slice::<host::Request>(&input).map_err(|_| "identity.request_invalid".to_owned())?;
        let mut hosts = hosts().lock().map_err(|_| "identity.host_unavailable".to_owned())?;
        let host = hosts.get_mut(&handle).ok_or_else(|| "identity.host_unavailable".to_owned())?;
        host.dispatch(request, persist.map(|callback| persistence(callback, context as usize)))
    })).unwrap_or_else(|_| Err("identity.host_unavailable".to_owned()));
    unsafe { response(result, output, output_size) }
}

/// Private selected-source data plane. HOSTS is held only for capture/checkpoint/
/// settlement, never while a source callback, TLS, H2 or runtime shutdown runs.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_appearance_upload(
    handle: u64, request: *const u8, request_len: usize,
    raw_png: *const u8, raw_png_len: usize,
    source_check: Option<appearance_upload::SourceCheck>, source_context: *mut c_void,
    output: *mut *mut u8, output_len: *mut usize,
) -> i32 {
    if output.is_null() || output_len.is_null() { return 1; }
    let effect = std::sync::atomic::AtomicBool::new(false);
    let result = catch_unwind(AssertUnwindSafe(|| {
        let bytes = unsafe { input_bytes_with_limit(request, request_len, appearance_upload::MAX_REQUEST_BYTES) }
            .ok_or("workspace.request_invalid")?;
        let request: appearance_upload::UploadRequest = serde_json::from_slice(bytes).map_err(|_| "workspace.request_invalid")?;
        let raw = unsafe { input_bytes_with_limit(raw_png, raw_png_len, appearance_upload::MAX_ASSET_BYTES) }
            .ok_or("workspace.request_invalid")?.to_vec();
        let callback = source_check.ok_or("workspace.appearance_source_unavailable")?;
        let selected_current = || {
            if unsafe { callback(source_context) } == 0 { Ok(()) }
            else { Err("workspace.scope_changed".to_owned()) }
        };
        selected_current()?;
        let sha256 = appearance_upload::asset_sha256(&raw);
        let mut lease = {
            let mut all = hosts().lock().map_err(|_| "identity.host_unavailable")?;
            all.get_mut(&handle).ok_or("identity.host_unavailable")?
                .begin_appearance_upload(&request, raw.len(), &sha256)?
        };
        let checkpoint = |lease: &appearance_upload::UploadLease| {
            let mut all = hosts().lock().map_err(|_| "identity.host_unavailable".to_owned())?;
            all.get_mut(&handle).ok_or("identity.host_unavailable".to_owned())?
                .checkpoint_appearance_upload(&request, lease)
        };
        let mut result = catch_unwind(AssertUnwindSafe(||
            appearance_upload::execute(&mut lease, &raw, &selected_current, &checkpoint)))
            .unwrap_or_else(|_| Err("transfer.source_unavailable".to_owned()));
        effect.store(lease.network_started(), Ordering::Release);
        if let Err(code) = selected_current() { result = Err(code); }
        let mut all = hosts().lock().map_err(|_| lease.error("identity.host_unavailable".to_owned()))?;
        all.get_mut(&handle).ok_or_else(|| lease.error("identity.host_unavailable".to_owned()))?
            .complete_appearance_upload(&request, &lease, result)
    })).unwrap_or_else(|_| Err(if effect.load(Ordering::Acquire) {
        "transfer.effect_uncertain".to_owned()
    } else { "identity.host_unavailable".to_owned() }));
    unsafe { response_with_limit(result, output, output_len, Some((16_384, "transfer.effect_uncertain"))) }
}

/// Internal, synchronous SQLite port. Callbacks may not reenter any native identity API.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_governance_call(
    handle: u64, input: *const u8, size: usize,
    callback: Option<governance_port::GovernanceCallback>, context: *mut c_void,
    output: *mut *mut u8, output_size: *mut usize,
) -> i32 {
    let result = catch_unwind(AssertUnwindSafe(|| {
        let bytes = unsafe { input_bytes(input, size) }.ok_or("beichen.governance.request_invalid")?;
        let request = serde_json::from_slice(bytes).map_err(|_| "beichen.governance.request_invalid")?;
        let callback = callback.ok_or("beichen.governance.repository_unavailable")?;
        let mut repository = governance_port::CallbackRepository::new(callback, context);
        let mut all = hosts().lock().map_err(|_| "identity.host_unavailable")?;
        let host = all.get_mut(&handle).ok_or("identity.host_unavailable")?;
        host.governance(request, &mut repository)
    })).unwrap_or_else(|_| Err("beichen.governance.native_unavailable".to_owned()));
    unsafe { response(result, output, output_size) }
}

#[unsafe(no_mangle)]
pub extern "C" fn yichen_identity_close(handle: u64) {
    server_member_abi::retire_host(handle);
    if let Ok(mut hosts) = hosts().lock() { hosts.remove(&handle); }
}

/// Private native Human entry. No generic signer, caller session or raw invoke.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_server_member_call(handle: u64,
    input: *const u8, input_len: usize, account: *const u8, account_len: usize,
    join: *const u8, join_len: usize, output: *mut *mut u8, output_len: *mut usize) -> i32 {
    unsafe { server_member_abi::call(handle,input,input_len,account,account_len,join,join_len,output,output_len) }
}

/// JNI alone can bind the exact final Keystore vault; no callback or plaintext C ABI exists.
#[cfg(target_os="android")]
#[unsafe(no_mangle)]
pub unsafe extern "system" fn Java_com_yichen_android_MobileIdentityResumeVault_nativeAttach(
    env:*mut c_void,receiver:*mut c_void,handle:i64,
)->i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if handle<=0 {return 3;}
        let Ok(vault)=(unsafe {yichen_android_resume_vault::MobileResumeVault::from_jni(env,receiver)}) else {return 3;};
        let Ok(mut all)=hosts().lock() else {return 3;};
        let Some(host)=all.get_mut(&(handle as u64)) else {return 3;};
        if host.bind_resume_vault(Arc::new(vault)).is_ok() {0} else {3}
    })).unwrap_or(3)
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_free(output: *mut u8, size: usize) {
    if !output.is_null() && size > 0 { drop(unsafe { Box::from_raw(ptr::slice_from_raw_parts_mut(output, size)) }); }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_canonical_json(input: *const u8, size: usize, output: *mut *mut u8, output_size: *mut usize) -> i32 {
    let result = (|| {
        let bytes = unsafe { input_bytes_with_limit(input, size, CANONICAL_MAX_INPUT_BYTES) }.ok_or_else(|| "xingshi.formal.json_invalid".to_owned())?;
        let value: Value = serde_json::from_slice(bytes).map_err(|_| "xingshi.formal.json_invalid".to_owned())?;
        let canonical = canonical_upstream::canonical_value_bytes(&value).map_err(|_| "xingshi.formal.canonical_failed".to_owned())?;
        let hash = canonical_upstream::sha256_bytes(&canonical);
        let canonical = String::from_utf8(canonical).map_err(|_| "xingshi.formal.canonical_failed".to_owned())?;
        Ok(json!({"canonical":canonical, "sha256":hash}))
    })();
    unsafe { response_with_limit(result, output, output_size, Some((CANONICAL_MAX_RESPONSE_BYTES, "xingshi.formal.canonical_response_too_large"))) }
}

/// Pure bounded scoring; no identity host, callbacks, database, or global locks.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_xingshi_score_batch(input: *const u8, size: usize, output: *mut *mut u8, output_size: *mut usize) -> i32 {
    if output.is_null() || output_size.is_null() { return 1; }
    let result = catch_unwind(AssertUnwindSafe(|| {
        if size > semantic_score::MAX_REQUEST_BYTES {
            return Err("xingshi.semantic_score.request_too_broad".to_owned());
        }
        let bytes = unsafe { input_bytes(input, size) }
            .ok_or_else(|| "xingshi.semantic_score.request_invalid".to_owned())?;
        let result = semantic_score::score_json(bytes)?;
        serde_json::to_value(result).map_err(|_| "xingshi.semantic_score.response_invalid".to_owned())
    })).unwrap_or_else(|_| Err("xingshi.semantic_score.unavailable".to_owned()));
    unsafe { response(result, output, output_size) }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn canonical_input_limit_is_inclusive_and_separate_from_identity() {
        let input = vec![b' '; CANONICAL_MAX_INPUT_BYTES + 1];
        for size in [CANONICAL_MAX_INPUT_BYTES - 1, CANONICAL_MAX_INPUT_BYTES] {
            assert_eq!(unsafe { input_bytes_with_limit(input.as_ptr(), size, CANONICAL_MAX_INPUT_BYTES) }.expect("bounded input").len(), size);
        }
        assert!(unsafe { input_bytes_with_limit(input.as_ptr(), input.len(), CANONICAL_MAX_INPUT_BYTES) }.is_none());
        assert!(unsafe { input_bytes_with_limit(ptr::null(), 1, CANONICAL_MAX_INPUT_BYTES) }.is_none());
        assert!(unsafe { input_bytes_with_limit(input.as_ptr(), 0, CANONICAL_MAX_INPUT_BYTES) }.is_none());
        assert!(unsafe { input_bytes(input.as_ptr(), 6_291_456) }.is_some());
        assert!(unsafe { input_bytes(input.as_ptr(), 6_291_457) }.is_none());
    }
    #[test]
    fn canonical_response_limit_checks_actual_escaped_envelope_bytes() {
        // This tests the response budget, not a reachable 10 MiB input fixture.
        for excess in [0, 1] {
            let mut canonical = "\\".repeat((CANONICAL_MAX_RESPONSE_BYTES - 113) / 2);
            canonical.push_str(&"x".repeat(1 + excess));
            assert!(canonical.len() < CANONICAL_MAX_RESPONSE_BYTES);
            let result = json!({"canonical":canonical,"sha256":"a".repeat(64)});
            assert_eq!(serde_json::to_vec(&json!({"ok":true,"result":&result})).expect("envelope").len(), CANONICAL_MAX_RESPONSE_BYTES + excess);
            let mut output = ptr::null_mut();
            let mut size = 0;
            assert_eq!(unsafe { response_with_limit(Ok(result), &mut output, &mut size, Some((CANONICAL_MAX_RESPONSE_BYTES, "xingshi.formal.canonical_response_too_large"))) }, 0);
            assert!(!output.is_null());
            if excess == 0 {
                assert_eq!(size, CANONICAL_MAX_RESPONSE_BYTES);
            } else {
                let envelope: Value = serde_json::from_slice(unsafe { slice::from_raw_parts(output, size) }).expect("error envelope");
                assert_eq!(envelope, json!({"ok":false,"error":"xingshi.formal.canonical_response_too_large"}));
                assert!(size < CANONICAL_MAX_RESPONSE_BYTES);
            }
            unsafe { yichen_identity_free(output, size); }
        }
    }
    #[test]
    fn exact_canonical_float_unicode_and_sorting() {
        let value: Value = serde_json::from_str(r#"{"z":1e-7,"中":"雪\n\"","a":[1.0,-0.0,1e20]}"#).expect("value");
        let bytes = canonical_upstream::canonical_value_bytes(&value).ok().expect("canonical");
        assert_eq!(std::str::from_utf8(&bytes).expect("UTF8"), "{\"a\":[1.0,-0.0,1e+20],\"z\":1e-7,\"中\":\"雪\\n\\\"\"}");
    }
    #[test]
    fn desktop_native_principal_domain_is_preserved() {
        let got = host::native_device_principal_id("formal", "device").expect("principal");
        assert_eq!(got, canonical_upstream::sha256_bytes(b"yichen.native-device-principal.v1\0formal\0device"));
        assert_ne!(got, host::native_device_principal_id("device", "formal").expect("principal"));
        assert!(host::native_device_principal_id("formal\0evil", "device").is_err());
    }
}
