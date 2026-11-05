//! Real identity/package/license/profile services; only the private protected store is a fixture.
#[path = "appearance_transfer_host_tests.rs"]
mod appearance_transfer_tests;
#[path = "workspace_invitation_code_host_tests.rs"]
mod workspace_invitation_code_tests;
use super::*;
use std::collections::BTreeMap;
use std::sync::Mutex;

const ACCOUNT: &str = "host-lifecycle-person";
const PASSWORD: &str = "Private native HOST lifecycle contract password";
type StoreHook = Box<dyn FnOnce(&ProtectedSecretRef) + Send>;

#[derive(Default)]
struct TestStore {
    values: Mutex<BTreeMap<String, Vec<u8>>>,
    on_store: Mutex<Option<StoreHook>>,
}
impl ProtectedSecretStore for TestStore {
    fn store_new(&self, reference: &ProtectedSecretRef, secret: &SecretBytes) -> std::result::Result<(), ProtectedSecretStoreError> {
        let mut values=self.values.lock().expect("fixture store");
        if values.contains_key(reference.as_str()) {
            return Err(ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::AlreadyExists));
        }
        values.insert(reference.as_str().to_owned(),secret.expose().to_vec());
        drop(values);
        let hook=self.on_store.lock().expect("fixture hook").take();
        if let Some(hook)=hook {hook(reference);}
        Ok(())
    }
    fn load(&self, reference: &ProtectedSecretRef) -> std::result::Result<SecretBytes, ProtectedSecretStoreError> {
        let bytes=self.values.lock().expect("fixture store").get(reference.as_str()).cloned()
            .ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;
        SecretBytes::from_bytes(bytes).map_err(|_|ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::InvalidSecret))
    }
    fn delete(&self, reference: &ProtectedSecretRef) -> std::result::Result<(), ProtectedSecretStoreError> {
        self.values.lock().expect("fixture store").remove(reference.as_str())
            .ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;
        Ok(())
    }
}

struct Fixture {root:PathBuf,host:Host,store:Arc<TestStore>}
fn private_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/native-host-lifecycle")
}
impl Fixture {
    fn new() -> Self {
        fs::create_dir_all(private_root()).expect("Android private cache");
        let root=private_root().canonicalize().expect("private root").join(random_id().expect("random"));
        let store=Arc::new(TestStore::default());
        let host=Host::new(Configuration {root:root.clone(),hardware_fingerprint:"1".repeat(64)},store.clone()).expect("host");
        Self {root,host,store}
    }
    fn create(&mut self) -> Value {
        self.host.dispatch(Request::Create {account_name:ACCOUNT.to_owned(),display_name:"HOST contract person".to_owned(),
            password:pass(PASSWORD),device_name:"Original test phone".to_owned(),device_type:DeviceType::Phone},None).expect("actual creation")
    }
    fn ready(&mut self) -> Value {
        let pending=self.create();
        self.host.dispatch(Request::ConfirmBackup {formal_person_id:pending["formal_person_id"].as_str().expect("person").to_owned()},None).expect("original backup gate")
    }
    fn lock(&mut self) {self.host.dispatch(Request::Lock,None).expect("lock");}
    fn unlock(&mut self) -> Result<Value> {
        self.host.dispatch(Request::Unlock {account_name:ACCOUNT.to_owned(),password:pass(PASSWORD)},None)
    }
    fn import(&mut self, bytes:&[u8], name:&str) -> Result<Value> {
        self.host.dispatch(Request::Import {package_bytes:bytes.to_vec(),account_name:ACCOUNT.to_owned(),password:pass(PASSWORD),
            device_name:name.to_owned(),device_type:DeviceType::Phone},None)
    }
    fn assert_locked(&self, generation:u64) {
        assert!(self.host.session.is_none());
        assert!(self.host.credentials.is_none());
        assert!(self.host.bound_person_id.is_none());
        assert_eq!(self.host.generation,generation);
        let status=self.host.snapshot().expect("locked projection");
        assert_eq!(status["authenticated"],false);
        assert!(status["auth_session_id"].is_null());
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        if private_root().canonicalize().is_ok_and(|base|self.root.starts_with(base)) {
            let _=fs::remove_dir_all(&self.root);
        }
    }
}
fn pass(value:&str) -> Passphrase {Passphrase(SecretInput::from_utf8(value.to_owned()).expect("test password"))}
fn package(snapshot:&Value) -> Vec<u8> {fs::read(snapshot["package_path"].as_str().expect("package path")).expect("actual package")}
fn authorize(snapshot:&Value) -> Request {
    Request::Authorize {generation:snapshot["generation"].as_u64().expect("generation"),auth_session_id:snapshot["auth_session_id"].as_str().expect("session").to_owned(),
        formal_person_id:snapshot["formal_person_id"].as_str().expect("person").to_owned(),workspace_database_key:snapshot["workspace_database_key"].as_str().expect("workspace").to_owned()}
}

fn workspace_current(snapshot:&Value)->CurrentBinding {
    serde_json::from_value(json!({"generation":snapshot["generation"],"auth_session_id":snapshot["auth_session_id"],
        "formal_person_id":snapshot["formal_person_id"],"workspace_database_key":snapshot["workspace_database_key"]})).unwrap()
}
fn workspace_peer(fixture:&Fixture)->(workspace_proof::Invitation,RegisteredDevice) {
    let now=now_ms().unwrap();let s=fixture.host.authenticated().unwrap();
    let remote_store=TestStore::default();
    let remote=DeviceRegistrationService::new(&remote_store).register_current_device(&fixture.root.join("workspace-desktop.ydevice"),
        &s.root_identity,"Source desktop",DeviceType::Desktop,now-1000).unwrap();
    // Native verification tests public signature/fingerprint binding; X.509/TLS is platform-owned.
    let cert=[0x30u8;32];
    let claims=workspace_proof::InvitationClaims {schema_version:1,host_person_id:s.root_identity.identity().person_id().as_str().to_owned(),
        host_device_id:remote.license().device_id().as_str().to_owned(),workspace_id:"source-workspace".into(),display_name:"Source desktop".into(),
        candidate_addresses:vec!["https://192.168.1.2:28450".into()],tls_certificate_der_base64:workspace_proof::encode_base64url(&cert),
        tls_certificate_sha256:hex(&Sha256::digest(cert)),host_device_license_base64:workspace_proof::encode_base64url(&remote.license().to_bytes().unwrap()),
        issued_at_unix_ms:now-1000,expires_at_unix_ms:now+60_000};
    let signature=remote.sign_device(&SignatureDomain::new("workspace.deviceinvite").unwrap(),&serde_json::to_vec(&claims).unwrap());
    (workspace_proof::Invitation{claims,host_device_signature:hex(signature.as_bytes())},remote)
}
fn workspace_input(invitation:workspace_proof::Invitation)->workspace_proof::PeerInput {
    serde_json::from_value(json!({"expected_device_id":invitation.claims.host_device_id,"expected_workspace_id":invitation.claims.workspace_id,
        "invitation":invitation})).unwrap()
}

#[test]
fn workspace_public_credential_is_real_client_only_and_auth_scope_bound() {
    let mut fixture=Fixture::new();let snapshot=fixture.ready();
    let credential=fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:None,hello:None,client_version:None},None).unwrap();
    assert_eq!(credential["presentation_kind"],"client_only");assert_eq!(credential["native_generation"],snapshot["generation"]);
    assert_eq!(credential["device_id"],snapshot["device_id"]);
    assert_eq!(credential["native_principal_id"],snapshot["native_principal_id"]);
    let signed=&credential["client_credential"];
    let signed_bytes=serde_json::to_vec(&signed["claims"]).unwrap();
    // serde_json::Value sorts keys; reproduce the documented typed claims order for verification.
    #[derive(serde::Serialize,Deserialize)]
    struct CredentialClaims {schema_version:u16,client_version:String,person_id:String,device_id:String,device_public_key:String,
        source_workspace_id:String,target_device_id:Option<String>,target_workspace_id:Option<String>,handshake_id:Option<String>,client_nonce:Option<String>,
        issued_at_unix_ms:u64,expires_at_unix_ms:u64}
    let claims:CredentialClaims=serde_json::from_slice(&signed_bytes).unwrap();
    assert_eq!(claims.expires_at_unix_ms-claims.issued_at_unix_ms,15*60*1000);
    let signature:[u8;64]=hex::decode(signed["device_signature"].as_str().unwrap()).unwrap().try_into().unwrap();
    fixture.host.authenticated().unwrap().device.license().device_public_key().verify(&SignatureDomain::new("workspace.pdi.clientcredential.v1").unwrap(),
        &serde_json::to_vec(&claims).unwrap(),&SignatureBytes::from_bytes(signature)).unwrap();
    assert!(credential.get("tls_certificate_der_base64").is_none());assert!(credential.get("secret").is_none());
    let license=DeviceLicense::from_bytes(&workspace_proof::decode_base64url(credential["device_license_base64"].as_str().unwrap(),96*1024).unwrap()).unwrap();
    license.verify(fixture.host.authenticated().unwrap().root_identity.identity()).unwrap();
    fixture.lock();fixture.unlock().unwrap();
    assert_eq!(fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:None,hello:None,client_version:None},None).unwrap_err(),"identity.authenticated_scope_mismatch");
}

#[test]
fn workspace_peer_signature_license_fingerprint_target_and_root_are_verified() {
    let mut fixture=Fixture::new();let snapshot=fixture.ready();let(invitation,_)=workspace_peer(&fixture);
    let verified=fixture.host.dispatch(Request::WorkspaceVerifyPeer{current:workspace_current(&snapshot),peer:workspace_input(invitation.clone())},None).unwrap();
    assert_eq!(verified["source_device_id"],invitation.claims.host_device_id);assert_eq!(verified["source_workspace_id"],"source-workspace");
    let mut tampered=invitation.clone();tampered.claims.display_name="unsigned name".into();
    assert_eq!(fixture.host.dispatch(Request::WorkspaceVerifyPeer{current:workspace_current(&snapshot),peer:workspace_input(tampered)},None).unwrap_err(),"workspace.peer_signature_invalid");
    let mut wrong_target=workspace_input(invitation.clone());wrong_target.expected_workspace_id=Some("different-source".into());
    assert_eq!(fixture.host.dispatch(Request::WorkspaceVerifyPeer{current:workspace_current(&snapshot),peer:wrong_target},None).unwrap_err(),"workspace.peer_binding_mismatch");
    let mut foreign=Fixture::new();let foreign_snapshot=foreign.ready();
    assert_eq!(foreign.host.dispatch(Request::WorkspaceVerifyPeer{current:workspace_current(&foreign_snapshot),peer:workspace_input(invitation)},None).unwrap_err(),"workspace.peer_root_mismatch");
}

#[test]
fn workspace_proof_uses_original_device_key_exact_transcript_and_once_only_challenge() {
    let mut fixture=Fixture::new();let snapshot=fixture.ready();let(invitation,remote)=workspace_peer(&fixture);
    let verified=fixture.host.dispatch(Request::WorkspaceVerifyPeer{current:workspace_current(&snapshot),peer:workspace_input(invitation)},None).unwrap();
    let handle=verified["peer_handle"].as_str().unwrap().to_owned();let now=now_ms().unwrap();
    let version=workspace_proof::Version{major:0,minor:1};
    let trace=workspace_proof::Trace{trace_id:"1".repeat(32),span_id:"2".repeat(16),parent_span_id:None};
    let hello=workspace_proof::Hello{protocol_support:workspace_proof::Support{minimum:version,current:version},trace:trace.clone(),handshake_id:"test-handshake".into(),
        target_workspace_id:"source-workspace".into(),person_id:snapshot["formal_person_id"].as_str().unwrap().into(),device_id:snapshot["device_id"].as_str().unwrap().into(),
        intent:"trusted_device_authentication".into(),requested_capabilities:workspace_proof::CAPABILITIES.iter().map(|v|v.to_string()).collect(),
        client_nonce:"3".repeat(64),client_time_unix_ms:now};
    let challenge=workspace_proof::Challenge{protocol_version:version,trace,handshake_id:hello.handshake_id.clone(),challenge_id:"challenge-1".into(),
        server_id:remote.license().device_id().as_str().into(),workspace_id:"source-workspace".into(),server_nonce:"4".repeat(64),issued_at_unix_ms:now-100,expires_at_unix_ms:now+60_000};
    let targeted=fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:Some(handle.clone()),hello:Some(hello.clone()),client_version:None},None).unwrap();
    assert_eq!(targeted["client_credential"]["claims"]["target_device_id"],challenge.server_id);
    assert_eq!(targeted["client_credential"]["claims"]["target_workspace_id"],hello.target_workspace_id);
    assert_eq!(targeted["client_credential"]["claims"]["client_nonce"],hello.client_nonce);
    let mut reflected=hello.clone();reflected.target_workspace_id="another-source".into();
    assert_eq!(fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:Some(handle.clone()),hello:Some(reflected),client_version:None},None).unwrap_err(),"workspace.credential_binding_mismatch");
    let mut wrong=challenge.clone();wrong.workspace_id="different-source".into();
    assert_eq!(fixture.host.dispatch(Request::WorkspaceChallengeProof{current:workspace_current(&snapshot),peer_handle:handle.clone(),hello:hello.clone(),challenge:wrong},None).unwrap_err(),"workspace.challenge_binding_mismatch");
    let mut future=challenge.clone();future.issued_at_unix_ms=now+240_000;future.expires_at_unix_ms=now+270_000;
    assert_eq!(fixture.host.dispatch(Request::WorkspaceChallengeProof{current:workspace_current(&snapshot),peer_handle:handle.clone(),hello:hello.clone(),challenge:future},None).unwrap_err(),"workspace.challenge_expired");
    let result=fixture.host.dispatch(Request::WorkspaceChallengeProof{current:workspace_current(&snapshot),peer_handle:handle.clone(),hello:hello.clone(),challenge:challenge.clone()},None).unwrap();
    let proof:workspace_proof::Proof=serde_json::from_value(result["proof"].clone()).unwrap();
    let signature:[u8;64]=hex::decode(&proof.signature).unwrap().try_into().unwrap();
    fixture.host.authenticated().unwrap().device.license().device_public_key().verify(&SignatureDomain::new("workspace.challenge").unwrap(),
        &workspace_proof::signature_payload(&hello,&challenge,&proof),&SignatureBytes::from_bytes(signature)).unwrap();
    assert_eq!(fixture.host.dispatch(Request::WorkspaceChallengeProof{current:workspace_current(&snapshot),peer_handle:handle.clone(),hello,challenge},None).unwrap_err(),"workspace.challenge_consumed");
    fixture.lock();let resumed=fixture.unlock().unwrap();
    assert_eq!(fixture.host.dispatch(Request::WorkspaceAuthorizePeer{current:workspace_current(&resumed),peer_handle:handle},None).unwrap_err(),"workspace.peer_handle_stale");
}

#[test]
fn workspace_challenge_clock_skew_matches_desktop_without_changing_signature_time_or_expiry() {
    let mut fixture=Fixture::new();let snapshot=fixture.ready();let(invitation,remote)=workspace_peer(&fixture);
    let now=now_ms().unwrap();let session=fixture.host.authenticated().unwrap();
    let peer=workspace_proof::verify_peer(workspace_input(invitation),session.root_identity.identity(),session.device.license(),now).unwrap();
    let version=workspace_proof::Version{major:0,minor:1};
    let trace=workspace_proof::Trace{trace_id:"1".repeat(32),span_id:"2".repeat(16),parent_span_id:None};
    let hello=workspace_proof::Hello{protocol_support:workspace_proof::Support{minimum:version,current:version},trace:trace.clone(),handshake_id:"clock-handshake".into(),
        target_workspace_id:"source-workspace".into(),person_id:snapshot["formal_person_id"].as_str().unwrap().into(),device_id:snapshot["device_id"].as_str().unwrap().into(),
        intent:"trusted_device_authentication".into(),requested_capabilities:workspace_proof::CAPABILITIES.iter().map(|v|v.to_string()).collect(),
        client_nonce:"3".repeat(64),client_time_unix_ms:now};
    let challenge=workspace_proof::Challenge{protocol_version:version,trace,handshake_id:hello.handshake_id.clone(),challenge_id:"clock-challenge".into(),
        server_id:remote.license().device_id().as_str().into(),workspace_id:"source-workspace".into(),server_nonce:"4".repeat(64),issued_at_unix_ms:now+1600,expires_at_unix_ms:now+31_600};
    for ahead in [0,1600,120_000] {
        let mut value=challenge.clone();value.issued_at_unix_ms=now+ahead;value.expires_at_unix_ms=value.issued_at_unix_ms+30_000;
        let proof=workspace_proof::challenge_proof(&hello,&value,&peer,&session.device,now).unwrap();
        assert_eq!(proof.signed_at_unix_ms,now,"never clamp the actual local signing time");
        let signature:[u8;64]=hex::decode(&proof.signature).unwrap().try_into().unwrap();
        session.device.license().device_public_key().verify(&SignatureDomain::new("workspace.challenge").unwrap(),
            &workspace_proof::signature_payload(&hello,&value,&proof),&SignatureBytes::from_bytes(signature)).unwrap();
    }
    for (issued,expires) in [(now+120_001,now+150_001),(now-30_000,now),(now+1600,now+1600),
        (now+1600,now+800),(now,now+120_001),(0,now+30_000)] {
        let mut value=challenge.clone();value.issued_at_unix_ms=issued;value.expires_at_unix_ms=expires;
        assert_eq!(workspace_proof::challenge_proof(&hello,&value,&peer,&session.device,now).err().unwrap(),"workspace.challenge_expired");
    }
}

#[test]
fn workspace_v3_contract_requires_original_issued_credential_hello_proof_peer_and_generation() {
    let mut fixture=Fixture::new();let snapshot=fixture.ready();let(invitation,remote)=workspace_peer(&fixture);
    let peer=fixture.host.dispatch(Request::WorkspaceVerifyPeer{current:workspace_current(&snapshot),peer:workspace_input(invitation.clone())},None).unwrap();
    let handle=peer["peer_handle"].as_str().unwrap().to_owned();let now=now_ms().unwrap();
    let before=fixture.host.dispatch(Request::WorkspaceSessionContract{current:workspace_current(&snapshot),peer_handle:handle.clone()},None).unwrap();
    assert_eq!(before["client_version"],workspace_proof::CLIENT_VERSION);assert!(before["credential_binding"].is_null());
    let version=workspace_proof::Version{major:0,minor:1};
    let trace=workspace_proof::Trace{trace_id:"1".repeat(32),span_id:"2".repeat(16),parent_span_id:None};
    let mut hello=workspace_proof::Hello{protocol_support:workspace_proof::Support{minimum:version,current:version},trace:trace.clone(),handshake_id:"v3-captured-handshake".into(),
        target_workspace_id:"source-workspace".into(),person_id:snapshot["formal_person_id"].as_str().unwrap().into(),device_id:snapshot["device_id"].as_str().unwrap().into(),
        intent:"trusted_device_authentication".into(),requested_capabilities:workspace_proof::CAPABILITIES_V3.iter().map(|v|v.to_string()).collect(),
        client_nonce:"3".repeat(64),client_time_unix_ms:now};
    let challenge=workspace_proof::Challenge{protocol_version:version,trace,handshake_id:hello.handshake_id.clone(),challenge_id:"v3-native-challenge".into(),
        server_id:remote.license().device_id().as_str().into(),workspace_id:"source-workspace".into(),server_nonce:"4".repeat(64),issued_at_unix_ms:now-100,expires_at_unix_ms:now+60_000};
    assert_eq!(fixture.host.dispatch(Request::WorkspaceChallengeProof{current:workspace_current(&snapshot),peer_handle:handle.clone(),hello:hello.clone(),challenge:challenge.clone()},None).unwrap_err(),"workspace.challenge_invalid");
    assert_eq!(fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:Some(handle.clone()),hello:Some(hello.clone()),client_version:None},None).unwrap_err(),"workspace.credential_binding_mismatch");
    let credential=fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:Some(handle.clone()),hello:Some(hello.clone()),client_version:Some(workspace_proof::CLIENT_VERSION_V3.into())},None).unwrap();
    assert_eq!(credential["client_version"],workspace_proof::CLIENT_VERSION_V3);
    assert_eq!(credential["capabilities"],json!(workspace_proof::CAPABILITIES_V3));
    assert_eq!(credential["client_credential"]["claims"]["client_version"],workspace_proof::CLIENT_VERSION_V3);
    assert_eq!(fixture.host.dispatch(Request::WorkspaceSessionContract{current:workspace_current(&snapshot),peer_handle:handle.clone()},None).unwrap_err(),"workspace.session_contract_unproven");
    let original=hello.clone();hello.client_nonce="5".repeat(64);
    assert_eq!(fixture.host.dispatch(Request::WorkspaceChallengeProof{current:workspace_current(&snapshot),peer_handle:handle.clone(),hello:hello.clone(),challenge:challenge.clone()},None).unwrap_err(),"workspace.challenge_binding_mismatch");
    let result=fixture.host.dispatch(Request::WorkspaceChallengeProof{current:workspace_current(&snapshot),peer_handle:handle.clone(),hello:original.clone(),challenge:challenge.clone()},None).unwrap();
    let proof:workspace_proof::Proof=serde_json::from_value(result["proof"].clone()).unwrap();
    let signature:[u8;64]=hex::decode(&proof.signature).unwrap().try_into().unwrap();
    fixture.host.authenticated().unwrap().device.license().device_public_key().verify(&SignatureDomain::new("workspace.challenge").unwrap(),
        &workspace_proof::signature_payload(&original,&challenge,&proof),&SignatureBytes::from_bytes(signature)).unwrap();
    let captured=fixture.host.dispatch(Request::WorkspaceSessionContract{current:workspace_current(&snapshot),peer_handle:handle.clone()},None).unwrap();
    assert_eq!(captured["client_version"],workspace_proof::CLIENT_VERSION_V3);assert_eq!(captured["capabilities"],json!(workspace_proof::CAPABILITIES_V3));
    assert_eq!(captured["credential_binding"].as_str().unwrap().len(),64);
    let default=fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:None,hello:None,client_version:None},None).unwrap();
    assert_eq!(default["client_version"],workspace_proof::CLIENT_VERSION);assert_eq!(default["capabilities"],json!(workspace_proof::CAPABILITIES));
    let mut wrong=original.clone();wrong.requested_capabilities.reverse();
    assert_eq!(fixture.host.dispatch(Request::WorkspacePublicCredential{current:workspace_current(&snapshot),peer_handle:Some(handle.clone()),hello:Some(wrong),client_version:Some(workspace_proof::CLIENT_VERSION_V3.into())},None).unwrap_err(),"workspace.credential_binding_mismatch");
    let replacement=fixture.host.dispatch(Request::WorkspaceVerifyPeer{current:workspace_current(&snapshot),peer:workspace_input(invitation)},None).unwrap();
    assert_eq!(fixture.host.dispatch(Request::WorkspaceSessionContract{current:workspace_current(&snapshot),peer_handle:handle},None).unwrap_err(),"workspace.peer_handle_stale");
    fixture.lock();let resumed=fixture.unlock().unwrap();
    let replaced_handle=replacement["peer_handle"].as_str().unwrap().to_owned();
    assert_eq!(fixture.host.dispatch(Request::WorkspaceSessionContract{current:workspace_current(&snapshot),peer_handle:replaced_handle.clone()},None).unwrap_err(),"identity.authenticated_scope_mismatch");
    assert_eq!(fixture.host.dispatch(Request::WorkspaceSessionContract{current:workspace_current(&resumed),peer_handle:replaced_handle},None).unwrap_err(),"workspace.peer_handle_stale");
}

#[test]
fn changed_hardware_and_display_name_reuse_original_signed_device_and_workspace() {
    let mut first=Fixture::new();let original=first.ready();let bytes=package(&original);
    let directory=PathBuf::from(original["identity_directory"].as_str().expect("directory"));
    let local=[directory.join("current.ydevice"),directory.join("profile.json"),directory.join("formal.yid")]
        .map(|path| {let bytes=fs::read(&path).expect("local material");(path,bytes)});
    let marker=first.host.session.as_ref().expect("session").profile.paths().personal_workspace_directory().join("retained.txt");
    fs::write(&marker,b"existing personal workspace").expect("private data");
    first.lock();first.host.hardware_fingerprint="2".repeat(64);
    let unlocked=first.unlock().expect("hardware metadata is not the identity password");
    first.host.dispatch(authorize(&unlocked),None).expect("original authenticated scope");
    assert!(first.host.dispatch(authorize(&original),None).is_err());
    first.lock();first.host.hardware_fingerprint="3".repeat(64);
    let reused=first.import(&bytes,"Renamed display metadata").expect("display name is not device-key ownership");
    for key in ["formal_person_id","device_id","native_principal_id","workspace_database_key"] {
        assert_eq!(original[key],unlocked[key]);assert_eq!(original[key],reused[key]);
    }
    assert_eq!(first.host.registry().expect("registry").load().expect("records").identity_by_account(ACCOUNT).expect("record").device_name(),"Renamed display metadata");
    assert_eq!(first.host.session.as_ref().expect("session").device.license().hardware_fingerprint(),Some("1".repeat(64).as_str()));
    assert_eq!(first.host.session.as_ref().expect("session").device.license().device_name(),"Original test phone");
    for (path,bytes) in local {assert_eq!(fs::read(path).expect("unchanged material"),bytes);}
    assert_eq!(fs::read(marker).expect("retained data"),b"existing personal workspace");
    let mut second=Fixture::new();second.host.hardware_fingerprint="4".repeat(64);
    let independent=second.import(&bytes,"Independent registered phone").expect("portable root");
    assert_eq!(independent["formal_person_id"],original["formal_person_id"]);
    for key in ["device_id","native_principal_id","workspace_database_key"] {assert_ne!(independent[key],original[key]);}
}

#[derive(serde::Serialize,Deserialize)]
struct RegistrationWire {registration_version:u16,license:String,secret_reference:String}

#[test]
fn metadata_relaxation_never_bypasses_password_license_secret_reference_key_or_profile_proof() {
    let mut fixture=Fixture::new();let original=fixture.ready();let bytes=package(&original);
    let directory=PathBuf::from(original["identity_directory"].as_str().expect("directory"));
    let registration=directory.join("current.ydevice");let registration_bytes=fs::read(&registration).expect("registration");
    let profile=directory.join("profile.json");let profile_bytes=fs::read(&profile).expect("profile");
    let reference=format!("device.{}",original["device_id"].as_str().expect("device"));
    let secret=fixture.store.values.lock().expect("store").get(&reference).expect("original key").clone();
    fixture.lock();fixture.host.hardware_fingerprint="5".repeat(64);let generation=fixture.host.generation;
    assert!(fixture.host.dispatch(Request::Unlock {account_name:ACCOUNT.to_owned(),password:pass("wrong password")},None).is_err());
    fixture.assert_locked(generation);
    for importing in [false,true] {
        fixture.store.values.lock().expect("store").remove(&reference);
        let result=if importing {fixture.import(&bytes,"Not a key")} else {fixture.unlock()};
        assert_eq!(result.expect_err("missing local key"),"identity.device.SecretMissing");
        fixture.assert_locked(generation);
        fixture.store.values.lock().expect("store").insert(reference.clone(),vec![7;32]);
        let result=if importing {fixture.import(&bytes,"Not a key")} else {fixture.unlock()};
        assert_eq!(result.expect_err("wrong local key"),"identity.device.SecretInvalid");
        fixture.assert_locked(generation);
        fixture.store.values.lock().expect("store").insert(reference.clone(),secret.clone());
        let mut wire:RegistrationWire=serde_json::from_slice(&registration_bytes).expect("original wire");
        wire.secret_reference="device.unrelated".to_owned();
        let changed=serde_json::to_vec(&wire).expect("canonical fixture wire");fs::write(&registration,&changed).expect("test mismatch");
        let result=if importing {fixture.import(&bytes,"Not a reference")} else {fixture.unlock()};
        assert_eq!(result.expect_err("wrong reference"),"identity.device.RegistrationMalformed");
        assert_eq!(fs::read(&registration).expect("preserved rejected wire"),changed);fixture.assert_locked(generation);
        fs::write(&registration,&registration_bytes).expect("restore fixture registration");
        fs::write(&profile,b"malformed existing private profile").expect("test profile corruption");
        let result=if importing {fixture.import(&bytes,"Not profile recovery")} else {fixture.unlock()};
        assert!(result.expect_err("corrupt profile").starts_with("identity.profile."));
        assert_eq!(fs::read(&profile).expect("preserved profile"),b"malformed existing private profile");fixture.assert_locked(generation);
        fs::write(&profile,&profile_bytes).expect("restore fixture profile");
    }
    let mut foreign=Fixture::new();let other=foreign.ready();
    let other_registration=fs::read(PathBuf::from(other["identity_directory"].as_str().expect("other directory")).join("current.ydevice")).expect("other signed license");
    fs::write(&registration,&other_registration).expect("test wrong signed root");
    assert_eq!(fixture.unlock().expect_err("foreign root"),"identity.device.IdentityMismatch");
    assert_eq!(fixture.import(&bytes,"Not another root").expect_err("foreign root"),"identity.device.IdentityMismatch");
    fixture.assert_locked(generation);
    assert_eq!(package(&original),bytes);assert_eq!(fs::read(profile).expect("profile"),profile_bytes);
    assert_eq!(fs::read(registration).expect("no replacement"),other_registration);
}

#[test]
fn prepared_password_session_is_unpublished_and_dropped_candidate_can_log_in_again() {
    let mut fixture=Fixture::new();fixture.ready();fixture.lock();let generation=fixture.host.generation;
    let prepared=fixture.host.prepare_unlock(ACCOUNT,pass(PASSWORD).0).expect("prepared password proof");
    fixture.assert_locked(generation);
    assert_eq!(prepared.snapshot["authenticated"],true);
    assert_eq!(prepared.snapshot["generation"],generation+1);
    assert_eq!(prepared.snapshot["auth_session_id"],prepared.session.session_id);
    drop(prepared);fixture.assert_locked(generation);
    let prepared=fixture.host.prepare_unlock(ACCOUNT,pass(PASSWORD).0).expect("original password retry");
    let expected=prepared.snapshot.clone();let published=fixture.host.publish_session(prepared);
    assert_eq!(published,expected);assert_eq!(fixture.host.snapshot().expect("published status"),expected);
    fixture.host.dispatch(authorize(&published),None).expect("published scope");
}

#[test]
fn import_cleanup_failure_returns_locked_with_durable_identity_available_to_original_unlock() {
    let mut source=Fixture::new();let original=source.ready();let bytes=package(&original);
    let mut target=Fixture::new();let generation=target.host.generation;let identities=target.host.identities.clone();
    *target.store.on_store.lock().expect("fixture hook")=Some(Box::new(move |reference| {
        assert!(reference.as_str().starts_with("device."));
        let source=fs::read_dir(&identities).expect("private staging").map(|entry|entry.expect("entry").path())
            .find(|path|path.file_name().is_some_and(|name|name.to_string_lossy().starts_with(".import-"))).expect("owned import file");
        fs::remove_file(&source).expect("fixture file replacement");fs::create_dir(source).expect("deterministic remove_file failure");
    }));
    assert_eq!(target.import(&bytes,"Target phone").expect_err("cleanup must precede publication"),"identity.provisioning_rollback_failed");
    target.assert_locked(generation);
    let records=target.host.registry().expect("registry").load().expect("durable registration");
    let record=records.identity_by_account(ACCOUNT).expect("valid registered identity remains");
    assert_eq!(record.person_id(),original["formal_person_id"].as_str().expect("same root"));
    assert_eq!(fs::read(record.package_path()).expect("fixed package"),bytes);
    let restored=target.unlock().expect("no re-registration or root replacement needed");
    assert_eq!(restored["authenticated"],true);
    assert_eq!(restored["formal_person_id"],original["formal_person_id"]);
    assert_ne!(restored["device_id"],original["device_id"]);
    target.host.dispatch(authorize(&restored),None).expect("actual recovered scope");
}

#[test]
fn created_candidate_cleanup_failure_keeps_backup_gate_and_original_durable_device() {
    let mut fixture=Fixture::new();let source=fixture.host.identities.join(".pending-host-lifecycle.yid");
    let password=pass(PASSWORD).0;
    let mut creation=FormalIdentityPackageService::new().create_at_path(&source,ACCOUNT,"HOST contract person",&password,now_ms().expect("clock")).expect("real creation");
    creation.confirm_backup();let root=creation.into_unlocked().expect("private creation root");
    let generation=fixture.host.generation;
    let prepared=fixture.host.prepare_provision(root,&source,ACCOUNT,password,"Original test phone",DeviceType::Phone,false).expect("durable prepared creation");
    fixture.assert_locked(generation);
    let expected_device=prepared.session.device.license().device_id().as_str().to_owned();
    fs::create_dir(&source).expect("consumed source replaced by fixture obstacle");
    assert_eq!(remove_pending_package(&source).expect_err("cleanup failure"),"identity.provisioning_rollback_failed");
    drop(prepared);fixture.assert_locked(generation);
    let recovered=fixture.unlock().expect("original account recovers durable creation");
    assert_eq!(recovered["authenticated"],false);
    assert_eq!(recovered["backup_confirmation_required"],true);
    assert_eq!(recovered["device_id"],expected_device);
    assert!(fixture.host.authenticated().is_err());
    let ready=fixture.host.dispatch(Request::ConfirmBackup {formal_person_id:recovered["formal_person_id"].as_str().expect("person").to_owned()},None).expect("explicit original backup confirmation");
    assert_eq!(ready["authenticated"],true);fixture.host.dispatch(authorize(&ready),None).expect("confirmed scope");
}

#[test]
fn exhausted_generation_cannot_commit_backup_or_publish_unlock_or_import() {
    let mut fixture=Fixture::new();let pending=fixture.create();fixture.host.generation=u64::MAX;
    assert_eq!(fixture.host.dispatch(Request::ConfirmBackup {formal_person_id:pending["formal_person_id"].as_str().expect("person").to_owned()},None).expect_err("no partial backup commit"),"identity.generation_exhausted");
    assert!(fixture.host.session.as_ref().expect("pending session").backup_required);
    assert!(!fixture.host.registry().expect("registry").load().expect("records").identity_by_account(ACCOUNT).expect("record").backup_confirmed());
    fixture.host.generation=2;let ready=fixture.host.dispatch(Request::ConfirmBackup {formal_person_id:pending["formal_person_id"].as_str().expect("person").to_owned()},None).expect("confirm");
    let bytes=package(&ready);fixture.lock();fixture.host.generation=u64::MAX;
    let registry_before=fs::read(fixture.host.identities.join("catalog.json")).expect("catalog");
    assert_eq!(fixture.unlock().expect_err("no candidate generation"),"identity.generation_exhausted");
    assert_eq!(fixture.import(&bytes,"Changed display metadata").expect_err("no registry mutation"),"identity.generation_exhausted");
    assert_eq!(fs::read(fixture.host.identities.join("catalog.json")).expect("unchanged catalog"),registry_before);
    fixture.assert_locked(u64::MAX);
}

#[test]
fn registry_damage_after_prepare_rolls_back_only_new_artifacts_without_publication() {
    let mut fixture=Fixture::new();let generation=fixture.host.generation;let identities=fixture.host.identities.clone();
    *fixture.store.on_store.lock().expect("fixture hook")=Some(Box::new(move |_| {
        fs::write(identities.join("catalog.json"),b"synthetic concurrent registry write").expect("fixture deliberately malformed registry bytes");
    }));
    assert_eq!(fixture.host.dispatch(Request::Create {account_name:ACCOUNT.to_owned(),display_name:"HOST contract person".to_owned(),password:pass(PASSWORD),
        device_name:"Test phone".to_owned(),device_type:DeviceType::Phone},None).expect_err("original registry validation rejects damage before snapshot comparison"),"identity.registry.MalformedRegistry");
    assert!(fixture.host.session.is_none());assert_eq!(fixture.host.generation,generation);
    assert!(fixture.host.credentials.is_none());assert!(fixture.host.bound_person_id.is_none());assert!(fixture.host.authenticated().is_err());
    assert_eq!(fs::read(fixture.host.identities.join("catalog.json")).expect("competing registry preserved"),b"synthetic concurrent registry write");
    assert!(fixture.store.values.lock().expect("rolled back new key").is_empty());
    assert!(fs::read_dir(&fixture.host.identities).expect("identities").all(|entry|entry.expect("entry").path().is_file()));
    assert!(fs::read_dir(&fixture.host.workspaces).expect("workspaces").next().is_none());
}

#[cfg(feature="host-resume-tests")]
#[test]
fn password_metadata_rule_does_not_relax_fixed_resume_binding_and_restore_candidate_is_unpublished() {
    let mut fixture=Fixture::new();let vault=Arc::new(MobileResumeVault::test_only([17,1_800_000_000_000,12_000]));
    fixture.host.bind_resume_vault(vault.clone()).expect("HOST-only vault");let ready=fixture.ready();
    let person="PID_HOST_LIFECYCLE";
    fixture.host.dispatch(Request::CredentialsLoad {states:vec![],bound_person_id:person.to_owned()},None).expect("original governance host");
    fixture.host.dispatch(Request::RegisterCredential {voter_person_id:person.to_owned(),password:None},Some(Box::new(|_,_|Ok(())))).expect("persisted verifier");
    fixture.host.dispatch(Request::RememberLogin {duration_days:7},None).expect("fixed original grant");
    let mut restored=Host::new(Configuration {root:fixture.root.clone(),hardware_fingerprint:"1".repeat(64)},fixture.store.clone()).expect("new process host");
    restored.bind_resume_vault(vault.clone()).expect("same protected vault");let generation=restored.generation;
    let prepared=restored.prepare_restore_login().expect("actual protected restore");
    assert!(restored.session.is_none());assert_eq!(restored.generation,generation);
    let snapshot=restored.publish_session(prepared);
    assert_eq!(snapshot["auth_method"],"protected_resume");
    for key in ["formal_person_id","device_id","native_principal_id","workspace_database_key"] {assert_eq!(snapshot[key],ready[key]);}
    let mut changed=Host::new(Configuration {root:fixture.root.clone(),hardware_fingerprint:"2".repeat(64)},fixture.store.clone()).expect("changed metadata host");
    changed.bind_resume_vault(vault.clone()).expect("same vault");
    assert_eq!(changed.dispatch(Request::ResumeLogin,None).expect_err("resume grant fingerprint is unchanged"),"identity.resume.binding_invalid");
    assert!(changed.session.is_none());assert_eq!(changed.generation,1);
    let password=changed.dispatch(Request::Unlock {account_name:ACCOUNT.to_owned(),password:pass(PASSWORD)},None).expect("password and original local key still suffice");
    assert_eq!(password["auth_method"],"password");assert_eq!(password["device_id"],ready["device_id"]);
}
