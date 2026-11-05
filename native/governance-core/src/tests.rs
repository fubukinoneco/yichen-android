use serde_json::{Value, json};

use crate::engine::*;
use crate::original::*;
use crate::{XingshiFormalError, XingshiFormalErrorKind};

// Test-only repository. Actual SQLite/identity/signature contracts are tested through the DLL.
struct MemoryRepository {
    proposal: GovernanceProposalRecord,
    original: Option<GovernanceProposalRecord>,
    revision: u64,
    commits: usize,
}

impl Repository for MemoryRepository {
    fn call(&mut self, request: &RepositoryRequest<'_>) -> Result<Value, XingshiFormalError> {
        match request {
            RepositoryRequest::Begin => { self.original = Some(self.proposal.clone()); Ok(Value::Null) }
            RepositoryRequest::Commit => { self.original = None; self.commits += 1; Ok(Value::Null) }
            RepositoryRequest::Rollback => {
                if let Some(proposal) = self.original.take() { self.proposal = proposal; }
                Ok(Value::Null)
            }
            RepositoryRequest::Snapshot => Ok(json!({
                "root":{"workspace_id":"workspace","formal_person_id":"formal",
                    "native_principal_id":"native","person_id":"PID_ACTUAL"},
                "governance_revision":self.revision,"beichen_core_enabled":false,
                "actor_account_person_id":"PID_ACTUAL","members":[],
            })),
            RepositoryRequest::Get { .. } => Ok(serde_json::to_value(&self.proposal).unwrap()),
            RepositoryRequest::ContentOwnerAvailable => Ok(json!(true)),
            RepositoryRequest::SetState { expected, state, .. } => {
                if self.proposal.state != *expected { return Ok(json!(0)); }
                self.proposal.state = *state;
                Ok(json!(1))
            }
            _ => Err(crate::repository_failure(1)),
        }
    }
}

fn proposal(state: GovernanceProposalState, deadline: u64) -> GovernanceProposalRecord {
    GovernanceProposalRecord {
        proposal_id:"GVP_test".into(),kind:GovernanceProposalKind::PersonaUpdate,
        target_person_id:None,target_identity_person_id:None,desired_beichen_core_enabled:None,
        removal_destination_group_id:None,reason:"test".into(),candidate_ref:"governance/candidates/test.json".into(),
        candidate_sha256:"a".repeat(64),candidate_byte_length:1,base_revision:"b".repeat(64),
        governance_revision:1,vote_rule:GovernanceVoteRule::StrictTwoThirds,required_approvals:Some(1),
        state,created_at_unix_ms:1,deadline_at_unix_ms:deadline,
        voters:vec![GovernanceVoterSnapshot {principal_kind:"person".into(),principal_id:"PID_ACTUAL".into(),ordinal:0}],
        votes:vec![],
    }
}

fn authority() -> Authority<'static> {
    Authority {binding:AuthenticatedBinding {formal_person_id:"formal".into(),
        native_principal_id:"native".into(),workspace_id:"workspace".into()},
        bound_person_id:None,credentials:None}
}

#[test]
fn strict_two_thirds_uses_the_whole_frozen_denominator() {
    for count in 1..=32 {
        let (rule, required) = proposal_rule(GovernanceProposalKind::PersonaUpdate, count).unwrap();
        assert_eq!(rule, GovernanceVoteRule::StrictTwoThirds);
        assert_eq!(required, Some(2 * count / 3 + 1));
    }
    assert!(snapshot_eligible_status("active").unwrap());
    assert!(!snapshot_eligible_status("pending").unwrap());
    assert!(!snapshot_eligible_status("removed").unwrap());
    assert!(snapshot_eligible_status("revoked").is_err());
}

#[test]
fn caller_verified_or_public_key_is_not_an_authority_input() {
    assert!(serde_json::from_value::<GovernanceRequest>(json!({"op":"get","proposal_id":"GVP_test",
        "verified":true,"public_key":"pretend"})).is_err());
    assert!(serde_json::from_value::<GovernanceRequest>(json!({"op":"cast_vote",
        "receipt":{"verified":true}})).is_err());
}

#[test]
fn approved_expires_and_revision_precedes_expiry() {
    for (revision, expected) in [(1,"expired"),(2,"invalidated")] {
        let mut repository = MemoryRepository {proposal:proposal(GovernanceProposalState::Approved,1),
            original:None,revision,commits:0};
        let value = execute(authority(), &mut repository, GovernanceRequest::Get {proposal_id:"GVP_test".into()}).unwrap();
        assert_eq!(value["state"], expected);
        assert_eq!(repository.commits, 1);
    }
}

#[test]
fn applying_is_an_effect_recovery_fence_not_revision_invalidated() {
    let mut repository = MemoryRepository {proposal:proposal(GovernanceProposalState::Applying,1),
        original:None,revision:5,commits:0};
    let command = execute(authority(), &mut repository, GovernanceRequest::Prepare {proposal_id:"GVP_test".into()}).unwrap();
    assert_eq!(command["governance_revision"],1);
    assert_eq!(repository.proposal.state, GovernanceProposalState::Applying);
}

#[test]
fn invalid_transition_keeps_the_reconciled_expiration_commit() {
    let mut repository = MemoryRepository {proposal:proposal(GovernanceProposalState::Approved,1),
        original:None,revision:1,commits:0};
    let error = execute(authority(), &mut repository, GovernanceRequest::Prepare {proposal_id:"GVP_test".into()}).unwrap_err();
    assert_eq!(error.kind(), XingshiFormalErrorKind::InvalidTransition);
    assert_eq!(repository.proposal.state, GovernanceProposalState::Expired);
    assert_eq!(repository.commits,1);
}

#[test]
fn receipt_id_is_domain_bound_and_legacy_failure_code_is_not_guessed() {
    let first = deterministic_apply_receipt_id("GVP_test", &"a".repeat(64), 1, "applied", &"b".repeat(64));
    assert_ne!(first,deterministic_apply_receipt_id("GVP_test", &"a".repeat(64), 2, "applied", &"b".repeat(64)));
    assert_ne!(first,deterministic_apply_receipt_id("GVP_test", &"a".repeat(64), 1, "failed", &"b".repeat(64)));
    assert!(validate_apply_failure_code(false,None).is_ok());
    assert!(validate_apply_failure_code(true,Some("beichen.governance.content_apply_failed")).is_err());
}

#[test]
fn original_settings_page_boundaries_are_not_loosened() {
    assert!(governance_settings_page_bounds(100,9_007_199_254_740_991).is_ok());
    assert!(governance_settings_page_bounds(101,0).is_err());
    assert!(governance_settings_page_bounds(1,9_007_199_254_740_992).is_err());
    assert!(require_page_offset(0,0).is_ok());
    assert!(require_page_offset(1,0).is_ok());
    assert!(require_page_offset(1,1).is_err());
    assert!(require_page_offset(0,1).is_err());
}
