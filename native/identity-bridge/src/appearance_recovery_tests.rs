//! Pure native correlation with labelled Task data, not TLS or platform proof.
use super::*;
use crate::appearance_publication_owner::tests::{NOW, completed, upload_fixture};
use yichen_contracts::{RemoteRequestEffect, UnifiedTransferState};

fn renewed(original: &CapturedAppearanceSession, now: u64) -> CapturedAppearanceSession {
    let mut current = original.clone();
    current.generation += 1;
    current.auth_session_id = "new-private-native-auth".into();
    current.peer_handle = "new-private-peer-handle".into();
    current.credential_binding = "f".repeat(64);
    current.session.session_id = "new-private-successful-session".into();
    current.session.policy_generation += 1;
    current.session.created_at_unix_ms = now - 1;
    current.session.idle_expires_at_unix_ms = now + 900_000;
    current.session.expires_at_unix_ms = now + 3_600_000;
    current
}

#[test]
fn appearance_readonly_recovery_queries_old_task_without_refilling_expired_wrapper() {
    let (_fixture, old, asset) = upload_fixture();
    let mut task = asset.captured;
    let original_context = task.expected.context.clone();
    let original_descriptor = task.descriptor().clone();
    let (action, response) = completed(&old, &task);
    task.observe_task_response(&old, &action, &response, NOW).unwrap();
    let now = old.remote_session().idle_expires_at_unix_ms + 1;
    let current = renewed(&old, now);
    assert_eq!(task.prepare(&current, Action::Query { identity: original_descriptor.identity.clone() }, now).err().unwrap(),
        "workspace.scope_changed");
    let query = task.prepare_readonly_recovery(&current, now).unwrap();
    assert_eq!(query.request().effect, RemoteRequestEffect::ReadOnly);
    assert!(query.request().idempotency.is_none());
    let wire = serde_json::to_value(query.request()).unwrap();
    assert_eq!(wire["scope"]["session_id"], current.remote_session().session_id);
    assert_eq!(wire["operation"], "pdi.appearance.transfer");
    assert_eq!(wire["payload"], serde_json::to_value(Action::Query { identity: original_descriptor.identity.clone() }).unwrap());
    let observed = query.decode(&current, serde_json::to_value(response).unwrap(), now).unwrap();
    assert!(observed.original_task().same_task(&task));
    assert_eq!(task.expected.context, original_context);
    assert_eq!(task.descriptor(), &original_descriptor);
    assert_eq!(task.session, old);
    assert!(matches!(observed.response(), Response::Task { task, receipt: Some(_), .. } if task.state == UnifiedTransferState::Completed));
    assert_eq!(task.revalidate(&current, now).unwrap_err(), "workspace.scope_changed");
}

#[test]
fn appearance_readonly_recovery_rejects_stable_source_target_pin_and_current_changes() {
    let (_fixture, old, mut asset) = upload_fixture();
    let (action, response) = completed(&old, &asset.captured);
    asset.captured.observe_task_response(&old, &action, &response, NOW).unwrap();
    let current = renewed(&old, NOW);
    for field in ["database", "host_person", "host_device", "target", "person", "device", "source", "software", "certificate", "pin"] {
        let mut bad = current.clone();
        match field {
            "database" => bad.workspace_database_key.push('x'),
            "host_person" => bad.host.person_id = "a".repeat(64),
            "host_device" => bad.host.device_id = "a".repeat(32),
            "target" => bad.host.source_workspace_id.push('x'),
            "person" => bad.local_source.person_id = "a".repeat(64),
            "device" => bad.local_source.device_id = "a".repeat(32),
            "source" => bad.local_source.source_workspace_id.push('x'),
            "software" => bad.local_source.software_id.push('x'),
            "certificate" => bad.peer_certificate.push('x'),
            _ => bad.peer_fingerprint = "0".repeat(64),
        }
        assert_eq!(asset.captured.prepare_readonly_recovery(&bad, NOW).err().unwrap(), "workspace.source_mismatch", "{field}");
    }
    let query = asset.captured.prepare_readonly_recovery(&current, NOW).unwrap();
    let mut replaced = current.clone();
    replaced.session.session_id.push('x');
    assert_eq!(query.decode(&replaced, serde_json::to_value(&response).unwrap(), NOW).err().unwrap(), "workspace.scope_changed");
    let expired = current.remote_session().idle_expires_at_unix_ms;
    assert_eq!(query.decode(&current, serde_json::to_value(response).unwrap(), expired).err().unwrap(), "workspace.session_expired");
    assert_eq!(asset.captured.prepare_readonly_recovery(&current, expired).err().unwrap(), "workspace.session_expired");
}

#[test]
fn appearance_readonly_recovery_keeps_unknown_and_rejects_foreign_or_missing_receipt() {
    let (_fixture, old, mut asset) = upload_fixture();
    let (action, completed) = completed(&old, &asset.captured);
    asset.captured.observe_task_response(&old, &action, &completed, NOW).unwrap();
    let current = renewed(&old, NOW);
    let query = asset.captured.prepare_readonly_recovery(&current, NOW).unwrap();
    let original_length = asset.captured.descriptor().total_bytes;
    let completed_json = serde_json::to_value(&completed).unwrap();
    assert_eq!(completed_json["receipt"]["size_bytes"].as_u64(), Some(original_length));
    let wrong_length = original_length.checked_add(1).expect("bounded fixture length");
    assert_ne!(wrong_length, original_length);
    for state in [UnifiedTransferState::Committing, UnifiedTransferState::EffectUncertain,
        UnifiedTransferState::Disconnected, UnifiedTransferState::Failed] {
        let mut response = completed.clone();
        let Response::Task { task, receipt, .. } = &mut response else { unreachable!() };
        task.state = state; *receipt = None;
        let observation = query.decode(&current, serde_json::to_value(response).unwrap(), NOW).unwrap();
        assert!(matches!(observation.response(), Response::Task { receipt: None, .. }));
    }
    for field in ["identity", "sink", "actor", "hash", "length", "missing", "task", "kind"] {
        let mut response = serde_json::to_value(&completed).unwrap();
        match field {
            "identity" => response["receipt"]["identity"]["transfer_id"] = serde_json::json!("foreign-task"),
            "sink" => response["receipt"]["object"]["object_id"] = serde_json::json!("foreign-sink"),
            "actor" => response["receipt"]["actor"]["device_id"] = serde_json::json!("a".repeat(32)),
            "hash" => response["receipt"]["sha256"] = serde_json::json!("a".repeat(64)),
            "length" => response["receipt"]["size_bytes"] = serde_json::json!(wrong_length),
            "missing" => response["receipt"] = Value::Null,
            "task" => response["task"]["identity"]["idempotency_key"] = serde_json::json!("foreign-key"),
            _ => response["result"] = serde_json::json!("ticket"),
        }
        assert!(query.decode(&current, response, NOW).is_err(), "{field}");
    }
    assert_eq!(asset.captured.session, old);
}

#[test]
fn appearance_readonly_recovery_never_queries_an_unconfirmed_enqueue() {
    let (_fixture, old, mut asset) = upload_fixture();
    let current = renewed(&old, NOW);
    assert!(!asset.captured.has_observed_remote_task());
    assert_eq!(asset.captured.prepare_readonly_recovery(&current, NOW).err().unwrap(), "workspace.appearance_recovery_unavailable");
    let (action, mut response) = completed(&old, &asset.captured);
    let Response::Task { task, .. } = &mut response else { unreachable!() };
    task.identity.idempotency_key = "foreign-operation".into();
    assert!(asset.captured.observe_task_response(&old, &action, &response, NOW).is_err());
    assert!(!asset.captured.has_observed_remote_task());
}
