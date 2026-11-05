#![forbid(unsafe_code)]

#[path = "upstream/error.rs"]
pub mod error;
#[allow(dead_code)]
mod original;
mod engine;

pub use engine::{AuthenticatedBinding, Authority, GovernanceRequest, Repository, RepositoryRequest, execute};
pub use error::{XingshiFormalError, XingshiFormalErrorKind};
pub use original::{GovernanceApplyCommand, GovernanceApplyReceiptRecord, GovernanceProposalKind,
    GovernanceProposalRecord, GovernanceProposalState, GovernanceVoteDecision, GovernanceVoteRecord,
    GovernanceVoteRule, GovernanceVoterSnapshot};

pub fn repository_failure(code: i32) -> XingshiFormalError {
    let kind = match code {
        2 => XingshiFormalErrorKind::StorageIntegrity,
        3 => XingshiFormalErrorKind::Conflict,
        4 => XingshiFormalErrorKind::NotFound,
        5 => XingshiFormalErrorKind::InvalidTransition,
        _ => XingshiFormalErrorKind::StorageUnavailable,
    };
    XingshiFormalError::new(kind)
}

#[cfg(test)]
mod tests;
