use serde::{Deserialize, Serialize};

use crate::ContractValidationError;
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
    pub content_fingerprint: String,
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

impl MediaSourceOpenResult {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("source_id", &self.source_id)?;
        if self.content_fingerprint.len() != 64
            || !self
                .content_fingerprint
                .bytes()
                .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
        {
            return Err(ContractValidationError::new(
                "content_fingerprint",
                "must be one lowercase SHA-256 fingerprint",
            ));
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
            content_fingerprint: "a".repeat(64),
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
