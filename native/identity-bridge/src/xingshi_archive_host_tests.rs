//! Actual .yid, device/profile, password KDF and receipt contracts. No database/commit claim.
use super::*;
use serde::ser::SerializeMap;
use serde::Serializer;
use std::collections::BTreeMap;
use std::sync::Mutex;

const PASSWORD: &str = "Labelled private archive native contract password";
const ACTOR: &str = "PID_ARCHIVE_TEST_ADMIN";
const SOURCE_SCOPE: &str = "11223344-5566-7788-99aa-bbccddeeff00";
const TARGET_SCOPE: &str = "22334455-6677-8899-aabb-ccddeeff0011";

#[derive(Default)]
struct LabelledTestStore(Mutex<BTreeMap<String, Vec<u8>>>);
impl ProtectedSecretStore for LabelledTestStore {
    fn store_new(&self, key: &ProtectedSecretRef, secret: &SecretBytes) -> std::result::Result<(), ProtectedSecretStoreError> {
        let mut map = self.0.lock().expect("fixture store");
        if map.contains_key(key.as_str()) { return Err(ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::AlreadyExists)); }
        map.insert(key.as_str().to_owned(), secret.expose().to_vec()); Ok(())
    }
    fn load(&self, key: &ProtectedSecretRef) -> std::result::Result<SecretBytes, ProtectedSecretStoreError> {
        let bytes = self.0.lock().expect("fixture store").get(key.as_str()).cloned()
            .ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?;
        SecretBytes::from_bytes(bytes).map_err(|_|ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::InvalidSecret))
    }
    fn delete(&self, key: &ProtectedSecretRef) -> std::result::Result<(), ProtectedSecretStoreError> {
        self.0.lock().expect("fixture store").remove(key.as_str())
            .ok_or_else(||ProtectedSecretStoreError::new(ProtectedSecretStoreErrorKind::NotFound))?; Ok(())
    }
}
struct Fixture { root: PathBuf, host: Host }
impl Fixture {
    fn new() -> Self {
        let private = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/native-xingshi-archive");
        fs::create_dir_all(&private).expect("private cache");
        let root = private.canonicalize().expect("private root").join(random_id().expect("random"));
        let host = Host::new(Configuration{root:root.clone(),hardware_fingerprint:"2".repeat(64)},
            Arc::new(LabelledTestStore::default())).expect("native host");
        Self{root,host}
    }
    fn created(&mut self, account: &str) -> Value {
        let pending = self.host.dispatch(Request::Create{account_name:account.to_owned(),display_name:"Native archive contract".to_owned(),
            password:pass(PASSWORD),device_name:"Source test phone".to_owned(),device_type:DeviceType::Phone},None).expect("actual package");
        self.host.dispatch(Request::ConfirmBackup{formal_person_id:pending["formal_person_id"].as_str().expect("person").to_owned()},None).expect("real backup gate")
    }
    fn enroll(&mut self) {
        self.host.dispatch(Request::CredentialsLoad{states:vec![],bound_person_id:ACTOR.to_owned()},None).expect("bound credential");
        self.host.dispatch(Request::RegisterCredential{voter_person_id:ACTOR.to_owned(),password:Some(pass(PASSWORD))},
            Some(Box::new(|previous,_next|{assert!(previous.is_none());Ok(())}))).expect("real persisted KDF credential");
    }
    fn receipt(&mut self, operation: &str, hash: &str, purpose: ReauthPurpose) -> ReauthReceipt {
        let value = self.host.dispatch(Request::IssueReceipt{voter_person_id:ACTOR.to_owned(),password:pass(PASSWORD),
            proposal_id:format!("xsb:{operation}"),proposal_hash:hash.to_owned(),purpose,decision:GovernanceVoteDecision::Yes},None).expect("actual password receipt");
        serde_json::from_value(value).expect("receipt DTO")
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let private = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.cache/tmp/native-xingshi-archive");
        if private.canonicalize().is_ok_and(|base|self.root.starts_with(base)) {let _ = fs::remove_dir_all(&self.root);}
    }
}
fn pass(raw: &str) -> Passphrase {Passphrase(SecretInput::from_utf8(raw.to_owned()).expect("test password"))}
fn current(snapshot: &Value) -> CurrentBinding {
    CurrentBinding{generation:snapshot["generation"].as_u64().expect("generation"),auth_session_id:snapshot["auth_session_id"].as_str().expect("session").to_owned(),
        formal_person_id:snapshot["formal_person_id"].as_str().expect("person").to_owned(),workspace_database_key:snapshot["workspace_database_key"].as_str().expect("workspace").to_owned()}
}
fn input() -> ArchiveInput {
    ArchiveInput{operation_id:"a".repeat(32),proposal_hash:"b".repeat(64),source_scope_id:SOURCE_SCOPE.to_owned(),
        payload_sha256:"c".repeat(64),manifest_sha256:"d".repeat(64),source_m01_watermark:91,source_cognition_epoch:12}
}
fn namespace(source: ArchiveAttestation) -> NamespaceInput {
    let historical_scopes = vec![crate::xingshi_archive::HistoricalScope {
        workspace_id: source.binding.source_workspace_id.clone(), source_scope_id: SOURCE_SCOPE.to_owned(), cognition_epoch:12 }];
    NamespaceInput{operation_id:"e".repeat(32),proposal_hash:"f".repeat(64),source,historical_scopes,target_source_scope_id:TARGET_SCOPE.to_owned(),
        target_m01_watermark:37,target_cognition_epoch:19,previous_activation_generation:3,
        target_formal_sha256:"3".repeat(64),target_notebook_sha256:"4".repeat(64),
        formal_sha256:"1".repeat(64),notebook_sha256:"2".repeat(64)}
}

fn sign_fixture_binding<T: serde::Serialize>(root: &UnlockedFormalIdentity, domain: &str, binding: &T) -> String {
    sign_fixture_bytes(root,domain,&serde_json::to_vec(binding).expect("fixture binding"))
}
fn sign_fixture_bytes(root: &UnlockedFormalIdentity, domain: &str, bytes: &[u8]) -> String {
    let domain=SignatureDomain::new(domain).expect("fixed fixture domain");
    let signature=root.sign_root(&domain,bytes);
    signature.as_bytes().iter().map(|byte|format!("{byte:02x}")).collect()
}
fn original_archive_bytes(binding: &crate::xingshi_archive::ArchiveBinding) -> Vec<u8> {
    let fields=["version","formal_person_id","source_workspace_id","source_device_id","source_native_principal_id",
        "source_scope_id","operation_id","payload_sha256","manifest_sha256","source_m01_watermark","source_cognition_epoch",
        "authorized_actor_person_id","reauth_receipt_id","reauth_proposal_hash","reauth_credential_revision","exported_at_unix_ms"];
    let value=serde_json::to_value(binding).expect("fixture fields");let mut bytes=Vec::new();
    {
        let mut serializer=serde_json::Serializer::new(&mut bytes);
        let mut object=serializer.serialize_map(Some(fields.len())).expect("original archive map");
        for field in fields {object.serialize_entry(field,&value[field]).expect("original archive field");}
        object.end().expect("original archive bytes");
    }
    bytes
}
fn original_namespace_bytes(binding: &crate::xingshi_archive::NamespaceBinding) -> Vec<u8> {
    let fields=["version","formal_person_id","source","historical_scopes","target_workspace_id","target_device_id",
        "target_native_principal_id","target_source_scope_id","target_m01_watermark","target_prior_cognition_epoch",
        "cognition_epoch","previous_activation_generation","activation_generation","write_workspace_id",
        "target_formal_sha256","target_notebook_sha256","formal_sha256","notebook_sha256","operation_id",
        "authorized_actor_person_id","reauth_receipt_id","reauth_proposal_hash","reauth_credential_revision","prepared_at_unix_ms"];
    let value=serde_json::to_value(binding).expect("fixture fields");let mut bytes=Vec::new();
    {
        let mut serializer=serde_json::Serializer::new(&mut bytes);
        let mut object=serializer.serialize_map(Some(fields.len())).expect("original namespace map");
        for field in fields {
            match field {
                "source" => object.serialize_entry(field,&binding.source),
                "historical_scopes" => object.serialize_entry(field,&binding.historical_scopes),
                _ => object.serialize_entry(field,&value[field]),
            }.expect("original namespace field");
        }
        object.end().expect("original namespace bytes");
    }
    bytes
}
fn origin_baseline<'a>(values: &'a [crate::xingshi_archive::OriginBaseline], workspace: &str) -> &'a crate::xingshi_archive::OriginBaseline {
    values.iter().find(|value|value.workspace_id==workspace).expect("exact fixture source baseline")
}

#[test]
fn archive_root_signature_cross_phone_namespace_and_current_native_authority_are_separate() {
    let mut source = Fixture::new();let src = source.created("archive-source");source.enroll();
    let package = fs::read(src["package_path"].as_str().expect("package path")).expect("actual encrypted .yid");
    let receipt = source.receipt(&input().operation_id,&input().proposal_hash,ReauthPurpose::XingshiBackupExport);
    let attestation: ArchiveAttestation = serde_json::from_value(source.host.dispatch(Request::SignXingshiArchive{
        current:current(&src),receipt:receipt.clone(),input:input(),namespace_certificate:None},None).expect("real fixed root signature")).expect("attestation");
    let mut target = Fixture::new();
    let dst = target.host.dispatch(Request::Import{package_bytes:package,account_name:"archive-source".to_owned(),password:pass(PASSWORD),
        device_name:"Target test phone".to_owned(),device_type:DeviceType::Phone},None).expect("same .yid actual import");target.enroll();
    assert_eq!(src["formal_person_id"],dst["formal_person_id"]);
    for name in ["workspace_database_key","device_id","native_principal_id","auth_session_id"] {assert_ne!(src[name],dst[name]);}
    target.host.dispatch(Request::VerifyXingshiArchive{attestation:attestation.clone()},None).expect("trusted same identity root");
    assert!(target.host.dispatch(Request::PrepareXingshiNamespace{current:current(&dst),receipt:receipt.clone(),input:namespace(attestation.clone())},None).is_err());
    let imported = target.receipt(&namespace(attestation.clone()).operation_id,&namespace(attestation.clone()).proposal_hash,ReauthPurpose::XingshiBackupImport);
    for invalid_scopes in [Vec::new(), vec![namespace(attestation.clone()).historical_scopes[0].clone(); 2],
                           vec![namespace(attestation.clone()).historical_scopes[0].clone(); 65]] {
        let mut invalid = namespace(attestation.clone()); invalid.historical_scopes = invalid_scopes;
        assert!(target.host.dispatch(Request::PrepareXingshiNamespace{current:current(&dst),receipt:imported.clone(),input:invalid},None).is_err());
    }
    let mut invalid = namespace(attestation.clone()); invalid.historical_scopes[0].source_scope_id = TARGET_SCOPE.to_owned();
    assert!(target.host.dispatch(Request::PrepareXingshiNamespace{current:current(&dst),receipt:imported.clone(),input:invalid},None).is_err());
    let cert: NamespaceCertificate = serde_json::from_value(target.host.dispatch(Request::PrepareXingshiNamespace{
        current:current(&dst),receipt:imported,input:namespace(attestation.clone())},None).expect("actual target import receipt binding")).expect("certificate");
    let b = &cert.binding;
    assert_eq!(b.target_workspace_id,dst["workspace_database_key"]);
    assert_eq!(b.target_m01_watermark,37);assert_eq!(b.source.binding.source_m01_watermark,91);
    assert_eq!(b.cognition_epoch,20);assert_eq!(b.activation_generation,4);
    assert_ne!(b.write_workspace_id,b.target_workspace_id);assert_ne!(b.write_workspace_id,b.source.binding.source_workspace_id);
    assert_eq!(serde_json::to_value(&b.source).expect("preserved source"),serde_json::to_value(&attestation).expect("source"));
    target.host.dispatch(Request::VerifyXingshiNamespace{certificate:cert.clone()},None).expect("certificate target binding");
    let authorize = |workspace:String,scope:String,action:&str|Request::AuthorizeXingshiNamespace{
        current:current(&dst),certificate:cert.clone(),data_workspace_id:workspace,data_source_scope_id:scope,action:action.to_owned()};
    let actual = target.host.dispatch(authorize(b.source.binding.source_workspace_id.clone(),SOURCE_SCOPE.to_owned(),"formal_memory.organizer_source"),None).expect("original historical source data");
    assert_eq!(actual["auth_session_id"],dst["auth_session_id"]);
    target.host.dispatch(authorize(b.write_workspace_id.clone(),TARGET_SCOPE.to_owned(),"formal_memory.ingest"),None).expect("new target M01 data");
    assert!(target.host.dispatch(authorize(b.source.binding.source_workspace_id.clone(),TARGET_SCOPE.to_owned(),"formal_memory.read"),None).is_err());
    assert!(target.host.dispatch(authorize(b.target_workspace_id.clone(),TARGET_SCOPE.to_owned(),"formal_memory.read"),None).is_err());
    for action in ["governance.authorize","channel.resolve","identity.unlock","xingshi.identity.resolve","xingshi.jobs.resume","xingshi.jobs.claim","xingshi.formal.bind_execution"] {
        assert!(target.host.dispatch(authorize(b.write_workspace_id.clone(),TARGET_SCOPE.to_owned(),action),None).is_err());
    }
    assert!(target.host.dispatch(authorize(b.source.binding.source_workspace_id.clone(),SOURCE_SCOPE.to_owned(),"formal_memory.ingest"),None).is_err());
    assert!(target.host.dispatch(Request::Authorize{generation:dst["generation"].as_u64().expect("gen"),auth_session_id:dst["auth_session_id"].as_str().expect("sid").to_owned(),
        formal_person_id:dst["formal_person_id"].as_str().expect("pid").to_owned(),workspace_database_key:src["workspace_database_key"].as_str().expect("source namespace").to_owned()},None).is_err());
    let mut corrupt = attestation.clone();corrupt.binding.payload_sha256="9".repeat(64);
    assert!(target.host.dispatch(Request::VerifyXingshiArchive{attestation:corrupt},None).is_err());
    let mut corrupt = cert.clone();corrupt.binding.target_m01_watermark+=1;
    assert!(target.host.dispatch(Request::VerifyXingshiNamespace{certificate:corrupt},None).is_err());
    let mut other = Fixture::new();other.created("unrelated-identity");
    assert!(other.host.dispatch(Request::VerifyXingshiArchive{attestation:attestation.clone()},None).is_err());
    assert!(source.host.dispatch(Request::VerifyXingshiNamespace{certificate:cert.clone()},None).is_err());
    target.host.dispatch(Request::Lock,None).expect("actual revoke");
    assert!(target.host.dispatch(authorize(b.write_workspace_id.clone(),TARGET_SCOPE.to_owned(),"formal_memory.read"),None).is_err());
}

#[test]
fn signer_requires_actual_current_export_receipt_and_strict_fixed_request_schema() {
    let mut fixture = Fixture::new();let snapshot = fixture.created("archive-password-gates");fixture.enroll();let src=input();
    assert!(fixture.host.dispatch(Request::IssueReceipt{voter_person_id:ACTOR.to_owned(),password:pass("wrong"),
        proposal_id:format!("xsb:{}",src.operation_id),proposal_hash:src.proposal_hash.clone(),purpose:ReauthPurpose::XingshiBackupExport,decision:GovernanceVoteDecision::Yes},None).is_err());
    let wrong=fixture.receipt(&src.operation_id,&src.proposal_hash,ReauthPurpose::XingshiBackupImport);
    assert!(fixture.host.dispatch(Request::SignXingshiArchive{current:current(&snapshot),receipt:wrong,input:src.clone(),namespace_certificate:None},None).is_err());
    let receipt=fixture.receipt(&src.operation_id,&src.proposal_hash,ReauthPurpose::XingshiBackupExport);
    let mut stale=current(&snapshot);stale.generation+=1;
    assert!(fixture.host.dispatch(Request::SignXingshiArchive{current:stale,receipt:receipt.clone(),input:src.clone(),namespace_certificate:None},None).is_err());
    let mut mismatched=src.clone();mismatched.operation_id="0".repeat(32);
    assert!(fixture.host.dispatch(Request::SignXingshiArchive{current:current(&snapshot),receipt:receipt.clone(),input:mismatched,namespace_certificate:None},None).is_err());
    let mut malformed=src.clone();malformed.source_scope_id="file:///arbitrary/path".to_owned();
    assert!(fixture.host.dispatch(Request::SignXingshiArchive{current:current(&snapshot),receipt:receipt.clone(),input:malformed,namespace_certificate:None},None).is_err());
    let expired_request=ReauthReceiptRequest::new(ACTOR.to_owned(),format!("xsb:{}",src.operation_id),src.proposal_hash.clone(),
        ReauthPurpose::XingshiBackupExport,GovernanceVoteDecision::Yes,now_ms().expect("clock")-300_001).expect("expired request");
    let expired=fixture.host.require_bound(ACTOR).expect("bound").verify_and_issue(&pass(PASSWORD).0,&expired_request).expect("truly signed expired receipt");
    assert!(fixture.host.dispatch(Request::SignXingshiArchive{current:current(&snapshot),receipt:expired,input:src,namespace_certificate:None},None).is_err());
    let value=fixture.host.dispatch(Request::SignXingshiArchive{current:current(&snapshot),receipt:receipt.clone(),input:input(),namespace_certificate:None},None).expect("valid signer");
    let mut request=json!({"op":"verify_xingshi_archive","attestation":value});request["public_key_hex"]=json!("0".repeat(64));
    assert!(serde_json::from_value::<Request>(request).is_err());
    let mut value=value.clone();value["binding"]["unknown_field"]=json!("not accepted");
    assert!(serde_json::from_value::<ArchiveAttestation>(value).is_err());
}

#[test]
fn namespace_data_action_matrix_preserves_fixed_signing_and_installation_authority() {
    let mut fixture=Fixture::new();let snapshot=fixture.created("archive-original-data-matrix");fixture.enroll();
    let receipt=fixture.receipt(&input().operation_id,&input().proposal_hash,ReauthPurpose::XingshiBackupExport);
    let source:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:receipt.clone(),input:input(),namespace_certificate:None,
    },None).expect("original fixed signer")).expect("source attestation");
    let ns=namespace(source);
    let import=fixture.receipt(&ns.operation_id,&ns.proposal_hash,ReauthPurpose::XingshiBackupImport);
    let certificate:NamespaceCertificate=serde_json::from_value(fixture.host.dispatch(Request::PrepareXingshiNamespace {
        current:current(&snapshot),receipt:import,input:ns,
    },None).expect("original namespace proof")).expect("certificate");
    let root=&fixture.host.authenticated().expect("current native identity").root_identity;
    let installation=snapshot["workspace_database_key"].as_str().expect("installation workspace");
    let device=snapshot["device_id"].as_str().expect("device");
    xingshi_archive::verify_namespace(root,installation,device,&certificate).expect("root and target proof");
    for action in ["formal_memory.organizer_source","formal_memory.read","formal_memory.initialize","formal_memory.ingest"] {
        xingshi_archive::namespace_authorizes(&certificate,&certificate.binding.write_workspace_id,TARGET_SCOPE,action).expect("original fixed data action");
    }
    for action in ["xingshi_backup_export","xingshi_backup_import","sign_xingshi_archive","governance.authorize","identity.unlock","xingshi.jobs.claim"] {
        assert_eq!(xingshi_archive::namespace_authorizes(&certificate,&certificate.binding.write_workspace_id,TARGET_SCOPE,action).expect_err("data proof is not this authority"),"identity.xingshi.data_action_denied");
    }
    assert!(xingshi_archive::namespace_authorizes(&certificate,installation,SOURCE_SCOPE,"formal_memory.ingest").is_err());
    assert!(xingshi_archive::namespace_authorizes(&certificate,&certificate.binding.write_workspace_id,SOURCE_SCOPE,"formal_memory.organizer_source").is_err());
    assert!(xingshi_archive::verify_namespace(root,"another-installation",device,&certificate).is_err());
    assert!(xingshi_archive::verify_namespace(root,installation,"another-device",&certificate).is_err());
    let mut forged=certificate.clone();forged.signature_hex="0".repeat(128);
    assert!(xingshi_archive::verify_namespace(root,installation,device,&forged).is_err());
    let mut signature_input=input();signature_input.source_scope_id=TARGET_SCOPE.to_owned();
    let result=fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:receipt.clone(),input:signature_input.clone(),namespace_certificate:None,
    },None).expect("unchanged installation-scoped signer");
    assert_eq!(result["binding"]["source_workspace_id"],snapshot["workspace_database_key"]);
    assert_ne!(result["binding"]["source_workspace_id"],certificate.binding.write_workspace_id);
    let request=json!({"op":"sign_xingshi_archive","current":{
        "generation":snapshot["generation"],"auth_session_id":snapshot["auth_session_id"],
        "formal_person_id":snapshot["formal_person_id"],"workspace_database_key":snapshot["workspace_database_key"]},
        "receipt":receipt,"input":{"operation_id":signature_input.operation_id,"proposal_hash":signature_input.proposal_hash,
            "source_scope_id":signature_input.source_scope_id,"payload_sha256":signature_input.payload_sha256,
            "manifest_sha256":signature_input.manifest_sha256,"source_m01_watermark":signature_input.source_m01_watermark,
            "source_cognition_epoch":signature_input.source_cognition_epoch},"data_workspace_id":certificate.binding.write_workspace_id});
    assert!(serde_json::from_value::<Request>(request).is_err());
}

#[test]
fn legacy_zero_origin_bindings_preserve_original_signature_bytes_and_signed_target_baseline() {
    let mut fixture=Fixture::new();let snapshot=fixture.created("archive-v1-baseline-compatibility");fixture.enroll();
    let export=fixture.receipt(&input().operation_id,&input().proposal_hash,ReauthPurpose::XingshiBackupExport);
    let modern:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:export.clone(),input:input(),namespace_certificate:None,
    },None).expect("new zero-origin signer")).expect("archive DTO");
    let mut legacy=modern.clone();legacy.binding.version=1;legacy.binding.m01_origin_baselines=None;
    let old_archive_bytes=original_archive_bytes(&legacy.binding);
    assert_eq!(serde_json::to_vec(&legacy.binding).expect("current v1 encoding"),old_archive_bytes);
    assert!(serde_json::to_value(&legacy.binding).expect("v1 shape").get("m01_origin_baselines").is_none());
    legacy.signature_hex=sign_fixture_bytes(&fixture.host.authenticated().expect("root").root_identity,
        "yichen.xingshi.archive.v1",&old_archive_bytes);
    fixture.host.dispatch(Request::VerifyXingshiArchive {attestation:legacy.clone()},None).expect("original v1 root bytes verify");
    let ns=namespace(legacy.clone());
    let import=fixture.receipt(&ns.operation_id,&ns.proposal_hash,ReauthPurpose::XingshiBackupImport);
    let modern_cert:NamespaceCertificate=serde_json::from_value(fixture.host.dispatch(Request::PrepareXingshiNamespace {
        current:current(&snapshot),receipt:import,input:ns,
    },None).expect("legacy zero-origin payload prepares a v2 namespace")).expect("namespace DTO");
    let mut legacy_cert=modern_cert.clone();legacy_cert.binding.version=1;legacy_cert.binding.m01_origin_baselines=None;
    let old_namespace_bytes=original_namespace_bytes(&legacy_cert.binding);
    assert_eq!(serde_json::to_vec(&legacy_cert.binding).expect("current v1 namespace encoding"),old_namespace_bytes);
    assert!(serde_json::to_value(&legacy_cert.binding).expect("v1 shape").get("m01_origin_baselines").is_none());
    legacy_cert.signature_hex=sign_fixture_bytes(&fixture.host.authenticated().expect("root").root_identity,
        "yichen.xingshi.namespace.v1",&old_namespace_bytes);
    fixture.host.dispatch(Request::VerifyXingshiNamespace {certificate:legacy_cert.clone()},None).expect("original v1 namespace root bytes verify");
    let mut target_input=input();target_input.source_scope_id=TARGET_SCOPE.to_owned();
    target_input.source_m01_watermark=37;target_input.source_cognition_epoch=legacy_cert.binding.cognition_epoch;
    let upgraded:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:export,input:target_input,namespace_certificate:Some(legacy_cert.clone()),
    },None).expect("verified v1 current baseline upgrades without guessing from head")).expect("archive DTO");
    assert_eq!(upgraded.binding.version,2);
    let values=upgraded.binding.m01_origin_baselines.as_ref().expect("explicit v2 source baselines");
    assert_eq!(values.len(),2);
    assert_eq!(origin_baseline(values,&legacy.binding.source_workspace_id).origin_m01_baseline,0);
    assert_eq!(origin_baseline(values,&legacy_cert.binding.write_workspace_id).origin_m01_baseline,37);
    let mut invalid=legacy.clone();invalid.binding.m01_origin_baselines=modern.binding.m01_origin_baselines.clone();
    assert!(fixture.host.dispatch(Request::VerifyXingshiArchive {attestation:invalid},None).is_err());
    let mut invalid=legacy_cert.clone();invalid.binding.m01_origin_baselines=modern_cert.binding.m01_origin_baselines.clone();
    assert!(fixture.host.dispatch(Request::VerifyXingshiNamespace {certificate:invalid},None).is_err());
    let mut malformed=serde_json::to_value(&legacy).expect("legacy wire");malformed["binding"]["m01_origin_baselines"]=Value::Null;
    assert!(serde_json::from_value::<ArchiveAttestation>(malformed).is_err());
    let mut malformed=serde_json::to_value(&legacy_cert).expect("legacy wire");malformed["binding"]["m01_origin_baselines"]=Value::Null;
    assert!(serde_json::from_value::<NamespaceCertificate>(malformed).is_err());
}

#[test]
fn archive_origin_baselines_follow_only_verified_target_and_stay_flat_across_generations() {
    let mut fixture=Fixture::new();let snapshot=fixture.created("archive-flat-source-generations");fixture.enroll();
    let export=fixture.receipt(&input().operation_id,&input().proposal_hash,ReauthPurpose::XingshiBackupExport);
    let original:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:export.clone(),input:input(),namespace_certificate:None,
    },None).expect("installation source")).expect("archive DTO");
    assert_eq!(original.binding.version,2);
    assert_eq!(original.binding.m01_origin_baselines.as_ref().expect("source baseline").len(),1);
    assert_eq!(origin_baseline(original.binding.m01_origin_baselines.as_ref().expect("source baseline"),
        snapshot["workspace_database_key"].as_str().expect("installation")).origin_m01_baseline,0);
    let ns=namespace(original.clone());
    let import=fixture.receipt(&ns.operation_id,&ns.proposal_hash,ReauthPurpose::XingshiBackupImport);
    let first:NamespaceCertificate=serde_json::from_value(fixture.host.dispatch(Request::PrepareXingshiNamespace {
        current:current(&snapshot),receipt:import.clone(),input:ns,
    },None).expect("target starts at its actual captured N=37")).expect("namespace DTO");
    let first_values=first.binding.m01_origin_baselines.as_ref().expect("namespace baselines");
    assert_eq!(first_values.len(),2);
    assert_eq!(origin_baseline(first_values,&first.binding.write_workspace_id).origin_m01_baseline,37);
    let mut target_input=input();target_input.source_scope_id=TARGET_SCOPE.to_owned();
    target_input.source_cognition_epoch=first.binding.cognition_epoch;target_input.source_m01_watermark=37;
    let no_new_origins:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:export.clone(),input:target_input.clone(),namespace_certificate:Some(first.clone()),
    },None).expect("N may be an empty source only with its verified baseline")).expect("archive DTO");
    assert_eq!(no_new_origins.binding.source_workspace_id,first.binding.write_workspace_id);
    assert_eq!(no_new_origins.binding.m01_origin_baselines.as_ref().expect("source baselines"),first_values);
    let installation_only:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:export.clone(),input:target_input.clone(),namespace_certificate:None,
    },None).expect("omitting a certificate cannot impersonate a write namespace")).expect("archive DTO");
    assert_eq!(installation_only.binding.source_workspace_id,snapshot["workspace_database_key"]);
    assert_eq!(installation_only.binding.m01_origin_baselines.as_ref().expect("source baselines")[0].origin_m01_baseline,0);
    let mut below_baseline=target_input.clone();below_baseline.source_m01_watermark=36;
    assert!(fixture.host.dispatch(Request::SignXingshiArchive {current:current(&snapshot),receipt:export.clone(),
        input:below_baseline,namespace_certificate:Some(first.clone())},None).is_err());
    let mut wrong_source=target_input.clone();wrong_source.source_scope_id=SOURCE_SCOPE.to_owned();
    assert!(fixture.host.dispatch(Request::SignXingshiArchive {current:current(&snapshot),receipt:export.clone(),
        input:wrong_source,namespace_certificate:Some(first.clone())},None).is_err());
    assert!(fixture.host.dispatch(Request::SignXingshiArchive {current:current(&snapshot),receipt:import.clone(),
        input:target_input.clone(),namespace_certificate:Some(first.clone())},None).is_err());
    target_input.source_m01_watermark=38;
    let next_origin:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:export.clone(),input:target_input.clone(),namespace_certificate:Some(first.clone()),
    },None).expect("N+1 retains N rather than resetting sequence or guessing a new baseline")).expect("archive DTO");
    assert_eq!(next_origin.binding.m01_origin_baselines,no_new_origins.binding.m01_origin_baselines);
    let mut next=namespace(next_origin.clone());next.historical_scopes=first.binding.historical_scopes.clone();
    next.historical_scopes.push(crate::xingshi_archive::HistoricalScope {workspace_id:first.binding.write_workspace_id.clone(),
        source_scope_id:TARGET_SCOPE.to_owned(),cognition_epoch:first.binding.cognition_epoch});
    next.target_m01_watermark=50;next.target_cognition_epoch=first.binding.cognition_epoch;
    next.previous_activation_generation=first.binding.activation_generation;
    let mut missing=next.clone();missing.historical_scopes.remove(0);
    assert!(fixture.host.dispatch(Request::PrepareXingshiNamespace {current:current(&snapshot),receipt:import.clone(),input:missing},None).is_err());
    let mut unexpected=next.clone();unexpected.historical_scopes.push(crate::xingshi_archive::HistoricalScope {
        workspace_id:"UNSIGNED_HISTORY".to_owned(),source_scope_id:SOURCE_SCOPE.to_owned(),cognition_epoch:0});
    assert!(fixture.host.dispatch(Request::PrepareXingshiNamespace {current:current(&snapshot),receipt:import.clone(),input:unexpected},None).is_err());
    let second:NamespaceCertificate=serde_json::from_value(fixture.host.dispatch(Request::PrepareXingshiNamespace {
        current:current(&snapshot),receipt:import.clone(),input:next,
    },None).expect("second target inherits the exact signed flat history")).expect("namespace DTO");
    assert_eq!(second.binding.m01_origin_baselines.as_ref().expect("second baselines").len(),3);
    target_input.source_m01_watermark=50;target_input.source_cognition_epoch=second.binding.cognition_epoch;
    let second_archive:ArchiveAttestation=serde_json::from_value(fixture.host.dispatch(Request::SignXingshiArchive {
        current:current(&snapshot),receipt:export,input:target_input,namespace_certificate:Some(second.clone()),
    },None).expect("second empty target uses its real N=50")).expect("archive DTO");
    assert_eq!(origin_baseline(second_archive.binding.m01_origin_baselines.as_ref().expect("second sources"),
        &first.binding.write_workspace_id).origin_m01_baseline,37);
    let mut third_input=namespace(second_archive.clone());third_input.historical_scopes=second.binding.historical_scopes.clone();
    third_input.historical_scopes.push(crate::xingshi_archive::HistoricalScope {workspace_id:second.binding.write_workspace_id.clone(),
        source_scope_id:TARGET_SCOPE.to_owned(),cognition_epoch:second.binding.cognition_epoch});
    third_input.target_m01_watermark=0;third_input.target_cognition_epoch=second.binding.cognition_epoch;
    third_input.previous_activation_generation=second.binding.activation_generation;
    let third:NamespaceCertificate=serde_json::from_value(fixture.host.dispatch(Request::PrepareXingshiNamespace {
        current:current(&snapshot),receipt:import,input:third_input,
    },None).expect("third target still has one flat signed archive source")).expect("namespace DTO");
    assert_eq!(third.binding.m01_origin_baselines.as_ref().expect("third baselines").len(),4);
    assert_eq!(serde_json::to_string(&third).expect("flat certificate").matches("\"signature_hex\"").count(),2);
    assert_eq!(serde_json::to_string(&second_archive).expect("flat archive").matches("\"signature_hex\"").count(),1);
    fixture.host.dispatch(Request::VerifyXingshiNamespace {certificate:third.clone()},None).expect("third target root proof");
    fixture.host.dispatch(Request::Authorize {generation:snapshot["generation"].as_u64().expect("generation"),
        auth_session_id:snapshot["auth_session_id"].as_str().expect("session").to_owned(),
        formal_person_id:snapshot["formal_person_id"].as_str().expect("person").to_owned(),
        workspace_database_key:snapshot["workspace_database_key"].as_str().expect("installation").to_owned()},None).expect("DATA generations do not alter installation auth");
    let root=&fixture.host.authenticated().expect("root").root_identity;
    let mut invalid_archive=second_archive.clone();invalid_archive.binding.m01_origin_baselines.as_mut().expect("baseline")
        .retain(|value|value.workspace_id!=first.binding.write_workspace_id);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let mut invalid_cert=third.clone();let values=invalid_cert.binding.m01_origin_baselines.as_mut().expect("baseline");
    values.iter_mut().find(|value|value.workspace_id==third.binding.write_workspace_id).expect("current baseline").origin_m01_baseline=1;
    invalid_cert.signature_hex=sign_fixture_binding(root,"yichen.xingshi.namespace.v1",&invalid_cert.binding);
    assert!(xingshi_archive::verify_namespace(root,snapshot["workspace_database_key"].as_str().expect("installation"),
        snapshot["device_id"].as_str().expect("device"),&invalid_cert).is_err());
    let mut invalid_archive=second_archive.clone();invalid_archive.binding.m01_origin_baselines=None;
    invalid_archive.signature_hex=sign_fixture_binding(root,"yichen.xingshi.archive.v1",&invalid_archive.binding);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let mut invalid_archive=second_archive.clone();invalid_archive.binding.m01_origin_baselines.as_mut().expect("baseline").reverse();
    invalid_archive.signature_hex=sign_fixture_binding(root,"yichen.xingshi.archive.v1",&invalid_archive.binding);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let mut invalid_archive=second_archive.clone();let values=invalid_archive.binding.m01_origin_baselines.as_mut().expect("baseline");
    values.iter_mut().find(|value|value.workspace_id==second.binding.write_workspace_id).expect("current baseline").source_scope_id=SOURCE_SCOPE.to_owned();
    invalid_archive.signature_hex=sign_fixture_binding(root,"yichen.xingshi.archive.v1",&invalid_archive.binding);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let mut invalid_archive=second_archive.clone();let values=invalid_archive.binding.m01_origin_baselines.as_mut().expect("baseline");
    values.iter_mut().find(|value|value.workspace_id==second.binding.write_workspace_id).expect("current baseline").origin_m01_baseline=51;
    invalid_archive.signature_hex=sign_fixture_binding(root,"yichen.xingshi.archive.v1",&invalid_archive.binding);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let mut invalid_archive=second_archive.clone();let values=invalid_archive.binding.m01_origin_baselines.as_mut().expect("baseline");
    values[0].origin_m01_baseline=i64::MAX as u64+1;
    invalid_archive.signature_hex=sign_fixture_binding(root,"yichen.xingshi.archive.v1",&invalid_archive.binding);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let mut invalid_archive=second_archive.clone();let values=invalid_archive.binding.m01_origin_baselines.as_mut().expect("baseline");
    values.push(values[0].clone());values.sort_by(|left,right|left.workspace_id.cmp(&right.workspace_id).then_with(||left.source_scope_id.cmp(&right.source_scope_id)));
    invalid_archive.signature_hex=sign_fixture_binding(root,"yichen.xingshi.archive.v1",&invalid_archive.binding);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let mut invalid_archive=second_archive.clone();let values=invalid_archive.binding.m01_origin_baselines.as_mut().expect("baseline");
    for index in 0..63 {values.push(crate::xingshi_archive::OriginBaseline {
        workspace_id:format!("OVER_LIMIT_{index:02}"),source_scope_id:SOURCE_SCOPE.to_owned(),origin_m01_baseline:0});}
    values.sort_by(|left,right|left.workspace_id.cmp(&right.workspace_id).then_with(||left.source_scope_id.cmp(&right.source_scope_id)));
    assert_eq!(values.len(),66);
    invalid_archive.signature_hex=sign_fixture_binding(root,"yichen.xingshi.archive.v1",&invalid_archive.binding);
    assert!(xingshi_archive::verify_archive(root,&invalid_archive).is_err());
    let input_with_caller_baseline=json!({"operation_id":input().operation_id,"proposal_hash":input().proposal_hash,
        "source_scope_id":input().source_scope_id,"payload_sha256":input().payload_sha256,"manifest_sha256":input().manifest_sha256,
        "source_m01_watermark":input().source_m01_watermark,"source_cognition_epoch":input().source_cognition_epoch,
        "m01_origin_baselines":second_archive.binding.m01_origin_baselines});
    assert!(serde_json::from_value::<ArchiveInput>(input_with_caller_baseline).is_err());
}
