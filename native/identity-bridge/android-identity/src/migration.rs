use std::error::Error;
use std::fmt;
use std::io::Read;

use chacha20poly1305::aead::stream::{
    DecryptorBE32, EncryptorBE32, Nonce as StreamNonce, StreamBE32,
};
use chacha20poly1305::{Key, XChaCha20Poly1305};
use hkdf::Hkdf;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

use crate::encoding::{decode_array, encode};
use crate::{IdentityCrypto, PersonIdentity, SigningKeyHandle};

pub const MIGRATION_MAX_HEADER_BYTES: usize = 4_096;
pub const MIGRATION_PLAINTEXT_FRAME_BYTES: u32 = 1_048_576;
const TAG_BYTES: u64 = 16;
const SCHEMA_VERSION: u16 = 1;
const FORMAT: &str = "yichen-xingshi-migration";
const KDF: &str = "hkdf-sha256";
const ALGORITHM: &str = "xchacha20-poly1305-stream-be32";
const KEY_DOMAIN: &[u8] = b"yichen.identity.xingshi-migration.key.v1\0";
const AAD_DOMAIN: &[u8] = b"yichen.identity.xingshi-migration.aad.v1\0";

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct MigrationResourceBudget {
    max_plaintext_bytes: u64,
    max_ciphertext_bytes: u64,
    max_frames: u32,
}

impl MigrationResourceBudget {
    pub fn new(
        max_plaintext_bytes: u64,
        max_ciphertext_bytes: u64,
        max_frames: u32,
    ) -> Result<Self, MigrationCryptoError> {
        if max_frames == 0 || max_ciphertext_bytes < TAG_BYTES {
            return Err(failure(MigrationCryptoErrorKind::InvalidBudget));
        }
        Ok(Self {
            max_plaintext_bytes,
            max_ciphertext_bytes,
            max_frames,
        })
    }

    fn check(
        &self,
        plaintext: u64,
        ciphertext: u64,
        frames: u32,
    ) -> Result<(), MigrationCryptoError> {
        if plaintext > self.max_plaintext_bytes
            || ciphertext > self.max_ciphertext_bytes
            || frames > self.max_frames
        {
            return Err(failure(MigrationCryptoErrorKind::ResourceBudgetExceeded));
        }
        Ok(())
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct HeaderWire {
    format: String,
    schema_version: u16,
    kdf: String,
    algorithm: String,
    root_public_key: String,
    person_id: String,
    package_id: String,
    salt: String,
    nonce: String,
    plaintext_frame_bytes: u32,
    plaintext_bytes: u64,
    frame_count: u32,
}

struct StreamContext {
    header_bytes: Vec<u8>,
    aad: Vec<u8>,
    salt: [u8; 32],
    nonce: [u8; 19],
    plaintext_bytes: u64,
    frame_count: u32,
    budget: MigrationResourceBudget,
    consumed: StreamTotals,
}

#[derive(Clone, Copy, Default)]
struct StreamTotals {
    plaintext_bytes: u64,
    ciphertext_bytes: u64,
    frames: u32,
}

impl StreamContext {
    fn parse(
        bytes: &[u8],
        identity: &PersonIdentity,
        budget: MigrationResourceBudget,
    ) -> Result<Self, MigrationCryptoError> {
        if bytes.len() > MIGRATION_MAX_HEADER_BYTES {
            return Err(failure(MigrationCryptoErrorKind::HeaderTooLarge));
        }
        let wire: HeaderWire = serde_json::from_slice(bytes)
            .map_err(|_| failure(MigrationCryptoErrorKind::InvalidHeader))?;
        if serde_json::to_vec(&wire)
            .map_err(|_| failure(MigrationCryptoErrorKind::InvalidHeader))?
            != bytes
        {
            return Err(failure(MigrationCryptoErrorKind::InvalidHeader));
        }
        if wire.format != FORMAT || wire.schema_version != SCHEMA_VERSION {
            return Err(failure(MigrationCryptoErrorKind::UnsupportedVersion));
        }
        if wire.kdf != KDF || wire.algorithm != ALGORITHM {
            return Err(failure(MigrationCryptoErrorKind::UnsupportedAlgorithm));
        }
        if wire.plaintext_frame_bytes != MIGRATION_PLAINTEXT_FRAME_BYTES
            || wire.frame_count != frame_count(wire.plaintext_bytes)?
        {
            return Err(failure(MigrationCryptoErrorKind::InvalidHeader));
        }
        let root_public_key: [u8; 32] = decode_array(&wire.root_public_key)
            .map_err(|_| failure(MigrationCryptoErrorKind::InvalidHeader))?;
        let _: [u8; 16] = decode_array(&wire.package_id)
            .map_err(|_| failure(MigrationCryptoErrorKind::InvalidHeader))?;
        let salt = decode_array(&wire.salt)
            .map_err(|_| failure(MigrationCryptoErrorKind::InvalidHeader))?;
        let nonce = decode_array(&wire.nonce)
            .map_err(|_| failure(MigrationCryptoErrorKind::InvalidHeader))?;
        if root_public_key != *identity.identity_public_key().as_bytes()
            || wire.person_id != identity.person_id().as_str()
        {
            return Err(failure(MigrationCryptoErrorKind::RootMismatch));
        }
        budget.check(
            wire.plaintext_bytes,
            ciphertext_bytes(wire.plaintext_bytes, wire.frame_count)?,
            wire.frame_count,
        )?;
        Ok(Self {
            header_bytes: bytes.to_vec(),
            aad: domain_payload(AAD_DOMAIN, bytes),
            salt,
            nonce,
            plaintext_bytes: wire.plaintext_bytes,
            frame_count: wire.frame_count,
            budget,
            consumed: StreamTotals::default(),
        })
    }

    fn next_totals(
        &self,
        input_bytes: usize,
        encrypted_input: bool,
        last: bool,
    ) -> Result<StreamTotals, MigrationCryptoError> {
        let frames = self
            .consumed
            .frames
            .checked_add(1)
            .ok_or_else(|| failure(MigrationCryptoErrorKind::ResourceBudgetExceeded))?;
        if frames > self.frame_count || last != (frames == self.frame_count) {
            return Err(failure(MigrationCryptoErrorKind::FrameOrderMismatch));
        }
        let input_bytes = u64::try_from(input_bytes)
            .map_err(|_| failure(MigrationCryptoErrorKind::ResourceBudgetExceeded))?;
        let plaintext = if encrypted_input {
            input_bytes
                .checked_sub(TAG_BYTES)
                .ok_or_else(|| failure(MigrationCryptoErrorKind::FrameLengthMismatch))?
        } else {
            input_bytes
        };
        let expected_plaintext = if last {
            self.plaintext_bytes
                .checked_sub(self.consumed.plaintext_bytes)
                .ok_or_else(|| failure(MigrationCryptoErrorKind::FrameLengthMismatch))?
        } else {
            u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES)
        };
        if plaintext > u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES) || plaintext != expected_plaintext
        {
            return Err(failure(MigrationCryptoErrorKind::FrameLengthMismatch));
        }
        let totals = StreamTotals {
            plaintext_bytes: self
                .consumed
                .plaintext_bytes
                .checked_add(plaintext)
                .ok_or_else(|| failure(MigrationCryptoErrorKind::ResourceBudgetExceeded))?,
            ciphertext_bytes: self
                .consumed
                .ciphertext_bytes
                .checked_add(plaintext + TAG_BYTES)
                .ok_or_else(|| failure(MigrationCryptoErrorKind::ResourceBudgetExceeded))?,
            frames,
        };
        self.budget.check(
            totals.plaintext_bytes,
            totals.ciphertext_bytes,
            totals.frames,
        )?;
        Ok(totals)
    }

    fn final_frame(&self) -> MigrationFinalFrameVerified {
        MigrationFinalFrameVerified {
            header_sha256: Sha256::digest(&self.header_bytes).into(),
            totals: self.consumed,
        }
    }
}

fn frame_count(plaintext_bytes: u64) -> Result<u32, MigrationCryptoError> {
    let frame_bytes = u64::from(MIGRATION_PLAINTEXT_FRAME_BYTES);
    let count =
        (plaintext_bytes / frame_bytes + u64::from(plaintext_bytes % frame_bytes != 0)).max(1);
    u32::try_from(count).map_err(|_| failure(MigrationCryptoErrorKind::ResourceBudgetExceeded))
}

fn ciphertext_bytes(plaintext_bytes: u64, frames: u32) -> Result<u64, MigrationCryptoError> {
    plaintext_bytes
        .checked_add(u64::from(frames) * TAG_BYTES)
        .ok_or_else(|| failure(MigrationCryptoErrorKind::ResourceBudgetExceeded))
}

fn domain_payload(domain: &[u8], header_bytes: &[u8]) -> Vec<u8> {
    let mut value = Vec::with_capacity(domain.len() + header_bytes.len());
    value.extend_from_slice(domain);
    value.extend_from_slice(header_bytes);
    value
}

fn derive_key(
    root: &SigningKeyHandle,
    context: &StreamContext,
) -> Result<Zeroizing<[u8; 32]>, MigrationCryptoError> {
    let seed = root.export_secret();
    // Our seed/output are zeroized. The standard HKDF's internal copies are a documented limit.
    let hkdf = Hkdf::<Sha256>::new(Some(&context.salt), seed.expose());
    let mut key = Zeroizing::new([0_u8; 32]);
    hkdf.expand(
        &domain_payload(KEY_DOMAIN, &context.header_bytes),
        key.as_mut(),
    )
    .map_err(|_| failure(MigrationCryptoErrorKind::CryptoUnavailable))?;
    Ok(key)
}

pub(crate) fn begin_export(
    identity: &PersonIdentity,
    root: &SigningKeyHandle,
    plaintext_bytes: u64,
    budget: MigrationResourceBudget,
) -> Result<IdentityMigrationEncryptor, MigrationCryptoError> {
    let frames = frame_count(plaintext_bytes)?;
    budget.check(
        plaintext_bytes,
        ciphertext_bytes(plaintext_bytes, frames)?,
        frames,
    )?;
    let crypto = IdentityCrypto::new();
    let wire = HeaderWire {
        format: FORMAT.to_owned(),
        schema_version: SCHEMA_VERSION,
        kdf: KDF.to_owned(),
        algorithm: ALGORITHM.to_owned(),
        root_public_key: encode(identity.identity_public_key().as_bytes()),
        person_id: identity.person_id().as_str().to_owned(),
        package_id: encode(
            &crypto
                .random_identifier::<16>()
                .map_err(|_| failure(MigrationCryptoErrorKind::CryptoUnavailable))?,
        ),
        salt: encode(
            &crypto
                .random_identifier::<32>()
                .map_err(|_| failure(MigrationCryptoErrorKind::CryptoUnavailable))?,
        ),
        nonce: encode(
            &crypto
                .random_identifier::<19>()
                .map_err(|_| failure(MigrationCryptoErrorKind::CryptoUnavailable))?,
        ),
        plaintext_frame_bytes: MIGRATION_PLAINTEXT_FRAME_BYTES,
        plaintext_bytes,
        frame_count: frames,
    };
    let bytes =
        serde_json::to_vec(&wire).map_err(|_| failure(MigrationCryptoErrorKind::InvalidHeader))?;
    let context = StreamContext::parse(&bytes, identity, budget)?;
    let key = derive_key(root, &context)?;
    let stream = EncryptorBE32::<XChaCha20Poly1305>::new(
        Key::from_slice(key.as_ref()),
        StreamNonce::<XChaCha20Poly1305, StreamBE32<XChaCha20Poly1305>>::from_slice(&context.nonce),
    );
    Ok(IdentityMigrationEncryptor {
        stream: Some(stream),
        context,
    })
}

pub(crate) fn open_import(
    identity: &PersonIdentity,
    root: &SigningKeyHandle,
    header_bytes: &[u8],
    budget: MigrationResourceBudget,
) -> Result<IdentityMigrationDecryptor, MigrationCryptoError> {
    let context = StreamContext::parse(header_bytes, identity, budget)?;
    let key = derive_key(root, &context)?;
    let stream = DecryptorBE32::<XChaCha20Poly1305>::new(
        Key::from_slice(key.as_ref()),
        StreamNonce::<XChaCha20Poly1305, StreamBE32<XChaCha20Poly1305>>::from_slice(&context.nonce),
    );
    Ok(IdentityMigrationDecryptor {
        stream: Some(stream),
        context,
    })
}

/// Native-only, one-use stream state. It has no secret export, Debug, Clone or serialization API.
pub struct IdentityMigrationEncryptor {
    stream: Option<EncryptorBE32<XChaCha20Poly1305>>,
    context: StreamContext,
}

impl IdentityMigrationEncryptor {
    #[must_use]
    pub fn header_bytes(&self) -> &[u8] {
        &self.context.header_bytes
    }

    #[must_use]
    pub const fn plaintext_bytes(&self) -> u64 {
        self.context.plaintext_bytes
    }

    #[must_use]
    pub const fn frame_count(&self) -> u32 {
        self.context.frame_count
    }

    pub fn encrypt_next(&mut self, plaintext: &[u8]) -> Result<Vec<u8>, MigrationCryptoError> {
        let mut stream = self
            .stream
            .take()
            .ok_or_else(|| failure(MigrationCryptoErrorKind::StreamClosed))?;
        let totals = self.context.next_totals(plaintext.len(), false, false)?;
        let mut buffer = Zeroizing::new(plaintext.to_vec());
        stream
            .encrypt_next_in_place(&self.context.aad, &mut *buffer)
            .map_err(|_| failure(MigrationCryptoErrorKind::CryptoUnavailable))?;
        self.context.consumed = totals;
        self.stream = Some(stream);
        Ok(std::mem::take(&mut *buffer))
    }

    pub fn encrypt_last(&mut self, plaintext: &[u8]) -> Result<Vec<u8>, MigrationCryptoError> {
        let stream = self
            .stream
            .take()
            .ok_or_else(|| failure(MigrationCryptoErrorKind::StreamClosed))?;
        let totals = self.context.next_totals(plaintext.len(), false, true)?;
        let mut buffer = Zeroizing::new(plaintext.to_vec());
        stream
            .encrypt_last_in_place(&self.context.aad, &mut *buffer)
            .map_err(|_| failure(MigrationCryptoErrorKind::CryptoUnavailable))?;
        self.context.consumed = totals;
        Ok(std::mem::take(&mut *buffer))
    }
}

/// Plaintext is for isolated native staging only, never an early import or AI delivery.
pub struct MigrationPlaintextChunk(Zeroizing<Vec<u8>>);

impl MigrationPlaintextChunk {
    #[must_use]
    pub fn as_bytes(&self) -> &[u8] {
        &self.0
    }
}

pub struct IdentityMigrationDecryptor {
    stream: Option<DecryptorBE32<XChaCha20Poly1305>>,
    context: StreamContext,
}

impl IdentityMigrationDecryptor {
    #[must_use]
    pub const fn plaintext_bytes(&self) -> u64 {
        self.context.plaintext_bytes
    }

    #[must_use]
    pub const fn frame_count(&self) -> u32 {
        self.context.frame_count
    }

    pub fn decrypt_next(
        &mut self,
        ciphertext: &[u8],
    ) -> Result<MigrationPlaintextChunk, MigrationCryptoError> {
        let mut stream = self
            .stream
            .take()
            .ok_or_else(|| failure(MigrationCryptoErrorKind::StreamClosed))?;
        let totals = self.context.next_totals(ciphertext.len(), true, false)?;
        let mut buffer = Zeroizing::new(ciphertext.to_vec());
        stream
            .decrypt_next_in_place(&self.context.aad, &mut *buffer)
            .map_err(|_| failure(MigrationCryptoErrorKind::AuthenticationFailed))?;
        self.context.consumed = totals;
        self.stream = Some(stream);
        Ok(MigrationPlaintextChunk(buffer))
    }

    pub fn decrypt_last(
        &mut self,
        ciphertext: &[u8],
    ) -> Result<(MigrationPlaintextChunk, MigrationFinalFrameVerified), MigrationCryptoError> {
        let stream = self
            .stream
            .take()
            .ok_or_else(|| failure(MigrationCryptoErrorKind::StreamClosed))?;
        let totals = self.context.next_totals(ciphertext.len(), true, true)?;
        let mut buffer = Zeroizing::new(ciphertext.to_vec());
        stream
            .decrypt_last_in_place(&self.context.aad, &mut *buffer)
            .map_err(|_| failure(MigrationCryptoErrorKind::AuthenticationFailed))?;
        self.context.consumed = totals;
        Ok((MigrationPlaintextChunk(buffer), self.context.final_frame()))
    }
}

/// A final STREAM tag is not an outer-package completion. This marker cannot be forged or deserialized.
pub struct MigrationFinalFrameVerified {
    header_sha256: [u8; 32],
    totals: StreamTotals,
}

impl MigrationFinalFrameVerified {
    /// The trusted native caller must pass the actual physical source positioned after the final frame.
    /// All plaintext remains quarantined until this and the caller's outer framing checks succeed.
    pub fn verify_physical_eof(
        self,
        source: &mut impl Read,
    ) -> Result<MigrationContainerCompletion, MigrationCryptoError> {
        let mut probe = [0_u8; 1];
        match source.read(&mut probe) {
            Ok(0) => Ok(MigrationContainerCompletion { final_frame: self }),
            Ok(_) => Err(failure(MigrationCryptoErrorKind::TrailingData)),
            Err(_) => Err(failure(MigrationCryptoErrorKind::IoFailure)),
        }
    }
}

pub struct MigrationContainerCompletion {
    final_frame: MigrationFinalFrameVerified,
}

impl MigrationContainerCompletion {
    #[must_use]
    pub const fn header_sha256(&self) -> &[u8; 32] {
        &self.final_frame.header_sha256
    }

    #[must_use]
    pub const fn plaintext_bytes(&self) -> u64 {
        self.final_frame.totals.plaintext_bytes
    }

    #[must_use]
    pub const fn ciphertext_bytes(&self) -> u64 {
        self.final_frame.totals.ciphertext_bytes
    }

    #[must_use]
    pub const fn frame_count(&self) -> u32 {
        self.final_frame.totals.frames
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum MigrationCryptoErrorKind {
    InvalidBudget,
    HeaderTooLarge,
    InvalidHeader,
    UnsupportedVersion,
    UnsupportedAlgorithm,
    RootMismatch,
    ResourceBudgetExceeded,
    FrameLengthMismatch,
    FrameOrderMismatch,
    StreamClosed,
    AuthenticationFailed,
    CryptoUnavailable,
    TrailingData,
    IoFailure,
}

#[derive(Debug)]
pub struct MigrationCryptoError {
    kind: MigrationCryptoErrorKind,
}

impl MigrationCryptoError {
    #[must_use]
    pub const fn kind(&self) -> MigrationCryptoErrorKind {
        self.kind
    }
}

fn failure(kind: MigrationCryptoErrorKind) -> MigrationCryptoError {
    MigrationCryptoError { kind }
}

impl fmt::Display for MigrationCryptoError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "identity migration crypto failed: {:?}", self.kind)
    }
}

impl Error for MigrationCryptoError {}

#[cfg(test)]
#[path = "migration_tests.rs"]
mod tests;
