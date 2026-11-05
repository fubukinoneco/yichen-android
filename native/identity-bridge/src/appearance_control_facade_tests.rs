//! Actual native Host/current/root/license/proved-peer services. Remote TLS
//! success is the existing labelled private-owner fixture, never network proof.
use super::*;

pub(super) const OWNER: &str = "original-private-pdi-owner";

pub(super) fn current(f: &ControlFixture) -> Value {
    let s = f.native.host.authenticated().unwrap();
    json!({"generation":f.native.host.generation,"auth_session_id":s.session_id,
        "formal_person_id":s.root_identity.identity().person_id().as_str(),"workspace_database_key":s.profile.workspace_database_key()})
}

pub(super) fn invoke(f: &mut ControlFixture, op: &str, mut input: Value) -> Result<Value> {
    input["op"] = json!(op);
    let request = serde_json::from_value::<Request>(input).map_err(|_| "identity.request_invalid".to_owned())?;
    f.native.host.dispatch(request, None)
}

fn capture_input(f: &ControlFixture, owner: &str) -> Value {
    json!({"current":current(f),"owner_session_handle":owner,"peer_handle":f.handle,
        "credential_binding":f.credential,"session":f.session})
}

pub(super) fn capture(f: &mut ControlFixture, owner: &str) -> Result<Value> {
    let input = capture_input(f, owner);
    invoke(f, "appearance_control_capture_private", input)
}

pub(super) fn authorized_input(f: &ControlFixture, capture: &str, owner: &str) -> Value {
    json!({"current":current(f),"owner_session_handle":owner,"session_capture_handle":capture})
}

fn task(f: &mut ControlFixture, capture: &str, owner: &str, operation: &str) -> Result<Value> {
    let binding = f.binding();
    let mut enqueue = f.enqueue(&binding);
    enqueue.operation_id = operation.into();
    let mut input = authorized_input(f, capture, owner);
    input["binding"] = serde_json::to_value(binding).unwrap();
    input["enqueue"] = serde_json::to_value(enqueue).unwrap();
    invoke(f, "appearance_control_task_capture_private", input)
}

pub(super) fn prepare_request(f: &mut ControlFixture, capture: &str, task: &Value, action: Action) -> Result<Value> {
    let mut input = authorized_input(f, capture, OWNER);
    input["task_handle"] = task["task_handle"].clone();
    input["action"] = serde_json::to_value(action).unwrap();
    invoke(f, "appearance_control_prepare_private", input)
}

pub(super) fn identity(task: &Value) -> yichen_contracts::UnifiedTransferIdentity {
    serde_json::from_value(task["descriptor"]["identity"].clone()).unwrap()
}

pub(super) fn ticket(f: &ControlFixture, task: &Value) -> Value {
    let now = now_ms().unwrap();
    json!({"result":"ticket","binding":{"descriptor":task["descriptor"],"context":{
        "source_id":task["descriptor"]["identity"]["source_id"],"actor":{"kind":"trusted_device",
            "owner_id":f.session.person_id,"device_id":f.session.device_id},
        "session_binding":f.session.session_id,"connection_epoch":f.session.policy_generation},"expires_at_unix_ms":now+60_000},
        "ticket":{"ticket_id":"private-native-ticket","bearer":"c".repeat(64),"expires_at_unix_ms":now+30_000}})
}

pub(super) fn decode(f: &mut ControlFixture, capture: &str, task: &Value, prepared: &Value, response: Value) -> Result<Value> {
    let mut input = authorized_input(f, capture, OWNER);
    input["task_handle"] = task["task_handle"].clone();
    input["prepared_handle"] = prepared["prepared_handle"].clone();
    input["response_data"] = response;
    invoke(f, "appearance_control_decode_private", input)
}

pub(super) fn retire(f: &mut ControlFixture, owner: &str, capture: &str, target: Value) -> Result<Value> {
    invoke(f, "appearance_control_retire_private", json!({"owner_session_handle":owner,"session_capture_handle":capture,"target":target}))
}

#[test]
fn appearance_facade_capture_binds_private_owner_and_complete_immutable_session() {
    let mut f = ControlFixture::new(true);
    let first = capture(&mut f, OWNER).unwrap();
    assert_eq!(first.as_object().unwrap().len(), 2);
    let handle = first["session_capture_handle"].as_str().unwrap().to_owned();
    assert_eq!(handle.len(), 32);
    assert_eq!(capture(&mut f, OWNER).unwrap(), first);
    assert_eq!(capture(&mut f, "different-owner").unwrap_err(), "workspace.appearance_session_capacity_exceeded");
    let input = authorized_input(&f, &handle, OWNER);
    let authorized = invoke(&mut f, "appearance_control_authorize_private", input).unwrap();
    assert_eq!(authorized, json!({"native_generation":f.native.host.generation,"authorized":true}));
    let input = authorized_input(&f, &handle, "different-owner");
    assert_eq!(invoke(&mut f, "appearance_control_authorize_private", input).unwrap_err(), "workspace.source_mismatch");
    for field in ["session_id", "policy_generation", "created_at_unix_ms", "idle_expires_at_unix_ms", "expires_at_unix_ms"] {
        let mut input = capture_input(&f, OWNER);
        match field {
            "session_id" => input["session"][field] = json!("a-new-successful-session-cannot-refill-this-wrapper"),
            "policy_generation" => input["session"][field] = json!(f.session.policy_generation+1),
            "created_at_unix_ms" => input["session"][field] = json!(f.session.created_at_unix_ms-1),
            "idle_expires_at_unix_ms" => input["session"][field] = json!(f.session.idle_expires_at_unix_ms-1),
            _ => input["session"][field] = json!(f.session.expires_at_unix_ms-1),
        }
        assert_eq!(invoke(&mut f, "appearance_control_capture_private", input).unwrap_err(), "workspace.scope_changed", "{field}");
        assert_eq!(f.native.host.appearance_control.as_ref().unwrap().session_capture_handle, handle);
    }
    assert_eq!(capture(&mut f, OWNER).unwrap(), first);
}

#[test]
fn appearance_facade_rejects_unproved_current_root_session_and_expiry() {
    let mut unproved = ControlFixture::new(false);
    assert_eq!(capture(&mut unproved, OWNER).unwrap_err(), "workspace.session_contract_unproven");
    assert!(unproved.native.host.appearance_control.is_none());
    let mut f = ControlFixture::new(true);
    for field in ["generation", "auth_session_id", "formal_person_id", "workspace_database_key"] {
        let mut input = capture_input(&f, OWNER);
        input["current"][field] = if field == "generation" {json!(f.native.host.generation+1)} else {json!("different-native-binding")};
        assert_eq!(invoke(&mut f, "appearance_control_capture_private", input).unwrap_err(), "identity.authenticated_scope_mismatch");
    }
    for field in ["workspace_id", "person_id", "device_id", "granted_capabilities", "kind", "credential_binding", "expired"] {
        let mut input = capture_input(&f, OWNER);
        match field {
            "granted_capabilities" => input["session"][field] = json!(workspace_proof::CAPABILITIES),
            "kind" => { input["session"][field] = json!("server_member"); input["session"]["server_id"] = json!("server"); input["session"]["member_id"] = json!("member"); }
            "credential_binding" => input[field] = json!("e".repeat(64)),
            "expired" => { input["session"]["created_at_unix_ms"] = json!(f.now-2000); input["session"]["idle_expires_at_unix_ms"] = json!(f.now-1); }
            _ => input["session"][field] = json!("f".repeat(64)),
        }
        assert!(invoke(&mut f, "appearance_control_capture_private", input).is_err(), "{field}");
        assert!(f.native.host.appearance_control.is_none());
    }
    let captured = capture(&mut f, OWNER).unwrap();
    let handle = captured["session_capture_handle"].as_str().unwrap();
    let native_current: CurrentBinding = serde_json::from_value(current(&f)).unwrap();
    assert_eq!(f.native.host.authorize_appearance_capture(&native_current, OWNER, handle, f.session.idle_expires_at_unix_ms).unwrap_err(), "workspace.session_expired");
    // No request accepts a caller-provided clock, policy epoch or expected context.
    let mut forged = authorized_input(&f, handle, OWNER);
    forged["now_unix_ms"] = json!(f.now);
    assert_eq!(invoke(&mut f, "appearance_control_authorize_private", forged).unwrap_err(), "identity.request_invalid");
}

#[test]
fn appearance_facade_task_and_prepared_slots_preserve_unknown_until_explicit_retire() {
    let mut f = ControlFixture::new(true);
    assert_eq!(APPEARANCE_TASK_SLOTS, yichen_interconnect::binary_data::BinaryDataLimits::default().max_streams_per_connection as usize);
    let capture_value = capture(&mut f, OWNER).unwrap();
    let capture = capture_value["session_capture_handle"].as_str().unwrap();
    let tasks: Vec<Value> = (0..4).map(|index| task(&mut f, capture, OWNER, &format!("private-operation-{index}")).unwrap()).collect();
    assert_eq!(task(&mut f, capture, OWNER, "private-operation-0").unwrap(), tasks[0]);
    assert_eq!(task(&mut f, capture, OWNER, "private-operation-4").unwrap_err(), "workspace.appearance_task_capacity_exceeded");
    let binding = f.binding(); let mut enqueue = f.enqueue(&binding); enqueue.operation_id = "private-operation-0".into(); enqueue.chunk_bytes = 131_072;
    let mut conflict = authorized_input(&f, capture, OWNER);
    conflict["binding"] = serde_json::to_value(binding).unwrap(); conflict["enqueue"] = serde_json::to_value(enqueue).unwrap();
    assert_eq!(invoke(&mut f, "appearance_control_task_capture_private", conflict).unwrap_err(), "transfer.conflict");
    let prepared = prepare_request(&mut f, capture, &tasks[0], Action::RenewTicket {identity:identity(&tasks[0])}).unwrap();
    assert_eq!(prepared.as_object().unwrap().len(), 3);
    let request: yichen_contracts::RemoteRequestEnvelope<Value> = serde_json::from_str(prepared["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(request.operation, "pdi.appearance.transfer");
    assert_eq!(request.effect, RemoteRequestEffect::Mutation);
    assert_eq!(request.scope, yichen_contracts::RemoteRequestScope::Session {session_id:f.session.session_id.clone()});
    assert_eq!(request.payload, serde_json::to_value(Action::RenewTicket {identity:identity(&tasks[0])}).unwrap());
    let original_key = yichen_contracts::transfer_operation_wire_key(&identity(&tasks[0]).idempotency_key).unwrap();
    let idempotency = request.idempotency.unwrap();
    assert_eq!(idempotency.key, original_key);
    assert_eq!(idempotency.request_fingerprint, format!("{:x}", Sha256::digest(serde_json::to_vec(&request.payload).unwrap())));
    let mut bad = ticket(&f, &tasks[0]); bad["binding"]["context"]["connection_epoch"] = json!(f.session.policy_generation+1);
    assert!(decode(&mut f, capture, &tasks[0], &prepared, bad).is_err());
    assert_eq!(prepare_request(&mut f, capture, &tasks[0], Action::Query {identity:identity(&tasks[0])}).unwrap_err(), "workspace.appearance_prepared_busy");
    let response = ticket(&f, &tasks[0]);
    let decoded = decode(&mut f, capture, &tasks[0], &prepared, response.clone()).unwrap();
    assert_eq!(decoded, json!({"native_generation":f.native.host.generation,"response":response}));
    assert_eq!(decode(&mut f, capture, &tasks[0], &prepared, response).unwrap_err(), "workspace.appearance_prepared_consumed");
    assert_eq!(prepare_request(&mut f, capture, &tasks[0], Action::Query {identity:identity(&tasks[0])}).unwrap_err(), "workspace.appearance_prepared_busy");
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks[tasks[0]["task_handle"].as_str().unwrap()].prepared.as_ref().unwrap().decoded);
    retire(&mut f, OWNER, capture, json!({"kind":"prepared","task_handle":tasks[0]["task_handle"],"prepared_handle":prepared["prepared_handle"]})).unwrap();
    let query = prepare_request(&mut f, capture, &tasks[0], Action::Query {identity:identity(&tasks[0])}).unwrap();
    let query: yichen_contracts::RemoteRequestEnvelope<Value> = serde_json::from_str(query["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(query.effect, RemoteRequestEffect::ReadOnly); assert!(query.idempotency.is_none());
    assert_eq!(f.native.host.appearance_control.as_ref().unwrap().tasks.len(), 4);
    assert_eq!(task(&mut f, capture, OWNER, "private-operation-4").unwrap_err(), "workspace.appearance_task_capacity_exceeded");
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks[tasks[0]["task_handle"].as_str().unwrap()].prepared.is_some());
}

#[test]
fn appearance_facade_retire_is_idempotent_exact_owner_and_non_crossing() {
    let mut f = ControlFixture::new(true);
    let captured = capture(&mut f, OWNER).unwrap(); let cap = captured["session_capture_handle"].as_str().unwrap();
    let first = task(&mut f, cap, OWNER, "retire-task-1").unwrap(); let second = task(&mut f, cap, OWNER, "retire-task-2").unwrap();
    let request = prepare_request(&mut f, cap, &first, Action::Query {identity:identity(&first)}).unwrap();
    let targets = vec![json!({"kind":"session"}),json!({"kind":"task","task_handle":first["task_handle"]}),
        json!({"kind":"prepared","task_handle":first["task_handle"],"prepared_handle":request["prepared_handle"]})];
    for target in targets { assert_eq!(retire(&mut f, "wrong-owner", cap, target).unwrap_err(), "workspace.source_mismatch"); }
    assert_eq!(retire(&mut f, OWNER, "unknown-capture", json!({"kind":"task","task_handle":first["task_handle"]})).unwrap_err(), "workspace.source_mismatch");
    assert_eq!(retire(&mut f, OWNER, cap, json!({"kind":"prepared","task_handle":second["task_handle"],"prepared_handle":request["prepared_handle"]})).unwrap_err(), "workspace.source_mismatch");
    for target in [json!({"kind":"task","task_handle":"unknown-task"}),
        json!({"kind":"prepared","task_handle":first["task_handle"],"prepared_handle":"unknown-prepared"})] {
        assert_eq!(retire(&mut f, OWNER, cap, target).unwrap()["retired"], true);
    }
    assert_eq!(f.native.host.appearance_control.as_ref().unwrap().tasks.len(), 2);
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks[first["task_handle"].as_str().unwrap()].prepared.is_some());
    retire(&mut f, OWNER, cap, json!({"kind":"task","task_handle":second["task_handle"]})).unwrap();
    assert_eq!(f.native.host.appearance_control.as_ref().unwrap().tasks.len(), 1);
    retire(&mut f, OWNER, cap, json!({"kind":"session"})).unwrap();
    assert!(f.native.host.appearance_control.is_none());
    f.native.lock();
    assert_eq!(retire(&mut f, "unknown-owner", cap, json!({"kind":"session"})).unwrap()["retired"], true);
}

#[test]
fn appearance_facade_peer_credential_and_native_session_resets_revoke_all_materials() {
    for reset in ["peer", "credential", "native_session"] {
        let mut f = ControlFixture::new(true);
        let captured = capture(&mut f, OWNER).unwrap(); let cap = captured["session_capture_handle"].as_str().unwrap();
        let task_value = task(&mut f, cap, OWNER, "reset-task").unwrap();
        prepare_request(&mut f, cap, &task_value, Action::Query {identity:identity(&task_value)}).unwrap();
        match reset {
            "peer" => {
                let current: CurrentBinding = serde_json::from_value(current(&f)).unwrap();
                let invitation = serde_json::from_value(f.invitation.clone()).unwrap();
                let replaced = f.native.host.dispatch(Request::WorkspaceVerifyPeer {current,peer:workspace_input(invitation)},None).unwrap();
                assert_ne!(replaced["peer_handle"], f.handle);
            }
            "credential" => {
                let version = workspace_proof::Version {major:0,minor:1};
                let hello = workspace_proof::Hello {protocol_support:workspace_proof::Support {minimum:version,current:version},
                    trace:workspace_proof::Trace {trace_id:"1".repeat(32),span_id:"2".repeat(16),parent_span_id:None},
                    handshake_id:"a-new-native-credential-binding".into(),target_workspace_id:f.session.workspace_id.clone(),
                    person_id:f.session.person_id.clone(),device_id:f.session.device_id.clone(),intent:"trusted_device_authentication".into(),
                    requested_capabilities:workspace_proof::CAPABILITIES_V3.iter().map(|value|value.to_string()).collect(),client_nonce:"3".repeat(64),client_time_unix_ms:now_ms().unwrap()};
                let current: CurrentBinding = serde_json::from_value(current(&f)).unwrap();
                f.native.host.dispatch(Request::WorkspacePublicCredential {current,peer_handle:Some(f.handle.clone()),hello:Some(hello),client_version:Some(workspace_proof::CLIENT_VERSION_V3.into())},None).unwrap();
            }
            _ => { f.native.lock(); f.native.unlock().unwrap(); }
        }
        assert!(f.native.host.appearance_control.is_none(), "{reset}");
        let input = authorized_input(&f, cap, OWNER);
        assert_eq!(invoke(&mut f, "appearance_control_authorize_private", input).unwrap_err(), "workspace.appearance_session_stale");
        let mut input = authorized_input(&f, cap, OWNER); input["task_handle"] = task_value["task_handle"].clone();
        input["action"] = serde_json::to_value(Action::Query {identity:identity(&task_value)}).unwrap();
        assert_eq!(invoke(&mut f, "appearance_control_prepare_private", input).unwrap_err(), "workspace.appearance_session_stale");
        assert_eq!(retire(&mut f, OWNER, cap, json!({"kind":"session"})).unwrap()["retired"], true);
    }
}

#[test]
fn appearance_facade_metadata_validates_raw_remote_without_cache_or_png_authority() {
    let mut f = ControlFixture::new(true);
    let captured = capture(&mut f, OWNER).unwrap(); let cap = captured["session_capture_handle"].as_str().unwrap();
    let vector: Value = serde_json::from_str(include_str!("../../../tests/fixtures/pdi-origin-appearance-v3/personal-appearance-metadata-v1.json")).unwrap();
    let old_owner = vector["source_ref"]["person_id"].as_str().unwrap();
    let owner = f.session.person_id.clone();
    // Test-only owner substitution. The original rendering hash deliberately excludes ownerId.
    let raw = vector["content_encoded"].as_str().unwrap().replace(&format!("\"ownerId\":\"{old_owner}\""), &format!("\"ownerId\":\"{owner}\""));
    assert!(raw.contains("[1.0,-0.0]"));
    let mut source = vector["source_ref"].clone(); source["person_id"] = json!(owner);
    fn input(f: &ControlFixture, cap: &str, source: &Value, version: &Value, raw: &str) -> Value {
        let mut value = authorized_input(f, cap, OWNER); value["expected_source_ref"] = source.clone();
        value["expected_content_version"] = version.clone(); value["manifest_json"] = json!(raw); value
    }
    let request = input(&f, cap, &source, &vector["content_version"], &raw);
    let verified = invoke(&mut f, "appearance_metadata_validate_private", request).unwrap();
    assert_eq!(verified, json!({"native_generation":f.native.host.generation,"source_ref":source,"content_version":vector["content_version"],"validated":true}));
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks.is_empty());
    let mut large = raw.clone(); large.extend(std::iter::repeat_n(' ', crate::appearance_metadata::MANIFEST_MAX_BYTES-raw.len()));
    let request = input(&f, cap, &source, &vector["content_version"], &large);
    assert!(serde_json::to_vec(&request).unwrap().len() < 6_291_456);
    assert_eq!(invoke(&mut f, "appearance_metadata_validate_private", request).unwrap()["validated"], true);
    large.push(' ');
    let request = input(&f, cap, &source, &vector["content_version"], &large);
    assert_eq!(invoke(&mut f, "appearance_metadata_validate_private", request).unwrap_err(), "remote.response_binding_invalid");
    let changed = raw.replace("[1.0,-0.0]", "[1,-0.0]");
    let request = input(&f, cap, &source, &vector["content_version"], &changed);
    assert_eq!(invoke(&mut f, "appearance_metadata_validate_private", request).unwrap_err(), "remote.response_binding_invalid");
    let mut wrong = source.clone(); wrong["person_id"] = json!("e".repeat(64));
    let request = input(&f, cap, &wrong, &vector["content_version"], &raw);
    assert_eq!(invoke(&mut f, "appearance_metadata_validate_private", request).unwrap_err(), "workspace.source_mismatch");
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks.is_empty());
}

#[test]
fn appearance_facade_strict_request_fields_and_nested_typed_unions() {
    let mut f = ControlFixture::new(true);
    let base = capture_input(&f, OWNER);
    for key in ["root", "device_id", "workspace_id", "expected_context", "now_unix_ms"] {
        let mut input = base.clone(); input[key] = json!("not-authority");
        assert_eq!(invoke(&mut f, "appearance_control_capture_private", input).unwrap_err(), "identity.request_invalid");
    }
    for pointer in ["/current/extra", "/session/extra"] {
        let mut input = base.clone(); let (parent,key) = pointer.rsplit_once('/').unwrap();
        input.pointer_mut(parent).unwrap()[key] = json!(true);
        assert_eq!(invoke(&mut f, "appearance_control_capture_private", input).unwrap_err(), "identity.request_invalid");
    }
    for value in [json!(true),json!(17.0),json!("17")] {
        let mut input = base.clone(); input["session"]["policy_generation"] = value;
        assert_eq!(invoke(&mut f, "appearance_control_capture_private", input).unwrap_err(), "identity.request_invalid");
    }
    let captured = capture(&mut f, OWNER).unwrap(); let cap = captured["session_capture_handle"].as_str().unwrap();
    let mut input = authorized_input(&f, cap, OWNER); input["session"] = serde_json::to_value(&f.session).unwrap();
    assert_eq!(invoke(&mut f, "appearance_control_authorize_private", input).unwrap_err(), "identity.request_invalid");
    let input = json!({"owner_session_handle":OWNER,"session_capture_handle":cap,"target":{"kind":"session"},"current":current(&f)});
    assert_eq!(invoke(&mut f, "appearance_control_retire_private", input).unwrap_err(), "identity.request_invalid");
    for target in [json!({"kind":"session","extra":true}),json!({"kind":"session","task_handle":"not-a-session-field"}),
        json!({"kind":"task","task_handle":"unknown-task","extra":true}),json!({"kind":"task"}),
        json!({"kind":"task","task_handle":"unknown-task","prepared_handle":"not-a-task-field"}),
        json!({"kind":"prepared","task_handle":"unknown-task","prepared_handle":"unknown-prepared","extra":true}),
        json!({"kind":"prepared","task_handle":"unknown-task"}),json!({"kind":"unknown"}),json!({})] {
        let input = json!({"owner_session_handle":OWNER,"session_capture_handle":cap,"target":target});
        assert_eq!(invoke(&mut f, "appearance_control_retire_private", input).unwrap_err(), "identity.request_invalid");
        assert_eq!(f.native.host.appearance_control.as_ref().unwrap().session_capture_handle, cap);
    }
    let binding = f.binding(); let enqueue = f.enqueue(&binding);
    let mut input = authorized_input(&f, cap, OWNER); input["binding"] = serde_json::to_value(binding).unwrap(); input["enqueue"] = serde_json::to_value(enqueue).unwrap();
    input["binding"]["asset"]["owner_member_id"] = json!("no-fake-member");
    assert_eq!(invoke(&mut f, "appearance_control_task_capture_private", input).unwrap_err(), "identity.request_invalid");
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks.is_empty());
    assert_eq!(retire(&mut f, OWNER, cap, json!({"kind":"session"})).unwrap(),
        json!({"native_generation":f.native.host.generation,"retired":true}));
    assert!(f.native.host.appearance_control.is_none());
}
