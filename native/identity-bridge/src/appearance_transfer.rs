//! Typed control-only integration with the original appearance transfer client.
//! No JSON request can construct these captures. The original private PDI owner
//! must authorize its successful session and current native scope before calling
//! capture, and recheck that same owner before/after any future network I/O.

use serde_json::Value;
use yichen_contracts::{
    AuthenticatedTransferContext, PdiHostSourceRefV1, PdiSoftwareSourceRefV1,
    PersonalAppearanceTransferBinding, RemoteAuthenticatedSession,
    RemoteAuthenticatedSessionKind, RemoteRequestEnvelope, TransferActor,
    TransferEnqueueRequest, TransferManagementRequest as Action,
    TransferManagementResponse as Response,
};
use yichen_identity::{DeviceLicense, IdentityLocalProfile, PersonIdentity};
use yichen_interconnect::client::{
    PersonalAppearanceTransferExpectation, decode_personal_appearance_transfer_response,
    personal_appearance_transfer_request, validate_personal_appearance_transfer_response,
};

use crate::workspace_proof::{self, VerifiedPeer};

type Result<T> = std::result::Result<T, &'static str>;

/// Native references, not deserialized current/source/role assertions. Host must
/// first run its original current-binding check; these references then come from
/// its held Session and original peer map, never from a response or UI profile.
pub(crate) struct NativeAppearanceScope<'a> {
    pub generation: u64,
    pub auth_session_id: &'a str,
    pub identity: &'a PersonIdentity,
    pub device: &'a DeviceLicense,
    pub profile: &'a IdentityLocalProfile,
    pub peer_handle: &'a str,
    pub peer: &'a VerifiedPeer,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct CapturedAppearanceSession {
    generation: u64,
    auth_session_id: String,
    workspace_database_key: String,
    peer_handle: String,
    credential_binding: String,
    peer_certificate: String,
    peer_fingerprint: String,
    host: PdiHostSourceRefV1,
    local_source: PdiSoftwareSourceRefV1,
    session: RemoteAuthenticatedSession,
}

impl CapturedAppearanceSession {
    /// Only the original private successful-session owner may call this. A raw
    /// RemoteAuthenticatedSession is data, not evidence that TLS authenticated.
    /// Host exposes this only to the original private successful-session owner;
    /// neither workspace_invoke nor a component may construct that owner evidence.
    pub(crate) fn capture_after_private_pdi_success(
        scope: NativeAppearanceScope<'_>,
        session: &RemoteAuthenticatedSession,
        credential_binding: &str,
        now: u64,
    ) -> Result<Self> {
        if scope.generation == 0 || scope.auth_session_id.is_empty()
            || scope.profile.person_id() != scope.identity.person_id()
        {
            return Err("identity.authenticated_scope_mismatch");
        }
        scope.device.verify(scope.identity).map_err(|_| "workspace.local_license_invalid")?;
        scope.peer.license.verify(scope.identity).map_err(|_| "workspace.peer_root_mismatch")?;
        let native = scope.peer.session_contract(scope.generation, scope.peer_handle)
            .map_err(|_| "workspace.session_contract_unproven")?;
        if native["client_version"] != workspace_proof::CLIENT_VERSION_V3
            || native["capabilities"] != serde_json::json!(workspace_proof::CAPABILITIES_V3)
            || native["credential_binding"].as_str() != Some(credential_binding)
            || credential_binding.len() != 64
            || !credential_binding.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        {
            return Err("workspace.incompatible");
        }
        session.validate().map_err(|_| "workspace.session_invalid")?;
        if session.kind != RemoteAuthenticatedSessionKind::TrustedDevice
            || session.server_id.is_some() || session.member_id.is_some()
            || session.person_id != scope.identity.person_id().as_str()
            || session.device_id != scope.device.device_id().as_str()
            || session.workspace_id != scope.peer.workspace_id
            || !workspace_proof::ClientContract::V3.validates(&session.granted_capabilities)
        {
            return Err("workspace.session_binding_mismatch");
        }
        let captured = Self {
            generation: scope.generation,
            auth_session_id: scope.auth_session_id.to_owned(),
            workspace_database_key: scope.profile.workspace_database_key().to_owned(),
            peer_handle: scope.peer_handle.to_owned(),
            credential_binding: credential_binding.to_owned(),
            peer_certificate: scope.peer.certificate.clone(),
            peer_fingerprint: scope.peer.fingerprint.clone(),
            host: PdiHostSourceRefV1 {
                person_id: scope.peer.license.person_id().as_str().to_owned(),
                device_id: scope.peer.license.device_id().as_str().to_owned(),
                source_workspace_id: scope.peer.workspace_id.clone(),
            },
            local_source: PdiSoftwareSourceRefV1 {
                person_id: scope.identity.person_id().as_str().to_owned(),
                device_id: scope.device.device_id().as_str().to_owned(),
                source_workspace_id: scope.profile.personal_workspace_id().to_owned(),
                software_id: "beichen".to_owned(),
            },
            session: session.clone(),
        };
        captured.host.validate().map_err(|_| "workspace.source_mismatch")?;
        captured.local_source.validate().map_err(|_| "workspace.source_mismatch")?;
        captured.live(now)?;
        Ok(captured)
    }

    fn live(&self, now: u64) -> Result<()> {
        if now == 0 || self.session.created_at_unix_ms > now.saturating_add(60_000)
            || now >= self.session.idle_expires_at_unix_ms || now >= self.session.expires_at_unix_ms
            || self.session.idle_expires_at_unix_ms > now.saturating_add(16 * 60 * 1000)
            || self.session.expires_at_unix_ms > self.session.created_at_unix_ms.saturating_add(8 * 60 * 60 * 1000)
        {
            return Err("workspace.session_expired");
        }
        Ok(())
    }

    pub(crate) fn require_same_current(&self, current: &Self, now: u64) -> Result<()> {
        if self != current { return Err("workspace.scope_changed"); }
        self.live(now)
    }

    /// A new private successful session may only observe the original source.
    pub(crate) fn require_recovery_current(&self, current: &Self, now: u64) -> Result<()> {
        current.live(now)?;
        if self.workspace_database_key != current.workspace_database_key
            || self.host != current.host || self.local_source != current.local_source
            || self.peer_certificate != current.peer_certificate
            || self.peer_fingerprint != current.peer_fingerprint
        {
            return Err("workspace.source_mismatch");
        }
        Ok(())
    }

    pub(crate) fn peer_handle(&self) -> &str { &self.peer_handle }

    pub(crate) fn person_id(&self) -> &str { &self.local_source.person_id }

    pub(crate) fn host_source_ref(&self) -> &PdiHostSourceRefV1 { &self.host }
    pub(crate) fn local_source_ref(&self) -> &PdiSoftwareSourceRefV1 { &self.local_source }
    pub(crate) fn remote_session(&self) -> &RemoteAuthenticatedSession { &self.session }

    /// Rebuild only from the original immutable session snapshot and live native
    /// references. A new response/session cannot refill an old captured wrapper.
    pub(crate) fn revalidate(&self, scope: NativeAppearanceScope<'_>, now: u64) -> Result<Self> {
        let current = Self::capture_after_private_pdi_success(scope, &self.session, &self.credential_binding, now)?;
        self.require_same_current(&current, now)?;
        Ok(current)
    }

    /// Binding must come from the original authorized manifest/selected-source
    /// owner. It is frozen before Enqueue, never populated from its response.
    pub(crate) fn capture_task(
        &self, binding: PersonalAppearanceTransferBinding, enqueue: TransferEnqueueRequest, now: u64,
    ) -> Result<CapturedAppearanceTask> {
        self.live(now)?;
        if binding.host_source_ref != self.host { return Err("workspace.source_mismatch"); }
        if matches!(&enqueue.resource, yichen_contracts::TransferResourceRequest::PersonalAppearanceUpload { .. })
            && binding.source_ref != self.local_source {
            return Err("workspace.source_mismatch");
        }
        let context = AuthenticatedTransferContext {
            source_id: PersonalAppearanceTransferBinding::source_namespace(&self.host, &binding.source_ref)
                .map_err(|_| "workspace.source_mismatch")?,
            actor: TransferActor::TrustedDevice {
                owner_id: self.local_source.person_id.clone(), device_id: self.local_source.device_id.clone(),
            },
            session_binding: self.session.session_id.clone(),
            connection_epoch: self.session.policy_generation,
        };
        let expected = PersonalAppearanceTransferExpectation::from_enqueue(context, binding, &enqueue)?;
        Ok(CapturedAppearanceTask { session: self.clone(), expected, enqueue, remote_task_observed: false })
    }
}

/// In-memory correlation only, not a new task/status queue or serializable grant.
#[derive(Clone)]
pub(crate) struct CapturedAppearanceTask {
    session: CapturedAppearanceSession,
    expected: PersonalAppearanceTransferExpectation,
    enqueue: TransferEnqueueRequest,
    remote_task_observed: bool,
}

impl CapturedAppearanceTask {
    pub(crate) fn enqueue_request(&self) -> &TransferEnqueueRequest { &self.enqueue }

    pub(crate) fn binding(&self) -> &PersonalAppearanceTransferBinding { &self.expected.binding }

    pub(crate) fn session_deadline(&self) -> u64 {
        self.session.session.idle_expires_at_unix_ms.min(self.session.session.expires_at_unix_ms)
    }

    pub(crate) fn revalidate(&self, current: &CapturedAppearanceSession, now: u64) -> Result<()> {
        self.session.require_same_current(current, now)
    }

    pub(crate) fn validate_response(&self, action: &Action, response: &Response, now: u64) -> Result<()> {
        self.validate_action(action)?;
        validate_personal_appearance_transfer_response(response, action, &self.expected, now)
    }

    pub(crate) fn descriptor(&self) -> &yichen_contracts::UnifiedTransferDescriptor {
        &self.expected.descriptor
    }

    pub(crate) fn same_task(&self, other: &Self) -> bool {
        self.session == other.session && self.expected.context == other.expected.context
            && self.expected.binding == other.expected.binding && self.expected.descriptor == other.expected.descriptor
            && self.enqueue == other.enqueue
    }

    pub(crate) fn belongs_to_session(&self, session: &CapturedAppearanceSession) -> bool {
        self.session == *session
    }

    pub(crate) fn has_observed_remote_task(&self) -> bool { self.remote_task_observed }

    /// The original private decode owner records this only after a correlated
    /// exchange. A pre-Enqueue expected descriptor is not proof a Task exists.
    pub(crate) fn observe_task_response(&mut self, current: &CapturedAppearanceSession,
        action: &Action, response: &Response, now: u64) -> Result<()> {
        self.revalidate(current, now)?;
        self.validate_response(action, response, now)?;
        if matches!(response, Response::Enqueued { .. } | Response::Task { .. }) {
            self.remote_task_observed = true;
        }
        Ok(())
    }

    /// The caller cannot choose an action, identity, descriptor or new binding.
    pub(crate) fn prepare_readonly_recovery(
        &self, current: &CapturedAppearanceSession, now: u64,
    ) -> Result<PreparedAppearanceRecoveryQuery> {
        self.session.require_recovery_current(current, now)?;
        if !self.remote_task_observed { return Err("workspace.appearance_recovery_unavailable"); }
        if self.descriptor().direction != yichen_contracts::TransferDirection::Upload
            || self.binding().source_ref != self.session.local_source
            || self.binding().host_source_ref != self.session.host
        {
            return Err("workspace.source_mismatch");
        }
        let action = Action::Query { identity: self.descriptor().identity.clone() };
        self.validate_action(&action)?;
        let request = personal_appearance_transfer_request(
            &current.host.source_workspace_id, &current.session.session_id, &action, now,
        )?;
        Ok(PreparedAppearanceRecoveryQuery { original: self.clone(), current: current.clone(), action, request })
    }

    fn validate_action(&self, action: &Action) -> Result<()> {
        action.validate().map_err(|_| "transfer.invalid_request")?;
        let identity = match action {
            Action::Enqueue { request } => {
                if request != &self.enqueue { return Err("transfer.invalid_request"); }
                None
            }
            Action::Queue { .. } => {
                if self.expected.binding.source_ref != self.session.local_source {
                    return Err("workspace.source_mismatch");
                }
                None
            }
            Action::Query { identity } | Action::RenewTicket { identity } | Action::Pause { identity, .. }
            | Action::Resume { identity, .. } | Action::Cancel { identity, .. } | Action::FinishUpload { identity, .. }
            | Action::VerifiedRanges { identity, .. } => Some(identity),
            Action::PrepareReceiverCommit { proof } => {
                if proof.claims.context != self.expected.context || proof.claims.descriptor != self.expected.descriptor {
                    return Err("transfer.invalid_request");
                }
                Some(&proof.claims.descriptor.identity)
            }
            Action::ReceiverReceipt { proof } => {
                if proof.claims.acceptance.claims.context != self.expected.context
                    || proof.claims.acceptance.claims.descriptor != self.expected.descriptor {
                    return Err("transfer.invalid_request");
                }
                Some(&proof.claims.receipt.identity)
            }
        };
        if identity.is_some_and(|value| value != &self.expected.descriptor.identity) {
            return Err("transfer.invalid_request");
        }
        Ok(())
    }

    pub(crate) fn prepare(
        &self, current: &CapturedAppearanceSession, action: Action, now: u64,
    ) -> Result<PreparedAppearanceControl> {
        self.session.require_same_current(current, now)?;
        self.validate_action(&action)?;
        let request = personal_appearance_transfer_request(
            &self.session.host.source_workspace_id, &self.session.session.session_id, &action, now,
        )?;
        Ok(PreparedAppearanceControl { task: self.clone(), action, request })
    }
}

/// Not deserializable and no generic action setter. The private owner must also
/// recheck its current sealed socket around the network exchange.
pub(crate) struct PreparedAppearanceRecoveryQuery {
    original: CapturedAppearanceTask,
    current: CapturedAppearanceSession,
    action: Action,
    request: RemoteRequestEnvelope<Value>,
}

impl PreparedAppearanceRecoveryQuery {
    pub(crate) fn request(&self) -> &RemoteRequestEnvelope<Value> { &self.request }

    pub(crate) fn decode(&self, current: &CapturedAppearanceSession, response: Value, now: u64)
        -> Result<AppearanceRecoveryObservation> {
        self.current.require_same_current(current, now)?;
        self.original.session.require_recovery_current(current, now)?;
        let response = decode_personal_appearance_transfer_response(response, &self.action, &self.original.expected, now)?;
        Ok(AppearanceRecoveryObservation { original: self.original.clone(), current: self.current.clone(), response })
    }
}

/// A correlated Query observation, never an ACK or publication authority.
pub(crate) struct AppearanceRecoveryObservation {
    original: CapturedAppearanceTask,
    current: CapturedAppearanceSession,
    response: Response,
}

impl AppearanceRecoveryObservation {
    pub(crate) fn original_task(&self) -> &CapturedAppearanceTask { &self.original }
    pub(crate) fn response(&self) -> &Response { &self.response }

    pub(crate) fn revalidate(&self, current: &CapturedAppearanceSession, now: u64) -> Result<()> {
        self.current.require_same_current(current, now)?;
        self.original.session.require_recovery_current(current, now)
    }
}

pub(crate) struct PreparedAppearanceControl {
    task: CapturedAppearanceTask,
    action: Action,
    request: RemoteRequestEnvelope<Value>,
}

impl PreparedAppearanceControl {
    pub(crate) fn request(&self) -> &RemoteRequestEnvelope<Value> { &self.request }
    pub(crate) fn action(&self) -> &Action { &self.action }

    pub(crate) fn decode(
        &self, current: &CapturedAppearanceSession, response: Value, now: u64,
    ) -> Result<Response> {
        self.task.session.require_same_current(current, now)?;
        decode_personal_appearance_transfer_response(response, &self.action, &self.task.expected, now)
    }
}

#[cfg(test)]
#[path = "appearance_transfer_golden_tests.rs"]
mod golden_tests;

#[cfg(test)]
#[path = "appearance_recovery_tests.rs"]
mod recovery_tests;
