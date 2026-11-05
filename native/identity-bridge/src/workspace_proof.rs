//! Fixed-purpose PDI client proofs. No secret or general-purpose signing API crosses the ABI.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use yichen_identity::{DeviceLicense, PersonIdentity, PublicSigningKey, RegisteredDevice, SignatureBytes, SignatureDomain};

pub const CLIENT_VERSION: &str = "yichen.pdi.client.v2";
pub const CAPABILITIES: &[&str] = &[
    "pdi.client_only.v1", "pdi.conversation.v1", "pdi.directory.v1", "pdi.presence.v1",
    "pdi.profile.v1", "pdi.receipt.v1", "pdi.standard_message.v1",
];
pub const CLIENT_VERSION_V3: &str = "yichen.pdi.client.v3";
pub const CAPABILITIES_V3: &[&str] = &[
    "pdi.client_only.v1", "pdi.conversation.v1", "pdi.directory.v1", "pdi.pixel_ai_appearance.v1",
    "pdi.presence.v1", "pdi.profile.v1", "pdi.receipt.v1", "pdi.server_origin.v1", "pdi.standard_message.v1",
];
type Result<T> = std::result::Result<T, String>;
fn error(code: &str) -> String { format!("workspace.{code}") }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ClientContract { V2, V3 }
impl ClientContract {
    pub fn from_version(version: &str) -> Result<Self> {
        match version {
            CLIENT_VERSION => Ok(Self::V2), CLIENT_VERSION_V3 => Ok(Self::V3),
            _ => Err(error("client_contract_invalid")),
        }
    }
    pub fn version(self) -> &'static str {
        match self { Self::V2 => CLIENT_VERSION, Self::V3 => CLIENT_VERSION_V3 }
    }
    pub fn capabilities(self) -> &'static [&'static str] {
        match self { Self::V2 => CAPABILITIES, Self::V3 => CAPABILITIES_V3 }
    }
    pub fn validates(self, capabilities: &[String]) -> bool {
        capabilities.iter().map(String::as_str).eq(self.capabilities().iter().copied())
    }
}

// Only the fixed-purpose signer constructs this; parsing a version label cannot create it.
pub struct IssuedClientCredential {
    contract: ClientContract,
    hello: Hello,
    claims_sha256: String,
    issued_at_unix_ms: u64,
    expires_at_unix_ms: u64,
    proved: bool,
}
fn valid_hex(value: &str, len: usize) -> bool {
    value.len() == len && value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn identifier(value: &str) -> bool {
    !value.is_empty() && value.len() <= 128 && value.bytes().all(|b| b.is_ascii_alphanumeric() || b"._:-".contains(&b))
}
fn visible(value: &str) -> bool {
    !value.trim().is_empty() && value.chars().count() <= 128 && !value.chars().any(char::is_control)
}
fn hex(bytes: &[u8]) -> String { bytes.iter().map(|b| format!("{b:02x}")).collect() }

// These structs deliberately preserve the desktop claims field order: signatures cover serde JSON.
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InvitationClaims {
    pub schema_version: u16,
    pub host_person_id: String,
    pub host_device_id: String,
    pub workspace_id: String,
    pub display_name: String,
    pub candidate_addresses: Vec<String>,
    pub tls_certificate_der_base64: String,
    pub tls_certificate_sha256: String,
    pub host_device_license_base64: String,
    pub issued_at_unix_ms: u64,
    pub expires_at_unix_ms: u64,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Invitation { pub claims: InvitationClaims, pub host_device_signature: String }

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DescriptorClaims {
    pub schema_version: u16,
    pub descriptor_id: String,
    pub person_id: String,
    pub owner_device_id: String,
    pub owner_device_public_key: String,
    pub workspace_id: String,
    pub display_name: String,
    pub tls_certificate_der_base64: String,
    pub tls_certificate_sha256: String,
    pub candidate_addresses: Vec<String>,
    pub revision: u64,
    pub updated_at_unix_ms: u64,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Descriptor { pub claims: DescriptorClaims, pub owner_device_signature: String }

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PeerInput {
    #[serde(default)] pub invitation: Option<Invitation>,
    #[serde(default)] pub invitation_code: Option<String>,
    #[serde(default)] pub workspace_descriptor: Option<Descriptor>,
    #[serde(default)] pub device_license_base64: Option<String>,
    #[serde(default)] pub expected_device_id: Option<String>,
    #[serde(default)] pub expected_workspace_id: Option<String>,
}

pub struct VerifiedPeer {
    pub license: DeviceLicense,
    pub workspace_id: String,
    pub certificate: String,
    pub fingerprint: String,
    pub display_name: String,
    pub descriptor_revision: u64,
    issued_credential: Option<IssuedClientCredential>,
}
impl VerifiedPeer {
    pub fn projection(&self, generation: u64, handle: &str) -> Value {
        let device_id = self.license.device_id().as_str();
        json!({"client_version":CLIENT_VERSION,"peer_handle":handle,"native_generation":generation,
            "person_id":self.license.person_id().as_str(),"device_id":device_id,
            "device_public_key":hex(self.license.device_public_key().as_bytes()),
            "workspace_id":self.workspace_id,"source_device_id":device_id,"source_workspace_id":self.workspace_id,
            "expected_name":format!("{device_id}.yichen.local"),"tls_certificate_der_base64":self.certificate,
            "tls_certificate_sha256":self.fingerprint,"label":self.display_name,"descriptor_revision":self.descriptor_revision})
    }

    pub fn capture_credential(&mut self, credential: IssuedClientCredential) {
        self.issued_credential = Some(credential);
    }

    pub fn complete_proof(&mut self) {
        if let Some(credential) = self.issued_credential.as_mut() { credential.proved = true; }
    }

    pub fn session_contract(&self, generation: u64, handle: &str) -> Result<Value> {
        let (contract, binding) = match self.issued_credential.as_ref() {
            Some(credential) if credential.proved => (credential.contract, Some(&credential.claims_sha256)),
            Some(_) => return Err(error("session_contract_unproven")),
            None => (ClientContract::V2, None),
        };
        Ok(json!({"native_generation":generation,"peer_handle":handle,"client_version":contract.version(),
            "capabilities":contract.capabilities(),"credential_binding":binding}))
    }
}

fn verify_signature<T: Serialize>(key: &PublicSigningKey, domain: &str, value: &T, signature: &str) -> Result<()> {
    if !valid_hex(signature, 128) { return Err(error("peer_signature_invalid")); }
    let raw = hex::decode(signature).map_err(|_| error("peer_signature_invalid"))?;
    let bytes: [u8;64] = raw.try_into().map_err(|_| error("peer_signature_invalid"))?;
    key.verify(&SignatureDomain::new(domain).map_err(|_| error("proof_unavailable"))?,
        &serde_json::to_vec(value).map_err(|_| error("peer_invalid"))?, &SignatureBytes::from_bytes(bytes))
        .map_err(|_| error("peer_signature_invalid"))
}

fn addresses(values: &[String]) -> bool {
    !values.is_empty() && values.len() <= 8 && values.iter().all(|v| {
        v.len() <= 512 && v.starts_with("https://") && !v.chars().any(char::is_control)
    }) && values.windows(2).all(|v| v[0] < v[1])
}
fn certificate(encoded: &str, fingerprint: &str) -> Result<()> {
    if !valid_hex(fingerprint, 64) { return Err(error("peer_certificate_invalid")); }
    let der = decode_base64url(encoded, 65_536)?;
    if der.len() < 16 || der[0] != 0x30 || hex(&Sha256::digest(&der)) != fingerprint {
        return Err(error("peer_certificate_invalid"));
    }
    Ok(())
}

pub fn verify_peer(mut input: PeerInput, identity: &PersonIdentity, local: &DeviceLicense, now: u64) -> Result<VerifiedPeer> {
    if let Some(code) = input.invitation_code.take() {
        if input.invitation.is_some() || code.len() > 160 * 1024 { return Err(error("peer_invalid")); }
        let yichen_contracts::WorkspaceInvitation::TrustedDevice { invitation } =
            yichen_interconnect::decode_invitation_code(&code).map_err(|_| error("peer_invalid"))?
        else { return Err(error("peer_invalid")); };
        // Keep the decoded signed values and the existing root/time/target/pin verification path.
        let c = invitation.claims;
        input.invitation = Some(Invitation { claims: InvitationClaims {
            schema_version: c.schema_version, host_person_id: c.host_person_id, host_device_id: c.host_device_id,
            workspace_id: c.workspace_id, display_name: c.display_name, candidate_addresses: c.candidate_addresses,
            tls_certificate_der_base64: c.tls_certificate_der_base64, tls_certificate_sha256: c.tls_certificate_sha256,
            host_device_license_base64: c.host_device_license_base64, issued_at_unix_ms: c.issued_at_unix_ms,
            expires_at_unix_ms: c.expires_at_unix_ms,
        }, host_device_signature: invitation.host_device_signature });
    }
    if now == 0 || (input.invitation.is_none() && input.workspace_descriptor.is_none()) {
        return Err(error("peer_invalid"));
    }
    let license_text = input.invitation.as_ref().map(|v| v.claims.host_device_license_base64.as_str())
        .or(input.device_license_base64.as_deref()).ok_or_else(|| error("peer_license_missing"))?;
    let license = DeviceLicense::from_bytes(&decode_base64url(license_text, 96*1024)?)
        .map_err(|_| error("peer_license_invalid"))?;
    license.verify(identity).map_err(|_| error("peer_root_mismatch"))?;
    local.verify(identity).map_err(|_| error("peer_root_mismatch"))?;
    if license.device_id() == local.device_id() { return Err(error("peer_same_device")); }

    let mut result = if let Some(invitation) = &input.invitation {
        let c = &invitation.claims;
        if c.schema_version != 1 || !valid_hex(&c.host_person_id,64) || !valid_hex(&c.host_device_id,32)
            || !identifier(&c.workspace_id) || !visible(&c.display_name) || !addresses(&c.candidate_addresses)
            || c.issued_at_unix_ms == 0 || c.expires_at_unix_ms <= c.issued_at_unix_ms {
            return Err(error("peer_invalid"));
        }
        if c.host_person_id != identity.person_id().as_str() || c.host_device_id != license.device_id().as_str() {
            return Err(error("peer_binding_mismatch"));
        }
        // A signed long-lived descriptor can replace the invitation's bootstrap lifetime, not its identity.
        if now < c.issued_at_unix_ms || (now >= c.expires_at_unix_ms && input.workspace_descriptor.is_none()) {
            return Err(error("invitation_expired"));
        }
        verify_signature(license.device_public_key(), "workspace.deviceinvite", c, &invitation.host_device_signature)?;
        certificate(&c.tls_certificate_der_base64, &c.tls_certificate_sha256)?;
        VerifiedPeer {license,workspace_id:c.workspace_id.clone(),certificate:c.tls_certificate_der_base64.clone(),
            fingerprint:c.tls_certificate_sha256.clone(),display_name:c.display_name.clone(),descriptor_revision:0,issued_credential:None}
    } else {
        VerifiedPeer {license,workspace_id:String::new(),certificate:String::new(),fingerprint:String::new(),
            display_name:String::new(),descriptor_revision:0,issued_credential:None}
    };
    if let Some(descriptor) = &input.workspace_descriptor {
        let c = &descriptor.claims;
        if c.schema_version != 1 || !valid_hex(&c.descriptor_id,64) || !identifier(&c.workspace_id)
            || !visible(&c.display_name) || !addresses(&c.candidate_addresses) || c.revision == 0
            || c.updated_at_unix_ms == 0 || c.updated_at_unix_ms > now.saturating_add(60_000) {
            return Err(error("peer_descriptor_invalid"));
        }
        if c.person_id != identity.person_id().as_str() || c.owner_device_id != result.license.device_id().as_str()
            || c.owner_device_public_key != hex(result.license.device_public_key().as_bytes())
            || (!result.workspace_id.is_empty() && result.workspace_id != c.workspace_id) {
            return Err(error("peer_binding_mismatch"));
        }
        #[derive(Serialize)]
        struct Stable<'a> {schema_version:u16,person_id:&'a str,owner_device_id:&'a str,owner_device_public_key:&'a str,workspace_id:&'a str}
        let material=Stable {schema_version:c.schema_version,person_id:&c.person_id,owner_device_id:&c.owner_device_id,
            owner_device_public_key:&c.owner_device_public_key,workspace_id:&c.workspace_id};
        let mut digest=Sha256::new(); digest.update(b"yichen.personal-descriptor-id.v1\0");
        digest.update(serde_json::to_vec(&material).map_err(|_| error("peer_descriptor_invalid"))?);
        if hex(&digest.finalize()) != c.descriptor_id { return Err(error("peer_descriptor_invalid")); }
        verify_signature(result.license.device_public_key(),"workspace.personaldescriptor",c,&descriptor.owner_device_signature)?;
        certificate(&c.tls_certificate_der_base64,&c.tls_certificate_sha256)?;
        // Pin rotation needs an independently approved recovery/rotation path, not an address edit.
        if !result.fingerprint.is_empty() && result.fingerprint != c.tls_certificate_sha256 {
            return Err(error("peer_certificate_rotation_required"));
        }
        result.workspace_id=c.workspace_id.clone(); result.certificate=c.tls_certificate_der_base64.clone();
        result.fingerprint=c.tls_certificate_sha256.clone(); result.display_name=c.display_name.clone();
        result.descriptor_revision=c.revision;
    }
    if input.expected_device_id.as_ref().is_some_and(|v| v != result.license.device_id().as_str())
        || input.expected_workspace_id.as_ref().is_some_and(|v| v != &result.workspace_id) {
        return Err(error("peer_binding_mismatch"));
    }
    Ok(result)
}

#[derive(Serialize)]
struct ClientCredentialClaims<'a> {
    schema_version:u16,client_version:&'a str,person_id:&'a str,device_id:&'a str,
    device_public_key:String,source_workspace_id:&'a str,target_device_id:Option<&'a str>,target_workspace_id:Option<&'a str>,
    handshake_id:Option<&'a str>,client_nonce:Option<&'a str>,issued_at_unix_ms:u64,expires_at_unix_ms:u64,
}

pub fn public_credential(identity: &PersonIdentity, device: &RegisteredDevice, workspace: &str, generation: u64, now:u64,
    target:Option<(&VerifiedPeer,&Hello)>, contract:ClientContract) -> Result<(Value,Option<IssuedClientCredential>)> {
    device.license().verify(identity).map_err(|_| error("local_license_invalid"))?;
    if now==0 {return Err(error("proof_unavailable"));}
    if target.is_none() && contract != ClientContract::V2 { return Err(error("request_invalid")); }
    if let Some((peer,hello))=target {
        let version=Version{major:0,minor:1};
        if hello.protocol_support.minimum!=version || hello.protocol_support.current!=version || !trace_valid(&hello.trace)
            || !identifier(&hello.handshake_id) || !valid_hex(&hello.client_nonce,64) || hello.intent!="trusted_device_authentication"
            || !contract.validates(&hello.requested_capabilities)
            || hello.person_id!=identity.person_id().as_str() || hello.device_id!=device.license().device_id().as_str()
            || hello.target_workspace_id!=peer.workspace_id || hello.client_time_unix_ms.abs_diff(now)>120_000 {
            return Err(error("credential_binding_mismatch"));
        }
    }
    let claims=ClientCredentialClaims {schema_version:1,client_version:contract.version(),person_id:identity.person_id().as_str(),
        device_id:device.license().device_id().as_str(),device_public_key:hex(device.license().device_public_key().as_bytes()),
        source_workspace_id:workspace,target_device_id:target.map(|(peer,_)|peer.license.device_id().as_str()),
        target_workspace_id:target.map(|(peer,_)|peer.workspace_id.as_str()),handshake_id:target.map(|(_,hello)|hello.handshake_id.as_str()),
        client_nonce:target.map(|(_,hello)|hello.client_nonce.as_str()),issued_at_unix_ms:now,expires_at_unix_ms:now.saturating_add(15*60*1000)};
    let signed_bytes=serde_json::to_vec(&claims).map_err(|_|error("proof_unavailable"))?;
    let signature=device.sign_device(&SignatureDomain::new("workspace.pdi.clientcredential.v1").map_err(|_|error("proof_unavailable"))?,&signed_bytes);
    let captured=target.map(|(_,hello)|IssuedClientCredential {contract,hello:hello.clone(),claims_sha256:hex(&Sha256::digest(&signed_bytes)),
        issued_at_unix_ms:claims.issued_at_unix_ms,expires_at_unix_ms:claims.expires_at_unix_ms,proved:false});
    Ok((json!({"client_version":contract.version(),"native_generation":generation,"person_id":identity.person_id().as_str(),
        "device_id":device.license().device_id().as_str(),"source_workspace_id":workspace,
        "native_principal_id":crate::host::native_device_principal_id(identity.person_id().as_str(),device.license().device_id().as_str())?,
        "identity_public_key":hex(identity.identity_public_key().as_bytes()),
        "device_public_key":hex(device.license().device_public_key().as_bytes()),
        "device_license_base64":encode_base64url(&device.license().to_bytes().map_err(|_| error("local_license_invalid"))?),
        "presentation_kind":"client_only","capabilities":contract.capabilities(),
        "client_credential":{"claims":claims,"device_signature":hex(signature.as_bytes())}}),captured))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Version { pub major:u16, pub minor:u16 }
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Support {pub minimum:Version,pub current:Version}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Trace {pub trace_id:String,pub span_id:String,#[serde(default,skip_serializing_if="Option::is_none")]pub parent_span_id:Option<String>}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Hello {
    pub protocol_support:Support,pub trace:Trace,pub handshake_id:String,pub target_workspace_id:String,
    pub person_id:String,pub device_id:String,pub intent:String,pub requested_capabilities:Vec<String>,
    pub client_nonce:String,pub client_time_unix_ms:u64,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Challenge {
    pub protocol_version:Version,pub trace:Trace,pub handshake_id:String,pub challenge_id:String,
    pub server_id:String,pub workspace_id:String,pub server_nonce:String,pub issued_at_unix_ms:u64,pub expires_at_unix_ms:u64,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub handshake_id:String,pub challenge_id:String,pub person_id:String,pub device_id:String,
    pub signature:String,pub signed_at_unix_ms:u64,
}

fn trace_valid(trace: &Trace) -> bool {
    valid_hex(&trace.trace_id,32) && trace.trace_id.bytes().any(|b| b != b'0')
        && valid_hex(&trace.span_id,16) && trace.span_id.bytes().any(|b| b != b'0')
        && trace.parent_span_id.as_ref().is_none_or(|v|valid_hex(v,16) && v.bytes().any(|b|b!=b'0'))
}
pub fn challenge_proof(hello: &Hello, challenge: &Challenge, peer: &VerifiedPeer, device: &RegisteredDevice, now:u64) -> Result<Proof> {
    let contract=match peer.issued_credential.as_ref() {
        Some(credential) => {
            if &credential.hello != hello {return Err(error("challenge_binding_mismatch"));}
            if now < credential.issued_at_unix_ms || now >= credential.expires_at_unix_ms {return Err(error("credential_expired"));}
            credential.contract
        }
        None => ClientContract::V2,
    };
    let version=Version {major:0,minor:1};
    if hello.protocol_support.minimum != version || hello.protocol_support.current != version || challenge.protocol_version != version {
        return Err(error("incompatible"));
    }
    if !trace_valid(&hello.trace) || challenge.trace != hello.trace || !identifier(&hello.handshake_id)
        || !identifier(&challenge.challenge_id) || !valid_hex(&hello.client_nonce,64) || !valid_hex(&challenge.server_nonce,64)
        || hello.intent != "trusted_device_authentication" || !contract.validates(&hello.requested_capabilities) {
        return Err(error("challenge_invalid"));
    }
    if hello.person_id != device.license().person_id().as_str() || hello.device_id != device.license().device_id().as_str()
        || challenge.handshake_id != hello.handshake_id || challenge.server_id != peer.license.device_id().as_str()
        || challenge.workspace_id != peer.workspace_id || hello.target_workspace_id != peer.workspace_id {
        return Err(error("challenge_binding_mismatch"));
    }
    // Match the desktop PDI client skew bound; the source still enforces its original nonce expiry.
    if now == 0 || hello.client_time_unix_ms == 0 || hello.client_time_unix_ms.abs_diff(now) > 120_000
        || challenge.issued_at_unix_ms == 0 || challenge.issued_at_unix_ms > now.saturating_add(120_000)
        || challenge.expires_at_unix_ms <= challenge.issued_at_unix_ms || now >= challenge.expires_at_unix_ms
        || challenge.expires_at_unix_ms.saturating_sub(challenge.issued_at_unix_ms) > 120_000 {
        return Err(error("challenge_expired"));
    }
    let mut proof=Proof {handshake_id:hello.handshake_id.clone(),challenge_id:challenge.challenge_id.clone(),
        person_id:hello.person_id.clone(),device_id:hello.device_id.clone(),signature:String::new(),signed_at_unix_ms:now};
    let domain=SignatureDomain::new("workspace.challenge").map_err(|_|error("proof_unavailable"))?;
    proof.signature=hex(device.sign_device(&domain,&signature_payload(hello,challenge,&proof)).as_bytes());
    Ok(proof)
}

// Exact desktop crates/yichen-interconnect/src/challenge.rs signature_payload v1.
pub(crate) fn signature_payload(hello:&Hello,challenge:&Challenge,proof:&Proof)->Vec<u8> {
    let mut out=b"yichen.workspace.challenge.payload.v1\0".to_vec();
    out.extend_from_slice(&challenge.protocol_version.major.to_be_bytes());
    out.extend_from_slice(&challenge.protocol_version.minor.to_be_bytes());
    for text in [&hello.handshake_id,&challenge.challenge_id,&challenge.server_id,&challenge.workspace_id,
        &hello.target_workspace_id,&hello.person_id,&hello.device_id] {push_text(&mut out,text);}
    out.push(3);
    out.extend_from_slice(&(hello.requested_capabilities.len() as u32).to_be_bytes());
    for text in &hello.requested_capabilities {push_text(&mut out,text);}
    push_text(&mut out,&hello.client_nonce);push_text(&mut out,&challenge.server_nonce);
    out.extend_from_slice(&challenge.issued_at_unix_ms.to_be_bytes());out.extend_from_slice(&challenge.expires_at_unix_ms.to_be_bytes());
    out.extend_from_slice(&proof.signed_at_unix_ms.to_be_bytes());out
}
fn push_text(out:&mut Vec<u8>,text:&str) {out.extend_from_slice(&(text.len() as u32).to_be_bytes());out.extend_from_slice(text.as_bytes());}

pub fn encode_base64url(bytes:&[u8])->String {
    const DIGITS:&[u8]=b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out=String::with_capacity(bytes.len()*4/3+3);
    for part in bytes.chunks(3) {
        let n=(u32::from(part[0])<<16) | (u32::from(*part.get(1).unwrap_or(&0))<<8) | u32::from(*part.get(2).unwrap_or(&0));
        out.push(DIGITS[((n>>18)&63)as usize]as char);out.push(DIGITS[((n>>12)&63)as usize]as char);
        if part.len()>1 {out.push(DIGITS[((n>>6)&63)as usize]as char);}
        if part.len()>2 {out.push(DIGITS[(n&63)as usize]as char);}
    } out
}
pub fn decode_base64url(text:&str,max:usize)->Result<Vec<u8>> {
    if text.is_empty() || text.len()>max.saturating_mul(4)/3+4 || text.len()%4==1 {return Err(error("peer_encoding_invalid"));}
    let mut out=Vec::with_capacity(text.len()*3/4);let mut buffer=0u32;let mut bits=0u8;
    for byte in text.bytes() {
        let value=match byte {b'A'..=b'Z'=>byte-b'A',b'a'..=b'z'=>byte-b'a'+26,b'0'..=b'9'=>byte-b'0'+52,b'-'=>62,b'_'=>63,_=>return Err(error("peer_encoding_invalid"))};
        buffer=(buffer<<6)|u32::from(value);bits+=6;
        if bits>=8 {bits-=8;out.push((buffer>>bits)as u8);buffer&=(1u32<<bits)-1;}
    }
    if buffer!=0 || out.len()>max || encode_base64url(&out)!=text {return Err(error("peer_encoding_invalid"));} Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn base64url_rejects_padding_and_noncanonical_tail_bits() {
        for bytes in [b"f".as_slice(),b"fo",b"foo",b"\0\xff\x80"] {
            assert_eq!(decode_base64url(&encode_base64url(bytes),10).unwrap(),bytes);
        }
        for invalid in ["Zg==","Zh","A","+w","_x"] {assert!(decode_base64url(invalid,10).is_err());}
    }
    #[test]
    fn historical_v1_client_credential_payload_golden_is_unchanged() {
        let claims=ClientCredentialClaims {schema_version:1,client_version:"yichen.pdi.client.v1",person_id:"p",device_id:"d",
            device_public_key:"k".into(),source_workspace_id:"local",target_device_id:Some("target"),target_workspace_id:Some("source"),
            handshake_id:Some("h"),client_nonce:Some("n"),issued_at_unix_ms:1000,expires_at_unix_ms:901000};
        assert_eq!(serde_json::to_string(&claims).unwrap(),concat!(
            "{\"schema_version\":1,\"client_version\":\"yichen.pdi.client.v1\",\"person_id\":\"p\",\"device_id\":\"d\",",
            "\"device_public_key\":\"k\",\"source_workspace_id\":\"local\",\"target_device_id\":\"target\",\"target_workspace_id\":\"source\",",
            "\"handshake_id\":\"h\",\"client_nonce\":\"n\",\"issued_at_unix_ms\":1000,\"expires_at_unix_ms\":901000}"));
    }
    #[test]
    fn v2_client_credential_changes_only_the_signed_client_version() {
        assert_eq!(CLIENT_VERSION,"yichen.pdi.client.v2");
        let claims=ClientCredentialClaims {schema_version:1,client_version:CLIENT_VERSION,person_id:"p",device_id:"d",
            device_public_key:"k".into(),source_workspace_id:"local",target_device_id:Some("target"),target_workspace_id:Some("source"),
            handshake_id:Some("h"),client_nonce:Some("n"),issued_at_unix_ms:1000,expires_at_unix_ms:901000};
        assert_eq!(serde_json::to_string(&claims).unwrap(),concat!(
            "{\"schema_version\":1,\"client_version\":\"yichen.pdi.client.v2\",\"person_id\":\"p\",\"device_id\":\"d\",",
            "\"device_public_key\":\"k\",\"source_workspace_id\":\"local\",\"target_device_id\":\"target\",\"target_workspace_id\":\"source\",",
            "\"handshake_id\":\"h\",\"client_nonce\":\"n\",\"issued_at_unix_ms\":1000,\"expires_at_unix_ms\":901000}"));
    }
    #[test]
    fn v3_client_credential_keeps_original_schema_nulls_domain_payload_and_field_order() {
        let claims=ClientCredentialClaims {schema_version:1,client_version:CLIENT_VERSION_V3,person_id:"p",device_id:"d",
            device_public_key:"k".into(),source_workspace_id:"local",target_device_id:Some("target"),target_workspace_id:Some("source"),
            handshake_id:Some("h"),client_nonce:Some("n"),issued_at_unix_ms:1000,expires_at_unix_ms:901000};
        assert_eq!(serde_json::to_string(&claims).unwrap(),concat!(
            "{\"schema_version\":1,\"client_version\":\"yichen.pdi.client.v3\",\"person_id\":\"p\",\"device_id\":\"d\",",
            "\"device_public_key\":\"k\",\"source_workspace_id\":\"local\",\"target_device_id\":\"target\",\"target_workspace_id\":\"source\",",
            "\"handshake_id\":\"h\",\"client_nonce\":\"n\",\"issued_at_unix_ms\":1000,\"expires_at_unix_ms\":901000}"));
        let unbound=ClientCredentialClaims {target_device_id:None,target_workspace_id:None,handshake_id:None,client_nonce:None,..claims};
        assert!(serde_json::to_string(&unbound).unwrap().contains("\"target_device_id\":null,\"target_workspace_id\":null,\"handshake_id\":null,\"client_nonce\":null"));
    }
    #[test]
    fn version_capabilities_are_one_exact_ordered_pair() {
        let former_append:Vec<String>=CAPABILITIES.iter().chain(["pdi.server_origin.v1","pdi.pixel_ai_appearance.v1"].iter())
            .map(|value|value.to_string()).collect();
        let mut expected_v3=former_append.clone();expected_v3.sort();
        assert_eq!(CAPABILITIES_V3,expected_v3.iter().map(String::as_str).collect::<Vec<_>>());
        assert!(!ClientContract::V3.validates(&former_append),"the undeployed append order is not a compatibility alias");
        for contract in [ClientContract::V2,ClientContract::V3] {
            assert_eq!(ClientContract::from_version(contract.version()).unwrap(),contract);
            assert!(contract.capabilities().windows(2).all(|pair|pair[0]<pair[1]),"Remote capabilities must be lexically sorted and unique");
            let capabilities:Vec<String>=contract.capabilities().iter().map(|v|v.to_string()).collect();
            assert!(contract.validates(&capabilities));
            let mut reversed=capabilities.clone();reversed.reverse();assert!(!contract.validates(&reversed));
            let mut duplicate=capabilities.clone();duplicate.push(capabilities[0].clone());assert!(!contract.validates(&duplicate));
            assert!(!contract.validates(&capabilities[..capabilities.len()-1]));
            let other=if contract==ClientContract::V2 {CAPABILITIES_V3} else {CAPABILITIES};
            assert!(!contract.validates(&other.iter().map(|v|v.to_string()).collect::<Vec<_>>()));
        }
        assert!(ClientContract::from_version("yichen.pdi.client.v4").is_err());
        assert_eq!(CLIENT_VERSION,"yichen.pdi.client.v2");assert_eq!(CAPABILITIES.len(),7);
    }
    #[test]
    fn challenge_payload_matches_desktop_golden_vector() {
        let version=Version{major:0,minor:1};
        let trace=Trace{trace_id:"1".repeat(32),span_id:"2".repeat(16),parent_span_id:None};
        let hello=Hello{protocol_support:Support{minimum:version,current:version},trace:trace.clone(),handshake_id:"h".into(),
            target_workspace_id:"w".into(),person_id:"p".into(),device_id:"d".into(),intent:"trusted_device_authentication".into(),
            requested_capabilities:vec!["pdi.client_only.v1".into()],client_nonce:"c".into(),client_time_unix_ms:1};
        let challenge=Challenge{protocol_version:version,trace,handshake_id:"h".into(),challenge_id:"q".into(),server_id:"s".into(),
            workspace_id:"w".into(),server_nonce:"n".into(),issued_at_unix_ms:1,expires_at_unix_ms:2};
        let proof=Proof{handshake_id:"h".into(),challenge_id:"q".into(),person_id:"p".into(),device_id:"d".into(),signature:String::new(),signed_at_unix_ms:1};
        let expected=concat!("79696368656e2e776f726b73706163652e6368616c6c656e67652e7061796c6f61642e76310000000001",
            "00000001680000000171000000017300000001770000000177000000017000000001640300000001",
            "000000127064692e636c69656e745f6f6e6c792e76310000000163000000016e000000000000000100000000000000020000000000000001");
        assert_eq!(hex(&signature_payload(&hello,&challenge,&proof)),expected);
    }
}

