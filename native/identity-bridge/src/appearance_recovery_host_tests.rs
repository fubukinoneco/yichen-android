//! Original Host boundaries with labelled remote data, no TLS or upload.
use super::*;

fn transport(f: &mut ControlFixture, capture: &str) {
    let mut input = authorized_input(f, capture, OWNER);
    input["transport_epoch"] = json!(7);
    input["remote_address"] = json!({"ip_octets":[192,0,2,40],"port":28450,"ipv6_scope_id":0});
    invoke(f, "appearance_transport_capture_private", input).unwrap();
}

fn recovery(f: &mut ControlFixture, capture: &str) -> Value {
    let input = authorized_input(f, capture, OWNER);
    invoke(f, "appearance_recovery_prepare_private", input).unwrap()
}

fn observe(f: &mut ControlFixture, capture: &str, prepared: &Value, response: Value) -> Value {
    let mut input = authorized_input(f, capture, OWNER);
    input["prepared_handle"] = prepared["prepared_handle"].clone();
    input["response_data"] = response;
    invoke(f, "appearance_recovery_decode_private", input).unwrap()
}

#[test]
fn appearance_recovery_host_preserves_normal_probe_and_readonly_query_pause() {
    let mut f = ControlFixture::new_inner(true, true);
    let capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    transport(&mut f, &capture);
    let publication = capture_publication(&mut f, &capture, &manifest(1));
    let pending = prepare_metadata(&mut f, &capture, &publication, json!({"kind":"probe"})).unwrap();
    assert_eq!(recovery(&mut f, &capture)["available"], false);
    assert_eq!(f.native.host.appearance_control.as_ref().unwrap().publication.as_ref().unwrap().1
        .pending_request().unwrap().request_id, pending["request_id"].as_str().unwrap());
    decode_metadata(&mut f, &capture, &publication, &pending, json!({"source_ref":publication["source_ref"],
        "content_version":null,"selection_revision":null,"matches":false})).unwrap();
    let ids = asset_ids(&manifest(1));
    let part = prepare_metadata(&mut f, &capture, &publication, json!({"kind":"part","index":0})).unwrap();
    decode_metadata(&mut f, &capture, &publication, &part, part_response(&publication, &ids)).unwrap();
    let task = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
    let query = prepare_request(&mut f, &capture, &task, Action::Query {identity:facade_tests::identity(&task)}).unwrap();
    assert_eq!(recovery(&mut f, &capture)["available"], false);
    assert_eq!(f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()]
        .prepared.as_ref().unwrap().handle, query["prepared_handle"].as_str().unwrap());
}

#[test]
fn appearance_recovery_host_lost_enqueue_never_invents_a_remote_task() {
    let mut f = ControlFixture::new_inner(true, true);
    let capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    transport(&mut f, &capture);
    let (publication, ids) = ready_publication(&mut f, &capture, &manifest(1));
    let task = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
    let enqueued = next(&mut f, &capture, &publication, &task).unwrap();
    assert!(matches!(prepared_action(&enqueued), Action::Enqueue {..}));
    let result = recovery(&mut f, &capture);
    assert_eq!(result["available"], true);
    assert_eq!(result["query_available"], false);
    assert_eq!(result["unknown_retained"], true);
    assert!(result.get("request_json").is_none());
    let input = publication_input(&f, &capture, &publication);
    assert_eq!(invoke(&mut f, "appearance_publication_capture_private", {
        let mut input = input; input.as_object_mut().unwrap().remove("publication_handle"); input["manifest_json"] = json!(manifest(1)); input
    }).unwrap_err(), "workspace.appearance_publication_busy");
}

#[test]
fn appearance_recovery_host_same_session_observes_completed_without_unlocking_publication() {
    let mut f = ControlFixture::new_inner(true, true);
    let capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    transport(&mut f, &capture);
    let raw = manifest(1);
    let (publication, ids) = ready_publication(&mut f, &capture, &raw);
    let task = asset(&mut f, &capture, &publication, &ids[0]).unwrap();
    let query = prepare_request(&mut f, &capture, &task, Action::Query {identity:facade_tests::identity(&task)}).unwrap();
    let active = active_response(&f, &task, 8);
    decode(&mut f, &capture, &task, &query, active).unwrap();
    let completed = completed(&f, &task);
    // Strict decode retains its prepared slot until this exact owner retires it.
    assert_eq!(prepare_request(&mut f, &capture, &task,
        Action::FinishUpload {identity:facade_tests::identity(&task),expected_revision:8}).unwrap_err(),
        "workspace.appearance_prepared_busy");
    let original = &f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()];
    assert!(original.prepared.as_ref().unwrap().decoded);
    assert!(original.captured.has_observed_remote_task());
    retire(&mut f, OWNER, &capture, json!({"kind":"prepared","task_handle":task["task_handle"],
        "prepared_handle":query["prepared_handle"]})).unwrap();
    let original = &f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()];
    assert!(original.prepared.is_none() && original.captured.has_observed_remote_task());
    prepare_request(&mut f, &capture, &task, Action::FinishUpload {identity:facade_tests::identity(&task),expected_revision:8}).unwrap();
    let original = &f.native.host.appearance_control.as_ref().unwrap().tasks[task["task_handle"].as_str().unwrap()];
    let pending = original.prepared.as_ref().unwrap();
    assert!(!pending.decoded && pending.control.request().effect == yichen_contracts::RemoteRequestEffect::Mutation);
    let prepared = recovery(&mut f, &capture);
    let request: yichen_contracts::RemoteRequestEnvelope<Value> = serde_json::from_str(prepared["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(request.effect, yichen_contracts::RemoteRequestEffect::ReadOnly);
    assert_eq!(request.payload, serde_json::to_value(Action::Query {identity:facade_tests::identity(&task)}).unwrap());
    let observed = observe(&mut f, &capture, &prepared, completed);
    assert_eq!(observed["completed"], true);
    assert_eq!(observed["publication_published"], false);
    assert_eq!(observed["unknown_retained"], true);
    assert!(f.native.host.appearance_control.as_ref().unwrap().tasks.is_empty());
    let mut input = authorized_input(&f, &capture, OWNER);
    input["manifest_json"] = json!(replacement_manifest(&raw));
    assert_eq!(invoke(&mut f, "appearance_publication_capture_private", input).unwrap_err(), "workspace.appearance_publication_busy");
}

#[test]
fn appearance_recovery_host_new_session_keeps_original_task_and_reset_drops_query_material() {
    let mut f = ControlFixture::new_inner(true, true);
    let old_capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    let (publication, ids) = ready_publication(&mut f, &old_capture, &manifest(1));
    let task = asset(&mut f, &old_capture, &publication, &ids[0]).unwrap();
    let query = prepare_request(&mut f, &old_capture, &task, Action::Query {identity:facade_tests::identity(&task)}).unwrap();
    let active = active_response(&f, &task, 8);
    decode(&mut f, &old_capture, &task, &query, active).unwrap();
    let response = completed(&f, &task);
    retire(&mut f, OWNER, &old_capture, json!({"kind":"session"})).unwrap();
    f.session.session_id = "labelled-new-private-session".into();
    let capture = facade_tests::capture(&mut f, OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
    transport(&mut f, &capture);
    let prepared = recovery(&mut f, &capture);
    let request: Value = serde_json::from_str(prepared["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(request["scope"]["session_id"], f.session.session_id);
    assert_eq!(request["payload"]["identity"], task["descriptor"]["identity"]);
    assert_eq!(observe(&mut f, &capture, &prepared, response)["completed"], true);
    f.native.host.reset_workspace_materials();
    assert!(f.native.host.appearance_recovery.is_none());
    assert!(f.native.host.appearance_control.is_none());
}
