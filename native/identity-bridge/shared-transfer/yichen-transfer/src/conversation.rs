use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use getrandom::fill;
use serde::Serialize;
use yichen_contracts::{
    BEICHEN_CONVERSATION_MAX_ATTACHMENT_BYTES, BEICHEN_CONVERSATION_MAX_ATTACHMENTS,
    BEICHEN_CONVERSATION_MAX_TOTAL_ATTACHMENT_BYTES, BEICHEN_CONVERSATION_MAX_VOICE_WAV_BYTES,
    BeichenConversationAttachment, BeichenConversationAttachmentCapability,
    BeichenConversationAttachmentSaveAsResult, BeichenConversationAttachmentSaveAsStatus,
    BeichenConversationMediaKind, FileReferenceCapability, FileReferenceKind,
    FileReferenceRootKind, LocalTransferRequest,
};
use yichen_files::{
    AllowedRootAccess, ControlledFileRegistry, FileAccessScope, FileReferenceLifetime,
    TrustedAllowedRootRegistration,
};

use crate::{
    LocalCopyOutcome, TransferError, TransferErrorKind, copy_local_file, replace_local_file,
};

const TEMPORARY_LIFETIME_MS: u64 = 24 * 60 * 60 * 1_000;
const SAVE_TARGET_LIFETIME_MS: u64 = 10 * 60 * 1_000;
const MAX_TEMPORARY_CACHE_ATTACHMENTS: usize = 128;
const MAX_TEMPORARY_CACHE_BYTES: u64 = 1024 * 1024 * 1024;
const PREVIEW_LIFETIME_MS: u64 = 30 * 60 * 1_000;
const MAX_ACTIVE_PREVIEWS_PER_PERSON: usize = 64;

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct ConversationAttachmentSidecarPayload {
    pub attachment_id: String,
    pub transfer_id: String,
    pub display_name: String,
    pub media_kind: BeichenConversationMediaKind,
    pub mime_type: Option<String>,
    pub size_bytes: u64,
    pub temporary: bool,
    pub local_path: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub capture_origin: Option<ConversationAttachmentCaptureOrigin>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ConversationAttachmentCaptureOrigin {
    DesktopMicrophone,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConversationAttachmentPreviewLease {
    pub preview_id: String,
    pub mime_type: String,
    pub size_bytes: u64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConversationAttachmentPreviewContent {
    pub mime_type: String,
    pub total_size_bytes: u64,
    pub range_start: u64,
    pub range_end: u64,
    pub bytes: Vec<u8>,
}

#[derive(Clone)]
struct StoredAttachment {
    person_id: String,
    reference_id: String,
    path: PathBuf,
    expires_at_unix_ms: Option<u64>,
    public: BeichenConversationAttachment,
    capture_origin: Option<ConversationAttachmentCaptureOrigin>,
}

#[derive(Clone)]
struct StoredPreview {
    person_id: String,
    attachment_id: String,
    expires_at_unix_ms: u64,
}

#[derive(Clone)]
struct PersonRoots {
    upload_root_id: String,
    favorite_root_id: String,
    upload_path: PathBuf,
    favorite_path: PathBuf,
}

#[derive(Default)]
struct ConversationAttachmentState {
    roots: HashMap<String, PersonRoots>,
    attachments: HashMap<String, StoredAttachment>,
    previews: HashMap<String, StoredPreview>,
}

/// Conversation-specific facade over YiChen's controlled file and transfer pipeline.
///
/// Public contracts never expose paths. Paths are materialized only for the local
/// Beichen sidecar after the person-scoped attachment reference has been checked.
pub struct ConversationAttachmentStore {
    beichen_root: PathBuf,
    registry: Arc<ControlledFileRegistry>,
    state: Mutex<ConversationAttachmentState>,
}

impl ConversationAttachmentStore {
    pub fn new(
        beichen_root: impl Into<PathBuf>,
        registry: Arc<ControlledFileRegistry>,
    ) -> Result<Self, TransferError> {
        let beichen_root = beichen_root.into();
        if !beichen_root.is_absolute() {
            return Err(TransferError::new(TransferErrorKind::InvalidRequest));
        }
        fs::create_dir_all(&beichen_root)
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        let beichen_root = beichen_root
            .canonicalize()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        purge_temporary_directories(&beichen_root)?;
        Ok(Self {
            beichen_root,
            registry,
            state: Mutex::new(ConversationAttachmentState::default()),
        })
    }

    pub fn stage_user_files(
        &self,
        person_id: &str,
        item_refs: &[String],
        now_unix_ms: u64,
    ) -> Result<Vec<BeichenConversationAttachment>, TransferError> {
        validate_person_id(person_id)?;
        self.purge_expired(now_unix_ms)?;
        if item_refs.is_empty() || item_refs.len() > BEICHEN_CONVERSATION_MAX_ATTACHMENTS {
            return Err(TransferError::new(TransferErrorKind::InvalidRequest));
        }
        if item_refs.iter().collect::<HashSet<_>>().len() != item_refs.len() {
            return Err(TransferError::new(TransferErrorKind::InvalidRequest));
        }
        let scope = scope(person_id)?;
        let roots = self.ensure_roots(person_id, &scope)?;
        let (cached_count, cached_bytes) = {
            let state = self
                .state
                .lock()
                .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            let temporary = state
                .attachments
                .values()
                .filter(|stored| stored.person_id == person_id && stored.public.temporary)
                .collect::<Vec<_>>();
            (
                temporary.len(),
                temporary
                    .iter()
                    .try_fold(0_u64, |total, stored| {
                        total.checked_add(stored.public.size_bytes)
                    })
                    .ok_or_else(|| TransferError::new(TransferErrorKind::StorageIntegrity))?,
            )
        };
        if cached_count.saturating_add(item_refs.len()) > MAX_TEMPORARY_CACHE_ATTACHMENTS {
            return Err(TransferError::new(TransferErrorKind::InvalidRequest));
        }
        let mut staged = Vec::with_capacity(item_refs.len());
        let mut total_bytes = 0_u64;
        for source_reference_id in item_refs {
            let mut issued_target: Option<(String, PathBuf)> = None;
            let result = (|| {
                let resolved = self
                    .registry
                    .resolve(
                        source_reference_id,
                        &scope,
                        FileReferenceCapability::Read,
                        now_unix_ms,
                    )
                    .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
                if resolved.kind() != FileReferenceKind::File {
                    return Err(TransferError::new(TransferErrorKind::FileRequired));
                }
                let size_bytes = resolved
                    .as_path()
                    .metadata()
                    .map_err(|_| TransferError::new(TransferErrorKind::IoFailure))?
                    .len();
                let next_total = total_bytes
                    .checked_add(size_bytes)
                    .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
                let next_cached = cached_bytes
                    .checked_add(next_total)
                    .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
                if size_bytes > BEICHEN_CONVERSATION_MAX_ATTACHMENT_BYTES
                    || next_total > BEICHEN_CONVERSATION_MAX_TOTAL_ATTACHMENT_BYTES
                    || next_cached > MAX_TEMPORARY_CACHE_BYTES
                {
                    return Err(TransferError::new(TransferErrorKind::InvalidRequest));
                }
                let display_name = safe_filename(&display_name(resolved.as_path())?, 255);
                let attachment_id = random_attachment_id()?;
                let transfer_id = random_id("transfer")?;
                let target_name = format!("{attachment_id}-{}", safe_filename(&display_name, 180));
                let target_path = roots.upload_path.join(&target_name);
                let expires_at_unix_ms = now_unix_ms
                    .checked_add(TEMPORARY_LIFETIME_MS)
                    .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
                let target = self
                    .registry
                    .issue_new_file_target(
                        &roots.upload_root_id,
                        Path::new(&target_name),
                        FileReferenceLifetime::Session { expires_at_unix_ms },
                        now_unix_ms,
                    )
                    .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
                issued_target = Some((target.reference_id.clone(), target_path.clone()));
                let request = LocalTransferRequest {
                    transfer_id: transfer_id.clone(),
                    source_reference_id: source_reference_id.clone(),
                    target_reference_id: target.reference_id.clone(),
                };
                match copy_local_file(&self.registry, &scope, &request, now_unix_ms, |_| Ok(true))?
                {
                    LocalCopyOutcome::Completed { size_bytes: copied } if copied == size_bytes => {}
                    _ => return Err(TransferError::new(TransferErrorKind::StorageIntegrity)),
                }
                Ok((
                    StoredAttachment {
                        person_id: person_id.to_owned(),
                        reference_id: target.reference_id,
                        path: target_path,
                        expires_at_unix_ms: Some(expires_at_unix_ms),
                        public: public_attachment(
                            attachment_id,
                            transfer_id,
                            display_name,
                            size_bytes,
                            true,
                        ),
                        capture_origin: None,
                    },
                    next_total,
                ))
            })();
            match result {
                Ok((attachment, next_total)) => {
                    total_bytes = next_total;
                    staged.push(attachment);
                }
                Err(error) => {
                    if let Some((reference_id, path)) = issued_target {
                        self.cleanup_reference(&reference_id, &path);
                    }
                    self.rollback(&staged);
                    return Err(error);
                }
            }
        }
        let mut state = self
            .state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        for attachment in &staged {
            state
                .attachments
                .insert(attachment.public.attachment_id.clone(), attachment.clone());
        }
        let attachments = staged
            .into_iter()
            .map(|attachment| attachment.public)
            .collect::<Vec<_>>();
        Ok(attachments)
    }

    pub fn stage_voice_wav(
        &self,
        person_id: &str,
        wav_bytes: &[u8],
        now_unix_ms: u64,
    ) -> Result<BeichenConversationAttachment, TransferError> {
        validate_person_id(person_id)?;
        if wav_bytes.len() < 44
            || wav_bytes.len() > BEICHEN_CONVERSATION_MAX_VOICE_WAV_BYTES
            || &wav_bytes[..4] != b"RIFF"
            || &wav_bytes[8..12] != b"WAVE"
        {
            return Err(TransferError::new(TransferErrorKind::InvalidRequest));
        }
        let scope = scope(person_id)?;
        let roots = self.ensure_roots(person_id, &scope)?;
        let capture_path = roots
            .upload_path
            .join(format!("voice-capture-{}.wav", random_id("capture")?));
        fs::write(&capture_path, wav_bytes)
            .map_err(|_| TransferError::new(TransferErrorKind::IoFailure))?;
        let result = self.stage_sidecar_file(
            person_id,
            &capture_path,
            Some("voice-input.wav"),
            now_unix_ms,
        );
        let _ = fs::remove_file(capture_path);
        let attachment = result?;
        let mut state = self
            .state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        let stored = state
            .attachments
            .get_mut(&attachment.attachment_id)
            .ok_or_else(|| TransferError::new(TransferErrorKind::StorageIntegrity))?;
        stored.capture_origin = Some(ConversationAttachmentCaptureOrigin::DesktopMicrophone);
        Ok(attachment)
    }

    pub fn stage_image_png(
        &self,
        person_id: &str,
        png_bytes: &[u8],
        now_unix_ms: u64,
    ) -> Result<BeichenConversationAttachment, TransferError> {
        validate_person_id(person_id)?;
        const PNG_SIGNATURE: &[u8; 8] = b"\x89PNG\r\n\x1a\n";
        if png_bytes.len() < 24
            || png_bytes.len() > BEICHEN_CONVERSATION_MAX_ATTACHMENT_BYTES as usize
            || &png_bytes[..8] != PNG_SIGNATURE
        {
            return Err(TransferError::new(TransferErrorKind::InvalidRequest));
        }
        let scope = scope(person_id)?;
        let roots = self.ensure_roots(person_id, &scope)?;
        let capture_path = roots
            .upload_path
            .join(format!("image-capture-{}.png", random_id("capture")?));
        fs::write(&capture_path, png_bytes)
            .map_err(|_| TransferError::new(TransferErrorKind::IoFailure))?;
        let result = self.stage_sidecar_file(
            person_id,
            &capture_path,
            Some("visual-capture.png"),
            now_unix_ms,
        );
        let _ = fs::remove_file(capture_path);
        result
    }

    pub fn materialize_for_sidecar(
        &self,
        person_id: &str,
        requested: &[BeichenConversationAttachment],
        now_unix_ms: u64,
    ) -> Result<Vec<ConversationAttachmentSidecarPayload>, TransferError> {
        validate_person_id(person_id)?;
        self.purge_expired(now_unix_ms)?;
        let scope = scope(person_id)?;
        self.ensure_roots(person_id, &scope)?;
        let state = self
            .state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        let mut payloads = Vec::with_capacity(requested.len());
        for public in requested {
            public
                .validate()
                .map_err(|_| TransferError::new(TransferErrorKind::InvalidRequest))?;
            let stored = state
                .attachments
                .get(&public.attachment_id)
                .filter(|stored| stored.person_id == person_id && stored.public == *public)
                .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))?;
            let resolved = self
                .registry
                .resolve(
                    &stored.reference_id,
                    &scope,
                    FileReferenceCapability::Read,
                    now_unix_ms,
                )
                .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
            payloads.push(ConversationAttachmentSidecarPayload {
                attachment_id: public.attachment_id.clone(),
                transfer_id: public.transfer_id.clone(),
                display_name: public.display_name.clone(),
                media_kind: public.media_kind,
                mime_type: public.mime_type.clone(),
                size_bytes: public.size_bytes,
                temporary: public.temporary,
                local_path: resolved.as_path().to_string_lossy().into_owned(),
                capture_origin: stored.capture_origin,
            });
        }
        Ok(payloads)
    }

    pub fn stage_sidecar_file(
        &self,
        person_id: &str,
        path: &Path,
        preferred_display_name: Option<&str>,
        now_unix_ms: u64,
    ) -> Result<BeichenConversationAttachment, TransferError> {
        validate_person_id(person_id)?;
        let canonical = path
            .canonicalize()
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        let allowed_root = self.beichen_root.join(person_id);
        let allowed_root = allowed_root
            .canonicalize()
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        if !canonical.is_file() || !canonical.starts_with(&allowed_root) {
            return Err(TransferError::new(TransferErrorKind::ReferenceRejected));
        }
        let expires_at = now_unix_ms
            .checked_add(TEMPORARY_LIFETIME_MS)
            .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
        let scope = scope(person_id)?;
        let source = self
            .registry
            .register_user_selection(scope, &canonical, now_unix_ms, expires_at)
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        let staged = self.stage_user_files(
            person_id,
            std::slice::from_ref(&source.reference_id),
            now_unix_ms,
        );
        let _ = self.registry.revoke_reference(&source.reference_id);
        let mut attachment = staged?
            .into_iter()
            .next()
            .ok_or_else(|| TransferError::new(TransferErrorKind::StorageIntegrity))?;
        if let Some(display_name) = preferred_display_name.filter(|name| valid_display_name(name)) {
            attachment.display_name = display_name.to_owned();
            let (media_kind, mime_type) = media_kind_and_mime(display_name);
            attachment.media_kind = media_kind;
            attachment.mime_type = mime_type;
            attachment.capabilities = attachment_capabilities(media_kind, attachment.temporary);
            if let Some(stored) = self
                .state
                .lock()
                .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?
                .attachments
                .get_mut(&attachment.attachment_id)
            {
                stored.public = attachment.clone();
            }
        }
        Ok(attachment)
    }

    pub fn save_as(
        &self,
        person_id: &str,
        attachment_id: &str,
        target_path: &Path,
        now_unix_ms: u64,
    ) -> Result<BeichenConversationAttachmentSaveAsResult, TransferError> {
        validate_person_id(person_id)?;
        self.purge_expired(now_unix_ms)?;
        let scope = scope(person_id)?;
        self.ensure_roots(person_id, &scope)?;
        let stored = self.stored_for_person(person_id, attachment_id)?;
        let expires_at = now_unix_ms
            .checked_add(SAVE_TARGET_LIFETIME_MS)
            .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
        let target = self
            .registry
            .register_user_save_target(scope.clone(), target_path, now_unix_ms, expires_at)
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        let transfer_id = random_id("transfer")?;
        let request = LocalTransferRequest {
            transfer_id: transfer_id.clone(),
            source_reference_id: stored.reference_id,
            target_reference_id: target.reference_id.clone(),
        };
        let outcome = if target
            .capabilities
            .contains(&FileReferenceCapability::Create)
        {
            copy_local_file(&self.registry, &scope, &request, now_unix_ms, |_| Ok(true))
        } else {
            replace_local_file(&self.registry, &scope, &request, now_unix_ms, |_| Ok(true))
        };
        let _ = self.registry.revoke_reference(&target.reference_id);
        let size_bytes = match outcome? {
            LocalCopyOutcome::Completed { size_bytes } => size_bytes,
            LocalCopyOutcome::Stopped => {
                return Err(TransferError::new(TransferErrorKind::ControlUnavailable));
            }
        };
        Ok(BeichenConversationAttachmentSaveAsResult {
            status: BeichenConversationAttachmentSaveAsStatus::Saved,
            transfer_id: Some(transfer_id),
            target_display_name: Some(target.display_name),
            size_bytes: Some(size_bytes),
        })
    }

    pub fn attachment(
        &self,
        person_id: &str,
        attachment_id: &str,
        now_unix_ms: u64,
    ) -> Result<BeichenConversationAttachment, TransferError> {
        validate_person_id(person_id)?;
        self.purge_expired(now_unix_ms)?;
        let scope = scope(person_id)?;
        self.ensure_roots(person_id, &scope)?;
        Ok(self.stored_for_person(person_id, attachment_id)?.public)
    }

    pub fn open_preview(
        &self,
        person_id: &str,
        attachment_id: &str,
        now_unix_ms: u64,
    ) -> Result<ConversationAttachmentPreviewLease, TransferError> {
        validate_person_id(person_id)?;
        self.purge_expired(now_unix_ms)?;
        let preview_id = random_id("preview")?;
        let expires_at_unix_ms = now_unix_ms
            .checked_add(PREVIEW_LIFETIME_MS)
            .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
        let (mime_type, size_bytes) = {
            let mut state = self
                .state
                .lock()
                .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            let stored = state
                .attachments
                .get(attachment_id)
                .filter(|stored| stored.person_id == person_id)
                .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))?;
            if !stored
                .public
                .capabilities
                .contains(&BeichenConversationAttachmentCapability::Preview)
            {
                return Err(TransferError::new(TransferErrorKind::InvalidRequest));
            }
            let mime_type = stored
                .public
                .mime_type
                .clone()
                .filter(|value| {
                    value.starts_with("image/")
                        || value.starts_with("audio/")
                        || value.starts_with("video/")
                })
                .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
            let size_bytes = stored.public.size_bytes;
            if state
                .previews
                .values()
                .filter(|preview| preview.person_id == person_id)
                .count()
                >= MAX_ACTIVE_PREVIEWS_PER_PERSON
            {
                return Err(TransferError::new(TransferErrorKind::ControlUnavailable));
            }
            state.previews.insert(
                preview_id.clone(),
                StoredPreview {
                    person_id: person_id.to_owned(),
                    attachment_id: attachment_id.to_owned(),
                    expires_at_unix_ms,
                },
            );
            (mime_type, size_bytes)
        };
        Ok(ConversationAttachmentPreviewLease {
            preview_id,
            mime_type,
            size_bytes,
        })
    }

    pub fn read_preview(
        &self,
        preview_id: &str,
        requested_range: Option<(u64, Option<u64>)>,
        now_unix_ms: u64,
    ) -> Result<ConversationAttachmentPreviewContent, TransferError> {
        self.purge_expired(now_unix_ms)?;
        let (preview, stored) = {
            let mut state = self
                .state
                .lock()
                .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            let preview = state
                .previews
                .get(preview_id)
                .filter(|preview| preview.expires_at_unix_ms > now_unix_ms)
                .cloned()
                .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))?;
            let stored = state
                .attachments
                .get(&preview.attachment_id)
                .filter(|stored| stored.person_id == preview.person_id)
                .cloned()
                .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))?;
            if let Some(active) = state.previews.get_mut(preview_id) {
                active.expires_at_unix_ms = now_unix_ms
                    .checked_add(PREVIEW_LIFETIME_MS)
                    .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
            }
            (preview, stored)
        };
        let resolved = self
            .registry
            .resolve(
                &stored.reference_id,
                &scope(&preview.person_id)?,
                FileReferenceCapability::Read,
                now_unix_ms,
            )
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        if resolved.kind() != FileReferenceKind::File {
            return Err(TransferError::new(TransferErrorKind::FileRequired));
        }
        let total_size_bytes = resolved
            .as_path()
            .metadata()
            .map_err(|_| TransferError::new(TransferErrorKind::IoFailure))?
            .len();
        if total_size_bytes != stored.public.size_bytes
            || total_size_bytes > BEICHEN_CONVERSATION_MAX_ATTACHMENT_BYTES
        {
            return Err(TransferError::new(TransferErrorKind::SourceChanged));
        }
        let mime_type = stored
            .public
            .mime_type
            .clone()
            .ok_or_else(|| TransferError::new(TransferErrorKind::StorageIntegrity))?;
        if total_size_bytes == 0 {
            if requested_range.is_some() {
                return Err(TransferError::new(TransferErrorKind::InvalidRequest));
            }
            return Ok(ConversationAttachmentPreviewContent {
                mime_type,
                total_size_bytes,
                range_start: 0,
                range_end: 0,
                bytes: Vec::new(),
            });
        }
        let (range_start, range_end) = requested_range
            .map(|(start, end)| (start, end.unwrap_or(total_size_bytes.saturating_sub(1))))
            .unwrap_or((0, total_size_bytes.saturating_sub(1)));
        if range_start > range_end || range_start >= total_size_bytes {
            return Err(TransferError::new(TransferErrorKind::InvalidRequest));
        }
        let range_end = range_end.min(total_size_bytes - 1);
        let range_length = range_end
            .checked_sub(range_start)
            .and_then(|value| value.checked_add(1))
            .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
        let mut file = fs::File::open(resolved.as_path())
            .map_err(|_| TransferError::new(TransferErrorKind::IoFailure))?;
        file.seek(SeekFrom::Start(range_start))
            .map_err(|_| TransferError::new(TransferErrorKind::IoFailure))?;
        let mut bytes = vec![0_u8; range_length as usize];
        file.read_exact(&mut bytes)
            .map_err(|_| TransferError::new(TransferErrorKind::IoFailure))?;
        Ok(ConversationAttachmentPreviewContent {
            mime_type,
            total_size_bytes,
            range_start,
            range_end,
            bytes,
        })
    }

    pub fn preview_metadata(
        &self,
        preview_id: &str,
        now_unix_ms: u64,
    ) -> Result<ConversationAttachmentPreviewLease, TransferError> {
        self.purge_expired(now_unix_ms)?;
        let mut state = self
            .state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        let preview = state
            .previews
            .get(preview_id)
            .filter(|preview| preview.expires_at_unix_ms > now_unix_ms)
            .cloned()
            .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        let stored = state
            .attachments
            .get(&preview.attachment_id)
            .filter(|stored| stored.person_id == preview.person_id)
            .cloned()
            .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        if let Some(active) = state.previews.get_mut(preview_id) {
            active.expires_at_unix_ms = now_unix_ms
                .checked_add(PREVIEW_LIFETIME_MS)
                .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))?;
        }
        Ok(ConversationAttachmentPreviewLease {
            preview_id: preview_id.to_owned(),
            mime_type: stored
                .public
                .mime_type
                .ok_or_else(|| TransferError::new(TransferErrorKind::StorageIntegrity))?,
            size_bytes: stored.public.size_bytes,
        })
    }

    pub fn release_preview(&self, person_id: &str, preview_id: &str) -> Result<(), TransferError> {
        validate_person_id(person_id)?;
        let mut state = self
            .state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        if state
            .previews
            .get(preview_id)
            .is_none_or(|preview| preview.person_id != person_id)
        {
            return Err(TransferError::new(TransferErrorKind::ReferenceRejected));
        }
        state.previews.remove(preview_id);
        Ok(())
    }

    pub fn favorite(
        &self,
        person_id: &str,
        attachment_id: &str,
        now_unix_ms: u64,
    ) -> Result<BeichenConversationAttachment, TransferError> {
        validate_person_id(person_id)?;
        self.purge_expired(now_unix_ms)?;
        let scope = scope(person_id)?;
        let roots = self.ensure_roots(person_id, &scope)?;
        let stored = self.stored_for_person(person_id, attachment_id)?;
        if !stored.public.temporary {
            return Ok(stored.public);
        }
        let transfer_id = random_id("transfer")?;
        let target_name = format!(
            "{}--{}--{}",
            stored.public.attachment_id,
            transfer_id,
            safe_filename(&stored.public.display_name, 160)
        );
        let target_path = roots.favorite_path.join(&target_name);
        let target = self
            .registry
            .issue_new_file_target(
                &roots.favorite_root_id,
                Path::new(&target_name),
                FileReferenceLifetime::Persistent,
                now_unix_ms,
            )
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        let request = LocalTransferRequest {
            transfer_id: transfer_id.clone(),
            source_reference_id: stored.reference_id.clone(),
            target_reference_id: target.reference_id.clone(),
        };
        let outcome = copy_local_file(&self.registry, &scope, &request, now_unix_ms, |_| Ok(true));
        let size_bytes = match outcome {
            Err(error) => {
                self.cleanup_reference(&target.reference_id, &target_path);
                return Err(error);
            }
            Ok(LocalCopyOutcome::Completed { size_bytes }) => size_bytes,
            Ok(LocalCopyOutcome::Stopped) => {
                self.cleanup_reference(&target.reference_id, &target_path);
                return Err(TransferError::new(TransferErrorKind::ControlUnavailable));
            }
        };
        if size_bytes != stored.public.size_bytes {
            self.cleanup_reference(&target.reference_id, &target_path);
            return Err(TransferError::new(TransferErrorKind::StorageIntegrity));
        }
        let public = BeichenConversationAttachment {
            transfer_id,
            temporary: false,
            capabilities: attachment_capabilities(stored.public.media_kind, false),
            ..stored.public
        };
        let replacement = StoredAttachment {
            person_id: person_id.to_owned(),
            reference_id: target.reference_id,
            path: target_path,
            expires_at_unix_ms: None,
            public: public.clone(),
            capture_origin: stored.capture_origin,
        };
        self.state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?
            .attachments
            .insert(public.attachment_id.clone(), replacement);
        self.cleanup_reference(&stored.reference_id, &stored.path);
        Ok(public)
    }

    pub fn discard(
        &self,
        person_id: &str,
        attachment_id: &str,
        now_unix_ms: u64,
    ) -> Result<(), TransferError> {
        validate_person_id(person_id)?;
        self.purge_expired(now_unix_ms)?;
        let scope = scope(person_id)?;
        self.ensure_roots(person_id, &scope)?;
        let stored = {
            let mut state = self
                .state
                .lock()
                .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            let stored = state
                .attachments
                .get(attachment_id)
                .filter(|stored| stored.person_id == person_id)
                .cloned()
                .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))?;
            if !stored.public.temporary {
                return Err(TransferError::new(TransferErrorKind::InvalidRequest));
            }
            state.attachments.remove(attachment_id);
            state
                .previews
                .retain(|_, preview| preview.attachment_id != attachment_id);
            stored
        };
        self.cleanup_reference(&stored.reference_id, &stored.path);
        Ok(())
    }

    pub fn clear(&self) -> Result<(), TransferError> {
        let mut state = self
            .state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        state.attachments.clear();
        state.previews.clear();
        state.roots.clear();
        drop(state);
        purge_temporary_directories(&self.beichen_root)
    }

    fn ensure_roots(
        &self,
        person_id: &str,
        scope: &FileAccessScope,
    ) -> Result<PersonRoots, TransferError> {
        let mut state = self
            .state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        if let Some(roots) = state.roots.get(person_id) {
            return Ok(roots.clone());
        }
        let person_root = self.beichen_root.join(person_id);
        let upload_root = person_root.join("uploads");
        let favorite_root = person_root.join("favorites");
        fs::create_dir_all(&upload_root)
            .and_then(|()| fs::create_dir_all(&favorite_root))
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        let upload_root_id = self
            .registry
            .register_root(TrustedAllowedRootRegistration {
                scope: scope.clone(),
                kind: FileReferenceRootKind::TransferStaging,
                path: upload_root.clone(),
                access: AllowedRootAccess::ReadWrite,
            })
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        let favorite_root_id = self
            .registry
            .register_root(TrustedAllowedRootRegistration {
                scope: scope.clone(),
                kind: FileReferenceRootKind::TransferStaging,
                path: favorite_root.clone(),
                access: AllowedRootAccess::ReadWrite,
            })
            .map_err(|_| TransferError::new(TransferErrorKind::ReferenceRejected))?;
        let roots = PersonRoots {
            upload_root_id,
            favorite_root_id,
            upload_path: upload_root,
            favorite_path: favorite_root,
        };
        state.roots.insert(person_id.to_owned(), roots.clone());
        self.restore_favorites(person_id, &roots, 1, &mut state)?;
        Ok(roots)
    }

    fn stored_for_person(
        &self,
        person_id: &str,
        attachment_id: &str,
    ) -> Result<StoredAttachment, TransferError> {
        self.state
            .lock()
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?
            .attachments
            .get(attachment_id)
            .filter(|stored| stored.person_id == person_id)
            .cloned()
            .ok_or_else(|| TransferError::new(TransferErrorKind::ReferenceRejected))
    }

    fn restore_favorites(
        &self,
        person_id: &str,
        roots: &PersonRoots,
        now_unix_ms: u64,
        state: &mut ConversationAttachmentState,
    ) -> Result<(), TransferError> {
        let entries = fs::read_dir(&roots.favorite_path)
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        for entry in entries {
            let entry =
                entry.map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            let path = entry.path();
            if !path.is_file() {
                continue;
            }
            let Some(name) = entry.file_name().to_str().map(str::to_owned) else {
                continue;
            };
            let Some((attachment_id, transfer_id, display_name)) = parse_favorite_filename(&name)
            else {
                continue;
            };
            if state.attachments.contains_key(&attachment_id) {
                continue;
            }
            let Ok(metadata) = path.metadata() else {
                continue;
            };
            if metadata.len() > BEICHEN_CONVERSATION_MAX_ATTACHMENT_BYTES {
                continue;
            }
            let Ok(reference) = self.registry.issue_existing(
                &roots.favorite_root_id,
                Path::new(&name),
                FileReferenceLifetime::Persistent,
                now_unix_ms,
            ) else {
                continue;
            };
            state.attachments.insert(
                attachment_id.clone(),
                StoredAttachment {
                    person_id: person_id.to_owned(),
                    reference_id: reference.reference_id,
                    path,
                    expires_at_unix_ms: None,
                    public: public_attachment(
                        attachment_id,
                        transfer_id,
                        display_name,
                        metadata.len(),
                        false,
                    ),
                    capture_origin: None,
                },
            );
        }
        Ok(())
    }

    fn purge_expired(&self, now_unix_ms: u64) -> Result<(), TransferError> {
        let expired = {
            let mut state = self
                .state
                .lock()
                .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            let ids = state
                .attachments
                .iter()
                .filter(|(_, stored)| {
                    stored
                        .expires_at_unix_ms
                        .is_some_and(|expires_at| expires_at <= now_unix_ms)
                })
                .map(|(attachment_id, _)| attachment_id.clone())
                .collect::<Vec<_>>();
            ids.into_iter()
                .filter_map(|attachment_id| state.attachments.remove(&attachment_id))
                .collect::<Vec<_>>()
        };
        for stored in expired {
            self.cleanup_reference(&stored.reference_id, &stored.path);
        }
        {
            let mut state = self
                .state
                .lock()
                .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            let active_attachments = state.attachments.keys().cloned().collect::<HashSet<_>>();
            state.previews.retain(|_, preview| {
                preview.expires_at_unix_ms > now_unix_ms
                    && active_attachments.contains(&preview.attachment_id)
            });
        }
        self.registry
            .purge_expired(now_unix_ms)
            .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))
    }

    fn cleanup_reference(&self, reference_id: &str, path: &Path) {
        if path.is_file() {
            let _ = fs::remove_file(path);
        }
        let _ = self.registry.revoke_reference(reference_id);
    }

    fn rollback(&self, staged: &[StoredAttachment]) {
        for attachment in staged {
            self.cleanup_reference(&attachment.reference_id, &attachment.path);
        }
    }
}

fn public_attachment(
    attachment_id: String,
    transfer_id: String,
    display_name: String,
    size_bytes: u64,
    temporary: bool,
) -> BeichenConversationAttachment {
    let (media_kind, mime_type) = media_kind_and_mime(&display_name);
    BeichenConversationAttachment {
        attachment_id,
        transfer_id,
        display_name,
        media_kind,
        mime_type,
        size_bytes,
        temporary,
        capabilities: attachment_capabilities(media_kind, temporary),
    }
}

fn attachment_capabilities(
    media_kind: BeichenConversationMediaKind,
    temporary: bool,
) -> Vec<BeichenConversationAttachmentCapability> {
    let mut capabilities = vec![BeichenConversationAttachmentCapability::SaveAs];
    if temporary {
        capabilities.push(BeichenConversationAttachmentCapability::Favorite);
    }
    if matches!(
        media_kind,
        BeichenConversationMediaKind::Image
            | BeichenConversationMediaKind::Audio
            | BeichenConversationMediaKind::Video
    ) {
        capabilities.push(BeichenConversationAttachmentCapability::Preview);
    }
    capabilities
}

fn media_kind_and_mime(name: &str) -> (BeichenConversationMediaKind, Option<String>) {
    let extension = Path::new(name)
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or_default()
        .to_ascii_lowercase();
    let (kind, mime) = match extension.as_str() {
        "png" => (BeichenConversationMediaKind::Image, "image/png"),
        "jpg" | "jpeg" => (BeichenConversationMediaKind::Image, "image/jpeg"),
        "gif" => (BeichenConversationMediaKind::Image, "image/gif"),
        "webp" => (BeichenConversationMediaKind::Image, "image/webp"),
        "bmp" => (BeichenConversationMediaKind::Image, "image/bmp"),
        "svg" => (BeichenConversationMediaKind::Image, "image/svg+xml"),
        "mp3" => (BeichenConversationMediaKind::Audio, "audio/mpeg"),
        "aac" => (BeichenConversationMediaKind::Audio, "audio/aac"),
        "wav" => (BeichenConversationMediaKind::Audio, "audio/wav"),
        "ogg" | "oga" => (BeichenConversationMediaKind::Audio, "audio/ogg"),
        "opus" => (BeichenConversationMediaKind::Audio, "audio/opus"),
        "m4a" => (BeichenConversationMediaKind::Audio, "audio/mp4"),
        "flac" => (BeichenConversationMediaKind::Audio, "audio/flac"),
        "mp4" => (BeichenConversationMediaKind::Video, "video/mp4"),
        "m4v" => (BeichenConversationMediaKind::Video, "video/x-m4v"),
        "webm" => (BeichenConversationMediaKind::Video, "video/webm"),
        "mov" => (BeichenConversationMediaKind::Video, "video/quicktime"),
        "avi" => (BeichenConversationMediaKind::Video, "video/x-msvideo"),
        "mkv" => (BeichenConversationMediaKind::Video, "video/x-matroska"),
        "txt" | "md" | "log" => (BeichenConversationMediaKind::File, "text/plain"),
        "pdf" => (BeichenConversationMediaKind::File, "application/pdf"),
        "json" => (BeichenConversationMediaKind::File, "application/json"),
        "csv" => (BeichenConversationMediaKind::File, "text/csv"),
        "zip" => (BeichenConversationMediaKind::File, "application/zip"),
        _ => (
            BeichenConversationMediaKind::File,
            "application/octet-stream",
        ),
    };
    (kind, Some(mime.to_owned()))
}

fn scope(person_id: &str) -> Result<FileAccessScope, TransferError> {
    FileAccessScope::new(person_id.to_owned(), None)
        .map_err(|_| TransferError::new(TransferErrorKind::InvalidRequest))
}

fn validate_person_id(value: &str) -> Result<(), TransferError> {
    if value.len() == 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
        && value.bytes().any(|byte| byte != b'0')
    {
        Ok(())
    } else {
        Err(TransferError::new(TransferErrorKind::InvalidRequest))
    }
}

fn display_name(path: &Path) -> Result<String, TransferError> {
    path.file_name()
        .and_then(|value| value.to_str())
        .filter(|value| !value.trim().is_empty())
        .map(str::to_owned)
        .ok_or_else(|| TransferError::new(TransferErrorKind::InvalidRequest))
}

fn valid_display_name(value: &str) -> bool {
    !value.trim().is_empty() && value.len() <= 255 && !value.contains(['\0', '/', '\\'])
}

fn safe_filename(value: &str, max_bytes: usize) -> String {
    let result = value
        .chars()
        .map(|character| {
            if character.is_control()
                || matches!(
                    character,
                    '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*'
                )
            {
                '_'
            } else {
                character
            }
        })
        .collect::<String>();
    let result = truncate_filename(&result, max_bytes);
    if result
        .trim_matches(|character| character == ' ' || character == '.')
        .is_empty()
    {
        "attachment.bin".to_owned()
    } else {
        result
    }
}

fn truncate_filename(value: &str, max_bytes: usize) -> String {
    if value.len() <= max_bytes {
        return value.to_owned();
    }
    let suffix = value
        .rfind('.')
        .filter(|index| *index > 0)
        .map(|index| &value[index..])
        .filter(|suffix| suffix.len() <= 32 && suffix.len() < max_bytes)
        .unwrap_or_default();
    let mut end = max_bytes.saturating_sub(suffix.len());
    while end > 0 && !value.is_char_boundary(end) {
        end -= 1;
    }
    let mut truncated = value[..end].to_owned();
    if !suffix.is_empty() && !truncated.ends_with(suffix) {
        truncated.push_str(suffix);
    }
    truncated
}

fn parse_favorite_filename(value: &str) -> Option<(String, String, String)> {
    let mut parts = value.splitn(3, "--");
    let attachment_id = parts.next()?.to_owned();
    let transfer_id = parts.next()?.to_owned();
    let display_name = parts.next()?.to_owned();
    if attachment_id.len() != 36
        || !attachment_id.starts_with("att_")
        || !attachment_id[4..]
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit())
        || transfer_id.len() != 41
        || !transfer_id.starts_with("transfer-")
        || !transfer_id[9..]
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit())
        || !valid_display_name(&display_name)
    {
        return None;
    }
    Some((attachment_id, transfer_id, display_name))
}

fn random_id(prefix: &str) -> Result<String, TransferError> {
    Ok(format!("{prefix}-{}", random_hex()?))
}

fn random_attachment_id() -> Result<String, TransferError> {
    Ok(format!("att_{}", random_hex()?))
}

fn random_hex() -> Result<String, TransferError> {
    let mut bytes = [0_u8; 16];
    fill(&mut bytes).map_err(|_| TransferError::new(TransferErrorKind::RandomUnavailable))?;
    Ok(bytes
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect::<String>())
}

fn purge_temporary_directories(beichen_root: &Path) -> Result<(), TransferError> {
    let entries = fs::read_dir(beichen_root)
        .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
    for entry in entries {
        let entry = entry.map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        for name in ["uploads", "artifacts"] {
            let temporary = path.join(name);
            if temporary.is_dir() {
                fs::remove_dir_all(&temporary)
                    .map_err(|_| TransferError::new(TransferErrorKind::StorageUnavailable))?;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};

    const NOW: u64 = 10_000;
    static NEXT_TEST_ROOT_ID: AtomicU64 = AtomicU64::new(0);

    struct TestRoot(PathBuf);

    impl TestRoot {
        fn new() -> Self {
            let suffix = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .expect("test clock")
                .as_nanos();
            let sequence = NEXT_TEST_ROOT_ID.fetch_add(1, Ordering::Relaxed);
            let path = std::env::temp_dir().join(format!(
                "yichen-conversation-transfer-{}-{suffix}-{sequence}",
                std::process::id()
            ));
            fs::create_dir_all(&path).expect("test root");
            Self(path)
        }
    }

    impl Drop for TestRoot {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn person_id() -> String {
        "1".repeat(64)
    }

    #[test]
    fn conversation_files_use_controlled_stage_save_and_favorite_transfers() {
        let root = TestRoot::new();
        let source_dir = root.0.join("source");
        let save_dir = root.0.join("saved");
        let beichen_root = root.0.join("beichen");
        fs::create_dir_all(&source_dir).expect("source directory");
        fs::create_dir_all(&save_dir).expect("save directory");
        let source_path = source_dir.join("report.txt");
        fs::write(&source_path, b"conversation attachment").expect("source file");

        let registry = Arc::new(ControlledFileRegistry::default());
        let scope = scope(&person_id()).expect("scope");
        let source = registry
            .register_user_selection(scope, &source_path, NOW, NOW + 100_000)
            .expect("source reference");
        let store = ConversationAttachmentStore::new(&beichen_root, Arc::clone(&registry))
            .expect("conversation store");

        let staged = store
            .stage_user_files(&person_id(), &[source.reference_id], NOW)
            .expect("stage attachment")
            .pop()
            .expect("staged attachment");
        assert!(staged.attachment_id.starts_with("att_"));
        assert_eq!(staged.media_kind, BeichenConversationMediaKind::File);
        assert!(staged.temporary);

        fs::remove_file(&source_path).expect("remove original after staging");
        let staged_payload = store
            .materialize_for_sidecar(&person_id(), std::slice::from_ref(&staged), NOW)
            .expect("sidecar materialization")
            .pop()
            .expect("sidecar payload");
        let staged_path = PathBuf::from(&staged_payload.local_path);
        assert_eq!(
            fs::read(&staged_path).expect("staged bytes"),
            b"conversation attachment"
        );

        let save_target = save_dir.join("copy.txt");
        let saved = store
            .save_as(&person_id(), &staged.attachment_id, &save_target, NOW)
            .expect("save as transfer");
        assert_eq!(
            saved.status,
            BeichenConversationAttachmentSaveAsStatus::Saved
        );
        assert_eq!(saved.target_display_name.as_deref(), Some("copy.txt"));
        assert_eq!(
            fs::read(&save_target).expect("saved bytes"),
            b"conversation attachment"
        );
        fs::write(&save_target, b"obsolete").expect("existing save target");
        store
            .save_as(&person_id(), &staged.attachment_id, &save_target, NOW)
            .expect("confirmed overwrite transfer");
        assert_eq!(
            fs::read(&save_target).expect("overwritten bytes"),
            b"conversation attachment"
        );

        let favorite = store
            .favorite(&person_id(), &staged.attachment_id, NOW)
            .expect("favorite transfer");
        assert!(!favorite.temporary);
        assert_eq!(
            favorite.capabilities,
            vec![BeichenConversationAttachmentCapability::SaveAs]
        );
        let favorite_payload = store
            .materialize_for_sidecar(&person_id(), std::slice::from_ref(&favorite), NOW)
            .expect("favorite materialization")
            .pop()
            .expect("favorite payload");
        let favorite_path = PathBuf::from(favorite_payload.local_path);
        assert!(favorite_path.is_file());

        let restored_store = ConversationAttachmentStore::new(
            &beichen_root,
            Arc::new(ControlledFileRegistry::default()),
        )
        .expect("restored conversation store");
        let restored = restored_store
            .materialize_for_sidecar(&person_id(), std::slice::from_ref(&favorite), NOW)
            .expect("restored favorite materialization");
        assert_eq!(PathBuf::from(&restored[0].local_path), favorite_path);

        let model_artifact = beichen_root
            .join(person_id())
            .join("artifacts")
            .join("generated.bin");
        fs::create_dir_all(model_artifact.parent().expect("artifact parent"))
            .expect("artifact directory");
        fs::write(&model_artifact, b"generated output").expect("model artifact");
        let output = restored_store
            .stage_sidecar_file(&person_id(), &model_artifact, Some("answer.pdf"), NOW)
            .expect("stage model output");
        assert_eq!(output.display_name, "answer.pdf");
        assert_eq!(output.media_kind, BeichenConversationMediaKind::File);
        assert_eq!(output.mime_type.as_deref(), Some("application/pdf"));

        restored_store.clear().expect("clear temporary cache");
        assert!(!staged_path.exists());
        assert!(!model_artifact.exists());
        assert!(favorite_path.is_file());
    }

    #[test]
    fn sidecar_outputs_are_confined_to_the_person_data_root() {
        let root = TestRoot::new();
        let beichen_root = root.0.join("beichen");
        let registry = Arc::new(ControlledFileRegistry::default());
        let store =
            ConversationAttachmentStore::new(&beichen_root, registry).expect("conversation store");
        let outside = root.0.join("outside.txt");
        fs::write(&outside, b"outside").expect("outside file");

        let error = store
            .stage_sidecar_file(&person_id(), &outside, Some("outside.txt"), NOW)
            .expect_err("outside sidecar file must be rejected");

        assert_eq!(error.kind(), TransferErrorKind::ReferenceRejected);
    }

    #[test]
    fn pcm_voice_capture_uses_the_controlled_attachment_pipeline() {
        let root = TestRoot::new();
        let beichen_root = root.0.join("beichen");
        let registry = Arc::new(ControlledFileRegistry::default());
        let store =
            ConversationAttachmentStore::new(&beichen_root, registry).expect("conversation store");
        let mut wav = vec![0_u8; 44];
        wav[..4].copy_from_slice(b"RIFF");
        wav[8..12].copy_from_slice(b"WAVE");

        let attachment = store
            .stage_voice_wav(&person_id(), &wav, NOW)
            .expect("voice attachment");

        assert_eq!(attachment.display_name, "voice-input.wav");
        assert_eq!(attachment.media_kind, BeichenConversationMediaKind::Audio);
        assert_eq!(attachment.mime_type.as_deref(), Some("audio/wav"));
        assert!(attachment.temporary);
        let materialized = store
            .materialize_for_sidecar(&person_id(), &[attachment], NOW)
            .expect("sidecar voice");
        assert_eq!(
            materialized[0].capture_origin,
            Some(ConversationAttachmentCaptureOrigin::DesktopMicrophone)
        );
        assert_eq!(
            fs::read(&materialized[0].local_path).expect("voice bytes"),
            wav
        );
    }

    #[test]
    fn staged_user_files_preserve_reference_order_and_reject_duplicates() {
        let root = TestRoot::new();
        let beichen_root = root.0.join("beichen");
        let registry = Arc::new(ControlledFileRegistry::default());
        let access_scope = scope(&person_id()).expect("scope");
        let mut references = Vec::new();
        for (name, bytes) in [
            ("first.txt", b"first".as_slice()),
            ("second.txt", b"second".as_slice()),
            ("third.txt", b"third".as_slice()),
        ] {
            let path = root.0.join(name);
            fs::write(&path, bytes).expect("source file");
            references.push(
                registry
                    .register_user_selection(
                        access_scope.clone(),
                        &path,
                        NOW,
                        NOW + TEMPORARY_LIFETIME_MS,
                    )
                    .expect("source reference")
                    .reference_id,
            );
        }
        let store = ConversationAttachmentStore::new(&beichen_root, Arc::clone(&registry))
            .expect("conversation store");
        let requested = vec![
            references[2].clone(),
            references[0].clone(),
            references[1].clone(),
        ];

        let staged = store
            .stage_user_files(&person_id(), &requested, NOW)
            .expect("ordered stage");
        assert_eq!(
            staged
                .iter()
                .map(|attachment| attachment.display_name.as_str())
                .collect::<Vec<_>>(),
            ["third.txt", "first.txt", "second.txt"]
        );
        let payloads = store
            .materialize_for_sidecar(&person_id(), &staged, NOW)
            .expect("ordered materialization");
        assert_eq!(
            payloads
                .iter()
                .map(|payload| payload.display_name.as_str())
                .collect::<Vec<_>>(),
            ["third.txt", "first.txt", "second.txt"]
        );
        assert_eq!(
            payloads
                .iter()
                .map(|payload| fs::read(&payload.local_path).expect("staged bytes"))
                .collect::<Vec<_>>(),
            [b"third".to_vec(), b"first".to_vec(), b"second".to_vec()]
        );

        let error = store
            .stage_user_files(
                &person_id(),
                &[references[0].clone(), references[0].clone()],
                NOW,
            )
            .expect_err("duplicate references must be rejected by the store");
        assert_eq!(error.kind(), TransferErrorKind::InvalidRequest);
        assert_eq!(
            fs::read_dir(beichen_root.join(person_id()).join("uploads"))
                .expect("upload directory")
                .count(),
            3
        );
    }

    #[test]
    fn picker_audio_and_video_extensions_keep_their_media_kinds() {
        for (name, expected_kind, expected_mime) in [
            (
                "voice.aac",
                BeichenConversationMediaKind::Audio,
                "audio/aac",
            ),
            (
                "voice.opus",
                BeichenConversationMediaKind::Audio,
                "audio/opus",
            ),
            (
                "clip.m4v",
                BeichenConversationMediaKind::Video,
                "video/x-m4v",
            ),
            (
                "clip.mkv",
                BeichenConversationMediaKind::Video,
                "video/x-matroska",
            ),
        ] {
            let (kind, mime) = media_kind_and_mime(name);
            assert_eq!(kind, expected_kind, "{name}");
            assert_eq!(mime.as_deref(), Some(expected_mime), "{name}");
        }
    }

    #[test]
    fn media_preview_leases_stream_bounded_ranges_without_exposing_paths() {
        let root = TestRoot::new();
        let source_path = root.0.join("portrait.png");
        let bytes = b"bounded-preview-content";
        fs::write(&source_path, bytes).expect("preview source");
        let registry = Arc::new(ControlledFileRegistry::default());
        let source = registry
            .register_user_selection(
                scope(&person_id()).expect("scope"),
                &source_path,
                NOW,
                NOW + TEMPORARY_LIFETIME_MS,
            )
            .expect("source reference");
        let store = ConversationAttachmentStore::new(root.0.join("beichen"), Arc::clone(&registry))
            .expect("conversation store");
        let attachment = store
            .stage_user_files(&person_id(), &[source.reference_id], NOW)
            .expect("staged preview")
            .pop()
            .expect("attachment");
        assert!(
            attachment
                .capabilities
                .contains(&BeichenConversationAttachmentCapability::Preview)
        );

        let preview = store
            .open_preview(&person_id(), &attachment.attachment_id, NOW)
            .expect("preview lease");
        assert!(preview.preview_id.starts_with("preview-"));
        assert_eq!(preview.mime_type, "image/png");
        assert_eq!(
            store
                .release_preview(&"2".repeat(64), &preview.preview_id)
                .expect_err("another person must not release the preview")
                .kind(),
            TransferErrorKind::ReferenceRejected
        );
        let content = store
            .read_preview(&preview.preview_id, Some((2, Some(8))), NOW + 1)
            .expect("preview range");
        assert_eq!(content.bytes, bytes[2..=8]);
        assert_eq!(content.total_size_bytes, bytes.len() as u64);
        assert_eq!(content.range_start, 2);
        assert_eq!(content.range_end, 8);
        assert_eq!(
            store
                .read_preview(
                    &preview.preview_id,
                    Some((bytes.len() as u64, None)),
                    NOW + 1,
                )
                .expect_err("out-of-range reads must be rejected")
                .kind(),
            TransferErrorKind::InvalidRequest
        );

        store
            .release_preview(&person_id(), &preview.preview_id)
            .expect("release preview");
        assert_eq!(
            store
                .read_preview(&preview.preview_id, None, NOW + 2)
                .expect_err("released token must stop resolving")
                .kind(),
            TransferErrorKind::ReferenceRejected
        );
    }

    #[test]
    fn media_preview_ranges_clip_short_audio_at_eof_without_accepting_invalid_ranges() {
        for size in [0_usize, 12_530] {
            let root = TestRoot::new();
            let source_path = root.0.join("short-speech.wav");
            let bytes: Vec<u8> = (0..size).map(|index| (index % 251) as u8).collect();
            fs::write(&source_path, &bytes).expect("audio preview source");
            let registry = Arc::new(ControlledFileRegistry::default());
            let source = registry
                .register_user_selection(
                    scope(&person_id()).expect("scope"),
                    &source_path,
                    NOW,
                    NOW + TEMPORARY_LIFETIME_MS,
                )
                .expect("audio source reference");
            let store =
                ConversationAttachmentStore::new(root.0.join("beichen"), Arc::clone(&registry))
                    .expect("conversation store");
            let attachment = store
                .stage_user_files(&person_id(), &[source.reference_id], NOW)
                .expect("staged audio preview")
                .pop()
                .expect("audio attachment");
            let preview = store
                .open_preview(&person_id(), &attachment.attachment_id, NOW)
                .expect("audio preview lease");
            for range in [(8, Some(2)), (size as u64, None), (u64::MAX, None)] {
                assert_eq!(
                    store
                        .read_preview(&preview.preview_id, Some(range), NOW + 1)
                        .expect_err("invalid range must remain rejected")
                        .kind(),
                    TransferErrorKind::InvalidRequest,
                );
            }
            if size == 0 {
                assert_eq!(
                    store
                        .read_preview(&preview.preview_id, Some((0, Some(65_535))), NOW + 1)
                        .expect_err("empty media cannot satisfy a byte range")
                        .kind(),
                    TransferErrorKind::InvalidRequest,
                );
                continue;
            }
            for end in [Some(65_535), Some(u64::MAX), None] {
                let content = store
                    .read_preview(&preview.preview_id, Some((0, end)), NOW + 1)
                    .expect("valid audio range clipped to EOF");
                assert_eq!(content.bytes, bytes);
                assert_eq!(content.mime_type, "audio/wav");
                assert_eq!(content.total_size_bytes, 12_530);
                assert_eq!((content.range_start, content.range_end), (0, 12_529));
            }
            let content = store
                .read_preview(&preview.preview_id, Some((44, Some(87))), NOW + 1)
                .expect("bounded audio subrange");
            assert_eq!(content.bytes, bytes[44..=87]);
            assert_eq!((content.range_start, content.range_end), (44, 87));
            assert_eq!(content.total_size_bytes, 12_530);
        }
    }

    #[test]
    fn unicode_names_are_truncated_only_at_character_boundaries() {
        let value = format!("{}😀.pdf", "文".repeat(90));
        let public = safe_filename(&value, 255);
        let internal = safe_filename(&value, 180);

        assert!(public.len() <= 255);
        assert!(internal.len() <= 180);
        assert!(public.ends_with(".pdf"));
        assert!(internal.ends_with(".pdf"));
        assert!(std::str::from_utf8(public.as_bytes()).is_ok());
        assert!(std::str::from_utf8(internal.as_bytes()).is_ok());
    }

    #[test]
    fn failed_batch_rolls_back_files_and_discard_removes_staged_content() {
        let root = TestRoot::new();
        let source_path = root.0.join("source.txt");
        let beichen_root = root.0.join("beichen");
        fs::write(&source_path, b"rollback").expect("source file");
        let registry = Arc::new(ControlledFileRegistry::default());
        let source = registry
            .register_user_selection(
                scope(&person_id()).expect("scope"),
                &source_path,
                NOW,
                NOW + TEMPORARY_LIFETIME_MS,
            )
            .expect("source reference");
        let store = ConversationAttachmentStore::new(&beichen_root, Arc::clone(&registry))
            .expect("conversation store");

        assert!(
            store
                .stage_user_files(
                    &person_id(),
                    &[source.reference_id.clone(), "missing-reference".to_owned()],
                    NOW,
                )
                .is_err()
        );
        let upload_root = beichen_root.join(person_id()).join("uploads");
        assert_eq!(fs::read_dir(&upload_root).expect("uploads").count(), 0);

        let staged = store
            .stage_user_files(&person_id(), &[source.reference_id], NOW)
            .expect("staged")
            .pop()
            .expect("attachment");
        let payload = store
            .materialize_for_sidecar(&person_id(), std::slice::from_ref(&staged), NOW)
            .expect("payload");
        let staged_path = PathBuf::from(&payload[0].local_path);
        store
            .discard(&person_id(), &staged.attachment_id, NOW)
            .expect("discard");
        assert!(!staged_path.exists());
        assert!(
            store
                .materialize_for_sidecar(&person_id(), std::slice::from_ref(&staged), NOW,)
                .is_err()
        );
    }

    #[test]
    fn expired_temporary_file_is_deleted_on_next_access() {
        let root = TestRoot::new();
        let source_path = root.0.join("source.txt");
        let beichen_root = root.0.join("beichen");
        fs::write(&source_path, b"expires").expect("source file");
        let registry = Arc::new(ControlledFileRegistry::default());
        let source = registry
            .register_user_selection(
                scope(&person_id()).expect("scope"),
                &source_path,
                NOW,
                NOW + TEMPORARY_LIFETIME_MS * 2,
            )
            .expect("source reference");
        let store =
            ConversationAttachmentStore::new(&beichen_root, registry).expect("conversation store");
        let staged = store
            .stage_user_files(&person_id(), &[source.reference_id], NOW)
            .expect("staged")
            .pop()
            .expect("attachment");
        let payload = store
            .materialize_for_sidecar(&person_id(), std::slice::from_ref(&staged), NOW)
            .expect("payload");
        let staged_path = PathBuf::from(&payload[0].local_path);

        assert!(
            store
                .materialize_for_sidecar(
                    &person_id(),
                    std::slice::from_ref(&staged),
                    NOW + TEMPORARY_LIFETIME_MS,
                )
                .is_err()
        );
        assert!(!staged_path.exists());
    }
}
