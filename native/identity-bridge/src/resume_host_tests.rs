//! Real original password/package/device/profile/credential services, with a HOST-ONLY encrypted vault.
use super::*;
use std::collections::BTreeMap;
use std::sync::Mutex;

const PASSWORD:&str="Original production password for resume contract tests";
const PID:&str="PID_RESUME_CONTRACT";
const CLOCK:[u64;3]=[17,1_800_000_000_000,12_000];

#[derive(Default)]
struct TestStore(Mutex<BTreeMap<String,Vec<u8>>>);
impl ProtectedSecretStore for TestStore {
    fn store_new(&self,reference:&ProtectedSecretRef,secret:&SecretBytes)->std::result::Result<(),ProtectedSecretStoreError> {
        let mut values=self.0.lock().expect("test store");
        if values.contains_key(reference.as_str()) {return Err(ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::AlreadyExists));}
        values.insert(reference.as_str().to_owned(),secret.expose().to_vec());Ok(())
    }
    fn load(&self,reference:&ProtectedSecretRef)->std::result::Result<SecretBytes,ProtectedSecretStoreError> {
        let bytes=self.0.lock().expect("test store").get(reference.as_str()).cloned()
            .ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;
        SecretBytes::from_bytes(bytes).map_err(|_|ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::InvalidSecret))
    }
    fn delete(&self,reference:&ProtectedSecretRef)->std::result::Result<(),ProtectedSecretStoreError> {
        self.0.lock().expect("test store").remove(reference.as_str()).ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;Ok(())
    }
}
struct Fixture {root:PathBuf,host:Host,store:Arc<TestStore>,vault:Arc<MobileResumeVault>}
impl Fixture {
    fn new()->Self {
        let root=std::env::temp_dir().join(format!("yichen-resume-test-{}",random_id().expect("random")));
        let store=Arc::new(TestStore::default());
        let vault=Arc::new(MobileResumeVault::test_only(CLOCK));
        let mut host=Host::new(Configuration{root:root.clone(),hardware_fingerprint:"1".repeat(64)},store.clone()).expect("host");
        host.bind_resume_vault(vault.clone()).expect("vault");
        Self{root,host,store,vault}
    }
    fn reopen(&mut self) {
        let mut host=Host::new(Configuration{root:self.root.clone(),hardware_fingerprint:"1".repeat(64)},self.store.clone()).expect("reopen");
        host.bind_resume_vault(self.vault.clone()).expect("bind");
        self.host=host;
    }
    fn create(&mut self)->Value {
        self.host.dispatch(Request::Create{account_name:"resume-person".to_owned(),display_name:"Original Formal Person".to_owned(),
            password:pass(PASSWORD),device_name:"Test Phone".to_owned(),device_type:DeviceType::Phone},None).expect("create")
    }
    fn ready(&mut self)->(Value,ExternalCoreAdminCredentialState) {
        let pending=self.create();
        let snapshot=self.host.dispatch(Request::ConfirmBackup{formal_person_id:pending["formal_person_id"].as_str().expect("id").to_owned()},None).expect("backup");
        let state=enroll(&mut self.host);(snapshot,state)
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let base=std::env::temp_dir();
        if self.root.starts_with(base) && self.root.file_name().is_some_and(|n|n.to_string_lossy().starts_with("yichen-resume-test-")) {
            let _=fs::remove_dir_all(&self.root);
        }
    }
}
fn pass(value:&str)->Passphrase {Passphrase(SecretInput::from_utf8(value.to_owned()).expect("input"))}
fn enroll(host:&mut Host)->ExternalCoreAdminCredentialState {
    host.dispatch(Request::CredentialsLoad{states:vec![],bound_person_id:PID.to_owned()},None).expect("credentials");
    let state=host.dispatch(Request::RegisterCredential{voter_person_id:PID.to_owned(),password:None},
        Some(Box::new(|previous,_next|{assert!(previous.is_none());Ok(())}))).expect("persisted credential");
    serde_json::from_value(state).expect("public state")
}
fn authorize(snapshot:&Value)->Request {
    Request::Authorize{generation:snapshot["generation"].as_u64().expect("generation"),
        auth_session_id:snapshot["auth_session_id"].as_str().expect("session").to_owned(),
        formal_person_id:snapshot["formal_person_id"].as_str().expect("id").to_owned(),
        workspace_database_key:snapshot["workspace_database_key"].as_str().expect("key").to_owned()}
}

#[test]
fn new_session_preserves_original_identity_three_ids_package_and_sensitive_password_contract() {
    let mut fixture=Fixture::new();let (before,state)=fixture.ready();
    let path=PathBuf::from(before["package_path"].as_str().expect("path"));let bytes=fs::read(&path).expect("package");
    let remembered=fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
    assert_eq!(remembered["expires_at_unix_ms"].as_u64().expect("expiry")-remembered["issued_at_unix_ms"].as_u64().expect("issued"),7*resume::DAY_MS);
    fixture.reopen();let restored=fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
    assert_eq!(restored["auth_method"],"protected_resume");
    for name in ["formal_person_id","native_principal_id","device_id","workspace_database_key"] {assert_eq!(before[name],restored[name]);}
    assert_ne!(before["auth_session_id"],restored["auth_session_id"]);
    assert_eq!(fs::read(path).expect("package"),bytes);
    assert!(fixture.host.dispatch(authorize(&before),None).is_err());
    fixture.host.dispatch(authorize(&restored),None).expect("current scope");
    assert!(fixture.host.dispatch(Request::RememberLogin{duration_days:30},None).is_err());
    assert!(fixture.host.dispatch(Request::CredentialsLoad{states:vec![],bound_person_id:PID.to_owned()},None).is_err());
    fixture.host.dispatch(Request::CredentialsLoad{states:vec![state],bound_person_id:PID.to_owned()},None).expect("existing credentials");
    assert!(fixture.host.dispatch(Request::RegisterCredential{voter_person_id:PID.to_owned(),password:Some(pass(PASSWORD))},Some(Box::new(|_,_|Ok(())))).is_err());
    let purpose=ReauthPurpose::MemoryPrivilegedMaintain;
    let issue=|password|Request::IssueReceipt{voter_person_id:PID.to_owned(),password:pass(password),proposal_id:"sensitive-action".to_owned(),
        proposal_hash:"a".repeat(64),purpose,decision:GovernanceVoteDecision::Yes};
    assert!(fixture.host.dispatch(issue("wrong password"),None).is_err());
    let receipt=fixture.host.dispatch(issue(PASSWORD),None).expect("manual original password receipt");
    assert_eq!(receipt["expires_at_unix_ms"].as_u64().expect("expiry")-receipt["issued_at_unix_ms"].as_u64().expect("issued"),300_000);
    let domain=SignatureDomain::new("resume.contract").expect("domain");
    let root=&fixture.host.session.as_ref().expect("session").root_identity;
    root.identity().identity_public_key().verify(&domain,b"same original root",&root.sign_root(&domain,b"same original root")).expect("original signing root");
}

#[test]
fn all_supported_fixed_deadlines_lock_an_active_session_on_the_next_permission_check() {
    for days in [3,7,30] {
        let mut fixture=Fixture::new();fixture.ready();
        fixture.host.dispatch(Request::RememberLogin{duration_days:days},None).expect("remember");
        fixture.reopen();let active=fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
        let delta=u64::from(days)*resume::DAY_MS;
        fixture.vault.test_device_locked(true);
        fixture.vault.test_clock([CLOCK[0],CLOCK[1]+delta-1,CLOCK[2]+delta-1]);
        fixture.host.dispatch(authorize(&active),None).expect("original fixed grant still active while locked");
        fixture.vault.test_clock([CLOCK[0],CLOCK[1]+delta,CLOCK[2]+delta]);
        assert!(fixture.host.dispatch(authorize(&active),None).is_err());
        let locked=fixture.host.dispatch(Request::Status,None).expect("status");
        assert_eq!(locked["authenticated"],false);assert_eq!(locked["remembered_login"]["state"],"expired");
    }
}

#[test]
fn fresh_password_backup_and_formal_ready_are_all_required() {
    let mut fixture=Fixture::new();let pending=fixture.create();
    assert!(fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).is_err());
    fixture.host.dispatch(Request::ConfirmBackup{formal_person_id:pending["formal_person_id"].as_str().expect("id").to_owned()},None).expect("backup");
    assert!(fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).is_err());
    enroll(&mut fixture.host);
    fixture.vault.test_clock([CLOCK[0],CLOCK[1]+300_000,CLOCK[2]+300_000]);
    assert_eq!(fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).expect_err("stale password"),"identity.resume.password_required");
    assert!(fixture.host.dispatch(Request::RememberLogin{duration_days:31},None).is_err());
}

#[test]
fn whole_phone_reboot_and_modified_original_package_reject_cold_resume() {
    let mut fixture=Fixture::new();let (ready,_)=fixture.ready();
    fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
    let package=PathBuf::from(ready["package_path"].as_str().expect("path"));let mut bytes=fs::read(&package).expect("package");
    let last=bytes.len()-1;bytes[last]^=1;fs::write(package,bytes).expect("test tamper");
    fixture.reopen();assert!(fixture.host.dispatch(Request::ResumeLogin,None).is_err());assert!(fixture.host.session.is_none());
    let mut second=Fixture::new();second.ready();second.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
    second.vault.test_clock([CLOCK[0]+1,CLOCK[1]+1000,100]);second.reopen();
    assert!(second.host.dispatch(Request::ResumeLogin,None).is_err());assert!(second.host.session.is_none());
}

#[test]
fn tampered_ciphertext_and_device_secret_do_not_restore_identity() {
    let mut fixture=Fixture::new();fixture.ready();fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
    fixture.vault.test_tamper();fixture.reopen();assert!(fixture.host.dispatch(Request::ResumeLogin,None).is_err());
    let mut other=Fixture::new();other.ready();other.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
    for (reference,bytes) in other.store.0.lock().expect("store").iter_mut() {if reference.starts_with("device."){*bytes=vec![7;32];}}
    other.reopen();assert!(other.host.dispatch(Request::ResumeLogin,None).is_err());assert!(other.host.session.is_none());
}

#[test]
fn explicit_lock_revokes_and_revocation_failure_still_clears_the_session() {
    let mut fixture=Fixture::new();fixture.ready();fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).expect("remember");
    fixture.host.dispatch(Request::Lock,None).expect("lock");fixture.reopen();assert!(fixture.host.dispatch(Request::ResumeLogin,None).is_err());
    let mut other=Fixture::new();other.ready();other.host.dispatch(Request::RememberLogin{duration_days:3},None).expect("remember");
    other.vault.test_fail_revoke(true);assert!(other.host.dispatch(Request::Lock,None).is_err());
    assert!(other.host.session.is_none());assert_eq!(other.host.snapshot().expect("status")["remembered_login"]["state"],"revocation_failed");
    other.reopen();assert!(other.host.dispatch(Request::ResumeLogin,None).is_err());assert!(other.host.session.is_none());
}

#[test]
fn failed_replacement_cannot_report_an_available_grant_or_restore_it() {
    let mut fixture=Fixture::new();fixture.ready();
    fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("first grant");
    fixture.vault.test_fail_store(true);
    assert_eq!(fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).expect_err("publication failure"),"identity.resume.keystore_unavailable");
    let snapshot=fixture.host.snapshot().expect("status");
    assert_eq!(snapshot["authenticated"],true);
    assert_eq!(snapshot["auth_method"],"password");
    assert_eq!(snapshot["remembered_login"]["enabled"],false);
    assert_eq!(snapshot["remembered_login"]["state"],"unavailable");
    fixture.reopen();
    assert!(fixture.host.dispatch(Request::ResumeLogin,None).is_err());
    assert!(fixture.host.session.is_none());
}

#[test]
fn missing_grant_is_disabled_without_masking_an_unavailable_vault() {
    let mut fixture=Fixture::new();
    assert_eq!(fixture.host.dispatch(Request::ResumeLogin,None).expect_err("no grant"),"identity.resume.not_found");
    let absent=fixture.host.dispatch(Request::Status,None).expect("status");
    assert_eq!(absent["authenticated"],false);
    assert_eq!(absent["remembered_login"]["state"],"disabled");
    assert_eq!(absent["remembered_login"]["enabled"],false);
    assert!(absent["remembered_login"]["reason_code"].is_null());

    let mut unavailable=Fixture::new();
    unavailable.vault.test_fail_revoke(true);
    assert!(unavailable.vault.revoke().is_err());
    assert_eq!(unavailable.host.dispatch(Request::ResumeLogin,None).expect_err("vault blocked"),"identity.resume.keystore_unavailable");
    let blocked=unavailable.host.dispatch(Request::Status,None).expect("blocked status");
    assert_eq!(blocked["remembered_login"]["state"],"revocation_failed");
    assert_eq!(blocked["remembered_login"]["reason_code"],"identity.resume.revocation_failed");
    assert_eq!(blocked["authenticated"],false);

    let mut detached=Fixture::new();
    detached.host.resume_vault=None;
    assert_eq!(detached.host.dispatch(Request::ResumeLogin,None).expect_err("vault absent"),"identity.resume.keystore_unavailable");
    let missing=detached.host.dispatch(Request::Status,None).expect("missing status");
    assert_eq!(missing["remembered_login"]["state"],"unavailable");
    assert_eq!(missing["remembered_login"]["reason_code"],"identity.resume.keystore_unavailable");
}

#[test]
fn device_lock_reuses_verified_resumed_session_without_reopening_or_renewing() {
    let mut fixture=Fixture::new();let (_,credential)=fixture.ready();
    fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).expect("remember");
    let binding=fixture.vault.public_context().expect("existing binding");
    fixture.reopen();let before=fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
    fixture.host.dispatch(Request::CredentialsLoad{states:vec![credential],bound_person_id:PID.to_owned()},None).expect("existing credentials");
    let opened=fixture.vault.test_open_calls();
    fixture.vault.test_device_locked(true);
    fixture.vault.test_fail_revoke(true);
    assert_eq!(fixture.host.dispatch(Request::Status,None).expect("verified session remains active"),before);
    fixture.host.dispatch(authorize(&before),None).expect("same verified scope while locked");
    assert_eq!(fixture.host.dispatch(Request::RememberLoginStatus,None).expect("active remembered metadata"),before["remembered_login"]);
    assert!(fixture.host.dispatch(Request::IssueReceipt{voter_person_id:PID.to_owned(),password:pass("wrong password"),
        proposal_id:"locked-sensitive-action".to_owned(),proposal_hash:"a".repeat(64),purpose:ReauthPurpose::MemoryPrivilegedMaintain,
        decision:GovernanceVoteDecision::Yes},None).is_err());
    assert_eq!(fixture.vault.test_open_calls(),opened);
    assert!(fixture.host.session.is_some());
    assert!(fixture.host.credentials.is_some());
    assert_eq!(fixture.host.bound_person_id.as_deref(),Some(PID));
    assert_eq!(fixture.host.generation,before["generation"].as_u64().expect("generation"));
    fixture.vault.test_device_locked(false);fixture.vault.test_fail_revoke(false);
    let after=fixture.host.dispatch(Request::Status,None).expect("unlocked");
    assert_eq!(after,before);
    assert_eq!(fixture.vault.public_context().expect("same fixed binding"),binding);
    fixture.host.dispatch(authorize(&before),None).expect("same scope restored");
}

#[test]
fn cold_resume_locked_once_can_retry_original_grant_after_unlock() {
    let mut fixture=Fixture::new();fixture.ready();
    let old=fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
    let binding=fixture.vault.public_context().expect("existing binding");
    fixture.vault.test_device_locked(true);fixture.reopen();
    assert_eq!(fixture.host.remembered_login["reason_code"],"identity.resume.device_locked");
    assert_eq!(fixture.host.dispatch(Request::ResumeLogin,None).expect_err("locked startup"),"identity.resume.device_locked");
    assert!(fixture.host.session.is_none());
    fixture.vault.test_device_locked(false);
    let resumed=fixture.host.dispatch(Request::ResumeLogin,None).expect("original retry");
    assert_eq!(resumed["auth_method"],"protected_resume");
    assert_eq!(resumed["remembered_login"]["expires_at_unix_ms"],old["expires_at_unix_ms"]);
    assert_eq!(fixture.vault.public_context().expect("not reissued"),binding);
}

#[test]
fn locked_store_cannot_replace_existing_grant_and_explicit_logout_still_revokes() {
    let mut fixture=Fixture::new();fixture.ready();
    fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("old grant");
    let binding=fixture.vault.public_context().expect("binding");
    fixture.vault.test_device_locked(true);
    assert_eq!(fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).expect_err("locked seal"),"identity.resume.device_locked");
    fixture.vault.test_device_locked(false);
    assert_eq!(fixture.vault.public_context().expect("old grant retained"),binding);
    fixture.reopen();fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
    fixture.vault.test_device_locked(true);
    fixture.host.dispatch(Request::Lock,None).expect("explicit logout even locked");
    assert!(fixture.host.session.is_none());
    fixture.vault.test_device_locked(false);
    assert_eq!(fixture.vault.public_context().expect_err("explicitly revoked"),"identity.resume.not_found");
}

#[test]
fn expired_or_clock_invalid_session_still_invalidates_while_device_locked() {
    for scenario in ["expiry","boot","rollback"] {
        let mut fixture=Fixture::new();fixture.ready();
        fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).expect("remember");
        fixture.reopen();fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
        fixture.vault.test_device_locked(true);
        fixture.vault.test_clock(match scenario {
            "expiry"=>[CLOCK[0],CLOCK[1]+3*resume::DAY_MS,CLOCK[2]+3*resume::DAY_MS],
            "boot"=>[CLOCK[0]+1,CLOCK[1]+1000,100],
            _=>[CLOCK[0],CLOCK[1]-1,CLOCK[2]],
        });
        let result=fixture.host.dispatch(Request::Status,None).expect("invalidated status");
        assert_eq!(result["authenticated"],false);
        assert_eq!(result["remembered_login"]["reason_code"],if scenario=="expiry" {"identity.resume.expired"} else {"identity.resume.clock_invalid"});
        fixture.vault.test_device_locked(false);
        assert_eq!(fixture.vault.public_context().expect_err("invalid grant revoked"),"identity.resume.not_found");
    }
}

#[test]
fn damaged_disk_material_is_not_used_by_active_session_and_cold_restore_still_rejects_it() {
    let mut fixture=Fixture::new();fixture.ready();
    fixture.host.dispatch(Request::RememberLogin{duration_days:30},None).expect("remember");
    fixture.reopen();let active=fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
    let opened=fixture.vault.test_open_calls();
    fixture.vault.test_device_locked(true);fixture.vault.test_tamper();
    assert_eq!(fixture.host.dispatch(Request::Status,None).expect("uses previously verified material"),active);
    fixture.host.dispatch(authorize(&active),None).expect("same verified scope");
    assert_eq!(fixture.vault.test_open_calls(),opened);
    fixture.reopen();
    assert_eq!(fixture.host.dispatch(Request::ResumeLogin,None).expect_err("new host cannot restore while locked"),"identity.resume.device_locked");
    assert!(fixture.host.session.is_none());
    fixture.vault.test_device_locked(false);
    assert_eq!(fixture.host.dispatch(Request::ResumeLogin,None).expect_err("cold AEAD still required"),"identity.resume.material_invalid");
    let result=fixture.host.dispatch(Request::Status,None).expect("damaged status");
    assert_eq!(result["authenticated"],false);
    assert_eq!(result["remembered_login"]["state"],"unavailable");
    assert_eq!(result["remembered_login"]["reason_code"],"identity.resume.material_invalid");
    assert_eq!(fixture.vault.public_context().expect_err("damaged grant revoked"),"identity.resume.not_found");
}

#[test]
fn changed_disk_deadline_cannot_replace_or_extend_the_verified_session_binding() {
    let mut fixture=Fixture::new();fixture.ready();
    fixture.host.dispatch(Request::RememberLogin{duration_days:3},None).expect("remember");
    let original=fixture.vault.public_context().expect("original protected binding");
    fixture.reopen();let active=fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
    let opened=fixture.vault.test_open_calls();
    let mut longer:Binding=serde_json::from_slice(&original).expect("test binding");
    longer.duration_days=30;
    longer.expires_at_unix_ms=CLOCK[1]+30*resume::DAY_MS;
    longer.expires_at_elapsed_ms=CLOCK[2]+30*resume::DAY_MS;
    // Even a test-only authenticated disk rewrite must not become Session's binding.
    fixture.vault.test_rewrite_context(&serde_json::to_vec(&longer).expect("test longer binding"));
    fixture.vault.test_device_locked(true);
    let delta=3*resume::DAY_MS-1;
    fixture.vault.test_clock([CLOCK[0],CLOCK[1]+delta,CLOCK[2]+delta]);
    fixture.host.dispatch(authorize(&active),None).expect("original session valid just before original expiry");
    assert_eq!(fixture.host.dispatch(Request::RememberLoginStatus,None).expect("trusted original deadline"),active["remembered_login"]);
    assert_eq!(fixture.vault.test_open_calls(),opened);
    assert_eq!(serde_json::to_vec(fixture.host.session.as_ref().expect("session").resumed.as_ref().expect("verified binding")).expect("session binding"),original);
    fixture.vault.test_clock([CLOCK[0],CLOCK[1]+3*resume::DAY_MS,CLOCK[2]+3*resume::DAY_MS]);
    assert!(fixture.host.dispatch(authorize(&active),None).is_err());
    let locked=fixture.host.dispatch(Request::Status,None).expect("original deadline enforced");
    assert_eq!(locked["authenticated"],false);
    assert_eq!(locked["remembered_login"]["reason_code"],"identity.resume.expired");
    assert!(fixture.host.credentials.is_none());
}

#[test]
fn revocation_marker_missing_alias_removed_or_replaced_grant_rejects_cached_session_while_locked() {
    for scenario in ["marker","alias","removed","replaced"] {
        let mut fixture=Fixture::new();let (_,credential)=fixture.ready();
        fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
        fixture.reopen();let active=fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
        fixture.host.dispatch(Request::CredentialsLoad{states:vec![credential],bound_person_id:PID.to_owned()},None).expect("existing credentials");
        let opened=fixture.vault.test_open_calls();
        fixture.vault.test_device_locked(true);
        match scenario {
            "marker"=>{fixture.vault.test_fail_revoke(true);assert!(fixture.vault.revoke().is_err());},
            "alias"=>fixture.vault.test_remove_key(),
            "removed"=>fixture.vault.revoke().expect("revoked by another vault caller"),
            _=>fixture.vault.test_grant_id(&"f".repeat(32)),
        }
        assert!(fixture.host.dispatch(authorize(&active),None).is_err());
        assert!(fixture.host.session.is_none());
        assert!(fixture.host.credentials.is_none());
        assert!(fixture.host.bound_person_id.is_none());
        assert_eq!(fixture.vault.test_open_calls(),opened);
        let status=fixture.host.dispatch(Request::Status,None).expect("revoked session status");
        assert_eq!(status["authenticated"],false);
        assert_ne!(status["remembered_login"]["reason_code"],"identity.resume.device_locked");
        if scenario=="marker" {assert_eq!(status["remembered_login"]["state"],"revocation_failed");}
    }
}

#[test]
fn explicit_forget_clears_cached_session_and_password_relogin_cannot_reuse_its_scope() {
    let mut fixture=Fixture::new();fixture.ready();
    fixture.host.dispatch(Request::RememberLogin{duration_days:7},None).expect("remember");
    fixture.reopen();let active=fixture.host.dispatch(Request::ResumeLogin,None).expect("resume");
    fixture.vault.test_device_locked(true);
    assert_eq!(fixture.host.dispatch(Request::ForgetRememberedLogin,None).expect("explicit forget while locked")["state"],"revoked");
    assert!(fixture.host.dispatch(authorize(&active),None).is_err());
    assert!(fixture.host.session.is_none());
    fixture.vault.test_device_locked(false);
    let current=fixture.host.dispatch(Request::Unlock{account_name:"resume-person".to_owned(),password:pass(PASSWORD)},None).expect("original password relogin");
    assert_eq!(current["auth_method"],"password");
    assert_ne!(current["auth_session_id"],active["auth_session_id"]);
    assert_ne!(current["generation"],active["generation"]);
    assert!(fixture.host.dispatch(authorize(&active),None).is_err());
    fixture.host.dispatch(authorize(&current),None).expect("new password scope");
    fixture.reopen();
    assert_eq!(fixture.host.dispatch(Request::ResumeLogin,None).expect_err("forgotten grant stays gone"),"identity.resume.not_found");
}
