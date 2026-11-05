// Mechanically extracted original Rust rules; only visibility is adapted.

use std::str::FromStr;

use std::sync::atomic::{AtomicU64, Ordering};

use serde::{Deserialize, Serialize};

use sha2::{Digest, Sha256};

use crate::error::{XingshiFormalError, XingshiFormalErrorKind};

pub const CORE_ADMIN_GROUP_ID: &str = "PGR_PJ4WTF0WABNMCQFPTHGVE0GR2W";

pub const NORMAL_ADMIN_GROUP_ID: &str = "PGR_WVD0EXE06D9D24CDTRYNR2CGSG";

static GOVERNANCE_PROPOSAL_ID_SEQUENCE: AtomicU64 = AtomicU64::new(1);
const MAX_JAVASCRIPT_SAFE_INTEGER: u64 = 9_007_199_254_740_991;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GovernanceProposalKind {
    AddExternalCoreAdmin,
    RemoveExternalCoreAdmin,
    PersonaUpdate,
    WorkModeUpdate,
    CanvasReplace,
    BeichenCoreSwitch,
}

impl GovernanceProposalKind {
    pub(crate) const fn as_str(self) -> &'static str {
        match self {
            Self::AddExternalCoreAdmin => "add_external_core_admin",
            Self::RemoveExternalCoreAdmin => "remove_external_core_admin",
            Self::PersonaUpdate => "persona_update",
            Self::WorkModeUpdate => "work_mode_update",
            Self::CanvasReplace => "canvas_replace",
            Self::BeichenCoreSwitch => "beichen_core_switch",
        }
    }
}

impl FromStr for GovernanceProposalKind {
    type Err = XingshiFormalError;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        match value {
            "add_external_core_admin" => Ok(Self::AddExternalCoreAdmin),
            "remove_external_core_admin" => Ok(Self::RemoveExternalCoreAdmin),
            "persona_update" => Ok(Self::PersonaUpdate),
            "work_mode_update" => Ok(Self::WorkModeUpdate),
            "canvas_replace" => Ok(Self::CanvasReplace),
            "beichen_core_switch" => Ok(Self::BeichenCoreSwitch),
            _ => Err(invalid_request()),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GovernanceVoteDecision {
    Yes,
    No,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GovernanceReauthPurpose {
    Vote,
    OverrideContentAdopt,
}

impl GovernanceVoteDecision {
    pub(crate) const fn as_str(self) -> &'static str {
        match self {
            Self::Yes => "yes",
            Self::No => "no",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GovernanceProposalState {
    Pending,
    Approved,
    Rejected,
    Expired,
    Invalidated,
    Applying,
    Applied,
    ApplyFailed,
}

impl GovernanceProposalState {
    pub(crate) const fn as_str(self) -> &'static str {
        match self {
            Self::Pending => "pending",
            Self::Approved => "approved",
            Self::Rejected => "rejected",
            Self::Expired => "expired",
            Self::Invalidated => "invalidated",
            Self::Applying => "applying",
            Self::Applied => "applied",
            Self::ApplyFailed => "apply_failed",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GovernanceVoteRule {
    Unanimous,
    StrictTwoThirds,
    AllVotersMajority,
}

impl GovernanceVoteRule {
    pub(crate) const fn as_str(self) -> &'static str {
        match self {
            Self::Unanimous => "unanimous",
            Self::StrictTwoThirds => "strict_two_thirds",
            Self::AllVotersMajority => "all_voters_majority",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CreateGovernanceProposalRequest {
    pub kind: GovernanceProposalKind,
    pub reason: String,
    pub candidate_ref: String,
    pub candidate_sha256: String,
    pub candidate_byte_length: u64,
    pub base_revision: String,
    pub target_person_id: Option<String>,
    pub target_identity_person_id: Option<String>,
    pub desired_beichen_core_enabled: Option<bool>,
    pub removal_destination_group_id: Option<String>,
    pub requested_by_person_id: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ForceActivateExternalCoreRequest {
    pub actor_person_id: String,
    pub target_person_id: String,
    pub credential_record_id: String,
    pub credential_revision: u64,
    pub reason: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GovernanceVoterSnapshot {
    pub principal_kind: String,
    pub principal_id: String,
    pub ordinal: u32,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GovernanceVoteRecord {
    pub principal_kind: String,
    pub principal_id: String,
    pub decision: GovernanceVoteDecision,
    pub cast_at_unix_ms: u64,
    pub reauth_receipt_id: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GovernanceProposalRecord {
    pub proposal_id: String,
    pub kind: GovernanceProposalKind,
    pub target_person_id: Option<String>,
    pub target_identity_person_id: Option<String>,
    pub desired_beichen_core_enabled: Option<bool>,
    pub removal_destination_group_id: Option<String>,
    pub reason: String,
    pub candidate_ref: String,
    pub candidate_sha256: String,
    pub candidate_byte_length: u64,
    pub base_revision: String,
    pub governance_revision: u64,
    pub vote_rule: GovernanceVoteRule,
    pub required_approvals: Option<u32>,
    pub state: GovernanceProposalState,
    pub created_at_unix_ms: u64,
    pub deadline_at_unix_ms: u64,
    pub voters: Vec<GovernanceVoterSnapshot>,
    pub votes: Vec<GovernanceVoteRecord>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EnrollPendingExternalCoreRequest {
    pub yichen_identity_id: String,
    pub proposal_id: String,
    pub person_id: String,
    pub credential_record_id: String,
    pub credential_revision: u64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct VerifiedExternalVoteReceipt {
    pub receipt_id: String,
    pub person_id: String,
    pub proposal_id: String,
    pub candidate_sha256: String,
    pub purpose: GovernanceReauthPurpose,
    pub decision: GovernanceVoteDecision,
    pub credential_revision: u64,
    pub issued_at_unix_ms: u64,
    pub expires_at_unix_ms: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GovernanceApplyCommand {
    pub proposal_id: String,
    pub kind: GovernanceProposalKind,
    pub candidate_ref: String,
    pub candidate_sha256: String,
    pub candidate_byte_length: u64,
    pub base_revision: String,
    pub governance_revision: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GovernanceBeichenVoteOutcome {
    pub proposal: GovernanceProposalRecord,
    pub apply_command: Option<GovernanceApplyCommand>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GovernanceOverrideAdoptionOutcome {
    pub proposal: GovernanceProposalRecord,
    pub apply_command: GovernanceApplyCommand,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RecordGovernanceApplyReceiptRequest {
    pub proposal_id: String,
    pub candidate_sha256: String,
    pub governance_revision: u64,
    pub applied: bool,
    pub owner_receipt_sha256: String,
    pub failure_code: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GovernanceApplyReceiptRecord {
    pub proposal_id: String,
    pub receipt_id: String,
    pub candidate_sha256: String,
    pub governance_revision: u64,
    pub applied: bool,
    pub owner_receipt_sha256: String,
    #[serde(default)]
    pub failure_code: Option<String>,
}


pub(crate) fn validate_apply_failure_code(
    applied: bool,
    failure_code: Option<&str>,
) -> Result<(), XingshiFormalError> {
    let Some(code) = failure_code else {
        return Ok(());
    };
    if applied
        || !matches!(
            code,
            "beichen.governance.persona.base_revision_mismatch"
                | "beichen.governance.active_work_mode_delete_forbidden"
                | "beichen.governance.persona.active_work_modes_change_forbidden"
                | "beichen.governance.persona.capability_switch_change_forbidden"
                | "beichen.governance.candidate_integrity_mismatch"
                | "beichen.governance.content_apply_unavailable"
                | "beichen.governance.persona_fence_release_failed"
                | "beichen.governance.content_apply_failed"
        )
    {
        return Err(invalid_request());
    }
    Ok(())
}


pub(crate) fn validate_group_text(
    value: &str,
    max_len: usize,
    allow_empty: bool,
) -> Result<(), XingshiFormalError> {
    let trimmed = value.trim();
    if ((!allow_empty && trimmed.is_empty()) || trimmed.len() > max_len)
        || value.chars().any(char::is_control)
    {
        Err(invalid_request())
    } else {
        Ok(())
    }
}


pub(crate) fn validate_proposal_request(
    request: &CreateGovernanceProposalRequest,
) -> Result<(), XingshiFormalError> {
    validate_bounded_text(&request.candidate_ref, 1_024)?;
    validate_group_text(&request.reason, 2_048, false)?;
    validate_sha256(&request.candidate_sha256)?;
    validate_bounded_text(&request.base_revision, 256)?;
    if let Some(person_id) = request.target_person_id.as_deref() {
        validate_person_id(person_id)?;
    }
    if let Some(identity_person_id) = request.target_identity_person_id.as_deref() {
        validate_identity_person_id(identity_person_id)?;
    }
    if let Some(person_id) = request.requested_by_person_id.as_deref() {
        validate_person_id(person_id)?;
    }
    if let Some(group_id) = request.removal_destination_group_id.as_deref() {
        validate_group_id(group_id)?;
    }
    match request.kind {
        GovernanceProposalKind::AddExternalCoreAdmin => {
            if request.target_person_id.is_none()
                || request.target_identity_person_id.is_some()
                || request.desired_beichen_core_enabled.is_some()
                || request.removal_destination_group_id.is_some()
            {
                return Err(invalid_request());
            }
        }
        GovernanceProposalKind::RemoveExternalCoreAdmin => {
            if request.target_person_id.is_none()
                || request.target_identity_person_id.is_some()
                || request.desired_beichen_core_enabled.is_some()
                || request.removal_destination_group_id.as_deref() == Some(CORE_ADMIN_GROUP_ID)
            {
                return Err(invalid_request());
            }
        }
        GovernanceProposalKind::PersonaUpdate | GovernanceProposalKind::WorkModeUpdate => {
            if request.target_person_id.is_some()
                || request.target_identity_person_id.is_some()
                || request.desired_beichen_core_enabled.is_some()
                || request.removal_destination_group_id.is_some()
            {
                return Err(invalid_request());
            }
        }
        GovernanceProposalKind::CanvasReplace | GovernanceProposalKind::BeichenCoreSwitch => {
            return Err(invalid_request());
        }
    }
    Ok(())
}


pub(crate) fn snapshot_eligible_status(status: &str) -> Result<bool, XingshiFormalError> {
    match status {
        "active" => Ok(true),
        "pending" | "removed" => Ok(false),
        _ => Err(integrity_error()),
    }
}

pub(crate) fn proposal_rule(
    kind: GovernanceProposalKind,
    voter_count: usize,
) -> Result<(GovernanceVoteRule, Option<usize>), XingshiFormalError> {
    if voter_count == 0 {
        return Err(invalid_request());
    }
    Ok(match kind {
        GovernanceProposalKind::AddExternalCoreAdmin
        | GovernanceProposalKind::RemoveExternalCoreAdmin => {
            (GovernanceVoteRule::Unanimous, Some(voter_count))
        }
        GovernanceProposalKind::PersonaUpdate | GovernanceProposalKind::WorkModeUpdate => (
            GovernanceVoteRule::StrictTwoThirds,
            Some((2 * voter_count) / 3 + 1),
        ),
        GovernanceProposalKind::CanvasReplace | GovernanceProposalKind::BeichenCoreSwitch => {
            return Err(invalid_request());
        }
    })
}

pub(crate) fn new_proposal_id(request: &CreateGovernanceProposalRequest, revision: i64) -> String {
    let sequence = GOVERNANCE_PROPOSAL_ID_SEQUENCE.fetch_add(1, Ordering::Relaxed);
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |duration| duration.as_nanos());
    let mut hash = Sha256::new();
    hash.update(b"beichen.governance.proposal.v1\0");
    hash.update(request.kind.as_str().as_bytes());
    hash.update([0]);
    hash.update(request.candidate_sha256.as_bytes());
    hash.update([0]);
    hash.update(request.target_person_id.as_deref().unwrap_or("").as_bytes());
    hash.update([0]);
    hash.update(
        request
            .target_identity_person_id
            .as_deref()
            .unwrap_or("")
            .as_bytes(),
    );
    hash.update([0]);
    hash.update(revision.to_le_bytes());
    hash.update(sequence.to_le_bytes());
    hash.update(now.to_le_bytes());
    format!("GVP_{:x}", hash.finalize())
}


pub(crate) fn decision_state(
    proposal: &GovernanceProposalRecord,
) -> Result<Option<GovernanceProposalState>, XingshiFormalError> {
    let yes = proposal
        .votes
        .iter()
        .filter(|vote| vote.decision == GovernanceVoteDecision::Yes)
        .count();
    let no = proposal.votes.len().saturating_sub(yes);
    if proposal.votes.len() > proposal.voters.len() {
        return Err(integrity_error());
    }
    let remaining = proposal.voters.len() - proposal.votes.len();
    Ok(match proposal.vote_rule {
        GovernanceVoteRule::Unanimous => {
            if no > 0 {
                Some(GovernanceProposalState::Rejected)
            } else if yes == proposal.voters.len() {
                Some(GovernanceProposalState::Approved)
            } else {
                None
            }
        }
        GovernanceVoteRule::StrictTwoThirds => {
            let required = proposal
                .required_approvals
                .map(|value| value as usize)
                .ok_or_else(integrity_error)?;
            if yes >= required {
                Some(GovernanceProposalState::Approved)
            } else if yes + remaining < required {
                Some(GovernanceProposalState::Rejected)
            } else {
                None
            }
        }
        GovernanceVoteRule::AllVotersMajority => {
            if proposal.votes.len() == proposal.voters.len() {
                Some(if yes > no {
                    GovernanceProposalState::Approved
                } else {
                    GovernanceProposalState::Rejected
                })
            } else {
                None
            }
        }
    })
}

pub(crate) fn parse_vote_rule(value: &str) -> Result<GovernanceVoteRule, XingshiFormalError> {
    match value {
        "unanimous" => Ok(GovernanceVoteRule::Unanimous),
        "strict_two_thirds" => Ok(GovernanceVoteRule::StrictTwoThirds),
        "all_voters_majority" => Ok(GovernanceVoteRule::AllVotersMajority),
        _ => Err(integrity_error()),
    }
}

pub(crate) fn parse_proposal_state(value: &str) -> Result<GovernanceProposalState, XingshiFormalError> {
    match value {
        "pending" => Ok(GovernanceProposalState::Pending),
        "approved" => Ok(GovernanceProposalState::Approved),
        "rejected" => Ok(GovernanceProposalState::Rejected),
        "expired" => Ok(GovernanceProposalState::Expired),
        "invalidated" => Ok(GovernanceProposalState::Invalidated),
        "applying" => Ok(GovernanceProposalState::Applying),
        "applied" => Ok(GovernanceProposalState::Applied),
        "apply_failed" => Ok(GovernanceProposalState::ApplyFailed),
        _ => Err(integrity_error()),
    }
}

pub(crate) fn validate_identity_person_id(value: &str) -> Result<(), XingshiFormalError> {
    if value.len() == 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
    {
        Ok(())
    } else {
        Err(invalid_request())
    }
}

pub(crate) fn validate_sha256(value: &str) -> Result<(), XingshiFormalError> {
    if value.len() == 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
    {
        Ok(())
    } else {
        Err(invalid_request())
    }
}

pub(crate) fn validate_bounded_text(value: &str, max_len: usize) -> Result<(), XingshiFormalError> {
    if value.trim().is_empty() || value.len() > max_len || value.chars().any(char::is_control) {
        Err(invalid_request())
    } else {
        Ok(())
    }
}

pub(crate) fn validate_verified_vote_receipt(
    receipt: &VerifiedExternalVoteReceipt,
) -> Result<(), XingshiFormalError> {
    validate_identifier(&receipt.receipt_id, 128)?;
    validate_person_id(&receipt.person_id)?;
    validate_identifier(&receipt.proposal_id, 128)?;
    validate_sha256(&receipt.candidate_sha256)?;
    if receipt.credential_revision == 0
        || receipt.issued_at_unix_ms == 0
        || receipt.expires_at_unix_ms <= receipt.issued_at_unix_ms
    {
        Err(invalid_request())
    } else {
        Ok(())
    }
}

pub(crate) fn unix_time_ms() -> Result<u64, XingshiFormalError> {
    let millis = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|_| integrity_error())?
        .as_millis();
    u64::try_from(millis).map_err(|_| integrity_error())
}


pub(crate) fn deterministic_apply_receipt_id(
    proposal_id: &str,
    candidate_sha256: &str,
    governance_revision: u64,
    outcome: &str,
    owner_receipt_sha256: &str,
) -> String {
    let mut hash = Sha256::new();
    for field in [
        "beichen.governance.apply-receipt.v1",
        proposal_id,
        candidate_sha256,
        outcome,
        owner_receipt_sha256,
    ] {
        hash.update(field.as_bytes());
        hash.update([0]);
    }
    hash.update(governance_revision.to_le_bytes());
    let digest = format!("{:x}", hash.finalize());
    format!("APR_{}", &digest[..40])
}

pub(crate) const fn is_content_proposal(kind: GovernanceProposalKind) -> bool {
    matches!(
        kind,
        GovernanceProposalKind::PersonaUpdate
            | GovernanceProposalKind::WorkModeUpdate
            | GovernanceProposalKind::CanvasReplace
    )
}

pub(crate) const fn override_adoption_allowed(kind: GovernanceProposalKind) -> bool {
    matches!(
        kind,
        GovernanceProposalKind::PersonaUpdate | GovernanceProposalKind::WorkModeUpdate
    )
}

pub(crate) fn require_reauth_purpose(
    actual: GovernanceReauthPurpose,
    expected: GovernanceReauthPurpose,
) -> Result<(), XingshiFormalError> {
    if actual == expected {
        Ok(())
    } else {
        Err(XingshiFormalError::new(
            XingshiFormalErrorKind::InvalidTransition,
        ))
    }
}

pub(crate) fn apply_command_from_proposal(proposal: &GovernanceProposalRecord) -> GovernanceApplyCommand {
    GovernanceApplyCommand {
        proposal_id: proposal.proposal_id.clone(),
        kind: proposal.kind,
        candidate_ref: proposal.candidate_ref.clone(),
        candidate_sha256: proposal.candidate_sha256.clone(),
        candidate_byte_length: proposal.candidate_byte_length,
        base_revision: proposal.base_revision.clone(),
        governance_revision: proposal.governance_revision,
    }
}


pub(crate) fn validate_group_id(value: &str) -> Result<(), XingshiFormalError> {
    if value.len() == 30
        && value.starts_with("PGR_")
        && value[4..].bytes().all(|byte| {
            matches!(byte, b'0'..=b'9' | b'A'..=b'H' | b'J'..=b'N' | b'P'..=b'T' | b'V'..=b'Z')
        })
    {
        Ok(())
    } else {
        Err(invalid_request())
    }
}

pub(crate) fn validate_person_id(value: &str) -> Result<(), XingshiFormalError> {
    if value.starts_with("PID_") {
        validate_identifier(value, 160)
    } else {
        Err(invalid_request())
    }
}

pub(crate) fn validate_credential_record_id(value: &str) -> Result<(), XingshiFormalError> {
    if value.len() == 37
        && value.starts_with("gcred")
        && value[5..]
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
    {
        Ok(())
    } else {
        Err(invalid_request())
    }
}

pub(crate) fn validate_identifier(value: &str, max_len: usize) -> Result<(), XingshiFormalError> {
    if !value.is_empty()
        && value.len() <= max_len
        && value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b':' | b'/')
        })
    {
        Ok(())
    } else {
        Err(invalid_request())
    }
}


pub(crate) fn governance_settings_page_bounds(
    limit: u32,
    offset: u64,
) -> Result<(i64, i64), XingshiFormalError> {
    if !(1..=100).contains(&limit) || offset > MAX_JAVASCRIPT_SAFE_INTEGER {
        return Err(invalid_request());
    }
    Ok((
        i64::from(limit),
        i64::try_from(offset).map_err(|_| invalid_request())?,
    ))
}

pub(crate) fn require_page_offset(total: u64, offset: u64) -> Result<(), XingshiFormalError> {
    if (total == 0 && offset == 0) || (total > 0 && offset < total) {
        Ok(())
    } else {
        Err(invalid_request())
    }
}

pub(crate) fn invalid_request() -> XingshiFormalError {
    XingshiFormalError::new(XingshiFormalErrorKind::InvalidRequest)
}

pub(crate) fn integrity_error() -> XingshiFormalError {
    XingshiFormalError::new(XingshiFormalErrorKind::StorageIntegrity)
}

