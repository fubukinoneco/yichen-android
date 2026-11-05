//! Fixed cognition archive/namespace certificates. Never accepts a caller's key or signing domain.
use serde::{Deserialize, Deserializer, Serialize};
use sha2::{Digest, Sha256};
use yichen_identity::{ReauthReceipt, SignatureBytes, SignatureDomain, UnlockedFormalIdentity};

use crate::host::{native_device_principal_id, Result};

const ARCHIVE_DOMAIN: &str = "yichen.xingshi.archive.v1";
const NAMESPACE_DOMAIN: &str = "yichen.xingshi.namespace.v1";
const MAX_COUNTER: u64 = i64::MAX as u64;
const MAX_HISTORICAL_SCOPES: usize = 64;

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OriginBaseline {
    pub workspace_id: String,
    pub source_scope_id: String,
    pub origin_m01_baseline: u64,
}

fn optional_origin_baselines<'de, D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Option<Vec<OriginBaseline>>, D::Error> {
    Vec::<OriginBaseline>::deserialize(deserializer).map(Some)
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CurrentBinding {
    pub generation: u64,
    pub auth_session_id: String,
    pub formal_person_id: String,
    pub workspace_database_key: String,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArchiveInput {
    pub operation_id: String,
    pub proposal_hash: String,
    pub source_scope_id: String,
    pub payload_sha256: String,
    pub manifest_sha256: String,
    pub source_m01_watermark: u64,
    pub source_cognition_epoch: u64,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArchiveBinding {
    pub version: u32,
    pub formal_person_id: String,
    pub source_workspace_id: String,
    pub source_device_id: String,
    pub source_native_principal_id: String,
    pub source_scope_id: String,
    pub operation_id: String,
    pub payload_sha256: String,
    pub manifest_sha256: String,
    pub source_m01_watermark: u64,
    pub source_cognition_epoch: u64,
    pub authorized_actor_person_id: String,
    pub reauth_receipt_id: String,
    pub reauth_proposal_hash: String,
    pub reauth_credential_revision: u64,
    pub exported_at_unix_ms: u64,
    // Absent v1 fields preserve its exact root-signature bytes.
    #[serde(default, skip_serializing_if = "Option::is_none", deserialize_with = "optional_origin_baselines")]
    pub m01_origin_baselines: Option<Vec<OriginBaseline>>,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArchiveAttestation {
    pub binding: ArchiveBinding,
    pub signature_hex: String,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NamespaceInput {
    pub operation_id: String,
    pub proposal_hash: String,
    pub source: ArchiveAttestation,
    pub historical_scopes: Vec<HistoricalScope>,
    pub target_source_scope_id: String,
    pub target_m01_watermark: u64,
    pub target_cognition_epoch: u64,
    pub previous_activation_generation: u64,
    pub target_formal_sha256: String,
    pub target_notebook_sha256: String,
    pub formal_sha256: String,
    pub notebook_sha256: String,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NamespaceBinding {
    pub version: u32,
    pub formal_person_id: String,
    pub source: ArchiveAttestation,
    pub historical_scopes: Vec<HistoricalScope>,
    pub target_workspace_id: String,
    pub target_device_id: String,
    pub target_native_principal_id: String,
    pub target_source_scope_id: String,
    pub target_m01_watermark: u64,
    pub target_prior_cognition_epoch: u64,
    pub cognition_epoch: u64,
    pub previous_activation_generation: u64,
    pub activation_generation: u64,
    pub write_workspace_id: String,
    pub target_formal_sha256: String,
    pub target_notebook_sha256: String,
    pub formal_sha256: String,
    pub notebook_sha256: String,
    pub operation_id: String,
    pub authorized_actor_person_id: String,
    pub reauth_receipt_id: String,
    pub reauth_proposal_hash: String,
    pub reauth_credential_revision: u64,
    pub prepared_at_unix_ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none", deserialize_with = "optional_origin_baselines")]
    pub m01_origin_baselines: Option<Vec<OriginBaseline>>,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NamespaceCertificate {
    pub binding: NamespaceBinding,
    pub signature_hex: String,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HistoricalScope {
    pub workspace_id: String,
    pub source_scope_id: String,
    pub cognition_epoch: u64,
}

fn historical_epoch(scopes: &[HistoricalScope], source: &ArchiveBinding) -> Result<u64> {
    if scopes.is_empty() || scopes.len() > MAX_HISTORICAL_SCOPES { return Err(invalid()); }
    let mut seen = std::collections::BTreeSet::new();
    let mut maximum = 0;
    let mut source_found = false;
    for scope in scopes {
        text(&scope.workspace_id)?; source_scope(&scope.source_scope_id)?; counter(scope.cognition_epoch)?;
        if !seen.insert(&scope.workspace_id) { return Err(invalid()); }
        maximum = maximum.max(scope.cognition_epoch);
        if scope.workspace_id == source.source_workspace_id && scope.source_scope_id == source.source_scope_id
            && scope.cognition_epoch == source.source_cognition_epoch { source_found = true; }
    }
    if !source_found { return Err(invalid()); }
    Ok(maximum)
}

fn invalid() -> String { "identity.xingshi.certificate_invalid".to_owned() }
fn text(value: &str) -> Result<()> {
    if value.is_empty() || value.len() > 160 || value.chars().any(char::is_control) {
        return Err(invalid());
    }
    Ok(())
}
fn hex_value(value: &str, size: usize) -> Result<()> {
    if value.len() != size || !value.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
        return Err(invalid());
    }
    Ok(())
}
fn source_scope(value: &str) -> Result<()> {
    // MobileGovernance owns a canonical UUID; do not accept paths or a model namespace.
    if value.len() != 36 || [8, 13, 18, 23].iter().any(|i| value.as_bytes()[*i] != b'-') {
        return Err(invalid());
    }
    hex_value(&value.replace('-', ""), 32)
}
fn counter(value: u64) -> Result<()> {
    if value > MAX_COUNTER { return Err(invalid()); }
    Ok(())
}
fn origin_baselines_shape(values: &[OriginBaseline]) -> Result<()> {
    if values.is_empty() || values.len() > MAX_HISTORICAL_SCOPES + 1 { return Err(invalid()); }
    let mut seen = std::collections::BTreeSet::new();
    let mut previous = None;
    for value in values {
        text(&value.workspace_id)?; source_scope(&value.source_scope_id)?; counter(value.origin_m01_baseline)?;
        let key = (value.workspace_id.as_str(), value.source_scope_id.as_str());
        if !seen.insert(&value.workspace_id) || previous.is_some_and(|prior| prior >= key) {
            return Err(invalid());
        }
        previous = Some(key);
    }
    Ok(())
}
fn sort_baselines(values: &mut [OriginBaseline]) {
    values.sort_by(|left, right| left.workspace_id.cmp(&right.workspace_id)
        .then_with(|| left.source_scope_id.cmp(&right.source_scope_id)));
}
fn historical_baselines(scopes: &[HistoricalScope], source: &ArchiveBinding) -> Result<Vec<OriginBaseline>> {
    let mut values = match source.version {
        // A legacy payload still has to prove the original strict zero-origin SQL contract.
        1 if source.m01_origin_baselines.is_none() => scopes.iter().map(|scope| OriginBaseline {
            workspace_id: scope.workspace_id.clone(), source_scope_id: scope.source_scope_id.clone(), origin_m01_baseline: 0,
        }).collect(),
        2 => source.m01_origin_baselines.clone().ok_or_else(invalid)?,
        _ => return Err(invalid()),
    };
    sort_baselines(&mut values);
    origin_baselines_shape(&values)?;
    let expected = scopes.iter().map(|scope| (&scope.workspace_id, &scope.source_scope_id)).collect::<std::collections::BTreeSet<_>>();
    let actual = values.iter().map(|value| (&value.workspace_id, &value.source_scope_id)).collect::<std::collections::BTreeSet<_>>();
    if actual != expected { return Err(invalid()); }
    Ok(values)
}
fn namespace_baselines(binding: &NamespaceBinding) -> Result<Vec<OriginBaseline>> {
    let mut values = historical_baselines(&binding.historical_scopes, &binding.source.binding)?;
    values.push(OriginBaseline {
        workspace_id: binding.write_workspace_id.clone(), source_scope_id: binding.target_source_scope_id.clone(),
        origin_m01_baseline: binding.target_m01_watermark,
    });
    sort_baselines(&mut values);
    origin_baselines_shape(&values)?;
    Ok(values)
}
fn signature(value: &str) -> Result<SignatureBytes> {
    hex_value(value, 128)?;
    let mut bytes = [0; 64];
    for (i, slot) in bytes.iter_mut().enumerate() {
        *slot = u8::from_str_radix(&value[2*i..2*i+2], 16).map_err(|_| invalid())?;
    }
    Ok(SignatureBytes::from_bytes(bytes))
}
fn hex(bytes: &[u8]) -> String { bytes.iter().map(|b| format!("{b:02x}")).collect() }
fn bytes<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    serde_json::to_vec(value).map_err(|_| invalid())
}
pub fn certificate_sha256<T: Serialize>(value: &T) -> Result<String> {
    Ok(format!("{:x}", Sha256::digest(bytes(value)?)))
}
pub fn proposal(operation_id: &str, proposal_hash: &str) -> Result<String> {
    hex_value(operation_id, 32)?;
    hex_value(proposal_hash, 64)?;
    Ok(format!("xsb:{operation_id}"))
}
fn archive_shape(b: &ArchiveBinding) -> Result<()> {
    match (b.version, b.m01_origin_baselines.as_ref()) {
        (1, None) => (),
        (2, Some(values)) => {
            origin_baselines_shape(values)?;
            let source = values.iter().find(|value| value.workspace_id == b.source_workspace_id
                && value.source_scope_id == b.source_scope_id).ok_or_else(invalid)?;
            if b.source_m01_watermark < source.origin_m01_baseline { return Err(invalid()); }
        },
        _ => return Err(invalid()),
    }
    if b.reauth_credential_revision == 0 || b.exported_at_unix_ms == 0 {
        return Err(invalid());
    }
    for value in [&b.formal_person_id, &b.source_workspace_id, &b.source_device_id,
                  &b.authorized_actor_person_id, &b.reauth_receipt_id] { text(value)?; }
    source_scope(&b.source_scope_id)?;
    for value in [&b.payload_sha256, &b.manifest_sha256, &b.reauth_proposal_hash] { hex_value(value,64)?; }
    proposal(&b.operation_id, &b.reauth_proposal_hash)?;
    counter(b.source_m01_watermark)?;
    counter(b.source_cognition_epoch)?;
    if b.source_native_principal_id != native_device_principal_id(&b.formal_person_id, &b.source_device_id)? {
        return Err(invalid());
    }
    Ok(())
}

pub fn sign_archive(root: &UnlockedFormalIdentity, workspace: &str, device: &str,
                    input: ArchiveInput, receipt: &ReauthReceipt, now: u64,
                    namespace: Option<&NamespaceCertificate>) -> Result<ArchiveAttestation> {
    let (source_workspace, origin_baselines) = if let Some(certificate) = namespace {
        verify_namespace(root, workspace, device, certificate)?;
        if input.source_scope_id != certificate.binding.target_source_scope_id {
            return Err("identity.xingshi.data_namespace_mismatch".to_owned());
        }
        // The verified certificate supplies provenance, never export/signing authority.
        (certificate.binding.write_workspace_id.as_str(), namespace_baselines(&certificate.binding)?)
    } else {
        (workspace, vec![OriginBaseline { workspace_id: workspace.to_owned(),
            source_scope_id: input.source_scope_id.clone(), origin_m01_baseline: 0 }])
    };
    let b = ArchiveBinding {
        version: 2, formal_person_id: root.identity().person_id().as_str().to_owned(),
        source_workspace_id: source_workspace.to_owned(), source_device_id: device.to_owned(),
        source_native_principal_id: native_device_principal_id(root.identity().person_id().as_str(), device)?,
        source_scope_id: input.source_scope_id, operation_id: input.operation_id,
        payload_sha256: input.payload_sha256, manifest_sha256: input.manifest_sha256,
        source_m01_watermark: input.source_m01_watermark, source_cognition_epoch: input.source_cognition_epoch,
        authorized_actor_person_id: receipt.voter_person_id().to_owned(), reauth_receipt_id: receipt.receipt_id().to_owned(),
        reauth_proposal_hash: input.proposal_hash, reauth_credential_revision: receipt.credential_revision(),
        exported_at_unix_ms: now,
        m01_origin_baselines: Some(origin_baselines),
    };
    archive_shape(&b)?;
    let domain = SignatureDomain::new(ARCHIVE_DOMAIN).map_err(|_| invalid())?;
    Ok(ArchiveAttestation { signature_hex: hex(root.sign_root(&domain, &bytes(&b)?).as_bytes()), binding: b })
}

pub fn verify_archive(root: &UnlockedFormalIdentity, value: &ArchiveAttestation) -> Result<()> {
    archive_shape(&value.binding)?;
    if value.binding.formal_person_id != root.identity().person_id().as_str() {
        return Err("identity.xingshi.same_formal_identity_required".to_owned());
    }
    let domain = SignatureDomain::new(ARCHIVE_DOMAIN).map_err(|_| invalid())?;
    root.identity().identity_public_key().verify(&domain, &bytes(&value.binding)?, &signature(&value.signature_hex)?)
        .map_err(|_| "identity.xingshi.root_signature_invalid".to_owned())
}

fn write_workspace(target: &str, generation: u64) -> String {
    let mut hash = Sha256::new();
    hash.update(b"yichen.xingshi.write-namespace.v1\0");
    hash.update(target.as_bytes()); hash.update(b"\0"); hash.update(generation.to_be_bytes());
    format!("xcn-{:x}", hash.finalize())
}

pub fn prepare_namespace(root: &UnlockedFormalIdentity, workspace: &str, device: &str,
                         input: NamespaceInput, receipt: &ReauthReceipt, now: u64) -> Result<NamespaceCertificate> {
    verify_archive(root, &input.source)?;
    let generation = input.previous_activation_generation.checked_add(1).ok_or_else(invalid)?;
    let source_epoch = historical_epoch(&input.historical_scopes, &input.source.binding)?;
    let mut origin_baselines = historical_baselines(&input.historical_scopes, &input.source.binding)?;
    let write_workspace_id = write_workspace(workspace, generation);
    origin_baselines.push(OriginBaseline { workspace_id: write_workspace_id.clone(),
        source_scope_id: input.target_source_scope_id.clone(), origin_m01_baseline: input.target_m01_watermark });
    sort_baselines(&mut origin_baselines);
    let epoch = input.target_cognition_epoch.max(source_epoch)
        .checked_add(1).ok_or_else(invalid)?;
    let b = NamespaceBinding {
        version: 2, formal_person_id: root.identity().person_id().as_str().to_owned(), source: input.source,
        historical_scopes: input.historical_scopes,
        target_workspace_id: workspace.to_owned(), target_device_id: device.to_owned(),
        target_native_principal_id: native_device_principal_id(root.identity().person_id().as_str(), device)?,
        target_source_scope_id: input.target_source_scope_id, target_m01_watermark: input.target_m01_watermark,
        target_prior_cognition_epoch: input.target_cognition_epoch, cognition_epoch: epoch,
        previous_activation_generation: input.previous_activation_generation, activation_generation: generation,
        write_workspace_id,
        target_formal_sha256: input.target_formal_sha256, target_notebook_sha256: input.target_notebook_sha256,
        formal_sha256: input.formal_sha256, notebook_sha256: input.notebook_sha256, operation_id: input.operation_id,
        authorized_actor_person_id: receipt.voter_person_id().to_owned(), reauth_receipt_id: receipt.receipt_id().to_owned(),
        reauth_proposal_hash: input.proposal_hash, reauth_credential_revision: receipt.credential_revision(),
        prepared_at_unix_ms: now,
        m01_origin_baselines: Some(origin_baselines),
    };
    namespace_shape(&b)?;
    let domain = SignatureDomain::new(NAMESPACE_DOMAIN).map_err(|_| invalid())?;
    Ok(NamespaceCertificate {signature_hex: hex(root.sign_root(&domain, &bytes(&b)?).as_bytes()), binding:b})
}

fn namespace_shape(b: &NamespaceBinding) -> Result<()> {
    let source_epoch = historical_epoch(&b.historical_scopes, &b.source.binding)?;
    match (b.version, b.m01_origin_baselines.as_ref()) {
        (1, None) if b.source.binding.version == 1 => (),
        (2, Some(values)) => {
            origin_baselines_shape(values)?;
            if *values != namespace_baselines(b)? { return Err(invalid()); }
        },
        _ => return Err(invalid()),
    }
    if b.reauth_credential_revision == 0 || b.prepared_at_unix_ms == 0
        || b.previous_activation_generation.checked_add(1) != Some(b.activation_generation)
        || b.target_prior_cognition_epoch.max(source_epoch).checked_add(1) != Some(b.cognition_epoch)
        || b.write_workspace_id != write_workspace(&b.target_workspace_id, b.activation_generation) {
        return Err(invalid());
    }
    for value in [&b.formal_person_id, &b.target_workspace_id, &b.target_device_id,
                  &b.authorized_actor_person_id, &b.reauth_receipt_id] { text(value)?; }
    source_scope(&b.target_source_scope_id)?;
    for value in [&b.target_formal_sha256, &b.target_notebook_sha256,
                  &b.formal_sha256, &b.notebook_sha256, &b.reauth_proposal_hash] { hex_value(value,64)?; }
    proposal(&b.operation_id, &b.reauth_proposal_hash)?;
    for value in [b.target_m01_watermark,b.target_prior_cognition_epoch,b.cognition_epoch,b.activation_generation] {counter(value)?;}
    if b.historical_scopes.iter().any(|scope| scope.workspace_id == b.write_workspace_id) {
        return Err(invalid());
    }
    if b.target_native_principal_id != native_device_principal_id(&b.formal_person_id,&b.target_device_id)? {
        return Err(invalid());
    }
    Ok(())
}

pub fn verify_namespace(root: &UnlockedFormalIdentity, workspace: &str, device: &str,
                        value: &NamespaceCertificate) -> Result<()> {
    namespace_shape(&value.binding)?;
    verify_archive(root, &value.binding.source)?;
    let b = &value.binding;
    if b.formal_person_id != root.identity().person_id().as_str()
        || b.target_workspace_id != workspace || b.target_device_id != device {
        return Err("identity.xingshi.target_namespace_mismatch".to_owned());
    }
    let domain = SignatureDomain::new(NAMESPACE_DOMAIN).map_err(|_| invalid())?;
    root.identity().identity_public_key().verify(&domain,&bytes(b)?,&signature(&value.signature_hex)?)
        .map_err(|_| "identity.xingshi.root_signature_invalid".to_owned())
}

pub fn namespace_authorizes(value: &NamespaceCertificate, workspace: &str, source_scope_id: &str,
                            action: &str) -> Result<()> {
    let b = &value.binding;
    // Only fixed DATA reads, plus target-new M01 writes. No task/lifecycle/governance grant.
    let read = matches!(action,
        "formal_memory.read" | "formal_memory.query" | "formal_memory.recovery_readback"
        | "formal_memory.organizer_source" | "formal_memory.maintenance_target"
        | "xingshi.formal.read" | "xingshi.formal.read_cognition" | "xingshi.formal.audit_cognition"
        | "xingshi.formal.task_bound_cognition" | "xingshi.formal.freeze_task_inputs"
        | "xingshi.formal.reflection_evidence");
    let target_m01 = matches!(action,"formal_memory.initialize" | "formal_memory.ingest")
        && workspace == b.write_workspace_id && source_scope_id == b.target_source_scope_id;
    if !read && !target_m01 {
        return Err("identity.xingshi.data_action_denied".to_owned());
    }
    if !(b.historical_scopes.iter().any(|scope| workspace == scope.workspace_id && source_scope_id == scope.source_scope_id)
        || (workspace == b.write_workspace_id && source_scope_id == b.target_source_scope_id)) {
        return Err("identity.xingshi.data_namespace_mismatch".to_owned());
    }
    Ok(())
}
