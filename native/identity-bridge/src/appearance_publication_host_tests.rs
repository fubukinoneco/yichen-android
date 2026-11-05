//! Actual Host/current/root/proved-peer adapters with labelled synthetic remote
//! metadata and receipts. No TLS exchange, H2, PNG decode or upload is executed.
use super::*;
use super::facade_tests::{OWNER, authorized_input, capture, decode, invoke, prepare_request, retire};
use yichen_contracts::{TransferActor, TransferCommitReceipt, TransferCommitStatus,
    TransferManagementResponse, TransferTaskCategory, TransferTaskStatus, UnifiedTransferState};

#[path = "appearance_recovery_host_tests.rs"]
mod readonly_recovery;

fn manifest(count: usize) -> String {
    assert!((1..=5).contains(&count));
    let assets: Vec<Value> = (1..=count).map(|index| {
        let sha = format!("{index:x}").repeat(64);
        json!({"id":&sha[..32],"sha256":sha,"byte_length":100,"width":2,"height":2})
    }).collect();
    let images: Vec<Value> = assets.iter().map(|asset|
        json!({"kind":"asset","assetRef":asset["id"],"width":2,"height":2})).collect();
    let directions: serde_json::Map<String, Value> = ["down", "left", "up", "right"].into_iter()
        .zip(images.iter().skip(1)).map(|(direction, image)| (direction.to_owned(), image.clone())).collect();
    serde_json::to_string(&json!({"schema_version":1,"character":{
        "id":"offline-host-publication","name":"Offline publication","image":images[0],
        "directionImages":directions},"assets":assets,"contact_numbers":[]})).unwrap()
}

fn capture_publication(f: &mut ControlFixture, capture: &str, raw: &str) -> Value {
    let mut input = authorized_input(f, capture, OWNER);
    input["manifest_json"] = json!(raw);
    invoke(f, "appearance_publication_capture_private", input).unwrap()
}

fn publication_input(f: &ControlFixture, capture: &str, publication: &Value) -> Value {
    let mut input = authorized_input(f, capture, OWNER);
    input["publication_handle"] = publication["publication_handle"].clone();
    input
}

fn prepare_metadata(f: &mut ControlFixture, capture: &str, publication: &Value, action: Value) -> Result<Value> {
    let mut input = publication_input(f, capture, publication);
    input["action"] = action;
    invoke(f, "appearance_publication_prepare_private", input)
}

fn decode_metadata(f: &mut ControlFixture, capture: &str, publication: &Value,
    prepared: &Value, response: Value) -> Result<Value> {
    let mut input = publication_input(f, capture, publication);
    input["request_id"] = prepared["request_id"].clone();
    input["response_data"] = response;
    invoke(f, "appearance_publication_decode_private", input)
}

fn probe(f: &mut ControlFixture, capture: &str, publication: &Value) {
    let prepared = prepare_metadata(f, capture, publication, json!({"kind":"probe"})).unwrap();
    decode_metadata(f, capture, publication, &prepared, json!({"source_ref":publication["source_ref"],
        "content_version":null,"selection_revision":null,"matches":false})).unwrap();
}

fn part_response(publication: &Value, ids: &[String]) -> Value {
    json!({"source_ref":publication["source_ref"],"content_version":publication["content_version"],
        "complete":true,"missing_asset_ids":ids})
}

fn asset_ids(raw: &str) -> Vec<String> {
    let manifest: Value = serde_json::from_str(raw).unwrap();
    manifest["assets"].as_array().unwrap().iter().map(|asset| asset["id"].as_str().unwrap().to_owned()).collect()
}

fn ready_publication(f: &mut ControlFixture, capture: &str, raw: &str) -> (Value, Vec<String>) {
    let publication = capture_publication(f, capture, raw);
    assert_eq!(publication["part_count"], 1);
    let ids = asset_ids(raw);
    probe(f, capture, &publication);
    let prepared = prepare_metadata(f, capture, &publication, json!({"kind":"part","index":0})).unwrap();
    decode_metadata(f, capture, &publication, &prepared, part_response(&publication, &ids)).unwrap();
    (publication, ids)
}

fn asset(f: &mut ControlFixture, capture: &str, publication: &Value, id: &str) -> Result<Value> {
    let mut input = publication_input(f, capture, publication);
    input["asset_id"] = json!(id);
    invoke(f, "appearance_publication_asset_private", input)
}

fn next(f: &mut ControlFixture, capture: &str, publication: &Value, task: &Value) -> Result<Value> {
    let mut input = publication_input(f, capture, publication);
    input["task_handle"] = task["task_handle"].clone();
    invoke(f, "appearance_publication_next_private", input)
}

fn preview(f: &ControlFixture, id: &str) -> crate::appearance_publication_owner::AppearancePublicationAssetPlan {
    let slot = f.native.host.appearance_control.as_ref().unwrap();
    slot.publication.as_ref().unwrap().1.preview_asset(&slot.captured, id, now_ms().unwrap()).unwrap()
}

fn generic_task(f: &mut ControlFixture, capture: &str,
    material: &crate::appearance_publication_owner::AppearancePublicationAssetPlan, operation: &str) -> Value {
    let mut enqueue = material.enqueue.clone();
    enqueue.operation_id = operation.to_owned();
    let mut input = authorized_input(f, capture, OWNER);
    input["binding"] = serde_json::to_value(&material.binding).unwrap();
    input["enqueue"] = serde_json::to_value(enqueue).unwrap();
    invoke(f, "appearance_control_task_capture_private", input).unwrap()
}

fn completed(f: &ControlFixture, task: &Value) -> Value {
    let slot = &f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()];
    let descriptor = slot.captured.descriptor();
    // Correlated data only: Host strict decode, not a caller-provided authority.
    serde_json::to_value(TransferManagementResponse::Task {
        task: TransferTaskStatus { identity:descriptor.identity.clone(),category:TransferTaskCategory::Appearance,
            direction:descriptor.direction,state:UnifiedTransferState::Completed,total_bytes:descriptor.total_bytes,
            verified_bytes:descriptor.total_bytes,sent_bytes:descriptor.total_bytes,accepted_sequence:1,revision:5,
            display_name:None,owner:None,can_cancel:false,error:None }, acceptance:None,
        receipt:Some(TransferCommitReceipt { identity:descriptor.identity.clone(),status:TransferCommitStatus::Committed,
            object:descriptor.sink.clone(),storage_owner:"labelled-original-host-storage".into(),
            actor:TransferActor::TrustedDevice { owner_id:f.session.person_id.clone(),device_id:f.session.device_id.clone() },
            size_bytes:descriptor.total_bytes,sha256:descriptor.expected_sha256.clone().unwrap(),
            receipt_id:"labelled-original-host-commit".into() }),
    }).unwrap()
}

#[test]
fn appearance_publication_host_reuses_only_owned_task_and_preserves_duplicate_identity_unknown() {
    let mut f = ControlFixture::new(true);
    let capture = capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    let raw = manifest(1);
    let (publication, ids) = ready_publication(&mut f, &capture, &raw);
    let material = preview(&f, &ids[0]);
    let unrelated = generic_task(&mut f, &capture, &material, "generic-other-operation");
    let occupied = generic_task(&mut f, &capture, &material, &material.enqueue.operation_id);
    let unknown = prepare_request(&mut f, &capture, &occupied, Action::Enqueue {request:material.enqueue.clone()}).unwrap();
    assert_eq!(asset(&mut f, &capture, &publication, &ids[0]).unwrap_err(), "transfer.conflict");
    let slot = f.native.host.appearance_control.as_ref().unwrap();
    assert_eq!(slot.tasks.len(), 2);
    let original = &slot.tasks[occupied["task_handle"].as_str().unwrap()];
    assert!(original.publication_handle.is_none());
    let prepared = original.prepared.as_ref().unwrap();
    assert!(!prepared.decoded && prepared.decoded_response.is_none());
    assert_eq!(prepared.handle, unknown["prepared_handle"].as_str().unwrap());
    assert_eq!(serde_json::to_string(prepared.control.request()).unwrap(), unknown["request_json"].as_str().unwrap());
    // Explicit local owner retirement is not cancellation or a remote retry.
    retire(&mut f, OWNER, &capture, json!({"kind":"task","task_handle":occupied["task_handle"]})).unwrap();
    let owned = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
    assert_ne!(owned["task_handle"], unrelated["task_handle"]);
    assert_eq!(asset(&mut f, &capture, &publication, &ids[0]).unwrap(), owned);
    let slot = f.native.host.appearance_control.as_ref().unwrap();
    assert_eq!(slot.tasks.len(), 2);
    let owned_slot = &slot.tasks[owned["task_handle"].as_str().unwrap()];
    assert_eq!(owned_slot.publication_handle.as_deref(), publication["publication_handle"].as_str());
    assert!(owned_slot.captured.same_task(&material.captured));
    assert_eq!(next(&mut f, &capture, &publication, &unrelated).unwrap_err(), "workspace.source_mismatch");
    let prepared = next(&mut f, &capture, &publication, &owned).unwrap();
    let request: yichen_contracts::RemoteRequestEnvelope<Value> = serde_json::from_str(prepared["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(request.payload, serde_json::to_value(Action::Enqueue {request:material.enqueue}).unwrap());
}

#[test]
fn appearance_publication_host_generic_completed_decode_does_not_advance_publication() {
    let mut f = ControlFixture::new(true);
    let capture = capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    let (publication, ids) = ready_publication(&mut f, &capture, &manifest(1));
    let material = preview(&f, &ids[0]);
    let generic = generic_task(&mut f, &capture, &material, "generic-completed-operation");
    let prepared = prepare_request(&mut f, &capture, &generic, Action::Query {identity:facade_tests::identity(&generic)}).unwrap();
    let response = completed(&f, &generic);
    assert_eq!(decode(&mut f, &capture, &generic, &prepared, response.clone()).unwrap()["response"], response);
    let slot = f.native.host.appearance_control.as_ref().unwrap();
    let generic_slot = &slot.tasks[generic["task_handle"].as_str().unwrap()];
    assert!(generic_slot.publication_handle.is_none());
    assert!(generic_slot.prepared.as_ref().unwrap().decoded);
    assert!(generic_slot.prepared.as_ref().unwrap().decoded_response.is_some());
    let owner = &slot.publication.as_ref().unwrap().1;
    assert_eq!(owner.remaining_asset_ids(), Some(ids));
    assert!(!owner.is_published());
    assert_eq!(prepare_metadata(&mut f, &capture, &publication, json!({"kind":"commit"})).unwrap_err(), "transfer.effect_uncertain");
}

#[test]
fn appearance_publication_host_metadata_to_enqueue_is_bounded_and_keeps_unknown_control() {
    let mut f = ControlFixture::new(true);
    let capture = capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    let raw = manifest(5);
    let publication = capture_publication(&mut f, &capture, &raw);
    assert_eq!(publication["part_count"], 1);
    let ids = asset_ids(&raw);
    probe(&mut f, &capture, &publication);
    let part = prepare_metadata(&mut f, &capture, &publication, json!({"kind":"part","index":0})).unwrap();
    let mut malformed = part_response(&publication, &ids);
    malformed["caller_extra"] = json!(true);
    assert_eq!(decode_metadata(&mut f, &capture, &publication, &part, malformed).unwrap_err(), "transfer.effect_uncertain");
    let summary = capture_publication(&mut f, &capture, &raw);
    assert_eq!(summary["pending_request_id"], part["request_id"]);
    assert_eq!(summary["next_part"], 0);
    assert_eq!(prepare_metadata(&mut f, &capture, &summary, json!({"kind":"part","index":0})).unwrap_err(), "workspace.appearance_prepared_busy");
    // Decode the retained response correlation; no replacement request is sent.
    decode_metadata(&mut f, &capture, &summary, &part, part_response(&summary, &ids)).unwrap();
    let tasks: Vec<Value> = ids[..4].iter().map(|id| asset(&mut f, &capture, &summary, id).unwrap()).collect();
    assert_eq!(asset(&mut f, &capture, &summary, &ids[4]).unwrap_err(), "workspace.appearance_task_capacity_exceeded");
    assert_eq!(f.native.host.appearance_control.as_ref().unwrap().tasks.len(), 4);
    // An explicitly retired, never-prepared slot frees capacity; capacity failure
    // must not consume the fifth asset's publication issuance.
    retire(&mut f, OWNER, &capture, json!({"kind":"task","task_handle":tasks[3]["task_handle"]})).unwrap();
    let fifth = asset(&mut f, &capture, &summary, &ids[4]).unwrap();
    assert_ne!(fifth["task_handle"], tasks[3]["task_handle"]);
    let prepared = next(&mut f, &capture, &summary, &tasks[0]).unwrap();
    assert_eq!(prepared["step"], "control");
    let request: yichen_contracts::RemoteRequestEnvelope<Value> = serde_json::from_str(prepared["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(request.operation, "pdi.appearance.transfer");
    assert_eq!(request.effect, RemoteRequestEffect::Mutation);
    assert_eq!(request.scope, yichen_contracts::RemoteRequestScope::Session {session_id:f.session.session_id.clone()});
    let action: Action = serde_json::from_value(request.payload.clone()).unwrap();
    let original = &f.native.host.appearance_control.as_ref().unwrap().tasks[tasks[0]["task_handle"].as_str().unwrap()];
    assert_eq!(action, Action::Enqueue {request:original.captured.enqueue_request().clone()});
    assert_eq!(next(&mut f, &capture, &summary, &tasks[0]).unwrap_err(), "workspace.appearance_prepared_busy");
    let wrong_result = facade_tests::ticket(&f, &tasks[0]);
    assert_eq!(decode(&mut f, &capture, &tasks[0], &prepared, wrong_result).unwrap_err(), "remote.response_binding_invalid");
    assert_eq!(next(&mut f, &capture, &summary, &tasks[0]).unwrap_err(), "workspace.appearance_prepared_busy");
    let slot = f.native.host.appearance_control.as_ref().unwrap();
    assert_eq!(slot.tasks.len(), 4);
    let retained = slot.tasks[tasks[0]["task_handle"].as_str().unwrap()].prepared.as_ref().unwrap();
    assert!(!retained.decoded && retained.decoded_response.is_none());
    assert_eq!(retained.handle, prepared["prepared_handle"].as_str().unwrap());
    assert_eq!(serde_json::to_string(retained.control.request()).unwrap(), prepared["request_json"].as_str().unwrap());
    assert_eq!(slot.publication.as_ref().unwrap().1.remaining_asset_ids(), Some(ids));
}

fn active_response(f: &ControlFixture, task: &Value, revision: u64) -> Value {
    let mut response = completed(f, task);
    response["task"]["state"] = json!("transferring");
    response["task"]["revision"] = json!(revision);
    response["task"]["verified_bytes"] = json!(0);
    response["task"]["sent_bytes"] = json!(0);
    response["receipt"] = Value::Null;
    response
}

fn ranges_response(task: &Value, revision: u64) -> Value {
    json!({"result":"verified_ranges","page":{"identity":task["descriptor"]["identity"],
        "revision":revision,"chunks":[],"next_after_offset":null}})
}

fn exchange_and_retire(f: &mut ControlFixture, capture: &str, task: &Value, action: Action, response: Value) {
    let prepared = prepare_request(f, capture, task, action).unwrap();
    decode(f, capture, task, &prepared, response).unwrap();
    retire(f, OWNER, capture, json!({"kind":"prepared","task_handle":task["task_handle"],
        "prepared_handle":prepared["prepared_handle"]})).unwrap();
}

fn prepared_action(prepared: &Value) -> Action {
    let request: yichen_contracts::RemoteRequestEnvelope<Value> =
        serde_json::from_str(prepared["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(request.operation, "pdi.appearance.transfer");
    serde_json::from_value(request.payload).unwrap()
}

#[test]
fn appearance_publication_host_expired_fresh_ticket_queries_renews_and_unknown_never_uploads() {
    let mut f = ControlFixture::new_inner(true, true);
    let capture = capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    // These bytes prove only the native snapshot/hash boundary, not valid PNGs.
    let bytes = vec![7u8; 100];
    let hash = crate::appearance_upload::asset_sha256(&bytes);
    let mut local: Value = serde_json::from_str(&manifest(1)).unwrap();
    local["assets"][0]["id"] = json!(&hash[..32]);
    local["assets"][0]["sha256"] = json!(hash);
    local["character"]["image"]["assetRef"] = local["assets"][0]["id"].clone();
    let (publication, ids) = ready_publication(&mut f, &capture, &serde_json::to_string(&local).unwrap());
    let task = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
    let identity = facade_tests::identity(&task);
    let mut endpoint = authorized_input(&f, &capture, OWNER);
    endpoint["transport_epoch"] = json!(7);
    endpoint["remote_address"] = json!({"ip_octets":[192,0,2,40],"port":28450,"ipv6_scope_id":0});
    invoke(&mut f, "appearance_transport_capture_private", endpoint).unwrap();
    let mut ticket = facade_tests::ticket(&f, &task);
    let expires = now_ms().unwrap()+1_000;
    ticket["ticket"]["expires_at_unix_ms"] = json!(expires);
    exchange_and_retire(&mut f, &capture, &task, Action::RenewTicket {identity:identity.clone()}, ticket);
    let response = active_response(&f, &task, 9);
    exchange_and_retire(&mut f, &capture, &task, Action::Query {identity:identity.clone()}, response);
    let ranges = prepare_request(&mut f, &capture, &task, Action::VerifiedRanges {
        identity:identity.clone(),expected_revision:9,after_offset:None,limit:256}).unwrap();
    decode(&mut f, &capture, &task, &ranges, ranges_response(&task, 9)).unwrap();
    // The actual Host owns its clock. A single bounded wait expires a ticket
    // that the real strict decoder accepted while live; no fake expiry setter.
    let wait = expires.saturating_sub(now_ms().unwrap());
    assert!(wait <= 1_000);
    std::thread::sleep(std::time::Duration::from_millis(wait+1));
    let observed = next(&mut f, &capture, &publication, &task).unwrap();
    assert_eq!(prepared_action(&observed), Action::Query {identity:identity.clone()});
    let response = active_response(&f, &task, 10);
    decode(&mut f, &capture, &task, &observed, response).unwrap();
    let renewal = next(&mut f, &capture, &publication, &task).unwrap();
    assert_eq!(prepared_action(&renewal), Action::RenewTicket {identity:identity.clone()});
    let response = facade_tests::ticket(&f, &task);
    decode(&mut f, &capture, &task, &renewal, response).unwrap();
    let query = next(&mut f, &capture, &publication, &task).unwrap();
    assert_eq!(prepared_action(&query), Action::Query {identity:identity.clone()});
    let response = active_response(&f, &task, 11);
    decode(&mut f, &capture, &task, &query, response).unwrap();
    let ranges = next(&mut f, &capture, &publication, &task).unwrap();
    assert_eq!(prepared_action(&ranges), Action::VerifiedRanges {
        identity:identity.clone(),expected_revision:11,after_offset:None,limit:256});
    decode(&mut f, &capture, &task, &ranges, ranges_response(&task, 11)).unwrap();
    assert_eq!(next(&mut f, &capture, &publication, &task).unwrap()["step"], "upload");
    let mut input = authorized_input(&f, &capture, OWNER);
    input["task_handle"] = task["task_handle"].clone();
    input["transport_epoch"] = json!(7);
    let request: crate::appearance_upload::UploadRequest = serde_json::from_value(input).unwrap();
    let lease = f.native.host.begin_appearance_upload(&request, bytes.len(), &hash).unwrap();
    assert!(!lease.network_started());
    // Synthetic state settlement only. execute/connect is deliberately never
    // called; the marker exercises the same Unknown boundary as the ABI tests.
    lease.record_upload_attempt();
    assert_eq!(f.native.host.complete_appearance_upload(&request, &lease,
        Err("test.synthetic_unknown_no_network".into())).unwrap_err(), "transfer.effect_uncertain");
    let observed = next(&mut f, &capture, &publication, &task).unwrap();
    assert_eq!(prepared_action(&observed), Action::Query {identity});
    let slot = &f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()];
    assert_eq!(slot.upload.flow_phase().unwrap(), crate::appearance_upload_flow::UploadPhase::Unknown);
    assert!(!slot.prepared.as_ref().unwrap().decoded);
    assert_eq!(next(&mut f, &capture, &publication, &task).unwrap_err(), "workspace.appearance_prepared_busy");
}

fn replacement_manifest(raw: &str) -> String {
    let mut value: Value = serde_json::from_str(raw).unwrap();
    value["character"]["name"] = json!("New selected appearance");
    serde_json::to_string(&value).unwrap()
}

fn selection_materials(f: &ControlFixture) -> Value {
    let slot = f.native.host.appearance_control.as_ref().unwrap();
    let (handle, owner) = slot.publication.as_ref().unwrap();
    let tasks: Vec<Value> = slot.tasks.iter().map(|(handle, task)| json!({
        "handle":handle,"publication":task.publication_handle,"descriptor":task.captured.descriptor(),
        "phase":format!("{:?}",task.upload.flow_phase()),"observation_only":task.completion_observation_only,
        "prepared":task.prepared.as_ref().map(|prepared| json!({"handle":prepared.handle,
            "request":prepared.control.request(),"decoded":prepared.decoded,"response":prepared.decoded_response})),
    })).collect();
    json!({"capture":slot.session_capture_handle,"owner":slot.owner_session_handle,"publication":handle,
        "version":owner.content_version(),"probed":owner.has_probe(),"pending":owner.pending_request(),
        "next_part":owner.next_part(),"remaining":owner.remaining_asset_ids(),"tasks":tasks})
}

fn selection_capture(f: &mut ControlFixture, capture: &str, raw: &str) -> Result<Value> {
    let mut input = authorized_input(f, capture, OWNER);
    input["manifest_json"] = json!(raw);
    invoke(f, "appearance_publication_capture_private", input)
}

fn selection_busy(f: &mut ControlFixture, capture: &str, candidate: &str) {
    let before = selection_materials(f);
    assert_eq!(selection_capture(f, capture, candidate).unwrap_err(), "workspace.appearance_publication_busy");
    assert_eq!(selection_materials(f), before, "rejected selection must retain original materials");
}

fn ready_ranges(f: &mut ControlFixture, capture: &str, task: &Value) {
    let identity = facade_tests::identity(task);
    let response = facade_tests::ticket(f, task);
    exchange_and_retire(f, capture, task, Action::RenewTicket {identity:identity.clone()}, response);
    let response = active_response(f, task, 9);
    exchange_and_retire(f, capture, task, Action::Query {identity:identity.clone()}, response);
    let prepared = prepare_request(f, capture, task, Action::VerifiedRanges {
        identity,expected_revision:9,after_offset:None,limit:256}).unwrap();
    decode(f, capture, task, &prepared, ranges_response(task, 9)).unwrap();
}

#[test]
fn appearance_publication_host_selection_retires_only_known_owned_materials_and_preserves_unknown() {
    let mut f = ControlFixture::new(true);
    let capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    let raw = manifest(3);
    let candidate = replacement_manifest(&raw);
    let publication = capture_publication(&mut f, &capture, &raw);
    let ids = asset_ids(&raw);
    let pending = prepare_metadata(&mut f, &capture, &publication, json!({"kind":"probe"})).unwrap();
    selection_busy(&mut f, &capture, &candidate);
    decode_metadata(&mut f, &capture, &publication, &pending, json!({"source_ref":publication["source_ref"],
        "content_version":null,"selection_revision":null,"matches":false})).unwrap();
    let pending = prepare_metadata(&mut f, &capture, &publication, json!({"kind":"part","index":0})).unwrap();
    selection_busy(&mut f, &capture, &candidate);
    decode_metadata(&mut f, &capture, &publication, &pending, part_response(&publication, &ids)).unwrap();

    let material = preview(&f, &ids[0]);
    let generic = generic_task(&mut f, &capture, &material, "unrelated-selection-unknown");
    let enqueue = f.native.host.appearance_control.as_ref().unwrap().tasks[generic["task_handle"].as_str().unwrap()]
        .captured.enqueue_request().clone();
    prepare_request(&mut f, &capture, &generic, Action::Enqueue {request:enqueue}).unwrap();
    let known_enqueue = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
    let pending = next(&mut f, &capture, &publication, &known_enqueue).unwrap();
    selection_busy(&mut f, &capture, &candidate);
    let mut response = facade_tests::ticket(&f, &known_enqueue);
    response["result"] = json!("enqueued");
    response["task"] = active_response(&f, &known_enqueue, 9)["task"].clone();
    decode(&mut f, &capture, &known_enqueue, &pending, response).unwrap();
    let known_ranges = asset(&mut f, &capture, &publication, &ids[1]).unwrap();
    // No prepared material is deliberately not evidence that nothing was sent.
    selection_busy(&mut f, &capture, &candidate);
    ready_ranges(&mut f, &capture, &known_ranges);
    let observed = asset(&mut f, &capture, &publication, &ids[2]).unwrap();
    let query = prepare_request(&mut f, &capture, &observed, Action::Query {identity:facade_tests::identity(&observed)}).unwrap();
    let mut verifying = active_response(&f, &observed, 9);
    verifying["task"]["state"] = json!("verifying");
    verifying["task"]["verified_bytes"] = observed["descriptor"]["total_bytes"].clone();
    verifying["task"]["sent_bytes"] = observed["descriptor"]["total_bytes"].clone();
    decode(&mut f, &capture, &observed, &query, verifying.clone()).unwrap();
    let finish = next(&mut f, &capture, &publication, &observed).unwrap();
    assert!(matches!(prepared_action(&finish), Action::FinishUpload {..}));
    decode(&mut f, &capture, &observed, &finish, verifying).unwrap();
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks[observed["task_handle"].as_str().unwrap()].completion_observation_only);
    selection_busy(&mut f, &capture, &candidate);
    let query = next(&mut f, &capture, &publication, &observed).unwrap();
    let response = completed(&f, &observed);
    decode(&mut f, &capture, &observed, &query, response).unwrap();

    let before = selection_materials(&f);
    let mut stale = authorized_input(&f, &capture, OWNER);
    stale["manifest_json"] = json!(candidate);
    stale["current"]["generation"] = json!(f.native.host.generation+1);
    assert_eq!(invoke(&mut f, "appearance_publication_capture_private", stale).unwrap_err(), "identity.authenticated_scope_mismatch");
    assert_eq!(selection_materials(&f), before);
    let generic_before = before["tasks"].as_array().unwrap().iter()
        .find(|row| row["handle"] == generic["task_handle"]).unwrap().clone();
    let replacement = selection_capture(&mut f, &capture, &candidate).unwrap();
    assert_ne!(replacement["publication_handle"], publication["publication_handle"]);
    assert_ne!(replacement["content_version"], publication["content_version"]);
    assert_eq!(replacement["source_ref"], publication["source_ref"]);
    assert_eq!(replacement["probed"], false);
    assert_eq!(replacement["published"], false);
    assert_eq!(replacement["next_part"], 0);
    assert!(replacement["missing_asset_ids"].is_null() && replacement["pending_request_id"].is_null());
    let after = selection_materials(&f);
    assert_eq!(after["capture"], before["capture"]);
    assert_eq!(after["tasks"], json!([generic_before]));
    assert_eq!(f.native.host.appearance_control.as_ref().unwrap().tasks.len(), 1);
    let probe = prepare_metadata(&mut f, &capture, &replacement, json!({"kind":"probe"})).unwrap();
    let request: yichen_contracts::RemoteRequestEnvelope<Value> = serde_json::from_str(probe["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(request.operation, "pdi.appearance.own_probe");
    assert_eq!(request.payload["content_version"], replacement["content_version"]);

    // Real native material transitions, synthetic completion only. There is no
    // execute/connect: Running, Unknown and Failed all retain the original slot.
    for attempted in [false, true] {
        let mut f = ControlFixture::new_inner(true, true);
        let capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
        let bytes = vec![19u8; 100];
        let hash = crate::appearance_upload::asset_sha256(&bytes);
        let mut local: Value = serde_json::from_str(&manifest(1)).unwrap();
        local["assets"][0]["id"] = json!(&hash[..32]);
        local["assets"][0]["sha256"] = json!(hash);
        local["character"]["image"]["assetRef"] = local["assets"][0]["id"].clone();
        let raw = serde_json::to_string(&local).unwrap();
        let candidate = replacement_manifest(&raw);
        let (publication, ids) = ready_publication(&mut f, &capture, &raw);
        let task = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
        ready_ranges(&mut f, &capture, &task);
        let mut endpoint = authorized_input(&f, &capture, OWNER);
        endpoint["transport_epoch"] = json!(7);
        endpoint["remote_address"] = json!({"ip_octets":[192,0,2,40],"port":28450,"ipv6_scope_id":0});
        invoke(&mut f, "appearance_transport_capture_private", endpoint).unwrap();
        let mut input = authorized_input(&f, &capture, OWNER);
        input["task_handle"] = task["task_handle"].clone();
        input["transport_epoch"] = json!(7);
        let request: crate::appearance_upload::UploadRequest = serde_json::from_value(input).unwrap();
        let lease = f.native.host.begin_appearance_upload(&request, bytes.len(), &hash).unwrap();
        selection_busy(&mut f, &capture, &candidate);
        assert!(lease.check(now_ms().unwrap()).is_ok());
        if attempted { lease.record_upload_attempt(); }
        let code = f.native.host.complete_appearance_upload(&request, &lease, Err("test.synthetic_no_network".into())).unwrap_err();
        assert_eq!(code, if attempted {"transfer.effect_uncertain"} else {"test.synthetic_no_network"});
        selection_busy(&mut f, &capture, &candidate);
        assert_eq!(f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()]
            .upload.flow_phase().unwrap(), if attempted {crate::appearance_upload_flow::UploadPhase::Unknown}
                else {crate::appearance_upload_flow::UploadPhase::Failed});
    }

    // A decoded reply can still explicitly report an uncertain remote effect.
    let mut f = ControlFixture::new(true);
    let capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    let raw = manifest(1);
    let candidate = replacement_manifest(&raw);
    let (publication, ids) = ready_publication(&mut f, &capture, &raw);
    let task = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
    for state in ["committing", "effect_uncertain"] {
        let prior = f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()]
            .prepared.as_ref().map(|prepared| prepared.handle.clone());
        if let Some(prepared) = prior {
            retire(&mut f, OWNER, &capture, json!({"kind":"prepared","task_handle":task["task_handle"],"prepared_handle":prepared})).unwrap();
        }
        let prepared = prepare_request(&mut f, &capture, &task, Action::Query {identity:facade_tests::identity(&task)}).unwrap();
        let mut response = active_response(&f, &task, 10);
        response["task"]["state"] = json!(state);
        response["task"]["verified_bytes"] = task["descriptor"]["total_bytes"].clone();
        response["task"]["sent_bytes"] = task["descriptor"]["total_bytes"].clone();
        decode(&mut f, &capture, &task, &prepared, response).unwrap();
        assert!(!f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()].completion_observation_only);
        selection_busy(&mut f, &capture, &candidate);
    }
}
