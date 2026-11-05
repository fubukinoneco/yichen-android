//! Pure local pixel rendering validation/versioning, not source or publication authority.
//!
//! Rendering validation and the Serde hash input are adapted from the original
//! `crates/yichen-server/src/pixel_room_appearance.rs`, its presentation helpers
//! in `pixel_room_world.rs`, and the selected-character/image closure checks in
//! `apps/yichen-desktop/src-tauri/src/personal_pixel_ai_avatar.rs` (2026-10-18).
//! Server member metadata is deliberately not manufactured for a local source.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use serde::de::{self, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Number, Value, json};
use sha2::{Digest, Sha256};

pub const MAX_ASSET_BYTES: u64 = 1_400_000;
pub const MAX_APPEARANCE_BYTES: u64 = 12 * 1024 * 1024;
pub const MAX_APPEARANCE_ASSETS: usize = 512;
pub const MAX_SELECTED_IMAGES: usize = 281;
pub const MAX_CHARACTER_BYTES: usize = 128 * 1024;
pub const MAX_OWNED_MANIFEST_BYTES: usize = 128 * 1024;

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

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PixelAppearanceError;

impl PixelAppearanceError {
    pub fn code(self) -> &'static str {
        "pixel_room.ai_avatar_invalid"
    }
}

impl fmt::Display for PixelAppearanceError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(self.code())
    }
}

impl std::error::Error for PixelAppearanceError {}

type Result<T> = std::result::Result<T, PixelAppearanceError>;

/// Only the four rendering fields projected by the original version function.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AppearanceAssetDigest {
    pub asset_id: String,
    pub sha256: String,
    pub byte_length: u64,
    pub mime_type: String,
}

/// An immutable computation result, not an authenticated source or wire manifest.
#[derive(Debug, Clone)]
pub struct ComputedAppearance {
    pub character: Value,
    pub assets: Vec<AppearanceAssetDigest>,
    pub content_version: String,
    /// Exact original owner-stripped Serde hash input, not publication metadata.
    pub version_payload_json: Vec<u8>,
    image_sizes: BTreeMap<String, (u32, u32)>,
}

impl ComputedAppearance {
    /// Bytes still require full PNG/hash validation through a captured local source.
    pub fn image_sizes(&self) -> &BTreeMap<String, (u32, u32)> {
        &self.image_sizes
    }
}

/// Keep the original rendering algorithm: remove only top-level ownerId, project
/// four asset fields, sort asset_id, then SHA-256 the compact Serde representation.
/// This function grants no owner, filesystem, origin, or publication permission.
pub fn compute_pixel_ai_appearance_version(
    character: &Value,
    assets: &[AppearanceAssetDigest],
) -> Result<ComputedAppearance> {
    let image_sizes = validate_pixel_ai_appearance(character, assets)?;
    let owned_character = character.clone();
    let mut character = character.clone();
    character
        .as_object_mut()
        .ok_or(PixelAppearanceError)?
        .remove("ownerId");
    let mut projected: Vec<_> = assets
        .iter()
        .map(|asset| {
            json!({
                "asset_id": asset.asset_id, "sha256": asset.sha256,
                "byte_length": asset.byte_length, "mime_type": asset.mime_type,
            })
        })
        .collect();
    projected.sort_by(|a, b| a["asset_id"].as_str().cmp(&b["asset_id"].as_str()));
    let encoded = serde_json::to_vec(&json!({"character": character, "assets": projected}))
        .map_err(|_| PixelAppearanceError)?;
    let content_version = Sha256::digest(&encoded)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    let mut assets = assets.to_vec();
    assets.sort_by(|a, b| a.asset_id.cmp(&b.asset_id));
    Ok(ComputedAppearance {
        character: owned_character,
        assets,
        content_version,
        version_payload_json: encoded,
        image_sizes,
    })
}

/// Read the existing Android-owned local manifest, restoring numeric kinds lost
/// by JSONObject serialization. The owner must be captured by the native caller;
/// accepting this parameter or successfully parsing does not authenticate it.
pub fn prepare_owned_manifest(bytes: &[u8], native_owner_id: &str) -> Result<ComputedAppearance> {
    if bytes.is_empty() || bytes.len() > MAX_OWNED_MANIFEST_BYTES {
        return Err(PixelAppearanceError);
    }
    lower_hex(native_owner_id, 64)?;
    let unique: UniqueJson = serde_json::from_slice(bytes).map_err(|_| PixelAppearanceError)?;
    let manifest: OwnedManifest =
        serde_json::from_value(unique.0).map_err(|_| PixelAppearanceError)?;
    if manifest.schema_version != 1
        || manifest.assets.is_empty()
        || manifest.assets.len() > MAX_SELECTED_IMAGES
    {
        return Err(PixelAppearanceError);
    }
    let mut character = manifest.character;
    let object = character.as_object_mut().ok_or(PixelAppearanceError)?;
    if object.contains_key("ownerId") {
        return Err(PixelAppearanceError);
    }
    restore_contact_numbers(&mut character, &manifest.contact_numbers)?;
    character["ownerId"] = json!(native_owner_id);
    let mut assets = Vec::with_capacity(manifest.assets.len());
    let mut sizes = BTreeMap::new();
    for asset in manifest.assets {
        lower_hex(&asset.id, 32)?;
        lower_hex(&asset.sha256, 64)?;
        if asset.id != asset.sha256[..32]
            || !(45..=MAX_ASSET_BYTES).contains(&asset.byte_length)
            || !(1..=512).contains(&asset.width)
            || !(1..=512).contains(&asset.height)
            || sizes
                .insert(asset.id.clone(), (asset.width, asset.height))
                .is_some()
        {
            return Err(PixelAppearanceError);
        }
        assets.push(AppearanceAssetDigest {
            asset_id: asset.id,
            sha256: asset.sha256,
            byte_length: asset.byte_length,
            mime_type: "image/png".to_owned(),
        });
    }
    let computed = compute_pixel_ai_appearance_version(&character, &assets)?;
    if computed.image_sizes != sizes {
        return Err(PixelAppearanceError);
    }
    Ok(computed)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OwnedManifest {
    schema_version: u32,
    character: Value,
    assets: Vec<OwnedAsset>,
    contact_numbers: Vec<ContactNumbers>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OwnedAsset {
    id: String,
    sha256: String,
    byte_length: u64,
    width: u32,
    height: u32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ContactNumbers {
    action: String,
    direction: String,
    x: String,
    y: String,
}

fn restore_contact_numbers(character: &mut Value, numbers: &[ContactNumbers]) -> Result<()> {
    if numbers.len() > CHARACTER_ACTIONS.len() * DIRECTIONS.len() {
        return Err(PixelAppearanceError);
    }
    let mut expected = BTreeSet::new();
    if let Some(points) = character.get("contactPoints") {
        for (action, directions) in points.as_object().ok_or(PixelAppearanceError)? {
            for direction in directions.as_object().ok_or(PixelAppearanceError)?.keys() {
                expected.insert((action.clone(), direction.clone()));
            }
        }
    }
    let mut seen = BTreeSet::new();
    for point in numbers {
        let key = (point.action.clone(), point.direction.clone());
        if !expected.contains(&key) || !seen.insert(key) {
            return Err(PixelAppearanceError);
        }
        let coordinates = character
            .get_mut("contactPoints")
            .and_then(|points| points.get_mut(&point.action))
            .and_then(|points| points.get_mut(&point.direction))
            .and_then(Value::as_object_mut)
            .ok_or(PixelAppearanceError)?;
        for (key, token) in [("x", &point.x), ("y", &point.y)] {
            let number = contact_number(token)?;
            let before = coordinates
                .get(key)
                .and_then(Value::as_f64)
                .filter(|value| value.is_finite())
                .ok_or(PixelAppearanceError)?;
            if before != number.as_f64().ok_or(PixelAppearanceError)? {
                return Err(PixelAppearanceError);
            }
            coordinates.insert(key.to_owned(), Value::Number(number));
        }
    }
    if seen != expected {
        return Err(PixelAppearanceError);
    }
    Ok(())
}

fn contact_number(token: &str) -> Result<Number> {
    match token {
        "i:0" => Ok(Number::from(0)),
        "i:1" => Ok(Number::from(1)),
        _ => {
            let text = token.strip_prefix("d:").ok_or(PixelAppearanceError)?;
            if text.is_empty() || text.len() > 64 {
                return Err(PixelAppearanceError);
            }
            // Use a JSON parser for syntax and f64 for the persisted numeric kind.
            serde_json::from_str::<Number>(text).map_err(|_| PixelAppearanceError)?;
            let value: f64 = text.parse().map_err(|_| PixelAppearanceError)?;
            if !value.is_finite() || !(0.0..=1.0).contains(&value) {
                return Err(PixelAppearanceError);
            }
            Number::from_f64(value).ok_or(PixelAppearanceError)
        }
    }
}

fn validate_pixel_ai_appearance(
    character: &Value,
    assets: &[AppearanceAssetDigest],
) -> Result<BTreeMap<String, (u32, u32)>> {
    let references = validate_character(character)?;
    if assets.len() > MAX_APPEARANCE_ASSETS {
        return Err(PixelAppearanceError);
    }
    let mut declared = BTreeSet::new();
    let mut bytes = 0u64;
    for asset in assets {
        lower_hex(&asset.asset_id, 32)?;
        lower_hex(&asset.sha256, 64)?;
        if asset.mime_type != "image/png"
            || !(1..=MAX_ASSET_BYTES).contains(&asset.byte_length)
            || !declared.insert(asset.asset_id.clone())
        {
            return Err(PixelAppearanceError);
        }
        bytes = bytes
            .checked_add(asset.byte_length)
            .ok_or(PixelAppearanceError)?;
    }
    if bytes > MAX_APPEARANCE_BYTES || !references.keys().eq(declared.iter()) {
        return Err(PixelAppearanceError);
    }
    Ok(references)
}

fn validate_character(character: &Value) -> Result<BTreeMap<String, (u32, u32)>> {
    let object = character.as_object().ok_or(PixelAppearanceError)?;
    if object.keys().any(|key| {
        !matches!(
            key.as_str(),
            "id" | "ownerId"
                | "name"
                | "image"
                | "directionImages"
                | "characterAnimations"
                | "contactPoints"
        )
    }) || serde_json::to_vec(character)
        .map_err(|_| PixelAppearanceError)?
        .len()
        > MAX_CHARACTER_BYTES
    {
        return Err(PixelAppearanceError);
    }
    let id = identifier(character, "id")?;
    if id.len() > 100 || id.starts_with("builtin:") {
        return Err(PixelAppearanceError);
    }
    visible(character, "ownerId", 256)?;
    visible(character, "name", 40)?;
    validate_image(&character["image"])?;
    validate_character_presentation(character)?;
    let mut references = BTreeMap::new();
    collect_images(character, &mut references)?;
    if references.is_empty() || references.len() > MAX_SELECTED_IMAGES {
        return Err(PixelAppearanceError);
    }
    let canvas = references.values().next().ok_or(PixelAppearanceError)?;
    if references.values().any(|size| size != canvas) {
        return Err(PixelAppearanceError);
    }
    Ok(references)
}

fn collect_images(value: &Value, references: &mut BTreeMap<String, (u32, u32)>) -> Result<()> {
    match value {
        Value::Object(fields) if fields.contains_key("kind") => {
            validate_image(value)?;
            let id = identifier(value, "assetRef")?;
            let size = (
                integer(value, "width", 1, 512)? as u32,
                integer(value, "height", 1, 512)? as u32,
            );
            if references
                .insert(id.to_owned(), size)
                .is_some_and(|before| before != size)
            {
                return Err(PixelAppearanceError);
            }
        }
        Value::Object(fields) => {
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

// Preserve the original presentation helpers' extra-field behavior. Only the
// original selected-character/image boundaries reject unknown object keys.
fn validate_character_presentation(value: &Value) -> Result<()> {
    if let Some(images) = value.get("directionImages") {
        let images = images
            .as_object()
            .filter(|images| images.len() <= 4)
            .ok_or(PixelAppearanceError)?;
        for (direction, image) in images {
            if !DIRECTIONS.contains(&direction.as_str()) {
                return Err(PixelAppearanceError);
            }
            validate_image(image)?;
        }
    }
    if let Some(animations) = value.get("characterAnimations") {
        let animations = animations
            .as_object()
            .filter(|animations| animations.len() <= CHARACTER_ACTIONS.len())
            .ok_or(PixelAppearanceError)?;
        for (action, animation) in animations {
            if !CHARACTER_ACTIONS.contains(&action.as_str()) {
                return Err(PixelAppearanceError);
            }
            validate_animation(animation)?;
        }
    }
    if let Some(points) = value.get("contactPoints") {
        let points = points
            .as_object()
            .filter(|points| points.len() <= CHARACTER_ACTIONS.len())
            .ok_or(PixelAppearanceError)?;
        for (action, points) in points {
            if !CHARACTER_ACTIONS.contains(&action.as_str()) {
                return Err(PixelAppearanceError);
            }
            validate_direction_points(points)?;
        }
    }
    Ok(())
}

fn validate_direction_points(value: &Value) -> Result<()> {
    let points = value
        .as_object()
        .filter(|points| points.len() <= 4)
        .ok_or(PixelAppearanceError)?;
    for (direction, point) in points {
        if !DIRECTIONS.contains(&direction.as_str()) {
            return Err(PixelAppearanceError);
        }
        for key in ["x", "y"] {
            if !point[key]
                .as_f64()
                .is_some_and(|number| number.is_finite() && (0.0..=1.0).contains(&number))
            {
                return Err(PixelAppearanceError);
            }
        }
    }
    Ok(())
}

fn validate_image(image: &Value) -> Result<()> {
    let fields = image.as_object().ok_or(PixelAppearanceError)?;
    if fields
        .keys()
        .any(|key| !matches!(key.as_str(), "kind" | "assetRef" | "width" | "height"))
        || image["kind"] != "asset"
    {
        return Err(PixelAppearanceError);
    }
    integer(image, "width", 1, 512)?;
    integer(image, "height", 1, 512)?;
    lower_hex(identifier(image, "assetRef")?, 32)
}

fn validate_animation(value: &Value) -> Result<()> {
    let frames = array(value, "frames", 0, 10)?;
    integer(value, "frameDurationMs", 500, 10000)?;
    value["loop"].as_bool().ok_or(PixelAppearanceError)?;
    validate_frames(frames)?;
    if let Some(directions) = value.get("directions") {
        let directions = directions
            .as_object()
            .filter(|directions| directions.len() <= 4)
            .ok_or(PixelAppearanceError)?;
        for (direction, frames) in directions {
            if !DIRECTIONS.contains(&direction.as_str()) {
                return Err(PixelAppearanceError);
            }
            let frames = frames
                .as_array()
                .filter(|frames| frames.len() <= 10)
                .ok_or(PixelAppearanceError)?;
            validate_frames(frames)?;
        }
    }
    Ok(())
}

fn validate_frames(frames: &[Value]) -> Result<()> {
    for frame in frames {
        validate_image(frame)?;
        if frames.first().is_some_and(|first| {
            first["width"] != frame["width"] || first["height"] != frame["height"]
        }) {
            return Err(PixelAppearanceError);
        }
    }
    Ok(())
}

fn identifier<'a>(value: &'a Value, key: &str) -> Result<&'a str> {
    let value = value[key].as_str().ok_or(PixelAppearanceError)?;
    if value.is_empty()
        || value.len() > 128
        || !value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"._:-".contains(&byte))
    {
        return Err(PixelAppearanceError);
    }
    Ok(value)
}

fn visible<'a>(value: &'a Value, key: &str, max: usize) -> Result<&'a str> {
    let value = value[key].as_str().ok_or(PixelAppearanceError)?;
    if value.trim().is_empty() || value.chars().count() > max || value.chars().any(char::is_control)
    {
        return Err(PixelAppearanceError);
    }
    Ok(value)
}

fn integer(value: &Value, key: &str, min: u64, max: u64) -> Result<u64> {
    value[key]
        .as_u64()
        .filter(|number| *number >= min && *number <= max)
        .ok_or(PixelAppearanceError)
}

fn array<'a>(value: &'a Value, key: &str, min: usize, max: usize) -> Result<&'a Vec<Value>> {
    value[key]
        .as_array()
        .filter(|values| values.len() >= min && values.len() <= max)
        .ok_or(PixelAppearanceError)
}

fn lower_hex(value: &str, length: usize) -> Result<()> {
    if value.len() != length
        || !value
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
    {
        return Err(PixelAppearanceError);
    }
    Ok(())
}

// The existing Kotlin strict JSON reader rejects duplicate keys. Preserve that
// boundary before converting the owned manifest to ordinary Serde values.
struct UniqueJson(Value);

impl<'de> Deserialize<'de> for UniqueJson {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        struct UniqueVisitor;

        impl<'de> Visitor<'de> for UniqueVisitor {
            type Value = UniqueJson;

            fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                formatter.write_str("finite JSON with unique object keys")
            }

            fn visit_bool<E: de::Error>(self, value: bool) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::Bool(value)))
            }

            fn visit_i64<E: de::Error>(self, value: i64) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::Number(value.into())))
            }

            fn visit_u64<E: de::Error>(self, value: u64) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::Number(value.into())))
            }

            fn visit_f64<E: de::Error>(self, value: f64) -> std::result::Result<Self::Value, E> {
                Number::from_f64(value)
                    .map(|value| UniqueJson(Value::Number(value)))
                    .ok_or_else(|| E::custom("non-finite number"))
            }

            fn visit_str<E: de::Error>(self, value: &str) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::String(value.to_owned())))
            }

            fn visit_string<E: de::Error>(
                self,
                value: String,
            ) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::String(value)))
            }

            fn visit_none<E: de::Error>(self) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::Null))
            }

            fn visit_unit<E: de::Error>(self) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::Null))
            }

            fn visit_seq<A: SeqAccess<'de>>(
                self,
                mut sequence: A,
            ) -> std::result::Result<Self::Value, A::Error> {
                let mut values = Vec::new();
                while let Some(value) = sequence.next_element::<UniqueJson>()? {
                    values.push(value.0);
                }
                Ok(UniqueJson(Value::Array(values)))
            }

            fn visit_map<A: MapAccess<'de>>(
                self,
                mut object: A,
            ) -> std::result::Result<Self::Value, A::Error> {
                let mut values = Map::new();
                while let Some(key) = object.next_key::<String>()? {
                    if values.contains_key(&key) {
                        return Err(de::Error::custom("duplicate object key"));
                    }
                    values.insert(key, object.next_value::<UniqueJson>()?.0);
                }
                Ok(UniqueJson(Value::Object(values)))
            }
        }

        deserializer.deserialize_any(UniqueVisitor)
    }
}
