//! Native frame/authority tests with actual .yid/KDF/receipts. Not a database restore.
use super::*;
use std::collections::BTreeMap;
use std::io::Cursor;
use std::sync::Mutex;
use zip::write::SimpleFileOptions;

const PASSWORD: &str = "Labelled private native migration contract password";
const ACTOR: &str = "PID_NATIVE_MIGRATION_TEST_ADMIN";
const SOURCE_SCOPE: &str = "11223344-5566-7788-99aa-bbccddeeff00";
const TARGET_SCOPE: &str = "22334455-6677-8899-aabb-ccddeeff0011";

#[derive(Default)]
struct TestStore(Mutex<BTreeMap<String, Vec<u8>>>);
impl ProtectedSecretStore for TestStore {
    fn store_new(&self, key:&ProtectedSecretRef, secret:&SecretBytes) -> std::result::Result<(),ProtectedSecretStoreError> {
        let mut values=self.0.lock().expect("fixture store");
        if values.contains_key(key.as_str()) {return Err(ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::AlreadyExists));}
        values.insert(key.as_str().to_owned(),secret.expose().to_vec());Ok(())
    }
    fn load(&self, key:&ProtectedSecretRef) -> std::result::Result<SecretBytes,ProtectedSecretStoreError> {
        let value=self.0.lock().expect("fixture store").get(key.as_str()).cloned()
            .ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;
        SecretBytes::from_bytes(value).map_err(|_|ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::InvalidSecret))
    }
    fn delete(&self, key:&ProtectedSecretRef) -> std::result::Result<(),ProtectedSecretStoreError> {
        self.0.lock().expect("fixture store").remove(key.as_str())
            .ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;Ok(())
    }
}

struct Fixture {base:PathBuf,root:PathBuf,store:Arc<TestStore>,host:Host,snapshot:Value}
impl Fixture {
    fn new(account:&str, package:Option<Vec<u8>>) -> Self {
        let cache=PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/native-host-migration");
        fs::create_dir_all(&cache).expect("Android-only cache");
        let base=cache.canonicalize().expect("cache root").join(random_id().expect("random"));
        let root=base.join("beichen/identity");let store=Arc::new(TestStore::default());
        let mut host=Host::new(Configuration {root:root.clone(),hardware_fingerprint:"3".repeat(64)},store.clone()).expect("native host");
        let snapshot=if let Some(package_bytes)=package {
            host.dispatch(Request::Import {package_bytes,account_name:account.to_owned(),password:pass(),device_name:"Target migration phone".to_owned(),device_type:DeviceType::Phone},None).expect("same .yid original password")
        } else {
            let pending=host.dispatch(Request::Create {account_name:account.to_owned(),display_name:"Private migration contract".to_owned(),password:pass(),device_name:"Source migration phone".to_owned(),device_type:DeviceType::Phone},None).expect("actual package");
            host.dispatch(Request::ConfirmBackup {formal_person_id:pending["formal_person_id"].as_str().expect("person").to_owned()},None).expect("original backup gate")
        };
        let mut fixture=Self {base,root,store,host,snapshot};fixture.enroll();fixture
    }
    fn enroll(&mut self) {
        self.host.dispatch(Request::CredentialsLoad {states:vec![],bound_person_id:ACTOR.to_owned()},None).expect("original bound host");
        self.host.dispatch(Request::RegisterCredential {voter_person_id:ACTOR.to_owned(),password:Some(pass())},Some(Box::new(|previous,_| {assert!(previous.is_none());Ok(())}))).expect("actual password credential");
    }
    fn current(&self) -> CurrentBinding {
        CurrentBinding {generation:self.snapshot["generation"].as_u64().expect("generation"),auth_session_id:self.snapshot["auth_session_id"].as_str().expect("session").to_owned(),formal_person_id:self.snapshot["formal_person_id"].as_str().expect("person").to_owned(),workspace_database_key:self.snapshot["workspace_database_key"].as_str().expect("workspace").to_owned()}
    }
    fn stage(&self, bytes:&[u8]) -> PathBuf {
        self.host.migration_storage().expect("trusted storage");
        let path=self.base.join("beichen/backup-staging").join(format!("fixture-{}.bin",random_id().expect("random")));
        let mut file=OpenOptions::new().write(true).create_new(true).open(&path).expect("only own fixture");
        file.write_all(bytes).expect("fixture bytes");file.sync_all().expect("fixture sync");path
    }
    fn receipt(&mut self, op:&str, hash:&str, purpose:ReauthPurpose) -> ReauthReceipt {
        serde_json::from_value(self.host.dispatch(Request::IssueReceipt {voter_person_id:ACTOR.to_owned(),password:pass(),proposal_id:format!("xsb:{op}"),proposal_hash:hash.to_owned(),purpose,decision:GovernanceVoteDecision::Yes},None).expect("original password receipt")).expect("receipt DTO")
    }
    fn signed(&mut self) -> SignedFixture {
        let operation_id=random_id().expect("random");let proposal_hash="5".repeat(64);
        let receipt=self.receipt(&operation_id,&proposal_hash,ReauthPurpose::XingshiBackupExport);
        let payload=payload();
        let input=ArchiveInput {operation_id:operation_id.clone(),proposal_hash:proposal_hash.clone(),source_scope_id:SOURCE_SCOPE.to_owned(),payload_sha256:sha(&payload),manifest_sha256:"6".repeat(64),source_m01_watermark:1,source_cognition_epoch:0};
        let attestation=serde_json::from_value(self.host.dispatch(Request::SignXingshiArchive {current:self.current(),receipt:receipt.clone(),input,namespace_certificate:None},None).expect("unchanged installation signer")).expect("attestation DTO");
        let path=self.stage(&signed_bytes(&payload,&attestation));let input_sha256=sha(&fs::read(&path).expect("signed fixture"));
        SignedFixture {operation_id,proposal_hash,receipt,attestation,path,input_sha256}
    }
    fn seal(&mut self, signed:&SignedFixture) -> Result<Value> {
        self.host.dispatch(Request::SealXingshiMigrationContainer {current:self.current(),receipt:signed.receipt.clone(),operation_id:signed.operation_id.clone(),proposal_hash:signed.proposal_hash.clone(),input_path:signed.path.clone(),input_sha256:signed.input_sha256.clone()},None)
    }
    fn import_request(&mut self, path:&Path, input_sha256:&str) -> Request {
        let operation_id=random_id().expect("random");let current=self.current();
        let proposal=json!({"version":1,"operation_id":operation_id,"purpose":"xingshi_backup_import","formal_person_id":current.formal_person_id,"workspace_id":current.workspace_database_key,"source_scope_id":SOURCE_SCOPE,"auth_session_id":current.auth_session_id,"auth_generation":current.generation,"device_id":self.snapshot["device_id"],"actor_person_id":ACTOR,"governance_revision":7,"archive_format":"yichen.xingshi.full","archive_version":1,"complete_inventory_required":true,"candidate_sha256":input_sha256,"reason":"Labelled native contract only; no database replacement"});
        let encoded=match crate::canonical_upstream::canonical_value_bytes(&proposal) {
            Ok(bytes)=>bytes,Err(_)=>panic!("original canonical intent encoding failed"),
        };
        let proposal_hash=crate::canonical_upstream::sha256_bytes(&encoded);
        let receipt=self.receipt(&operation_id,&proposal_hash,ReauthPurpose::XingshiBackupImport);
        Request::OpenXingshiMigrationContainer {current,receipt,operation_id,proposal_hash,input_path:path.to_owned(),input_sha256:input_sha256.to_owned(),authorization_proposal:proposal}
    }
    fn release(&mut self, operation_id:&str) -> Result<Value> {
        self.host.dispatch(Request::ReleaseXingshiMigrationContainer {current:self.current(),operation_id:operation_id.to_owned()},None)
    }
    fn package(&self, materials:&[(MaterialDescriptor,PathBuf)], guide:&[u8]) -> PathBuf {
        let storage=self.host.migration_storage().expect("private storage");
        let mut inputs=materials.iter().map(|(descriptor,path)|PreparedMaterial {descriptor:descriptor.clone(),reader:storage.open_staged_input(path,SIGNED_ARCHIVE_BYTES).expect("real staged file")}).collect::<Vec<_>>();
        let root=&self.host.authenticated().expect("test unlocked .yid").root_identity;
        // Protocol-negative packages are made with real crypto, not injected into Host's slot.
        let guard=migration_container::seal_native_export(root,&storage,&mut inputs,guide,migration_budget(),&mut ||Ok(())).expect("actual standard package");
        let path=self.stage(&fs::read(guard.encrypted.path().expect("guard path")).expect("native package bytes"));guard.cleanup().expect("own protocol fixture output");path
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        self.host.migration_slot=None;
        let cache=PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/native-host-migration");
        if cache.canonicalize().is_ok_and(|root|self.base.starts_with(root)) {let _=fs::remove_dir_all(&self.base);}
    }
}
#[derive(Clone)]
struct SignedFixture {operation_id:String,proposal_hash:String,receipt:ReauthReceipt,attestation:ArchiveAttestation,path:PathBuf,input_sha256:String}
impl SignedFixture {
    fn descriptor(&self) -> MaterialDescriptor {
        MaterialDescriptor {material_id:self.input_sha256.clone(),logical_name:MIGRATION_MATERIAL_NAME.to_owned(),media_type:"application/zip".to_owned(),owner:MIGRATION_MATERIAL_OWNER.to_owned(),revision:xingshi_archive::certificate_sha256(&self.attestation).expect("signed revision"),captured_at_unix_ms:self.attestation.binding.exported_at_unix_ms,bytes:fs::metadata(&self.path).expect("material bytes").len(),sha256:self.input_sha256.clone()}
    }
}
fn pass() -> Passphrase {Passphrase(SecretInput::from_utf8(PASSWORD.to_owned()).expect("labelled password"))}
fn sha(bytes:&[u8]) -> String {format!("{:x}",Sha256::digest(bytes))}
fn payload() -> Vec<u8> {
    let mut zip=zip::ZipWriter::new(Cursor::new(Vec::new()));
    zip.start_file("native-fixture.txt",SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored)).expect("payload entry");
    zip.write_all(b"Synthetic native frame proof, deliberately not the full Android database schema.").expect("payload");
    zip.finish().expect("payload ZIP").into_inner()
}
fn signed_bytes(payload:&[u8], attestation:&ArchiveAttestation) -> Vec<u8> {
    let mut zip=zip::ZipWriter::new(Cursor::new(Vec::new()));let options=SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
    zip.start_file("payload.zip",options).expect("signed payload");zip.write_all(payload).expect("payload bytes");
    zip.start_file("attestation.json",options).expect("metadata");zip.write_all(&serde_json::to_vec(&json!({"format":"yichen.xingshi.sealed","version":2,"attestation":attestation})).expect("signed metadata")).expect("metadata bytes");
    zip.finish().expect("signed ZIP").into_inner()
}
fn path(value:&Value) -> PathBuf {PathBuf::from(value["path"].as_str().expect("native path"))}
fn import_op(request:&Request) -> String {if let Request::OpenXingshiMigrationContainer {operation_id,..}=request {operation_id.clone()} else {panic!("import request")}}

#[test]
fn same_yid_new_device_opens_original_signed_material_and_releases_only_outputs() {
    let mut source=Fixture::new("migration-portable",None);let signed=source.signed();let sealed=source.seal(&signed).expect("actual native export");
    assert_eq!(sealed.as_object().expect("seal DTO").len(),6);assert!(path(&sealed).is_file());
    assert_eq!(sealed["sha256"],sha(&fs::read(path(&sealed)).expect("encrypted bytes")));
    let package=fs::read(source.snapshot["package_path"].as_str().expect(".yid")).expect("original portable .yid");
    let mut target=Fixture::new("migration-portable",Some(package));
    assert_eq!(target.snapshot["formal_person_id"],source.snapshot["formal_person_id"]);
    assert_ne!(target.snapshot["workspace_database_key"],source.snapshot["workspace_database_key"]);assert_ne!(target.snapshot["device_id"],source.snapshot["device_id"]);
    let candidate=target.stage(&fs::read(path(&sealed)).expect("real exported container"));let candidate_sha=sha(&fs::read(&candidate).expect("candidate"));
    let request=target.import_request(&candidate,&candidate_sha);let op=import_op(&request);let opened=target.host.dispatch(request,None).expect("same identity native decrypt");
    assert_eq!(opened.as_object().expect("open DTO").len(),6);assert_eq!(opened["material"].as_object().expect("descriptor").len(),8);
    assert_eq!(opened["package_id"],sealed["package_id"]);assert_eq!(opened["container_sha256"],candidate_sha);
    assert_eq!(opened["material"]["revision"],xingshi_archive::certificate_sha256(&signed.attestation).expect("original attestation hash"));
    assert_eq!(opened["material"]["captured_at_unix_ms"],signed.attestation.binding.exported_at_unix_ms);
    assert_eq!(fs::read(path(&opened)).expect("retained material"),fs::read(&signed.path).expect("original signed archive"));
    target.release(&op).expect("same operation finally");assert!(!path(&opened).exists());assert!(candidate.is_file());target.release(&op).expect("safe already released");
    let namespace_op=random_id().expect("random");let namespace_hash="a".repeat(64);
    let import_receipt=target.receipt(&namespace_op,&namespace_hash,ReauthPurpose::XingshiBackupImport);
    let namespace_input=NamespaceInput {operation_id:namespace_op,proposal_hash:namespace_hash,source:signed.attestation.clone(),
        historical_scopes:vec![crate::xingshi_archive::HistoricalScope {workspace_id:signed.attestation.binding.source_workspace_id.clone(),source_scope_id:SOURCE_SCOPE.to_owned(),cognition_epoch:0}],
        target_source_scope_id:TARGET_SCOPE.to_owned(),target_m01_watermark:0,target_cognition_epoch:0,previous_activation_generation:0,
        target_formal_sha256:"1".repeat(64),target_notebook_sha256:"2".repeat(64),formal_sha256:"3".repeat(64),notebook_sha256:"4".repeat(64)};
    let certificate:NamespaceCertificate=serde_json::from_value(target.host.dispatch(Request::PrepareXingshiNamespace {current:target.current(),receipt:import_receipt.clone(),input:namespace_input},None).expect("original actual namespace certificate")).expect("namespace DTO");
    let export_op=random_id().expect("random");let export_hash="b".repeat(64);let export_receipt=target.receipt(&export_op,&export_hash,ReauthPurpose::XingshiBackupExport);
    let export_input=ArchiveInput {operation_id:export_op.clone(),proposal_hash:export_hash.clone(),source_scope_id:TARGET_SCOPE.to_owned(),payload_sha256:sha(&payload()),manifest_sha256:"6".repeat(64),source_m01_watermark:1,source_cognition_epoch:1};
    assert!(target.host.dispatch(Request::SignXingshiArchive {current:target.current(),receipt:import_receipt,input:export_input.clone(),namespace_certificate:Some(certificate.clone())},None).is_err());
    let mut forged_scope=export_input.clone();forged_scope.source_scope_id=SOURCE_SCOPE.to_owned();
    assert_eq!(target.host.dispatch(Request::SignXingshiArchive {current:target.current(),receipt:export_receipt.clone(),input:forged_scope,namespace_certificate:Some(certificate.clone())},None).expect_err("certificate cannot replace current data scope with a requested historical scope"),"identity.xingshi.data_namespace_mismatch");
    let mut foreign_device=certificate.clone();foreign_device.binding.target_device_id="foreign-device".to_owned();
    assert!(target.host.dispatch(Request::SignXingshiArchive {current:target.current(),receipt:export_receipt.clone(),input:export_input.clone(),namespace_certificate:Some(foreign_device)},None).is_err());
    let mut forged=certificate.clone();forged.binding.write_workspace_id="bare-model-supplied-workspace".to_owned();
    assert!(target.host.dispatch(Request::SignXingshiArchive {current:target.current(),receipt:export_receipt.clone(),input:export_input.clone(),namespace_certificate:Some(forged)},None).is_err());
    let attestation:ArchiveAttestation=serde_json::from_value(target.host.dispatch(Request::SignXingshiArchive {current:target.current(),receipt:export_receipt.clone(),input:export_input,namespace_certificate:Some(certificate.clone())},None).expect("current export password plus verified namespace")).expect("re-export attestation");
    assert_eq!(attestation.binding.source_workspace_id,certificate.binding.write_workspace_id);assert_ne!(attestation.binding.source_workspace_id,target.current().workspace_database_key);
    let reexport_path=target.stage(&signed_bytes(&payload(),&attestation));let reexport_sha=sha(&fs::read(&reexport_path).expect("signed actual new data source"));
    let reexport=SignedFixture {operation_id:export_op,proposal_hash:export_hash,receipt:export_receipt,attestation,path:reexport_path,input_sha256:reexport_sha};
    let resealed=target.seal(&reexport).expect("verified same-op signed namespace source enters standard native encryption");assert!(path(&resealed).is_file());target.release(&reexport.operation_id).expect("re-export release");
    source.release(&signed.operation_id).expect("export finally");assert!(!path(&sealed).exists());assert!(signed.path.is_file());
}

#[test]
fn original_authority_and_complete_candidate_hash_reject_substitution_before_publication() {
    let mut fixture=Fixture::new("migration-authority",None);let signed=fixture.signed();
    let wrong=fixture.receipt(&signed.operation_id,&signed.proposal_hash,ReauthPurpose::XingshiBackupImport);
    let mut attempt=signed.clone();attempt.receipt=wrong;assert!(fixture.seal(&attempt).is_err());
    let mut stale=fixture.current();stale.generation+=1;
    assert_eq!(fixture.host.dispatch(Request::SealXingshiMigrationContainer {current:stale,receipt:signed.receipt.clone(),operation_id:signed.operation_id.clone(),proposal_hash:signed.proposal_hash.clone(),input_path:signed.path.clone(),input_sha256:signed.input_sha256.clone()},None).expect_err("stale auth"),"identity.authenticated_scope_mismatch");
    let outside=fixture.base.join("outside.bin");fs::copy(&signed.path,&outside).expect("own outside candidate");
    let mut attempt=signed.clone();attempt.path=outside;assert_eq!(fixture.seal(&attempt).expect_err("outside trusted staging"),"xingshi.migration.private_staging_invalid");
    let mut replacement=signed.clone();replacement.receipt=fixture.receipt(&signed.operation_id,&signed.proposal_hash,ReauthPurpose::XingshiBackupExport);
    assert_eq!(fixture.seal(&replacement).expect_err("a valid different receipt did not sign this inner file"),"identity.xingshi.export_attestation_binding_invalid");
    let mut old_operation=signed.clone();old_operation.operation_id=random_id().expect("another operation");assert!(fixture.seal(&old_operation).is_err());
    let foreign=xingshi_archive::sign_archive(&fixture.host.authenticated().expect("actual root").root_identity,
        fixture.current().workspace_database_key.as_str(),"OTHER_NATIVE_DEVICE",
        ArchiveInput {operation_id:signed.operation_id.clone(),proposal_hash:signed.proposal_hash.clone(),source_scope_id:SOURCE_SCOPE.to_owned(),payload_sha256:sha(&payload()),manifest_sha256:"6".repeat(64),source_m01_watermark:1,source_cognition_epoch:0},
        &signed.receipt,now_ms().expect("original clock"),None).expect("real root signature with deliberately foreign device binding");
    let mut other_device=signed.clone();other_device.path=fixture.stage(&signed_bytes(&payload(),&foreign));other_device.input_sha256=sha(&fs::read(&other_device.path).expect("foreign signed source"));
    assert_eq!(fixture.seal(&other_device).expect_err("a valid root signature cannot replace the current device"),"identity.xingshi.export_attestation_binding_invalid");
    let sealed=fixture.seal(&signed).expect("original authority");let candidate=fixture.stage(&fs::read(path(&sealed)).expect("copy retained output"));let candidate_sha=sha(&fs::read(&candidate).expect("candidate"));fixture.release(&signed.operation_id).expect("export release");
    let other=fixture.package(&[(signed.descriptor(),signed.path.clone())],b"Different valid standard package");
    let mut request=fixture.import_request(&candidate,&candidate_sha);
    if let Request::OpenXingshiMigrationContainer {input_path,..}=&mut request {*input_path=other.clone();}
    assert_eq!(fixture.host.dispatch(request,None).expect_err("authorized A cannot admit valid B"),"xingshi.migration.artifact_changed");assert!(fixture.host.migration_slot.is_none());
    let mut request=fixture.import_request(&candidate,&candidate_sha);
    if let Request::OpenXingshiMigrationContainer {authorization_proposal,..}=&mut request {authorization_proposal["candidate_sha256"]=json!(sha(&fs::read(&other).expect("B")));}
    assert_eq!(fixture.host.dispatch(request,None).expect_err("complete original intent preimage"),"identity.xingshi.import_proposal_invalid");assert!(fixture.host.migration_slot.is_none());assert!(candidate.is_file());assert!(other.is_file());
}

#[test]
fn signed_payload_and_exact_android_material_are_required_after_standard_crypto() {
    let mut fixture=Fixture::new("migration-inner-binding",None);let signed=fixture.signed();
    let mut altered=payload();altered.push(0);let mut attempt=signed.clone();attempt.path=fixture.stage(&signed_bytes(&altered,&signed.attestation));attempt.input_sha256=sha(&fs::read(&attempt.path).expect("altered"));
    assert_eq!(fixture.seal(&attempt).expect_err("original root signature covers full payload"),"identity.xingshi.payload_signature_binding_invalid");assert!(fixture.host.migration_slot.is_none());
    let mut descriptors=Vec::new();let original=signed.descriptor();
    let mut unknown=original.clone();unknown.owner="unknown.platform.sqlite".to_owned();descriptors.push(vec![unknown]);
    let mut extra=original.clone();extra.material_id="8".repeat(64);extra.logical_name="Other platform material".to_owned();extra.owner="other.platform".to_owned();descriptors.push(vec![original.clone(),extra]);
    let mut revision=original.clone();revision.revision="9".repeat(64);descriptors.push(vec![revision]);
    for (index,descriptors) in descriptors.into_iter().enumerate() {
        let materials=descriptors.into_iter().map(|descriptor|(descriptor,signed.path.clone())).collect::<Vec<_>>();let candidate=fixture.package(&materials,b"Native negative contract");let digest=sha(&fs::read(&candidate).expect("native package"));let request=fixture.import_request(&candidate,&digest);
        let error=fixture.host.dispatch(request,None).expect_err("no arbitrary first material or invented revision");
        assert_eq!(error,if index==2 {"identity.xingshi.migration_material_binding_invalid"} else {"identity.xingshi.migration_material_incompatible"});assert!(fixture.host.migration_slot.is_none());assert!(candidate.is_file());
    }
    let mut wrong_root=Fixture::new("migration-unrelated-root",None);let candidate=wrong_root.stage(&fs::read(fixture.package(&[(original,signed.path.clone())],b"Original root package")).expect("package"));let digest=sha(&fs::read(&candidate).expect("candidate"));let request=wrong_root.import_request(&candidate,&digest);
    assert!(wrong_root.host.dispatch(request,None).is_err());assert!(wrong_root.host.migration_slot.is_none());
}

#[test]
fn one_slot_scope_and_operation_release_lock_and_drop_preserve_caller_files() {
    let mut fixture=Fixture::new("migration-owned-slot",None);let signed=fixture.signed();let unrelated=fixture.stage(b"Caller-owned staging sentinel");let sealed=fixture.seal(&signed).expect("native export");
    assert_eq!(fixture.seal(&signed).expect_err("single private slot"),"identity.xingshi.migration_busy");assert!(path(&sealed).is_file());
    assert_eq!(fixture.release(&"0".repeat(32)).expect_err("not this operation"),"identity.xingshi.migration_operation_mismatch");
    let mut stale=fixture.current();stale.auth_session_id="another-session".to_owned();
    assert_eq!(fixture.host.dispatch(Request::ReleaseXingshiMigrationContainer {current:stale,operation_id:signed.operation_id.clone()},None).expect_err("scope cannot clean another slot"),"identity.authenticated_scope_mismatch");assert!(path(&sealed).is_file());
    fixture.host.dispatch(Request::Lock,None).expect("original lock");assert!(!path(&sealed).exists());assert!(signed.path.is_file());assert!(unrelated.is_file());
    fixture.snapshot=fixture.host.dispatch(Request::Unlock {account_name:"migration-owned-slot".to_owned(),password:pass()},None).expect("original password unlock");fixture.enroll();
    let signed=fixture.signed();let sealed=fixture.seal(&signed).expect("new session output");
    let replacement=Host::new(Configuration {root:fixture.root.clone(),hardware_fingerprint:"3".repeat(64)},fixture.store.clone()).expect("locked replacement for actual Host drop");
    drop(std::mem::replace(&mut fixture.host,replacement));assert!(!path(&sealed).exists());assert!(signed.path.is_file());assert!(unrelated.is_file());
}

#[test]
fn original_canonical_intent_and_strict_whole_file_request_schema_are_preserved() {
    let mut fixture=Fixture::new("migration-canonical-contract",None);let signed=fixture.signed();let sealed=fixture.seal(&signed).expect("native package");let candidate=fixture.stage(&fs::read(path(&sealed)).expect("export"));let digest=sha(&fs::read(&candidate).expect("candidate"));fixture.release(&signed.operation_id).expect("release");
    let request=fixture.import_request(&candidate,&digest);
    let Request::OpenXingshiMigrationContainer {current,receipt,operation_id,proposal_hash,input_path,input_sha256,authorization_proposal}=request else {panic!("original import")};
    fixture.host.verify_import_proposal(&current,&receipt,&operation_id,&proposal_hash,&input_sha256,&authorization_proposal).expect("complete original preimage includes governance/source/reason");
    for field in ["formal_person_id","workspace_id","source_scope_id","auth_session_id","auth_generation","device_id","actor_person_id","candidate_sha256","governance_revision","reason","purpose","complete_inventory_required"] {
        let mut changed=authorization_proposal.clone();changed[field]=json!("substituted");
        assert!(fixture.host.verify_import_proposal(&current,&receipt,&operation_id,&proposal_hash,&input_sha256,&changed).is_err(),"canonical binding of {field}");
    }
    let value=json!({"op":"open_xingshi_migration_container","current":{"generation":current.generation,"auth_session_id":current.auth_session_id,"formal_person_id":current.formal_person_id,"workspace_database_key":current.workspace_database_key},"receipt":receipt,"operation_id":operation_id,"proposal_hash":proposal_hash,"input_path":input_path,"input_sha256":input_sha256,"authorization_proposal":authorization_proposal});
    serde_json::from_value::<Request>(value.clone()).expect("exact frozen Request");
    for field in ["root","key","public_key_hex","chunks","source_revision","captured_at_unix_ms","namespace_certificate"] {
        let mut invented=value.clone();invented[field]=json!("not accepted");assert!(serde_json::from_value::<Request>(invented).is_err(),"no caller {field}");
    }
    let mut missing=value;missing.as_object_mut().expect("object").remove("authorization_proposal");assert!(serde_json::from_value::<Request>(missing).is_err());
}
