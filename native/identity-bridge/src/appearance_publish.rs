//! Pure Personal appearance publication control, not source or session authority.
//!
//! Request canonicalization/idempotency and reply checks follow Desktop
//! `appearance_personal_binary_client.rs`. The original source owner must prove
//! the selected manifest/current native capture before and after every exchange,
//! upload the exact missing assets through its original transfer owner, and only
//! then commit. Nothing here signs, sends, reads files, or owns a transfer queue.

use std::collections::BTreeSet;
use std::ops::Range;
use std::sync::Arc;

use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use yichen_contracts::{
    IdempotencyContext, PdiSoftwareSourceRefV1, PersonalAppearanceTransferAsset,
    REMOTE_PROTOCOL_CURRENT_VERSION, RemoteAuthenticatedSession,
    RemoteAuthenticatedSessionKind, RemoteRequestEffect, RemoteRequestEnvelope,
    RemoteRequestScope, TraceContext,
};
use yichen_interconnect::client::random_hex;

use crate::appearance_metadata::{AppearanceMetadata, MANIFEST_MAX_BYTES, decode_remote_manifest};

const PART_BYTES: usize = 16 * 1024;
const MAX_ASSETS: usize = 512;
const INVALID_REQUEST: &str = "workspace.invalid_request";
const INVALID_REPLY: &str = "remote.response_binding_invalid";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Operation {
    OwnProbe,
    Part,
    Commit,
}

impl Operation {
    fn name(self) -> &'static str {
        match self {
            Self::OwnProbe => "pdi.appearance.own_probe",
            Self::Part => "pdi.appearance.publish.part",
            Self::Commit => "pdi.appearance.publish.commit",
        }
    }

    fn effect(self) -> RemoteRequestEffect {
        match self {
            Self::OwnProbe => RemoteRequestEffect::ReadOnly,
            Self::Part | Self::Commit => RemoteRequestEffect::Mutation,
        }
    }
}

struct PublishContent {
    source: PdiSoftwareSourceRefV1,
    version: String,
    assets: Vec<PersonalAppearanceTransferAsset>,
    encoded: String,
    parts: Vec<Range<usize>>,
    binding: String,
}

/// Immutable content/correlation data. Construction does not authorize publication.
#[derive(Clone)]
pub(crate) struct AppearancePublishPlan {
    content: Arc<PublishContent>,
}

impl AppearancePublishPlan {
    pub(crate) fn new(
        local_source: &PdiSoftwareSourceRefV1, manifest: &AppearanceMetadata,
    ) -> Result<Self, &'static str> {
        local_source.validate().map_err(|_| "remote.request_context_changed")?;
        if &manifest.source_ref != local_source { return Err("remote.request_context_changed"); }
        let full = serde_json::to_vec(manifest).map_err(|_| "pixel_room.appearance_invalid")?;
        if full.len() > MANIFEST_MAX_BYTES {
            return Err("pixel_room.appearance_invalid");
        }
        let encoded = serde_json::to_string(&json!({
            "character": manifest.character, "assets": manifest.assets,
        })).map_err(|_| "pixel_room.appearance_invalid")?;
        decode_remote_manifest(&manifest.source_ref, &manifest.content_version, encoded.as_bytes())
            .map_err(|_| "pixel_room.appearance_invalid")?;
        let parts = content_parts(&encoded)?;
        Ok(Self { content: Arc::new(PublishContent {
            source: manifest.source_ref.clone(), version: manifest.content_version.clone(),
            assets: manifest.assets.clone(), encoded, parts, binding: digest(&full),
        }) })
    }

    pub(crate) fn source_ref(&self) -> &PdiSoftwareSourceRefV1 { &self.content.source }
    pub(crate) fn content_version(&self) -> &str { &self.content.version }
    pub(crate) fn assets(&self) -> &[PersonalAppearanceTransferAsset] { &self.content.assets }
    pub(crate) fn part_count(&self) -> usize { self.content.parts.len() }

    pub(crate) fn prepare_probe(
        &self, session: &RemoteAuthenticatedSession, now: u64,
    ) -> Result<PreparedAppearancePublishControl, &'static str> {
        self.prepare(session, Operation::OwnProbe, json!({"content_version": self.content.version}), now)
    }

    pub(crate) fn prepare_part(
        &self, session: &RemoteAuthenticatedSession, part_index: usize, now: u64,
    ) -> Result<PreparedAppearancePublishControl, &'static str> {
        let range = self.content.parts.get(part_index).ok_or(INVALID_REQUEST)?;
        self.prepare(session, Operation::Part, json!({
            "content_version": self.content.version, "part_index": part_index,
            "part_count": self.content.parts.len(), "total_byte_length": self.content.encoded.len(),
            "fragment": &self.content.encoded[range.clone()],
        }), now)
    }

    /// A probe supplies only the original expected-version CAS value. This is
    /// not proof that parts/assets were uploaded; that remains the source owner.
    pub(crate) fn prepare_commit(
        &self, session: &RemoteAuthenticatedSession, probe: &AppearancePublishProbe, now: u64,
    ) -> Result<PreparedAppearancePublishControl, &'static str> {
        if probe.plan_binding != self.content.binding || &probe.session != session {
            return Err("remote.request_context_changed");
        }
        if probe.matches() { return Err(INVALID_REQUEST); }
        self.prepare(session, Operation::Commit, json!({
            "content_version": self.content.version, "expected_version": probe.expected_version,
        }), now)
    }

    fn prepare(
        &self, session: &RemoteAuthenticatedSession, operation: Operation, payload: Value, now: u64,
    ) -> Result<PreparedAppearancePublishControl, &'static str> {
        session.validate().map_err(|_| "remote.request_context_changed")?;
        if session.kind != RemoteAuthenticatedSessionKind::TrustedDevice
            || session.person_id != self.content.source.person_id
            || session.device_id != self.content.source.device_id
            || !session.granted_capabilities.iter().any(|capability| capability == "pdi.pixel_ai_appearance.v1")
        {
            return Err("remote.request_context_changed");
        }
        if now == 0 || now >= session.idle_expires_at_unix_ms || now >= session.expires_at_unix_ms {
            return Err("remote.session_expired");
        }
        let stable = canonical(&payload);
        let bytes = serde_json::to_vec(&stable).map_err(|_| INVALID_REQUEST)?;
        let fingerprint = digest(&bytes);
        let mutation = operation.effect() == RemoteRequestEffect::Mutation;
        let request = RemoteRequestEnvelope {
            protocol_version: REMOTE_PROTOCOL_CURRENT_VERSION,
            trace: TraceContext::root(random_hex::<16>()?, random_hex::<8>()?)
                .map_err(|_| "remote.trace_unavailable")?,
            request_id: random_hex::<16>()?, workspace_id: session.workspace_id.clone(),
            scope: RemoteRequestScope::Session { session_id: session.session_id.clone() },
            operation: operation.name().to_owned(), effect: operation.effect(),
            client_time_unix_ms: now, payload,
            idempotency: if mutation {
                Some(IdempotencyContext::new(fingerprint[..32].to_owned(), fingerprint, operation.name())
                    .map_err(|_| "remote.idempotency_invalid")?)
            } else { None },
        };
        request.validate().map_err(|_| INVALID_REQUEST)?;
        request.validate_wire_size().map_err(|_| "remote.request_too_large")?;
        Ok(PreparedAppearancePublishControl { content: self.content.clone(), session: session.clone(), operation, request })
    }
}

/// Correlation from one locally prepared request, never a serializable grant.
pub(crate) struct PreparedAppearancePublishControl {
    content: Arc<PublishContent>,
    session: RemoteAuthenticatedSession,
    operation: Operation,
    request: RemoteRequestEnvelope<Value>,
}

impl PreparedAppearancePublishControl {
    pub(crate) fn request(&self) -> &RemoteRequestEnvelope<Value> { &self.request }

    /// The transport must first validate its original wire envelope/message and
    /// session response. Mutation reply failures preserve the original unknown bit.
    pub(crate) fn decode(&self, value: Value) -> Result<AppearancePublishReply, (&'static str, bool)> {
        let mutation = self.request.effect == RemoteRequestEffect::Mutation;
        validate_metadata_reply(&value, &self.content.source, &self.request)
            .map_err(|code| (code, mutation))?;
        match self.operation {
            Operation::OwnProbe => Ok(AppearancePublishReply::OwnProbe(AppearancePublishProbe {
                plan_binding: self.content.binding.clone(), session: self.session.clone(),
                expected_version: value["content_version"].as_str().map(str::to_owned), value,
            })),
            Operation::Part => {
                let complete = value["complete"].as_bool().ok_or((INVALID_REPLY, true))?;
                let mut missing = BTreeSet::new();
                for id in value["missing_asset_ids"].as_array().ok_or((INVALID_REPLY, true))? {
                    let id = id.as_str().ok_or((INVALID_REPLY, true))?;
                    if !self.content.assets.iter().any(|asset| asset.asset_id == id) {
                        return Err(("transfer.effect_uncertain", true));
                    }
                    missing.insert(id.to_owned());
                }
                Ok(AppearancePublishReply::Part(AppearancePublishPart { value, complete, missing }))
            }
            Operation::Commit => Ok(AppearancePublishReply::Committed(value)),
        }
    }
}

pub(crate) enum AppearancePublishReply {
    OwnProbe(AppearancePublishProbe),
    Part(AppearancePublishPart),
    Committed(Value),
}

impl AppearancePublishReply {
    pub(crate) fn value(&self) -> &Value {
        match self {
            Self::OwnProbe(probe) => &probe.value,
            Self::Part(part) => &part.value,
            Self::Committed(value) => value,
        }
    }
}

/// No Deserialize or public setter: another plan/session cannot supply the CAS.
pub(crate) struct AppearancePublishProbe {
    plan_binding: String,
    session: RemoteAuthenticatedSession,
    expected_version: Option<String>,
    value: Value,
}

impl AppearancePublishProbe {
    pub(crate) fn matches(&self) -> bool { self.value["matches"] == true }
    pub(crate) fn expected_version(&self) -> Option<&str> { self.expected_version.as_deref() }
}

pub(crate) struct AppearancePublishPart {
    value: Value,
    complete: bool,
    missing: BTreeSet<String>,
}

impl AppearancePublishPart {
    pub(crate) fn complete(&self) -> bool { self.complete }
    pub(crate) fn missing_asset_ids(&self) -> &BTreeSet<String> { &self.missing }
}

pub(crate) fn content_parts(encoded: &str) -> Result<Vec<Range<usize>>, &'static str> {
    if encoded.is_empty() || encoded.len() > MANIFEST_MAX_BYTES { return Err(INVALID_REQUEST); }
    let mut parts = Vec::new();
    let mut start = 0;
    while start < encoded.len() {
        let mut end = (start + PART_BYTES).min(encoded.len());
        while !encoded.is_char_boundary(end) { end -= 1; }
        parts.push(start..end);
        start = end;
    }
    Ok(parts)
}

pub(crate) fn digest(bytes: &[u8]) -> String { format!("{:x}", Sha256::digest(bytes)) }

pub(crate) fn canonical(value: &Value) -> Value {
    match value {
        Value::Object(values) => Value::Object(values.iter()
            .map(|(key, value)| (key.clone(), canonical(value)))
            .collect::<std::collections::BTreeMap<_, _>>().into_iter().collect()),
        Value::Array(values) => Value::Array(values.iter().map(canonical).collect()),
        value => value.clone(),
    }
}

fn check_source_echo(value: &Value, source: &PdiSoftwareSourceRefV1) -> Result<(), &'static str> {
    if serde_json::from_value::<PdiSoftwareSourceRefV1>(value.get("source_ref").cloned().ok_or(INVALID_REPLY)?)
        .map_err(|_| INVALID_REPLY)? != *source { return Err(INVALID_REPLY); }
    Ok(())
}

fn validate_metadata_reply(
    value: &Value, source: &PdiSoftwareSourceRefV1, request: &RemoteRequestEnvelope<Value>,
) -> Result<(), &'static str> {
    check_source_echo(value, source)?;
    let fields = value.as_object().ok_or(INVALID_REPLY)?;
    let expected_version = request.payload["content_version"].as_str().ok_or(INVALID_REPLY)?;
    match request.operation.as_str() {
        "pdi.appearance.own_probe" => {
            if fields.len() != 4 || !fields.contains_key("matches") || !fields.contains_key("selection_revision") {
                return Err(INVALID_REPLY);
            }
            let version = match value.get("content_version") {
                Some(Value::Null) => None,
                Some(Value::String(value)) => {
                    yichen_contracts::validate_transfer_sha256(value).map_err(|_| INVALID_REPLY)?;
                    Some(value.as_str())
                }
                _ => return Err(INVALID_REPLY),
            };
            if value["selection_revision"] != value["content_version"]
                || value["matches"].as_bool() != Some(version == Some(expected_version)) {
                return Err(INVALID_REPLY);
            }
        }
        "pdi.appearance.publish.part" => {
            if fields.len() != 4 || value["content_version"] != expected_version || value["complete"].as_bool().is_none() {
                return Err(INVALID_REPLY);
            }
            let missing = value["missing_asset_ids"].as_array().ok_or(INVALID_REPLY)?;
            if missing.len() > MAX_ASSETS { return Err(INVALID_REPLY); }
            let mut ids = BTreeSet::new();
            for value in missing {
                let id = value.as_str().ok_or(INVALID_REPLY)?;
                if id.len() != 32 || !id.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
                    || !ids.insert(id) { return Err(INVALID_REPLY); }
            }
            if value["complete"] == false && !missing.is_empty() { return Err(INVALID_REPLY); }
        }
        "pdi.appearance.publish.commit" => {
            if fields.len() != 4 || value["content_version"] != expected_version
                || value["selection_revision"] != expected_version || value["committed"] != true {
                return Err(INVALID_REPLY);
            }
        }
        _ => return Err(INVALID_REPLY),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde::Deserialize;

    #[derive(Deserialize)]
    struct DesktopVector {
        source_ref: PdiSoftwareSourceRefV1,
        content_version: String,
        content_encoded: String,
    }

    fn golden() -> DesktopVector {
        serde_json::from_str(include_str!(
            "../../../tests/fixtures/pdi-origin-appearance-v3/personal-appearance-metadata-v1.json"
        )).unwrap()
    }

    fn manifest() -> AppearanceMetadata {
        let vector = golden();
        decode_remote_manifest(&vector.source_ref, &vector.content_version, vector.content_encoded.as_bytes()).unwrap()
    }

    fn reversion(manifest: &mut AppearanceMetadata) {
        let mut character = manifest.character.clone();
        character.as_object_mut().unwrap().remove("ownerId");
        let mut assets: Vec<_> = manifest.assets.iter().map(|asset| json!({
            "asset_id": asset.asset_id, "sha256": asset.sha256,
            "byte_length": asset.byte_length, "mime_type": asset.mime_type,
        })).collect();
        assets.sort_by(|a, b| a["asset_id"].as_str().cmp(&b["asset_id"].as_str()));
        manifest.content_version = digest(&serde_json::to_vec(&json!({"character": character, "assets": assets})).unwrap());
    }

    fn with_assets(count: usize) -> AppearanceMetadata {
        let mut manifest = manifest();
        let asset = manifest.assets[0].clone();
        manifest.assets = (1..=count).map(|index| PersonalAppearanceTransferAsset {
            asset_id: format!("{index:032x}"), ..asset.clone()
        }).collect();
        let images: Vec<_> = manifest.assets.iter().map(|asset| json!({
            "kind": "asset", "assetRef": asset.asset_id, "width": 2, "height": 2,
        })).collect();
        manifest.character["image"] = images[0].clone();
        manifest.character["otherImages"] = json!(images);
        reversion(&mut manifest);
        manifest
    }

    fn plan(manifest: &AppearanceMetadata) -> AppearancePublishPlan {
        AppearancePublishPlan::new(&manifest.source_ref, manifest).unwrap()
    }

    // Data-only session vector. No native peer, source authority, PNG or I/O is simulated.
    fn session(source: &PdiSoftwareSourceRefV1) -> RemoteAuthenticatedSession {
        RemoteAuthenticatedSession {
            schema_version: 1, session_id: "original-session".into(),
            kind: RemoteAuthenticatedSessionKind::TrustedDevice, server_id: None,
            workspace_id: "original-host-workspace".into(), person_id: source.person_id.clone(),
            device_id: source.device_id.clone(), member_id: None,
            granted_capabilities: vec!["pdi.pixel_ai_appearance.v1".into()], policy_generation: 7,
            created_at_unix_ms: 100, idle_expires_at_unix_ms: 10_000, expires_at_unix_ms: 20_000,
        }
    }

    fn probe_value(plan: &AppearancePublishPlan, version: Option<&str>) -> Value {
        json!({"source_ref": plan.source_ref(), "content_version": version,
            "selection_revision": version, "matches": version == Some(plan.content_version())})
    }

    fn probe(plan: &AppearancePublishPlan, session: &RemoteAuthenticatedSession, version: Option<&str>) -> AppearancePublishProbe {
        let reply = plan.prepare_probe(session, 1_000).unwrap().decode(probe_value(plan, version)).unwrap();
        let AppearancePublishReply::OwnProbe(probe) = reply else { panic!("original probe reply"); };
        probe
    }

    fn part_value(plan: &AppearancePublishPlan, complete: bool, missing: Value) -> Value {
        json!({"source_ref": plan.source_ref(), "content_version": plan.content_version(),
            "complete": complete, "missing_asset_ids": missing})
    }

    fn commit_value(plan: &AppearancePublishPlan) -> Value {
        json!({"source_ref": plan.source_ref(), "content_version": plan.content_version(),
            "selection_revision": plan.content_version(), "committed": true})
    }

    #[test]
    fn desktop_manifest_bytes_and_serde_numeric_kinds_are_preserved() {
        let vector = golden();
        let manifest = manifest();
        let plan = plan(&manifest);
        assert_eq!(plan.content.encoded, vector.content_encoded);
        assert_eq!(plan.content_version(), vector.content_version);
        assert!(plan.content.encoded.contains("[1.0,-0.0]"));
        assert_eq!(plan.assets(), manifest.assets.as_slice());
        assert_eq!(plan.part_count(), 1);
    }

    #[test]
    fn three_fixed_operations_keep_original_envelope_payload_and_idempotency() {
        let plan = plan(&manifest());
        let session = session(plan.source_ref());
        let prepared_probe = plan.prepare_probe(&session, 1_000).unwrap();
        assert_eq!(prepared_probe.request().operation, "pdi.appearance.own_probe");
        assert_eq!(prepared_probe.request().effect, RemoteRequestEffect::ReadOnly);
        assert!(prepared_probe.request().idempotency.is_none());
        assert_eq!(prepared_probe.request().payload, json!({"content_version": plan.content_version()}));
        let part = plan.prepare_part(&session, 0, 1_000).unwrap();
        let repeated = plan.prepare_part(&session, 0, 1_001).unwrap();
        assert_eq!(part.request().payload, json!({"content_version": plan.content_version(), "part_index": 0,
            "part_count": 1, "total_byte_length": plan.content.encoded.len(), "fragment": plan.content.encoded}));
        let expected_bytes = serde_json::to_vec(&canonical(&part.request().payload)).unwrap();
        let expected_fingerprint = digest(&expected_bytes);
        let idempotency = part.request().idempotency.as_ref().unwrap();
        assert_eq!(idempotency.key, expected_fingerprint[..32]);
        assert_eq!(idempotency.request_fingerprint, expected_fingerprint);
        assert_eq!(idempotency.scope, "pdi.appearance.publish.part");
        assert_eq!(part.request().idempotency, repeated.request().idempotency);
        let absent = probe(&plan, &session, None);
        let commit = plan.prepare_commit(&session, &absent, 1_000).unwrap();
        assert_eq!(commit.request().payload, json!({"content_version": plan.content_version(), "expected_version": null}));
        assert_eq!(commit.request().operation, "pdi.appearance.publish.commit");
        for prepared in [&prepared_probe, &part, &commit] {
            let request = prepared.request();
            assert_eq!(request.protocol_version, REMOTE_PROTOCOL_CURRENT_VERSION);
            assert_eq!(request.workspace_id, session.workspace_id);
            assert_eq!(request.scope, RemoteRequestScope::Session { session_id: session.session_id.clone() });
            request.validate_wire_size().unwrap();
        }
        assert_eq!(commit.request().effect, RemoteRequestEffect::Mutation);
        assert_eq!(commit.request().idempotency.as_ref().unwrap().scope, "pdi.appearance.publish.commit");
    }

    #[test]
    fn canonical_payload_sorts_objects_not_arrays_or_float_kinds() {
        let value: Value = serde_json::from_str(r#"{"z":[{"z":-0.0,"a":1.0},2,1],"a":true}"#).unwrap();
        assert_eq!(serde_json::to_string(&canonical(&value)).unwrap(), r#"{"a":true,"z":[{"a":1.0,"z":-0.0},2,1]}"#);
        let changed: Value = serde_json::from_str(r#"{"z":[{"z":0.0,"a":1},2,1],"a":true}"#).unwrap();
        assert_ne!(digest(&serde_json::to_vec(&canonical(&value)).unwrap()), digest(&serde_json::to_vec(&canonical(&changed)).unwrap()));
    }

    #[test]
    fn content_parts_keep_utf8_and_original_byte_and_count_bounds() {
        let mut manifest = manifest();
        manifest.character["padding"] = json!("\u{754c}".repeat(12_000));
        reversion(&mut manifest);
        let plan = plan(&manifest);
        let session = session(plan.source_ref());
        let mut joined = String::new();
        let mut shortened = false;
        for index in 0..plan.part_count() {
            let prepared = plan.prepare_part(&session, index, 1_000).unwrap();
            let payload = &prepared.request().payload;
            let fragment = payload["fragment"].as_str().unwrap();
            assert!(!fragment.is_empty() && fragment.len() <= PART_BYTES);
            if index + 1 < plan.part_count() && fragment.len() < PART_BYTES { shortened = true; }
            assert_eq!(payload["part_index"], index);
            assert_eq!(payload["part_count"], plan.part_count());
            assert_eq!(payload["total_byte_length"], plan.content.encoded.len());
            joined.push_str(fragment);
        }
        assert!(shortened);
        assert_eq!(joined, plan.content.encoded);
        assert!(plan.prepare_part(&session, plan.part_count(), 1_000).is_err());
        let maximum = "x".repeat(MANIFEST_MAX_BYTES);
        assert_eq!(content_parts(&maximum).unwrap().len(), MANIFEST_MAX_BYTES.div_ceil(PART_BYTES));
        assert!(content_parts("").is_err());
        assert!(content_parts(&"x".repeat(MANIFEST_MAX_BYTES + 1)).is_err());
    }

    #[test]
    fn plan_rechecks_local_source_owner_hash_and_asset_closure_without_authorizing_it() {
        let original = manifest();
        let mut other_source = original.source_ref.clone();
        other_source.source_workspace_id = "different-local-workspace".into();
        assert_eq!(AppearancePublishPlan::new(&other_source, &original).err().unwrap(), "remote.request_context_changed");
        let mut wrong_owner = original.clone();
        wrong_owner.character["ownerId"] = json!("e".repeat(64));
        let mut wrong_version = original.clone();
        wrong_version.content_version = "f".repeat(64);
        let mut wrong_assets = original.clone();
        wrong_assets.assets.clear();
        let mut huge = original.clone();
        huge.character["padding"] = json!("x".repeat(MANIFEST_MAX_BYTES));
        for manifest in [wrong_owner, wrong_version, wrong_assets, huge] {
            assert_eq!(AppearancePublishPlan::new(&manifest.source_ref, &manifest).err().unwrap(), "pixel_room.appearance_invalid");
        }
    }

    #[test]
    fn data_session_must_be_personal_same_device_live_and_appearance_capable() {
        let plan = plan(&manifest());
        let original = session(plan.source_ref());
        let mut changed = Vec::new();
        let mut person = original.clone(); person.person_id = "e".repeat(64); changed.push(person);
        let mut device = original.clone(); device.device_id = "e".repeat(32); changed.push(device);
        let mut server = original.clone(); server.kind = RemoteAuthenticatedSessionKind::ServerMember;
        server.server_id = Some("server".into()); server.member_id = Some("member".into()); changed.push(server);
        let mut caps = original.clone(); caps.granted_capabilities = vec!["pdi.client_only.v1".into()]; changed.push(caps);
        for session in changed { assert!(plan.prepare_probe(&session, 1_000).is_err()); }
        for now in [0, original.idle_expires_at_unix_ms, original.expires_at_unix_ms] {
            assert_eq!(plan.prepare_probe(&original, now).err().unwrap(), "remote.session_expired");
        }
        assert!(plan.prepare_probe(&original, original.idle_expires_at_unix_ms - 1).is_ok());
    }

    #[test]
    fn own_probe_reply_requires_exact_source_four_fields_nulls_sha_and_boolean() {
        let plan = plan(&manifest());
        let session = session(plan.source_ref());
        let prepared = plan.prepare_probe(&session, 1_000).unwrap();
        let old_version = "e".repeat(64);
        for version in [None, Some(old_version.as_str()), Some(plan.content_version())] {
            assert!(prepared.decode(probe_value(&plan, version)).is_ok());
        }
        let valid = probe_value(&plan, None);
        let mut malformed = vec![json!({}), Value::Null, json!([])];
        for key in ["source_ref", "content_version", "selection_revision", "matches"] {
            let mut value = valid.clone(); value.as_object_mut().unwrap().remove(key); malformed.push(value);
        }
        let mut extra = valid.clone(); extra["authenticated"] = json!(true); malformed.push(extra);
        let mut source_extra = valid.clone(); source_extra["source_ref"]["native_generation"] = json!(7); malformed.push(source_extra);
        for (field, replacement) in [
            ("matches", json!(true)), ("matches", json!("false")), ("matches", json!(0)),
            ("selection_revision", json!("e".repeat(64))), ("content_version", json!(12)),
        ] {
            let mut value = valid.clone(); value[field] = replacement; malformed.push(value);
        }
        for version in ["invalid".to_owned(), "E".repeat(64)] {
            let mut value = valid.clone(); value["content_version"] = json!(version);
            value["selection_revision"] = value["content_version"].clone(); malformed.push(value);
        }
        let mut different = valid.clone(); different["source_ref"]["device_id"] = json!("e".repeat(32)); malformed.push(different);
        for value in malformed { assert_eq!(prepared.decode(value).err().unwrap(), (INVALID_REPLY, false)); }
    }

    #[test]
    fn probe_cas_preserves_null_or_original_version_and_skips_matching_selection() {
        let plan = plan(&manifest());
        let session = session(plan.source_ref());
        let old_version = "e".repeat(64);
        let old = probe(&plan, &session, Some(&old_version));
        assert!(!old.matches());
        assert_eq!(old.expected_version(), Some(old_version.as_str()));
        let commit = plan.prepare_commit(&session, &old, 1_000).unwrap();
        assert_eq!(commit.request().payload["expected_version"], old_version);
        let absent = probe(&plan, &session, None);
        assert_eq!(absent.expected_version(), None);
        assert!(plan.prepare_commit(&session, &absent, 1_000).unwrap().request().payload["expected_version"].is_null());
        let matching = probe(&plan, &session, Some(plan.content_version()));
        assert!(matching.matches());
        assert_eq!(plan.prepare_commit(&session, &matching, 1_000).err().unwrap(), INVALID_REQUEST);
    }

    #[test]
    fn probe_is_bound_to_full_manifest_source_and_exact_original_session() {
        let original = with_assets(2);
        let plan = plan(&original);
        let session = session(plan.source_ref());
        let absent = probe(&plan, &session, None);
        let mut reordered = original.clone(); reordered.assets.reverse();
        assert_eq!(reordered.content_version, original.content_version);
        let reordered = AppearancePublishPlan::new(&reordered.source_ref, &reordered).unwrap();
        assert_eq!(reordered.prepare_commit(&session, &absent, 1_000).err().unwrap(), "remote.request_context_changed");
        let mut moved = original.clone(); moved.source_ref.source_workspace_id = "other-source".into();
        let moved = AppearancePublishPlan::new(&moved.source_ref, &moved).unwrap();
        assert_eq!(moved.prepare_commit(&session, &absent, 1_000).err().unwrap(), "remote.request_context_changed");
        for field in ["session", "workspace", "policy", "expiry"] {
            let mut current = session.clone();
            match field {
                "session" => current.session_id = "new-session".into(),
                "workspace" => current.workspace_id = "other-host-workspace".into(),
                "policy" => current.policy_generation += 1,
                _ => current.idle_expires_at_unix_ms += 1,
            }
            current.validate().unwrap();
            assert_eq!(plan.prepare_commit(&current, &absent, 1_000).err().unwrap(), "remote.request_context_changed");
        }
        assert!(plan.clone().prepare_commit(&session, &absent, 1_000).is_ok());
    }

    #[test]
    fn part_reply_requires_exact_source_version_boolean_and_bounded_unique_ids() {
        let plan = plan(&manifest());
        let session = session(plan.source_ref());
        let prepared = plan.prepare_part(&session, 0, 1_000).unwrap();
        let valid = part_value(&plan, false, json!([]));
        let mut malformed = vec![json!({}), Value::Null];
        for key in ["source_ref", "content_version", "complete", "missing_asset_ids"] {
            let mut value = valid.clone(); value.as_object_mut().unwrap().remove(key); malformed.push(value);
        }
        for (field, replacement) in [
            ("extra", json!(true)), ("content_version", json!("e".repeat(64))),
            ("complete", json!("false")), ("complete", json!(1)), ("missing_asset_ids", Value::Null),
        ] {
            let mut value = valid.clone(); value[field] = replacement; malformed.push(value);
        }
        let mut different = valid.clone(); different["source_ref"]["source_workspace_id"] = json!("other-source"); malformed.push(different);
        for missing in [json!([12]), json!(["bad"]), json!(["E".repeat(32)]),
            json!([plan.assets()[0].asset_id, plan.assets()[0].asset_id])] {
            malformed.push(part_value(&plan, true, missing));
        }
        malformed.push(part_value(&plan, false, json!([plan.assets()[0].asset_id])));
        for value in malformed { assert_eq!(prepared.decode(value).err().unwrap(), (INVALID_REPLY, true)); }
    }

    #[test]
    fn completed_part_missing_ids_are_only_the_exact_original_manifest_closure() {
        let manifest = with_assets(MAX_ASSETS);
        let plan = plan(&manifest);
        let session = session(plan.source_ref());
        let prepared = plan.prepare_part(&session, 0, 1_000).unwrap();
        let missing: Vec<_> = plan.assets().iter().map(|asset| asset.asset_id.clone()).collect();
        let reply = prepared.decode(part_value(&plan, true, json!(missing))).unwrap();
        let AppearancePublishReply::Part(part) = reply else { panic!("original part reply"); };
        assert!(part.complete());
        assert_eq!(part.missing_asset_ids().len(), MAX_ASSETS);
        let reply = prepared.decode(part_value(&plan, true, json!([]))).unwrap();
        let AppearancePublishReply::Part(part) = reply else { panic!("original part reply"); };
        assert!(part.missing_asset_ids().is_empty());
        let unknown = format!("{:032x}", MAX_ASSETS + 1);
        assert_eq!(prepared.decode(part_value(&plan, true, json!([unknown]))).err().unwrap(), ("transfer.effect_uncertain", true));
        let too_many: Vec<_> = (1..=MAX_ASSETS + 1).map(|id| format!("{id:032x}")).collect();
        assert_eq!(prepared.decode(part_value(&plan, true, json!(too_many))).err().unwrap(), (INVALID_REPLY, true));
    }

    #[test]
    fn part_completion_may_be_observed_before_final_fragment_after_original_resume() {
        let mut manifest = manifest(); manifest.character["padding"] = json!("x".repeat(PART_BYTES * 2)); reversion(&mut manifest);
        let plan = plan(&manifest);
        assert!(plan.part_count() > 1);
        let session = session(plan.source_ref());
        let first = plan.prepare_part(&session, 0, 1_000).unwrap();
        let last = plan.prepare_part(&session, plan.part_count() - 1, 1_000).unwrap();
        assert!(first.decode(part_value(&plan, true, json!([plan.assets()[0].asset_id]))).is_ok());
        assert!(last.decode(part_value(&plan, false, json!([]))).is_ok());
    }

    #[test]
    fn commit_reply_is_exact_and_every_malformed_mutation_keeps_unknown() {
        let plan = plan(&manifest());
        let session = session(plan.source_ref());
        let absent = probe(&plan, &session, None);
        let prepared = plan.prepare_commit(&session, &absent, 1_000).unwrap();
        let valid = commit_value(&plan);
        let reply = prepared.decode(valid.clone()).unwrap();
        assert_eq!(reply.value(), &valid);
        assert!(matches!(reply, AppearancePublishReply::Committed(_)));
        let mut malformed = vec![json!({}), Value::Null];
        for key in ["source_ref", "content_version", "selection_revision", "committed"] {
            let mut value = valid.clone(); value.as_object_mut().unwrap().remove(key); malformed.push(value);
        }
        for (field, replacement) in [
            ("extra", json!(true)), ("content_version", json!("e".repeat(64))),
            ("selection_revision", Value::Null), ("committed", json!(false)), ("committed", json!("true")),
        ] {
            let mut value = valid.clone(); value[field] = replacement; malformed.push(value);
        }
        let mut different = valid.clone(); different["source_ref"]["person_id"] = json!("e".repeat(64)); malformed.push(different);
        for value in malformed { assert_eq!(prepared.decode(value).err().unwrap(), (INVALID_REPLY, true)); }
    }

    #[test]
    fn metadata_reply_validator_cannot_be_repurposed_for_other_operations() {
        let plan = plan(&manifest());
        let session = session(plan.source_ref());
        let mut prepared = plan.prepare_probe(&session, 1_000).unwrap();
        for operation in ["workspace.resource.invoke", "pdi.appearance.describe", "pdi.appearance.manifest.read",
            "workspace.transfer", "pdi.appearance.publish.abort", ""] {
            prepared.request.operation = operation.into();
            assert_eq!(validate_metadata_reply(&probe_value(&plan, None), plan.source_ref(), prepared.request()).err().unwrap(), INVALID_REPLY);
        }
    }
}
