//! Synthetic invitations, original encoder and actual Host/current/root verification; no network.
use super::*;
use yichen_contracts::{ServerLicense, ServerLicenseClaims, WorkspaceInvitation, WorkspaceInvitationEnvelope,
    SERVER_LICENSE_SCHEMA_VERSION, SERVER_REGISTRATION_PATH, WORKSPACE_INVITATION_SCHEMA_VERSION};

fn trusted(invitation: &workspace_proof::Invitation) -> WorkspaceInvitation {
    WorkspaceInvitation::TrustedDevice {
        invitation: serde_json::from_slice(&serde_json::to_vec(invitation).unwrap()).unwrap(),
    }
}

fn code(invitation: &workspace_proof::Invitation) -> String {
    yichen_interconnect::encode_invitation_code(&trusted(invitation)).unwrap()
}

fn input(invitation: &workspace_proof::Invitation, code: String) -> Value {
    json!({"invitation_code": code, "expected_device_id": invitation.claims.host_device_id,
        "expected_workspace_id": invitation.claims.workspace_id})
}

fn verify(fixture: &mut Fixture, snapshot: &Value, peer: Value) -> Result<Value> {
    let request: Request = serde_json::from_value(json!({"op": "workspace_verify_peer",
        "current": {"generation": snapshot["generation"], "auth_session_id": snapshot["auth_session_id"],
            "formal_person_id": snapshot["formal_person_id"], "workspace_database_key": snapshot["workspace_database_key"]},
        "peer": peer})).unwrap();
    fixture.host.dispatch(request, None)
}

fn resign(invitation: &mut workspace_proof::Invitation, device: &RegisteredDevice) {
    invitation.host_device_signature = hex(device.sign_device(&SignatureDomain::new("workspace.deviceinvite").unwrap(),
        &serde_json::to_vec(&invitation.claims).unwrap()).as_bytes());
}

fn descriptor(invitation: &workspace_proof::Invitation, device: &RegisteredDevice) -> workspace_proof::Descriptor {
    #[derive(serde::Serialize)]
    struct Stable<'a> { schema_version: u16, person_id: &'a str, owner_device_id: &'a str,
        owner_device_public_key: &'a str, workspace_id: &'a str }
    let public_key = hex(device.license().device_public_key().as_bytes());
    let c = &invitation.claims;
    let stable = Stable { schema_version: 1, person_id: &c.host_person_id, owner_device_id: &c.host_device_id,
        owner_device_public_key: &public_key, workspace_id: &c.workspace_id };
    let mut digest = Sha256::new();
    digest.update(b"yichen.personal-descriptor-id.v1\0");
    digest.update(serde_json::to_vec(&stable).unwrap());
    let claims = workspace_proof::DescriptorClaims { schema_version: 1, descriptor_id: hex(&digest.finalize()),
        person_id: c.host_person_id.clone(), owner_device_id: c.host_device_id.clone(), owner_device_public_key: public_key,
        workspace_id: c.workspace_id.clone(), display_name: c.display_name.clone(),
        tls_certificate_der_base64: c.tls_certificate_der_base64.clone(), tls_certificate_sha256: c.tls_certificate_sha256.clone(),
        candidate_addresses: c.candidate_addresses.clone(), revision: 1, updated_at_unix_ms: now_ms().unwrap() - 1 };
    let owner_device_signature = hex(device.sign_device(&SignatureDomain::new("workspace.personaldescriptor").unwrap(),
        &serde_json::to_vec(&claims).unwrap()).as_bytes());
    workspace_proof::Descriptor { claims, owner_device_signature }
}

// Only negative fixtures bypass the encoder, which correctly refuses malformed/signature-invalid values.
fn negative_code(bytes: &[u8]) -> String {
    format!("yichen1.{}", workspace_proof::encode_base64url(bytes))
}

#[test]
fn workspace_invitation_code_original_encoder_preserves_typed_root_scope_time_descriptor_and_pin() {
    let mut fixture = Fixture::new();
    let snapshot = fixture.ready();
    let (invitation, remote) = workspace_peer(&fixture);
    let original_code = code(&invitation);
    let coded = verify(&mut fixture, &snapshot, input(&invitation, original_code.clone())).unwrap();
    let typed = fixture.host.dispatch(Request::WorkspaceVerifyPeer { current: workspace_current(&snapshot),
        peer: workspace_input(invitation.clone()) }, None).unwrap();
    for field in ["client_version", "native_generation", "person_id", "device_id", "device_public_key", "workspace_id",
        "source_device_id", "source_workspace_id", "expected_name", "tls_certificate_der_base64", "tls_certificate_sha256", "label", "descriptor_revision"] {
        assert_eq!(coded[field], typed[field], "typed/code projection differs at {field}");
    }
    for (field, value) in [("expected_device_id", "0".repeat(32)), ("expected_workspace_id", "different-source".into())] {
        let mut peer = input(&invitation, original_code.clone());
        peer[field] = json!(value);
        assert_eq!(verify(&mut fixture, &snapshot, peer).unwrap_err(), "workspace.peer_binding_mismatch");
    }
    let mut stale = snapshot.clone();
    stale["generation"] = json!(snapshot["generation"].as_u64().unwrap() + 1);
    assert_eq!(verify(&mut fixture, &stale, input(&invitation, original_code.clone())).unwrap_err(), "identity.authenticated_scope_mismatch");
    let mut foreign = Fixture::new();
    let foreign_snapshot = foreign.ready();
    assert_eq!(verify(&mut foreign, &foreign_snapshot, input(&invitation, original_code)).unwrap_err(), "workspace.peer_root_mismatch");

    let now = now_ms().unwrap();
    let mut expired = invitation.clone();
    expired.claims.issued_at_unix_ms = now - 2_000;
    expired.claims.expires_at_unix_ms = now - 1_000;
    resign(&mut expired, &remote);
    assert_eq!(verify(&mut fixture, &snapshot, input(&expired, code(&expired))).unwrap_err(), "workspace.invitation_expired");
    let mut future = invitation.clone();
    future.claims.issued_at_unix_ms = now + 60_000;
    future.claims.expires_at_unix_ms = now + 120_000;
    resign(&mut future, &remote);
    assert_eq!(verify(&mut fixture, &snapshot, input(&future, code(&future))).unwrap_err(), "workspace.invitation_expired");

    let signed_descriptor = descriptor(&expired, &remote);
    let mut peer = input(&expired, code(&expired));
    peer["workspace_descriptor"] = serde_json::to_value(&signed_descriptor).unwrap();
    assert_eq!(verify(&mut fixture, &snapshot, peer.clone()).unwrap()["descriptor_revision"], 1);
    peer["workspace_descriptor"]["claims"]["display_name"] = json!("Unsigned descriptor change");
    assert_eq!(verify(&mut fixture, &snapshot, peer).unwrap_err(), "workspace.peer_signature_invalid");
    let mut rotated = signed_descriptor;
    let other_certificate = [0x30u8; 33];
    rotated.claims.tls_certificate_der_base64 = workspace_proof::encode_base64url(&other_certificate);
    rotated.claims.tls_certificate_sha256 = hex(&Sha256::digest(other_certificate));
    rotated.owner_device_signature = hex(remote.sign_device(&SignatureDomain::new("workspace.personaldescriptor").unwrap(),
        &serde_json::to_vec(&rotated.claims).unwrap()).as_bytes());
    let mut peer = input(&expired, code(&expired));
    peer["workspace_descriptor"] = serde_json::to_value(rotated).unwrap();
    assert_eq!(verify(&mut fixture, &snapshot, peer).unwrap_err(), "workspace.peer_certificate_rotation_required");
    let mut bad_fingerprint = invitation.clone();
    bad_fingerprint.claims.tls_certificate_sha256 = "1".repeat(64);
    assert_ne!(bad_fingerprint.claims.tls_certificate_sha256, invitation.claims.tls_certificate_sha256);
    resign(&mut bad_fingerprint, &remote);
    assert_eq!(verify(&mut fixture, &snapshot, input(&bad_fingerprint, code(&bad_fingerprint))).unwrap_err(), "workspace.peer_certificate_invalid");
}

#[test]
fn workspace_invitation_code_rejects_noncanonical_unknown_signature_conflict_and_oversize() {
    let mut fixture = Fixture::new();
    let snapshot = fixture.ready();
    let (invitation, remote) = workspace_peer(&fixture);
    let original_code = code(&invitation);
    let envelope = WorkspaceInvitationEnvelope { schema_version: WORKSPACE_INVITATION_SCHEMA_VERSION, invitation: trusted(&invitation) };
    let mut malformed = vec![format!(" {original_code}"), format!("{original_code}="), "yichen1.".into(),
        format!("yichen1.{}", "A".repeat(160 * 1024)), negative_code(&serde_json::to_vec_pretty(&envelope).unwrap())];
    for path in ["envelope", "kind", "claims"] {
        let mut unknown = serde_json::to_value(&envelope).unwrap();
        match path {
            "envelope" => unknown["unexpected"] = json!(true),
            "kind" => unknown["invitation"]["unexpected"] = json!(true),
            _ => unknown["invitation"]["invitation"]["claims"]["unexpected"] = json!(true),
        }
        malformed.push(negative_code(&serde_json::to_vec(&unknown).unwrap()));
    }
    for signature_change in [false, true] {
        let mut changed = invitation.clone();
        if signature_change {
            changed.host_device_signature = "1".repeat(128);
            assert_ne!(changed.host_device_signature, invitation.host_device_signature);
        }
        else { changed.claims.display_name = "Unsigned invitation change".into(); }
        let changed_envelope = WorkspaceInvitationEnvelope { schema_version: WORKSPACE_INVITATION_SCHEMA_VERSION, invitation: trusted(&changed) };
        let bad_code = negative_code(&serde_json::to_vec(&changed_envelope).unwrap());
        assert_eq!(yichen_interconnect::decode_invitation_code(&bad_code).unwrap_err().kind(),
            yichen_interconnect::InvitationErrorKind::InvalidDeviceSignature);
        assert_eq!(fixture.host.dispatch(Request::WorkspaceVerifyPeer { current: workspace_current(&snapshot),
            peer: workspace_input(changed) }, None).unwrap_err(), "workspace.peer_signature_invalid");
        malformed.push(bad_code);
    }
    for invalid in malformed {
        let mut peer = input(&invitation, invalid);
        // A valid descriptor must not let a rejected code fall back to another admission path.
        peer["workspace_descriptor"] = serde_json::to_value(descriptor(&invitation, &remote)).unwrap();
        assert_eq!(verify(&mut fixture, &snapshot, peer).unwrap_err(), "workspace.peer_invalid");
    }
    let mut mixed = input(&invitation, original_code.clone());
    mixed["invitation"] = serde_json::to_value(&invitation).unwrap();
    assert_eq!(verify(&mut fixture, &snapshot, mixed).unwrap_err(), "workspace.peer_invalid");
    let mut unknown_peer = input(&invitation, original_code);
    unknown_peer["unexpected"] = json!(true);
    assert!(serde_json::from_value::<workspace_proof::PeerInput>(unknown_peer).is_err());
    assert!(serde_json::from_value::<workspace_proof::PeerInput>(json!({"invitation_code": 1})).is_err());
}

#[test]
fn workspace_invitation_code_rejects_original_encoder_server_and_personal_device_link_without_downgrade() {
    let mut fixture = Fixture::new();
    let snapshot = fixture.ready();
    let (invitation, remote) = workspace_peer(&fixture);
    let now = now_ms().unwrap();
    let tls = yichen_interconnect::generate_tls_identity(remote.license().device_id().as_str()).unwrap();
    let personal_link = yichen_interconnect::create_personal_device_link_invitation(&fixture.host.authenticated().unwrap().root_identity,
        &remote, "source-workspace", "Synthetic source", vec!["https://127.0.0.1:28450".into()], &tls, now - 1_000, now + 60_000).unwrap();
    let link = WorkspaceInvitation::PersonalDeviceLink { invitation: personal_link };
    let server_id = "0123456789abcdef0123456789abcdef";
    let server_tls = yichen_interconnect::generate_tls_identity(server_id).unwrap();
    let signing = IdentityCrypto::new().generate_signing_key().unwrap();
    let claims = ServerLicenseClaims { schema_version: SERVER_LICENSE_SCHEMA_VERSION, server_id: server_id.into(),
        workspace_id: "fedcba9876543210fedcba9876543210".into(), display_name: "Synthetic server".into(), server_public_key: hex(signing.public_key().as_bytes()),
        tls_server_name: server_tls.server_name().into(), tls_certificate_der_base64: workspace_proof::encode_base64url(server_tls.certificate_der()),
        tls_certificate_sha256: server_tls.fingerprint().as_str().into(), candidate_addresses: vec!["https://127.0.0.1:28451".into()],
        registration_path: SERVER_REGISTRATION_PATH.into(), created_at_unix_ms: now - 1_000, expires_at_unix_ms: Some(now + 60_000) };
    let signature = hex(signing.sign(&SignatureDomain::new("server.license").unwrap(), &serde_json::to_vec(&claims).unwrap()).as_bytes());
    let server = WorkspaceInvitation::Server { server_license: ServerLicense { claims, signature } };
    for unsupported in [link, server] {
        let encoded = yichen_interconnect::encode_invitation_code(&unsupported).unwrap();
        assert!(yichen_interconnect::decode_invitation_code(&encoded).is_ok(), "fixture must pass the original decoder first");
        let mut peer = input(&invitation, encoded);
        peer["workspace_descriptor"] = serde_json::to_value(descriptor(&invitation, &remote)).unwrap();
        assert_eq!(verify(&mut fixture, &snapshot, peer).unwrap_err(), "workspace.peer_invalid");
    }
}
