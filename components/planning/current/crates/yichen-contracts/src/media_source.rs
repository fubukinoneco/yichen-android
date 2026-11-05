use serde::{Deserialize, Serialize};

use crate::{
    ContractValidationError, LocalFileListRequest, WorkspaceTransferDownloadRequest,
    LOCAL_FILE_REMOTE_PAGE_MAX,
};
use crate::validation::{validate_identifier, validate_namespace};

pub const MEDIA_SOURCE_MAX_DISPLAY_NAME_CHARS: usize = 256;
pub const MEDIA_SOURCE_MAX_MIME_TYPE_BYTES: usize = 128;
pub const MEDIA_SOURCE_MAX_PROVIDER_ID_CHARS: usize = 64;
pub const MEDIA_SOURCE_MAX_PROVIDER_REF_BYTES: usize = 512;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum MediaSourceKind {
    Audio,
    Video,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct MediaSourceOpenRequest {
    pub component_id: String,
    pub instance_id: String,
    pub reference_id: String,
    pub kind: MediaSourceKind,
    pub display_name: String,
    pub mime_type: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct MediaSourceOpenResult {
    pub source_id: String,
    pub url: String,
    /// None is a playable source whose content has not yet been hashed.
    pub content_fingerprint: Option<String>,
    pub display_name: String,
    pub mime_type: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub size_bytes: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub expires_at_unix_ms: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(deny_unknown_fields)]
pub struct CanonicalFileMediaSourceOpenRequest {
    pub component_id: String,
    pub instance_id: String,
    pub call_id: String,
    pub directory_ref: String,
    pub cursor: Option<String>,
    pub entry_ref: String,
    pub expected_revision: String,
    pub kind: MediaSourceKind,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(deny_unknown_fields)]
pub struct CanonicalFileMediaSourceOpenResult {
    pub source: MediaSourceOpenResult,
    pub resources_draining: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct MediaSourceReleaseRequest {
    pub component_id: String,
    pub instance_id: String,
    pub source_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct MediaSourceReleaseResult {
    pub source_id: String,
    pub released: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct MediaSourceFingerprintRequest {
    pub component_id: String,
    pub instance_id: String,
    pub source_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct MediaSourceFingerprintResult {
    pub source_id: String,
    pub content_fingerprint: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct NetworkMediaSourceOpenRequest {
    pub component_id: String,
    pub instance_id: String,
    pub provider_id: String,
    pub provider_ref: String,
    pub kind: MediaSourceKind,
    pub display_name: String,
    pub mime_type: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct NetworkMediaSourceOpenResult {
    pub source_id: String,
    pub url: String,
    pub display_name: String,
    pub mime_type: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub size_bytes: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub expires_at_unix_ms: u64,
}

impl MediaSourceOpenRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("component_id", &self.component_id)?;
        validate_identifier("instance_id", &self.instance_id)?;
        validate_identifier("reference_id", &self.reference_id)?;
        validate_display_name(&self.display_name)?;
        validate_mime_type(self.kind, &self.mime_type)
    }
}

impl CanonicalFileMediaSourceOpenRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("component_id", &self.component_id)?;
        validate_identifier("instance_id", &self.instance_id)?;
        if self.call_id.is_empty()
            || self.call_id.len() > 96
            || !self.call_id.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')
            })
        {
            return Err(ContractValidationError::new(
                "call_id",
                "must be a bounded ASCII alphanumeric, underscore or hyphen identifier",
            ));
        }
        LocalFileListRequest {
            directory_ref: self.directory_ref.clone(),
            cursor: self.cursor.clone(),
            page_size: LOCAL_FILE_REMOTE_PAGE_MAX,
        }
        .validate()?;
        WorkspaceTransferDownloadRequest {
            workspace_id: "source".into(),
            entry_ref: self.entry_ref.clone(),
            expected_revision: self.expected_revision.clone(),
            expected_total_bytes: 0,
            destination_item_ref: "media".into(),
            destination_choice: None,
            name: "media".into(),
            operation_id: self.call_id.clone(),
        }
        .validate()
    }
}

impl CanonicalFileMediaSourceOpenResult {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        self.source.validate()?;
        validate_fingerprint(self.source.content_fingerprint.as_deref().ok_or_else(|| {
            ContractValidationError::new(
                "content_fingerprint",
                "must contain the completed receipt SHA-256 fingerprint",
            )
        })?)
    }
}

impl MediaSourceOpenResult {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("source_id", &self.source_id)?;
        if let Some(fingerprint) = &self.content_fingerprint {
            validate_fingerprint(fingerprint)?;
        }
        validate_display_name(&self.display_name)?;
        let kind = if self.mime_type.starts_with("audio/") {
            MediaSourceKind::Audio
        } else {
            MediaSourceKind::Video
        };
        validate_mime_type(kind, &self.mime_type)?;
        if self.size_bytes == 0 || self.expires_at_unix_ms == 0 {
            return Err(ContractValidationError::new(
                "media_source",
                "must describe a non-empty expiring source",
            ));
        }
        if self.url.len() > 1_024
            || !(self.url.starts_with("http://yichen-media.localhost/")
                || self.url.starts_with("yichen-media://localhost/"))
            || self.url.chars().any(char::is_whitespace)
        {
            return Err(ContractValidationError::new(
                "url",
                "must use the managed media protocol",
            ));
        }
        Ok(())
    }
}

impl MediaSourceReleaseRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("component_id", &self.component_id)?;
        validate_identifier("instance_id", &self.instance_id)?;
        validate_identifier("source_id", &self.source_id)
    }
}

impl MediaSourceReleaseResult {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("source_id", &self.source_id)
    }
}

impl MediaSourceFingerprintRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("component_id", &self.component_id)?;
        validate_identifier("instance_id", &self.instance_id)?;
        validate_identifier("source_id", &self.source_id)
    }
}

impl MediaSourceFingerprintResult {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("source_id", &self.source_id)?;
        validate_fingerprint(&self.content_fingerprint)
    }
}

fn validate_fingerprint(value: &str) -> Result<(), ContractValidationError> {
    if value.len() != 64 || !value.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)) {
        return Err(ContractValidationError::new(
            "content_fingerprint", "must be one lowercase SHA-256 fingerprint"));
    }
    Ok(())
}

impl NetworkMediaSourceOpenRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("component_id", &self.component_id)?;
        validate_identifier("instance_id", &self.instance_id)?;
        validate_provider_id(&self.provider_id)?;
        validate_provider_ref(&self.provider_ref)?;
        validate_display_name(&self.display_name)?;
        validate_mime_type(self.kind, &self.mime_type)
    }
}

impl NetworkMediaSourceOpenResult {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("source_id", &self.source_id)?;
        validate_display_name(&self.display_name)?;
        let kind = if self.mime_type.starts_with("audio/") {
            MediaSourceKind::Audio
        } else {
            MediaSourceKind::Video
        };
        validate_mime_type(kind, &self.mime_type)?;
        if self.size_bytes == 0 || self.expires_at_unix_ms == 0 {
            return Err(ContractValidationError::new(
                "media_source",
                "must describe a non-empty expiring source",
            ));
        }
        if self.url.len() > 1_024
            || !(self.url.starts_with("http://yichen-media.localhost/")
                || self.url.starts_with("yichen-media://localhost/"))
            || self.url.chars().any(char::is_whitespace)
        {
            return Err(ContractValidationError::new(
                "url",
                "must use the managed media protocol",
            ));
        }
        Ok(())
    }
}

fn validate_provider_id(value: &str) -> Result<(), ContractValidationError> {
    if value.is_empty() || value.len() > MEDIA_SOURCE_MAX_PROVIDER_ID_CHARS {
        return Err(ContractValidationError::new(
            "provider_id",
            "must be a bounded provider identifier",
        ));
    }
    if !value
        .bytes()
        .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_')
    {
        return Err(ContractValidationError::new(
            "provider_id",
            "must contain lowercase alphanumeric or underscore characters",
        ));
    }
    Ok(())
}

fn validate_provider_ref(value: &str) -> Result<(), ContractValidationError> {
    if value.is_empty() || value.len() > MEDIA_SOURCE_MAX_PROVIDER_REF_BYTES {
        return Err(ContractValidationError::new(
            "provider_ref",
            "must be a bounded provider reference",
        ));
    }
    if !value.is_ascii()
        || value
            .chars()
            .any(|ch| ch.is_whitespace() || ch.is_control())
    {
        return Err(ContractValidationError::new(
            "provider_ref",
            "must be ASCII without whitespace or control characters",
        ));
    }
    Ok(())
}

fn validate_display_name(value: &str) -> Result<(), ContractValidationError> {
    if value.trim().is_empty()
        || value.chars().count() > MEDIA_SOURCE_MAX_DISPLAY_NAME_CHARS
        || value.contains('\0')
    {
        return Err(ContractValidationError::new(
            "display_name",
            "must contain bounded non-blank text",
        ));
    }
    Ok(())
}

fn validate_mime_type(kind: MediaSourceKind, value: &str) -> Result<(), ContractValidationError> {
    let expected_prefix = match kind {
        MediaSourceKind::Audio => "audio/",
        MediaSourceKind::Video => "video/",
    };
    if value.len() > MEDIA_SOURCE_MAX_MIME_TYPE_BYTES
        || !value.starts_with(expected_prefix)
        || value.len() == expected_prefix.len()
        || !value.is_ascii()
        || value
            .bytes()
            .any(|byte| byte.is_ascii_whitespace() || byte.is_ascii_control())
    {
        return Err(ContractValidationError::new(
            "mime_type",
            "must be one bounded media type matching the requested kind",
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn canonical_request() -> CanonicalFileMediaSourceOpenRequest {
        CanonicalFileMediaSourceOpenRequest {
            component_id: "yichen.video_player".into(),
            instance_id: "instance-01".into(),
            call_id: "canonical-open_01".into(),
            directory_ref: "a".repeat(64),
            cursor: Some("B".repeat(64)),
            entry_ref: "c".repeat(64),
            expected_revision: "original-file-revision/v1:2".into(),
            kind: MediaSourceKind::Video,
        }
    }

    #[test]
    fn canonical_file_open_reuses_original_list_and_download_validators() {
        let request = canonical_request();
        assert!(request.validate().is_ok());
        for call_id in ["".to_owned(), "a".repeat(97), "call/other".into(), "not ascii\u{e9}".into()] {
            assert!(CanonicalFileMediaSourceOpenRequest {
                call_id,
                ..request.clone()
            }
            .validate()
            .is_err());
        }
        assert!(CanonicalFileMediaSourceOpenRequest {
            call_id: "a".repeat(96),
            cursor: None,
            ..request.clone()
        }
        .validate()
        .is_ok());
        assert!(CanonicalFileMediaSourceOpenRequest {
            expected_revision: "revision with space".into(),
            ..request.clone()
        }
        .validate()
        .is_err());
        assert!(CanonicalFileMediaSourceOpenRequest {
            directory_ref: "host/path".into(),
            ..request.clone()
        }
        .validate()
        .is_err());
        assert!(CanonicalFileMediaSourceOpenRequest {
            cursor: Some("cursor-from-another-protocol".into()),
            ..request.clone()
        }
        .validate()
        .is_err());
        assert!(CanonicalFileMediaSourceOpenRequest {
            entry_ref: "not-an-entry".into(),
            ..request.clone()
        }
        .validate()
        .is_err());
        assert!(CanonicalFileMediaSourceOpenRequest {
            component_id: "owner".into(),
            ..request
        }
        .validate()
        .is_err());
    }

    #[test]
    fn canonical_file_open_rejects_non_locator_fields() {
        let original = serde_json::to_value(canonical_request()).expect("serialize");
        assert!(serde_json::from_value::<CanonicalFileMediaSourceOpenRequest>(original.clone()).is_ok());
        for field in ["path", "url", "provider_id", "provider_ref", "display_name", "mime_type",
            "expected_total_bytes", "sha256", "member_id", "actor"] {
            let mut forged = original.clone();
            forged[field] = serde_json::json!("renderer-supplied");
            assert!(serde_json::from_value::<CanonicalFileMediaSourceOpenRequest>(forged).is_err(), "{field}");
        }
    }

    #[test]
    fn canonical_file_open_result_requires_receipt_sha_and_closed_drain_fact() {
        let result = CanonicalFileMediaSourceOpenResult {
            source: MediaSourceOpenResult {
                source_id: "completed-source-01".into(),
                url: "http://yichen-media.localhost/completed-source-01".into(),
                content_fingerprint: Some("a".repeat(64)),
                display_name: "demo.mp4".into(),
                mime_type: "video/mp4".into(),
                size_bytes: 5_000_000_000,
                expires_at_unix_ms: 100,
            },
            resources_draining: true,
        };
        assert!(result.validate().is_ok());
        assert!(CanonicalFileMediaSourceOpenResult {
            source: MediaSourceOpenResult { content_fingerprint: None, ..result.source.clone() },
            ..result.clone()
        }.validate().is_err());
        assert!(CanonicalFileMediaSourceOpenResult {
            source: MediaSourceOpenResult { url: "https://host/private.mp4".into(), ..result.source.clone() },
            ..result.clone()
        }.validate().is_err());
        let original = serde_json::to_value(result).expect("serialize");
        for drain in [serde_json::Value::Null, serde_json::json!("true"), serde_json::json!(1)] {
            let mut forged = original.clone();
            forged["resources_draining"] = drain;
            assert!(serde_json::from_value::<CanonicalFileMediaSourceOpenResult>(forged).is_err());
        }
        let mut forged = original;
        forged["completed"] = serde_json::json!(true);
        assert!(serde_json::from_value::<CanonicalFileMediaSourceOpenResult>(forged).is_err());
    }

    #[test]
    fn open_request_keeps_paths_out_and_enforces_kind() {
        let request = MediaSourceOpenRequest {
            component_id: "yichen.video_player".to_owned(),
            instance_id: "instance-01".to_owned(),
            reference_id: "file-ref-01".to_owned(),
            kind: MediaSourceKind::Video,
            display_name: "demo.mp4".to_owned(),
            mime_type: "video/mp4".to_owned(),
        };
        assert!(request.validate().is_ok());
        assert!(
            !serde_json::to_string(&request)
                .expect("serialize")
                .contains("path")
        );

        let invalid = MediaSourceOpenRequest {
            mime_type: "audio/mpeg".to_owned(),
            ..request
        };
        assert!(invalid.validate().is_err());
    }

    #[test]
    fn result_only_accepts_the_managed_protocol() {
        let result = MediaSourceOpenResult {
            source_id: "file-ref-playback".to_owned(),
            url: "http://yichen-media.localhost/file-ref-playback".to_owned(),
            content_fingerprint: Some("a".repeat(64)),
            display_name: "track.flac".to_owned(),
            mime_type: "audio/flac".to_owned(),
            size_bytes: 42,
            expires_at_unix_ms: 100,
        };
        assert!(result.validate().is_ok());
        assert!(
            MediaSourceOpenResult {
                url: "file:///private/track.flac".to_owned(),
                ..result
            }
            .validate()
            .is_err()
        );
    }

    #[test]
    fn pending_content_identity_does_not_block_managed_playback() {
        let result = MediaSourceOpenResult {
            source_id: "local-source-01".into(),
            url: "http://yichen-media.localhost/local-source-01".into(),
            content_fingerprint: None,
            display_name: "demo.mp4".into(),
            mime_type: "video/mp4".into(),
            size_bytes: 42,
            expires_at_unix_ms: 100,
        };
        assert!(result.validate().is_ok());
        assert!(serde_json::to_string(&result).expect("serialize").contains("\"content_fingerprint\":null"));
        assert!(MediaSourceOpenResult { content_fingerprint: Some("local".into()), ..result }.validate().is_err());
        assert!(MediaSourceFingerprintResult { source_id: "local-source-01".into(), content_fingerprint: "a".repeat(64) }.validate().is_ok());
        assert!(MediaSourceFingerprintResult { source_id: "local-source-01".into(), content_fingerprint: "local".into() }.validate().is_err());
    }

    #[test]
    fn network_open_request_keeps_provider_bounds_and_paths_out() {
        let request = NetworkMediaSourceOpenRequest {
            component_id: "yichen.video_player".to_owned(),
            instance_id: "instance-01".to_owned(),
            provider_id: "bilibili".to_owned(),
            provider_ref: "stream-8f3a".to_owned(),
            kind: MediaSourceKind::Video,
            display_name: "demo.mp4".to_owned(),
            mime_type: "video/mp4".to_owned(),
        };
        assert!(request.validate().is_ok());
        assert!(
            !serde_json::to_string(&request)
                .expect("serialize")
                .contains("path")
        );
        assert!(
            NetworkMediaSourceOpenRequest {
                provider_id: "Bilibili".to_owned(),
                ..request.clone()
            }
            .validate()
            .is_err()
        );
        assert!(
            NetworkMediaSourceOpenRequest {
                provider_ref: "stream token".to_owned(),
                ..request
            }
            .validate()
            .is_err()
        );
    }

    #[test]
    fn network_open_result_only_accepts_the_managed_protocol() {
        let result = NetworkMediaSourceOpenResult {
            source_id: "stream-8f3a".to_owned(),
            url: "http://yichen-media.localhost/stream-8f3a".to_owned(),
            display_name: "track.flac".to_owned(),
            mime_type: "audio/flac".to_owned(),
            size_bytes: 42,
            expires_at_unix_ms: 100,
        };
        assert!(result.validate().is_ok());
        assert!(
            NetworkMediaSourceOpenResult {
                url: "https://example.com/stream".to_owned(),
                ..result
            }
            .validate()
            .is_err()
        );
    }
}
