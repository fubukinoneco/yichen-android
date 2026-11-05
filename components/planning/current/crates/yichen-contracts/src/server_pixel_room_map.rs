use serde::{Deserialize, Serialize};

use crate::{ContractValidationError, SERVER_PIXEL_ROOM_WORLD_FRAGMENT_MAX_BYTES,
    SERVER_PIXEL_ROOM_WORLD_MAX_BYTES, SERVER_PIXEL_ROOM_WORLD_MAX_PARTS};

/// The authenticated publication binding supplies the actor and source; they are not arguments.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(deny_unknown_fields)]
pub struct ServerPixelRoomMapWritePart {
    pub mutation_id: String,
    pub upload_id: String,
    pub map_id: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub expected_revision: u64,
    pub part_index: u16,
    pub part_count: u16,
    pub total_byte_length: usize,
    pub fragment: String,
}

impl ServerPixelRoomMapWritePart {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_intent(&self.mutation_id, &self.upload_id)?;
        if self.map_id.trim().is_empty() || self.map_id.chars().count() > 128
            || self.map_id.chars().any(char::is_control) {
            return Err(ContractValidationError::new("map_id", "must be a bounded visible map identifier"));
        }
        if self.part_count == 0 || self.part_count > SERVER_PIXEL_ROOM_WORLD_MAX_PARTS
            || self.part_index >= self.part_count {
            return Err(ContractValidationError::new("part_index", "must fit the ordered upload"));
        }
        if self.total_byte_length == 0 || self.total_byte_length > SERVER_PIXEL_ROOM_WORLD_MAX_BYTES
            || self.fragment.is_empty() || self.fragment.len() > SERVER_PIXEL_ROOM_WORLD_FRAGMENT_MAX_BYTES {
            return Err(ContractValidationError::new("fragment", "must fit the original world transfer bounds"));
        }
        Ok(())
    }
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(deny_unknown_fields)]
pub struct ServerPixelRoomMapUploadAbort {
    pub mutation_id: String,
    pub upload_id: String,
}

impl ServerPixelRoomMapUploadAbort {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_intent(&self.mutation_id, &self.upload_id)
    }
}

fn validate_intent(mutation: &str, upload: &str) -> Result<(), ContractValidationError> {
    for (field, value) in [("mutation_id", mutation), ("upload_id", upload)] {
        if value.len() != 32 || !value.bytes().all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase()) {
            return Err(ContractValidationError::new(field, "must be 32 lowercase hexadecimal characters"));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn part() -> ServerPixelRoomMapWritePart {
        ServerPixelRoomMapWritePart { mutation_id: "1".repeat(32), upload_id: "2".repeat(32),
            map_id: "member-room".into(), expected_revision: 7, part_index: 0, part_count: 1,
            total_byte_length: 2, fragment: "{}".into() }
    }

    #[test]
    fn map_fragment_keeps_original_utf8_and_order_bounds() {
        let mut part = part();
        part.fragment = "界".repeat(SERVER_PIXEL_ROOM_WORLD_FRAGMENT_MAX_BYTES / 3);
        part.total_byte_length = part.fragment.len();
        assert!(part.validate().is_ok());
        part.fragment.push('界');
        assert!(part.validate().is_err());
        part.fragment = "{}".into();
        part.total_byte_length = SERVER_PIXEL_ROOM_WORLD_MAX_BYTES + 1;
        assert!(part.validate().is_err());
        part.total_byte_length = 2;
        part.part_index = part.part_count;
        assert!(part.validate().is_err());
    }

    #[test]
    fn map_arguments_never_accept_actor_role_or_source_claims() {
        let original = serde_json::to_value(part()).unwrap();
        for field in ["actor_id", "member_id", "workspace_id", "native_core", "role", "mode"] {
            let mut value = original.clone();
            value.as_object_mut().unwrap().insert(field.into(), serde_json::json!("forged"));
            assert!(serde_json::from_value::<ServerPixelRoomMapWritePart>(value).is_err());
        }
        let mut abort = ServerPixelRoomMapUploadAbort { mutation_id: "a".repeat(32), upload_id: "b".repeat(32) };
        assert!(abort.validate().is_ok());
        abort.upload_id = "B".repeat(32);
        assert!(abort.validate().is_err());
        assert!(serde_json::from_value::<ServerPixelRoomMapUploadAbort>(serde_json::json!({
            "mutation_id": "a".repeat(32), "upload_id": "b".repeat(32), "member_id": "c".repeat(32)
        })).is_err());
    }
}
