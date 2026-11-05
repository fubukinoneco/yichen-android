use serde::{Deserialize, Serialize};

use crate::validation::validate_identifier;
use crate::{ContractValidationError, ErrorEnvelope, TaskProgress};

pub const TRANSFER_CHUNK_BYTES: u32 = 1_048_576;
pub const TRANSFER_DEFAULT_CONCURRENCY: u32 = 2;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum TransferDirection {
    LocalCopy,
    Upload,
    Download,
    DeviceCopy,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum TransferState {
    Created,
    Queued,
    Transferring,
    Paused,
    Verifying,
    Committing,
    Completed,
    Failed,
    Cancelled,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct LocalTransferRequest {
    pub transfer_id: String,
    pub source_reference_id: String,
    pub target_reference_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct RemoteDownloadRequest {
    pub transfer_id: String,
    pub source_workspace_id: String,
    pub source_object_id: String,
    pub target_reference_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct TransferRecord {
    pub transfer_id: String,
    pub job_id: String,
    pub direction: TransferDirection,
    pub state: TransferState,
    pub source_reference_id: String,
    pub target_reference_id: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub size_bytes: u64,
    pub progress: TaskProgress,
    pub error: Option<ErrorEnvelope>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
}

impl LocalTransferRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("transfer_id", &self.transfer_id)?;
        validate_identifier("source_reference_id", &self.source_reference_id)?;
        validate_identifier("target_reference_id", &self.target_reference_id)?;
        if self.source_reference_id == self.target_reference_id {
            return Err(ContractValidationError::new(
                "target_reference_id",
                "must differ from source",
            ));
        }
        Ok(())
    }
}

impl RemoteDownloadRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("transfer_id", &self.transfer_id)?;
        validate_identifier("source_workspace_id", &self.source_workspace_id)?;
        validate_identifier("source_object_id", &self.source_object_id)?;
        validate_identifier("target_reference_id", &self.target_reference_id)
    }
}

impl TransferRecord {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("transfer_id", &self.transfer_id)?;
        validate_identifier("job_id", &self.job_id)?;
        validate_identifier("source_reference_id", &self.source_reference_id)?;
        validate_identifier("target_reference_id", &self.target_reference_id)?;
        self.progress.validate()?;
        if self.revision == 0
            || self.progress.total_units != Some(self.size_bytes)
            || (self.state == TransferState::Failed) != self.error.is_some()
        {
            return Err(ContractValidationError::new(
                "transfer_record",
                "contains inconsistent state, progress, error, or revision",
            ));
        }
        if let Some(error) = &self.error {
            error.validate()?;
        }
        Ok(())
    }
}
