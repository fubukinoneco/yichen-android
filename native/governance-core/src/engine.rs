use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use yichen_identity::{GovernanceCredentialHost, GovernanceCredentialStatus, ReauthPurpose, ReauthReceipt};

use crate::error::{XingshiFormalError as Error, XingshiFormalErrorKind as Kind};
use crate::original::*;
#[path = "social.rs"]
mod social;
use social::{SocialMutation, SocialPassword};

type Result<T> = std::result::Result<T, Error>;

// Constructed by the native identity host, never deserialized from a request.
pub struct AuthenticatedBinding {
    pub formal_person_id: String,
    pub native_principal_id: String,
    pub workspace_id: String,
}

pub struct Authority<'a> {
    pub binding: AuthenticatedBinding,
    pub bound_person_id: Option<&'a str>,
    pub credentials: Option<&'a GovernanceCredentialHost>,
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum GovernanceRequest {
    SocialPage { dataset: String, limit: u32, offset: u64 },
    SettingsCandidate { mutation: SocialMutation },
    SettingsSave { mutation: SocialMutation, receipt: ReauthReceipt },
    CreateCore { kind: GovernanceProposalKind, target_person_id: String, reason: String,
        removal_destination_group_id: Option<String>, expected_relationship_revision: u64,
        expected_governance_revision: u64 },
    EnrollmentCandidate { proposal_id: String },
    EnrollCore { proposal_id: String, receipt: ReauthReceipt, target_password: SocialPassword },
    ApplyCore { proposal_id: String },
    ForceCoreCandidate { target_person_id: String, reason: String,
        expected_relationship_revision: u64, expected_governance_revision: u64 },
    ForceAddCore { target_person_id: String, reason: String, receipt: ReauthReceipt,
        target_password: SocialPassword, expected_relationship_revision: u64,
        expected_governance_revision: u64 },
    Create { kind: GovernanceProposalKind, reason: String, candidate_ref: String,
        candidate_sha256: String, candidate_byte_length: u64, base_revision: String },
    CreateBeichen { kind: GovernanceProposalKind, reason: String, candidate_ref: String,
        candidate_sha256: String, candidate_byte_length: u64, base_revision: String },
    CreateReflection { kind: GovernanceProposalKind, reason: String, candidate_ref: String,
        candidate_sha256: String, candidate_byte_length: u64, base_revision: String,
        governance_request_id: String, document_sha256: String },
    Get { proposal_id: String },
    Page { limit: u32, offset: u64 },
    Recoverable { limit: u32 },
    CastVote { receipt: ReauthReceipt },
    CastBeichenVote { proposal_id: String, decision: GovernanceVoteDecision },
    OverrideAdopt { receipt: ReauthReceipt },
    Prepare { proposal_id: String },
    RecordReceipt { proposal_id: String, candidate_sha256: String, governance_revision: u64,
        applied: bool, owner_receipt_sha256: String, failure_code: Option<String> },
    ReadReceipt { proposal_id: String },
}

#[derive(Serialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum RepositoryRequest<'a> {
    Begin,
    Commit,
    Rollback,
    Snapshot,
    ContentOwnerAvailable,
    Get { proposal_id: &'a str },
    Find { proposal_id: &'a str },
    InsertProposal { proposal: &'a GovernanceProposalRecord, requested_by: Option<&'a str> },
    SetState { proposal_id: &'a str, expected: GovernanceProposalState, state: GovernanceProposalState },
    Page { limit: u32, offset: u64 },
    Recoverable { limit: u32 },
    ConsumeReceipt { receipt_id: &'a str, proposal_id: &'a str, person_id: &'a str,
        candidate_sha256: &'a str, decision: GovernanceVoteDecision, credential_revision: u64,
        governance_revision: u64, now_unix_ms: u64 },
    InsertVote { proposal_id: &'a str, vote: &'a GovernanceVoteRecord },
    ReadReceipt { proposal_id: &'a str },
    AuthorizeApplyReceipt { proposal_id: &'a str, candidate_sha256: &'a str, governance_revision: u64,
        applied: bool, owner_receipt_sha256: &'a str, failure_code: Option<&'a str> },
    InsertApplyReceipt { receipt: &'a GovernanceApplyReceiptRecord, now_unix_ms: u64 },
    SocialPage { dataset: &'a str, limit: u32, offset: u64 },
    SocialGroup { group_id: &'a str },
    SocialPerson { person_id: &'a str },
    SocialGroupMembers { group_id: &'a str },
    SaveGroup { group: &'a social::GroupRecord, expected_group_revision: Option<u64> },
    DeleteGroup { group_id: &'a str, expected_group_revision: u64 },
    AssignGroup { person_id: &'a str, group_id: &'a str, expected_relationship_revision: u64 },
    AdvanceRevision { expected_governance_revision: u64 },
    ConsumeSocialReceipt { receipt_id: &'a str, binding: &'a Value },
    SaveCore { person_id: &'a str, identity_person_id: &'a str, status: &'a str,
        credential: &'a yichen_identity::ExternalCoreAdminCredentialState,
        expected_status: Option<&'a str>, expected_relationship_revision: u64,
        destination_group_id: Option<&'a str> },
    SocialAdmin { person_id: &'a str },
}

pub trait Repository {
    fn call(&mut self, request: &RepositoryRequest<'_>) -> Result<Value>;
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Root {
    workspace_id: String,
    formal_person_id: String,
    native_principal_id: String,
    person_id: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Member {
    person_id: String,
    status: String,
    credential_state: Option<String>,
    credential_id: String,
    credential_revision: u64,
    in_core_group: bool,
    active_person: bool,
    #[serde(default)]
    identity_person_id: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Snapshot {
    root: Root,
    governance_revision: u64,
    beichen_core_enabled: bool,
    actor_account_person_id: String,
    members: Vec<Member>,
}

struct Transaction<'a, R: Repository> {
    repository: &'a mut R,
    completed: bool,
}

impl<'a, R: Repository> Transaction<'a, R> {
    fn new(repository: &'a mut R) -> Result<Self> {
        repository.call(&RepositoryRequest::Begin)?;
        Ok(Self { repository, completed: false })
    }

    fn read<T: DeserializeOwned>(&mut self, request: RepositoryRequest<'_>) -> Result<T> {
        serde_json::from_value(self.repository.call(&request)?).map_err(|_| integrity_error())
    }

    fn write(&mut self, request: RepositoryRequest<'_>) -> Result<()> {
        let count: u64 = self.read(request)?;
        if count != 1 { return Err(Error::new(Kind::Conflict)); }
        Ok(())
    }

    fn commit(mut self) -> Result<()> {
        self.repository.call(&RepositoryRequest::Commit)?;
        self.completed = true;
        Ok(())
    }
}

impl<R: Repository> Drop for Transaction<'_, R> {
    fn drop(&mut self) {
        if !self.completed {
            let _ = self.repository.call(&RepositoryRequest::Rollback);
        }
    }
}

fn check_binding(state: &Snapshot, authority: &Authority<'_>) -> Result<()> {
    let actual = &authority.binding;
    if state.governance_revision == 0 || state.root.workspace_id != actual.workspace_id
        || state.root.formal_person_id != actual.formal_person_id
        || state.root.native_principal_id != actual.native_principal_id
        || state.root.person_id != state.actor_account_person_id {
        return Err(integrity_error());
    }
    validate_person_id(&state.root.person_id)?;
    let mut ids = std::collections::BTreeSet::new();
    for member in &state.members {
        validate_person_id(&member.person_id)?;
        snapshot_eligible_status(&member.status)?;
        if member.credential_revision == 0 || !ids.insert(&member.person_id) {
            return Err(integrity_error());
        }
    }
    Ok(())
}

fn require_actor<'a>(state: &'a Snapshot, authority: &Authority<'_>) -> Result<&'a Member> {
    let person = &state.actor_account_person_id;
    let member = state.members.iter().find(|member| &member.person_id == person)
        .ok_or_else(|| Error::new(Kind::InvalidTransition))?;
    if member.status != "active" || member.credential_state.as_deref() != Some("ready")
        || !member.in_core_group || !member.active_person || authority.bound_person_id != Some(person.as_str()) {
        return Err(Error::new(Kind::InvalidTransition));
    }
    let host = authority.credentials.ok_or_else(|| Error::new(Kind::InvalidTransition))?;
    let credential = host.state(person).map_err(|_| integrity_error())?
        .ok_or_else(|| Error::new(Kind::InvalidTransition))?;
    if credential.status() != GovernanceCredentialStatus::Ready
        || credential.credential_id() != member.credential_id
        || credential.credential_revision() != member.credential_revision {
        return Err(Error::new(Kind::Conflict));
    }
    Ok(member)
}

fn verified_receipt(state: &Snapshot, authority: &Authority<'_>, receipt: &ReauthReceipt,
                    purpose: GovernanceReauthPurpose) -> Result<VerifiedExternalVoteReceipt> {
    let person = authority.bound_person_id.ok_or_else(|| Error::new(Kind::InvalidTransition))?;
    if person != state.actor_account_person_id { return Err(Error::new(Kind::InvalidTransition)); }
    let host = authority.credentials.ok_or_else(|| Error::new(Kind::InvalidTransition))?;
    let credential = host.state(person).map_err(|_| integrity_error())?
        .ok_or_else(|| Error::new(Kind::InvalidTransition))?;
    let expected_purpose = match purpose {
        GovernanceReauthPurpose::Vote => ReauthPurpose::Vote,
        GovernanceReauthPurpose::OverrideContentAdopt => ReauthPurpose::OverrideContentAdopt,
    };
    if credential.status() != GovernanceCredentialStatus::Ready
        || receipt.voter_person_id() != person || receipt.purpose() != expected_purpose
        || receipt.credential_revision() != credential.credential_revision() || receipt.key_id() != host.key_id() {
        return Err(Error::new(Kind::InvalidTransition));
    }
    receipt.verify(&host.public_signing_key(), unix_time_ms()?).map_err(|_| Error::new(Kind::InvalidTransition))?;
    let verified = VerifiedExternalVoteReceipt {
        receipt_id: receipt.receipt_id().to_owned(), person_id: person.to_owned(),
        proposal_id: receipt.proposal_id().to_owned(), candidate_sha256: receipt.proposal_hash().to_owned(),
        purpose, decision: match receipt.decision() {
            yichen_identity::GovernanceVoteDecision::Yes => GovernanceVoteDecision::Yes,
            yichen_identity::GovernanceVoteDecision::No => GovernanceVoteDecision::No,
        }, credential_revision: receipt.credential_revision(),
        issued_at_unix_ms: receipt.issued_at_unix_ms(), expires_at_unix_ms: receipt.expires_at_unix_ms(),
    };
    validate_verified_vote_receipt(&verified)?;
    Ok(verified)
}

fn reconcile<R: Repository>(transaction: &mut Transaction<'_, R>, id: &str,
                           state: &Snapshot) -> Result<GovernanceProposalRecord> {
    let proposal: GovernanceProposalRecord = transaction.read(RepositoryRequest::Get { proposal_id: id })?;
    if matches!(proposal.state, GovernanceProposalState::Rejected | GovernanceProposalState::Expired
        | GovernanceProposalState::Invalidated | GovernanceProposalState::Applied
        | GovernanceProposalState::ApplyFailed | GovernanceProposalState::Applying) {
        return Ok(proposal);
    }
    let next = if proposal.governance_revision != state.governance_revision {
        Some(GovernanceProposalState::Invalidated)
    } else if unix_time_ms()? >= proposal.deadline_at_unix_ms {
        Some(GovernanceProposalState::Expired)
    } else { decision_state(&proposal)? };
    if let Some(next) = next {
        transaction.write(RepositoryRequest::SetState { proposal_id: id, expected: proposal.state, state: next })?;
        transaction.read(RepositoryRequest::Get { proposal_id: id })
    } else { Ok(proposal) }
}

fn require_content_owner<R: Repository>(transaction: &mut Transaction<'_, R>) -> Result<()> {
    if !transaction.read::<bool>(RepositoryRequest::ContentOwnerAvailable)? {
        return Err(Error::with_diagnostic_code(Kind::SidecarUnavailable, "beichen.governance.content_apply_unavailable"));
    }
    Ok(())
}

fn value<T: Serialize>(value: T) -> Result<Value> {
    serde_json::to_value(value).map_err(|_| integrity_error())
}

fn consume<R: Repository>(tx: &mut Transaction<'_, R>, state: &Snapshot, authority: &Authority<'_>,
    receipt: &ReauthReceipt, purpose: GovernanceReauthPurpose) -> Result<Option<Value>> {
    let verified = verified_receipt(state, authority, receipt, purpose)?;
    if matches!(purpose, GovernanceReauthPurpose::OverrideContentAdopt) {
        require_content_owner(tx)?;
        if verified.decision != GovernanceVoteDecision::Yes { return Err(invalid_request()); }
    }
    let current = reconcile(tx, &verified.proposal_id, state)?;
    if current.state != GovernanceProposalState::Pending
        || current.candidate_sha256 != verified.candidate_sha256
        || !current.voters.iter().any(|voter| voter.principal_kind == "person" && voter.principal_id == verified.person_id)
        || (matches!(purpose, GovernanceReauthPurpose::OverrideContentAdopt) && !override_adoption_allowed(current.kind)) {
        return Ok(None);
    }
    let member = require_actor(state, authority)?;
    if member.credential_revision != verified.credential_revision { return Err(Error::new(Kind::Conflict)); }
    tx.write(RepositoryRequest::ConsumeReceipt { receipt_id: &verified.receipt_id,
        proposal_id: &verified.proposal_id, person_id: &verified.person_id,
        candidate_sha256: &verified.candidate_sha256, decision: verified.decision,
        credential_revision: verified.credential_revision, governance_revision: current.governance_revision,
        now_unix_ms: unix_time_ms()? })?;
    if matches!(purpose, GovernanceReauthPurpose::Vote) {
        let vote = GovernanceVoteRecord { principal_kind: "person".to_owned(),
            principal_id: verified.person_id, decision: verified.decision,
            cast_at_unix_ms: unix_time_ms()?, reauth_receipt_id: Some(verified.receipt_id) };
        tx.write(RepositoryRequest::InsertVote { proposal_id: &verified.proposal_id, vote: &vote })?;
        Ok(Some(value(reconcile(tx, &verified.proposal_id, state)?)?))
    } else {
        tx.write(RepositoryRequest::SetState { proposal_id: &verified.proposal_id,
            expected: GovernanceProposalState::Pending, state: GovernanceProposalState::Applying })?;
        let proposal: GovernanceProposalRecord = tx.read(RepositoryRequest::Get { proposal_id: &verified.proposal_id })?;
        Ok(Some(json!({"proposal":proposal,"apply_command":apply_command_from_proposal(&proposal)})))
    }
}

fn create_content<R: Repository>(tx: &mut Transaction<'_, R>, state: &Snapshot,
    request: CreateGovernanceProposalRequest, reflection_id: Option<String>) -> Result<Value> {
    if !matches!(request.kind, GovernanceProposalKind::PersonaUpdate | GovernanceProposalKind::WorkModeUpdate
        | GovernanceProposalKind::AddExternalCoreAdmin | GovernanceProposalKind::RemoveExternalCoreAdmin)
        || !(1..=4 * 1024 * 1024).contains(&request.candidate_byte_length) {
        return Err(invalid_request());
    }
    validate_proposal_request(&request)?;
    if let Some(id) = reflection_id.as_ref() {
        let previous: Option<GovernanceProposalRecord> = tx.read(RepositoryRequest::Find { proposal_id: id })?;
        if let Some(previous) = previous {
            if previous.kind != request.kind || previous.candidate_ref != request.candidate_ref
                || previous.candidate_sha256 != request.candidate_sha256
                || previous.candidate_byte_length != request.candidate_byte_length
                || previous.base_revision != request.base_revision {
                return Err(integrity_error());
            }
            return value(previous);
        }
    }
    let mut voters = Vec::new();
    for member in &state.members {
        if snapshot_eligible_status(&member.status)? {
            if !member.in_core_group { return Err(integrity_error()); }
            voters.push(("person".to_owned(), member.person_id.clone()));
        }
    }
    if state.beichen_core_enabled { voters.push(("software".to_owned(), "beichen".to_owned())); }
    if matches!(request.kind, GovernanceProposalKind::AddExternalCoreAdmin | GovernanceProposalKind::RemoveExternalCoreAdmin) {
        voters.retain(|(kind, id)| kind != "person" || Some(id.as_str()) != request.target_person_id.as_deref());
    }
    voters.sort(); voters.dedup();
    if voters.is_empty() { return Err(Error::new(Kind::InvalidTransition)); }
    let (rule, required) = proposal_rule(request.kind, voters.len())?;
    let now = unix_time_ms()?;
    let requested_by = request.requested_by_person_id.clone();
    let revision = i64::try_from(state.governance_revision).map_err(|_| integrity_error())?;
    let proposal_id = reflection_id.unwrap_or_else(|| new_proposal_id(&request, revision));
    let proposal = GovernanceProposalRecord { proposal_id, kind: request.kind,
        target_person_id: request.target_person_id, target_identity_person_id: request.target_identity_person_id,
        desired_beichen_core_enabled: None, removal_destination_group_id: request.removal_destination_group_id,
        reason: request.reason, candidate_ref: request.candidate_ref,
        candidate_sha256: request.candidate_sha256, candidate_byte_length: request.candidate_byte_length,
        base_revision: request.base_revision, governance_revision: state.governance_revision, vote_rule: rule,
        required_approvals: required.map(u32::try_from).transpose().map_err(|_| integrity_error())?,
        state: GovernanceProposalState::Pending, created_at_unix_ms: now,
        deadline_at_unix_ms: now.checked_add(168 * 60 * 60 * 1000).ok_or_else(integrity_error)?,
        voters: voters.into_iter().enumerate().map(|(ordinal, (kind, id))| Ok(GovernanceVoterSnapshot {
            principal_kind: kind, principal_id: id, ordinal: u32::try_from(ordinal).map_err(|_| integrity_error())?
        })).collect::<Result<Vec<_>>>()?, votes: vec![] };
    tx.write(RepositoryRequest::InsertProposal { proposal: &proposal, requested_by: requested_by.as_deref() })?;
    value(proposal)
}

pub fn execute<R: Repository>(authority: Authority<'_>, repository: &mut R,
                             request: GovernanceRequest) -> Result<Value> {
    if matches!(request, GovernanceRequest::CreateCore { .. } | GovernanceRequest::EnrollmentCandidate { .. }
        | GovernanceRequest::EnrollCore { .. } | GovernanceRequest::ApplyCore { .. }
        | GovernanceRequest::ForceCoreCandidate { .. } | GovernanceRequest::ForceAddCore { .. }) {
        return Err(Error::with_diagnostic_code(Kind::SidecarUnavailable, "mobile.social.core_management_deferred"));
    }
    let mut tx = Transaction::new(repository)?;
    let state: Snapshot = tx.read(RepositoryRequest::Snapshot)?;
    check_binding(&state, &authority)?;
    // Registration/revocation publish native credential state only after the same
    // SQLite transaction has committed; their callbacks cannot reenter this host.
    if matches!(request, GovernanceRequest::EnrollCore { .. } | GovernanceRequest::ForceAddCore { .. }
        | GovernanceRequest::ApplyCore { .. }) {
        return social::credential_change(tx, &state, &authority, request);
    }
    let output = match request {
        GovernanceRequest::SocialPage { dataset, limit, offset } => {
            governance_settings_page_bounds(limit, offset)?;
            if !matches!(dataset.as_str(), "groups" | "persons" | "admins" | "proposals") {
                return Err(invalid_request());
            }
            let page: Value = tx.read(RepositoryRequest::SocialPage { dataset: &dataset, limit, offset })?;
            require_page_offset(page.get("total").and_then(Value::as_u64).ok_or_else(integrity_error)?, offset)?;
            page
        }
        GovernanceRequest::SettingsCandidate { mutation } => social::settings_candidate(&state, &authority, &mutation)?,
        GovernanceRequest::SettingsSave { mutation, receipt } => social::save(&mut tx, &state, &authority, mutation, &receipt)?,
        GovernanceRequest::CreateCore { kind, target_person_id, reason, removal_destination_group_id,
            expected_relationship_revision, expected_governance_revision } => social::create_core(&mut tx, &state, &authority,
                kind, target_person_id, reason, removal_destination_group_id, expected_relationship_revision, expected_governance_revision)?,
        GovernanceRequest::EnrollmentCandidate { proposal_id } => social::enrollment_candidate(&mut tx, &state, &authority, &proposal_id)?,
        GovernanceRequest::ForceCoreCandidate { target_person_id, reason, expected_relationship_revision,
            expected_governance_revision } => social::force_candidate(&mut tx, &state, &authority, &target_person_id,
                &reason, expected_relationship_revision, expected_governance_revision)?,
        GovernanceRequest::EnrollCore { .. } | GovernanceRequest::ForceAddCore { .. } | GovernanceRequest::ApplyCore { .. } => unreachable!(),
        GovernanceRequest::Create { kind, reason, candidate_ref, candidate_sha256, candidate_byte_length, base_revision } => {
            let actor = require_actor(&state, &authority)?;
            let request = CreateGovernanceProposalRequest { kind, reason, candidate_ref, candidate_sha256,
                candidate_byte_length, base_revision, target_person_id: None, target_identity_person_id: None,
                desired_beichen_core_enabled: None, removal_destination_group_id: None,
                requested_by_person_id: Some(actor.person_id.clone()) };
            create_content(&mut tx, &state, request, None)?
        }
        GovernanceRequest::CreateBeichen { kind, reason, candidate_ref, candidate_sha256, candidate_byte_length, base_revision } => {
            create_content(&mut tx, &state, CreateGovernanceProposalRequest { kind, reason, candidate_ref,
                candidate_sha256, candidate_byte_length, base_revision, target_person_id: None,
                target_identity_person_id: None, desired_beichen_core_enabled: None,
                removal_destination_group_id: None, requested_by_person_id: None }, None)?
        }
        GovernanceRequest::CreateReflection { kind, reason, candidate_ref, candidate_sha256,
            candidate_byte_length, base_revision, governance_request_id, document_sha256 } => {
            if !governance_request_id.starts_with("NRG_") || governance_request_id.len() != 44
                || !governance_request_id[4..].bytes().all(|byte| byte.is_ascii_hexdigit())
                || document_sha256.len() != 64 || !document_sha256.bytes().all(|byte| byte.is_ascii_hexdigit()) {
                return Err(invalid_request());
            }
            let proposal_id = format!("GVP_{:x}", Sha256::digest(
                format!("reflection:{governance_request_id}:{document_sha256}").as_bytes()));
            create_content(&mut tx, &state, CreateGovernanceProposalRequest { kind, reason, candidate_ref,
                candidate_sha256, candidate_byte_length, base_revision, target_person_id: None,
                target_identity_person_id: None, desired_beichen_core_enabled: None,
                removal_destination_group_id: None, requested_by_person_id: None }, Some(proposal_id))?
        }
        GovernanceRequest::Get { proposal_id } => {
            validate_identifier(&proposal_id, 128)?;
            value(reconcile(&mut tx, &proposal_id, &state)?)?
        }
        GovernanceRequest::Page { limit, offset } => {
            governance_settings_page_bounds(limit, offset)?;
            let page: Value = tx.read(RepositoryRequest::Page { limit, offset })?;
            let ids: Vec<String> = serde_json::from_value(page.get("ids").cloned().ok_or_else(integrity_error)?)
                .map_err(|_| integrity_error())?;
            let total = page.get("total").and_then(Value::as_u64).ok_or_else(integrity_error)?;
            require_page_offset(total, offset)?;
            let records = ids.into_iter().map(|id| reconcile(&mut tx, &id, &state)).collect::<Result<Vec<_>>>()?;
            json!({"records":records,"total":total,"offset":offset,"limit":limit})
        }
        GovernanceRequest::Recoverable { limit } => {
            if !(1..=200).contains(&limit) { return Err(invalid_request()); }
            let ids: Vec<String> = tx.read(RepositoryRequest::Recoverable { limit })?;
            let records = ids.into_iter().map(|id| tx.read::<GovernanceProposalRecord>(RepositoryRequest::Get { proposal_id: &id }))
                .collect::<Result<Vec<_>>>()?;
            value(records)?
        }
        GovernanceRequest::CastVote { receipt } => {
            let Some(output) = consume(&mut tx, &state, &authority, &receipt, GovernanceReauthPurpose::Vote)? else {
                tx.commit()?;
                return Err(Error::new(Kind::InvalidTransition));
            };
            output
        }
        GovernanceRequest::CastBeichenVote { proposal_id, decision } => {
            validate_identifier(&proposal_id, 128)?;
            let current = reconcile(&mut tx, &proposal_id, &state)?;
            if current.state != GovernanceProposalState::Pending {
                tx.commit()?;
                return Err(Error::new(Kind::InvalidTransition));
            }
            if !state.beichen_core_enabled || !current.voters.iter().any(|voter|
                voter.principal_kind == "software" && voter.principal_id == "beichen") {
                return Err(Error::new(Kind::InvalidTransition));
            }
            if current.votes.iter().any(|vote| vote.principal_kind == "software" && vote.principal_id == "beichen") {
                return Err(Error::new(Kind::Conflict));
            }
            let vote = GovernanceVoteRecord { principal_kind: "software".to_owned(),
                principal_id: "beichen".to_owned(), decision, cast_at_unix_ms: unix_time_ms()?,
                reauth_receipt_id: None };
            tx.write(RepositoryRequest::InsertVote { proposal_id: &proposal_id, vote: &vote })?;
            let mut proposal = reconcile(&mut tx, &proposal_id, &state)?;
            let apply_command = if proposal.state == GovernanceProposalState::Approved && is_content_proposal(proposal.kind) {
                require_content_owner(&mut tx)?;
                tx.write(RepositoryRequest::SetState { proposal_id: &proposal_id,
                    expected: GovernanceProposalState::Approved, state: GovernanceProposalState::Applying })?;
                proposal = tx.read(RepositoryRequest::Get { proposal_id: &proposal_id })?;
                Some(apply_command_from_proposal(&proposal))
            } else { None };
            value(GovernanceBeichenVoteOutcome { proposal, apply_command })?
        }
        GovernanceRequest::OverrideAdopt { receipt } => {
            let Some(output) = consume(&mut tx, &state, &authority, &receipt, GovernanceReauthPurpose::OverrideContentAdopt)? else {
                tx.commit()?;
                return Err(Error::new(Kind::InvalidTransition));
            };
            output
        }
        GovernanceRequest::Prepare { proposal_id } => {
            validate_identifier(&proposal_id, 128)?;
            require_content_owner(&mut tx)?;
            let proposal = reconcile(&mut tx, &proposal_id, &state)?;
            if !is_content_proposal(proposal.kind) || !matches!(proposal.state,
                GovernanceProposalState::Approved | GovernanceProposalState::Applying) {
                tx.commit()?;
                return Err(Error::new(Kind::InvalidTransition));
            }
            if proposal.state == GovernanceProposalState::Approved {
                tx.write(RepositoryRequest::SetState { proposal_id: &proposal_id, expected: proposal.state,
                    state: GovernanceProposalState::Applying })?;
            }
            value(apply_command_from_proposal(&proposal))?
        }
        GovernanceRequest::RecordReceipt { proposal_id, candidate_sha256, governance_revision, applied,
            owner_receipt_sha256, failure_code } => {
            validate_identifier(&proposal_id, 128)?; validate_sha256(&candidate_sha256)?;
            validate_sha256(&owner_receipt_sha256)?; validate_apply_failure_code(applied, failure_code.as_deref())?;
            if governance_revision == 0 { return Err(invalid_request()); }
            require_content_owner(&mut tx)?;
            let proposal: GovernanceProposalRecord = tx.read(RepositoryRequest::Get { proposal_id: &proposal_id })?;
            let existing: Option<GovernanceApplyReceiptRecord> = tx.read(RepositoryRequest::ReadReceipt { proposal_id: &proposal_id })?;
            if let Some(existing) = existing {
                if existing.candidate_sha256 != candidate_sha256 || existing.governance_revision != governance_revision
                    || existing.applied != applied || existing.owner_receipt_sha256 != owner_receipt_sha256
                    || existing.failure_code.is_some_and(|code| Some(code) != failure_code) {
                    return Err(Error::new(Kind::Conflict));
                }
                value(proposal)?
            } else {
                if proposal.state != GovernanceProposalState::Applying || proposal.candidate_sha256 != candidate_sha256
                    || proposal.governance_revision != governance_revision { return Err(Error::new(Kind::InvalidTransition)); }
                if !tx.read::<bool>(RepositoryRequest::AuthorizeApplyReceipt {
                    proposal_id: &proposal_id, candidate_sha256: &candidate_sha256, governance_revision,
                    applied, owner_receipt_sha256: &owner_receipt_sha256, failure_code: failure_code.as_deref(),
                })? { return Err(Error::new(Kind::InvalidTransition)); }
                let record = GovernanceApplyReceiptRecord { receipt_id: deterministic_apply_receipt_id(&proposal_id,
                    &candidate_sha256, governance_revision, if applied {"applied"} else {"failed"}, &owner_receipt_sha256),
                    proposal_id: proposal_id.clone(), candidate_sha256, governance_revision, applied, owner_receipt_sha256, failure_code };
                tx.write(RepositoryRequest::InsertApplyReceipt { receipt: &record, now_unix_ms: unix_time_ms()? })?;
                tx.write(RepositoryRequest::SetState { proposal_id: &proposal_id, expected: proposal.state,
                    state: if applied { GovernanceProposalState::Applied } else { GovernanceProposalState::ApplyFailed } })?;
                tx.read(RepositoryRequest::Get { proposal_id: &proposal_id })?
            }
        }
        GovernanceRequest::ReadReceipt { proposal_id } => {
            validate_identifier(&proposal_id, 128)?;
            tx.read(RepositoryRequest::ReadReceipt { proposal_id: &proposal_id })?
        }
    };
    tx.commit()?;
    Ok(output)
}
