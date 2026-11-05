//! Current native source projection for the local rendering/version manifest.
//! This performs no asset read, persistence, transfer, or publication admission.

use serde_json::{Value, json};
use yichen_identity::{DeviceLicense, IdentityLocalProfile, PersonIdentity};

use crate::host;
use crate::pixel_appearance;

const MAX_RENDERING_MANIFEST_BYTES: usize = 512 * 1024;

// Only Host calls this after its original current-session binding check. Root,
// device, and wire workspace come from native types, never from request metadata.
pub(crate) fn version_owned_manifest(
    identity: &PersonIdentity,
    device: &DeviceLicense,
    profile: &IdentityLocalProfile,
    generation: u64,
    manifest_json: &str,
) -> host::Result<Value> {
    if profile.person_id() != identity.person_id() {
        return Err("pixel_room.source_owner_mismatch".to_owned());
    }
    device
        .verify(identity)
        .map_err(|_| "workspace.local_license_invalid".to_owned())?;
    let prepared = pixel_appearance::prepare_owned_manifest(
        manifest_json.as_bytes(), identity.person_id().as_str(),
    )
    .map_err(|error| error.code().to_owned())?;
    let manifest_json = serde_json::to_string(&json!({
        "character": prepared.character,
        "assets": prepared.assets,
    }))
    .map_err(|_| "pixel_room.ai_avatar_invalid".to_owned())?;
    if manifest_json.len() > MAX_RENDERING_MANIFEST_BYTES {
        return Err("pixel_room.ai_avatar_invalid".to_owned());
    }
    Ok(json!({
        "native_generation": generation,
        "source_ref": {
            "person_id": identity.person_id().as_str(),
            "device_id": device.device_id().as_str(),
            "source_workspace_id": profile.personal_workspace_id(),
            "software_id": "beichen",
        },
        "content_version": prepared.content_version,
        "manifest_json": manifest_json,
    }))
}
