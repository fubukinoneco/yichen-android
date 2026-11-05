//! Fixed Desktop synthetic signatures, consumed without signing or JSON sorting.
//! Test-only session values are not evidence of native or TLS authentication.
use super::*;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use yichen_contracts::{
    TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN, TRANSFER_RECEIVED_STREAM_SIGNATURE_DOMAIN,
    TransferDirection, TransferObjectRef, TransferReceivedStreamProof,
    TransferReceiverCommitAcceptance, TransferReceiverIntent, TransferResourceRequest,
    TransferSignedReceiverReceipt, TransferTaskCategory, TransferTaskStatus, UnifiedTransferState,
};
use yichen_identity::{PublicSigningKey, SignatureBytes, SignatureDomain};
use yichen_interconnect::{verify_transfer_received_stream, verify_transfer_receiver_receipt};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct GoldenVector {
    fixture: String,
    device_signing_seed_hex: String,
    device_public_key_hex: String,
    binding: PersonalAppearanceTransferBinding,
    received_stream: TransferReceivedStreamProof,
    acceptance: TransferReceiverCommitAcceptance,
    receiver_receipt: TransferSignedReceiverReceipt,
    received_stream_domain: String,
    receiver_receipt_domain: String,
}

fn hex_bytes<const N: usize>(value: &str) -> [u8; N] {
    assert_eq!(value.len(), N * 2);
    std::array::from_fn(|i| u8::from_str_radix(&value[i * 2..i * 2 + 2], 16).unwrap())
}

fn reject_extra_field<T: Serialize + DeserializeOwned>(value: &T) {
    let mut data = serde_json::to_value(value).unwrap();
    data.as_object_mut().unwrap().insert("unexpected".into(), Value::Bool(true));
    assert!(serde_json::from_value::<T>(data).is_err());
}

fn corrupt_signature(value: &mut String) {
    let first = if value.starts_with('0') { "1" } else { "0" };
    value.replace_range(..1, first);
}

fn synthetic_capture(binding: &PersonalAppearanceTransferBinding) -> CapturedAppearanceSession {
    // This bypasses no production entry: private values exist only in cfg(test).
    // The independent enqueue/context below, never a response, freeze expected.
    CapturedAppearanceSession {
        generation: 1,
        auth_session_id: "synthetic-native-auth-session".into(),
        workspace_database_key: "synthetic-private-partition".into(),
        peer_handle: "synthetic-original-peer".into(),
        credential_binding: "0".repeat(64),
        peer_certificate: "synthetic-sealed-certificate".into(),
        peer_fingerprint: "a".repeat(64),
        host: binding.host_source_ref.clone(),
        local_source: binding.source_ref.clone(),
        session: RemoteAuthenticatedSession {
            schema_version: 1,
            session_id: "original-pdi-session".into(),
            kind: RemoteAuthenticatedSessionKind::TrustedDevice,
            server_id: None,
            workspace_id: binding.host_source_ref.source_workspace_id.clone(),
            person_id: binding.source_ref.person_id.clone(),
            device_id: binding.source_ref.device_id.clone(),
            member_id: None,
            granted_capabilities: workspace_proof::CAPABILITIES_V3.iter().map(|s| (*s).into()).collect(),
            policy_generation: 7,
            created_at_unix_ms: 1,
            idle_expires_at_unix_ms: 1_000,
            expires_at_unix_ms: 10_000,
        },
    }
}

#[test]
fn appearance_transfer_golden_desktop_signatures_and_frozen_consumer() {
    let vector: GoldenVector = serde_json::from_str(include_str!(
        "../../../tests/fixtures/pdi-origin-appearance-v3/personal-appearance-transfer-v1.json"
    )).unwrap();
    assert_eq!(vector.fixture, "synthetic-test-only");
    // The copied seed is metadata only; this test never creates a signing key.
    assert_eq!(vector.device_signing_seed_hex, "07".repeat(32));
    assert_eq!(vector.received_stream_domain, TRANSFER_RECEIVED_STREAM_SIGNATURE_DOMAIN);
    assert_eq!(vector.receiver_receipt_domain, TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN);
    vector.binding.validate().unwrap();
    vector.received_stream.validate().unwrap();
    vector.acceptance.validate().unwrap();
    vector.receiver_receipt.validate().unwrap();
    assert_eq!(vector.received_stream.claims, vector.acceptance.claims);
    assert_eq!(vector.acceptance, vector.receiver_receipt.claims.acceptance);

    let current = synthetic_capture(&vector.binding);
    let enqueue = TransferEnqueueRequest {
        operation_id: "original-operation".into(),
        resource: TransferResourceRequest::PersonalAppearanceDownload {
            source_ref: vector.binding.source_ref.clone(),
            content_version: vector.binding.content_version.clone(),
            asset_id: vector.binding.asset.asset_id.clone(),
            receiver: TransferReceiverIntent {
                preparation_id: "actual-prepare".into(),
                device_id: current.session.device_id.clone(),
                storage_owner: "actual-native-host".into(),
                destination: TransferObjectRef {
                    domain: "pixel.appearance".into(),
                    object_id: "native-receiver-staging".into(),
                    version: vector.binding.asset.sha256.clone(),
                    binding_generation: 1,
                },
            },
        },
        chunk_bytes: 1,
    };
    let task = current.capture_task(vector.binding.clone(), enqueue, 100).unwrap();
    assert_eq!(task.descriptor(), &vector.received_stream.claims.descriptor);
    assert_eq!(task.expected.context, vector.received_stream.claims.context);
    assert_eq!(task.expected.context.connection_epoch, 7);
    assert_eq!(task.expected.context.session_binding, "original-pdi-session");
    assert_ne!(task.expected.context.source_id, current.session.workspace_id);
    let key = PublicSigningKey::from_bytes(hex_bytes(&vector.device_public_key_hex)).unwrap();
    let actor = &task.expected.context.actor;
    verify_transfer_received_stream(&vector.received_stream, task.descriptor(), actor, &key).unwrap();
    verify_transfer_receiver_receipt(&vector.receiver_receipt, task.descriptor(), actor, &key).unwrap();

    // The production verifier serializes original typed claims in field order.
    let received_bytes = serde_json::to_vec(&vector.received_stream.claims).unwrap();
    let receipt_bytes = serde_json::to_vec(&vector.receiver_receipt.claims).unwrap();
    assert!(key.verify(&SignatureDomain::new(TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN).unwrap(),
        &received_bytes, &SignatureBytes::from_bytes(hex_bytes(&vector.received_stream.device_signature))).is_err());
    assert!(key.verify(&SignatureDomain::new(TRANSFER_RECEIVED_STREAM_SIGNATURE_DOMAIN).unwrap(),
        &receipt_bytes, &SignatureBytes::from_bytes(hex_bytes(&vector.receiver_receipt.device_signature))).is_err());

    let status = TransferTaskStatus {
        identity: task.descriptor().identity.clone(), category: TransferTaskCategory::Appearance,
        direction: TransferDirection::Download, state: UnifiedTransferState::Committing,
        total_bytes: 1, verified_bytes: 1, sent_bytes: 1, accepted_sequence: 1, revision: 4,
        display_name: None, owner: None, can_cancel: false, error: None,
    };
    let prepare_action = Action::PrepareReceiverCommit { proof: vector.received_stream.clone() };
    let prepared = task.prepare(&current, prepare_action.clone(), 100).unwrap();
    let accepted = Response::ReceiverCommitAccepted { acceptance: vector.acceptance.clone(), task: status.clone() };
    yichen_interconnect::client::validate_personal_appearance_transfer_response(
        &accepted, &prepare_action, &task.expected, 100).unwrap();
    assert_eq!(prepared.decode(&current, serde_json::to_value(&accepted).unwrap(), 100).unwrap(), accepted);
    let receipt_action = Action::ReceiverReceipt { proof: vector.receiver_receipt.clone() };
    let receipt_prepared = task.prepare(&current, receipt_action, 100).unwrap();
    let mut completed_status = status;
    completed_status.state = UnifiedTransferState::Completed;
    completed_status.revision = 5;
    let completed = Response::Task { task: completed_status, acceptance: Some(vector.acceptance.clone()),
        receipt: Some(vector.receiver_receipt.claims.receipt.clone()) };
    assert_eq!(receipt_prepared.decode(&current, serde_json::to_value(&completed).unwrap(), 100).unwrap(), completed);

    let mut bad_received = vector.received_stream.clone();
    corrupt_signature(&mut bad_received.device_signature);
    assert!(verify_transfer_received_stream(&bad_received, task.descriptor(), actor, &key).is_err());
    let mut bad_receipt = vector.receiver_receipt.clone();
    corrupt_signature(&mut bad_receipt.device_signature);
    assert!(verify_transfer_receiver_receipt(&bad_receipt, task.descriptor(), actor, &key).is_err());
    let mut bad_received = vector.received_stream.clone();
    bad_received.claims.ticket_id = "different-ticket".into();
    bad_received.validate().unwrap();
    assert!(verify_transfer_received_stream(&bad_received, task.descriptor(), actor, &key).is_err());
    let mut bad_receipt = vector.receiver_receipt.clone();
    bad_receipt.claims.acceptance.accepted_revision += 1;
    bad_receipt.validate().unwrap();
    assert!(verify_transfer_receiver_receipt(&bad_receipt, task.descriptor(), actor, &key).is_err());
    let mut bad_receipt = vector.receiver_receipt.clone();
    bad_receipt.claims.receipt.receipt_id = "different-durable-receipt".into();
    bad_receipt.validate().unwrap();
    assert!(verify_transfer_receiver_receipt(&bad_receipt, task.descriptor(), actor, &key).is_err());

    for field in ["epoch", "session", "receiver", "descriptor"] {
        let mut proof = vector.received_stream.clone();
        match field {
            "epoch" => proof.claims.context.connection_epoch += 1,
            "session" => proof.claims.context.session_binding = "different-private-session".into(),
            "receiver" => proof.claims.receiver.device_id = "9".repeat(32),
            _ => proof.claims.descriptor.source.object_id = "different-source-object".into(),
        }
        assert!(verify_transfer_received_stream(&proof, task.descriptor(), actor, &key).is_err(), "{field}");
        assert!(task.prepare(&current, Action::PrepareReceiverCommit { proof }, 100).is_err(), "{field}");
        let mut response = accepted.clone();
        let Response::ReceiverCommitAccepted { acceptance, .. } = &mut response else { unreachable!() };
        match field {
            "epoch" => acceptance.claims.context.connection_epoch += 1,
            "session" => acceptance.claims.context.session_binding = "different-private-session".into(),
            "receiver" => acceptance.claims.receiver.device_id = "9".repeat(32),
            _ => acceptance.claims.descriptor.source.object_id = "different-source-object".into(),
        }
        assert!(prepared.decode(&current, serde_json::to_value(response).unwrap(), 100).is_err(), "{field}");
    }
    for field in ["host", "source", "version", "asset", "sha", "length", "mime"] {
        let mut expected = task.expected.clone();
        match field {
            "host" => expected.binding.host_source_ref.source_workspace_id = "different-host".into(),
            "source" => expected.binding.source_ref.source_workspace_id = "different-source".into(),
            "version" => expected.binding.content_version = "9".repeat(64),
            "asset" => expected.binding.asset.asset_id = "9".repeat(32),
            "sha" => expected.binding.asset.sha256 = "9".repeat(64),
            "length" => expected.binding.asset.byte_length += 1,
            _ => expected.binding.asset.mime_type = "text/plain".into(),
        }
        assert!(yichen_interconnect::client::validate_personal_appearance_transfer_response(
            &accepted, &prepare_action, &expected, 100).is_err(), "{field}");
    }
    let mut newer = current.clone();
    newer.session.policy_generation += 1;
    assert!(prepared.decode(&newer, serde_json::to_value(&accepted).unwrap(), 100).is_err());
    assert!(task.prepare(&newer, prepare_action, 100).is_err());

    reject_extra_field(&vector.binding);
    reject_extra_field(&vector.binding.host_source_ref);
    reject_extra_field(&vector.binding.source_ref);
    reject_extra_field(&vector.binding.asset);
    reject_extra_field(&vector.received_stream);
    reject_extra_field(&vector.received_stream.claims);
    reject_extra_field(&vector.received_stream.claims.descriptor);
    reject_extra_field(&vector.received_stream.claims.context);
    reject_extra_field(&vector.received_stream.claims.receiver);
    reject_extra_field(&vector.acceptance);
    reject_extra_field(&vector.receiver_receipt);
    reject_extra_field(&vector.receiver_receipt.claims);
    reject_extra_field(&vector.receiver_receipt.claims.receipt);
    reject_extra_field(&accepted);
}
