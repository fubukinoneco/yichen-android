//! One bounded, session-local Personal publication correlation.
//!
//! This owns no queue, task execution, I/O, authority, selection or persistence.
//! The original Host must authorize the same native capture/current selection
//! before and after each exchange and keep the original transfer task slots.

use std::collections::BTreeSet;

use serde_json::Value;
use sha2::{Digest, Sha256};
use yichen_contracts::{
    PersonalAppearanceTransferBinding, RemoteRequestEffect, RemoteRequestEnvelope,
    TransferEnqueueRequest, TransferManagementRequest as Action,
    TransferManagementResponse as Response, TransferResourceRequest, UnifiedTransferState,
};

use crate::appearance_metadata::AppearanceMetadata;
use crate::appearance_publish::{
    AppearancePublishPlan, AppearancePublishProbe, AppearancePublishReply,
    PreparedAppearancePublishControl,
};
use crate::appearance_transfer::{AppearanceRecoveryObservation, CapturedAppearanceSession, CapturedAppearanceTask};

type Result<T> = std::result::Result<T, &'static str>;
const INVALID_STATE: &str = "workspace.appearance_publish_state_invalid";
const PREPARED_BUSY: &str = "workspace.appearance_prepared_busy";
const PREPARED_STALE: &str = "workspace.appearance_prepared_stale";

#[derive(Clone, Copy)]
enum ControlStep { Probe, Part(usize), Commit }

struct PendingControl {
    step: ControlStep,
    control: PreparedAppearancePublishControl,
}

/// Ordinary typed materials for one original Host task slot, not an Enqueue
/// execution or a grant. There is deliberately no serializable constructor.
pub(crate) struct AppearancePublicationAssetPlan {
    pub(crate) binding: PersonalAppearanceTransferBinding,
    pub(crate) enqueue: TransferEnqueueRequest,
    pub(crate) captured: CapturedAppearanceTask,
}

/// Only immutable native-capture equality and original typed decoders can
/// advance this correlation. None of its state is deserializable or a grant.
pub(crate) struct AppearancePublicationOwner {
    captured: CapturedAppearanceSession,
    plan: AppearancePublishPlan,
    pending: Option<PendingControl>,
    probe: Option<AppearancePublishProbe>,
    next_part: usize,
    missing: Option<BTreeSet<String>>,
    issued_assets: BTreeSet<String>,
    completed_assets: BTreeSet<String>,
    recovered_completed_assets: BTreeSet<String>,
    committed: Option<Value>,
    observation: Option<crate::appearance_observation::PublicationObservation>,
}

impl AppearancePublicationOwner {
    pub(crate) fn capture(
        current: &CapturedAppearanceSession, manifest: &AppearanceMetadata, now: u64,
    ) -> Result<Self> {
        current.require_same_current(current, now)?;
        let plan = AppearancePublishPlan::new(current.local_source_ref(), manifest)?;
        Ok(Self { captured: current.clone(), plan, pending: None, probe: None,
            next_part: 0, missing: None, issued_assets: BTreeSet::new(),
            completed_assets: BTreeSet::new(), recovered_completed_assets: BTreeSet::new(), committed: None, observation: None })
    }

    pub(crate) fn source_ref(&self) -> &yichen_contracts::PdiSoftwareSourceRefV1 { self.plan.source_ref() }
    pub(crate) fn content_version(&self) -> &str { self.plan.content_version() }
    pub(crate) fn part_count(&self) -> usize { self.plan.part_count() }
    pub(crate) fn has_probe(&self) -> bool { self.probe.is_some() }
    pub(crate) fn next_part(&self) -> usize { self.next_part }
    pub(crate) fn missing_asset_ids(&self) -> Option<&BTreeSet<String>> { self.missing.as_ref() }
    pub(crate) fn remaining_asset_ids(&self) -> Option<Vec<String>> {
        self.missing.as_ref().map(|ids| ids.difference(&self.completed_assets).cloned().collect())
    }
    pub(crate) fn is_published(&self) -> bool {
        self.committed.is_some() || self.probe.as_ref().is_some_and(AppearancePublishProbe::matches)
    }

    pub(crate) fn begin_observation(&mut self, generation: u64, epoch: u64, manifest: &[u8], publication: &str) {
        if self.observation.is_none() {
            self.observation = crate::appearance_observation::PublicationObservation::new("personal",
                (self.captured.host_source_ref(),self.captured.local_source_ref()),
                &self.captured.remote_session().session_id,generation,epoch,self.plan.content_version(),
                &crate::appearance_observation::bytes_digest(manifest),self.plan.assets().len());
            if self.observation.as_mut().is_some_and(|row|!row.bind_instance(publication)) { self.observation=None; }
        }
    }
    pub(crate) fn observation(&mut self, call: &'static str) -> Option<Value> {
        self.observation.as_mut().and_then(|row| row.snapshot(call))
    }
    pub(crate) fn incomplete_observation(&mut self) {
        if let Some(row) = self.observation.as_mut() { row.incomplete(); }
    }
    pub(crate) fn observe_upload(&mut self, task: &CapturedAppearanceTask,
        ranges: crate::appearance_observation::RangeObservation, success: bool) {
        if let Some(row) = self.observation.as_mut() {
            row.task(&task.descriptor().identity,&task.enqueue_request().operation_id,&task.binding().asset.sha256);
            row.ranges(ranges,success);
        }
    }

    pub(crate) fn recovered_completed_asset_ids(&self) -> &BTreeSet<String> { &self.recovered_completed_assets }

    pub(crate) fn require_readonly_recovery_current(&self, current: &CapturedAppearanceSession, now: u64) -> Result<()> {
        self.captured.require_recovery_current(current, now)
    }

    /// Observation only: never consumed by write-stage readiness or commit.
    pub(crate) fn observe_recovered_asset(
        &mut self, current: &CapturedAppearanceSession, observation: &AppearanceRecoveryObservation, now: u64,
    ) -> Result<()> {
        observation.revalidate(current, now)?;
        let task = observation.original_task();
        let id = &task.binding().asset.asset_id;
        if !task.belongs_to_session(&self.captured) || !self.issued_assets.contains(id) {
            return Err("remote.response_binding_invalid");
        }
        let (binding, enqueue) = self.upload_material(id)?;
        if task.binding() != &binding || task.enqueue_request() != &enqueue {
            return Err("remote.response_binding_invalid");
        }
        if !matches!(observation.response(), Response::Task { task, receipt: Some(_), .. }
            if task.state == UnifiedTransferState::Completed) {
            return Err("transfer.effect_uncertain");
        }
        self.recovered_completed_assets.insert(id.clone());
        Ok(())
    }
    pub(crate) fn pending_request(&self) -> Option<&RemoteRequestEnvelope<Value>> {
        self.pending.as_ref().map(|pending| pending.control.request())
    }

    fn require_idle(&self, current: &CapturedAppearanceSession, now: u64) -> Result<()> {
        self.captured.require_same_current(current, now)?;
        if self.pending.is_some() { return Err(PREPARED_BUSY); }
        if self.is_published() { return Err(INVALID_STATE); }
        Ok(())
    }

    pub(crate) fn prepare_probe(
        &mut self, current: &CapturedAppearanceSession, now: u64,
    ) -> Result<&RemoteRequestEnvelope<Value>> {
        self.require_idle(current, now)?;
        if self.probe.is_some() { return Err(INVALID_STATE); }
        let control = self.plan.prepare_probe(current.remote_session(), now)?;
        self.pending = Some(PendingControl { step: ControlStep::Probe, control });
        Ok(self.pending_request().expect("installed publication correlation"))
    }

    pub(crate) fn prepare_part(
        &mut self, current: &CapturedAppearanceSession, index: usize, now: u64,
    ) -> Result<&RemoteRequestEnvelope<Value>> {
        self.require_idle(current, now)?;
        if self.probe.is_none() || index != self.next_part { return Err(INVALID_STATE); }
        let control = self.plan.prepare_part(current.remote_session(), index, now)?;
        self.pending = Some(PendingControl { step: ControlStep::Part(index), control });
        Ok(self.pending_request().expect("installed publication correlation"))
    }

    /// Only strict decoded metadata advances the cursor/CAS. Bad correlation,
    /// expiry or uncertain mutation replies retain the original pending request.
    pub(crate) fn decode(
        &mut self, current: &CapturedAppearanceSession, request_id: &str,
        response: Value, now: u64,
    ) -> std::result::Result<Value, (&'static str, bool)> {
        let pending = self.pending.as_ref().ok_or((PREPARED_STALE, false))?;
        let mutation = pending.control.request().effect == RemoteRequestEffect::Mutation;
        self.captured.require_same_current(current, now).map_err(|code| (code, mutation))?;
        if pending.control.request().request_id != request_id {
            return Err((PREPARED_STALE, mutation));
        }
        let reply = pending.control.decode(response)?;
        let step = pending.step;
        let value = reply.value().clone();
        match (step, reply) {
            (ControlStep::Probe, AppearancePublishReply::OwnProbe(probe)) => {
                if probe.matches() { if let Some(row)=self.observation.as_mut() { row.summary(0,true); } }
                self.probe = Some(probe);
            }
            (ControlStep::Part(index), AppearancePublishReply::Part(part)) if index == self.next_part => {
                if part.complete() {
                    if let Some(row)=self.observation.as_mut() { row.summary(part.missing_asset_ids().len(),false); }
                    self.missing = Some(part.missing_asset_ids().clone());
                }
                self.next_part += 1;
            }
            (ControlStep::Commit, AppearancePublishReply::Committed(_)) => {
                if let Some(row)=self.observation.as_mut() { row.published(); }
                self.committed = Some(value.clone());
            }
            _ => return Err((INVALID_STATE, mutation)),
        }
        self.pending = None;
        Ok(value)
    }

    /// Explicit owner retirement never clears probe/CAS, asset evidence or the
    /// part cursor, and does not prepare/send any replacement request.
    pub(crate) fn retire_prepared(
        &mut self, current: &CapturedAppearanceSession, request_id: &str, now: u64,
    ) -> Result<()> {
        self.captured.require_same_current(current, now)?;
        if self.pending_request().is_none_or(|request| request.request_id != request_id) {
            return Err(PREPARED_STALE);
        }
        self.pending = None;
        Ok(())
    }

    fn require_asset_stage(&self, current: &CapturedAppearanceSession, now: u64) -> Result<()> {
        self.require_idle(current, now)?;
        if self.probe.is_none() || self.next_part != self.plan.part_count() || self.missing.is_none() {
            return Err(INVALID_STATE);
        }
        Ok(())
    }

    fn upload_material(&self, asset_id: &str) -> Result<(PersonalAppearanceTransferBinding, TransferEnqueueRequest)> {
        if !self.missing.as_ref().is_some_and(|ids| ids.contains(asset_id)) { return Err(INVALID_STATE); }
        let asset = self.plan.assets().iter().find(|asset| asset.asset_id == asset_id).ok_or(INVALID_STATE)?;
        let binding = PersonalAppearanceTransferBinding {
            host_source_ref: self.captured.host_source_ref().clone(), source_ref: self.plan.source_ref().clone(),
            content_version: self.plan.content_version().to_owned(), asset: asset.clone(),
        };
        // Desktop transfer_host_runtime::operation_digest is SHA256 of these
        // original typed tuple bytes, not recursively canonicalized JSON.
        let tuple = ("personal-appearance-publish.v1", &binding.host_source_ref, &binding.source_ref,
            &self.captured.local_source_ref().source_workspace_id, &binding.content_version, &asset.asset_id);
        let bytes = serde_json::to_vec(&tuple).map_err(|_| "transfer.invalid_request")?;
        let operation_id = format!("{:x}", Sha256::digest(bytes));
        let enqueue = TransferEnqueueRequest { operation_id, chunk_bytes: 65_536,
            resource: TransferResourceRequest::PersonalAppearanceUpload {
                source_ref: binding.source_ref.clone(), content_version: binding.content_version.clone(),
                asset_id: asset.asset_id.clone(), source: binding.object().map_err(|_| "transfer.invalid_request")?,
            } };
        Ok((binding, enqueue))
    }

    /// Capacity in the original task owner must be checked first. Each missing
    /// asset is issued once; only that original task may be queried/recovered.
    pub(crate) fn preview_asset(
        &self, current: &CapturedAppearanceSession, asset_id: &str, now: u64,
    ) -> Result<AppearancePublicationAssetPlan> {
        self.require_asset_stage(current, now)?;
        if self.issued_assets.contains(asset_id) { return Err("workspace.appearance_asset_already_issued"); }
        let (binding, enqueue) = self.upload_material(asset_id)?;
        let captured = self.captured.capture_task(binding.clone(), enqueue.clone(), now)?;
        Ok(AppearancePublicationAssetPlan { binding, enqueue, captured })
    }

    pub(crate) fn prepare_asset(
        &mut self, current: &CapturedAppearanceSession, asset_id: &str, now: u64,
    ) -> Result<AppearancePublicationAssetPlan> {
        let material = self.preview_asset(current,asset_id,now)?;
        self.issued_assets.insert(asset_id.to_owned());
        if let Some(row)=self.observation.as_mut() {
            row.task(&material.captured.descriptor().identity,&material.enqueue.operation_id,&material.binding.asset.sha256);
        }
        Ok(material)
    }

    /// Call only with the original task slot's correlated strict decode result.
    /// This repeats its typed validator; neither raw Completed JSON nor a
    /// receipt with merely matching asset bytes can advance this owner.
    pub(crate) fn mark_asset_completed(
        &mut self, current: &CapturedAppearanceSession, task: &CapturedAppearanceTask,
        action: &Action, response: &Response, now: u64,
    ) -> Result<()> {
        self.require_asset_stage(current, now)?;
        let id = &task.binding().asset.asset_id;
        if !self.issued_assets.contains(id) { return Err(INVALID_STATE); }
        let (binding, enqueue) = self.upload_material(id)?;
        let original = self.captured.capture_task(binding, enqueue, now)?;
        if !original.same_task(task) { return Err("remote.response_binding_invalid"); }
        task.revalidate(current, now)?;
        task.validate_response(action, response, now)?;
        if !matches!(response, Response::Task { task, receipt: Some(_), .. } if task.state == UnifiedTransferState::Completed) {
            return Err("transfer.effect_uncertain");
        }
        self.completed_assets.insert(id.clone());
        if let Some(row)=self.observation.as_mut() {
            if let Response::Task {receipt:Some(receipt),..}=response { row.receipt(receipt); }
        }
        Ok(())
    }

    pub(crate) fn prepare_commit(
        &mut self, current: &CapturedAppearanceSession, now: u64,
    ) -> Result<&RemoteRequestEnvelope<Value>> {
        self.require_asset_stage(current, now)?;
        if !self.missing.as_ref().expect("checked asset stage").iter().all(|id| self.completed_assets.contains(id)) {
            return Err("transfer.effect_uncertain");
        }
        let control = self.plan.prepare_commit(current.remote_session(), self.probe.as_ref().expect("checked asset stage"), now)?;
        self.pending = Some(PendingControl { step: ControlStep::Commit, control });
        Ok(self.pending_request().expect("installed publication correlation"))
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::collections::BTreeMap;
    use std::path::PathBuf;
    use std::sync::Mutex;
    use serde::Deserialize;
    use serde_json::json;
    use yichen_contracts::{RemoteAuthenticatedSession, RemoteAuthenticatedSessionKind,
        TransferActor, TransferCommitReceipt, TransferCommitStatus, TransferTaskCategory, TransferTaskStatus};
    use yichen_identity::{DeviceRegistrationService, DeviceType, FormalIdentityPackageService,
        IdentityLocalProfile, IdentityProfileService, ProtectedSecretRef, ProtectedSecretStore,
        ProtectedSecretStoreError, ProtectedSecretStoreErrorKind, RegisteredDevice,
        SecretBytes, SecretInput, SignatureDomain, UnlockedFormalIdentity};
    use crate::appearance_metadata::decode_remote_manifest;
    use crate::appearance_transfer::NativeAppearanceScope;
    use crate::workspace_proof::{self, VerifiedPeer};

    pub(crate) const NOW: u64 = 1_000_000;

    #[derive(Default)]
    struct TestStore(Mutex<BTreeMap<String, Vec<u8>>>);
    impl ProtectedSecretStore for TestStore {
        fn store_new(&self, key: &ProtectedSecretRef, secret: &SecretBytes) -> std::result::Result<(), ProtectedSecretStoreError> {
            let mut values = self.0.lock().unwrap();
            if values.contains_key(key.as_str()) { return Err(ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::AlreadyExists)); }
            values.insert(key.as_str().to_owned(), secret.expose().to_vec());
            Ok(())
        }
        fn load(&self, key: &ProtectedSecretRef) -> std::result::Result<SecretBytes, ProtectedSecretStoreError> {
            let value = self.0.lock().unwrap().get(key.as_str()).cloned()
                .ok_or_else(|| ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;
            SecretBytes::from_bytes(value).map_err(|_| ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::InvalidSecret))
        }
        fn delete(&self, key: &ProtectedSecretRef) -> std::result::Result<(), ProtectedSecretStoreError> {
            self.0.lock().unwrap().remove(key.as_str())
                .ok_or_else(|| ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;
            Ok(())
        }
    }

    // Real root/device/profile/peer services; the successful remote session is
    // a labelled private-owner fixture, never evidence of TLS, H2 or PNG bytes.
    pub(crate) struct Fixture {
        root: PathBuf,
        identity: UnlockedFormalIdentity,
        local: RegisteredDevice,
        profile: IdentityLocalProfile,
        peer: VerifiedPeer,
        session: RemoteAuthenticatedSession,
        credential: String,
    }
    impl Fixture {
        fn base() -> PathBuf { PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/appearance-publication-owner") }
        fn new() -> Self {
            std::fs::create_dir_all(Self::base()).unwrap();
            let root = Self::base().canonicalize().unwrap().join(yichen_interconnect::client::random_hex::<16>().unwrap());
            std::fs::create_dir(&root).unwrap();
            let password = SecretInput::from_utf8("Publication owner contract private password".into()).unwrap();
            let mut creation = FormalIdentityPackageService::new().create_at_path(&root.join("person.yid"), "publication-owner", "Publication owner", &password, NOW-1000).unwrap();
            creation.confirm_backup();
            let identity = creation.into_unlocked().unwrap();
            let store = TestStore::default();
            let devices = DeviceRegistrationService::new(&store);
            let local = devices.register_current_device(&root.join("phone.ydevice"), &identity, "Phone", DeviceType::Phone, NOW-500).unwrap();
            let remote = devices.register_current_device(&root.join("host.ydevice"), &identity, "Host", DeviceType::Desktop, NOW-500).unwrap();
            std::fs::create_dir(root.join("identities")).unwrap();
            std::fs::create_dir(root.join("workspaces")).unwrap();
            let profile = IdentityProfileService::new().open_or_create(&root.join("identities"), &root.join("workspaces"), identity.identity().person_id()).unwrap();
            let cert = [0x30u8; 32];
            let claims = workspace_proof::InvitationClaims { schema_version: 1,
                host_person_id: identity.identity().person_id().as_str().into(), host_device_id: remote.license().device_id().as_str().into(),
                workspace_id: "source-host-workspace".into(), display_name: "Source Host".into(), candidate_addresses: vec!["https://192.0.2.77:28450".into()],
                tls_certificate_der_base64: workspace_proof::encode_base64url(&cert), tls_certificate_sha256: format!("{:x}", Sha256::digest(cert)),
                host_device_license_base64: workspace_proof::encode_base64url(&remote.license().to_bytes().unwrap()), issued_at_unix_ms: NOW-100, expires_at_unix_ms: NOW+60_000 };
            let signed = remote.sign_device(&SignatureDomain::new("workspace.deviceinvite").unwrap(), &serde_json::to_vec(&claims).unwrap());
            let invitation = workspace_proof::Invitation { claims, host_device_signature: hex::encode(signed.as_bytes()) };
            let mut peer = workspace_proof::verify_peer(workspace_proof::PeerInput { invitation: Some(invitation), invitation_code: None, workspace_descriptor: None,
                device_license_base64: None, expected_device_id: Some(remote.license().device_id().as_str().into()),
                expected_workspace_id: Some("source-host-workspace".into()) }, identity.identity(), local.license(), NOW).unwrap();
            let version = workspace_proof::Version { major: 0, minor: 1 };
            let trace = workspace_proof::Trace { trace_id: "1".repeat(32), span_id: "2".repeat(16), parent_span_id: None };
            let hello = workspace_proof::Hello { protocol_support: workspace_proof::Support { minimum: version, current: version }, trace: trace.clone(),
                handshake_id: "publication-native-handshake".into(), target_workspace_id: peer.workspace_id.clone(),
                person_id: identity.identity().person_id().as_str().into(), device_id: local.license().device_id().as_str().into(),
                intent: "trusted_device_authentication".into(), requested_capabilities: workspace_proof::CAPABILITIES_V3.iter().map(|value| (*value).into()).collect(),
                client_nonce: "3".repeat(64), client_time_unix_ms: NOW };
            let (_, issued) = workspace_proof::public_credential(identity.identity(), &local, profile.personal_workspace_id(), 7, NOW,
                Some((&peer, &hello)), workspace_proof::ClientContract::V3).unwrap();
            peer.capture_credential(issued.unwrap());
            let challenge = workspace_proof::Challenge { protocol_version: version, trace, handshake_id: hello.handshake_id.clone(), challenge_id: "publication-native-challenge".into(),
                server_id: remote.license().device_id().as_str().into(), workspace_id: peer.workspace_id.clone(), server_nonce: "4".repeat(64),
                issued_at_unix_ms: NOW-100, expires_at_unix_ms: NOW+60_000 };
            workspace_proof::challenge_proof(&hello, &challenge, &peer, &local, NOW).unwrap();
            peer.complete_proof();
            let credential = peer.session_contract(7, "original-native-peer").unwrap()["credential_binding"].as_str().unwrap().to_owned();
            let session = RemoteAuthenticatedSession { schema_version: 1, session_id: "labelled-private-pdi-success".into(), kind: RemoteAuthenticatedSessionKind::TrustedDevice,
                server_id: None, workspace_id: peer.workspace_id.clone(), person_id: identity.identity().person_id().as_str().into(), device_id: local.license().device_id().as_str().into(),
                member_id: None, granted_capabilities: workspace_proof::CAPABILITIES_V3.iter().map(|value| (*value).into()).collect(), policy_generation: 17,
                created_at_unix_ms: NOW-100, idle_expires_at_unix_ms: NOW+900_000, expires_at_unix_ms: NOW+3_600_000 };
            Self { root, identity, local, profile, peer, session, credential }
        }
        fn capture(&self) -> CapturedAppearanceSession { self.capture_session(&self.session, 7, "original-native-auth", "original-native-peer") }
        fn capture_session(&self, session: &RemoteAuthenticatedSession, generation: u64, auth: &str, peer: &str) -> CapturedAppearanceSession {
            CapturedAppearanceSession::capture_after_private_pdi_success(NativeAppearanceScope { generation, auth_session_id: auth,
                identity: self.identity.identity(), device: self.local.license(), profile: &self.profile, peer_handle: peer, peer: &self.peer },
                session, &self.credential, NOW).unwrap()
        }
        fn manifest(&self, count: usize, padding: bool) -> AppearanceMetadata {
            #[derive(Deserialize)]
            struct Vector { source_ref: yichen_contracts::PdiSoftwareSourceRefV1, content_version: String, content_encoded: String }
            let vector: Vector = serde_json::from_str(include_str!("../../../tests/fixtures/pdi-origin-appearance-v3/personal-appearance-metadata-v1.json")).unwrap();
            let mut manifest = decode_remote_manifest(&vector.source_ref, &vector.content_version, vector.content_encoded.as_bytes()).unwrap();
            manifest.source_ref = self.capture().local_source_ref().clone();
            manifest.character["ownerId"] = json!(manifest.source_ref.person_id);
            let asset = manifest.assets[0].clone();
            manifest.assets = (1..=count).map(|index| yichen_contracts::PersonalAppearanceTransferAsset { asset_id: format!("{index:032x}"), ..asset.clone() }).collect();
            let images: Vec<_> = manifest.assets.iter().map(|asset| json!({"kind":"asset","assetRef":asset.asset_id,"width":2,"height":2})).collect();
            manifest.character["image"] = images[0].clone();
            manifest.character["otherImages"] = json!(images);
            if padding { manifest.character["padding"] = json!("\u{754c}".repeat(12_000)); }
            let mut character = manifest.character.clone();
            character.as_object_mut().unwrap().remove("ownerId");
            let assets: Vec<_> = manifest.assets.iter().map(|asset| json!({"asset_id":asset.asset_id,"sha256":asset.sha256,"byte_length":asset.byte_length,"mime_type":asset.mime_type})).collect();
            manifest.content_version = format!("{:x}", Sha256::digest(serde_json::to_vec(&json!({"character":character,"assets":assets})).unwrap()));
            manifest
        }
    }
    impl Drop for Fixture {
        fn drop(&mut self) {
            if Self::base().canonicalize().is_ok_and(|base| self.root.starts_with(base)) { let _ = std::fs::remove_dir_all(&self.root); }
        }
    }

    fn probe(owner: &mut AppearancePublicationOwner, current: &CapturedAppearanceSession, version: Option<&str>) {
        let request = owner.prepare_probe(current, NOW).unwrap().request_id.clone();
        let value = json!({"source_ref":owner.source_ref(),"content_version":version,"selection_revision":version,"matches":version==Some(owner.content_version())});
        owner.decode(current, &request, value, NOW).unwrap();
    }
    fn parts(owner: &mut AppearancePublicationOwner, current: &CapturedAppearanceSession, missing: &[String]) {
        for index in 0..owner.part_count() {
            let request = owner.prepare_part(current, index, NOW).unwrap().request_id.clone();
            let complete = index+1 == owner.part_count();
            let value = json!({"source_ref":owner.source_ref(),"content_version":owner.content_version(),"complete":complete,
                "missing_asset_ids":if complete {json!(missing)} else {json!([])}});
            owner.decode(current, &request, value, NOW).unwrap();
        }
    }
    pub(crate) fn completed(current: &CapturedAppearanceSession, task: &CapturedAppearanceTask) -> (Action, Response) {
        let descriptor = task.descriptor();
        let action = Action::Query { identity: descriptor.identity.clone() };
        let response = Response::Task { task: TransferTaskStatus { identity: descriptor.identity.clone(), category: TransferTaskCategory::Appearance,
            direction: descriptor.direction, state: UnifiedTransferState::Completed, total_bytes: descriptor.total_bytes, verified_bytes: descriptor.total_bytes,
            sent_bytes: descriptor.total_bytes, accepted_sequence: 1, revision: 5, display_name: None, owner: None, can_cancel: false, error: None }, acceptance: None,
            receipt: Some(TransferCommitReceipt { identity: descriptor.identity.clone(), status: TransferCommitStatus::Committed, object: descriptor.sink.clone(),
                storage_owner: "labelled-original-host-storage".into(), actor: TransferActor::TrustedDevice { owner_id: current.person_id().into(), device_id: current.local_source_ref().device_id.clone() },
                size_bytes: descriptor.total_bytes, sha256: descriptor.expected_sha256.clone().unwrap(), receipt_id: "labelled-original-commit".into() }) };
        let decoded = task.prepare(current, action.clone(), NOW).unwrap().decode(current, serde_json::to_value(response).unwrap(), NOW).unwrap();
        (action, decoded)
    }

    pub(crate) fn upload_fixture() -> (Fixture, CapturedAppearanceSession, AppearancePublicationAssetPlan) {
        let fixture = Fixture::new(); let current = fixture.capture(); let manifest = fixture.manifest(1, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap();
        probe(&mut owner, &current, None);
        let id = manifest.assets[0].asset_id.clone(); parts(&mut owner, &current, &[id.clone()]);
        let asset = owner.prepare_asset(&current, &id, NOW).unwrap();
        (fixture, current, asset)
    }

    #[test]
    fn appearance_observation_personal_original_metadata_complete_zero_is_source_bound() {
        let f=Fixture::new(); let current=f.capture(); let manifest=f.manifest(1,false);
        let mut owner=AppearancePublicationOwner::capture(&current,&manifest,NOW).unwrap();
        owner.begin_observation(7,11,b"labelled outgoing metadata bytes","labelled-original-publication");
        let start=owner.observation("capture").unwrap();
        assert!(start["publication_payload_bytes"].is_null());
        probe(&mut owner,&current,None); parts(&mut owner,&current,&[]);
        let request=owner.prepare_commit(&current,NOW).unwrap().clone();
        let committed=json!({"source_ref":owner.source_ref(),"content_version":owner.content_version(),
            "selection_revision":owner.content_version(),"committed":true});
        owner.decode(&current,&request.request_id,committed,NOW).unwrap();
        let row=owner.observation("decode").unwrap();
        assert_eq!(row["source_digest"],start["source_digest"]); assert_eq!(row["scope_digest"],start["scope_digest"]);
        assert_eq!(row["content_version"],manifest.content_version); assert_eq!(row["owner_epoch"],11);
        assert_eq!(row["manifest_sha256"],crate::appearance_observation::bytes_digest(b"labelled outgoing metadata bytes"));
        assert_eq!(row["native_scope_complete"],true); assert_eq!(row["publication_payload_bytes"],0);
        assert_eq!(row["upload_call_count"],0); assert_eq!(row["first_missing_asset_count"],0);
    }

    #[test]
    fn appearance_observation_partial_unknown_does_not_become_authority_or_receipt_bytes() {
        let f=Fixture::new(); let current=f.capture(); let manifest=f.manifest(1,false);
        let mut owner=AppearancePublicationOwner::capture(&current,&manifest,NOW).unwrap();
        owner.begin_observation(7,11,b"labelled outgoing metadata bytes","labelled-original-publication");
        probe(&mut owner,&current,None);
        let id=manifest.assets[0].asset_id.clone(); parts(&mut owner,&current,&[id.clone()]);
        let asset=owner.prepare_asset(&current,&id,NOW).unwrap();
        let mut ranges=crate::appearance_observation::RangeObservation::default();
        ranges.attempt(); ranges.confirmed(12); ranges.attempt(); ranges.skipped(9);
        owner.observe_upload(&asset.captured,ranges,false);
        let (action,response)=completed(&current,&asset.captured);
        owner.mark_asset_completed(&current,&asset.captured,&action,&response,NOW).unwrap();
        let request=owner.prepare_commit(&current,NOW).unwrap().clone();
        let committed=json!({"source_ref":owner.source_ref(),"content_version":owner.content_version(),
            "selection_revision":owner.content_version(),"committed":true});
        owner.decode(&current,&request.request_id,committed,NOW).unwrap();
        assert!(owner.is_published());
        let row=owner.observation("decode").unwrap();
        assert_eq!(row["native_scope_complete"],false); assert!(row["publication_payload_bytes"].is_null());
        assert_eq!(row["confirmed_payload_bytes"],12); assert_eq!(row["upload_call_count"],2);
        assert!(row["task_digest"].as_str().is_some()); assert!(row["receipt_digest"].as_str().is_some());
    }

    #[test]
    fn publication_owner_original_digest_enqueue_and_strict_completion_gate() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(1, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap();
        assert!(!owner.has_probe());
        assert!(owner.prepare_commit(&current, NOW).is_err());
        probe(&mut owner, &current, Some(&"f".repeat(64)));
        assert!(owner.has_probe());
        let id = manifest.assets[0].asset_id.clone(); parts(&mut owner, &current, &[id.clone()]);
        assert_eq!(owner.prepare_commit(&current, NOW).err().unwrap(), "transfer.effect_uncertain");
        let asset = owner.prepare_asset(&current, &id, NOW).unwrap();
        assert_eq!(asset.enqueue.chunk_bytes, 65_536);
        let host = current.host_source_ref(); let source = current.local_source_ref();
        let bytes = format!(r#"["personal-appearance-publish.v1",{{"person_id":"{}","device_id":"{}","source_workspace_id":"{}"}},{{"person_id":"{}","device_id":"{}","source_workspace_id":"{}","software_id":"beichen"}},"{}","{}","{}"]"#,
            host.person_id,host.device_id,host.source_workspace_id,source.person_id,source.device_id,source.source_workspace_id,source.source_workspace_id,manifest.content_version,id);
        assert_eq!(asset.enqueue.operation_id, format!("{:x}", Sha256::digest(bytes.as_bytes())));
        assert_eq!(asset.binding.source_ref, *source);
        let TransferResourceRequest::PersonalAppearanceUpload { source: object, .. } = &asset.enqueue.resource else { panic!("original upload resource"); };
        assert_eq!(object, &asset.binding.object().unwrap());
        assert_eq!(asset.captured.descriptor().identity.idempotency_key, asset.enqueue.operation_id);
        assert_ne!(asset.captured.descriptor().identity.source_id, current.remote_session().workspace_id);
        assert_eq!(owner.prepare_asset(&current, &id, NOW).err().unwrap(), "workspace.appearance_asset_already_issued");
        let (_, response) = completed(&current, &asset.captured);
        // Original Enqueue may already return a strictly decoded Completed Task.
        let action = Action::Enqueue { request: asset.enqueue };
        let response = asset.captured.prepare(&current, action.clone(), NOW).unwrap()
            .decode(&current, serde_json::to_value(response).unwrap(), NOW).unwrap();
        owner.mark_asset_completed(&current, &asset.captured, &action, &response, NOW).unwrap();
        let request = owner.prepare_commit(&current, NOW).unwrap().clone();
        assert_eq!(request.payload["expected_version"], "f".repeat(64));
        assert_eq!(request.operation, "pdi.appearance.publish.commit");
        let committed = json!({"source_ref":owner.source_ref(),"content_version":owner.content_version(),"selection_revision":owner.content_version(),"committed":true});
        assert_eq!(owner.decode(&current, &request.request_id, committed.clone(), NOW).unwrap(), committed);
        assert!(owner.is_published() && owner.pending_request().is_none());
        assert!(owner.prepare_probe(&current, NOW).is_err());
        assert!(owner.prepare_asset(&current, &id, NOW).is_err());
    }

    #[test]
    fn publication_owner_requires_each_missing_asset_and_original_task_not_another_operation() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(2, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap(); probe(&mut owner, &current, None);
        let ids: Vec<_> = manifest.assets.iter().map(|asset| asset.asset_id.clone()).collect(); parts(&mut owner, &current, &ids);
        let first = owner.prepare_asset(&current, &ids[0], NOW).unwrap();
        let second = owner.prepare_asset(&current, &ids[1], NOW).unwrap();
        let (action, response) = completed(&current, &first.captured);
        assert!(owner.mark_asset_completed(&current, &second.captured, &action, &response, NOW).is_err());
        let mut another_enqueue = first.enqueue; another_enqueue.operation_id = "another-native-operation".into();
        let another = current.capture_task(first.binding, another_enqueue, NOW).unwrap();
        let (other_action, other_response) = completed(&current, &another);
        assert!(owner.mark_asset_completed(&current, &another, &other_action, &other_response, NOW).is_err());
        owner.mark_asset_completed(&current, &first.captured, &action, &response, NOW).unwrap();
        assert_eq!(owner.remaining_asset_ids().unwrap(), vec![ids[1].clone()]);
        assert!(owner.prepare_commit(&current, NOW).is_err());
        let (action, response) = completed(&current, &second.captured);
        owner.mark_asset_completed(&current, &second.captured, &action, &response, NOW).unwrap();
        assert!(owner.remaining_asset_ids().unwrap().is_empty());
        assert!(owner.prepare_commit(&current, NOW).is_ok());
    }

    #[test]
    fn publication_owner_rejects_bad_completed_receipt_identity_sink_actor_hash_and_length() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(1, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap(); probe(&mut owner, &current, None);
        let id = manifest.assets[0].asset_id.clone(); parts(&mut owner, &current, &[id.clone()]);
        let asset = owner.prepare_asset(&current, &id, NOW).unwrap(); let (action, response) = completed(&current, &asset.captured);
        for field in ["identity", "sink", "actor", "sha", "length", "missing", "state", "task"] {
            let mut bad = response.clone(); let Response::Task { task: status, receipt, .. } = &mut bad else { unreachable!() };
            match field {
                "identity" => receipt.as_mut().unwrap().identity.transfer_id = "another-transfer".into(),
                "sink" => receipt.as_mut().unwrap().object.object_id = "another-sink".into(),
                "actor" => receipt.as_mut().unwrap().actor = TransferActor::TrustedDevice { owner_id: current.person_id().into(), device_id: "f".repeat(32) },
                "sha" => receipt.as_mut().unwrap().sha256 = "f".repeat(64),
                "length" => receipt.as_mut().unwrap().size_bytes += 1,
                "missing" => *receipt = None,
                "state" => { status.state = UnifiedTransferState::Committing; *receipt = None; },
                _ => status.identity.idempotency_key = "another-operation".into(),
            }
            assert!(owner.mark_asset_completed(&current, &asset.captured, &action, &bad, NOW).is_err(), "{field}");
            assert!(owner.completed_assets.is_empty()); assert!(owner.prepare_commit(&current, NOW).is_err());
        }
        owner.mark_asset_completed(&current, &asset.captured, &action, &response, NOW).unwrap();
        assert!(owner.prepare_commit(&current, NOW).is_ok());
    }

    #[test]
    fn publication_owner_incomplete_unknown_or_foreign_part_never_resets_pending_or_cursor() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(1, true);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap(); probe(&mut owner, &current, None);
        assert!(owner.part_count() > 1); assert!(owner.prepare_part(&current, 1, NOW).is_err());
        let request = owner.prepare_part(&current, 0, NOW).unwrap().request_id.clone();
        assert_eq!(owner.prepare_probe(&current, NOW).err().unwrap(), PREPARED_BUSY);
        let value = json!({"source_ref":owner.source_ref(),"content_version":owner.content_version(),"complete":true,"missing_asset_ids":["f".repeat(32)]});
        assert_eq!(owner.decode(&current, &request, value, NOW).unwrap_err(), ("transfer.effect_uncertain", true));
        assert_eq!(owner.pending_request().unwrap().request_id, request); assert_eq!(owner.next_part(), 0);
        assert_eq!(owner.decode(&current, "unknown-prepared", Value::Null, NOW).unwrap_err(), (PREPARED_STALE, true));
        assert_eq!(owner.pending_request().unwrap().request_id, request);
        let value = json!({"source_ref":owner.source_ref(),"content_version":owner.content_version(),"complete":false,"missing_asset_ids":[]});
        owner.decode(&current, &request, value, NOW).unwrap();
        for index in 1..owner.part_count() {
            assert!(owner.prepare_commit(&current, NOW).is_err());
            let request = owner.prepare_part(&current, index, NOW).unwrap().request_id.clone();
            let value = json!({"source_ref":owner.source_ref(),"content_version":owner.content_version(),"complete":false,"missing_asset_ids":[]});
            owner.decode(&current, &request, value, NOW).unwrap();
        }
        assert!(owner.missing_asset_ids().is_none() && owner.prepare_commit(&current, NOW).is_err());
        assert!(owner.prepare_asset(&current, &manifest.assets[0].asset_id, NOW).is_err());
    }

    #[test]
    fn publication_owner_same_version_probe_and_empty_missing_need_no_new_upload() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(1, false);
        let mut matched = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap();
        probe(&mut matched, &current, Some(&manifest.content_version));
        assert!(matched.is_published() && matched.pending_request().is_none());
        assert!(matched.prepare_part(&current, 0, NOW).is_err()); assert!(matched.prepare_commit(&current, NOW).is_err());
        assert!(matched.prepare_asset(&current, &manifest.assets[0].asset_id, NOW).is_err());
        let mut empty = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap(); probe(&mut empty, &current, None); parts(&mut empty, &current, &[]);
        assert!(empty.missing_asset_ids().unwrap().is_empty()); assert!(empty.issued_assets.is_empty());
        assert_eq!(empty.prepare_commit(&current, NOW).unwrap().payload["expected_version"], Value::Null);
    }

    #[test]
    fn publication_owner_session_generation_peer_and_new_source_cannot_refill_original_materials() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(1, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap();
        let request = owner.prepare_probe(&current, NOW).unwrap().request_id.clone();
        let mut changed_session = f.session.clone(); changed_session.session_id = "different-successful-session".into();
        let mut changed_policy = f.session.clone(); changed_policy.policy_generation += 1;
        for different in [f.capture_session(&changed_session, 7, "original-native-auth", "original-native-peer"),
            f.capture_session(&changed_policy, 7, "original-native-auth", "original-native-peer"),
            f.capture_session(&f.session, 8, "original-native-auth", "original-native-peer"),
            f.capture_session(&f.session, 7, "new-native-auth", "original-native-peer"),
            f.capture_session(&f.session, 7, "original-native-auth", "new-native-peer")] {
            assert_eq!(owner.retire_prepared(&different, &request, NOW).unwrap_err(), "workspace.scope_changed");
            assert_eq!(owner.decode(&different, &request, Value::Null, NOW).unwrap_err(), ("workspace.scope_changed", false));
            assert_eq!(owner.pending_request().unwrap().request_id, request);
            assert_eq!(owner.source_ref(), &manifest.source_ref); assert_eq!(owner.content_version(), manifest.content_version);
        }
        let mut foreign = manifest.clone(); foreign.source_ref.source_workspace_id = "another-local-workspace".into();
        assert_eq!(AppearancePublicationOwner::capture(&current, &foreign, NOW).err().unwrap(), "remote.request_context_changed");
        assert_eq!(owner.pending_request().unwrap().request_id, request);
        assert!(owner.retire_prepared(&current, "unknown-prepared", NOW).is_err());
        assert_eq!(owner.pending_request().unwrap().request_id, request);
        owner.retire_prepared(&current, &request, NOW).unwrap();
        assert!(owner.pending_request().is_none() && owner.probe.is_none() && owner.issued_assets.is_empty());
        assert!(owner.prepare_probe(&current, NOW).is_ok());
    }

    #[test]
    fn publication_owner_expiry_retains_pending_and_completion_never_crosses_session() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(1, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap(); probe(&mut owner, &current, None);
        let id = manifest.assets[0].asset_id.clone(); parts(&mut owner, &current, &[id.clone()]);
        let asset = owner.prepare_asset(&current, &id, NOW).unwrap(); let (action, response) = completed(&current, &asset.captured);
        let mut changed = f.session.clone(); changed.session_id = "different-successful-session".into();
        let different = f.capture_session(&changed, 7, "original-native-auth", "original-native-peer");
        assert_eq!(owner.mark_asset_completed(&different, &asset.captured, &action, &response, NOW).unwrap_err(), "workspace.scope_changed");
        assert!(owner.completed_assets.is_empty());
        owner.mark_asset_completed(&current, &asset.captured, &action, &response, NOW).unwrap();
        let request = owner.prepare_commit(&current, NOW).unwrap().request_id.clone();
        let expired = current.remote_session().idle_expires_at_unix_ms;
        assert_eq!(owner.decode(&current, &request, Value::Null, expired).unwrap_err(), ("workspace.session_expired", true));
        assert_eq!(owner.pending_request().unwrap().request_id, request);
        assert_eq!(owner.retire_prepared(&current, &request, expired).unwrap_err(), "workspace.session_expired");
        assert_eq!(owner.completed_assets.len(), 1); assert_eq!(owner.issued_assets.len(), 1);
    }

    #[test]
    fn publication_owner_declared_asset_bound_is_not_an_unbounded_second_queue() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(512, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap(); probe(&mut owner, &current, None);
        let ids: Vec<_> = manifest.assets.iter().map(|asset| asset.asset_id.clone()).collect(); parts(&mut owner, &current, &ids);
        for id in &ids { let _ = owner.prepare_asset(&current, id, NOW).unwrap(); }
        assert_eq!(owner.issued_assets.len(), 512); assert!(owner.completed_assets.is_empty());
        assert!(owner.prepare_asset(&current, &"f".repeat(32), NOW).is_err());
        assert!(owner.prepare_asset(&current, &ids[0], NOW).is_err());
        assert!(owner.prepare_commit(&current, NOW).is_err());
        assert!(AppearancePublicationOwner::capture(&current, &f.manifest(513, false), NOW).is_err());
    }

    #[test]
    fn publication_recovery_observation_never_advances_operational_completion_or_unknown() {
        let f = Fixture::new(); let current = f.capture(); let manifest = f.manifest(1, false);
        let mut owner = AppearancePublicationOwner::capture(&current, &manifest, NOW).unwrap();
        probe(&mut owner, &current, None);
        let id = manifest.assets[0].asset_id.clone(); parts(&mut owner, &current, &[id.clone()]);
        let mut asset = owner.prepare_asset(&current, &id, NOW).unwrap();
        let (action, response) = completed(&current, &asset.captured);
        asset.captured.observe_task_response(&current, &action, &response, NOW).unwrap();
        let observation = asset.captured.prepare_readonly_recovery(&current, NOW).unwrap()
            .decode(&current, serde_json::to_value(response).unwrap(), NOW).unwrap();
        owner.observe_recovered_asset(&current, &observation, NOW).unwrap();
        assert_eq!(owner.recovered_completed_asset_ids(), &BTreeSet::from([id.clone()]));
        assert!(owner.completed_assets.is_empty());
        assert_eq!(owner.remaining_asset_ids().unwrap(), vec![id]);
        assert_eq!(owner.prepare_commit(&current, NOW).err().unwrap(), "transfer.effect_uncertain");
        assert!(!owner.is_published());

        // Even an existing uncertain Commit remains frozen after observation.
        let (action, response) = completed(&current, &asset.captured);
        owner.mark_asset_completed(&current, &asset.captured, &action, &response, NOW).unwrap();
        let request = owner.prepare_commit(&current, NOW).unwrap().clone();
        owner.observe_recovered_asset(&current, &observation, NOW).unwrap();
        assert_eq!(owner.pending_request().unwrap(), &request);
        assert!(!owner.is_published());
    }
}
