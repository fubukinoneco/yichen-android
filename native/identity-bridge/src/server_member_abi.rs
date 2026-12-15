//! Private Server Human owner. Network I/O never holds HOSTS or identity locks.
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::{Duration, Instant};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use yichen_contracts::*;
use yichen_interconnect::{RemoteTlsClient, RemoteTlsConnection, RemoteTransportTimeouts,
    ControlLane, ControlPoolError, RemoteControlKey, RemoteControlLease, RemoteControlPool,
    RemoteTransportErrorKind, PinnedServerCertificate, decode_invitation_code,
    verify_known_server_license, verify_server_license};
use yichen_interconnect::client::*;
use crate::server_member_client::ConversationCall;
use crate::xingshi_archive::CurrentBinding;

const INVALID: &str = "server.client_request_invalid";
const STALE: &str = "server.client_owner_stale";
#[cfg(test)]
#[path = "server_member_tests.rs"]
mod tests;
#[path = "server_member_appearance.rs"]
mod appearance;
#[path = "server_member_media.rs"]
mod media;
#[path = "server_member_guest.rs"]
mod guest;
type Result<T> = std::result::Result<T, &'static str>;
thread_local! {
    static DIAGNOSTICS: std::cell::RefCell<Vec<Value>> = const {std::cell::RefCell::new(Vec::new())};
    static DIAGNOSTIC_CONTEXT: std::cell::RefCell<Option<Value>> = const {std::cell::RefCell::new(None)};
}
fn diagnostic_row(stage:&'static str,code:&'static str,duration:u64,ok:bool) {
    let mut row=json!({"stage":stage,"code":code,"duration_ms":duration,"ok":ok});
    DIAGNOSTIC_CONTEXT.with(|context|if let Some(context)=context.borrow().as_ref().and_then(Value::as_object) {
        row.as_object_mut().expect("diagnostic object").extend(context.clone());
    });
    DIAGNOSTICS.with(|rows| {let mut rows=rows.borrow_mut();if rows.len()<16 {rows.push(row);}});
}
fn safe_diagnostic_code(code:&'static str)->&'static str {
    let safe=remote_code(&ClientError::Local(code));
    if safe=="server.client_remote_rejected" && code!=safe {"server_member.operation_failed"} else {safe}
}
fn diagnostic<T>(stage: &'static str, task: impl FnOnce() -> Result<T>) -> Result<T> {
    let started=std::time::Instant::now();
    let result=task();
    let code=result.as_ref().err().copied().map(safe_diagnostic_code).unwrap_or("ok");
    diagnostic_row(stage,code,started.elapsed().as_millis().min(3_600_000) as u64,result.is_ok());
    result
}
fn diagnostic_client<T>(stage:&'static str,task:impl FnOnce()->std::result::Result<T,ClientError>)->std::result::Result<T,ClientError> {
    let started=Instant::now();let result=task();
    let code=result.as_ref().err().map(remote_code).unwrap_or("ok");
    diagnostic_row(stage,code,started.elapsed().as_millis().min(3_600_000) as u64,result.is_ok());
    result
}
fn operation_context(owner:&Owner,snapshot:&AuthSnapshot,action:&str,request:&RemoteRequestEnvelope<Value>,started:bool) {
    let Some(spec)=mobile_server_member_operation(action).or_else(||mobile_conversation_content_operation(action)).or_else(||mobile_conversation_file_operation(action)) else {return;};
    wire_context(owner,snapshot,spec.action,spec.effect,request,started);
}
fn wire_context(owner:&Owner,snapshot:&AuthSnapshot,action:&'static str,effect:RemoteRequestEffect,request:&RemoteRequestEnvelope<Value>,started:bool) {
    let mut value=json!({"action":action,"effect":if effect==RemoteRequestEffect::Mutation {"mutation"} else {"read_only"},
        "recovery":if effect==RemoteRequestEffect::Mutation {"never_replay"} else {"read_only_once"},"owner_epoch":owner.epoch,
        "source_digest":mobile_server_member_diagnostic_digest(MobileDiagnosticDigestKind::Source,&snapshot.session.workspace_id),
        "session_digest":mobile_server_member_diagnostic_digest(MobileDiagnosticDigestKind::Session,&snapshot.session.session_id),
        "request_id":request.request_id,"correlation_id":request.trace.trace_id,"dispatch_started":started,
        "granted_capabilities_bits":mobile_server_member_capability_bits(&snapshot.session.granted_capabilities)});
    if let Some(context)=request.idempotency.as_ref() {value["mutation_id"]=json!(context.key);}
    DIAGNOSTIC_CONTEXT.with(|context|*context.borrow_mut()=Some(value));
}
fn action_context(owner:&Owner,action:&str) {
    let Some(spec)=mobile_server_member_operation(action).or_else(||mobile_conversation_content_operation(action)).or_else(||mobile_conversation_file_operation(action)) else {return;};
    DIAGNOSTIC_CONTEXT.with(|context|*context.borrow_mut()=Some(json!({"action":spec.action,
        "effect":if spec.effect==RemoteRequestEffect::Mutation {"mutation"} else {"read_only"},
        "recovery":spec.recovery.as_str(),"owner_epoch":owner.epoch,"dispatch_started":false})));
}

#[derive(Clone)]
pub(crate) struct NativeScope {
    pub current: CurrentBinding, pub device_id: String, pub device_public_key: String, pub device_license_base64: String,
    pub personal_workspace_id: String,
    pub metadata_dir: PathBuf, pub store: Arc<crate::ServerAccountGrantStore>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RegistrationInput {
    pub nickname: String, pub registration_policy_revision: u64,
    pub registration_answers: Vec<ServerRegistrationAnswer>, pub account_name: String,
}
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Request {
    JoinPrepare { current: CurrentBinding, invitation_code: String, locator: Option<String> },
    JoinSubmit { current: CurrentBinding, owner_handle: String, epoch: u64,
        nickname: String, registration_policy_revision: u64, registration_answers: Vec<ServerRegistrationAnswer>, account_name: String },
    ConnectPassword { current: CurrentBinding, owner_handle: String, epoch: u64, account_name: String },
    ConnectRefresh { current: CurrentBinding, owner_handle: String, epoch: u64 },
    RegistrationStatus { current: CurrentBinding, owner_handle: String, epoch: u64 },
    Restore { current: CurrentBinding, server_id: String, workspace_id: String },
    Invoke { current: CurrentBinding, owner_handle: String, epoch: u64, call: ConversationCall },
    GuestInvoke { current: CurrentBinding, owner_handle: String, epoch: u64, call: guest::GuestCall },
    GuestMediaDownload { current: CurrentBinding, owner_handle: String, epoch: u64, message_id: String, part_id: String },
    Keepalive { current: CurrentBinding, owner_handle: String, epoch: u64 },
    MediaDownload { current: CurrentBinding, owner_handle: String, epoch: u64, binding: ConversationMediaDownloadBindingV1 },
    MediaUpload { current: CurrentBinding, owner_handle: String, epoch: u64, binding: ConversationMediaUploadBindingV1,
        #[serde(default)] selected_image: bool },
    FileDownload { current: CurrentBinding, owner_handle: String, epoch: u64, binding: ConversationFileDownloadBindingV1 },
    FileUpload { current: CurrentBinding, owner_handle: String, epoch: u64, binding: ConversationFileUploadBindingV1 },
    Close { owner_handle: String, epoch: u64 },
}
struct Owner {
    host: u64, handle: String, epoch: u64, active: AtomicBool, scope: NativeScope, state: Mutex<State>,
    authentication_gate: Mutex<()>, publication_gate: Mutex<()>, pool: RemoteControlPool,
    guest_relay: Mutex<guest::Relay>,
}
#[derive(Clone)]
struct State {
    license: ServerLicense, locator: Option<String>, application_id: Option<String>,
    policy: Option<ServerRegistrationPolicy>,
    card: Option<ServerMemberCard>, authentication: Option<RemoteAuthenticationResult>,
    authentication_generation: u64, maintenance_read_ready:bool, registration_attempted:bool, attempted: BTreeSet<String>,
    appearance_upload: Option<Arc<Mutex<appearance::UploadContinuation>>>,
    appearance_observation: Option<Arc<Mutex<crate::appearance_observation::PublicationObservation>>>,
    appearance_observation_sequence: u64,
}
#[derive(Clone)]
struct AuthSnapshot {state:State,session:RemoteAuthenticatedSession,generation:u64}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Metadata {
    schema_version: u32, person_id: String, device_id: String,
    server_license: ServerLicense, locator: Option<String>, application_id: Option<String>,
    member_card: Option<ServerMemberCard>,
}
static OWNERS: OnceLock<Mutex<BTreeMap<u64, Arc<Owner>>>> = OnceLock::new();
static NEXT_EPOCH: AtomicU64 = AtomicU64::new(1);
fn owners() -> &'static Mutex<BTreeMap<u64, Arc<Owner>>> { OWNERS.get_or_init(|| Mutex::new(BTreeMap::new())) }

pub(crate) fn retire_host(host: u64) {
    if let Ok(mut owners) = owners().lock() {
        if let Some(owner) = owners.remove(&host) { owner.active.store(false, Ordering::Release); owner.pool.clear(); }
    }
}
fn capture(host: u64, current: &CurrentBinding) -> Result<NativeScope> {
    crate::hosts().lock().map_err(|_| STALE)?.get_mut(&host).ok_or(STALE)?
        .server_capture(current).map_err(|_| "identity.authenticated_scope_mismatch")
}
impl Owner {
    fn check(&self) -> Result<()> {
        if !self.active.load(Ordering::Acquire) { return Err(STALE); }
        crate::hosts().lock().map_err(|_| STALE)?.get_mut(&self.host).ok_or(STALE)?
            .server_check(&self.scope).map_err(|_| "identity.authenticated_scope_mismatch")?;
        if !self.active.load(Ordering::Acquire) { return Err(STALE); }
        Ok(())
    }
    fn binding<'a>(&'a self, workspace_id: &'a str) -> AccountCredentialBinding<'a> {
        AccountCredentialBinding { person_id: &self.scope.current.formal_person_id,
            device_id: &self.scope.device_id, workspace_id }
    }
    fn public(&self, state: &State) -> Value {
        json!({"owner_handle":self.handle,"native_generation":self.scope.current.generation,"epoch":self.epoch,
            "server_id":state.license.claims.server_id,"workspace_id":state.license.claims.workspace_id,
            "display_name":state.license.claims.display_name})
    }
}
fn same_current(a: &CurrentBinding, b: &CurrentBinding) -> bool {
    a.generation == b.generation && a.auth_session_id == b.auth_session_id
        && a.formal_person_id == b.formal_person_id && a.workspace_database_key == b.workspace_database_key
}
fn select(host: u64, handle: &str, epoch: u64, current: Option<&CurrentBinding>) -> Result<Arc<Owner>> {
    let owner = owners().lock().map_err(|_| STALE)?.get(&host).cloned().ok_or(STALE)?;
    if owner.handle != handle || owner.epoch != epoch || current.is_some_and(|current| !same_current(current, &owner.scope.current)) { return Err(STALE); }
    Ok(owner)
}
fn install(host: u64, scope: NativeScope, state: State) -> Result<Arc<Owner>> {
    let epoch = NEXT_EPOCH.fetch_update(Ordering::AcqRel, Ordering::Acquire, |n| n.checked_add(1)).map_err(|_| STALE)?;
    let owner = Arc::new(Owner {host,handle:random_hex::<16>()?,epoch,active:AtomicBool::new(true),scope,state:Mutex::new(state),
        authentication_gate:Mutex::new(()),publication_gate:Mutex::new(()),pool:RemoteControlPool::default(),
        guest_relay:Mutex::new(guest::Relay::default())});
    owner.check()?;
    let mut owners = owners().lock().map_err(|_| STALE)?;
    if let Some(old) = owners.insert(host, owner.clone()) { old.active.store(false, Ordering::Release); old.pool.clear(); }
    Ok(owner)
}

fn connect(state: &State) -> Result<RemoteTlsConnection> {
    connect_until(state,Instant::now()+Duration::from_secs(15))
}
fn transport_code(kind:RemoteTransportErrorKind)->&'static str {
    match kind {
        RemoteTransportErrorKind::AddressResolutionFailed | RemoteTransportErrorKind::ConnectTimedOut |
        RemoteTransportErrorKind::ConnectFailed | RemoteTransportErrorKind::TlsHandshakeTimedOut => "remote.connection_failed",
        RemoteTransportErrorKind::TlsHandshakeFailed | RemoteTransportErrorKind::AlpnMismatch => "remote.tls_rejected",
        RemoteTransportErrorKind::OperationCancelled => STALE,
        _=>"remote.client_configuration_failed",
    }
}
fn connect_until(state:&State,deadline:Instant)->Result<RemoteTlsConnection> {
    let pin = pin_for_state(state)?;
    let client = RemoteTlsClient::new(&pin, RemoteTransportTimeouts::default()).map_err(|_| "remote.client_configuration_failed")?;
    match &state.locator {
        Some(locator) => client.connect_locator_before(locator,deadline),
        None => client.connect_candidates_before(&state.license.claims.candidate_addresses,deadline),
    }.map(|mut connection|{connection.set_request_deadline(Some(deadline));connection})
        .map_err(|error| transport_code(error.kind()))
}
fn pin_for_state(state:&State)->Result<PinnedServerCertificate> {
    // Invitation lifetime gates first use, not a source already accepted by registration or authentication.
    if state.card.is_none() && state.application_id.is_none() {
        verify_server_license(&state.license,unix_time_ms()?)
    } else {
        verify_known_server_license(&state.license)
    }.map_err(|_|"server.invitation_invalid")
}
fn scope_digest(domain:&str,value:impl Serialize)->Result<String> {
    Ok(format!("{:x}",Sha256::digest(serde_json::to_vec(&(domain,value)).map_err(|_|INVALID)?)))
}
fn auth_snapshot(owner:&Owner)->Result<AuthSnapshot> {
    let state=owner.state.lock().map_err(|_|STALE)?.clone();
    session_view_inner(owner,&state)?;
    let session=state.authentication.as_ref().ok_or("server.account_login_required")?.session.clone();
    Ok(AuthSnapshot {generation:state.authentication_generation,state,session})
}
fn require_snapshot_authentication(state:&State,snapshot:&AuthSnapshot)->Result<()> {
    if state.authentication_generation>snapshot.generation {return Err("remote.session_expired");}
    if state.authentication_generation!=snapshot.generation || state.authentication.as_ref().is_none_or(|auth|auth.session!=snapshot.session) {
        return Err(STALE);
    }
    Ok(())
}
fn require_snapshot(owner:&Owner,snapshot:&AuthSnapshot)->Result<()> {
    owner.check()?;
    let state=owner.state.lock().map_err(|_|STALE)?;
    require_snapshot_authentication(&state,snapshot)?;
    drop(state);
    session_view_inner(owner,&snapshot.state).map(|_|())
}
fn control_lease(owner:&Owner,snapshot:&AuthSnapshot,lane:ControlLane,deadline:Instant)->std::result::Result<RemoteControlLease,ClientError> {
    require_snapshot(owner,snapshot)?;
    let pin=pin_for_state(&snapshot.state)?;
    let key=control_key(owner,snapshot,lane)?;
    let result=match &snapshot.state.locator {
        Some(locator)=>owner.pool.checkout_locator_until(key,&pin,locator,deadline),
        None=>owner.pool.checkout_until(key,&pin,&snapshot.state.license.claims.candidate_addresses,deadline),
    };
    require_snapshot(owner,snapshot)?;
    result.map_err(|error|match error {
        ControlPoolError::Connect(kind)=>transport_code(kind).into(),
        ControlPoolError::Busy=>"remote.control_pool_busy".into(),
        _=>"remote.client_configuration_failed".into(),
    })
}
fn control_key(owner:&Owner,snapshot:&AuthSnapshot,lane:ControlLane)->Result<RemoteControlKey> {
    Ok(RemoteControlKey {source_id:scope_digest("server-member-source.v1",(&snapshot.session.server_id,&snapshot.session.workspace_id,&snapshot.session.member_id))?,
        principal_id:snapshot.session.person_id.clone(),device_id:snapshot.session.device_id.clone(),
        identity_epoch:scope_digest("server-member-identity.v1",(&owner.scope.current.auth_session_id,owner.scope.current.generation,owner.epoch))?,
        session_binding_digest:scope_digest("server-member-session.v1",(&snapshot.session.session_id,snapshot.generation))?,lane})
}
fn remote_code(error: &ClientError) -> &'static str {
    match error {
        ClientError::Local(code) => match *code {
            "remote.unsupported_operation" => "remote.unsupported_operation",
            "server.account_login_required" => "server.account_login_required",
            "server.membership_required" => "server.membership_required",
            "remote.capability_forbidden" => "remote.capability_forbidden",
            "remote.authentication_rejected" => "remote.authentication_rejected",
            "server.account_credential_store_unavailable" => "server.account_credential_store_unavailable",
            "identity.authenticated_scope_mismatch" => "identity.authenticated_scope_mismatch",
            "server.client_owner_stale" => STALE,
            "remote.authentication_binding_invalid" => "remote.authentication_binding_invalid",
            "remote.authentication_result_invalid" => "remote.authentication_result_invalid",
            "remote.authentication_expired" => "remote.authentication_expired",
            "remote.session_expired" => "remote.session_expired",
            "remote.challenge_rejected" => "remote.challenge_rejected",
            "remote.challenge_proof_rejected" => "remote.challenge_proof_rejected",
            "remote.member_card_invalid" => "remote.member_card_invalid",
            "remote.member_card_missing" => "remote.member_card_missing",
            "remote.member_card_binding_invalid" => "remote.member_card_binding_invalid",
            "remote.account_grant_invalid" => "remote.account_grant_invalid",
            "remote.account_grant_expired" => "remote.account_grant_expired",
            "remote.account_grant_binding_invalid" => "remote.account_grant_binding_invalid",
            "server.account_credential_binding_invalid" => "server.account_credential_binding_invalid",
            "server.account_credential_invalid" => "server.account_credential_invalid",
            "server.client_request_invalid" => INVALID,
            "server.client_response_invalid" => "server.client_response_invalid",
            "server.client_metadata_unavailable" => "server.client_metadata_unavailable",
            "server.client_pending_limit" => "server.client_pending_limit",
            "server.message_effect_uncertain" => "server.message_effect_uncertain",
            "remote.connection_failed" => "remote.connection_failed",
            "remote.tls_rejected" => "remote.tls_rejected",
            "remote.client_configuration_failed" => "remote.client_configuration_failed",
            "remote.control_pool_busy" => "remote.control_pool_busy",
            "remote.capability_response_invalid" => "remote.capability_response_invalid",
            "remote.capability_response_binding_invalid" => "remote.capability_response_binding_invalid",
            "server.policy_generation_changed" => "server.policy_generation_changed",
            "server.appearance_recovery_unavailable" => "server.appearance_recovery_unavailable",
            "server.client_remote_rejected" => "server.client_remote_rejected",
            "server.maintenance_health_unavailable" => "server.maintenance_health_unavailable",
            "transfer.effect_uncertain" => "transfer.effect_uncertain",
            "transfer.integrity" => "transfer.integrity",
            "transfer.source_unavailable" => "transfer.source_unavailable",
            "pixel_room.appearance_selection_changed" => "pixel_room.appearance_selection_changed",
            "pixel_room.appearance_invalid" => "pixel_room.appearance_invalid",
            "remote.request_invalid" => "remote.request_invalid",
            "remote.request_send_failed" => "remote.request_send_failed",
            "remote.response_receive_failed" => "remote.response_receive_failed",
            "remote.response_invalid" => "remote.response_invalid",
            "remote.response_binding_invalid" => "remote.response_binding_invalid",
            "remote.idempotency_response_invalid" => "remote.idempotency_response_invalid",
            "desktop.clock_unavailable" => "desktop.clock_unavailable",
            "desktop.random_unavailable" => "desktop.random_unavailable",
            _ => "server.client_remote_rejected",
        },
        // Preserve only finite remote business labels, never server text.
        ClientError::Remote(error) => match error.code.as_str() {
            "conversation.target_offline"=>"conversation.target_offline",
            "conversation.files_target_unsupported"=>"conversation.files_target_unsupported",
            "conversation.file_not_found"=>"conversation.file_not_found",
            "remote.unsupported_operation" => "remote.unsupported_operation",
            "server.account_login_required" => "server.account_login_required",
            "server.membership_required" => "server.membership_required",
            "remote.capability_forbidden" => "remote.capability_forbidden",
            "remote.authentication_rejected" => "remote.authentication_rejected",
            "server.account_credential_store_unavailable" => "server.account_credential_store_unavailable",
            "identity.authenticated_scope_mismatch" => "identity.authenticated_scope_mismatch",
            "server.client_owner_stale" => STALE,
            "remote.session_expired" => "remote.session_expired",
            "server.policy_generation_changed" => "server.policy_generation_changed",
            "server.registration_policy_changed" => "server.registration_policy_changed",
            "server.join_password_rejected" => "server.join_password_rejected",
            "server.account.credentials_rejected" => "server.account.credentials_rejected",
            "server.account.name_unavailable" => "server.account.name_unavailable",
            _ => "server.client_remote_rejected",
        },
    }
}
fn local_publish<T>(owner: &Owner, publish: impl FnOnce() -> Result<T>) -> Result<T> {
    // This order is also used by close/replace. Neither guard crosses network I/O.
    let owners = owners().lock().map_err(|_| STALE)?;
    let active = owners.get(&owner.host).ok_or(STALE)?;
    if active.handle != owner.handle || active.epoch != owner.epoch || !owner.active.load(Ordering::Acquire) { return Err(STALE); }
    let mut hosts = crate::hosts().lock().map_err(|_| STALE)?;
    hosts.get_mut(&owner.host).ok_or(STALE)?.server_check(&owner.scope).map_err(|_| "identity.authenticated_scope_mismatch")?;
    publish()
}
struct GuardedGrantStore<'a>(&'a Owner);
impl AccountGrantStore for GuardedGrantStore<'_> {
    fn load(&self, reference: &yichen_identity::ProtectedSecretRef) -> Result<Option<yichen_identity::SecretBytes>> {
        diagnostic("native_persistence",||local_publish(self.0, || self.0.scope.store.load(reference)))
    }
    fn replace(&self, reference: &yichen_identity::ProtectedSecretRef, secret: &yichen_identity::SecretBytes) -> Result<()> {
        diagnostic("native_persistence",||local_publish(self.0, || self.0.scope.store.replace(reference, secret)))
    }
    fn delete(&self, reference: &yichen_identity::ProtectedSecretRef) -> Result<()> {
        diagnostic("native_persistence",||local_publish(self.0, || self.0.scope.store.delete(reference)))
    }
}
struct AuthenticationPort<'a> { owner: &'a Owner, license: &'a ServerLicense }
impl MemberAuthenticationPort for AuthenticationPort<'_> {
    fn check_current(&self, person: &str, device: &str) -> Result<()> {
        if person != self.owner.scope.current.formal_person_id || device != self.owner.scope.device_id { return Err(STALE); }
        self.owner.check()
    }
    fn challenge_proof(&self, hello: &RemoteHandshakeHello, challenge: &RemoteHandshakeChallenge) -> Result<RemoteChallengeProof> {
        self.owner.check()?;
        crate::hosts().lock().map_err(|_| STALE)?.get_mut(&self.owner.host).ok_or(STALE)?
            .server_challenge(&self.owner.scope, self.license, hello, challenge).map_err(|_| "remote.challenge_proof_rejected")
    }
    fn persist_grant(&self, workspace_id: &str, grant: &ServerAccountGrant) -> Result<()> {
        self.owner.check()?;
        if workspace_id != self.license.claims.workspace_id { return Err(STALE); }
        persist_account_grant(&self.owner.binding(workspace_id), grant, None, unix_time_ms()?, &GuardedGrantStore(self.owner))?;
        self.owner.check()
    }
}
fn metadata_path(scope: &NativeScope, server: &str, workspace: &str) -> PathBuf {
    let digest = Sha256::digest(serde_json::to_vec(&("server-member-metadata.v1", &scope.current.formal_person_id,
        &scope.device_id, server, workspace)).expect("string tuple"));
    scope.metadata_dir.join(format!("{digest:x}.json"))
}
fn saved_member_state(scope:&NativeScope,server_id:&str,workspace_id:&str)->Result<State> {
    let path=metadata_path(scope,server_id,workspace_id);
    if fs::metadata(&path).map_err(|_| "server.account_login_required")?.len()>524_288 {return Err("server.client_metadata_invalid");}
    let metadata:Metadata=serde_json::from_slice(&fs::read(path).map_err(|_|"server.account_login_required")?)
        .map_err(|_|"server.client_metadata_invalid")?;
    if metadata.schema_version!=1 || metadata.person_id!=scope.current.formal_person_id || metadata.device_id!=scope.device_id
        || metadata.server_license.claims.server_id!=server_id || metadata.server_license.claims.workspace_id!=workspace_id {
        return Err("server.client_metadata_invalid");
    }
    verify_known_server_license(&metadata.server_license).map_err(|_|"server.invitation_invalid")?;
    let mut state=fresh_state(metadata.server_license,metadata.locator);
    state.card=metadata.member_card;
    state.application_id=metadata.application_id;
    validate_card_binding(scope,&state)?;
    Ok(state)
}
fn restore_prepared_selector(scope:&NativeScope,state:&mut State)->Result<()> {
    // A new invitation supplies the route, not a login. Only the explicit refresh
    // may select a saved grant, and never across a different signing key or TLS pin.
    let target=&state.license.claims;
    let pin=pin_for_state(state)?;
    let saved=saved_member_state(scope,&target.server_id,&target.workspace_id)?;
    if saved.license.claims.server_public_key!=target.server_public_key ||
        saved.license.claims.tls_server_name!=target.tls_server_name ||
        saved.license.claims.tls_certificate_sha256!=pin.fingerprint().as_str() {
        return Err("server.account_login_required");
    }
    state.card=saved.card;
    state.application_id=saved.application_id;
    Ok(())
}
fn save_metadata(owner: &Owner, state: &State) -> Result<()> {
    diagnostic("native_persistence",||save_metadata_inner(owner,state))
}
fn save_metadata_inner(owner: &Owner, state: &State) -> Result<()> {
    owner.check()?;
    let data = Metadata {schema_version:1,person_id:owner.scope.current.formal_person_id.clone(),device_id:owner.scope.device_id.clone(),
        server_license:state.license.clone(),locator:state.locator.clone(),application_id:state.application_id.clone(),member_card:state.card.clone()};
    let bytes = serde_json::to_vec(&data).map_err(|_| "server.client_metadata_unavailable")?;
    if bytes.len() > 524_288 { return Err("server.client_metadata_unavailable"); }
    fs::create_dir_all(&owner.scope.metadata_dir).map_err(|_| "server.client_metadata_unavailable")?;
    let path = metadata_path(&owner.scope, &state.license.claims.server_id, &state.license.claims.workspace_id);
    let temporary = path.with_extension(format!("{}.tmp", random_hex::<16>()?));
    let result = (|| {
        let mut file = OpenOptions::new().write(true).create_new(true).open(&temporary).map_err(|_| "server.client_metadata_unavailable")?;
        file.write_all(&bytes).and_then(|_| file.sync_all()).map_err(|_| "server.client_metadata_unavailable")?;
        local_publish(owner, || fs::rename(&temporary, &path).map_err(|_| "server.client_metadata_unavailable"))?;
        Ok(())
    })();
    if result.is_err() { let _ = fs::remove_file(temporary); }
    result
}
fn validate_card_binding(scope: &NativeScope, state: &State) -> Result<()> {
    // A historical card may select a scoped refresh grant, but cannot authorize business calls.
    let Some(card) = state.card.as_ref() else { return Ok(()); };
    verify_member_card(card, &state.license.claims.server_public_key).map_err(|_| "remote.member_card_invalid")?;
    let now = unix_time_ms()?;
    if card.claims.person_id != scope.current.formal_person_id || card.claims.server_id != state.license.claims.server_id
        || card.claims.workspace_id != state.license.claims.workspace_id || card.claims.status != ServerMemberStatus::Active
        || !server_timestamp_within_clock_tolerance(card.claims.issued_at_unix_ms, now)
        || !card.claims.allowed_devices.iter().any(|d| d.device_id == scope.device_id && d.device_public_key == scope.device_public_key) { return Err("remote.member_card_binding_invalid"); }
    Ok(())
}
fn validate_card(scope: &NativeScope, state: &State) -> Result<()> {
    validate_card_binding(scope,state)?;
    if let Some(card)=&state.card {
        if card.claims.expires_at_unix_ms<=unix_time_ms()? {return Err("remote.member_card_binding_invalid");}
    }
    Ok(())
}
#[derive(Clone,Copy)]
enum AuthenticationReason {Explicit,RefreshPrepared,Missing,ReplaceGeneration(u64)}
fn authenticate(owner: &Owner, password: Option<ServerAccountAuthentication>, deadline:Instant) -> Result<Value> {
    authenticate_for(owner,password,deadline,AuthenticationReason::Explicit)
}
fn authenticate_for(owner:&Owner,password:Option<ServerAccountAuthentication>,deadline:Instant,reason:AuthenticationReason)->Result<Value> {
    diagnostic("native_authentication",||authenticate_inner(owner,password,deadline,reason))
}
fn authenticate_inner(owner: &Owner, password: Option<ServerAccountAuthentication>, deadline:Instant,reason:AuthenticationReason) -> Result<Value> {
    let _authentication=owner.authentication_gate.lock().map_err(|_|STALE)?;
    owner.check()?;
    if Instant::now()>=deadline {return Err("remote.connection_failed");}
    let mut state=owner.state.lock().map_err(|_|STALE)?.clone();
    let may_reuse=match reason {AuthenticationReason::Explicit|AuthenticationReason::RefreshPrepared=>false,AuthenticationReason::Missing=>true,
        AuthenticationReason::ReplaceGeneration(generation)=>state.authentication_generation!=generation};
    if may_reuse && session_view_inner(owner,&state).is_ok() {return session_view(owner,&state);}
    {
        let mut live=owner.state.lock().map_err(|_|STALE)?;
        live.authentication_generation=live.authentication_generation.checked_add(1).ok_or(STALE)?;
        live.authentication=None;
        live.maintenance_read_ready=false;
        state.authentication_generation=live.authentication_generation;
    }
    owner.pool.clear();
    let explicit_password = password.is_some();
    if matches!(reason,AuthenticationReason::RefreshPrepared) && !explicit_password &&
        state.policy.is_some() && state.card.is_none() && state.application_id.is_none() {
        restore_prepared_selector(&owner.scope,&mut state)?;
    }
    if password.is_none() { validate_card_binding(&owner.scope, &state)?; }
    let account = match password {
        Some(account) => Some(account),
        None => load_account_authentication(&owner.binding(&state.license.claims.workspace_id), state.card.as_ref(),
            state.application_id.as_deref(), unix_time_ms()?, &GuardedGrantStore(owner))?,
    }.ok_or("server.account_login_required")?;
    let hello = member_hello(&owner.scope.current.formal_person_id, &owner.scope.device_id, &state.license.claims.workspace_id,
        mobile_server_member_capabilities(), unix_time_ms()?)?;
    let input = MemberAuthenticationInput {hello,server_license:state.license.clone(),device_license_base64:owner.scope.device_license_base64.clone(),
        member_card:if explicit_password {None} else {state.card.clone()},join_password:None,account_auth:Some(account)};
    let mut connection = connect_until(&state,deadline)?;
    owner.check()?;
    let mut pending = None;
    let result = authenticate_member_with(input, &AuthenticationPort {owner,license:&state.license}, |request| {
        owner.check()?;
        let response = exchange(&mut connection, request)?;
        if let RemoteWireResponse::AuthenticationResult {result} = &response {
            // Shared verification owns time/signature checks before persist_grant; this adds the local key fence.
            if !result.member_card.as_ref().is_some_and(|card| card.claims.allowed_devices.iter()
                    .any(|device| device.device_id == owner.scope.device_id && device.device_public_key == owner.scope.device_public_key)) {
                return Err("remote.member_card_binding_invalid".into());
            }
        }
        if let RemoteWireResponse::MembershipPending {pending:value} = &response { pending = Some((**value).clone()); }
        owner.check()?;
        Ok(response)
    });
    owner.check()?;
    if let Some(pending) = pending {
        pending.validate().map_err(|_| "remote.authentication_result_invalid")?;
        if pending.server_id != state.license.claims.server_id || pending.workspace_id != state.license.claims.workspace_id
            || state.application_id.as_ref().is_some_and(|id| id != &pending.application_id) { return Err("remote.authentication_binding_invalid"); }
        let mut safe = owner.public(&state);
        safe["state"] = json!(pending.status); safe["application_id"] = json!(pending.application_id);
        safe["poll_after_unix_ms"] = json!(pending.poll_after_unix_ms);
        return Ok(safe);
    }
    let mut auth = result.map_err(|error| remote_code(&error))?;
    let now = unix_time_ms()?;
    // Recheck after the authentication port's protected grant write, using the same shared future-time rule.
    if !server_timestamp_within_clock_tolerance(auth.session.created_at_unix_ms, now)
        || auth.session.expires_at_unix_ms <= now || auth.session.idle_expires_at_unix_ms <= now { return Err("remote.authentication_expired"); }
    state.card = auth.member_card.clone();
    validate_card(&owner.scope,&state)?;
    // Grant secrets have already been protected by the original authentication port.
    auth.account_grant = None;
    state.authentication = Some(auth);
    save_metadata(owner, &state)?;
    owner.check()?;
    {
        let mut live=owner.state.lock().map_err(|_|STALE)?;
        if live.authentication_generation!=state.authentication_generation {return Err(STALE);}
        live.card=state.card.clone();live.authentication=state.authentication.clone();live.maintenance_read_ready=false;
    }
    if let Some(authentication)=state.authentication.as_ref() {
        DIAGNOSTIC_CONTEXT.with(|context| {
            let mut context=context.borrow_mut();
            let value=context.get_or_insert_with(||json!({"owner_epoch":owner.epoch,"dispatch_started":false}));
            if let Some(value)=value.as_object_mut() {
                for field in ["request_id","correlation_id","mutation_id"] {value.remove(field);}
                value.insert("source_digest".into(),json!(mobile_server_member_diagnostic_digest(MobileDiagnosticDigestKind::Source,&authentication.session.workspace_id)));
                value.insert("session_digest".into(),json!(mobile_server_member_diagnostic_digest(MobileDiagnosticDigestKind::Session,&authentication.session.session_id)));
                value.insert("granted_capabilities_bits".into(),json!(mobile_server_member_capability_bits(&authentication.session.granted_capabilities)));
            }
        });
    }
    // Authentication owns only its handshake wire. The session is valid across
    // subsequent pinned TLS leases; the raw handshake socket is never cached.
    session_view(owner, &state)
}

fn session_view(owner: &Owner, state: &State) -> Result<Value> {
    diagnostic("native_dto",||session_view_inner(owner,state))
}
fn verified_authentication(generation:u64,session:&RemoteAuthenticatedSession)->Result<Value> {
    if generation==0 {return Err(STALE);}
    Ok(json!({"generation":generation,
        "granted_capabilities_bits":mobile_server_member_capability_bits(&session.granted_capabilities),
        "server_id":session.server_id.as_ref().ok_or(STALE)?,"workspace_id":session.workspace_id,
        "member_id":session.member_id.as_ref().ok_or(STALE)?,"person_id":session.person_id,"device_id":session.device_id}))
}
fn session_view_inner(owner: &Owner, state: &State) -> Result<Value> {
    owner.check()?;
    pin_for_state(state)?;
    validate_card(&owner.scope,state)?;
    let auth = state.authentication.as_ref().ok_or("server.account_login_required")?;
    verify_server_authentication(&state.license, auth, unix_time_ms()?)?;
    let card = auth.member_card.as_ref().ok_or("remote.member_card_missing")?;
    let now = unix_time_ms()?;
    if auth.session.expires_at_unix_ms <= now || auth.session.idle_expires_at_unix_ms <= now { return Err("remote.authentication_expired"); }
    let mut safe = owner.public(state);
    safe["member_id"] = json!(card.claims.member_id); safe["person_id"] = json!(auth.session.person_id);
    safe["device_id"] = json!(auth.session.device_id); safe["member_display_name"] = Value::Null;
    safe["member_role_id"] = json!(auth.member_role_id); safe["member_role_display_name"] = json!(auth.member_role_display_name);
    safe["workspace_page"] = json!(auth.workspace_page);
    safe["verified_authentication"] = verified_authentication(state.authentication_generation,&auth.session)?;
    Ok(safe)
}
fn password(bytes: &[u8]) -> Result<RemoteRegistrationSecret> {
    RemoteRegistrationSecret::new(std::str::from_utf8(bytes).map_err(|_| INVALID)?.to_owned()).map_err(|_| INVALID)
}
fn fresh_state(license: ServerLicense, locator: Option<String>) -> State {
    State {license,locator,application_id:None,policy:None,card:None,authentication:None,authentication_generation:0,
        maintenance_read_ready:false,registration_attempted:false,attempted:BTreeSet::new(),appearance_upload:None,
        appearance_observation:None,appearance_observation_sequence:0}
}
fn commit_invocation(owner:&Owner,snapshot:&AuthSnapshot,call:&ConversationCall,result:&Value)->Result<()> {
    let mut state=owner.state.lock().map_err(|_|STALE)?;
    // Reauthentication can run after the last current check. Publish health and
    // receipt bookkeeping only into the exact generation that produced them.
    require_snapshot_authentication(&state,snapshot)?;
    if let Some(id)=call.pending_message_id() {state.attempted.remove(id);}
    if let Some(id)=call.resolved_mutation(result) {state.attempted.remove(id);}
    if matches!(call,ConversationCall::Threads(_)) {state.maintenance_read_ready=true;}
    Ok(())
}
fn invoke_once(owner: &Owner, snapshot:&AuthSnapshot, call: &ConversationCall, attempted: &AtomicBool,deadline:Instant) -> std::result::Result<Value, ClientError> {
    owner.check()?;
    let mutation = call.mutation_id();
    require_snapshot(owner,snapshot)?;
    if matches!(call,ConversationCall::Read(_)|ConversationCall::Presence(_)) && !owner.state.lock().map_err(|_|STALE)?.maintenance_read_ready {
        return Err("server.maintenance_health_unavailable".into());
    }
    let prepared = call.prepare(&snapshot.session, unix_time_ms()?)?;
    operation_context(owner,snapshot,call.action(),&prepared.request,false);
    if let Some(id)=call.pending_message_id() {
        let state=owner.state.lock().map_err(|_|STALE)?;
        if state.attempted.contains(id) {attempted.store(true,Ordering::Release);return Err("server.message_effect_uncertain".into());}
        if state.attempted.len()>=64 {return Err("server.client_pending_limit".into());}
    }
    let lane=if matches!(call,ConversationCall::Live(_)) {ControlLane::LongPoll} else {ControlLane::Control};
    let mut connection=control_lease(owner,snapshot,lane,deadline)?;
    require_snapshot(owner,snapshot)?;
    if let Some(id)=call.pending_message_id() {
        let mut state=owner.state.lock().map_err(|_|STALE)?;
        if state.attempted.contains(id) {attempted.store(true,Ordering::Release);return Err("server.message_effect_uncertain".into());}
        if state.attempted.len()>=64 {return Err("server.client_pending_limit".into());}
        state.attempted.insert(id.to_owned());
    }
    if mutation.is_some() {attempted.store(true, Ordering::Release);}
    operation_context(owner,snapshot,call.action(),&prepared.request,true);
    // Keep ClientError typed until the one read-only recovery decision. A safe
    // log projection must not erase session/policy or wire failure categories.
    let response=exchange(&mut connection,RemoteWireRequest::Session {request:Box::new(prepared.request.clone())})?;
    require_snapshot(owner,snapshot)?;
    let result=match prepared.decode(response) {
        Ok(result)=>result,
        Err(error @ ClientError::Remote(_))=>{
            if matches!(&error,ClientError::Remote(remote) if matches!(remote.code.as_str(),"conversation.target_offline"|"conversation.files_target_unsupported")) {
                // These correlated business rejections are explicitly no-effect.
                if let Some(id)=call.pending_message_id() {owner.state.lock().map_err(|_|STALE)?.attempted.remove(id);}
                attempted.store(false,Ordering::Release);
            }
            return Err(error);
        }
        Err(error)=>return Err(error),
    };
    require_snapshot(owner,snapshot)?;
    commit_invocation(owner,snapshot,call,&result)?;
    connection.finish_success();
    Ok(json!({"owner_handle":owner.handle,"native_generation":owner.scope.current.generation,"epoch":owner.epoch,
        "verified_authentication":verified_authentication(snapshot.generation,&snapshot.session)?,"result":result}))
}
#[derive(Clone,Copy,PartialEq,Eq,Debug)]
enum ReadRecovery {SameAuthentication,RefreshAuthentication,Never}
fn read_recovery(error:&ClientError)->ReadRecovery {
    match error {
        ClientError::Local("remote.connection_failed"|"remote.request_send_failed"|"remote.response_receive_failed")=>ReadRecovery::SameAuthentication,
        _ if session_requires_authentication(error.code())=>ReadRecovery::RefreshAuthentication,
        _=>ReadRecovery::Never,
    }
}
fn ensure_authentication(owner:&Owner,deadline:Instant)->Result<AuthSnapshot> {
    match auth_snapshot(owner) {
        Ok(snapshot)=>Ok(snapshot),
        Err("server.account_login_required"|"remote.authentication_expired"|"remote.session_expired")=>{
            authenticate_for(owner,None,deadline,AuthenticationReason::Missing)?;auth_snapshot(owner)
        }
        Err(code)=>Err(code),
    }
}
fn read_once_recover<T>(owner:&Owner,deadline:Instant,mut task:impl FnMut(&AuthSnapshot)->std::result::Result<T,ClientError>)->Result<T> {
    let snapshot=ensure_authentication(owner,deadline)?;
    bounded_read_recovery(snapshot,deadline,Instant::now,|snapshot|task(snapshot),|snapshot,recovery| {
        // The failed lease has already been dropped without finish_success.
        // A wire fault must not cancel another lane's admitted mutation.
        if recovery==ReadRecovery::RefreshAuthentication {
            authenticate_for(owner,None,deadline,AuthenticationReason::ReplaceGeneration(snapshot.generation))?;Ok(auth_snapshot(owner)?)
        }
        else {require_snapshot(owner,snapshot)?;Ok(snapshot.clone())}
    }).map_err(|error|remote_code(&error))
}
fn bounded_read_recovery<S,T>(mut snapshot:S,deadline:Instant,mut now:impl FnMut()->Instant,
    mut task:impl FnMut(&S)->std::result::Result<T,ClientError>,
    mut recover:impl FnMut(&S,ReadRecovery)->std::result::Result<S,ClientError>)->std::result::Result<T,ClientError> {
    for attempt in 0..2 {
        if now()>=deadline {return Err("remote.connection_failed".into());}
        match task(&snapshot) {
            Ok(value)=>return Ok(value),
            Err(error)=>{
                let recovery=read_recovery(&error);
                if attempt!=0 || recovery==ReadRecovery::Never || now()>=deadline {return Err(error);}
                snapshot=recover(&snapshot,recovery)?;
            }
        }
    }
    Err("remote.connection_failed".into())
}
fn invoke(owner: &Owner, call: &ConversationCall, attempted: &AtomicBool) -> Result<Value> {
    action_context(owner,call.action());
    let deadline=Instant::now()+Duration::from_secs(15);
    let mut last_attempt=None;
    let result=if call.mutation_id().is_some() {
        let snapshot=ensure_authentication(owner,deadline)?;
        last_attempt=Some((snapshot.generation,snapshot.session.clone()));
        diagnostic_client("native_wire",||invoke_once(owner,&snapshot,call,attempted,deadline)).map_err(|error|remote_code(&error))
    } else {read_once_recover(owner,deadline,|snapshot| {
        last_attempt=Some((snapshot.generation,snapshot.session.clone()));
        diagnostic_client("native_wire",||invoke_once(owner,snapshot,call,attempted,deadline))
    })};
    if let (Err(code),Some((generation,session)))=(&result,last_attempt) {
        invalidate_read_observation(owner,generation,&session,code);
    }
    result
}
fn invalidate_read_observation(owner:&Owner,generation:u64,session:&RemoteAuthenticatedSession,code:&str) {
    if invalidates_read_observation(code) {
        if let Ok(mut state)=owner.state.lock() {
            if state.authentication_generation==generation && state.authentication.as_ref().is_some_and(|auth|&auth.session==session) {
                state.maintenance_read_ready=false;
            }
        }
    }
}
fn invalidates_read_observation(code:&str)->bool {
    matches!(code,"remote.connection_failed"|"remote.request_send_failed"|"remote.response_receive_failed"|
        "remote.response_invalid"|"remote.response_binding_invalid"|"remote.idempotency_response_invalid"|
        "remote.capability_response_invalid"|"remote.capability_response_binding_invalid"|"server.client_response_invalid"|
        "remote.tls_rejected"|"remote.authentication_rejected"|"remote.authentication_result_invalid"|
        "remote.authentication_binding_invalid"|"remote.authentication_expired"|"remote.session_expired"|
        "remote.member_card_invalid"|"remote.member_card_binding_invalid"|"server.policy_generation_changed"|
        "server.membership_required"|"server.client_owner_stale"|"identity.authenticated_scope_mismatch")
}
fn maintain_workspace(owner:&Owner)->Result<Value> {
    action_context(owner,KEEPALIVE_OPERATION);
    let deadline=Instant::now()+Duration::from_secs(15);
    read_once_recover(owner,deadline,|snapshot|diagnostic_client("native_wire",|| {
        if !snapshot.session.granted_capabilities.iter().any(|cap|cap=="workspace.read") {return Err("remote.capability_forbidden".into());}
        let request=keepalive_request(&snapshot.session,unix_time_ms()?)?;
        operation_context(owner,snapshot,KEEPALIVE_OPERATION,&request,false);
        let mut lease=control_lease(owner,snapshot,ControlLane::Control,deadline)?;
        require_snapshot(owner,snapshot)?;
        operation_context(owner,snapshot,KEEPALIVE_OPERATION,&request,true);
        let response=exchange(&mut lease,RemoteWireRequest::Session {request:Box::new(request.clone())})?;
        keepalive_result(&request,response,&snapshot.session)?;
        require_snapshot(owner,snapshot)?;lease.finish_success();
        Ok(json!({"owner_handle":owner.handle,"native_generation":owner.scope.current.generation,"epoch":owner.epoch,
            "verified_authentication":verified_authentication(snapshot.generation,&snapshot.session)?,"result":{}}))
    }))
}

pub(crate) fn dispatch(host: u64, request: Request, account_secret: &[u8], join_secret: &[u8], attempted: &AtomicBool) -> Result<Value> {
    if !matches!(&request, Request::ConnectPassword {..} | Request::JoinSubmit {..}) && (!account_secret.is_empty() || !join_secret.is_empty()) { return Err(INVALID); }
    match request {
        Request::Close {owner_handle,epoch} => {
            let owner = select(host,&owner_handle,epoch,None)?;
            let mut owners = owners().lock().map_err(|_| STALE)?;
            owner.active.store(false,Ordering::Release);
            owner.pool.clear();
            if owners.get(&host).is_some_and(|active| Arc::ptr_eq(active,&owner)) { owners.remove(&host); }
            Ok(json!({"owner_handle":owner_handle,"epoch":epoch,"closed":true}))
        }
        Request::JoinPrepare {current,invitation_code,locator} => {
            let scope = capture(host,&current)?;
            let WorkspaceInvitation::Server {server_license} = decode_invitation_code(&invitation_code).map_err(|_| "server.invitation_invalid")? else { return Err("server.invitation_invalid"); };
            verify_server_license(&server_license,unix_time_ms()?).map_err(|_| "server.invitation_invalid")?;
            let owner = install(host,scope,fresh_state(server_license,locator))?;
            let mut state = owner.state.lock().map_err(|_| STALE)?.clone();
            let mut connection = connect(&state)?;
            owner.check()?;
            let response = exchange(&mut connection,RemoteWireRequest::RegistrationPolicyGet {request:Box::new(RemoteRegistrationPolicyGet {
                server_id:state.license.claims.server_id.clone(),workspace_id:state.license.claims.workspace_id.clone()})}).map_err(|error| remote_code(&error))?;
            owner.check()?;
            let RemoteWireResponse::RegistrationPolicy {policy} = response else { return Err("server.registration_policy_unavailable"); };
            policy.validate().map_err(|_| "server.registration_policy_unavailable")?;
            if policy.workspace_id != state.license.claims.workspace_id { return Err("remote.authentication_binding_invalid"); }
            let mut safe = owner.public(&state); safe["registration_policy"] = json!(policy);
            state.policy = Some(*policy);
            owner.state.lock().map_err(|_|STALE)?.policy=state.policy;
            Ok(safe)
        }
        Request::Restore {current,server_id,workspace_id} => {
            let scope = capture(host,&current)?;
            let state=saved_member_state(&scope,&server_id,&workspace_id)?;
            let owner = install(host,scope,state)?;
            authenticate(&owner,None,Instant::now()+Duration::from_secs(15))
        }
        Request::ConnectPassword {current,owner_handle,epoch,account_name} => {
            if !join_secret.is_empty() { return Err(INVALID); }
            let owner = select(host,&owner_handle,epoch,Some(&current))?;
            let auth = ServerAccountAuthentication::Password {account_name,password:password(account_secret)?};
            auth.validate().map_err(|_| INVALID)?;
            authenticate(&owner,Some(auth),Instant::now()+Duration::from_secs(15))
        }
        Request::ConnectRefresh {current,owner_handle,epoch} => {
            let owner = select(host,&owner_handle,epoch,Some(&current))?;
            authenticate_for(&owner,None,Instant::now()+Duration::from_secs(15),AuthenticationReason::RefreshPrepared)
        }
        Request::RegistrationStatus {current,owner_handle,epoch} => {
            let owner = select(host,&owner_handle,epoch,Some(&current))?;
            authenticate(&owner,None,Instant::now()+Duration::from_secs(15))
        }
        Request::Invoke {current,owner_handle,epoch,call} => {
            let owner = select(host,&owner_handle,epoch,Some(&current))?;
            invoke(&owner,&call,attempted)
        }
        Request::GuestInvoke {current,owner_handle,epoch,call} => {
            let owner = select(host,&owner_handle,epoch,Some(&current))?;
            guest::invoke(&owner,&call,attempted)
        }
        Request::GuestMediaDownload {current,owner_handle,epoch,message_id,part_id} => {
            let owner = select(host,&owner_handle,epoch,Some(&current))?;
            guest::download(&owner,&message_id,&part_id)
        }
        Request::Keepalive {current,owner_handle,epoch}=>{
            let owner=select(host,&owner_handle,epoch,Some(&current))?;
            maintain_workspace(&owner)
        }
        Request::MediaDownload {current,owner_handle,epoch,binding}=>{
            let owner=select(host,&owner_handle,epoch,Some(&current))?;
            media::download(&owner,binding)
        }
        Request::MediaUpload {current,owner_handle,epoch,binding,selected_image}=>{
            let owner=select(host,&owner_handle,epoch,Some(&current))?;
            media::upload(&owner,binding,selected_image)
        }
        Request::FileDownload {current,owner_handle,epoch,binding}=>{
            let owner=select(host,&owner_handle,epoch,Some(&current))?;
            media::file_download(&owner,binding)
        }
        Request::FileUpload {current,owner_handle,epoch,binding}=>{
            let owner=select(host,&owner_handle,epoch,Some(&current))?;
            media::file_upload(&owner,binding)
        }
        Request::JoinSubmit {current,owner_handle,epoch,nickname,registration_policy_revision,registration_answers,account_name} => {
            let owner = select(host,&owner_handle,epoch,Some(&current))?;
            let input = RegistrationInput {nickname,registration_policy_revision,registration_answers,account_name};
            submit_registration(&owner,input,account_secret,join_secret,attempted)
        }
    }
}

fn submit_registration(owner: &Owner, input: RegistrationInput,
    account_secret: &[u8], join_secret: &[u8], attempted: &AtomicBool) -> Result<Value> {
    owner.check()?;
    let state=owner.state.lock().map_err(|_|STALE)?.clone();
    let policy = state.policy.as_ref().ok_or("server.registration_policy_required")?;
    if policy.revision != input.registration_policy_revision { return Err("server.registration_policy_required"); }
    if policy.password_required && join_secret.is_empty() { return Err("server.join_password_required"); }
    let account = ServerAccountRegistration {account_name:input.account_name.clone(),password:password(account_secret)?};
    account.validate().map_err(|_| INVALID)?;
    let application = crate::hosts().lock().map_err(|_| STALE)?.get_mut(&owner.host).ok_or(STALE)?
        .server_registration(&owner.scope,&state.license,&input).map_err(|_| "server.registration_application_invalid")?;
    let submission = RemoteRegistrationSubmit {application,account:Some(account),
        join_password:if join_secret.is_empty() {None} else {Some(password(join_secret)?)} };
    submission.validate().map_err(|_| INVALID)?;
    let mut connection = connect(&state)?;
    owner.check()?;
    begin_registration_attempt(owner,attempted)?;
    let response = exchange(&mut connection,RemoteWireRequest::RegistrationSubmit {submission:Box::new(submission)});
    finish_registration(owner,state,response,attempted)
}
fn begin_registration_attempt(owner:&Owner,attempted:&AtomicBool)->Result<()> {
    let mut live=owner.state.lock().map_err(|_|STALE)?;
    attempted.store(true,Ordering::Release);
    if live.registration_attempted {return Err("server.registration_effect_uncertain");}
    live.registration_attempted=true;
    Ok(())
}
fn release_registration_attempt(owner:&Owner,attempted:&AtomicBool)->Result<()> {
    local_publish(owner,|| {
        owner.state.lock().map_err(|_|STALE)?.registration_attempted=false;
        attempted.store(false,Ordering::Release);
        Ok(())
    })
}
fn finish_registration(owner:&Owner,mut state:State,response:std::result::Result<RemoteWireResponse,ClientError>,
    attempted:&AtomicBool)->Result<Value> {
    let response=match response {
        Ok(response)=>response,
        Err(error)=> {
            // Only this typed RegistrationSubmit reply proves no new application/account/grant committed.
            if matches!(&error,ClientError::Remote(error) if matches!(error.code.as_str(),
                "server.registration_policy_changed"|"server.join_password_rejected"|
                "server.account.credentials_rejected"|"server.account.name_unavailable")) {
                release_registration_attempt(owner,attempted)?;
            }
            return Err(remote_code(&error));
        }
    };
    owner.check()?;
    let RemoteWireResponse::RegistrationResult {result} = response else { return Err("server.registration_rejected"); };
    if result.status==ServerRegistrationApplicationStatus::Submitted && result.application_id.is_none()
        && result.retry_after_unix_ms.is_some() {
        if result.account_grant.is_some() {return Err("server.client_response_invalid");}
        release_registration_attempt(owner,attempted)?;
        let mut safe=owner.public(&state);
        safe["state"]=json!(result.status);safe["application_id"]=Value::Null;
        safe["retry_after_unix_ms"]=json!(result.retry_after_unix_ms);
        return Ok(safe);
    }
    state.application_id = result.application_id.clone();
    if let Some(grant) = &result.account_grant {
        persist_account_grant(&owner.binding(&state.license.claims.workspace_id),grant,result.application_id.as_deref(),unix_time_ms()?,&GuardedGrantStore(owner))?;
    }
    save_metadata(owner,&state)?;
    owner.state.lock().map_err(|_|STALE)?.application_id=state.application_id.clone();
    let mut safe = owner.public(&state);
    safe["state"]=json!(result.status); safe["application_id"]=json!(result.application_id);
    safe["retry_after_unix_ms"]=json!(result.retry_after_unix_ms);
    Ok(safe)
}

/// Secrets are separate, bounded, transient byte buffers, never request JSON.
pub(crate) unsafe fn call(host: u64, input: *const u8, input_len: usize,
    account: *const u8, account_len: usize, join: *const u8, join_len: usize,
    output: *mut *mut u8, output_len: *mut usize) -> i32 {
    if output.is_null() || output_len.is_null() { return 1; }
    unsafe { std::ptr::write(output,std::ptr::null_mut()); std::ptr::write(output_len,0); }
    let attempted = AtomicBool::new(false);
    DIAGNOSTICS.with(|rows|rows.borrow_mut().clear());
    DIAGNOSTIC_CONTEXT.with(|context|*context.borrow_mut()=None);
    let mut mutation_id = None;
    let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let input = unsafe {crate::input_bytes_with_limit(input,input_len,393_216)}.ok_or(INVALID)?;
        let request: Request = diagnostic("native_dto",||serde_json::from_slice(input).map_err(|_| INVALID))?;
        if let Request::Invoke {call,..} = &request {mutation_id=call.mutation_id().map(str::to_owned);}
        if let Request::GuestInvoke {call,..} = &request {mutation_id=call.mutation_id().map(str::to_owned);}
        let secret = |ptr: *const u8, len: usize, limit: usize| -> Result<zeroize::Zeroizing<Vec<u8>>> {
            if len == 0 { return Ok(zeroize::Zeroizing::new(Vec::new())); }
            if ptr.is_null() || len > limit { return Err(INVALID); }
            Ok(zeroize::Zeroizing::new(unsafe {std::slice::from_raw_parts(ptr,len)}.to_vec()))
        };
        let account=secret(account,account_len,512)?; let join=secret(join,join_len,1024)?;
        dispatch(host,request,&account,&join,&attempted)
    })).unwrap_or(Err("server.client_unavailable"));
    let mut envelope = match result {
        Ok(result) => json!({"ok":true,"result":result}),
        Err(code) => {
            let mut error=json!({"ok":false,"error":code,"effect":if attempted.load(Ordering::Acquire) {"unknown"} else {"no_effect"}});
            if let Some(id)=mutation_id {error["mutation_id"]=json!(id);} error
        }
    };
    DIAGNOSTICS.with(|rows| {envelope["diagnostics"]=json!(std::mem::take(&mut *rows.borrow_mut()));});
    let Ok(bytes)=serde_json::to_vec(&envelope) else {return 1;};
    if bytes.len()>1_048_576 {return 1;}
    let bytes=bytes.into_boxed_slice(); let len=bytes.len();
    unsafe {std::ptr::write(output,Box::into_raw(bytes) as *mut u8);std::ptr::write(output_len,len);}
    0
}
