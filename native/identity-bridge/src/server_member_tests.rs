//! Labelled synthetic identity/local storage tests. No Server/TLS acceptance.
use super::*;
use std::ffi::c_void;
use yichen_identity::{IdentityCrypto, ProtectedSecretRef, SecretBytes, SignatureDomain};

#[test]
fn native_stage_evidence_is_bounded_literal_only_and_keeps_completed_stages_on_failure() {
    DIAGNOSTICS.with(|rows|rows.borrow_mut().clear());
    let result:Result<()> = diagnostic("native_authentication",|| {
        diagnostic("native_persistence",||Ok(()))?;
        diagnostic("native_dto",||Err("PRIVATE_BODY"))
    });
    assert!(result.is_err());
    let rows=DIAGNOSTICS.with(|rows|rows.borrow().clone());
    assert_eq!(rows.len(),3);
    assert_eq!(rows[0]["stage"],"native_persistence");
    assert_eq!(rows[0]["code"],"ok");
    assert_eq!(rows[1]["code"],"server_member.operation_failed");
    assert_eq!(rows[2]["stage"],"native_authentication");
    assert!(!serde_json::to_string(&rows).unwrap().contains("PRIVATE"));
    for _ in 0..20 {diagnostic("native_dto",||Ok(())).unwrap();}
    DIAGNOSTICS.with(|rows|assert_eq!(rows.borrow().len(),16));
}

fn untrusted_error(code: &str) -> ClientError {
    let mut error = ErrorEnvelope::new("server.synthetic_rejected", ErrorCategory::Authentication,
        "error.server.synthetic_rejected", Retryability::Manual, ErrorSeverity::Error, "1".repeat(32)).unwrap();
    error.code = code.to_owned();
    error.message_key = "PRIVATE_REMOTE_MESSAGE".to_owned();
    error.safe_params.insert("summary".to_owned(), SafeValue::String("PRIVATE_REMOTE_BODY".to_owned()));
    ClientError::Remote(Box::new(error))
}

#[test]
fn server_error_classification_preserves_trusted_local_stages_not_remote_collisions() {
    for code in [
        "remote.authentication_binding_invalid", "remote.authentication_result_invalid", "remote.authentication_expired",
        "remote.challenge_rejected", "remote.challenge_proof_rejected", "remote.member_card_invalid",
        "remote.member_card_missing", "remote.member_card_binding_invalid", "remote.account_grant_invalid",
        "remote.account_grant_expired", "remote.account_grant_binding_invalid", "server.account_credential_binding_invalid",
        "server.account_credential_invalid", "server.client_request_invalid", "server.client_response_invalid",
        "server.client_metadata_unavailable", "server.client_pending_limit", "server.message_effect_uncertain",
        "remote.connection_failed", "remote.request_invalid", "remote.request_send_failed",
        "remote.response_receive_failed", "remote.response_invalid", "remote.response_binding_invalid",
        "remote.idempotency_response_invalid", "desktop.clock_unavailable", "desktop.random_unavailable",
    ] {
        assert_eq!(remote_code(&ClientError::Local(code)), code);
        assert_eq!(remote_code(&untrusted_error(code)), "server.client_remote_rejected");
    }
}

#[test]
fn server_error_classification_keeps_only_fixed_remote_business_labels() {
    for code in ["server.account_login_required", "server.membership_required", "remote.capability_forbidden",
        "remote.authentication_rejected", "server.account_credential_store_unavailable",
        "identity.authenticated_scope_mismatch", "server.client_owner_stale", "remote.session_expired", "server.policy_generation_changed"] {
        assert_eq!(remote_code(&ClientError::Local(code)), code);
        assert_eq!(remote_code(&untrusted_error(code)), code);
    }
    for code in ["server.registration_policy_changed", "server.join_password_rejected",
        "server.account.credentials_rejected", "server.account.name_unavailable"] {
        assert_eq!(remote_code(&untrusted_error(code)),code);
        assert_eq!(remote_code(&ClientError::Local(code)),"server.client_remote_rejected");
    }
    for code in ["server.private_password_synthetic_secret", "remote.private_token_synthetic_secret",
        "remote.member_card_binding_invalid.PRIVATE", "remote.member_card_binding_invalid\nPRIVATE",
        "server.account_login_required\nPRIVATE", "server.unknown_failure", ""] {
        assert_eq!(remote_code(&ClientError::Local(code)), "server.client_remote_rejected");
        assert_eq!(remote_code(&untrusted_error(code)), "server.client_remote_rejected");
    }
}

#[test]
fn round2_read_recovery_retains_typed_errors_and_one_total_deadline() {
    use std::cell::Cell;
    let now=Instant::now();
    for (error,expected) in [
        (ClientError::Local("remote.response_receive_failed"),ReadRecovery::SameAuthentication),
        (untrusted_error("remote.response_receive_failed"),ReadRecovery::Never),
        (untrusted_error("remote.session_expired"),ReadRecovery::RefreshAuthentication),
        (untrusted_error("server.policy_generation_changed"),ReadRecovery::RefreshAuthentication),
        (untrusted_error("remote.capability_forbidden"),ReadRecovery::Never),
        (ClientError::Local("remote.tls_rejected"),ReadRecovery::Never),
        (ClientError::Local("remote.response_binding_invalid"),ReadRecovery::Never),
    ] {assert_eq!(read_recovery(&error),expected);}
    let calls=Cell::new(0);let recoveries=Cell::new(0);
    let value=bounded_read_recovery(7,now+Duration::from_secs(15),||now,|state| {
        calls.set(calls.get()+1);
        if calls.get()==1 {Err("remote.response_receive_failed".into())} else {Ok(*state)}
    },|state,kind| {assert_eq!(kind,ReadRecovery::SameAuthentication);recoveries.set(recoveries.get()+1);Ok(*state)}).unwrap();
    assert_eq!((value,calls.get(),recoveries.get()),(7,2,1));
    calls.set(0);recoveries.set(0);
    let result:std::result::Result<(),ClientError>=bounded_read_recovery((),now+Duration::from_secs(15),||now,|_| {
        calls.set(calls.get()+1);Err(untrusted_error("remote.session_expired"))
    },|_,kind| {assert_eq!(kind,ReadRecovery::RefreshAuthentication);recoveries.set(recoveries.get()+1);Ok(())});
    assert_eq!(result.unwrap_err().code(),"remote.session_expired");
    assert_eq!((calls.get(),recoveries.get()),(2,1));
    calls.set(0);recoveries.set(0);
    let clock=Cell::new(now);
    let result:std::result::Result<(),ClientError>=bounded_read_recovery((),now+Duration::from_secs(15),||clock.get(),|_| {
        calls.set(calls.get()+1);clock.set(now+Duration::from_secs(15));Err("remote.response_receive_failed".into())
    },|_,_| {recoveries.set(recoveries.get()+1);Ok(())});
    assert!(result.is_err());assert_eq!((calls.get(),recoveries.get()),(1,0));
    calls.set(0);
    let result:std::result::Result<(),ClientError>=bounded_read_recovery((),now,||now,|_| {calls.set(calls.get()+1);Ok(())},|_,_|Ok(()));
    assert!(result.is_err());assert_eq!(calls.get(),0);
}

#[test]
fn round2_business_and_permission_denials_do_not_poison_maintenance_read_observation() {
    for code in ["remote.capability_forbidden","server.client_pending_limit","server.message_effect_uncertain",
        "server.client_request_invalid","server.client_remote_rejected","remote.control_pool_busy"] {
        assert!(!invalidates_read_observation(code),"{code}");
    }
    for code in ["remote.response_receive_failed","remote.request_send_failed","remote.response_binding_invalid",
        "remote.session_expired","server.policy_generation_changed","remote.authentication_binding_invalid"] {
        assert!(invalidates_read_observation(code),"{code}");
    }
}

#[test]
fn round2_verified_authentication_is_bound_to_the_final_read_snapshot_not_diagnostics() {
    use std::cell::Cell;
    let session=RemoteAuthenticatedSession {schema_version:REMOTE_AUTH_SESSION_SCHEMA_VERSION,session_id:"1".repeat(32),
        kind:RemoteAuthenticatedSessionKind::ServerMember,server_id:Some("2".repeat(32)),workspace_id:"3".repeat(32),
        person_id:"4".repeat(64),device_id:"5".repeat(32),member_id:Some("6".repeat(32)),
        granted_capabilities:vec!["workspace.read".to_owned(),"conversation.read".to_owned()],policy_generation:1,
        created_at_unix_ms:1,idle_expires_at_unix_ms:1000,expires_at_unix_ms:2000};
    let now=Instant::now();let calls=Cell::new(0);
    let response=bounded_read_recovery((7,session.clone()),now+Duration::from_secs(15),||now,|snapshot| {
        calls.set(calls.get()+1);
        if calls.get()==1 {return Err(untrusted_error("server.policy_generation_changed"));}
        Ok(json!({"business_generation":snapshot.0,
            "verified_authentication":verified_authentication(snapshot.0,&snapshot.1)?}))
    },|snapshot,recovery| {
        assert_eq!(recovery,ReadRecovery::RefreshAuthentication);
        let mut next=snapshot.clone();next.0+=1;next.1.granted_capabilities.push("conversation.presence".to_owned());Ok(next)
    }).unwrap();
    assert_eq!(calls.get(),2);assert_eq!(response["business_generation"],8);
    let authentication=&response["verified_authentication"];
    assert_eq!(authentication["generation"],8);
    assert_eq!(authentication["granted_capabilities_bits"],21);
    assert_eq!(authentication["server_id"],session.server_id.as_ref().unwrap().as_str());
    assert_eq!(authentication["workspace_id"],session.workspace_id);assert_eq!(authentication["member_id"],session.member_id.as_ref().unwrap().as_str());
    assert_eq!(authentication["person_id"],session.person_id);assert_eq!(authentication["device_id"],session.device_id);
    assert_eq!(authentication.as_object().unwrap().len(),7);
    assert!(!serde_json::to_string(authentication).unwrap().contains(&format!("\"{}\"",session.session_id)));
    assert!(verified_authentication(0,&session).is_err());
    let mut incomplete=session;incomplete.member_id=None;assert!(verified_authentication(8,&incomplete).is_err());
}

#[derive(Default)]
struct Store {values:BTreeMap<String,Vec<u8>>,replaces:usize,calls:usize,fail_replace:bool}
unsafe extern "C" fn callback(context:*mut c_void,op:u32,key:*const u8,key_len:usize,
    input:*const u8,input_len:usize,output:*mut u8,capacity:usize,written:*mut usize)->i32 {
    let state=unsafe {&*(context as *const Mutex<Store>)};
    let mut state=state.lock().unwrap();
    state.calls+=1;
    let key=std::str::from_utf8(unsafe {std::slice::from_raw_parts(key,key_len)}).unwrap();
    unsafe {std::ptr::write(written,0);}
    match op {
        1|4 => {
            if op==1 && state.values.contains_key(key) {return 2;}
            if op==4 && state.fail_replace {return 3;}
            if op==4 {state.replaces+=1;}
            state.values.insert(key.to_owned(),unsafe {std::slice::from_raw_parts(input,input_len)}.to_vec());0
        }
        2 => {
            let Some(value)=state.values.get(key) else {return 1;};
            if value.len()>capacity {return 4;}
            unsafe {std::ptr::copy_nonoverlapping(value.as_ptr(),output,value.len());std::ptr::write(written,value.len());}0
        }
        3 => if state.values.remove(key).is_some() {0} else {1},
        _=>3,
    }
}
pub(super) struct Fixture {host:u64,scope:NativeScope,store:Arc<Mutex<Store>>,root:PathBuf}
impl Fixture {
    pub(super) fn new()->Self {
        let base=PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/native-server-member");
        fs::create_dir_all(&base).unwrap();
        let root=base.canonicalize().unwrap().join(random_hex::<16>().unwrap());
        let store=Arc::new(Mutex::new(Store::default()));
        let callback=Arc::new(crate::CallbackStore {callback,context:Arc::as_ptr(&store) as usize});
        let mut host=crate::host::Host::new(crate::host::Configuration {root:root.clone(),hardware_fingerprint:"1".repeat(64)},callback.clone()).unwrap();
        host.bind_server_store(Arc::new(crate::ServerAccountGrantStore::new(callback)));
        let create=serde_json::from_value(json!({"op":"create","account_name":"synthetic-server-guard",
            "display_name":"Synthetic guard person","password":"Synthetic native guard-only password",
            "device_name":"Synthetic phone","device_type":"phone"})).unwrap();
        let pending=host.dispatch(create,None).unwrap();
        let ready=host.dispatch(crate::host::Request::ConfirmBackup {formal_person_id:pending["formal_person_id"].as_str().unwrap().to_owned()},None).unwrap();
        let current=CurrentBinding {generation:ready["generation"].as_u64().unwrap(),auth_session_id:ready["auth_session_id"].as_str().unwrap().to_owned(),
            formal_person_id:ready["formal_person_id"].as_str().unwrap().to_owned(),workspace_database_key:ready["workspace_database_key"].as_str().unwrap().to_owned()};
        let scope=host.server_capture(&current).unwrap();
        let handle=crate::NEXT_HANDLE.fetch_add(1,Ordering::Relaxed);
        crate::hosts().lock().unwrap().insert(handle,host);
        Self {host:handle,scope,store,root}
    }
    pub(super) fn owner(&self)->Arc<Owner> {
        // Deliberately invalid fake license: this test never invokes a network or authentication path.
        let license=ServerLicense {claims:ServerLicenseClaims {schema_version:2,server_id:"a".repeat(32),workspace_id:"b".repeat(32),
            display_name:"Fake local guard fixture".to_owned(),server_public_key:"c".repeat(64),tls_server_name:format!("{}.yichen.local","a".repeat(32)),
            tls_certificate_der_base64:"invalid-fixture".to_owned(),tls_certificate_sha256:"d".repeat(64),candidate_addresses:vec![],
            registration_path:"/".to_owned(),created_at_unix_ms:1,expires_at_unix_ms:None},signature:"0".repeat(128)};
        install(self.host,self.scope.clone(),fresh_state(license,None)).unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        retire_host(self.host);crate::hosts().lock().unwrap().remove(&self.host);
        let base=PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/native-server-member");
        if base.canonicalize().is_ok_and(|base|self.root.starts_with(base)) {let _=fs::remove_dir_all(&self.root);}
    }
}

#[test]
fn server_member_registration_deterministic_rejections_release_only_this_attempt() {
    let fixture=Fixture::new();let calls=fixture.store.lock().unwrap().calls;
    for code in ["server.registration_policy_changed","server.join_password_rejected",
        "server.account.credentials_rejected","server.account.name_unavailable"] {
        let owner=fixture.owner();
        owner.state.lock().unwrap().application_id=Some("f".repeat(32));
        let state=owner.state.lock().unwrap().clone();let attempted=AtomicBool::new(false);
        begin_registration_attempt(&owner,&attempted).unwrap();
        assert_eq!(finish_registration(&owner,state,Err(untrusted_error(code)),&attempted),Err(code));
        assert!(!attempted.load(Ordering::Acquire));
        let state=owner.state.lock().unwrap();
        assert!(!state.registration_attempted);assert_eq!(state.application_id,Some("f".repeat(32)));drop(state);
        begin_registration_attempt(&owner,&attempted).unwrap();
        assert!(attempted.load(Ordering::Acquire));
        assert_eq!(begin_registration_attempt(&owner,&attempted),Err("server.registration_effect_uncertain"));
    }
    assert_eq!(fixture.store.lock().unwrap().calls,calls);
    assert!(!fixture.scope.metadata_dir.exists());
}

#[test]
fn server_member_registration_transport_and_uncertain_failures_never_release_latches() {
    let fixture=Fixture::new();let calls=fixture.store.lock().unwrap().calls;
    for error in [
        ClientError::Local("remote.request_send_failed"),ClientError::Local("remote.response_receive_failed"),
        ClientError::Local("remote.response_binding_invalid"),ClientError::Local("server.registration_effect_uncertain"),
        ClientError::Local("server.join_password_rejected"),untrusted_error("server.data_plane_temporarily_unavailable"),
        untrusted_error("server.registration_rejected"),
    ] {
        let owner=fixture.owner();let state=owner.state.lock().unwrap().clone();let attempted=AtomicBool::new(false);
        begin_registration_attempt(&owner,&attempted).unwrap();
        assert!(finish_registration(&owner,state,Err(error),&attempted).is_err());
        assert!(attempted.load(Ordering::Acquire) && owner.state.lock().unwrap().registration_attempted);
        assert_eq!(begin_registration_attempt(&owner,&attempted),Err("server.registration_effect_uncertain"));
    }
    assert_eq!(fixture.store.lock().unwrap().calls,calls);
}

#[test]
fn server_member_registration_only_exact_limit_result_releases_without_persistence() {
    let fixture=Fixture::new();let owner=fixture.owner();let attempted=AtomicBool::new(false);
    let calls=fixture.store.lock().unwrap().calls;
    owner.state.lock().unwrap().application_id=Some("f".repeat(32));
    let state=owner.state.lock().unwrap().clone();begin_registration_attempt(&owner,&attempted).unwrap();
    let limited=RemoteWireResponse::RegistrationResult {result:Box::new(ServerRegistrationSubmissionResult::limited(123_456))};
    let value=finish_registration(&owner,state,Ok(limited),&attempted).unwrap();
    assert_eq!(value["state"],"submitted");assert_eq!(value["application_id"],Value::Null);
    assert_eq!(value["retry_after_unix_ms"],123_456);
    assert!(!attempted.load(Ordering::Acquire) && !owner.state.lock().unwrap().registration_attempted);
    assert_eq!(owner.state.lock().unwrap().application_id,Some("f".repeat(32)));
    assert_eq!(fixture.store.lock().unwrap().calls,calls);assert!(!fixture.scope.metadata_dir.exists());
    begin_registration_attempt(&owner,&attempted).unwrap();
    for (status,application_id,retry_after) in [
        (ServerRegistrationApplicationStatus::Submitted,Some("d".repeat(32)),Some(123_456)),
        (ServerRegistrationApplicationStatus::Submitted,None,None),
        (ServerRegistrationApplicationStatus::PendingReview,None,Some(123_456)),
        (ServerRegistrationApplicationStatus::Approved,Some("d".repeat(32)),None),
    ] {
        let owner=fixture.owner();let state=owner.state.lock().unwrap().clone();let attempted=AtomicBool::new(false);
        begin_registration_attempt(&owner,&attempted).unwrap();
        let response=RemoteWireResponse::RegistrationResult {result:Box::new(ServerRegistrationSubmissionResult {
            account_grant:None,status,application_id,retry_after_unix_ms:retry_after})};
        finish_registration(&owner,state,Ok(response),&attempted).unwrap();
        assert!(attempted.load(Ordering::Acquire) && owner.state.lock().unwrap().registration_attempted);
        assert_eq!(begin_registration_attempt(&owner,&attempted),Err("server.registration_effect_uncertain"));
    }
}

#[test]
fn server_member_registration_post_reply_owner_changes_cannot_release_or_publish() {
    let fixture=Fixture::new();let owner=fixture.owner();let state=owner.state.lock().unwrap().clone();
    let attempted=AtomicBool::new(false);begin_registration_attempt(&owner,&attempted).unwrap();
    let replacement=fixture.owner();
    assert_eq!(finish_registration(&owner,state.clone(),Err(untrusted_error("server.join_password_rejected")),&attempted),Err(STALE));
    let accepted=||RemoteWireResponse::RegistrationResult {result:Box::new(ServerRegistrationSubmissionResult::accepted("d".repeat(32)))};
    assert_eq!(finish_registration(&owner,state,Ok(accepted()),&attempted),Err(STALE));
    assert!(attempted.load(Ordering::Acquire) && owner.state.lock().unwrap().registration_attempted);
    assert!(!replacement.state.lock().unwrap().registration_attempted);
    assert!(!fixture.scope.metadata_dir.exists());
}

#[test]
fn server_member_registration_post_reply_storage_failure_and_ambiguous_grant_keep_unknown() {
    for failure in ["metadata","grant","ambiguous_limit"] {
        let fixture=Fixture::new();let owner=fixture.owner();let state=owner.state.lock().unwrap().clone();
        let attempted=AtomicBool::new(false);begin_registration_attempt(&owner,&attempted).unwrap();
        let mut result=ServerRegistrationSubmissionResult::accepted("d".repeat(32));
        if failure=="metadata" {
            fs::create_dir_all(fixture.scope.metadata_dir.parent().unwrap()).unwrap();
            fs::write(&fixture.scope.metadata_dir,b"synthetic metadata directory blocker").unwrap();
        } else {
            fixture.store.lock().unwrap().fail_replace=true;
            result.account_grant=Some(ServerAccountGrant {account_name:"synthetic-registration".into(),member_id:"6".repeat(32),
                grant_id:"7".repeat(32),secret:RemoteRegistrationSecret::new("8".repeat(64)).unwrap(),
                credential_generation:1,expires_at_unix_ms:unix_time_ms().unwrap()+60_000});
            if failure=="ambiguous_limit" {result.status=ServerRegistrationApplicationStatus::Submitted;
                result.application_id=None;result.retry_after_unix_ms=Some(123_456);}
        }
        let response=RemoteWireResponse::RegistrationResult {result:Box::new(result)};
        let expected=match failure {"metadata"=>"server.client_metadata_unavailable",
            "grant"=>"server.account_credential_store_unavailable",_=>"server.client_response_invalid"};
        assert_eq!(finish_registration(&owner,state,Ok(response),&attempted),Err(expected));
        assert!(attempted.load(Ordering::Acquire) && owner.state.lock().unwrap().registration_attempted);
        assert_eq!(begin_registration_attempt(&owner,&attempted),Err("server.registration_effect_uncertain"));
        assert_eq!(owner.state.lock().unwrap().application_id,None);
    }
}

#[test]
fn current_revoke_or_owner_replace_cannot_publish_grant_or_staged_metadata() {
    let fixture=Fixture::new();let owner=fixture.owner();
    let reference=credential_reference(&fixture.scope.current.formal_person_id,&fixture.scope.device_id,&"b".repeat(32),"synthetic-member").unwrap();
    let old=SecretBytes::from_bytes(b"old-synthetic-grant".to_vec()).unwrap();
    let next=SecretBytes::from_bytes(b"new-synthetic-grant".to_vec()).unwrap();
    GuardedGrantStore(&owner).replace(&reference,&old).unwrap();
    let target=fixture.root.join("scoped-public-metadata.json");let staged=fixture.root.join("scoped-public-metadata.tmp");
    fs::write(&target,b"old-public-metadata").unwrap();fs::write(&staged,b"new-public-metadata").unwrap();
    let replacement=fixture.owner();
    assert!(GuardedGrantStore(&owner).replace(&reference,&next).is_err());
    assert!(local_publish(&owner,||fs::rename(&staged,&target).map_err(|_| INVALID)).is_err());
    assert_eq!(fixture.store.lock().unwrap().replaces,1);
    assert_eq!(fs::read(&target).unwrap(),b"old-public-metadata");
    assert!(staged.exists());
    crate::hosts().lock().unwrap().get_mut(&fixture.host).unwrap().dispatch(crate::host::Request::Lock,None).unwrap();
    assert!(GuardedGrantStore(&replacement).replace(&reference,&next).is_err());
    assert!(local_publish(&replacement,||fs::rename(&staged,&target).map_err(|_| INVALID)).is_err());
    assert_eq!(fixture.store.lock().unwrap().values.get(reference.as_str()).unwrap(),b"old-synthetic-grant");
    assert_eq!(fixture.store.lock().unwrap().replaces,1);
    assert_eq!(fs::read(target).unwrap(),b"old-public-metadata");
}

#[test]
fn round2_publication_gate_does_not_own_main_state_and_control_key_binds_every_authority_dimension() {
    let fixture=Fixture::new();let owner=fixture.owner();
    let _publication=owner.publication_gate.lock().unwrap();
    assert!(owner.state.try_lock().is_ok());
    let state=owner.state.lock().unwrap().clone();
    let session=RemoteAuthenticatedSession {schema_version:REMOTE_AUTH_SESSION_SCHEMA_VERSION,session_id:"1".repeat(32),
        kind:RemoteAuthenticatedSessionKind::ServerMember,server_id:Some("2".repeat(32)),workspace_id:"3".repeat(32),
        person_id:"4".repeat(64),device_id:"5".repeat(32),member_id:Some("6".repeat(32)),
        granted_capabilities:mobile_server_member_capabilities(),policy_generation:1,created_at_unix_ms:1,
        idle_expires_at_unix_ms:1000,expires_at_unix_ms:2000};
    let snapshot=AuthSnapshot {state,session,generation:7};
    let key=control_key(&owner,&snapshot,ControlLane::Control).unwrap();
    assert!(key==control_key(&owner,&snapshot,ControlLane::Control).unwrap());
    assert!(key!=control_key(&owner,&snapshot,ControlLane::LegacyResource).unwrap());
    for field in ["server","workspace","member","person","device","session","generation"] {
        let mut changed=snapshot.clone();
        match field {
            "server"=>changed.session.server_id=Some("f".repeat(32)),
            "workspace"=>changed.session.workspace_id="f".repeat(32),
            "member"=>changed.session.member_id=Some("f".repeat(32)),
            "person"=>changed.session.person_id="f".repeat(64),
            "device"=>changed.session.device_id="f".repeat(32),
            "session"=>changed.session.session_id="f".repeat(32),
            _=>changed.generation+=1,
        }
        assert!(key!=control_key(&owner,&changed,ControlLane::Control).unwrap(),"{field}");
    }
}

#[test]
fn round2_late_threads_cannot_publish_health_into_a_reauthenticated_generation_or_session() {
    let fixture=Fixture::new();let owner=fixture.owner();
    let session=RemoteAuthenticatedSession {schema_version:REMOTE_AUTH_SESSION_SCHEMA_VERSION,session_id:"1".repeat(32),
        kind:RemoteAuthenticatedSessionKind::ServerMember,server_id:Some("a".repeat(32)),workspace_id:"b".repeat(32),
        person_id:fixture.scope.current.formal_person_id.clone(),device_id:fixture.scope.device_id.clone(),member_id:Some("6".repeat(32)),
        granted_capabilities:mobile_server_member_capabilities(),policy_generation:1,created_at_unix_ms:1,
        idle_expires_at_unix_ms:1000,expires_at_unix_ms:2000};
    let authentication=RemoteAuthenticationResult {session:session.clone(),
        workspace_page:WorkspacePageDeclaration {schema_version:WORKSPACE_PAGE_SCHEMA_VERSION,workspace_id:session.workspace_id.clone(),
            display_name:"Synthetic state-only interleaving".to_owned(),public_description:None,kind:WorkspaceEntryKind::Server,
            fixed_modules:vec![],components:vec![],channels:vec![],missing_components:vec![]},
        member_card:None,account_grant:None,member_role_id:None,member_role_display_name:None,personal_trust_bundle:None};
    let snapshot={
        let mut state=owner.state.lock().unwrap();state.authentication_generation=7;state.authentication=Some(authentication);
        AuthSnapshot {state:state.clone(),session,generation:7}
    };
    let threads:ConversationCall=serde_json::from_value(json!({"action":"conversation.threads_list","arguments":{
        "snapshot_workspace_event_sequence":null,"before_workspace_event_sequence":null,"before_thread_id":null,"limit":32}})).unwrap();
    // Place a successful reauthentication exactly in the former check/commit gap;
    // this is a state-only fixture, not a TLS or shared verifier execution.
    {
        let mut state=owner.state.lock().unwrap();
        assert_eq!(state.authentication_generation,snapshot.generation);
        assert_eq!(state.authentication.as_ref().unwrap().session,snapshot.session);
        state.authentication_generation=8;state.authentication.as_mut().unwrap().session.session_id="2".repeat(32);
        state.maintenance_read_ready=false;
    }
    assert_eq!(require_snapshot(&owner,&snapshot),Err("remote.session_expired"));
    assert_eq!(control_lease(&owner,&snapshot,ControlLane::Control,Instant::now()).err().unwrap().code(),"remote.session_expired");
    assert_eq!(transport_code(RemoteTransportErrorKind::OperationCancelled),STALE);
    assert_eq!(commit_invocation(&owner,&snapshot,&threads,&json!({})),Err("remote.session_expired"));
    assert!(!owner.state.lock().unwrap().maintenance_read_ready);
    let current={let state=owner.state.lock().unwrap();AuthSnapshot {state:state.clone(),
        session:state.authentication.as_ref().unwrap().session.clone(),generation:state.authentication_generation}};
    commit_invocation(&owner,&current,&threads,&json!({})).unwrap();
    assert!(owner.state.lock().unwrap().maintenance_read_ready);
    for code in ["remote.session_expired",STALE,"remote.response_receive_failed"] {
        invalidate_read_observation(&owner,snapshot.generation,&snapshot.session,code);
        assert!(owner.state.lock().unwrap().maintenance_read_ready);
    }
    {
        let mut state=owner.state.lock().unwrap();state.authentication.as_mut().unwrap().session.session_id="3".repeat(32);
        state.maintenance_read_ready=false;
    }
    assert_eq!(require_snapshot(&owner,&current),Err(STALE));
    assert_eq!(commit_invocation(&owner,&current,&threads,&json!({})),Err(STALE));
    assert!(!owner.state.lock().unwrap().maintenance_read_ready);
    let mut future=current.clone();future.generation+=1;
    assert_eq!(require_snapshot(&owner,&future),Err(STALE));
    assert_eq!(commit_invocation(&owner,&future,&threads,&json!({})),Err(STALE));
    owner.state.lock().unwrap().authentication=None;
    assert_eq!(require_snapshot(&owner,&current),Err(STALE));
    owner.active.store(false,Ordering::Release);
    assert_eq!(require_snapshot(&owner,&snapshot),Err(STALE));
}

fn signed_claims(signing:&yichen_identity::SigningKeyHandle,domain:&str,claims:&impl Serialize)->String {
    signing.sign(&SignatureDomain::new(domain).unwrap(),&serde_json::to_vec(claims).unwrap()).as_bytes()
        .iter().map(|byte|format!("{byte:02x}")).collect()
}
pub(super) fn signed_state(fixture:&Fixture)->(State,yichen_identity::SigningKeyHandle) {
    let now=unix_time_ms().unwrap();
    let signing=IdentityCrypto::new().generate_signing_key().unwrap();
    let hex=|bytes:&[u8]|bytes.iter().map(|byte|format!("{byte:02x}")).collect::<String>();
    let tls=yichen_interconnect::generate_tls_identity(&"a".repeat(32)).unwrap();
    let license_claims=ServerLicenseClaims {schema_version:SERVER_LICENSE_SCHEMA_VERSION,server_id:"a".repeat(32),workspace_id:"b".repeat(32),
        display_name:"Synthetic capacity-only server".into(),server_public_key:hex(signing.public_key().as_bytes()),
        tls_server_name:tls.server_name().into(),tls_certificate_der_base64:crate::workspace_proof::encode_base64url(tls.certificate_der()),
        tls_certificate_sha256:tls.fingerprint().as_str().into(),candidate_addresses:vec!["https://127.0.0.1:28450".into()],
        registration_path:SERVER_REGISTRATION_PATH.into(),created_at_unix_ms:now-1000,expires_at_unix_ms:Some(now+60_000)};
    let license=ServerLicense {signature:signed_claims(&signing,"server.license",&license_claims),claims:license_claims};
    let claims=ServerMemberCardClaims {schema_version:SERVER_MEMBER_CARD_SCHEMA_VERSION,server_id:"a".repeat(32),workspace_id:"b".repeat(32),
        member_id:"6".repeat(32),person_id:fixture.scope.current.formal_person_id.clone(),account_authorization:None,
        role:ServerMemberRole::Member,primary_role_id:"member".into(),status:ServerMemberStatus::Active,group_ids:vec!["all_members".into()],
        allowed_devices:vec![ServerMemberDeviceClaim {device_id:fixture.scope.device_id.clone(),device_public_key:fixture.scope.device_public_key.clone()}],
        policy_generation:1,issued_at_unix_ms:now-1000,expires_at_unix_ms:now+60_000};
    let card=ServerMemberCard {signature:signed_claims(&signing,"server.membercard",&claims),claims};
    let session=RemoteAuthenticatedSession {schema_version:REMOTE_AUTH_SESSION_SCHEMA_VERSION,session_id:"1".repeat(32),
        kind:RemoteAuthenticatedSessionKind::ServerMember,server_id:Some("a".repeat(32)),workspace_id:"b".repeat(32),
        person_id:fixture.scope.current.formal_person_id.clone(),device_id:fixture.scope.device_id.clone(),member_id:Some("6".repeat(32)),
        granted_capabilities:mobile_server_member_capabilities(),policy_generation:1,created_at_unix_ms:now-1000,
        idle_expires_at_unix_ms:now+30_000,expires_at_unix_ms:now+60_000};
    let authentication=RemoteAuthenticationResult {session,workspace_page:WorkspacePageDeclaration {schema_version:WORKSPACE_PAGE_SCHEMA_VERSION,
        workspace_id:"b".repeat(32),display_name:"Synthetic capacity-only server".into(),public_description:None,kind:WorkspaceEntryKind::Server,
        fixed_modules:vec![],components:vec![],channels:vec![],missing_components:vec![]},member_card:Some(card.clone()),account_grant:None,
        member_role_id:Some("member".into()),member_role_display_name:Some("Member".into()),personal_trust_bundle:None};
    let mut state=fresh_state(license,None);
    state.card=Some(card);state.authentication=Some(authentication);state.authentication_generation=1;
    (state,signing)
}

#[test]
fn server_member_expired_card_selects_scoped_refresh_but_cannot_authorize_business_or_fresh_authentication() {
    let fixture=Fixture::new();let owner=fixture.owner();let (mut state,signing)=signed_state(&fixture);
    let now=unix_time_ms().unwrap();
    let card=state.card.as_mut().unwrap();
    card.claims.issued_at_unix_ms=now-172_800_000;card.claims.expires_at_unix_ms=now-86_400_000;
    card.signature=signed_claims(&signing,"server.membercard",&card.claims);
    let member_id=card.claims.member_id.clone();
    state.authentication.as_mut().unwrap().member_card=state.card.clone();
    let grant=ServerAccountGrant {account_name:"synthetic-refresh".into(),member_id,
        grant_id:"7".repeat(32),secret:RemoteRegistrationSecret::new("8".repeat(64)).unwrap(),
        credential_generation:1,expires_at_unix_ms:now+2_592_000_000};
    let binding=owner.binding(&state.license.claims.workspace_id);
    persist_account_grant(&binding,&grant,None,now,&GuardedGrantStore(&owner)).unwrap();
    validate_card_binding(&fixture.scope,&state).unwrap();
    assert!(matches!(load_account_authentication(&binding,state.card.as_ref(),None,now,&GuardedGrantStore(&owner)).unwrap(),
        Some(ServerAccountAuthentication::Refresh {member_id,grant_id,..}) if member_id==grant.member_id && grant_id==grant.grant_id));
    assert_eq!(validate_card(&fixture.scope,&state),Err("remote.member_card_binding_invalid"));
    assert_eq!(session_view_inner(&owner,&state).unwrap_err(),"remote.member_card_binding_invalid");
    assert_eq!(verify_server_authentication(&state.license,state.authentication.as_ref().unwrap(),now),
        Err("remote.member_card_binding_invalid"));
    let mut expired=grant.clone();expired.expires_at_unix_ms=now;
    let reference=credential_reference(binding.person_id,binding.device_id,binding.workspace_id,&grant.member_id).unwrap();
    GuardedGrantStore(&owner).replace(&reference,&SecretBytes::from_bytes(serde_json::to_vec(&expired).unwrap()).unwrap()).unwrap();
    assert!(matches!(load_account_authentication(&binding,state.card.as_ref(),None,now,&GuardedGrantStore(&owner)),
        Err("server.account_login_required")));
}

#[test]
fn server_member_known_source_keeps_signed_pin_after_invitation_expiry_while_first_use_stays_strict() {
    let fixture=Fixture::new();let (mut state,signing)=signed_state(&fixture);let now=unix_time_ms().unwrap();
    let fingerprint=state.license.claims.tls_certificate_sha256.clone();
    state.license.claims.created_at_unix_ms=now-172_800_000;state.license.claims.expires_at_unix_ms=Some(now-1);
    state.license.signature=signed_claims(&signing,"server.license",&state.license.claims);
    let first_use=fresh_state(state.license.clone(),None);
    assert!(matches!(pin_for_state(&first_use),Err("server.invitation_invalid")));
    assert_eq!(pin_for_state(&state).unwrap().fingerprint().as_str(),fingerprint);
    let mut pending=first_use;pending.application_id=Some("9".repeat(32));
    assert_eq!(pin_for_state(&pending).unwrap().fingerprint().as_str(),fingerprint);
    for field in ["signature","fingerprint"] {
        let mut tampered=state.clone();
        if field=="signature" {tampered.license.signature="0".repeat(128);}
        else {
            tampered.license.claims.tls_certificate_sha256="f".repeat(64);
            tampered.license.signature=signed_claims(&signing,"server.license",&tampered.license.claims);
        }
        assert!(matches!(pin_for_state(&tampered),Err("server.invitation_invalid")),"{field}");
    }
}

#[test]
fn server_member_refresh_selector_rejects_wrong_binding_tampering_and_inactive_cards() {
    let fixture=Fixture::new();let (state,signing)=signed_state(&fixture);let now=unix_time_ms().unwrap();
    for field in ["person","server","workspace","device","device_key","suspended","removed","future_issued","signature"] {
        let mut changed=state.clone();let card=changed.card.as_mut().unwrap();
        match field {
            "person"=>card.claims.person_id="f".repeat(64),
            "server"=>card.claims.server_id="e".repeat(32),
            "workspace"=>card.claims.workspace_id="e".repeat(32),
            "device"=>card.claims.allowed_devices[0].device_id="e".repeat(32),
            "device_key"=>card.claims.allowed_devices[0].device_public_key="e".repeat(64),
            "suspended"=>card.claims.status=ServerMemberStatus::Suspended,
            "removed"=>card.claims.status=ServerMemberStatus::Removed,
            "future_issued"=>{card.claims.issued_at_unix_ms=now+SERVER_CLIENT_CLOCK_SKEW_MS+60_000;
                card.claims.expires_at_unix_ms=card.claims.issued_at_unix_ms+60_000;},
            _=>{},
        }
        card.signature=if field=="signature" {"0".repeat(128)} else {signed_claims(&signing,"server.membercard",&card.claims)};
        assert!(validate_card_binding(&fixture.scope,&changed).is_err(),"{field}");
    }
    let path=metadata_path(&fixture.scope,&state.license.claims.server_id,&state.license.claims.workspace_id);
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    for field in ["person","device","server","workspace"] {
        let mut metadata=Metadata {schema_version:1,person_id:fixture.scope.current.formal_person_id.clone(),
            device_id:fixture.scope.device_id.clone(),server_license:state.license.clone(),locator:None,
            application_id:None,member_card:state.card.clone()};
        match field {
            "person"=>metadata.person_id="f".repeat(64),
            "device"=>metadata.device_id="e".repeat(32),
            "server"=>metadata.server_license.claims.server_id="e".repeat(32),
            _=>metadata.server_license.claims.workspace_id="e".repeat(32),
        }
        fs::write(&path,serde_json::to_vec(&metadata).unwrap()).unwrap();
        let attempted=AtomicBool::new(false);
        assert_eq!(dispatch(fixture.host,Request::Restore {current:fixture.scope.current.clone(),
            server_id:state.license.claims.server_id.clone(),workspace_id:state.license.claims.workspace_id.clone()},
            &[],&[],&attempted).unwrap_err(),"server.client_metadata_invalid");
        assert!(!attempted.load(Ordering::Acquire));
    }
}

#[test]
fn server_member_pending64_rejects_before_dispatch_and_only_exact_terminal_commits_release() {
    let fixture=Fixture::new();let owner=fixture.owner();let (mut state,_)=signed_state(&fixture);
    let original:BTreeSet<String>=(1..=64).map(|id|format!("{id:032x}")).collect();
    state.authentication_generation=7;state.attempted=original.clone();*owner.state.lock().unwrap()=state;
    let snapshot=auth_snapshot(&owner).unwrap();
    let call=|action:&str,id:u32|serde_json::from_value::<ConversationCall>(json!({"action":action,"arguments":{
        "mutation_id":format!("{id:032x}"),"target":{"kind":"public_room"},"reply_to_message_id":null,"body_text":"Synthetic capacity input"}})).unwrap();
    let overflow=AtomicBool::new(false);
    assert_eq!(invoke_once(&owner,&snapshot,&call("conversation.message_send",65),&overflow,Instant::now()+Duration::from_secs(1))
        .unwrap_err().code(),"server.client_pending_limit");
    assert!(!overflow.load(Ordering::Acquire));
    let duplicate=AtomicBool::new(false);
    assert_eq!(invoke_once(&owner,&snapshot,&call("conversation.message_send",1),&duplicate,Instant::now()+Duration::from_secs(1))
        .unwrap_err().code(),"server.message_effect_uncertain");
    assert!(duplicate.load(Ordering::Acquire));
    assert_eq!(owner.state.lock().unwrap().attempted,original);

    let receipt=call("conversation.message_receipt",2);
    commit_invocation(&owner,&snapshot,&receipt,&json!({"data":{"receipt":{"result":null}}})).unwrap();
    let read:ConversationCall=serde_json::from_value(json!({"action":"conversation.read_update","arguments":{
        "mutation_id":format!("{:032x}",3),"thread_id":"7".repeat(32),"last_read_thread_sequence":1}})).unwrap();
    commit_invocation(&owner,&snapshot,&read,&json!({"data":{"receipt":{"result":{}}}})).unwrap();
    let mut stale=snapshot.clone();stale.generation+=1;
    assert_eq!(commit_invocation(&owner,&stale,&receipt,&json!({"data":{"receipt":{"result":{}}}})),Err(STALE));
    assert_eq!(owner.state.lock().unwrap().attempted,original);
    let mut superseded=snapshot.clone();superseded.generation-=1;
    assert_eq!(commit_invocation(&owner,&superseded,&receipt,&json!({"data":{"receipt":{"result":{}}}})),Err("remote.session_expired"));
    assert_eq!(owner.state.lock().unwrap().attempted,original);
    // The decoder's exact receipt/expiry checks are exercised by the existing client test.
    commit_invocation(&owner,&snapshot,&receipt,&json!({"data":{"receipt":{"result":{}}}})).unwrap();
    commit_invocation(&owner,&snapshot,&call("conversation.message_send",1),&json!({})).unwrap();
    let expected:BTreeSet<String>=(3..=64).map(|id|format!("{id:032x}")).collect();
    assert_eq!(owner.state.lock().unwrap().attempted,expected);
}

#[test]
fn round2_read_health_invalidation_requires_the_exact_final_attempt_authentication() {
    let fixture=Fixture::new();let owner=fixture.owner();let (mut state,_)=signed_state(&fixture);
    state.maintenance_read_ready=true;*owner.state.lock().unwrap()=state;
    let snapshot=auth_snapshot(&owner).unwrap();
    for code in ["remote.capability_forbidden","server.client_pending_limit","server.message_effect_uncertain"] {
        invalidate_read_observation(&owner,snapshot.generation,&snapshot.session,code);
        assert!(owner.state.lock().unwrap().maintenance_read_ready);
    }
    let mut wrong_session=snapshot.session.clone();wrong_session.session_id="2".repeat(32);
    invalidate_read_observation(&owner,snapshot.generation,&wrong_session,"remote.session_expired");
    assert!(owner.state.lock().unwrap().maintenance_read_ready);
    invalidate_read_observation(&owner,snapshot.generation+1,&snapshot.session,"remote.session_expired");
    assert!(owner.state.lock().unwrap().maintenance_read_ready);
    invalidate_read_observation(&owner,snapshot.generation,&snapshot.session,"remote.response_receive_failed");
    assert!(!owner.state.lock().unwrap().maintenance_read_ready);
}

#[test]
fn local_publication_holds_both_guards_and_native_metadata_has_no_secrets() {
    let fixture=Fixture::new();let owner=fixture.owner();
    local_publish(&owner,|| {
        assert!(owners().try_lock().is_err());assert!(crate::hosts().try_lock().is_err());Ok(())
    }).unwrap();
    let state=owner.state.lock().unwrap();
    let safe=owner.public(&state);
    assert!(safe.get("member_card").is_none() && safe.get("session").is_none() && safe.get("account_grant").is_none());
    let bytes=serde_json::to_vec(&Metadata {schema_version:1,person_id:fixture.scope.current.formal_person_id.clone(),
        device_id:fixture.scope.device_id.clone(),server_license:state.license.clone(),locator:None,application_id:None,member_card:None}).unwrap();
    for forbidden in ["password", "account_grant", "auth_session_id", "workspace_database_key"] {
        assert!(!std::str::from_utf8(&bytes).unwrap().contains(forbidden));
    }
}

#[test]
fn ffi_owner_retirement_rejects_every_storage_callback_without_drop_deletion() {
    let fixture=Fixture::new();let owner=fixture.owner();
    let reference=ProtectedSecretRef::new(format!("serveraccount.{}","a".repeat(64))).unwrap();
    let secret=SecretBytes::from_bytes(b"synthetic-grant".to_vec()).unwrap();
    GuardedGrantStore(&owner).replace(&reference,&secret).unwrap();
    let calls=fixture.store.lock().unwrap().calls;
    retire_host(fixture.host);
    assert!(GuardedGrantStore(&owner).load(&reference).is_err());
    assert!(GuardedGrantStore(&owner).replace(&reference,&secret).is_err());
    assert!(GuardedGrantStore(&owner).delete(&reference).is_err());
    drop(owner);
    assert_eq!(fixture.store.lock().unwrap().calls,calls);
    assert_eq!(fixture.store.lock().unwrap().values.get(reference.as_str()).unwrap(),b"synthetic-grant");
}

#[test]
fn concurrent_logout_waits_for_current_local_commit_then_rejects_later_publish() {
    use std::sync::mpsc;
    use std::time::Duration;
    let fixture=Fixture::new();let owner=fixture.owner();
    let publishing=owner.clone();
    let (entered_tx,entered_rx)=mpsc::channel();let (release_tx,release_rx)=mpsc::channel();
    let publisher=std::thread::spawn(move || local_publish(&publishing,|| {
        entered_tx.send(()).unwrap();release_rx.recv_timeout(Duration::from_secs(5)).unwrap();Ok(())
    }));
    entered_rx.recv_timeout(Duration::from_secs(5)).unwrap();
    let host=fixture.host;
    let (started_tx,started_rx)=mpsc::channel();let (done_tx,done_rx)=mpsc::channel();
    let logout=std::thread::spawn(move || {
        started_tx.send(()).unwrap();
        crate::hosts().lock().unwrap().get_mut(&host).unwrap().dispatch(crate::host::Request::Lock,None).unwrap();
        done_tx.send(()).unwrap();
    });
    started_rx.recv_timeout(Duration::from_secs(5)).unwrap();
    assert!(done_rx.recv_timeout(Duration::from_millis(30)).is_err());
    release_tx.send(()).unwrap();
    assert!(publisher.join().unwrap().is_ok());
    logout.join().unwrap();done_rx.recv_timeout(Duration::from_secs(5)).unwrap();
    assert!(local_publish(&owner,||Ok(())).is_err());
}
