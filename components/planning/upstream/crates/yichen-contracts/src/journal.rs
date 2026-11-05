use serde::{Deserialize, Serialize};

use crate::validation::validate_identifier;
use crate::{
    ContractValidationError, PageEnvelope, PageRequest, RevisionedWritePrecondition,
    TextEditorContent, TextEditorFormat,
};

pub const JOURNAL_MAX_TITLE_BYTES: usize = 256;
pub const JOURNAL_MAX_BODY_BYTES: usize = 1_048_576;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalEntry {
    pub entry_id: String,
    pub title: String,
    pub content: TextEditorContent,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub created_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub updated_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalEntrySummary {
    pub entry_id: String,
    pub title: String,
    pub body_preview: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub updated_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum JournalListSort {
    UpdatedDesc,
    UpdatedAsc,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum JournalFormatFilter {
    PlainText,
    Markdown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalListFilters {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub format: Option<JournalFormatFilter>,
    #[cfg_attr(feature = "typescript", ts(type = "number | null"))]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub updated_after_unix_ms: Option<u64>,
    #[cfg_attr(feature = "typescript", ts(type = "number | null"))]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub updated_before_unix_ms: Option<u64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalCreateRequest {
    pub title: String,
    pub content: TextEditorContent,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalGetRequest {
    pub entry_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalSaveRequest {
    pub precondition: RevisionedWritePrecondition,
    pub title: String,
    pub content: TextEditorContent,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalDeleteRequest {
    pub precondition: RevisionedWritePrecondition,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalDeleteResult {
    pub entry_id: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub deleted_revision: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub deleted_at_unix_ms: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct JournalListRequest {
    pub page: PageRequest,
    pub search: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub filters: Option<JournalListFilters>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sort: Option<JournalListSort>,
}

pub type JournalListResult = PageEnvelope<JournalEntrySummary>;

impl JournalEntry {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("entry_id", &self.entry_id)?;
        validate_entry_fields(&self.title, &self.content)?;
        if self.created_at_unix_ms == 0
            || self.updated_at_unix_ms < self.created_at_unix_ms
            || self.revision == 0
        {
            return Err(ContractValidationError::new(
                "journal_entry",
                "contains invalid timestamps or revision",
            ));
        }
        Ok(())
    }
}

impl JournalCreateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_entry_fields(&self.title, &self.content)
    }
}

impl JournalGetRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("entry_id", &self.entry_id)
    }
}

impl JournalSaveRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_journal_precondition(&self.precondition)?;
        validate_entry_fields(&self.title, &self.content)
    }
}

impl JournalDeleteRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_journal_precondition(&self.precondition)
    }
}

impl JournalDeleteResult {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("entry_id", &self.entry_id)?;
        if self.deleted_revision == 0 || self.deleted_at_unix_ms == 0 {
            return Err(ContractValidationError::new(
                "journal_delete",
                "must identify a committed deleted revision",
            ));
        }
        Ok(())
    }
}

impl JournalListRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        self.page.validate()?;
        if self.page.limit > 100 {
            return Err(ContractValidationError::new(
                "page.limit",
                "must not exceed 100 journal entries",
            ));
        }
        if let Some(search) = &self.search
            && (search.trim().is_empty() || search.len() > 256 || search.contains('\0'))
        {
            return Err(ContractValidationError::new(
                "search",
                "must contain bounded non-blank text",
            ));
        }
        if let Some(filters) = &self.filters {
            filters.validate()?;
        }
        Ok(())
    }
}

impl JournalListFilters {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        if self.updated_after_unix_ms == Some(0)
            || self.updated_before_unix_ms == Some(0)
            || self
                .updated_after_unix_ms
                .zip(self.updated_before_unix_ms)
                .is_some_and(|(after, before)| after > before)
        {
            return Err(ContractValidationError::new(
                "filters.updated_range",
                "must be a valid bounded range",
            ));
        }
        Ok(())
    }
}

fn validate_entry_fields(
    title: &str,
    content: &TextEditorContent,
) -> Result<(), ContractValidationError> {
    if title.trim().is_empty() || title.len() > JOURNAL_MAX_TITLE_BYTES || title.contains('\0') {
        return Err(ContractValidationError::new(
            "title",
            "must contain a bounded non-blank title",
        ));
    }
    if !matches!(
        content.format,
        TextEditorFormat::PlainText | TextEditorFormat::Markdown
    ) || content.rich_document.is_some()
        || content.text.len() > JOURNAL_MAX_BODY_BYTES
        || content.text.contains('\0')
    {
        return Err(ContractValidationError::new(
            "content",
            "must contain bounded plain text or Markdown",
        ));
    }
    Ok(())
}

fn validate_journal_precondition(
    precondition: &RevisionedWritePrecondition,
) -> Result<(), ContractValidationError> {
    precondition.validate()?;
    if precondition.target_type != "journal.entry" {
        return Err(ContractValidationError::new(
            "precondition.target_type",
            "must target a journal entry",
        ));
    }
    validate_identifier("precondition.target_id", &precondition.target_id)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn journal_writes_are_revision_bound_and_reject_rich_documents() {
        let request = JournalSaveRequest {
            precondition: RevisionedWritePrecondition {
                target_type: "journal.entry".to_owned(),
                target_id: "entry-01".to_owned(),
                expected_revision: 1,
            },
            title: "Today".to_owned(),
            content: TextEditorContent {
                format: TextEditorFormat::Markdown,
                text: "# Notes".to_owned(),
                rich_document: None,
            },
        };
        assert!(request.validate().is_ok());
        let rich = JournalSaveRequest {
            content: TextEditorContent {
                format: TextEditorFormat::RichText,
                text: "Notes".to_owned(),
                rich_document: Some(serde_json::json!({"root": {}})),
            },
            ..request
        };
        assert!(rich.validate().is_err());
    }

    #[test]
    fn journal_delete_is_revision_bound_and_journal_only() {
        let request = JournalDeleteRequest {
            precondition: RevisionedWritePrecondition {
                target_type: "journal.entry".to_owned(),
                target_id: "entry-01".to_owned(),
                expected_revision: 2,
            },
        };
        assert!(request.validate().is_ok());

        let wrong_target = JournalDeleteRequest {
            precondition: RevisionedWritePrecondition {
                target_type: "system.log".to_owned(),
                ..request.precondition
            },
        };
        assert!(wrong_target.validate().is_err());
    }

    #[test]
    fn journal_list_filters_are_bounded_and_summary_only() {
        let request = JournalListRequest {
            page: PageRequest {
                cursor: None,
                limit: 50,
            },
            search: Some("reading".to_owned()),
            filters: Some(JournalListFilters {
                format: Some(JournalFormatFilter::Markdown),
                updated_after_unix_ms: Some(10),
                updated_before_unix_ms: Some(20),
            }),
            sort: Some(JournalListSort::UpdatedAsc),
        };
        assert!(request.validate().is_ok());
        let encoded = serde_json::to_string(&JournalEntrySummary {
            entry_id: "entry-01".to_owned(),
            title: "Title".to_owned(),
            body_preview: "Preview".to_owned(),
            updated_at_unix_ms: 20,
            revision: 1,
        })
        .expect("summary json");
        assert!(!encoded.contains("content"));
    }
}
