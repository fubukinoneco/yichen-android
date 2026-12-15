//! The only Server signer integration; always entered under the native Host lock.
use super::*;
use crate::server_member_abi::{NativeScope, RegistrationInput};
use yichen_contracts::*;

impl Host {
    pub(crate) fn server_media_root(&mut self,scope:&NativeScope)->Result<PathBuf> {
        self.server_check(scope)?;
        Ok(self.authenticated()?.profile.paths().identity_directory().join("mobile_runtime").join("documents").join("deliveries"))
    }
    pub(crate) fn server_media_stream(&mut self,scope:&NativeScope,claims:TransferReceivedStreamClaims)->Result<TransferReceivedStreamProof> {
        self.server_check(scope)?;
        if claims.receiver.device_id!=scope.device_id {return Err("identity.authenticated_scope_mismatch".into());}
        yichen_interconnect::sign_transfer_received_stream(&self.authenticated()?.device,claims).map_err(|_|"workspace.media_transfer_invalid".into())
    }
    pub(crate) fn server_media_receipt(&mut self,scope:&NativeScope,claims:TransferReceiverReceiptClaims)->Result<TransferSignedReceiverReceipt> {
        self.server_check(scope)?;
        if claims.acceptance.claims.receiver.device_id!=scope.device_id {return Err("identity.authenticated_scope_mismatch".into());}
        yichen_interconnect::sign_transfer_receiver_receipt(&self.authenticated()?.device,claims).map_err(|_|"workspace.media_transfer_invalid".into())
    }
    pub(crate) fn bind_server_store(&mut self, store: Arc<crate::ServerAccountGrantStore>) {
        self.server_account_store = Some(store);
    }
    pub(crate) fn server_capture(&mut self, current: &CurrentBinding) -> Result<NativeScope> {
        self.refresh_resumed_session()?;
        self.verify_current_binding(current)?;
        let s = self.authenticated()?;
        let license = crate::workspace_proof::encode_base64url(&s.device.license().to_bytes().map_err(|_| "identity.device_license_invalid")?);
        Ok(NativeScope { current: current.clone(),
            device_id: s.device.license().device_id().as_str().to_owned(),
            personal_workspace_id: s.profile.personal_workspace_id().to_owned(),
            device_public_key: hex(s.device.license().device_public_key().as_bytes()),
            device_license_base64: license,
            metadata_dir: self.workspaces.join(s.profile.workspace_database_key()).join("server-member-metadata-v1"),
            store: self.server_account_store.clone().ok_or("server.account_credential_store_unavailable")?,
        })
    }
    pub(crate) fn server_check(&mut self, scope: &NativeScope) -> Result<()> {
        let current = self.server_capture(&scope.current)?;
        if current.device_id != scope.device_id || current.device_license_base64 != scope.device_license_base64
            || current.personal_workspace_id != scope.personal_workspace_id {
            return Err("identity.authenticated_scope_mismatch".to_owned());
        }
        Ok(())
    }
    pub(crate) fn server_challenge(&mut self, scope: &NativeScope, license: &ServerLicense,
        hello: &RemoteHandshakeHello, challenge: &RemoteHandshakeChallenge) -> Result<RemoteChallengeProof> {
        self.server_check(scope)?;
        if hello.person_id != scope.current.formal_person_id || hello.device_id != scope.device_id
            || hello.target_workspace_id != license.claims.workspace_id
            || challenge.workspace_id != license.claims.workspace_id || challenge.server_id != license.claims.server_id
            || hello.intent != RemoteHandshakeIntent::MemberAuthentication {
            return Err("remote.authentication_binding_invalid".to_owned());
        }
        yichen_interconnect::create_device_challenge_proof(hello, challenge, &self.authenticated()?.device, now_ms()?)
            .map_err(|_| "remote.challenge_proof_rejected".to_owned())
    }
    pub(crate) fn server_registration(&mut self, scope: &NativeScope, license: &ServerLicense,
        input: &RegistrationInput) -> Result<ServerRegistrationApplication> {
        self.server_check(scope)?;
        let s = self.authenticated()?;
        let device_type = match s.device.license().device_type() {
            DeviceType::Desktop => ServerRegistrationDeviceType::Desktop,
            DeviceType::Laptop => ServerRegistrationDeviceType::Laptop,
            DeviceType::Phone => ServerRegistrationDeviceType::Phone,
            DeviceType::Tablet => ServerRegistrationDeviceType::Tablet,
            DeviceType::Server => ServerRegistrationDeviceType::Server,
        };
        let now = now_ms()?;
        let claims = ServerRegistrationApplicationClaims {
            schema_version: SERVER_REGISTRATION_SCHEMA_VERSION,
            application_nonce: random_id()?, server_id: license.claims.server_id.clone(),
            workspace_id: license.claims.workspace_id.clone(), person_id: scope.current.formal_person_id.clone(),
            identity_public_key: hex(s.root_identity.identity().identity_public_key().as_bytes()),
            account_name: Some(input.account_name.clone()), display_name: input.nickname.clone(),
            device_id: scope.device_id.clone(), device_public_key: hex(s.device.license().device_public_key().as_bytes()),
            device_name: s.device.license().device_name().to_owned(), device_type,
            device_license_base64: scope.device_license_base64.clone(), client_note: None,
            registration_policy_revision: Some(input.registration_policy_revision), answers: input.registration_answers.clone(),
            submitted_at_unix_ms: now, expires_at_unix_ms: now.checked_add(15 * 60 * 1_000).ok_or("identity.clock_unavailable")?,
        };
        claims.validate().map_err(|_| "server.registration_application_invalid")?;
        let signature = s.root_identity.sign_root(&SignatureDomain::new("server.registration").map_err(|_| "server.registration_application_invalid")?,
            &serde_json::to_vec(&claims).map_err(|_| "server.registration_application_invalid")?);
        let application = ServerRegistrationApplication { claims, signature: hex(signature.as_bytes()) };
        application.validate().map_err(|_| "server.registration_application_invalid")?;
        Ok(application)
    }
}
