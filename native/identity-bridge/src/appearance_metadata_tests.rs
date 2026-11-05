//! Pure data tests. No native identity, authenticated Host, PNG bytes or I/O is simulated.
//! The copied Desktop vector is consumed as supplied; producer execution is separate evidence.
use super::*;

fn source() -> PdiSoftwareSourceRefV1 {
    PdiSoftwareSourceRefV1 {
        person_id: "a".repeat(64),
        device_id: "b".repeat(32),
        source_workspace_id: "wire-source".into(),
        software_id: "beichen".into(),
    }
}

fn fixture(count: usize, byte_length: u64) -> (Value, Vec<PersonalAppearanceTransferAsset>) {
    assert!(count > 0);
    let assets: Vec<_> = (1..=count).map(|index| PersonalAppearanceTransferAsset {
        asset_id: format!("{index:032x}"),
        sha256: format!("{:064x}", index + 1024),
        byte_length,
        mime_type: "image/png".into(),
    }).collect();
    let image = |asset: &PersonalAppearanceTransferAsset| json!({
        "kind": "asset", "assetRef": asset.asset_id, "width": 2, "height": 2,
    });
    let character = json!({
        "id": "remote-metadata", "ownerId": source().person_id, "name": "Remote",
        "image": image(&assets[0]),
        "otherImages": assets.iter().skip(1).map(image).collect::<Vec<_>>(),
    });
    (character, assets)
}

fn wire(character: &Value, assets: &[PersonalAppearanceTransferAsset]) -> Vec<u8> {
    serde_json::to_vec(&json!({"character": character, "assets": assets})).unwrap()
}

fn decode(character: &Value, assets: &[PersonalAppearanceTransferAsset]) -> AppearanceMetadata {
    let version = compute_personal_pixel_ai_appearance_version(character, assets).unwrap();
    decode_remote_manifest(&source(), &version, &wire(character, assets)).unwrap()
}

fn reject(raw: &[u8], version: &str) {
    assert_eq!(decode_remote_manifest(&source(), version, raw).unwrap_err(), INVALID);
}

#[derive(Deserialize)]
struct DesktopVector {
    vector_version: u32,
    source_ref: PdiSoftwareSourceRefV1,
    content_version: String,
    content_encoded: String,
    describe: Value,
}

fn golden() -> DesktopVector {
    serde_json::from_str(include_str!(
        "../../../tests/fixtures/pdi-origin-appearance-v3/personal-appearance-metadata-v1.json"
    )).unwrap()
}

#[test]
fn desktop_raw_golden_preserves_serde_float_and_negative_zero() {
    let vector = golden();
    assert_eq!(vector.vector_version, 1);
    assert_eq!(vector.content_encoded.len() as u64, vector.describe["total_byte_length"].as_u64().unwrap());
    let manifest = decode_remote_manifest(&vector.source_ref, &vector.content_version, vector.content_encoded.as_bytes()).unwrap();
    assert_eq!(manifest.source_ref, vector.source_ref);
    assert_eq!(manifest.content_version, vector.content_version);
    assert_eq!(manifest.assets.len(), 1);
    assert!(manifest.character["wireNumbers"][0].is_f64());
    assert!(manifest.character["wireNumbers"][1].as_f64().unwrap().is_sign_negative());
    assert_eq!(serde_json::to_string(&manifest.character["wireNumbers"]).unwrap(), "[1.0,-0.0]");
    assert_eq!(serde_json::to_value(&manifest.assets[0]).unwrap().as_object().unwrap().len(), 4);
}

#[test]
fn numeric_kinds_and_negative_zero_are_not_normalized_before_hashing() {
    let vector = golden();
    for replacement in ["[1,-0.0]", "[1.0,0.0]", "[1,0]"] {
        let changed = vector.content_encoded.replace("[1.0,-0.0]", replacement);
        assert_ne!(changed, vector.content_encoded);
        assert_eq!(decode_remote_manifest(&vector.source_ref, &vector.content_version, changed.as_bytes()).unwrap_err(), INVALID);
    }
    for replacement in ["[NaN,-0.0]", "[1e999,-0.0]"] {
        let changed = vector.content_encoded.replace("[1.0,-0.0]", replacement);
        assert_eq!(decode_remote_manifest(&vector.source_ref, &vector.content_version, changed.as_bytes()).unwrap_err(), INVALID);
    }
}

#[test]
fn remote_rules_do_not_acquire_local_selected_character_restrictions() {
    let (mut character, assets) = fixture(1, 1);
    character["id"] = json!("builtin:remote-data");
    character["name"] = json!("n".repeat(128));
    character["image"]["width"] = json!(2048);
    character["image"]["height"] = json!(2048);
    character["wireNumbers"] = serde_json::from_str("[1.0,-0.0]").unwrap();
    let manifest = decode(&character, &assets);
    assert_eq!(manifest.character, character);
    character["name"] = json!("n".repeat(129));
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
    character["name"] = json!("Remote");
    character["image"]["width"] = json!(2049);
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
}

#[test]
fn raw_content_and_assets_have_the_original_strict_typed_fields() {
    let (character, assets) = fixture(1, 1);
    let version = compute_personal_pixel_ai_appearance_version(&character, &assets).unwrap();
    let original: Value = serde_json::from_slice(&wire(&character, &assets)).unwrap();
    let mut changed = original.clone();
    changed["unexpected"] = json!(true);
    reject(&serde_json::to_vec(&changed).unwrap(), &version);
    let mut changed = original.clone();
    changed["assets"][0]["unexpected"] = json!(true);
    reject(&serde_json::to_vec(&changed).unwrap(), &version);
    let character_json = serde_json::to_string(&character).unwrap();
    let assets_json = serde_json::to_string(&assets).unwrap();
    reject(format!("{{\"character\":{character_json},\"character\":{character_json},\"assets\":{assets_json}}}").as_bytes(), &version);
    for length in ["1.0", "true", "-1", "18446744073709551616", "null", "\"1\""] {
        let raw = String::from_utf8(wire(&character, &assets)).unwrap();
        let changed = raw.replace("\"byte_length\":1", &format!("\"byte_length\":{length}"));
        assert_ne!(raw, changed);
        reject(changed.as_bytes(), &version);
    }
    let changed = format!("{{\"character\":{character_json},\"assets\":{assets_json},\"assets\":{assets_json}}}");
    reject(changed.as_bytes(), &version);
}

#[test]
fn owner_echo_and_expected_version_are_separate_from_owner_stripped_hash() {
    let (mut character, assets) = fixture(1, 1);
    let version = compute_personal_pixel_ai_appearance_version(&character, &assets).unwrap();
    reject(&wire(&character, &assets), &"f".repeat(64));
    character["ownerId"] = json!("e".repeat(64));
    assert_eq!(compute_personal_pixel_ai_appearance_version(&character, &assets).unwrap(), version);
    reject(&wire(&character, &assets), &version);
    let mut expected = source();
    expected.person_id = "e".repeat(64);
    assert!(decode_remote_manifest(&expected, &version, &wire(&character, &assets)).is_ok());
    for invalid in ["beichen-other", ""] {
        expected.software_id = invalid.into();
        assert_eq!(decode_remote_manifest(&expected, &version, &wire(&character, &assets)).unwrap_err(), INVALID);
    }
    reject(&wire(&character, &assets), "invalid-version");
}

#[test]
fn asset_array_order_is_not_a_version_or_permission_change() {
    let (character, assets) = fixture(2, 1);
    let original = decode(&character, &assets);
    let mut reversed = assets.clone();
    reversed.reverse();
    let manifest = decode_remote_manifest(&source(), &original.content_version, &wire(&character, &reversed)).unwrap();
    assert_eq!(manifest.assets, reversed);
    assert_eq!(manifest.content_version, original.content_version);
    assert_ne!(manifest.assets, original.assets);
}

#[test]
fn asset_references_are_an_exact_unique_png_metadata_closure() {
    let (character, assets) = fixture(2, 1);
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_ok());
    assert!(validate_personal_pixel_ai_appearance(&character, &assets[..1]).is_err());
    let mut duplicate = assets.clone();
    duplicate.push(assets[0].clone());
    assert!(validate_personal_pixel_ai_appearance(&character, &duplicate).is_err());
    let (_, extra) = fixture(3, 1);
    assert!(validate_personal_pixel_ai_appearance(&character, &extra).is_err());
    let mut changed = character.clone();
    changed["image"]["kind"] = json!("atlas");
    assert!(validate_personal_pixel_ai_appearance(&changed, &assets).is_err());
    let mut invalid = assets.clone();
    invalid[0].mime_type = "image/jpeg".into();
    assert!(validate_personal_pixel_ai_appearance(&character, &invalid).is_err());
    invalid[0] = assets[0].clone();
    invalid[0].sha256 = "G".repeat(64);
    assert!(validate_personal_pixel_ai_appearance(&character, &invalid).is_err());
}

#[test]
fn presentation_helpers_keep_remote_frames_directions_and_anchor_bounds() {
    let (mut character, assets) = fixture(1, 1);
    let image = character["image"].clone();
    character["directionImages"] = json!({"up": image});
    character["characterAnimations"] = json!({"idle": {
        "frames": [image], "frameDurationMs": 500, "loop": true, "directions": {"down": [image]},
    }});
    character["contactPoints"] = serde_json::from_str("{\"idle\":{\"down\":{\"x\":-0.0,\"y\":1.0}}}").unwrap();
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_ok());
    let version = decode(&character, &assets).content_version;
    for duration in [499, 10001] {
        let mut invalid = character.clone();
        invalid["characterAnimations"]["idle"]["frameDurationMs"] = json!(duration);
        reject(&wire(&invalid, &assets), &version);
    }
    let mut invalid = character.clone();
    invalid["characterAnimations"]["idle"]["frames"] = json!(vec![image.clone(); 11]);
    assert!(validate_personal_pixel_ai_appearance(&invalid, &assets).is_err());
    let mut invalid = character.clone();
    invalid["contactPoints"]["idle"]["down"]["x"] = json!(1.01);
    assert!(validate_personal_pixel_ai_appearance(&invalid, &assets).is_err());
    let mut invalid = character.clone();
    invalid["directionImages"] = json!({"north": image});
    assert!(validate_personal_pixel_ai_appearance(&invalid, &assets).is_err());
    let mut invalid = character.clone();
    invalid["image"]["width"] = serde_json::from_str("2.0").unwrap();
    assert!(validate_personal_pixel_ai_appearance(&invalid, &assets).is_err());
    character["characterAnimations"]["idle"]["frameDurationMs"] = json!(10000);
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_ok());
}

#[test]
fn original_asset_count_per_asset_and_total_byte_limits_are_independent() {
    let (character, assets) = fixture(512, 1);
    assert_eq!(decode(&character, &assets).assets.len(), 512);
    let (character, assets) = fixture(513, 1);
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
    let (character, mut assets) = fixture(1, 1_400_000);
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_ok());
    assets[0].byte_length = 1_400_001;
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
    assets[0].byte_length = 0;
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
    let (character, mut assets) = fixture(9, 1_400_000);
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
    assets[8].byte_length = PIXEL_AI_APPEARANCE_MAX_BYTES - 8 * 1_400_000;
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_ok());
    assets[8].byte_length += 1;
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
}

#[test]
fn original_character_serialized_byte_limit_is_inclusive() {
    let (mut character, assets) = fixture(1, 1);
    character["padding"] = json!("");
    let base = serde_json::to_vec(&character).unwrap().len();
    character["padding"] = json!("x".repeat(PIXEL_AI_APPEARANCE_MAX_CHARACTER_BYTES - base));
    assert_eq!(serde_json::to_vec(&character).unwrap().len(), PIXEL_AI_APPEARANCE_MAX_CHARACTER_BYTES);
    decode(&character, &assets);
    character["padding"] = json!(format!("{}x", character["padding"].as_str().unwrap()));
    assert!(validate_personal_pixel_ai_appearance(&character, &assets).is_err());
}

#[test]
fn raw_utf8_and_raw_512k_limit_are_checked_before_content_processing() {
    let (character, assets) = fixture(1, 1);
    let version = compute_personal_pixel_ai_appearance_version(&character, &assets).unwrap();
    reject(&[], &version);
    reject(&[0xff, 0xfe], &version);
    let mut raw = wire(&character, &assets);
    raw.resize(MANIFEST_MAX_BYTES, b' ');
    assert!(decode_remote_manifest(&source(), &version, &raw).is_ok());
    raw.push(b' ');
    reject(&raw, &version);
    let mut invalid = wire(&character, &assets);
    invalid.push(b'x');
    reject(&invalid, &version);
}

#[test]
fn complete_manifest_512k_guard_includes_source_and_version_overhead() {
    // Isolate the size guard: this synthetic padded object is not a valid rendering manifest.
    let (character, assets) = fixture(1, 1);
    let mut manifest = decode(&character, &assets);
    manifest.character = json!({"padding": ""});
    let base = serde_json::to_vec(&manifest).unwrap().len();
    manifest.character["padding"] = json!("x".repeat(MANIFEST_MAX_BYTES - base));
    assert_eq!(serde_json::to_vec(&manifest).unwrap().len(), MANIFEST_MAX_BYTES);
    assert!(check_complete_manifest_size(&manifest).is_ok());
    manifest.character["padding"] = json!(format!("{}x", manifest.character["padding"].as_str().unwrap()));
    assert!(wire(&manifest.character, &manifest.assets).len() < MANIFEST_MAX_BYTES);
    assert_eq!(check_complete_manifest_size(&manifest).unwrap_err(), INVALID);
}

#[test]
fn one_byte_declared_png_is_only_content_metadata_not_png_or_source_authority() {
    let (mut character, assets) = fixture(1, 1);
    let first = decode(&character, &assets);
    let mut unrelated = source();
    unrelated.person_id = "e".repeat(64);
    unrelated.device_id = "f".repeat(32);
    unrelated.source_workspace_id = "unproven-but-well-formed-source".into();
    character["ownerId"] = json!(unrelated.person_id);
    let data = decode_remote_manifest(&unrelated, &first.content_version, &wire(&character, &assets)).unwrap();
    assert_eq!(data.source_ref, unrelated);
    assert_eq!(data.assets[0].byte_length, 1);
    assert_eq!(data.content_version, first.content_version);
    // No PNG bytes, credentials, native scope, trust record or token were supplied or returned.
}
