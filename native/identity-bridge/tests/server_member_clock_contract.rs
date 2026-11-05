//! Synthetic receipt-time fixtures against the actual shared public verifier.
//! Android's private TLS response gates are source contracts only: no native
//! authentication, device clock, or production root cause is established here.

use serde_json::Value;
use yichen_contracts::*;
use yichen_interconnect::client::{
    MemberAuthenticationInput, MemberAuthenticationPort, authenticate_member_with,
    SERVER_CLIENT_CLOCK_SKEW_MS, capability_request, member_hello,
    server_timestamp_within_clock_tolerance, verify_member_card, verify_server_authentication,
};
use yichen_interconnect::{RemoteChallengeService, decode_invitation_code};

const GOLDEN: &str = include_str!(
    "../shared-transfer/yichen-interconnect/src/client/fixtures/legacy_host_member_card.json"
);
const ANDROID_SOURCE: &str = include_str!("../src/server_member_abi.rs");
const SHARED_AUTH_SOURCE: &str = include_str!(
    "../shared-transfer/yichen-interconnect/src/client/member_auth.rs"
);

fn golden() -> (ServerMemberCard, ServerLicense) {
    let value: Value = serde_json::from_str(GOLDEN).expect("existing signed public fixture");
    let card = serde_json::from_value(value["member_card"].clone()).expect("original typed card");
    let WorkspaceInvitation::Server { server_license } = decode_invitation_code(
        value["invitation_code"].as_str().expect("original invitation"),
    ).expect("actual invitation decoder/signature") else {
        panic!("existing server fixture");
    };
    (card, server_license)
}

fn authentication(card: &ServerMemberCard, created: u64) -> RemoteAuthenticationResult {
    let result = RemoteAuthenticationResult {
        session: RemoteAuthenticatedSession {
            schema_version: REMOTE_AUTH_SESSION_SCHEMA_VERSION,
            session_id: "1".repeat(32),
            kind: RemoteAuthenticatedSessionKind::ServerMember,
            server_id: Some(card.claims.server_id.clone()),
            workspace_id: card.claims.workspace_id.clone(),
            person_id: card.claims.person_id.clone(),
            device_id: card.claims.allowed_devices[0].device_id.clone(),
            member_id: Some(card.claims.member_id.clone()),
            granted_capabilities: vec!["forum.read".to_owned()],
            policy_generation: card.claims.policy_generation,
            created_at_unix_ms: created,
            idle_expires_at_unix_ms: (created + 900_000).min(card.claims.expires_at_unix_ms),
            expires_at_unix_ms: card.claims.expires_at_unix_ms,
        },
        workspace_page: WorkspacePageDeclaration {
            schema_version: WORKSPACE_PAGE_SCHEMA_VERSION,
            workspace_id: card.claims.workspace_id.clone(),
            display_name: "Synthetic clock-only host".to_owned(),
            public_description: None,
            kind: WorkspaceEntryKind::Server,
            fixed_modules: vec![], components: vec![], channels: vec![], missing_components: vec![],
        },
        member_card: Some(card.clone()),
        account_grant: None,
        member_role_id: Some("member".to_owned()),
        member_role_display_name: Some("Synthetic member".to_owned()),
        personal_trust_bundle: None,
    };
    result.validate().expect("actual bounded session/result contract, not only a DTO shape");
    result
}

#[test]
fn actual_shared_verifier_bounds_future_session_creation_at_exactly_120_seconds() {
    let (card, license) = golden();
    let signed_claims = serde_json::to_vec(&card.claims).unwrap();
    let signature = card.signature.clone();
    let receipt_now = card.claims.issued_at_unix_ms + 60_000;
    verify_member_card(&card, &license.claims.server_public_key).expect("original signed claims");

    for (session_delta_ms, expected) in [
        (0, Ok(())), (1_600, Ok(())), (120_000, Ok(())),
        (120_001, Err("remote.session_expired")),
    ] {
        let result = authentication(&card, receipt_now + session_delta_ms);
        assert_eq!(verify_server_authentication(&license, &result, receipt_now), expected);
        let after = result.member_card.as_ref().unwrap();
        assert_eq!(serde_json::to_vec(&after.claims).unwrap(), signed_claims);
        assert_eq!(after.signature, signature);
        verify_member_card(after, &license.claims.server_public_key).expect("same signature after verification");
    }
    // This executes the shared runtime verifier, not Android's private TLS closure.
}

#[test]
fn actual_shared_verifier_bounds_future_card_issuance_and_keeps_card_expiry_strict() {
    let (card, license) = golden();
    let original = serde_json::to_vec(&card).unwrap();
    let issued = card.claims.issued_at_unix_ms;
    let expires = card.claims.expires_at_unix_ms;
    for (now, expected) in [
        (issued - 120_001, Err("remote.member_card_binding_invalid")),
        (issued - 120_000, Ok(())),
        (issued - 1_600, Ok(())),
        (issued - 1, Ok(())),
        (issued, Ok(())),
        (expires - 1, Ok(())),
        (expires, Err("remote.member_card_binding_invalid")),
    ] {
        let result = authentication(&card, now.min(expires - 1));
        assert_eq!(verify_server_authentication(&license, &result, now), expected);
        assert_eq!(serde_json::to_vec(result.member_card.as_ref().unwrap()).unwrap(), original);
    }
    verify_member_card(&card, &license.claims.server_public_key).expect("never rewrote or resigned the card");
}

#[test]
fn actual_shared_timestamp_helper_handles_zero_past_and_u64_boundaries_without_overflow() {
    assert_eq!(SERVER_CLIENT_CLOCK_SKEW_MS, 120_000);
    for (timestamp, now, expected) in [
        (0, 0, true), (0, 1, true), (1, 0, true),
        (120_000, 0, true), (120_001, 0, false),
        (u64::MAX, u64::MAX, true), (u64::MAX - 1, u64::MAX, true),
        (u64::MAX, u64::MAX - 120_000, true),
        (u64::MAX, u64::MAX - 120_001, false),
    ] {
        assert_eq!(server_timestamp_within_clock_tolerance(timestamp, now), expected);
    }
    // The helper is not a structural validator: the original typed gate still rejects zero creation.
    let (card, _) = golden();
    let mut result = authentication(&card, card.claims.issued_at_unix_ms);
    result.session.created_at_unix_ms = 0;
    assert!(result.validate().is_err());
}

#[test]
fn actual_shared_runtime_keeps_session_absolute_idle_and_card_expiry_independent() {
    let (card, license) = golden();
    let original = serde_json::to_vec(&card).unwrap();
    let now = card.claims.issued_at_unix_ms + 60_000;
    for absolute in [false, true] {
        let mut result = authentication(&card, card.claims.issued_at_unix_ms);
        result.session.idle_expires_at_unix_ms = now;
        if absolute { result.session.expires_at_unix_ms = now; }
        result.validate().expect("expired-at-receipt is still a well-formed session");
        assert!(card.claims.expires_at_unix_ms > now);
        assert_eq!(verify_server_authentication(&license, &result, now - 1), Ok(()));
        assert_eq!(verify_server_authentication(&license, &result, now), Err("remote.session_expired"));
        assert_eq!(serde_json::to_vec(result.member_card.as_ref().unwrap()).unwrap(), original);
    }
    let expires = card.claims.expires_at_unix_ms;
    let mut result = authentication(&card, expires - 1);
    result.session.idle_expires_at_unix_ms = expires + 1_000;
    result.session.expires_at_unix_ms = expires + 2_000;
    result.validate().expect("session live beyond the independently expiring signed card");
    assert_eq!(verify_server_authentication(&license, &result, expires - 1), Ok(()));
    assert_eq!(verify_server_authentication(&license, &result, expires), Err("remote.member_card_binding_invalid"));
    assert_eq!(serde_json::to_vec(result.member_card.as_ref().unwrap()).unwrap(), original);
}

#[test]
fn actual_shared_future_tolerance_does_not_relax_signature_identity_or_source_binding() {
    let (card, license) = golden();
    let receipt_now = card.claims.issued_at_unix_ms + 60_000;
    let result = authentication(&card, receipt_now + 120_000);
    let original_card = serde_json::to_vec(&card).unwrap();
    assert_eq!(verify_server_authentication(&license, &result, receipt_now), Ok(()));
    let mut invalid = Vec::new();
    let mut wrong = result.clone();
    wrong.session.server_id = Some("clock-forbidden-server".to_owned());
    invalid.push((wrong, "remote.authentication_binding_invalid"));
    let mut wrong = result.clone();
    wrong.session.workspace_id = "clock-forbidden-workspace".to_owned();
    invalid.push((wrong, "remote.authentication_binding_invalid"));
    let mut wrong = result.clone();
    wrong.session.kind = RemoteAuthenticatedSessionKind::TrustedDevice;
    invalid.push((wrong, "remote.authentication_binding_invalid"));
    let mut wrong = result.clone();
    wrong.session.person_id = "clock-forbidden-person".to_owned();
    invalid.push((wrong, "remote.member_card_binding_invalid"));
    let mut wrong = result.clone();
    wrong.session.device_id = "clock-forbidden-device".to_owned();
    invalid.push((wrong, "remote.member_card_binding_invalid"));
    let mut wrong = result.clone();
    wrong.session.member_id = Some("clock-forbidden-member".to_owned());
    invalid.push((wrong, "remote.member_card_binding_invalid"));
    let mut wrong = result.clone();
    wrong.session.policy_generation += 1;
    invalid.push((wrong, "remote.member_card_binding_invalid"));
    for (wrong, expected) in invalid {
        assert_eq!(verify_server_authentication(&license, &wrong, receipt_now), Err(expected));
    }
    let mut wrong = result.clone();
    wrong.member_card.as_mut().unwrap().claims.person_id = "clock-forbidden-person".to_owned();
    assert_eq!(verify_server_authentication(&license, &wrong, receipt_now), Err("remote.member_card_invalid"));
    let mut wrong = result.clone();
    let signature = &mut wrong.member_card.as_mut().unwrap().signature;
    let replacement = if signature.starts_with('0') { "1" } else { "0" };
    signature.replace_range(0..1, replacement);
    assert_eq!(verify_server_authentication(&license, &wrong, receipt_now), Err("remote.member_card_invalid"));
    assert_eq!(serde_json::to_vec(result.member_card.as_ref().unwrap()).unwrap(), original_card);
    verify_member_card(&card, &license.claims.server_public_key).expect("original signed fixture remains unchanged");
}

#[test]
fn actual_shared_capability_gate_keeps_permissions_after_tolerated_future_creation() {
    let (card, license) = golden();
    let receipt_now = card.claims.issued_at_unix_ms + 60_000;
    let result = authentication(&card, receipt_now + 120_000);
    assert_eq!(verify_server_authentication(&license, &result, receipt_now), Ok(()));
    let original = serde_json::to_vec(&result).unwrap();
    let request = WorkspaceRemoteCapabilityInvokeRequest {
        workspace_id: card.claims.workspace_id.clone(), content_id: "server.conversation".to_owned(),
        action: "conversation.messages_list".to_owned(), effect: RemoteRequestEffect::ReadOnly,
        idempotency_key: None, arguments: serde_json::json!({}),
    };
    assert!(matches!(capability_request(&request, &result.session, "conversation.read", receipt_now),
        Err("remote.capability_forbidden")));
    assert_eq!(result.session.granted_capabilities, vec!["forum.read".to_owned()]);
    assert_eq!(serde_json::to_vec(&result).unwrap(), original);
}

struct ForwardingOnlyPort(RemoteChallengeProof);

impl MemberAuthenticationPort for ForwardingOnlyPort {
    fn check_current(&self, person: &str, device: &str) -> Result<(), &'static str> {
        assert_eq!(person, self.0.person_id);
        assert_eq!(device, self.0.device_id);
        Ok(())
    }

    fn challenge_proof(&self, hello: &RemoteHandshakeHello, challenge: &RemoteHandshakeChallenge)
        -> Result<RemoteChallengeProof, &'static str> {
        assert_eq!(hello.handshake_id, self.0.handshake_id);
        assert_eq!(challenge.challenge_id, self.0.challenge_id);
        Ok(self.0.clone())
    }

    fn persist_grant(&self, _: &str, _: &ServerAccountGrant) -> Result<(), &'static str> {
        panic!("forwarding-only fixture stops before any authentication result or grant");
    }
}

#[test]
fn actual_shared_handshake_forwards_signed_at_unchanged_without_claiming_server_verification() {
    let (card, license) = golden();
    let signed_at = card.claims.issued_at_unix_ms + 60_000;
    let hello = member_hello(&card.claims.person_id, &card.claims.allowed_devices[0].device_id,
        &card.claims.workspace_id, vec!["forum.read".to_owned()], signed_at).unwrap();
    let challenge = RemoteChallengeService::new().issue(&hello, &card.claims.server_id,
        &card.claims.workspace_id, signed_at, 30_000).unwrap();
    // This proof is intentionally not a cryptographic acceptance fixture. The
    // actual client only forwards it; the callback stops before server checks.
    let port = ForwardingOnlyPort(RemoteChallengeProof {
        handshake_id: hello.handshake_id.clone(), challenge_id: challenge.challenge_id.clone(),
        person_id: hello.person_id.clone(), device_id: hello.device_id.clone(),
        signature: "1".repeat(128), signed_at_unix_ms: signed_at,
    });
    port.0.validate().expect("actual proof structural contract");
    let original = serde_json::to_vec(&port.0).unwrap();
    let input = MemberAuthenticationInput {
        hello, server_license: license, device_license_base64: "synthetic-forwarding-only".to_owned(),
        member_card: None, join_password: None, account_auth: None,
    };
    let mut calls = 0;
    let mut forwarded = None;
    let error = authenticate_member_with(input, &port, |request| {
        calls += 1;
        match request {
            RemoteWireRequest::AuthenticationBegin { .. } =>
                Ok(RemoteWireResponse::Challenge { challenge: Box::new(challenge.clone()) }),
            RemoteWireRequest::AuthenticationComplete { completion } => {
                assert_eq!(completion.proof.signed_at_unix_ms, signed_at);
                forwarded = Some(serde_json::to_vec(&completion.proof).unwrap());
                Err("clock.fixture_stopped_before_response_verification".into())
            }
            _ => panic!("only the two original handshake requests belong to this fixture"),
        }
    }).unwrap_err();
    assert_eq!(error.code(), "clock.fixture_stopped_before_response_verification");
    assert_eq!(calls, 2);
    assert_eq!(forwarded, Some(original));
}

fn source_between<'a>(source: &'a str, start: &str, end: &str) -> &'a str {
    source.split_once(start).expect("current production source start").1
        .split_once(end).expect("current production source end").0
}

#[test]
fn android_private_adapter_uses_shared_tolerance_and_keeps_key_fences_source_contract_only() {
    let auth = source_between(ANDROID_SOURCE, "fn authenticate_inner(", "fn session_view(");
    assert!(auth.contains("let mut state=owner.state.lock().map_err(|_|STALE)?.clone();"),
        "authentication must validate its owned snapshot without holding the main state lock across I/O");
    let response = source_between(auth,
        "if let RemoteWireResponse::AuthenticationResult {result} = &response {",
        "if let RemoteWireResponse::MembershipPending");
    for duplicate in ["result.session.created_at_unix_ms", "result.session.expires_at_unix_ms",
        "result.session.idle_expires_at_unix_ms"] {
        assert!(!response.contains(duplicate), "shared pre-grant verifier owns this time boundary: {duplicate}");
    }
    assert!(response.contains("device.device_id == owner.scope.device_id && device.device_public_key == owner.scope.device_public_key"));
    assert!(response.contains("return Err(\"remote.member_card_binding_invalid\".into());"));
    assert!(auth.find("let response = exchange(&mut connection, request)?;").unwrap()
        < auth.find("if !result.member_card.as_ref().is_some_and").unwrap());
    assert!(auth.find("if !result.member_card.as_ref().is_some_and").unwrap()
        < auth.find("let mut auth = result.map_err").unwrap());

    let post_shared = auth.split_once("let mut auth = result.map_err").unwrap().1;
    for predicate in ["!server_timestamp_within_clock_tolerance(auth.session.created_at_unix_ms, now)",
        "auth.session.expires_at_unix_ms <= now", "auth.session.idle_expires_at_unix_ms <= now"] {
        assert!(post_shared.contains(predicate), "Android post-shared source contract changed: {predicate}");
    }
    assert!(post_shared.contains("let now = unix_time_ms()?;"));
    assert!(post_shared.contains("return Err(\"remote.authentication_expired\");"));
    let time_gate = post_shared.find("if !server_timestamp_within_clock_tolerance(")
        .expect("post-shared authentication keeps the shared clock-tolerance gate");
    let card_gate = post_shared.find("validate_card(&owner.scope,&state)?;")
        .expect("post-shared authentication validates the owned snapshot's original card/key binding");
    let metadata_commit = post_shared.find("save_metadata(owner, &state)?;")
        .expect("validated snapshot still precedes protected local metadata publication");
    assert!(time_gate < card_gate && card_gate < metadata_commit);

    let card_check = source_between(ANDROID_SOURCE, "fn validate_card(", "fn authenticate(");
    assert!(card_check.contains("!server_timestamp_within_clock_tolerance(card.claims.issued_at_unix_ms, now)"));
    assert!(card_check.contains("card.claims.expires_at_unix_ms <= now"));
    assert!(card_check.contains("d.device_id == scope.device_id && d.device_public_key == scope.device_public_key"));
    assert!(card_check.find("verify_member_card(").unwrap()
        < card_check.find("!server_timestamp_within_clock_tolerance(").unwrap());
    assert_eq!(ANDROID_SOURCE.matches("server_timestamp_within_clock_tolerance(").count(), 2);
    assert!(!ANDROID_SOURCE.contains("120_000") && !ANDROID_SOURCE.contains("saturating_sub"));
    assert!(SHARED_AUTH_SOURCE.find("let response = call(RemoteWireRequest::AuthenticationComplete").unwrap()
        < SHARED_AUTH_SOURCE.find("verify_server_authentication(&server_license, &result, unix_time_ms()?)?").unwrap());
    assert!(SHARED_AUTH_SOURCE.find("verify_server_authentication(&server_license, &result, unix_time_ms()?)?").unwrap()
        < SHARED_AUTH_SOURCE.find("port.persist_grant(&expected_workspace, grant)?;").unwrap());
    let session = source_between(ANDROID_SOURCE, "fn session_view(", "fn password(");
    assert!(session.contains("verify_server_authentication(&state.license, auth, unix_time_ms()?)?;"));
    assert!(session.contains("auth.session.expires_at_unix_ms <= now || auth.session.idle_expires_at_unix_ms <= now"));
    // Only public helpers/verifiers were executed above; the private TLS closure and wall clock were not.
}
