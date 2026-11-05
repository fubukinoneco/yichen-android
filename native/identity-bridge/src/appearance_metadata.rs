//! Pure remote metadata integrity, not source visibility, native authority or PNG validation.
//!
//! The raw decoder and complete-manifest checks follow Desktop
//! `appearance_personal_download_client.rs::decode_manifest_content` and
//! `appearance_personal_transfer_domain.rs::PersonalAppearanceManifest::validate`.
//! The rendering kernel below is mechanically extracted from
//! `crates/yichen-server/src/pixel_room_appearance.rs`; its presentation/scalar
//! helpers and constants come from `pixel_room_world.rs` (2026-10-18). Only the
//! Server error type is replaced with a local content error. Keep this remote
//! policy separate from the stricter Android local selected-character policy.
//! There is deliberately no Host/FFI registration, token, filesystem or I/O.

use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use yichen_contracts::{PdiSoftwareSourceRefV1, PersonalAppearanceTransferAsset};

pub(crate) const MANIFEST_MAX_BYTES: usize = 512 * 1024;
const PIXEL_AI_APPEARANCE_MAX_BYTES: u64 = 12 * 1024 * 1024;
const PIXEL_AI_APPEARANCE_MAX_ASSETS: usize = 512;
const PIXEL_AI_APPEARANCE_MAX_CHARACTER_BYTES: usize = 128 * 1024;

const DIRECTIONS: &[&str] = &["down", "left", "up", "right"];
const CHARACTER_ACTIONS: &[&str] = &[
    "idle",
    "walk",
    "sit",
    "lie",
    "work",
    "work-seated",
    "exercise",
];
const INVALID: &str = "remote.response_binding_invalid";

/// Ordinary content data. Success never proves an authenticated source or readable asset.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub(crate) struct AppearanceMetadata {
    pub source_ref: PdiSoftwareSourceRefV1,
    pub content_version: String,
    pub character: Value,
    pub assets: Vec<PersonalAppearanceTransferAsset>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Content {
    character: Value,
    assets: Vec<PersonalAppearanceTransferAsset>,
}

/// Consume the assembled original UTF-8 bytes once, without a JSONObject roundtrip.
/// Expected source/version are correlation data, not an authorization assertion.
pub(crate) fn decode_remote_manifest(
    expected_source: &PdiSoftwareSourceRefV1,
    expected_content_version: &str,
    raw: &[u8],
) -> Result<AppearanceMetadata, &'static str> {
    if raw.is_empty() || raw.len() > MANIFEST_MAX_BYTES {
        return Err(INVALID);
    }
    expected_source.validate().map_err(|_| INVALID)?;
    yichen_contracts::validate_transfer_sha256(expected_content_version).map_err(|_| INVALID)?;
    let encoded = std::str::from_utf8(raw).map_err(|_| INVALID)?;
    let content: Content = serde_json::from_str(encoded).map_err(|_| INVALID)?;
    let manifest = AppearanceMetadata {
        source_ref: expected_source.clone(),
        content_version: expected_content_version.to_owned(),
        character: content.character,
        assets: content.assets,
    };
    if manifest.character["ownerId"] != manifest.source_ref.person_id
        || compute_personal_pixel_ai_appearance_version(&manifest.character, &manifest.assets)
            .map_err(|_| INVALID)? != manifest.content_version
    {
        return Err(INVALID);
    }
    check_complete_manifest_size(&manifest)?;
    Ok(manifest)
}

fn check_complete_manifest_size(manifest: &AppearanceMetadata) -> Result<(), &'static str> {
    if serde_json::to_vec(manifest).map_err(|_| INVALID)?.len() > MANIFEST_MAX_BYTES {
        return Err(INVALID);
    }
    Ok(())
}

#[derive(Debug)]
struct ContentError;
impl ContentError {
    fn invalid() -> Self { Self }
}

// Desktop pixel_room_appearance.rs:16-22,29-52,68-129. The Server-only adapter is not copied.
fn compute_personal_pixel_ai_appearance_version(
    character: &Value,
    assets: &[PersonalAppearanceTransferAsset],
) -> Result<String, ContentError> {
    validate_personal_pixel_ai_appearance(character, assets)?;
    appearance_content_version(character, assets)
}

fn appearance_content_version(character: &Value, assets: &[PersonalAppearanceTransferAsset])
    -> Result<String, ContentError> {
    let mut character = character.clone();
    character
        .as_object_mut()
        .ok_or_else(ContentError::invalid)?
        .remove("ownerId");
    let mut assets: Vec<_> = assets
        .iter()
        .map(|asset| {
            json!({
                "asset_id": asset.asset_id, "sha256": asset.sha256,
                "byte_length": asset.byte_length, "mime_type": asset.mime_type,
            })
        })
        .collect();
    assets.sort_by(|a, b| a["asset_id"].as_str().cmp(&b["asset_id"].as_str()));
    let encoded = serde_json::to_vec(&json!({"character": character, "assets": assets}))
        .map_err(|_| ContentError::invalid())?;
    Ok(Sha256::digest(encoded)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect())
}

fn validate_personal_pixel_ai_appearance(character: &Value,
    assets: &[PersonalAppearanceTransferAsset]) -> Result<BTreeSet<String>, ContentError> {
    identifier(character, "id")?;
    visible(character, "ownerId", 256)?;
    visible(character, "name", 128)?;
    validate_image(&character["image"])?;
    validate_character_presentation(character)?;
    if serde_json::to_vec(character)
        .map_err(|_| ContentError::invalid())?
        .len()
        > PIXEL_AI_APPEARANCE_MAX_CHARACTER_BYTES
        || assets.len() > PIXEL_AI_APPEARANCE_MAX_ASSETS
    {
        return Err(ContentError::invalid());
    }
    let mut references = BTreeSet::new();
    collect_images(character, &mut references)?;
    let mut declared = BTreeSet::new();
    let mut bytes = 0u64;
    for asset in assets {
        asset
            .validate()
            .map_err(|_| ContentError::invalid())?;
        if !declared.insert(asset.asset_id.clone())
        {
            return Err(ContentError::invalid());
        }
        bytes = bytes
            .checked_add(asset.byte_length)
            .ok_or_else(ContentError::invalid)?;
    }
    if bytes > PIXEL_AI_APPEARANCE_MAX_BYTES || references != declared {
        return Err(ContentError::invalid());
    }
    Ok(references)
}

fn collect_images(
    value: &Value,
    references: &mut BTreeSet<String>,
) -> Result<(), ContentError> {
    match value {
        Value::Object(fields) => {
            if fields.contains_key("kind") {
                if value["kind"] != "asset" {
                    return Err(ContentError::invalid());
                }
                validate_image(value)?;
                references.insert(identifier(value, "assetRef")?.to_owned());
            }
            for value in fields.values() {
                collect_images(value, references)?;
            }
        }
        Value::Array(values) => {
            for value in values {
                collect_images(value, references)?;
            }
        }
        _ => {}
    }
    Ok(())
}

// Desktop pixel_room_world.rs:1866-1922,1998-2049,2063-2099,2236-2246,2257-2276,
// 2429-2463,2470-2474,2498-2520. Keep the original remote bounds and Value semantics.
fn validate_character_presentation(value: &Value) -> Result<(), ContentError> {
    if let Some(images) = value.get("directionImages") {
        let images = images
            .as_object()
            .filter(|images| images.len() <= 4)
            .ok_or_else(ContentError::invalid)?;
        for (direction, image) in images {
            if !DIRECTIONS.contains(&direction.as_str()) {
                return Err(ContentError::invalid());
            }
            validate_image(image)?;
        }
    }
    if let Some(animations) = value.get("characterAnimations") {
        let animations = animations
            .as_object()
            .filter(|animations| animations.len() <= CHARACTER_ACTIONS.len())
            .ok_or_else(ContentError::invalid)?;
        for (action, animation) in animations {
            if !CHARACTER_ACTIONS.contains(&action.as_str()) {
                return Err(ContentError::invalid());
            }
            validate_animation(animation)?;
        }
    }
    if let Some(points) = value.get("contactPoints") {
        let points = points
            .as_object()
            .filter(|points| points.len() <= CHARACTER_ACTIONS.len())
            .ok_or_else(ContentError::invalid)?;
        for (action, points) in points {
            if !CHARACTER_ACTIONS.contains(&action.as_str()) {
                return Err(ContentError::invalid());
            }
            validate_direction_points(points, false)?;
        }
    }
    Ok(())
}

fn validate_direction_points(
    value: &Value,
    require_down: bool,
) -> Result<(), ContentError> {
    let points = value
        .as_object()
        .filter(|points| points.len() <= 4 && (!require_down || points.contains_key("down")))
        .ok_or_else(ContentError::invalid)?;
    for (direction, point) in points {
        if !DIRECTIONS.contains(&direction.as_str()) {
            return Err(ContentError::invalid());
        }
        validate_anchor(point)?;
    }
    Ok(())
}

fn validate_image(image: &Value) -> Result<(), ContentError> {
    integer(image, "width", 1, 2048)?;
    integer(image, "height", 1, 2048)?;
    match string(image, "kind")? {
        "asset" => {
            let asset = identifier(image, "assetRef")?;
            if asset.len() != 32
                || !asset
                    .bytes()
                    .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
            {
                return Err(ContentError::invalid());
            }
        }
        "atlas" => {
            let url = string(image, "url")?;
            if !url.starts_with("/pixel-room/")
                || url.contains("..")
                || !url
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || b"/._-".contains(&byte))
            {
                return Err(ContentError::invalid());
            }
            let columns = integer(image, "columns", 1, 256)?;
            let rows = integer(image, "rows", 1, 256)?;
            integer(image, "column", 0, columns - 1)?;
            integer(image, "row", 0, rows - 1)?;
            if image.get("preset").is_some() && !valid_image_preset(string(image, "preset")?) {
                return Err(ContentError::invalid());
            }
        }
        "builtin" => {
            for key in ["color", "accentColor", "edgeColor"] {
                let color = string(image, key)?;
                if color.len() != 7
                    || !color.starts_with('#')
                    || !color[1..].bytes().all(|byte| byte.is_ascii_hexdigit())
                {
                    return Err(ContentError::invalid());
                }
            }
            allowed(
                image,
                "pattern",
                &["solid", "boards", "tiles", "woven", "tatami", "panels"],
            )?;
        }
        _ => return Err(ContentError::invalid()),
    }
    Ok(())
}

fn validate_animation(value: &Value) -> Result<(), ContentError> {
    let frames = array(value, "frames", 0, 10)?;
    integer(value, "frameDurationMs", 500, 10000)?;
    boolean(value, "loop")?;
    for frame in frames {
        validate_image(frame)?;
        if frames.first().is_some_and(|first| {
            first["width"] != frame["width"] || first["height"] != frame["height"]
        }) {
            return Err(ContentError::invalid());
        }
    }
    if let Some(directions) = value.get("directions") {
        let directions = directions
            .as_object()
            .filter(|directions| directions.len() <= 4)
            .ok_or_else(ContentError::invalid)?;
        for (direction, frames) in directions {
            if !DIRECTIONS.contains(&direction.as_str()) {
                return Err(ContentError::invalid());
            }
            let frames = frames
                .as_array()
                .filter(|frames| frames.len() <= 10)
                .ok_or_else(ContentError::invalid)?;
            for frame in frames {
                validate_image(frame)?;
                if frames.first().is_some_and(|first| {
                    first["width"] != frame["width"] || first["height"] != frame["height"]
                }) {
                    return Err(ContentError::invalid());
                }
            }
        }
    }
    Ok(())
}

fn validate_anchor(value: &Value) -> Result<(), ContentError> {
    for key in ["x", "y"] {
        if !value[key]
            .as_f64()
            .is_some_and(|number| number.is_finite() && (0.0..=1.0).contains(&number))
        {
            return Err(ContentError::invalid());
        }
    }
    Ok(())
}

fn valid_image_preset(value: &str) -> bool {
    let parts = value.split(':').collect::<Vec<_>>();
    match parts.as_slice() {
        ["art", "furniture", key, direction] => {
            !key.is_empty()
                && key.len() <= 40
                && key.bytes().all(|byte| {
                    byte.is_ascii_lowercase() || byte.is_ascii_digit() || b"_-".contains(&byte)
                })
                && DIRECTIONS.contains(direction)
        }
        ["anim", "furniture", key, direction, frame] => {
            ["chair", "tv", "fireplace", "cabinet", "lamp"].contains(key)
                && DIRECTIONS.contains(direction)
                && frame.len() == 1
                && frame.as_bytes()[0].is_ascii_digit()
        }
        _ => false,
    }
}

fn string<'a>(value: &'a Value, key: &str) -> Result<&'a str, ContentError> {
    value[key]
        .as_str()
        .ok_or_else(ContentError::invalid)
}

fn identifier<'a>(value: &'a Value, key: &str) -> Result<&'a str, ContentError> {
    let value = string(value, key)?;
    if valid_identifier(value) {
        Ok(value)
    } else {
        Err(ContentError::invalid())
    }
}

fn valid_identifier(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 128
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"._:-".contains(&byte))
}

fn visible<'a>(value: &'a Value, key: &str, max: usize) -> Result<&'a str, ContentError> {
    let value = string(value, key)?;
    if value.trim().is_empty() || value.chars().count() > max || value.chars().any(char::is_control)
    {
        Err(ContentError::invalid())
    } else {
        Ok(value)
    }
}

fn integer(value: &Value, key: &str, min: u64, max: u64) -> Result<u64, ContentError> {
    value[key]
        .as_u64()
        .filter(|number| *number >= min && *number <= max)
        .ok_or_else(ContentError::invalid)
}

fn boolean(value: &Value, key: &str) -> Result<bool, ContentError> {
    value[key]
        .as_bool()
        .ok_or_else(ContentError::invalid)
}

fn allowed<'a>(
    value: &'a Value,
    key: &str,
    choices: &[&str],
) -> Result<&'a str, ContentError> {
    let value = string(value, key)?;
    if choices.contains(&value) {
        Ok(value)
    } else {
        Err(ContentError::invalid())
    }
}

fn array<'a>(
    value: &'a Value,
    key: &str,
    min: usize,
    max: usize,
) -> Result<&'a Vec<Value>, ContentError> {
    value[key]
        .as_array()
        .filter(|values| values.len() >= min && values.len() <= max)
        .ok_or_else(ContentError::invalid)
}

#[cfg(test)]
#[path = "appearance_metadata_tests.rs"]
mod tests;
