//! Device proofs over fixed canonical claim shapes. Current membership,
//! tickets, source versions and native destination authority remain host ports.
use yichen_contracts::{
    TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN, TRANSFER_RECEIVED_STREAM_SIGNATURE_DOMAIN,
    TransferActor, TransferReceivedStreamClaims, TransferReceivedStreamProof,
    TransferReceiverReceiptClaims, TransferSignedReceiverReceipt, UnifiedTransferDescriptor,
};
use yichen_identity::{PublicSigningKey, RegisteredDevice, SignatureBytes, SignatureDomain};

use crate::binary_data::BinaryDataError;

pub fn sign_transfer_received_stream(
    device: &RegisteredDevice,
    claims: TransferReceivedStreamClaims,
) -> Result<TransferReceivedStreamProof, BinaryDataError> {
    claims
        .validate()
        .map_err(|_| BinaryDataError::InvalidRequest)?;
    if device.license().device_id().as_str() != claims.receiver.device_id {
        return Err(BinaryDataError::Unauthorized);
    }
    let bytes = canonical(&claims)?;
    let signature = device.sign_device(&domain(TRANSFER_RECEIVED_STREAM_SIGNATURE_DOMAIN)?, &bytes);
    Ok(TransferReceivedStreamProof {
        claims,
        device_signature: hex(signature.as_bytes()),
    })
}

pub fn verify_transfer_received_stream(
    proof: &TransferReceivedStreamProof,
    descriptor: &UnifiedTransferDescriptor,
    actor: &TransferActor,
    current_device_key: &PublicSigningKey,
) -> Result<(), BinaryDataError> {
    proof
        .validate()
        .map_err(|_| BinaryDataError::InvalidRequest)?;
    if proof.claims.descriptor != *descriptor || proof.claims.context.actor != *actor {
        return Err(BinaryDataError::Conflict);
    }
    verify(
        current_device_key,
        TRANSFER_RECEIVED_STREAM_SIGNATURE_DOMAIN,
        &proof.claims,
        &proof.device_signature,
    )
}

pub fn sign_transfer_receiver_receipt(
    device: &RegisteredDevice,
    claims: TransferReceiverReceiptClaims,
) -> Result<TransferSignedReceiverReceipt, BinaryDataError> {
    claims
        .validate()
        .map_err(|_| BinaryDataError::InvalidRequest)?;
    if device.license().device_id().as_str() != claims.acceptance.claims.receiver.device_id {
        return Err(BinaryDataError::Unauthorized);
    }
    let bytes = canonical(&claims)?;
    let signature =
        device.sign_device(&domain(TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN)?, &bytes);
    Ok(TransferSignedReceiverReceipt {
        claims,
        device_signature: hex(signature.as_bytes()),
    })
}

pub fn verify_transfer_receiver_receipt(
    proof: &TransferSignedReceiverReceipt,
    descriptor: &UnifiedTransferDescriptor,
    actor: &TransferActor,
    current_device_key: &PublicSigningKey,
) -> Result<(), BinaryDataError> {
    proof
        .validate()
        .map_err(|_| BinaryDataError::InvalidRequest)?;
    if proof.claims.acceptance.claims.descriptor != *descriptor
        || proof.claims.receipt.actor != *actor
    {
        return Err(BinaryDataError::Conflict);
    }
    verify(
        current_device_key,
        TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN,
        &proof.claims,
        &proof.device_signature,
    )
}

fn canonical(claims: &impl serde::Serialize) -> Result<Vec<u8>, BinaryDataError> {
    serde_json::to_vec(claims).map_err(|_| BinaryDataError::InvalidRequest)
}
fn domain(value: &str) -> Result<SignatureDomain, BinaryDataError> {
    SignatureDomain::new(value).map_err(|_| BinaryDataError::InvalidRequest)
}
fn verify(
    key: &PublicSigningKey,
    signature_domain: &str,
    claims: &impl serde::Serialize,
    signature: &str,
) -> Result<(), BinaryDataError> {
    let mut bytes = [0u8; 64];
    if signature.len() != 128 {
        return Err(BinaryDataError::InvalidRequest);
    }
    for (index, pair) in signature.as_bytes().chunks_exact(2).enumerate() {
        let high = nibble(pair[0])?;
        let low = nibble(pair[1])?;
        bytes[index] = high << 4 | low;
    }
    key.verify(
        &domain(signature_domain)?,
        &canonical(claims)?,
        &SignatureBytes::from_bytes(bytes),
    )
    .map_err(|_| BinaryDataError::Unauthorized)
}
fn nibble(byte: u8) -> Result<u8, BinaryDataError> {
    match byte {
        b'0'..=b'9' => Ok(byte - b'0'),
        b'a'..=b'f' => Ok(byte - b'a' + 10),
        _ => Err(BinaryDataError::InvalidRequest),
    }
}
fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use yichen_contracts::{
        AuthenticatedTransferContext, TransferChecksumAlgorithm, TransferCommitReceipt,
        TransferCommitStatus, TransferDirection, TransferObjectRef,
        TransferReceiverCommitAcceptance, TransferReceiverIntent, UnifiedTransferIdentity,
    };
    use yichen_identity::{SecretBytes, SigningKeyHandle};

    fn fixture() -> (SigningKeyHandle, TransferReceivedStreamClaims) {
        let key =
            SigningKeyHandle::from_secret_bytes(SecretBytes::from_bytes(vec![7; 32]).unwrap())
                .unwrap();
        let object = TransferObjectRef {
            domain: "system.local_file_manager".into(),
            object_id: "chosen-target".into(),
            version: "prepared".into(),
            binding_generation: 1,
        };
        let descriptor = UnifiedTransferDescriptor {
            identity: UnifiedTransferIdentity {
                protocol_version: 1,
                source_id: "source".into(),
                transfer_id: "task".into(),
                idempotency_key: "op".into(),
            },
            direction: TransferDirection::Download,
            source: TransferObjectRef {
                domain: "pixel.appearance".into(),
                object_id: "asset".into(),
                version: "original".into(),
                binding_generation: 1,
            },
            sink: object.clone(),
            total_bytes: 1,
            chunk_bytes: 1,
            checksum_algorithm: TransferChecksumAlgorithm::Sha256,
            expected_sha256: None,
        };
        (
            key,
            TransferReceivedStreamClaims {
                protocol_version: 1,
                descriptor,
                context: AuthenticatedTransferContext {
                    source_id: "source".into(),
                    actor: TransferActor::ServerMember {
                        member_id: "member".into(),
                        device_id: "device".into(),
                    },
                    session_binding: "session".into(),
                    connection_epoch: 1,
                },
                ticket_id: "qualification".into(),
                receiver: TransferReceiverIntent {
                    preparation_id: "actual-prepare".into(),
                    device_id: "device".into(),
                    storage_owner: "actual-native-host".into(),
                    destination: object,
                },
                sha256: "a".repeat(64),
            },
        )
    }
    #[test]
    fn fixed_claim_encoding_and_domain_separation_reject_altered_target_or_device() {
        let (key, claims) = fixture();
        let proof = TransferReceivedStreamProof {
            device_signature: hex(key
                .sign(
                    &domain(TRANSFER_RECEIVED_STREAM_SIGNATURE_DOMAIN).unwrap(),
                    &canonical(&claims).unwrap(),
                )
                .as_bytes()),
            claims: claims.clone(),
        };
        verify_transfer_received_stream(
            &proof,
            &claims.descriptor,
            &claims.context.actor,
            &key.public_key(),
        )
        .unwrap();
        let mut altered = proof.clone();
        altered.claims.receiver.storage_owner = "other-host".into();
        assert_eq!(
            verify_transfer_received_stream(
                &altered,
                &claims.descriptor,
                &claims.context.actor,
                &key.public_key()
            ),
            Err(BinaryDataError::Unauthorized)
        );
        let other =
            SigningKeyHandle::from_secret_bytes(SecretBytes::from_bytes(vec![8; 32]).unwrap())
                .unwrap();
        assert_eq!(
            verify_transfer_received_stream(
                &proof,
                &claims.descriptor,
                &claims.context.actor,
                &other.public_key()
            ),
            Err(BinaryDataError::Unauthorized)
        );
        assert_eq!(
            verify(
                &key.public_key(),
                TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN,
                &proof.claims,
                &proof.device_signature
            ),
            Err(BinaryDataError::Unauthorized)
        );
        let reordered: TransferReceivedStreamClaims =
            serde_json::from_value(serde_json::to_value(&claims).unwrap()).unwrap();
        assert_eq!(canonical(&reordered).unwrap(), canonical(&claims).unwrap());
    }
    #[test]
    fn completion_proof_freezes_original_acceptance_and_real_receipt() {
        let (key, claims) = fixture();
        let accepted = TransferReceiverCommitAcceptance {
            claims: claims.clone(),
            accepted_revision: 2,
            accepted_at_unix_ms: 100,
        };
        let mut object = claims.descriptor.sink.clone();
        object.version = "actually-published".into();
        let receipt = TransferCommitReceipt {
            identity: claims.descriptor.identity.clone(),
            status: TransferCommitStatus::Committed,
            object,
            storage_owner: claims.receiver.storage_owner.clone(),
            actor: claims.context.actor.clone(),
            size_bytes: 1,
            sha256: claims.sha256.clone(),
            receipt_id: "domain-effect".into(),
        };
        let claims = TransferReceiverReceiptClaims {
            protocol_version: 1,
            acceptance: accepted,
            receipt,
        };
        let proof = TransferSignedReceiverReceipt {
            device_signature: hex(key
                .sign(
                    &domain(TRANSFER_DOWNLOAD_RECEIPT_SIGNATURE_DOMAIN).unwrap(),
                    &canonical(&claims).unwrap(),
                )
                .as_bytes()),
            claims,
        };
        verify_transfer_receiver_receipt(
            &proof,
            &proof.claims.acceptance.claims.descriptor,
            &proof.claims.receipt.actor,
            &key.public_key(),
        )
        .unwrap();
        let mut altered = proof.clone();
        altered.claims.acceptance.accepted_revision += 1;
        assert_eq!(
            verify_transfer_receiver_receipt(
                &altered,
                &proof.claims.acceptance.claims.descriptor,
                &proof.claims.receipt.actor,
                &key.public_key()
            ),
            Err(BinaryDataError::Unauthorized)
        );
        let mut wrong_owner = proof.clone();
        wrong_owner.claims.receipt.storage_owner = "wire-fake-owner".into();
        assert_eq!(
            verify_transfer_receiver_receipt(
                &wrong_owner,
                &proof.claims.acceptance.claims.descriptor,
                &proof.claims.receipt.actor,
                &key.public_key()
            ),
            Err(BinaryDataError::InvalidRequest)
        );
    }
}
