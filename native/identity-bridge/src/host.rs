use std::fs::{self, File, OpenOptions};
use std::collections::BTreeMap;
use std::io::{Read, Seek, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Deserializer};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use yichen_identity::*;
use zeroize::Zeroizing;
use zip::HasZipMetadata;

use crate::resume::{self, Binding, ClockStamp};
use crate::workspace_proof;
use crate::appearance_transfer::{CapturedAppearanceSession, CapturedAppearanceTask, NativeAppearanceScope, PreparedAppearanceControl};
use crate::appearance_upload::{CapturedEndpoint, RemoteAddress, UploadLease, UploadMaterial, UploadRequest};
use crate::appearance_publication_owner::AppearancePublicationOwner;
use yichen_contracts::{PdiSoftwareSourceRefV1, PersonalAppearanceTransferBinding, RemoteAuthenticatedSession,
    TransferEnqueueRequest, TransferManagementRequest as AppearanceAction};
use yichen_android_resume_vault::MobileResumeVault;
use crate::xingshi_archive::{self, ArchiveInput, ArchiveAttestation, CurrentBinding, NamespaceInput, NamespaceCertificate};
use crate::migration_container::{self, PrivateMigrationStorage, SealedNativeExport, VerifiedNativeImport};
use crate::migration_package::{MaterialDescriptor, PackageBudget, PreparedMaterial};

#[path = "appearance_publication_host.rs"]
mod appearance_publication_host;
#[path = "server_member_host.rs"]
mod server_member_host;
#[path = "conversation_media_host.rs"]
mod conversation_media_host;

pub type Result<T> = std::result::Result<T, String>;
pub type Persistence = Box<dyn FnOnce(Option<&ExternalCoreAdminCredentialState>, &ExternalCoreAdminCredentialState) -> std::result::Result<(), GovernanceCredentialError>>;

pub struct Passphrase(SecretInput);
impl<'de> Deserialize<'de> for Passphrase {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        let text = String::deserialize(deserializer)?;
        SecretInput::from_utf8(text).map(Self).map_err(|_| serde::de::Error::custom("identity.password_invalid"))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Configuration {
    pub root: PathBuf,
    pub hardware_fingerprint: String,
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Request {
    MediaPayloadCache { current: CurrentBinding, command: crate::media_payload_cache::Command },
    Status,
    Create { account_name: String, display_name: String, password: Passphrase, device_name: String, device_type: DeviceType },
    Import { package_bytes: Vec<u8>, account_name: String, password: Passphrase, device_name: String, device_type: DeviceType },
    Unlock { account_name: String, password: Passphrase },
    ConfirmBackup { formal_person_id: String },
    Lock,
    ForgetBootstrapPassword,
    CredentialsLoad { states: Vec<ExternalCoreAdminCredentialState>, bound_person_id: String },
    RegisterCredential { voter_person_id: String, password: Option<Passphrase> },
    IssueReceipt { voter_person_id: String, password: Passphrase, proposal_id: String, proposal_hash: String, purpose: ReauthPurpose, decision: GovernanceVoteDecision },
    VerifyReceipt { receipt: ReauthReceipt, voter_person_id: String, proposal_id: String, proposal_hash: String, purpose: ReauthPurpose, decision: GovernanceVoteDecision, now_unix_ms: Option<u64> },
    Authorize { generation: u64, auth_session_id: String, formal_person_id: String, workspace_database_key: String },
    SignXingshiArchive { current: CurrentBinding, receipt: ReauthReceipt, input: ArchiveInput, #[serde(default)] namespace_certificate: Option<NamespaceCertificate> },
    VerifyXingshiArchive { attestation: ArchiveAttestation },
    PrepareXingshiNamespace { current: CurrentBinding, receipt: ReauthReceipt, input: NamespaceInput },
    VerifyXingshiNamespace { certificate: NamespaceCertificate },
    AuthorizeXingshiNamespace { current: CurrentBinding, certificate: NamespaceCertificate, data_workspace_id: String, data_source_scope_id: String, action: String },
    SealXingshiMigrationContainer { current: CurrentBinding, receipt: ReauthReceipt, operation_id: String, proposal_hash: String, input_path: PathBuf, input_sha256: String },
    OpenXingshiMigrationContainer { current: CurrentBinding, receipt: ReauthReceipt, operation_id: String, proposal_hash: String, input_path: PathBuf, input_sha256: String, authorization_proposal: Value },
    ReleaseXingshiMigrationContainer { current: CurrentBinding, operation_id: String },
    RememberLogin { duration_days: u32 },
    ResumeLogin,
    RememberLoginStatus,
    ForgetRememberedLogin,
    WorkspacePublicCredential { current: CurrentBinding, #[serde(default)] peer_handle: Option<String>, #[serde(default)] hello: Option<workspace_proof::Hello>, #[serde(default)] client_version: Option<String> },
    WorkspaceVerifyPeer { current: CurrentBinding, peer: workspace_proof::PeerInput },
    WorkspaceAuthorizePeer { current: CurrentBinding, peer_handle: String },
    WorkspaceSessionContract { current: CurrentBinding, peer_handle: String },
    WorkspaceChallengeProof { current: CurrentBinding, peer_handle: String, hello: workspace_proof::Hello, challenge: workspace_proof::Challenge },
    PixelAppearanceVersion { current: CurrentBinding, manifest_json: String },
    AppearanceControlCapturePrivate { current: CurrentBinding, owner_session_handle: String, peer_handle: String,
        credential_binding: String, session: RemoteAuthenticatedSession },
    AppearanceControlAuthorizePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String },
    AppearanceControlRetirePrivate { owner_session_handle: String, session_capture_handle: String, target: AppearanceControlRetireTarget },
    AppearanceControlTaskCapturePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String,
        binding: PersonalAppearanceTransferBinding, enqueue: TransferEnqueueRequest },
    AppearanceControlPreparePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String,
        task_handle: String, action: AppearanceAction },
    AppearanceControlDecodePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String,
        task_handle: String, prepared_handle: String, response_data: Value },
    AppearanceMetadataValidatePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String,
        expected_source_ref: PdiSoftwareSourceRefV1, expected_content_version: String, manifest_json: String },
    AppearanceTransportCapturePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String,
        transport_epoch: u64, remote_address: RemoteAddress },
    AppearanceTransportRetirePrivate { owner_session_handle: String, session_capture_handle: String, transport_epoch: u64 },
    AppearancePublicationCapturePrivate { current: CurrentBinding, owner_session_handle: String,
        session_capture_handle: String, manifest_json: String },
    AppearancePublicationPreparePrivate { current: CurrentBinding, owner_session_handle: String,
        session_capture_handle: String, publication_handle: String, action: AppearancePublicationAction },
    AppearancePublicationDecodePrivate { current: CurrentBinding, owner_session_handle: String,
        session_capture_handle: String, publication_handle: String, request_id: String, response_data: Value },
    AppearancePublicationAssetPrivate { current: CurrentBinding, owner_session_handle: String,
        session_capture_handle: String, publication_handle: String, asset_id: String },
    AppearancePublicationNextPrivate { current: CurrentBinding, owner_session_handle: String,
        session_capture_handle: String, publication_handle: String, task_handle: String },
    AppearanceRecoveryPreparePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String },
    AppearanceRecoveryDecodePrivate { current: CurrentBinding, owner_session_handle: String, session_capture_handle: String,
        prepared_handle: String, response_data: Value },
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum AppearancePublicationAction {
    Probe {},
    Part { index: usize },
    Commit {},
    RetirePrepared { request_id: String },
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum AppearanceControlRetireTarget {
    Session {},
    Task { task_handle: String },
    Prepared { task_handle: String, prepared_handle: String },
}

// One private PDI owner, four original default binary-stream task slots, one
// prepared request per task. These are bounded correlation materials, not jobs.
const APPEARANCE_TASK_SLOTS: usize = 4;
struct AppearanceControlSlot {
    owner_session_handle: String,
    session_capture_handle: String,
    captured: CapturedAppearanceSession,
    tasks: BTreeMap<String, AppearanceTaskSlot>,
    endpoint: Option<CapturedEndpoint>,
    transport_epoch: Option<u64>,
    publication: Option<(String, AppearancePublicationOwner)>,
    media: BTreeMap<String, crate::conversation_media_client::Task>,
}
struct AppearanceTaskSlot {
    captured: CapturedAppearanceTask,
    prepared: Option<AppearancePreparedSlot>,
    upload: UploadMaterial,
    completion_observation_only: bool,
    publication_handle: Option<String>,
}
struct AppearancePreparedSlot {
    handle: String,
    control: PreparedAppearanceControl,
    decoded: bool,
    decoded_response: Option<yichen_contracts::TransferManagementResponse>,
}

fn appearance_handle(value: &str) -> Result<()> {
    if value.is_empty() || value.len() > 256 || value.chars().any(|ch| ch.is_control() || ch.is_whitespace()) {
        return Err("workspace.request_invalid".to_owned());
    }
    Ok(())
}

struct Session {
    root_identity: UnlockedFormalIdentity,
    device: RegisteredDevice,
    profile: IdentityLocalProfile,
    backup_required: bool,
    session_id: String,
    pending_bootstrap_password: Option<SecretInput>,
    password_verified_at: Option<ClockStamp>,
    resumed: Option<Binding>,
    authenticated_package_sha256: String,
}

struct SessionProjection<'a> {
    identity: &'a PersonIdentity,
    device: &'a RegisteredDevice,
    profile: &'a IdentityLocalProfile,
    backup_required: bool,
    session_id: &'a str,
    resumed: bool,
}

impl Session {
    fn projection(&self) -> SessionProjection<'_> {
        SessionProjection {
            identity: self.root_identity.identity(), device: &self.device, profile: &self.profile,
            backup_required: self.backup_required, session_id: &self.session_id,
            resumed: self.resumed.is_some(),
        }
    }
}

// Durable registration may survive a failed cleanup; its keys are not a published session.
struct PreparedSession {
    session: Session,
    generation: u64,
    snapshot: Value,
    remembered_login: Value,
}

enum MigrationArtifacts { Export(SealedNativeExport), Import(VerifiedNativeImport) }
struct MigrationSlot { operation_id: String, generation: u64, auth_session_id: String, artifacts: MigrationArtifacts }
impl MigrationSlot {
    fn cleanup(self) -> Result<()> {
        match self.artifacts {
            MigrationArtifacts::Export(guard)=>guard.cleanup(),
            MigrationArtifacts::Import(guard)=>guard.cleanup(),
        }.map_err(str::to_owned)
    }
}

const SIGNED_ARCHIVE_BYTES: u64 = 512 * 1024 * 1024;
const MIGRATION_MATERIAL_NAME: &str = "Android SQLite signed archive";
const MIGRATION_MATERIAL_OWNER: &str = "xingshi.android.sqlite";
const MIGRATION_GUIDE: &[u8] = b"# Android cognition migration\n\nThis material is the original signed Android cognition archive. Identity, channels and permissions are not replacement data. Native verification is not a completed database restore.\n";
fn migration_budget() -> PackageBudget {
    PackageBudget {archive_bytes:SIGNED_ARCHIVE_BYTES+65_536,material_bytes:SIGNED_ARCHIVE_BYTES,
        materials:64,inventory_bytes:16_384,guide_bytes:16_384}
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SignedArchiveMetadata {format:String,version:u32,attestation:ArchiveAttestation}

pub struct Host {
    identities: PathBuf,
    workspaces: PathBuf,
    hardware_fingerprint: String,
    store: Arc<dyn ProtectedSecretStore>,
    session: Option<Session>,
    generation: u64,
    credentials: Option<GovernanceCredentialHost>,
    bound_person_id: Option<String>,
    resume_vault: Option<Arc<MobileResumeVault>>,
    remembered_login: Value,
    migration_slot: Option<MigrationSlot>,
    workspace_peers: BTreeMap<String, workspace_proof::VerifiedPeer>,
    workspace_challenges: BTreeMap<String, u64>,
    appearance_control: Option<AppearanceControlSlot>,
    server_account_store: Option<Arc<crate::ServerAccountGrantStore>>,
    appearance_recovery: Option<appearance_publication_host::ReadonlyAppearanceArchive>,
}

pub fn now_ms() -> Result<u64> {
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map_err(|_| "identity.clock_unavailable")?;
    u64::try_from(now.as_millis()).map_err(|_| "identity.clock_unavailable".to_owned())
}

fn hex(bytes: &[u8]) -> String { bytes.iter().map(|b| format!("{b:02x}")).collect() }
fn random_id() -> Result<String> {
    IdentityCrypto::new().random_identifier::<16>().map(|v| hex(&v)).map_err(|_| "identity.random_unavailable".to_owned())
}
fn package_error(error: IdentityPackageError) -> String { format!("identity.package.{:?}", error.kind()) }
fn device_error(error: DeviceRegistrationError) -> String { format!("identity.device.{:?}", error.kind()) }
fn profile_error(error: IdentityProfileError) -> String { format!("identity.profile.{:?}", error.kind()) }
fn registry_error(error: LocalIdentityRegistryError) -> String { format!("identity.registry.{:?}", error.kind()) }
fn credential_error(error: GovernanceCredentialError) -> String { format!("governance_credential.{:?}", error.kind()) }

fn remove_pending_package(path: &Path) -> Result<()> {
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(_) => Err("identity.provisioning_rollback_failed".to_owned()),
    }
}

pub fn native_device_principal_id(formal_person_id: &str, device_id: &str) -> Result<String> {
    if formal_person_id.is_empty() || device_id.is_empty() || formal_person_id.chars().any(char::is_control) || device_id.chars().any(char::is_control) {
        return Err("identity.native_principal_invalid".to_owned());
    }
    let mut digest = Sha256::new();
    digest.update(b"yichen.native-device-principal.v1\0");
    digest.update(formal_person_id.as_bytes());
    digest.update(b"\0");
    digest.update(device_id.as_bytes());
    Ok(format!("{:x}", digest.finalize()))
}

impl Host {
    pub fn new(config: Configuration, store: Arc<dyn ProtectedSecretStore>) -> Result<Self> {
        if !config.root.is_absolute() || config.hardware_fingerprint.len() != 64 || !config.hardware_fingerprint.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
            return Err("identity.configuration_invalid".to_owned());
        }
        fs::create_dir_all(&config.root).map_err(|_| "identity.root_unavailable")?;
        let root = config.root.canonicalize().map_err(|_| "identity.root_unavailable")?;
        let identities = root.join("Identities");
        let workspaces = root.join("Workspaces");
        fs::create_dir_all(&identities).map_err(|_| "identity.root_unavailable")?;
        fs::create_dir_all(&workspaces).map_err(|_| "identity.root_unavailable")?;
        for path in [&identities, &workspaces] {
            if fs::symlink_metadata(path).map_err(|_| "identity.root_unavailable")?.file_type().is_symlink() || !path.canonicalize().map_err(|_| "identity.root_unavailable")?.starts_with(&root) {
                return Err("identity.root_invalid".to_owned());
            }
        }
        let host = Self { identities, workspaces, hardware_fingerprint: config.hardware_fingerprint, store, session: None, generation: 1, credentials: None, bound_person_id: None, resume_vault:None, remembered_login:resume::state("unavailable",Some("identity.resume.keystore_unavailable"),json!({"provider":"android_keystore","available":false,"security_level":null,"hardware_backed":false})),migration_slot:None,workspace_peers:BTreeMap::new(),workspace_challenges:BTreeMap::new(),appearance_control:None,server_account_store:None,appearance_recovery:None };
        host.registry()?.load().map_err(registry_error)?;
        Ok(host)
    }

    fn registry(&self) -> Result<LocalIdentityRegistryService> {
        LocalIdentityRegistryService::new(&self.identities).map_err(registry_error)
    }

    fn require_locked(&self) -> Result<()> {
        if self.session.is_some() { Err("identity.session_active".to_owned()) } else { Ok(()) }
    }

    fn authenticated(&self) -> Result<&Session> {
        self.session.as_ref().filter(|s| !s.backup_required).ok_or_else(|| "identity.authenticated_scope_unavailable".to_owned())
    }

    fn require_bound(&self, person_id: &str) -> Result<&GovernanceCredentialHost> {
        self.authenticated()?;
        if self.bound_person_id.as_deref() != Some(person_id) { return Err("governance_credential.bound_self_required".to_owned()); }
        self.credentials.as_ref().ok_or_else(|| "governance_credential.host_unavailable".to_owned())
    }

    pub(crate) fn governance<R: yichen_android_governance_core::Repository>(
        &mut self, request: yichen_android_governance_core::GovernanceRequest, repository: &mut R,
    ) -> Result<Value> {
        self.refresh_resumed_session()?;
        let session = self.authenticated()?;
        let authority = yichen_android_governance_core::Authority {
            binding: yichen_android_governance_core::AuthenticatedBinding {
                formal_person_id: session.root_identity.identity().person_id().as_str().to_owned(),
                native_principal_id: native_device_principal_id(
                    session.root_identity.identity().person_id().as_str(), session.device.license().device_id().as_str(),
                )?,
                workspace_id: session.profile.workspace_database_key().to_owned(),
            },
            bound_person_id: self.bound_person_id.as_deref(),
            credentials: self.credentials.as_ref(),
        };
        yichen_android_governance_core::execute(authority, repository, request)
            .map_err(|error| error.diagnostic_code().to_owned())
    }

    fn next_generation(&self) -> Result<u64> {
        self.generation.checked_add(1).ok_or_else(|| "identity.generation_exhausted".to_owned())
    }

    fn advance(&mut self) -> Result<()> {
        self.generation = self.next_generation()?;
        Ok(())
    }

    fn publish_session(&mut self, prepared: PreparedSession) -> Value {
        self.reset_workspace_materials();
        self.generation = prepared.generation;
        self.remembered_login = prepared.remembered_login;
        self.session = Some(prepared.session);
        prepared.snapshot
    }

    fn reset_workspace_materials(&mut self) {
        self.workspace_peers.clear();
        self.workspace_challenges.clear();
        self.appearance_control = None;
        self.appearance_recovery = None;
    }

    fn retire_appearance_peer(&mut self, peer_handle: &str) {
        if self.appearance_control.as_ref().is_some_and(|slot| slot.captured.peer_handle() == peer_handle) {
            self.retire_appearance_into_readonly();
        }
    }

    fn appearance_scope<'a>(&'a self, peer_handle: &'a str) -> Result<NativeAppearanceScope<'a>> {
        let s = self.authenticated()?;
        let peer = self.workspace_peers.get(peer_handle).ok_or("workspace.peer_handle_stale")?;
        Ok(NativeAppearanceScope { generation: self.generation, auth_session_id: &s.session_id,
            identity: s.root_identity.identity(), device: s.device.license(), profile: &s.profile, peer_handle, peer })
    }

    fn appearance_slot(&self, owner: &str, capture: &str) -> Result<&AppearanceControlSlot> {
        appearance_handle(owner)?; appearance_handle(capture)?;
        let slot = self.appearance_control.as_ref().ok_or("workspace.appearance_session_stale")?;
        if slot.session_capture_handle != capture { return Err("workspace.appearance_session_stale".to_owned()); }
        if slot.owner_session_handle != owner { return Err("workspace.source_mismatch".to_owned()); }
        Ok(slot)
    }

    fn authorize_appearance_capture(&self, current: &CurrentBinding, owner: &str, capture: &str, now: u64)
        -> Result<CapturedAppearanceSession> {
        self.verify_current_binding(current)?;
        let slot = self.appearance_slot(owner, capture)?;
        slot.captured.revalidate(self.appearance_scope(slot.captured.peer_handle())?, now).map_err(str::to_owned)
    }

    fn appearance_handle_in_use(&self, handle: &str) -> bool {
        self.appearance_control.as_ref().is_some_and(|slot| slot.session_capture_handle == handle || slot.tasks.contains_key(handle)
            || slot.tasks.values().any(|task| task.prepared.as_ref().is_some_and(|prepared| prepared.handle == handle)))
    }

    fn retire_appearance_control(&mut self, owner: &str, capture: &str, target: AppearanceControlRetireTarget) -> Result<Value> {
        appearance_handle(owner)?; appearance_handle(capture)?;
        match &target {
            AppearanceControlRetireTarget::Session {} => {}
            AppearanceControlRetireTarget::Task { task_handle } => appearance_handle(task_handle)?,
            AppearanceControlRetireTarget::Prepared { task_handle, prepared_handle } => {
                appearance_handle(task_handle)?; appearance_handle(prepared_handle)?;
            }
        }
        if let Some(slot) = self.appearance_control.as_ref() {
            let known_target = match &target {
                AppearanceControlRetireTarget::Session {} => false,
                AppearanceControlRetireTarget::Task { task_handle } => slot.tasks.contains_key(task_handle),
                AppearanceControlRetireTarget::Prepared { task_handle, prepared_handle } => slot.tasks.contains_key(task_handle)
                    || slot.tasks.values().any(|task| task.prepared.as_ref().is_some_and(|prepared| prepared.handle == *prepared_handle)),
            };
            if slot.session_capture_handle == capture {
                if slot.owner_session_handle != owner { return Err("workspace.source_mismatch".to_owned()); }
            } else if known_target { return Err("workspace.source_mismatch".to_owned()); }
            else { return Ok(json!({"native_generation":self.generation,"retired":true})); }
        } else { return Ok(json!({"native_generation":self.generation,"retired":true})); }
        match target {
            AppearanceControlRetireTarget::Session {} => self.retire_appearance_into_readonly(),
            AppearanceControlRetireTarget::Task { task_handle } => {
                self.appearance_control.as_mut().expect("checked capture").tasks.remove(&task_handle);
            }
            AppearanceControlRetireTarget::Prepared { task_handle, prepared_handle } => {
                let slot = self.appearance_control.as_mut().expect("checked capture");
                let exact = slot.tasks.get(&task_handle).and_then(|task| task.prepared.as_ref())
                    .is_some_and(|prepared| prepared.handle == prepared_handle);
                if exact { slot.tasks.get_mut(&task_handle).expect("checked task").prepared = None; }
                else if slot.tasks.values().any(|task| task.prepared.as_ref().is_some_and(|prepared| prepared.handle == prepared_handle)) {
                    return Err("workspace.source_mismatch".to_owned());
                }
            }
        }
        Ok(json!({"native_generation":self.generation,"retired":true}))
    }

    fn capture_appearance_transport(&mut self, current: &CurrentBinding, owner: &str, capture: &str,
        epoch: u64, address: RemoteAddress) -> Result<Value> {
        let captured = self.authorize_appearance_capture(current, owner, capture, now_ms()?)?;
        let slot = self.appearance_slot(owner, capture)?;
        if let Some(previous) = slot.transport_epoch {
            if epoch <= previous {
                if epoch == previous {
                    if let Some(endpoint) = slot.endpoint.as_ref() {
                        if endpoint.data.address == address {
                            endpoint.check_peer(self.workspace_peers.get(captured.peer_handle()).ok_or("workspace.peer_handle_stale")?)?;
                            return Ok(json!({"native_generation":self.generation,"transport_epoch":epoch,"captured":true}));
                        }
                    }
                }
                return Err("workspace.appearance_transport_stale".to_owned());
            }
        }
        let endpoint = CapturedEndpoint::new(epoch, address,
            self.workspace_peers.get(captured.peer_handle()).ok_or("workspace.peer_handle_stale")?)?;
        self.authorize_appearance_capture(current, owner, capture, now_ms()?)?;
        let slot = self.appearance_control.as_mut().expect("authorized capture");
        slot.endpoint = Some(endpoint);
        slot.transport_epoch = Some(epoch);
        Ok(json!({"native_generation":self.generation,"transport_epoch":epoch,"captured":true}))
    }

    fn retire_appearance_transport(&mut self, owner: &str, capture: &str, epoch: u64) -> Result<Value> {
        appearance_handle(owner)?; appearance_handle(capture)?;
        if let Some(slot) = self.appearance_control.as_mut() {
            if slot.session_capture_handle == capture {
                if slot.owner_session_handle != owner { return Err("workspace.source_mismatch".to_owned()); }
                if slot.transport_epoch == Some(epoch) { slot.endpoint = None; }
            }
        }
        Ok(json!({"native_generation":self.generation,"retired":true}))
    }

    pub(crate) fn begin_appearance_upload(&mut self, request: &UploadRequest, length: usize, sha256: &str) -> Result<UploadLease> {
        self.refresh_resumed_session()?;
        appearance_handle(&request.task_handle)?;
        // The sealed native scope, including its peer pin, fences before endpoint checks.
        let captured = self.authorize_appearance_capture(&request.current, &request.owner_session_handle,
            &request.session_capture_handle, now_ms()?)?;
        let slot = self.appearance_slot(&request.owner_session_handle, &request.session_capture_handle)?;
        let endpoint = slot.endpoint.as_ref().ok_or("workspace.appearance_transport_stale")?;
        if slot.transport_epoch != Some(request.transport_epoch) || endpoint.data.epoch != request.transport_epoch {
            return Err("workspace.appearance_transport_stale".to_owned());
        }
        endpoint.check_peer(self.workspace_peers.get(captured.peer_handle()).ok_or("workspace.peer_handle_stale")?)?;
        let endpoint = endpoint.data.clone();
        let task = self.appearance_control.as_mut().expect("authorized capture").tasks.get_mut(&request.task_handle)
            .ok_or("workspace.appearance_task_stale")?;
        // The publication driver retains its strictly decoded final range page
        // for the next original Task step. Unsent/unknown controls still block.
        if task.prepared.as_ref().is_some_and(|prepared| !prepared.decoded ||
            !matches!((prepared.control.action(),prepared.decoded_response.as_ref()),
                (AppearanceAction::VerifiedRanges {..},Some(yichen_contracts::TransferManagementResponse::VerifiedRanges {..})))) {
            return Err("workspace.appearance_prepared_busy".to_owned());
        }
        if length as u64 != task.captured.binding().asset.byte_length || sha256 != task.captured.binding().asset.sha256 {
            return Err("transfer.integrity".to_owned());
        }
        task.upload.begin(&task.captured, endpoint, now_ms()?)
    }

    pub(crate) fn checkpoint_appearance_upload(&mut self, request: &UploadRequest, lease: &UploadLease) -> Result<()> {
        self.refresh_resumed_session()?;
        let now = now_ms()?;
        let captured = self.authorize_appearance_capture(&request.current, &request.owner_session_handle,
            &request.session_capture_handle, now)?;
        let slot = self.appearance_slot(&request.owner_session_handle, &request.session_capture_handle)?;
        let endpoint = slot.endpoint.as_ref().ok_or("workspace.appearance_transport_stale")?;
        if slot.transport_epoch != Some(request.transport_epoch) || endpoint.data.epoch != request.transport_epoch
            || !Arc::ptr_eq(&endpoint.data, &lease.endpoint) {
            return Err("workspace.appearance_transport_stale".to_owned());
        }
        endpoint.check_peer(self.workspace_peers.get(captured.peer_handle()).ok_or("workspace.peer_handle_stale")?)?;
        let task = slot.tasks.get(&request.task_handle).ok_or("workspace.appearance_task_stale")?;
        if !task.captured.same_task(&lease.task) || !task.upload.matches(lease) {
            return Err("workspace.appearance_task_stale".to_owned());
        }
        lease.check(now)
    }

    pub(crate) fn complete_appearance_upload(&mut self, request: &UploadRequest, lease: &UploadLease,
        result: Result<String>) -> Result<Value> {
        let result = self.checkpoint_appearance_upload(request, lease).and_then(|()| result).and_then(|hash| {
            if hash == lease.task.binding().asset.sha256 { Ok(hash) } else { Err("transfer.integrity".to_owned()) }
        });
        // Only the original matching local material is settled; failed authority
        // cannot change a replacement session/task or issue a publication receipt.
        let mut observation=None;
        if let Some(slot) = self.appearance_control.as_mut().filter(|slot|
            slot.owner_session_handle == request.owner_session_handle && slot.session_capture_handle == request.session_capture_handle) {
            if let Some(task) = slot.tasks.get_mut(&request.task_handle) {
                if task.upload.matches(lease) {
                    if let Some((handle,publication))=slot.publication.as_mut() {
                        if task.publication_handle.as_deref()==Some(handle.as_str()) {
                            publication.observe_upload(&lease.task,lease.observation(),result.is_ok());
                            if result.is_ok() { observation=publication.observation("upload"); }
                        }
                    }
                }
                task.upload.finish(lease, result.is_ok());
            }
        }
        let hash = result.map_err(|code| lease.error(code))?;
        let mut value=json!({"native_generation":self.generation,"task_handle":request.task_handle,
            "transport_epoch":request.transport_epoch,"staged":true,"sha256":hash,
            "byte_length":lease.task.binding().asset.byte_length});
        if let Some(row)=observation { value["appearance_observation"]=row; }
        Ok(value)
    }

    fn verify_current_binding(&self, current: &CurrentBinding) -> Result<()> {
        let s = self.authenticated()?;
        if current.generation != self.generation || current.auth_session_id != s.session_id
            || current.formal_person_id != s.root_identity.identity().person_id().as_str()
            || current.workspace_database_key != s.profile.workspace_database_key() {
            return Err("identity.authenticated_scope_mismatch".to_owned());
        }
        Ok(())
    }

    fn verify_backup_receipt(&self, receipt: &ReauthReceipt, operation_id: &str, proposal_hash: &str,
                             purpose: ReauthPurpose) -> Result<()> {
        let voter = self.bound_person_id.as_deref().ok_or("governance_credential.bound_self_required")?;
        let host = self.require_bound(voter)?;
        let state = host.state(voter).map_err(credential_error)?.ok_or("governance_credential.NotRegistered")?;
        let proposal = xingshi_archive::proposal(operation_id, proposal_hash)?;
        if state.status() != GovernanceCredentialStatus::Ready || state.credential_revision() != receipt.credential_revision()
            || receipt.key_id() != host.key_id() || receipt.voter_person_id() != voter
            || receipt.proposal_id() != proposal || receipt.proposal_hash() != proposal_hash
            || receipt.purpose() != purpose || receipt.decision() != GovernanceVoteDecision::Yes {
            return Err("governance_credential.receipt_binding_mismatch".to_owned());
        }
        receipt.verify(&host.public_signing_key(), now_ms()?).map_err(credential_error)
    }

    pub fn bind_resume_vault(&mut self, vault: Arc<MobileResumeVault>) -> Result<()> {
        self.require_locked()?;
        if self.resume_vault.is_some() {return Err("identity.resume.vault_already_bound".to_owned());}
        self.resume_vault=Some(vault);
        self.inspect_resume_state();
        Ok(())
    }

    fn resume_clock(&self) -> Result<ClockStamp> {
        let [boot,wall,elapsed]=self.resume_vault.as_ref().ok_or("identity.resume.keystore_unavailable")?.clock()?;
        Ok(ClockStamp{boot,wall,elapsed})
    }

    fn package_bytes(&self,path:&Path)->Result<Vec<u8>> {
        let meta=fs::symlink_metadata(path).map_err(|_|"identity.package.IoFailure")?;
        if !meta.is_file() || meta.file_type().is_symlink() || meta.len()==0 || meta.len()>1_048_576 {
            return Err("identity.package.MalformedPackage".to_owned());
        }
        let bytes=fs::read(path).map_err(|_|"identity.package.IoFailure")?;
        if bytes.is_empty() || bytes.len()>1_048_576 {return Err("identity.package.PackageTooLarge".to_owned());}
        Ok(bytes)
    }

    fn clear_session(&mut self)->Result<()> {
        self.reset_workspace_materials();
        self.migration_slot=None;
        self.session=None;self.credentials=None;self.bound_person_id=None;self.advance()
    }

    fn failed_resume(&mut self,code:&str) {
        if code=="identity.resume.device_locked" {
            // A temporarily inaccessible protector is not a revoked or damaged grant.
            self.remembered_login["state"]=json!("temporarily_unavailable");
            self.remembered_login["reason_code"]=json!(code);
            return;
        }
        if code=="identity.resume.not_found" {
            let protection=self.resume_vault.as_ref().map(|v|v.protection()).unwrap_or(json!({"provider":"android_keystore","available":false,"security_level":null,"hardware_backed":false}));
            self.remembered_login=resume::state("disabled",None,protection);
            return;
        }
        let mut reason=code.to_owned();
        let mut state=if code=="identity.resume.expired" {"expired"} else if code=="identity.resume.clock_invalid" {"clock_invalid"} else {"unavailable"};
        let protection=self.resume_vault.as_ref().map(|v|v.protection()).unwrap_or(json!({"provider":"android_keystore","available":false,"security_level":null,"hardware_backed":false}));
        if let Some(vault)=self.resume_vault.as_ref() {
            if vault.revoke().is_err() {state="revocation_failed";reason="identity.resume.revocation_failed".to_owned();}
        }
        self.remembered_login=resume::state(state,Some(&reason),protection);
    }

    fn refresh_resumed_session(&mut self)->Result<()> {
        let Some(binding)=self.session.as_ref().and_then(|s|s.resumed.clone()) else {return Ok(());};
        let result:Result<()>=(|| {
            binding.validate_time(self.resume_clock()?)?;
            // This binding entered Session only after the original protected restore succeeded.
            self.resume_vault.as_ref().ok_or("identity.resume.keystore_unavailable")?.check_current(&binding.grant_id)
        })();
        if let Err(code)=result {
            if code=="identity.resume.device_locked" {return Err(code);}
            self.clear_session()?;self.failed_resume(&code);
        }
        Ok(())
    }

    fn inspect_resume_state(&mut self) {
        let Some(vault)=self.resume_vault.clone() else {return;};
        if let Some(binding)=self.session.as_ref().and_then(|s|s.resumed.as_ref()) {
            self.remembered_login=binding.state("active",vault.protection());
            return;
        }
        match vault.public_context() {
            Ok(context)=> {
                let result=serde_json::from_slice::<Binding>(&context).map_err(|_|"identity.resume.binding_invalid".to_owned())
                    .and_then(|binding| {binding.validate_time(self.resume_clock()?)?;Ok(binding)});
                match result {
                    Ok(binding)=> {
                        self.remembered_login=binding.state("available",vault.protection());
                    }
                    Err(code)=>self.failed_resume(&code),
                }
            }
            Err(code) if code=="identity.resume.not_found"=>self.remembered_login=resume::state("disabled",None,vault.protection()),
            Err(code)=>self.failed_resume(&code),
        }
    }

    fn remember_login(&mut self,days:u32)->Result<Value> {
        if !matches!(days,3|7|30) {return Err("identity.resume.duration_invalid".to_owned());}
        let vault=self.resume_vault.clone().ok_or("identity.resume.keystore_unavailable")?;
        let session=self.authenticated()?;
        if session.resumed.is_some() {return Err("identity.resume.password_required".to_owned());}
        let verified=session.password_verified_at.ok_or("identity.resume.password_required")?;
        let clock=self.resume_clock()?;
        resume::validate_password_window(verified,clock)?;
        let person=self.bound_person_id.as_ref().ok_or("identity.resume.formal_ready_required")?;
        let host=self.require_bound(person)?;
        if host.state(person).map_err(credential_error)?.is_none_or(|s|s.status()!=GovernanceCredentialStatus::Ready) {
            return Err("identity.resume.formal_ready_required".to_owned());
        }
        let identity=session.root_identity.identity();
        let package_path=session.profile.paths().identity_directory().join("formal.yid");
        let package=self.package_bytes(&package_path)?;
        let package_sha256=format!("{:x}",Sha256::digest(&package));
        if package_sha256!=session.authenticated_package_sha256 {return Err("identity.resume.package_changed".to_owned());}
        let span=u64::from(days)*resume::DAY_MS;
        let binding=Binding{version:1,grant_id:random_id()?,policy:"app_private_keystore".to_owned(),
            formal_person_id:identity.person_id().as_str().to_owned(),account_name:identity.account_name().to_owned(),display_name:identity.display_name().to_owned(),
            identity_public_key_hex:hex(identity.identity_public_key().as_bytes()),device_id:session.device.license().device_id().as_str().to_owned(),
            native_principal_id:native_device_principal_id(identity.person_id().as_str(),session.device.license().device_id().as_str())?,hardware_fingerprint:self.hardware_fingerprint.clone(),
            workspace_database_key:session.profile.workspace_database_key().to_owned(),identity_directory:session.profile.paths().identity_directory().to_string_lossy().into_owned(),package_sha256,
            duration_days:days,boot_count:clock.boot,issued_at_unix_ms:clock.wall,expires_at_unix_ms:clock.wall.checked_add(span).ok_or("identity.resume.clock_invalid")?,
            issued_at_elapsed_ms:clock.elapsed,expires_at_elapsed_ms:clock.elapsed.checked_add(span).ok_or("identity.resume.clock_invalid")?};
        binding.validate_time(clock)?;
        let context=serde_json::to_vec(&binding).map_err(|_|"identity.resume.binding_invalid")?;
        if let Err(code)=vault.remember(&session.root_identity,&context,&binding.grant_id,binding.expires_at_unix_ms) {
            self.failed_resume(&code);
            return Err(code);
        }
        if let Err(code)=self.resume_clock().and_then(|now|resume::validate_password_window(verified,now).and_then(|_|binding.validate_time(now))) {
            self.failed_resume(&code);
            return Err(code);
        }
        self.remembered_login=binding.state("available",vault.protection());
        Ok(self.remembered_login.clone())
    }

    fn prepare_restore_login(&self)->Result<PreparedSession> {
        self.require_locked()?;
        let generation=self.next_generation()?;
        let vault=self.resume_vault.clone().ok_or("identity.resume.keystore_unavailable")?;
        let context=vault.public_context()?;
        let binding:Binding=serde_json::from_slice(&context).map_err(|_|"identity.resume.binding_invalid")?;
        binding.validate_time(self.resume_clock()?)?;
        if binding.hardware_fingerprint!=self.hardware_fingerprint {return Err("identity.resume.binding_invalid".to_owned());}
        let service=self.registry()?;
        let mut prepared=service.prepare_login_by_account(&binding.account_name).map_err(registry_error)?;
        let record=prepared.registry().identity_by_account(&binding.account_name).ok_or("identity.registry.IdentityNotFound")?;
        if !record.backup_confirmed() || record.person_id()!=binding.formal_person_id || record.display_name()!=binding.display_name {
            return Err("identity.resume.binding_invalid".to_owned());
        }
        let package_path=record.package_path().to_owned();
        let package=self.package_bytes(&package_path)?;
        if format!("{:x}",Sha256::digest(&package))!=binding.package_sha256 {return Err("identity.resume.package_changed".to_owned());}
        let root_identity=vault.restore(&context,&binding.account_name)?;
        let identity=root_identity.identity();
        if identity.person_id().as_str()!=binding.formal_person_id || identity.display_name()!=binding.display_name
            || hex(identity.identity_public_key().as_bytes())!=binding.identity_public_key_hex {
            return Err("identity.resume.binding_invalid".to_owned());
        }
        let profile=IdentityProfileService::new().open_or_create_provisioned(&self.identities,&self.workspaces,identity.person_id()).map_err(profile_error)?;
        let remembered_login=binding.state("active",vault.protection());
        let result=(|| {
            let expected=profile.profile().paths().identity_directory().join("formal.yid");
            if package_path!=expected || profile.profile().workspace_database_key()!=binding.workspace_database_key
                || profile.profile().paths().identity_directory().to_string_lossy()!=binding.identity_directory {
                return Err("identity.resume.binding_invalid".to_owned());
            }
            let device=DeviceRegistrationService::new(self.store.as_ref()).load_registered_device(&profile.profile().paths().identity_directory().join("current.ydevice"),identity).map_err(device_error)?;
            Self::require_mobile_device(&device)?;
            if device.license().device_id().as_str()!=binding.device_id
                || native_device_principal_id(identity.person_id().as_str(),device.license().device_id().as_str())?!=binding.native_principal_id {
                return Err("identity.resume.binding_invalid".to_owned());
            }
            binding.validate_time(self.resume_clock()?)?;
            let session_id=random_id()?;
            let snapshot=self.snapshot_with(prepared.registry(),Some(SessionProjection {
                identity,device:&device,profile:profile.profile(),backup_required:false,
                session_id:&session_id,resumed:true,
            }),generation,&remembered_login)?;
            service.commit_prepared(&mut prepared).map_err(registry_error)?;
            Ok((device,session_id,snapshot))
        })();
        let (device,session_id,snapshot)=match result {
            Ok(value)=>value,
            Err(error)=>return Err(if profile.rollback().is_err() {"identity.provisioning_rollback_failed".to_owned()} else {error}),
        };
        Ok(PreparedSession{session:Session{root_identity,device,profile:profile.commit(),backup_required:false,session_id,pending_bootstrap_password:None,
            password_verified_at:None,authenticated_package_sha256:binding.package_sha256.clone(),resumed:Some(binding)},
            generation,snapshot,remembered_login})
    }

    fn require_mobile_device(device: &RegisteredDevice) -> Result<()> {
        // Signed license and local device-key proof are checked by the original device service.
        if !matches!(device.license().device_type(), DeviceType::Phone | DeviceType::Tablet) {
            return Err("identity.mobile_device_type_required".to_owned());
        }
        Ok(())
    }

    pub fn snapshot(&self) -> Result<Value> {
        let registry = self.registry()?.load().map_err(registry_error)?;
        self.snapshot_with(&registry,self.session.as_ref().map(Session::projection),self.generation,&self.remembered_login)
    }

    fn snapshot_with(&self, registry: &LocalIdentityRegistry, session: Option<SessionProjection<'_>>,
                     generation: u64, remembered_login: &Value) -> Result<Value> {
        let local = registry.identities().map(|record| json!({"formal_person_id":record.person_id(), "account_name":record.account_name(), "display_name":record.display_name(), "backup_confirmed":record.backup_confirmed()})).collect::<Vec<_>>();
        let Some(s) = session else {
            return Ok(json!({"state":"locked", "authenticated":false, "backup_confirmation_required":false, "generation":generation, "auth_session_id":null, "formal_person_id":null, "account_name":null, "display_name":null, "device_id":null, "native_principal_id":null, "workspace_database_key":null, "identity_directory":null, "package_path":null, "local_identities":local,"auth_method":null,"remembered_login":remembered_login}));
        };
        let identity = s.identity;
        let ready = !s.backup_required;
        Ok(json!({
            "state":if ready {"authenticated"} else {"backup_confirmation_required"}, "authenticated":ready,
            "backup_confirmation_required":s.backup_required, "generation":generation,
            "auth_session_id":if ready {Some(s.session_id)} else {None},
            "formal_person_id":identity.person_id().as_str(), "account_name":identity.account_name(), "display_name":identity.display_name(),
            "device_id":s.device.license().device_id().as_str(),
            "native_principal_id":if ready {Some(native_device_principal_id(identity.person_id().as_str(), s.device.license().device_id().as_str())?)} else {None},
            "workspace_database_key":if ready {Some(s.profile.workspace_database_key())} else {None},
            "identity_directory":if ready {Some(s.profile.paths().identity_directory().to_string_lossy())} else {None},
            "package_path":s.profile.paths().identity_directory().join("formal.yid").to_string_lossy(), "local_identities":local,
            "auth_method":if s.resumed {"protected_resume"} else {"password"},"remembered_login":remembered_login
        }))
    }

    fn forget_resume(&mut self)->Result<Value> {
        if self.session.as_ref().is_some_and(|s|s.resumed.is_some()) {self.clear_session()?;}
        let Some(vault)=self.resume_vault.as_ref() else {return Ok(self.remembered_login.clone());};
        let protection=vault.protection();
        if vault.revoke().is_err() {
            self.remembered_login=resume::state("revocation_failed",Some("identity.resume.revocation_failed"),protection);
            return Err("identity.resume.revocation_failed".to_owned());
        }
        self.remembered_login=resume::state("revoked",None,protection);
        Ok(self.remembered_login.clone())
    }

    fn prepare_provision(&self, root_identity: UnlockedFormalIdentity, source: &Path, account_name: &str, passphrase: SecretInput, device_name: &str, device_type: DeviceType, imported: bool) -> Result<PreparedSession> {
        if !matches!(device_type, DeviceType::Phone | DeviceType::Tablet) { return Err("identity.mobile_device_type_required".to_owned()); }
        let generation=self.next_generation()?;
        let identity = root_identity.identity();
        let identity_directory = self.identities.join(identity.person_id().as_str());
        let package_path = identity_directory.join("formal.yid");
        let device_path = identity_directory.join("current.ydevice");
        let registry_service = self.registry()?;
        let record = LocalIdentityRecord::new(identity.person_id().as_str().to_owned(), identity.account_name().to_owned(), identity.display_name().to_owned(), package_path.clone(), device_name.to_owned(), imported).map_err(registry_error)?;
        let mut prepared = registry_service.prepare_register(record).map_err(registry_error)?;
        let session_id = random_id()?;
        let store = self.store.clone();
        let service = DeviceRegistrationService::new(store.as_ref());
        let mut profile = None;
        let mut package = None;
        let mut device = None;
        let result: Result<(Value,String)> = (|| {
            profile = Some(IdentityProfileService::new().open_or_create_provisioned(&self.identities, &self.workspaces, identity.person_id()).map_err(profile_error)?);
            let packages = FormalIdentityPackageService::new();
            package = Some(if imported { packages.install_imported_path(source, &package_path, account_name, &passphrase, identity) } else { packages.install_created_path(source, &package_path) }.map_err(package_error)?);
            device = Some(if device_path.exists() {
                let receipt = service.load_provisioned_device(&device_path, identity).map_err(device_error)?;
                Self::require_mobile_device(receipt.device())?;
                receipt
            } else {
                service.provision_current_device_with_hardware(&device_path, &root_identity, device_name, device_type, Some(&self.hardware_fingerprint), now_ms()?).map_err(device_error)?
            });
            let authenticated_package_sha256=format!("{:x}",Sha256::digest(self.package_bytes(&package_path)?));
            let snapshot=self.snapshot_with(prepared.registry(),Some(SessionProjection {
                identity,device:device.as_ref().expect("prepared device").device(),
                profile:profile.as_ref().expect("prepared profile").profile(),backup_required:!imported,
                session_id:&session_id,resumed:false,
            }),generation,&self.remembered_login)?;
            registry_service.commit_prepared(&mut prepared).map_err(registry_error)?;
            Ok((snapshot,authenticated_package_sha256))
        })();
        let (snapshot,authenticated_package_sha256)=match result {
            Ok(value)=>value,
            Err(error)=> {
                let mut failed = false;
                if let Some(receipt) = device.take() { failed |= receipt.rollback().is_err(); }
                if let Some(receipt) = package.take() { failed |= receipt.rollback().is_err(); }
                if let Some(receipt) = profile.take() { failed |= receipt.rollback().is_err(); }
                return Err(if failed {"identity.provisioning_rollback_failed".to_owned()} else {error});
            }
        };
        let device = device.expect("prepared device").commit();
        let profile = profile.expect("prepared profile").commit();
        let _ = package.expect("prepared package").commit();
        Ok(PreparedSession {session:Session { root_identity, device, profile, backup_required: !imported, session_id, pending_bootstrap_password: Some(passphrase),password_verified_at:self.resume_clock().ok(),resumed:None,authenticated_package_sha256 },
            generation,snapshot,remembered_login:self.remembered_login.clone()})
    }

    fn prepare_unlock(&self, account_name: &str, passphrase: SecretInput) -> Result<PreparedSession> {
        self.require_locked()?;
        let generation=self.next_generation()?;
        let registry_service = self.registry()?;
        let mut prepared = registry_service.prepare_login_by_account(account_name).map_err(registry_error)?;
        let record = prepared.registry().identity_by_account(account_name).ok_or_else(|| "identity.registry.IdentityNotFound".to_owned())?;
        let package=self.package_bytes(record.package_path())?;
        let root_identity = FormalIdentityPackageService::new().unlock_bytes(&package, account_name, &passphrase).map_err(package_error)?;
        let identity=root_identity.identity();
        if record.person_id() != identity.person_id().as_str() || record.display_name() != identity.display_name() {
            return Err("identity.registry.IdentityMismatch".to_owned());
        }
        let package_path=record.package_path().to_owned();
        let backup_required = !record.backup_confirmed();
        let profile = IdentityProfileService::new().open_or_create_provisioned(&self.identities, &self.workspaces, identity.person_id()).map_err(profile_error)?;
        let result=(|| {
            let expected = profile.profile().paths().identity_directory().join("formal.yid");
            if package_path != expected { return Err("identity.registry.PackagePathMismatch".to_owned()); }
            let device = DeviceRegistrationService::new(self.store.as_ref()).load_registered_device(&profile.profile().paths().identity_directory().join("current.ydevice"), identity).map_err(device_error)?;
            Self::require_mobile_device(&device)?;
            let session_id = random_id()?;
            let snapshot=self.snapshot_with(prepared.registry(),Some(SessionProjection {
                identity,device:&device,profile:profile.profile(),backup_required,
                session_id:&session_id,resumed:false,
            }),generation,&self.remembered_login)?;
            registry_service.commit_prepared(&mut prepared).map_err(registry_error)?;
            Ok((device,backup_required,session_id,snapshot))
        })();
        let (device,backup_required,session_id,snapshot)=match result {
            Ok(value)=>value,
            Err(error)=>return Err(if profile.rollback().is_err() {"identity.provisioning_rollback_failed".to_owned()} else {error}),
        };
        Ok(PreparedSession {session:Session { root_identity, device, profile:profile.commit(), backup_required, session_id,
            pending_bootstrap_password:Some(passphrase),password_verified_at:self.resume_clock().ok(),
            resumed:None,authenticated_package_sha256:format!("{:x}",Sha256::digest(&package)) },
            generation,snapshot,remembered_login:self.remembered_login.clone()})
    }

    fn check_migration_authority(&self, current:&CurrentBinding, receipt:&ReauthReceipt,
                                 operation_id:&str, proposal_hash:&str, purpose:ReauthPurpose) -> Result<()> {
        self.verify_current_binding(current)?;
        self.verify_backup_receipt(receipt,operation_id,proposal_hash,purpose)?;
        if let Some(binding)=self.authenticated()?.resumed.as_ref() {
            binding.validate_time(self.resume_clock()?)?;
            self.resume_vault.as_ref().ok_or("identity.resume.keystore_unavailable")?.check_current(&binding.grant_id)?;
        }
        Ok(())
    }

    fn migration_storage(&self) -> Result<PrivateMigrationStorage> {
        let root=self.identities.parent().ok_or("identity.root_invalid")?;
        PrivateMigrationStorage::from_identity_root(root).map_err(str::to_owned)
    }

    fn verify_signed_migration_archive(&self, source:&mut File, check:&mut impl FnMut()->std::result::Result<(),&'static str>) -> Result<ArchiveAttestation> {
        const INVALID:&str="identity.xingshi.signed_archive_invalid";
        source.rewind().map_err(|_|INVALID)?;
        let mut archive=zip::ZipArchive::new(&mut *source).map_err(|_|INVALID)?;
        if archive.len()!=2 || archive.has_overlapping_files().map_err(|_|INVALID)? {
            return Err(INVALID.to_owned());
        }
        for index in 0..archive.len() {
            let entry=archive.by_index(index).map_err(|_|INVALID)?;
            if !matches!(entry.name(),"payload.zip"|"attestation.json") || entry.encrypted()
                || entry.compression()!=zip::CompressionMethod::Stored || entry.compressed_size()!=entry.size() {
                return Err(INVALID.to_owned());
            }
        }
        let metadata={
            let mut entry=archive.by_name("attestation.json").map_err(|_|INVALID)?;
            if entry.size()>16_384 {return Err(INVALID.to_owned());}
            let mut bytes=Vec::new();entry.read_to_end(&mut bytes).map_err(|_|INVALID)?;
            if bytes.len()>16_384 {return Err(INVALID.to_owned());}
            serde_json::from_slice::<SignedArchiveMetadata>(&bytes).map_err(|_|INVALID)?
        };
        if metadata.format!="yichen.xingshi.sealed" || metadata.version!=2 {return Err(INVALID.to_owned());}
        xingshi_archive::verify_archive(&self.authenticated()?.root_identity,&metadata.attestation)?;
        let mut entry=archive.by_name("payload.zip").map_err(|_|INVALID)?;
        let expected=entry.size();
        if expected==0 || expected>SIGNED_ARCHIVE_BYTES {return Err(INVALID.to_owned());}
        let mut digest=Sha256::new();let mut count=0_u64;let mut buffer=Zeroizing::new(vec![0_u8;65_536]);
        loop {
            check().map_err(str::to_owned)?;
            let read=entry.read(&mut buffer).map_err(|_|INVALID)?;
            if read==0 {break;}
            count=count.checked_add(read as u64).ok_or(INVALID)?;
            if count>expected {return Err(INVALID.to_owned());}
            digest.update(&buffer[..read]);
        }
        if count!=expected || format!("{:x}",digest.finalize())!=metadata.attestation.binding.payload_sha256 {
            return Err("identity.xingshi.payload_signature_binding_invalid".to_owned());
        }
        drop(entry);drop(archive);source.rewind().map_err(|_|INVALID)?;
        Ok(metadata.attestation)
    }

    fn verify_import_proposal(&self, current:&CurrentBinding, receipt:&ReauthReceipt,
                              operation_id:&str, proposal_hash:&str, input_sha256:&str, proposal:&Value) -> Result<()> {
        let encoded=crate::canonical_upstream::canonical_value_bytes(proposal).map_err(|_|"identity.xingshi.import_proposal_invalid")?;
        let session=self.authenticated()?;
        if crate::canonical_upstream::sha256_bytes(&encoded)!=proposal_hash
            || proposal["version"]!=1 || proposal["operation_id"]!=operation_id
            || proposal["purpose"]!="xingshi_backup_import" || proposal["candidate_sha256"]!=input_sha256
            || proposal["formal_person_id"]!=current.formal_person_id || proposal["workspace_id"]!=current.workspace_database_key
            || proposal["auth_session_id"]!=current.auth_session_id || proposal["auth_generation"]!=current.generation
            || proposal["device_id"]!=session.device.license().device_id().as_str()
            || proposal["actor_person_id"]!=receipt.voter_person_id()
            || proposal["archive_format"]!="yichen.xingshi.full" || proposal["archive_version"]!=1
            || proposal["complete_inventory_required"]!=true {
            return Err("identity.xingshi.import_proposal_invalid".to_owned());
        }
        Ok(())
    }

    fn seal_migration(&mut self, current:CurrentBinding, receipt:ReauthReceipt, operation_id:String,
                      proposal_hash:String, input_path:PathBuf, input_sha256:String) -> Result<Value> {
        self.check_migration_authority(&current,&receipt,&operation_id,&proposal_hash,ReauthPurpose::XingshiBackupExport)?;
        if self.migration_slot.is_some() {return Err("identity.xingshi.migration_busy".to_owned());}
        xingshi_archive::proposal(&operation_id,&input_sha256)?;
        let storage=self.migration_storage()?;
        let mut source=storage.open_staged_input(&input_path,SIGNED_ARCHIVE_BYTES).map_err(str::to_owned)?;
        let mut check=||self.check_migration_authority(&current,&receipt,&operation_id,&proposal_hash,ReauthPurpose::XingshiBackupExport)
            .map_err(|_|"identity.xingshi.migration_authority_changed");
        let attestation=self.verify_signed_migration_archive(&mut source,&mut check)?;
        let binding=&attestation.binding;let session=self.authenticated()?;
        if binding.operation_id!=operation_id || binding.reauth_proposal_hash!=proposal_hash
            || binding.reauth_receipt_id!=receipt.receipt_id() || binding.authorized_actor_person_id!=receipt.voter_person_id()
            || binding.reauth_credential_revision!=receipt.credential_revision()
            || binding.source_device_id!=session.device.license().device_id().as_str() {
            return Err("identity.xingshi.export_attestation_binding_invalid".to_owned());
        }
        let descriptor=MaterialDescriptor {material_id:input_sha256.clone(),logical_name:MIGRATION_MATERIAL_NAME.to_owned(),
            media_type:"application/zip".to_owned(),owner:MIGRATION_MATERIAL_OWNER.to_owned(),
            revision:xingshi_archive::certificate_sha256(&attestation)?,captured_at_unix_ms:binding.exported_at_unix_ms,
            bytes:source.metadata().map_err(|_|"identity.xingshi.signed_archive_invalid")?.len(),sha256:input_sha256};
        let mut materials=[PreparedMaterial {descriptor,reader:source}];
        let guard=migration_container::seal_native_export(&session.root_identity,&storage,&mut materials,MIGRATION_GUIDE,migration_budget(),&mut check).map_err(str::to_owned)?;
        let result=json!({"package_id":guard.package_id,"path":guard.encrypted.path().map_err(str::to_owned)?.to_string_lossy(),
            "sha256":guard.encrypted.sha256(),"bytes":guard.encrypted.bytes(),"archive_bytes":guard.archive_bytes,"inventory_sha256":guard.inventory_sha256});
        self.migration_slot=Some(MigrationSlot {operation_id,generation:current.generation,auth_session_id:current.auth_session_id,artifacts:MigrationArtifacts::Export(guard)});
        Ok(result)
    }

    fn open_migration(&mut self, current:CurrentBinding, receipt:ReauthReceipt, operation_id:String,
                      proposal_hash:String, input_path:PathBuf, input_sha256:String, authorization_proposal:Value) -> Result<Value> {
        self.check_migration_authority(&current,&receipt,&operation_id,&proposal_hash,ReauthPurpose::XingshiBackupImport)?;
        if self.migration_slot.is_some() {return Err("identity.xingshi.migration_busy".to_owned());}
        xingshi_archive::proposal(&operation_id,&input_sha256)?;
        self.verify_import_proposal(&current,&receipt,&operation_id,&proposal_hash,&input_sha256,&authorization_proposal)?;
        let storage=self.migration_storage()?;
        let mut source=storage.open_staged_input(&input_path,migration_container::container_budget(migration_budget()).map_err(str::to_owned)?).map_err(str::to_owned)?;
        let mut check=||self.check_migration_authority(&current,&receipt,&operation_id,&proposal_hash,ReauthPurpose::XingshiBackupImport)
            .map_err(|_|"identity.xingshi.migration_authority_changed");
        let session=self.authenticated()?;
        let guard=migration_container::open_native_import(&session.root_identity,&storage,&mut source,&input_sha256,migration_budget(),&mut check).map_err(str::to_owned)?;
        if guard.inventory.materials.len()!=1 {return Err("identity.xingshi.migration_material_incompatible".to_owned());}
        let material=&guard.inventory.materials[0];
        if material.logical_name!=MIGRATION_MATERIAL_NAME || material.media_type!="application/zip" || material.owner!=MIGRATION_MATERIAL_OWNER {
            return Err("identity.xingshi.migration_material_incompatible".to_owned());
        }
        let artifact=guard.entries.get(&format!("materials/{}.bin",material.material_id)).ok_or("identity.xingshi.migration_material_incompatible")?;
        let mut signed=storage.open_staged_input(artifact.path().map_err(str::to_owned)?,SIGNED_ARCHIVE_BYTES).map_err(str::to_owned)?;
        let attestation=self.verify_signed_migration_archive(&mut signed,&mut check)?;
        if material.revision!=xingshi_archive::certificate_sha256(&attestation)?
            || material.captured_at_unix_ms!=attestation.binding.exported_at_unix_ms
            || material.sha256!=artifact.sha256() || material.bytes!=artifact.bytes() {
            return Err("identity.xingshi.migration_material_binding_invalid".to_owned());
        }
        let result=json!({"package_id":guard.package_id,"container_sha256":guard.container_sha256,"path":artifact.path().map_err(str::to_owned)?.to_string_lossy(),
            "sha256":artifact.sha256(),"bytes":artifact.bytes(),"material":material});
        drop(signed);
        self.migration_slot=Some(MigrationSlot {operation_id,generation:current.generation,auth_session_id:current.auth_session_id,artifacts:MigrationArtifacts::Import(guard)});
        Ok(result)
    }

    fn release_migration(&mut self, current:CurrentBinding, operation_id:String) -> Result<Value> {
        self.verify_current_binding(&current)?;
        if let Some(slot)=self.migration_slot.as_ref() {
            if slot.operation_id!=operation_id || slot.generation!=current.generation || slot.auth_session_id!=current.auth_session_id {
                return Err("identity.xingshi.migration_operation_mismatch".to_owned());
            }
        }
        if let Some(slot)=self.migration_slot.take() {slot.cleanup()?;}
        Ok(json!({"released":true}))
    }

    pub fn dispatch(&mut self, request: Request, persist: Option<Persistence>) -> Result<Value> {
        // Explicit revocation must remain possible even while protected reads are blocked.
        if !matches!(&request,Request::Lock|Request::ForgetRememberedLogin|Request::AppearanceControlRetirePrivate {..}
            |Request::AppearanceTransportRetirePrivate {..}) {self.refresh_resumed_session()?;}
        match request {
            Request::MediaPayloadCache {current,command}=>{
                self.verify_current_binding(&current)?;
                let root=self.authenticated()?.profile.paths().identity_directory().join("mobile_runtime").join("documents");
                let mut result=crate::media_payload_cache::request(&root,command)?;
                result["native_generation"]=json!(current.generation);Ok(result)
            },
            Request::Status => self.snapshot(),
            Request::Create {account_name, display_name, password: raw, device_name, device_type} => {
                self.require_locked()?;
                let passphrase = raw.0;
                let pending = self.identities.join(format!(".pending-{}.yid", random_id()?));
                let mut creation = FormalIdentityPackageService::new().create_at_path(&pending, &account_name, &display_name, &passphrase, now_ms()?).map_err(package_error)?;
                let result=(|| {
                    // The registry still gates real backup confirmation, as in desktop auth.rs.
                    creation.confirm_backup();
                    let root = creation.into_unlocked().map_err(package_error)?;
                    self.prepare_provision(root, &pending, &account_name, passphrase, &device_name, device_type, false)
                })();
                remove_pending_package(&pending)?;
                result.map(|prepared|self.publish_session(prepared))
            }
            Request::Import {package_bytes, account_name, password: raw, device_name, device_type} => {
                self.require_locked()?;
                if package_bytes.is_empty() || package_bytes.len() > 1_048_576 { return Err("identity.package.PackageTooLarge".to_owned()); }
                let passphrase = raw.0;
                let root = FormalIdentityPackageService::new().unlock_bytes(&package_bytes, &account_name, &passphrase).map_err(package_error)?;
                let source = self.identities.join(format!(".import-{}.yid", random_id()?));
                let mut file = OpenOptions::new().write(true).create_new(true).open(&source).map_err(|_| "identity.import_io_failure")?;
                let result = (|| {
                    file.write_all(&package_bytes).and_then(|_| file.sync_all()).map_err(|_| "identity.import_io_failure")?;
                    drop(file);
                    self.prepare_provision(root, &source, &account_name, passphrase, &device_name, device_type, true)
                })();
                remove_pending_package(&source)?;
                result.map(|prepared|self.publish_session(prepared))
            }
            Request::Unlock {account_name, password: raw} => {
                let prepared=self.prepare_unlock(&account_name,raw.0)?;
                Ok(self.publish_session(prepared))
            }
            Request::ConfirmBackup {formal_person_id} => {
                let active = self.session.as_ref().ok_or_else(|| "identity.session_unavailable".to_owned())?;
                if active.root_identity.identity().person_id().as_str() != formal_person_id { return Err("identity.backup_identity_mismatch".to_owned()); }
                let was_pending = active.backup_required;
                let generation=if was_pending {self.next_generation()?} else {self.generation};
                let service = self.registry()?;
                let mut prepared = service.prepare_confirm_backup(&formal_person_id).map_err(registry_error)?;
                let mut projection=active.projection();
                projection.backup_required=false;
                let snapshot=self.snapshot_with(prepared.registry(),Some(projection),generation,&self.remembered_login)?;
                service.commit_prepared(&mut prepared).map_err(registry_error)?;
                self.generation=generation;
                self.session.as_mut().expect("backup session remains present").backup_required = false;
                Ok(snapshot)
            }
            Request::Lock => {
                self.clear_session()?;
                self.forget_resume()?;
                self.snapshot()
            }
            Request::ForgetBootstrapPassword => {
                self.authenticated()?;
                self.session.as_mut().ok_or_else(|| "identity.session_unavailable".to_owned())?.pending_bootstrap_password = None;
                Ok(json!({}))
            }
            Request::CredentialsLoad {states, bound_person_id} => {
                self.authenticated()?;
                if self.session.as_ref().is_some_and(|s|s.resumed.is_some())
                    && !states.iter().any(|state|state.voter_person_id()==bound_person_id && state.status()==GovernanceCredentialStatus::Ready) {
                    return Err("identity.resume.formal_ready_required".to_owned());
                }
                if bound_person_id.is_empty() || bound_person_id.chars().any(char::is_control) { return Err("governance_credential.bound_self_required".to_owned()); }
                let host = GovernanceCredentialHost::load_or_create(self.store.clone(), states).map_err(credential_error)?;
                let output = json!({"key_id":host.key_id(), "public_signing_key_hex":hex(host.public_signing_key().as_bytes()), "states":host.states().map_err(credential_error)?});
                self.credentials = Some(host);
                self.bound_person_id = Some(bound_person_id);
                Ok(output)
            }
            Request::RegisterCredential {voter_person_id, password: raw} => {
                if self.session.as_ref().is_some_and(|s|s.resumed.is_some()) {return Err("identity.resume.password_required".to_owned());}
                let host = self.require_bound(&voter_person_id)?;
                let supplied = raw.map(|value| value.0);
                let passphrase = supplied.as_ref().or_else(|| self.session.as_ref().and_then(|s| s.pending_bootstrap_password.as_ref())).ok_or_else(|| "identity.bootstrap_password_unavailable".to_owned())?;
                let persist = persist.ok_or_else(|| "governance_credential.persistence_required".to_owned())?;
                let state = host.register_persisted(&voter_person_id, passphrase, persist).map_err(credential_error)?;
                self.session.as_mut().ok_or_else(|| "identity.session_unavailable".to_owned())?.pending_bootstrap_password = None;
                serde_json::to_value(state).map_err(|_| "governance_credential.serialization_failed".to_owned())
            }
            Request::IssueReceipt {voter_person_id, password: raw, proposal_id, proposal_hash, purpose, decision} => {
                let host = self.require_bound(&voter_person_id)?;
                let passphrase = raw.0;
                let request = ReauthReceiptRequest::new(voter_person_id, proposal_id, proposal_hash, purpose, decision, now_ms()?).map_err(credential_error)?;
                let receipt = host.verify_and_issue(&passphrase, &request).map_err(credential_error)?;
                serde_json::to_value(receipt).map_err(|_| "governance_credential.serialization_failed".to_owned())
            }
            Request::VerifyReceipt {receipt, voter_person_id, proposal_id, proposal_hash, purpose, decision, now_unix_ms} => {
                let host = self.require_bound(&voter_person_id)?;
                let state = host.state(&voter_person_id).map_err(credential_error)?.ok_or_else(|| "governance_credential.NotRegistered".to_owned())?;
                if state.status() != GovernanceCredentialStatus::Ready || state.credential_revision() != receipt.credential_revision() || receipt.key_id() != host.key_id() || receipt.voter_person_id() != voter_person_id || receipt.proposal_id() != proposal_id || receipt.proposal_hash() != proposal_hash || receipt.purpose() != purpose || receipt.decision() != decision {
                    return Err("governance_credential.receipt_binding_mismatch".to_owned());
                }
                receipt.verify(&host.public_signing_key(), now_unix_ms.unwrap_or(now_ms()?)).map_err(credential_error)?;
                Ok(json!({"verified":true}))
            }
            Request::Authorize {generation, auth_session_id, formal_person_id, workspace_database_key} => {
                let s = self.authenticated()?;
                if generation != self.generation || auth_session_id != s.session_id || formal_person_id != s.root_identity.identity().person_id().as_str() || workspace_database_key != s.profile.workspace_database_key() {
                    return Err("identity.authenticated_scope_mismatch".to_owned());
                }
                Ok(json!({"authorized":true}))
            }
            Request::PixelAppearanceVersion {current,manifest_json} => {
                self.verify_current_binding(&current)?;
                let s=self.authenticated()?;
                crate::pixel_appearance_facade::version_owned_manifest(
                    s.root_identity.identity(),s.device.license(),&s.profile,self.generation,&manifest_json,
                )
            }
            Request::AppearanceControlCapturePrivate {current,owner_session_handle,peer_handle,credential_binding,session} => {
                self.verify_current_binding(&current)?;
                appearance_handle(&owner_session_handle)?; appearance_handle(&peer_handle)?;
                let captured = CapturedAppearanceSession::capture_after_private_pdi_success(
                    self.appearance_scope(&peer_handle)?, &session, &credential_binding, now_ms()?,
                ).map_err(str::to_owned)?;
                captured.revalidate(self.appearance_scope(&peer_handle)?, now_ms()?).map_err(str::to_owned)?;
                self.verify_current_binding(&current)?;
                if let Some(slot) = self.appearance_control.as_ref() {
                    if slot.owner_session_handle == owner_session_handle {
                        if slot.captured != captured { return Err("workspace.scope_changed".to_owned()); }
                        return Ok(json!({"native_generation":self.generation,"session_capture_handle":slot.session_capture_handle}));
                    }
                    return Err("workspace.appearance_session_capacity_exceeded".to_owned());
                }
                let handle = random_id()?;
                self.appearance_control = Some(AppearanceControlSlot { owner_session_handle, session_capture_handle:handle.clone(), captured,
                    tasks:BTreeMap::new(), endpoint:None, transport_epoch:None, publication:None, media:BTreeMap::new() });
                Ok(json!({"native_generation":self.generation,"session_capture_handle":handle}))
            }
            Request::AppearanceControlAuthorizePrivate {current,owner_session_handle,session_capture_handle} => {
                self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                Ok(json!({"native_generation":self.generation,"authorized":true}))
            }
            Request::AppearanceControlRetirePrivate {owner_session_handle,session_capture_handle,target} => {
                self.retire_appearance_control(&owner_session_handle, &session_capture_handle, target)
            }
            Request::AppearanceControlTaskCapturePrivate {current,owner_session_handle,session_capture_handle,binding,enqueue} => {
                let captured = self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                let task = captured.capture_task(binding, enqueue, now_ms()?).map_err(str::to_owned)?;
                let descriptor = task.descriptor().clone();
                self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                let slot = self.appearance_control.as_ref().expect("authorized capture");
                for (handle, original) in &slot.tasks {
                    if original.captured.descriptor().identity == descriptor.identity {
                        if !original.captured.same_task(&task) { return Err("transfer.conflict".to_owned()); }
                        return Ok(json!({"native_generation":self.generation,"task_handle":handle,"descriptor":descriptor}));
                    }
                }
                if slot.tasks.len() >= APPEARANCE_TASK_SLOTS { return Err("workspace.appearance_task_capacity_exceeded".to_owned()); }
                let handle = random_id()?;
                if self.appearance_handle_in_use(&handle) { return Err("workspace.appearance_handle_collision".to_owned()); }
                self.appearance_control.as_mut().expect("authorized capture").tasks.insert(handle.clone(), AppearanceTaskSlot {
                    captured:task, prepared:None, upload:UploadMaterial::new(),completion_observation_only:false,publication_handle:None });
                Ok(json!({"native_generation":self.generation,"task_handle":handle,"descriptor":descriptor}))
            }
            Request::AppearanceControlPreparePrivate {current,owner_session_handle,session_capture_handle,task_handle,action} => {
                appearance_handle(&task_handle)?;
                let captured = self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                let task = self.appearance_slot(&owner_session_handle, &session_capture_handle)?.tasks.get(&task_handle)
                    .ok_or("workspace.appearance_task_stale")?;
                if task.upload.running() { return Err("workspace.appearance_upload_busy".to_owned()); }
                if task.prepared.is_some() { return Err("workspace.appearance_prepared_busy".to_owned()); }
                let prepared = task.captured.prepare(&captured, action, now_ms()?).map_err(str::to_owned)?;
                let request_json = serde_json::to_string(prepared.request()).map_err(|_| "workspace.appearance_serialization_failed")?;
                self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                let handle = random_id()?;
                if self.appearance_handle_in_use(&handle) { return Err("workspace.appearance_handle_collision".to_owned()); }
                self.appearance_control.as_mut().expect("authorized capture").tasks.get_mut(&task_handle).expect("checked task")
                    .prepared = Some(AppearancePreparedSlot { handle:handle.clone(), control:prepared, decoded:false, decoded_response:None });
                Ok(json!({"native_generation":self.generation,"prepared_handle":handle,"request_json":request_json}))
            }
            Request::AppearanceControlDecodePrivate {current,owner_session_handle,session_capture_handle,task_handle,prepared_handle,response_data} => {
                appearance_handle(&task_handle)?; appearance_handle(&prepared_handle)?;
                let captured = self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                let prepared = self.appearance_slot(&owner_session_handle, &session_capture_handle)?.tasks.get(&task_handle)
                    .ok_or("workspace.appearance_task_stale")?.prepared.as_ref().ok_or("workspace.appearance_prepared_stale")?;
                if prepared.handle != prepared_handle { return Err("workspace.appearance_prepared_stale".to_owned()); }
                if prepared.decoded { return Err("workspace.appearance_prepared_consumed".to_owned()); }
                let response = prepared.control.decode(&captured, response_data, now_ms()?).map_err(str::to_owned)?;
                let action = prepared.control.action().clone();
                let original_task = self.appearance_slot(&owner_session_handle,&session_capture_handle)?.tasks
                    .get(&task_handle).expect("checked original task").captured.clone();
                let response_json = serde_json::to_value(&response).map_err(|_| "workspace.appearance_serialization_failed")?;
                self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                self.observe_publication_receipt(&captured,&task_handle,&original_task,&action,&response)?;
                let task = self.appearance_control.as_mut().expect("authorized capture").tasks.get_mut(&task_handle).expect("checked task");
                task.captured.observe_task_response(&captured,&action,&response,now_ms()?).map_err(str::to_owned)?;
                task.upload.observe(&task.captured, &action, &response);
                let prepared = task.prepared.as_mut().expect("checked prepared");
                prepared.decoded = true;
                prepared.decoded_response = Some(response);
                Ok(json!({"native_generation":self.generation,"response":response_json}))
            }
            Request::AppearanceTransportCapturePrivate {current,owner_session_handle,session_capture_handle,transport_epoch,remote_address} =>
                self.capture_appearance_transport(&current,&owner_session_handle,&session_capture_handle,transport_epoch,remote_address),
            Request::AppearanceRecoveryPreparePrivate {current,owner_session_handle,session_capture_handle} =>
                self.prepare_appearance_recovery(&current,&owner_session_handle,&session_capture_handle),
            Request::AppearanceRecoveryDecodePrivate {current,owner_session_handle,session_capture_handle,prepared_handle,response_data} =>
                self.decode_appearance_recovery(&current,&owner_session_handle,&session_capture_handle,&prepared_handle,response_data),
            Request::AppearanceTransportRetirePrivate {owner_session_handle,session_capture_handle,transport_epoch} =>
                self.retire_appearance_transport(&owner_session_handle,&session_capture_handle,transport_epoch),
            Request::AppearancePublicationCapturePrivate {current,owner_session_handle,session_capture_handle,manifest_json} =>
                self.capture_appearance_publication(&current,&owner_session_handle,&session_capture_handle,&manifest_json),
            Request::AppearancePublicationPreparePrivate {current,owner_session_handle,session_capture_handle,publication_handle,action} =>
                self.prepare_appearance_publication(&current,&owner_session_handle,&session_capture_handle,&publication_handle,action),
            Request::AppearancePublicationDecodePrivate {current,owner_session_handle,session_capture_handle,publication_handle,request_id,response_data} =>
                self.decode_appearance_publication(&current,&owner_session_handle,&session_capture_handle,&publication_handle,&request_id,response_data),
            Request::AppearancePublicationAssetPrivate {current,owner_session_handle,session_capture_handle,publication_handle,asset_id} =>
                self.capture_appearance_publication_asset(&current,&owner_session_handle,&session_capture_handle,&publication_handle,&asset_id),
            Request::AppearancePublicationNextPrivate {current,owner_session_handle,session_capture_handle,publication_handle,task_handle} =>
                self.next_appearance_publication_asset(&current,&owner_session_handle,&session_capture_handle,&publication_handle,&task_handle),
            Request::AppearanceMetadataValidatePrivate {current,owner_session_handle,session_capture_handle,expected_source_ref,expected_content_version,manifest_json} => {
                let captured = self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                if expected_source_ref.person_id != captured.person_id() { return Err("workspace.source_mismatch".to_owned()); }
                let manifest = crate::appearance_metadata::decode_remote_manifest(&expected_source_ref, &expected_content_version, manifest_json.as_bytes())
                    .map_err(str::to_owned)?;
                self.authorize_appearance_capture(&current, &owner_session_handle, &session_capture_handle, now_ms()?)?;
                Ok(json!({"native_generation":self.generation,"source_ref":manifest.source_ref,"content_version":manifest.content_version,"validated":true}))
            }
            Request::WorkspacePublicCredential {current,peer_handle,hello,client_version} => {
                self.verify_current_binding(&current)?;
                let contract=workspace_proof::ClientContract::from_version(client_version.as_deref().unwrap_or(workspace_proof::CLIENT_VERSION))?;
                let s=self.authenticated()?;
                let target=match (&peer_handle,&hello) {
                    (None,None)=>None,
                    (Some(handle),Some(hello))=>Some((self.workspace_peers.get(handle).ok_or("workspace.peer_handle_stale")?,hello)),
                    _=>return Err("workspace.request_invalid".to_owned()),
                };
                let (value,captured)=workspace_proof::public_credential(s.root_identity.identity(),&s.device,s.profile.personal_workspace_id(),self.generation,now_ms()?,target,contract)?;
                if let (Some(handle),Some(credential))=(peer_handle,captured) {
                    self.retire_appearance_peer(&handle);
                    self.workspace_peers.get_mut(&handle).ok_or("workspace.peer_handle_stale")?.capture_credential(credential);
                }
                Ok(value)
            }
            Request::WorkspaceVerifyPeer {current,peer} => {
                self.verify_current_binding(&current)?;
                let s=self.authenticated()?;
                let verified=workspace_proof::verify_peer(peer,s.root_identity.identity(),s.device.license(),now_ms()?)?;
                // Replace the same peer instead of accumulating a handle for every maintenance batch.
                self.workspace_peers.retain(|_,p|p.license.device_id()!=verified.license.device_id() || p.workspace_id!=verified.workspace_id);
                if self.appearance_control.as_ref().is_some_and(|slot| !self.workspace_peers.contains_key(slot.captured.peer_handle())) {
                    self.appearance_control = None;
                }
                if self.workspace_peers.len()>=8 {return Err("workspace.peer_capacity_exceeded".to_owned());}
                let handle=random_id()?;
                let value=verified.projection(self.generation,&handle);
                self.workspace_peers.insert(handle,verified);Ok(value)
            }
            Request::WorkspaceAuthorizePeer {current,peer_handle} => {
                self.verify_current_binding(&current)?;
                let peer=self.workspace_peers.get(&peer_handle).ok_or("workspace.peer_handle_stale")?;
                Ok(peer.projection(self.generation,&peer_handle))
            }
            Request::WorkspaceSessionContract {current,peer_handle} => {
                self.verify_current_binding(&current)?;
                self.workspace_peers.get(&peer_handle).ok_or("workspace.peer_handle_stale")?.session_contract(self.generation,&peer_handle)
            }
            Request::WorkspaceChallengeProof {current,peer_handle,hello,challenge} => {
                self.verify_current_binding(&current)?;
                let now=now_ms()?;
                self.workspace_challenges.retain(|_,expires|*expires>now);
                let replay=format!("{}:{}",hello.handshake_id,challenge.challenge_id);
                if self.workspace_challenges.contains_key(&replay) {return Err("workspace.challenge_consumed".to_owned());}
                if self.workspace_challenges.len()>=64 {return Err("workspace.challenge_capacity_exceeded".to_owned());}
                let s=self.authenticated()?;
                let peer=self.workspace_peers.get(&peer_handle).ok_or("workspace.peer_handle_stale")?;
                let proof=workspace_proof::challenge_proof(&hello,&challenge,peer,&s.device,now)?;
                self.workspace_peers.get_mut(&peer_handle).ok_or("workspace.peer_handle_stale")?.complete_proof();
                self.workspace_challenges.insert(replay,challenge.expires_at_unix_ms);
                Ok(json!({"proof":proof,"native_generation":self.generation}))
            }
            Request::SignXingshiArchive {current, receipt, input, namespace_certificate} => {
                self.verify_current_binding(&current)?;
                self.verify_backup_receipt(&receipt,&input.operation_id,&input.proposal_hash,ReauthPurpose::XingshiBackupExport)?;
                let s = self.authenticated()?;
                let value = xingshi_archive::sign_archive(&s.root_identity,s.profile.workspace_database_key(),
                    s.device.license().device_id().as_str(),input,&receipt,now_ms()?,namespace_certificate.as_ref())?;
                serde_json::to_value(value).map_err(|_|"identity.xingshi.certificate_invalid".to_owned())
            }
            Request::VerifyXingshiArchive {attestation} => {
                xingshi_archive::verify_archive(&self.authenticated()?.root_identity,&attestation)?;
                Ok(json!({"binding":attestation.binding,"attestation_sha256":xingshi_archive::certificate_sha256(&attestation)?}))
            }
            Request::PrepareXingshiNamespace {current, receipt, input} => {
                self.verify_current_binding(&current)?;
                self.verify_backup_receipt(&receipt,&input.operation_id,&input.proposal_hash,ReauthPurpose::XingshiBackupImport)?;
                let s = self.authenticated()?;
                let value = xingshi_archive::prepare_namespace(&s.root_identity,s.profile.workspace_database_key(),
                    s.device.license().device_id().as_str(),input,&receipt,now_ms()?)?;
                serde_json::to_value(value).map_err(|_|"identity.xingshi.certificate_invalid".to_owned())
            }
            Request::VerifyXingshiNamespace {certificate} => {
                let s = self.authenticated()?;
                xingshi_archive::verify_namespace(&s.root_identity,s.profile.workspace_database_key(),
                    s.device.license().device_id().as_str(),&certificate)?;
                Ok(json!({"binding":certificate.binding,"certificate_sha256":xingshi_archive::certificate_sha256(&certificate)?}))
            }
            Request::AuthorizeXingshiNamespace {current, certificate, data_workspace_id, data_source_scope_id, action} => {
                self.verify_current_binding(&current)?;
                let s = self.authenticated()?;
                xingshi_archive::verify_namespace(&s.root_identity,s.profile.workspace_database_key(),
                    s.device.license().device_id().as_str(),&certificate)?;
                xingshi_archive::namespace_authorizes(&certificate,&data_workspace_id,&data_source_scope_id,&action)?;
                Ok(json!({"data_workspace_id":data_workspace_id,"data_source_scope_id":data_source_scope_id,
                    "activation_generation":certificate.binding.activation_generation,
                    "certificate_sha256":xingshi_archive::certificate_sha256(&certificate)?,
                    "auth_session_id":s.session_id,"generation":self.generation}))
            }
            Request::SealXingshiMigrationContainer {current,receipt,operation_id,proposal_hash,input_path,input_sha256}=>
                self.seal_migration(current,receipt,operation_id,proposal_hash,input_path,input_sha256),
            Request::OpenXingshiMigrationContainer {current,receipt,operation_id,proposal_hash,input_path,input_sha256,authorization_proposal}=>
                self.open_migration(current,receipt,operation_id,proposal_hash,input_path,input_sha256,authorization_proposal),
            Request::ReleaseXingshiMigrationContainer {current,operation_id}=>self.release_migration(current,operation_id),
            Request::RememberLogin{duration_days}=>self.remember_login(duration_days),
            Request::RememberLoginStatus=> {self.inspect_resume_state();Ok(self.remembered_login.clone())},
            Request::ForgetRememberedLogin=>self.forget_resume(),
            Request::ResumeLogin=> {
                self.require_locked()?;
                let result=self.prepare_restore_login().map(|prepared|self.publish_session(prepared));
                if let Err(code)=&result {self.failed_resume(code);}
                result
            }
        }
    }
}

#[cfg(all(test,feature="host-resume-tests"))]
#[path="resume_host_tests.rs"]
mod resume_host_tests;

#[cfg(test)]
#[path="xingshi_archive_host_tests.rs"]
mod xingshi_archive_host_tests;

#[cfg(test)]
#[path="host_lifecycle_tests.rs"]
mod host_lifecycle_tests;

#[cfg(test)]
#[path = "migration_host_tests.rs"]
mod migration_host_tests;
