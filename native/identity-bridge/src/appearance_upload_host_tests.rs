//! Offline native boundary tests. No live Host, TLS connection or H2 range is
//! executed; TLS material is a synthetic certificate in an original signed peer.
use super::*;
use crate::appearance_upload::{CapturedEndpoint, RemoteAddress, UploadMaterial, UploadRequest};
use yichen_contracts::{TransferManagementResponse as Response, TransferVerifiedRangesPage, VerifiedTransferChunk};

fn fixture() -> (ControlFixture, CapturedAppearanceSession, crate::appearance_transfer::CapturedAppearanceTask, Vec<u8>) {
    let f=ControlFixture::new_inner(true,true);
    let session=f.capture().unwrap();
    // Raw byte hashing/source-snapshot tests are not PNG decoder evidence.
    let bytes:Vec<u8>=(0..150_000).map(|index|(index%251) as u8).collect();
    let mut binding=f.binding();
    binding.asset.byte_length=bytes.len() as u64;
    binding.asset.sha256=crate::appearance_upload::asset_sha256(&bytes);
    let task=session.capture_task(binding.clone(),f.enqueue(&binding),f.now).unwrap();
    (f,session,task,bytes)
}
fn endpoint_for(f: &ControlFixture) -> CapturedEndpoint {
    CapturedEndpoint::new(7,RemoteAddress {ip_octets:vec![192,0,2,40],port:28450,ipv6_scope_id:0},
        &f.native.host.workspace_peers[&f.handle]).unwrap()
}
fn decoded(f: &ControlFixture, session: &CapturedAppearanceSession, task: &crate::appearance_transfer::CapturedAppearanceTask,
    action: &Action, value: Value) -> Response {
    task.prepare(session,action.clone(),f.now).unwrap().decode(session,value,f.now).unwrap()
}
fn ticket(f: &ControlFixture, session: &CapturedAppearanceSession, task: &crate::appearance_transfer::CapturedAppearanceTask) -> (Action, Response) {
    let action=Action::RenewTicket {identity:task.descriptor().identity.clone()};
    let context=json!({"source_id":task.descriptor().identity.source_id,
        "actor":{"kind":"trusted_device","owner_id":f.session.person_id,"device_id":f.session.device_id},
        "session_binding":f.session.session_id,"connection_epoch":f.session.policy_generation});
    let result=decoded(f,session,task,&action,json!({"result":"ticket","binding":{"descriptor":task.descriptor(),
        "context":context,"expires_at_unix_ms":f.now+90_000},
        "ticket":{"ticket_id":"private-original-upload-ticket","bearer":"c".repeat(64),"expires_at_unix_ms":f.now+60_000}}));
    (action,result)
}
fn query(f: &ControlFixture, session: &CapturedAppearanceSession, task: &crate::appearance_transfer::CapturedAppearanceTask,
    revision: u64, state: &str) -> (Action, Response) {
    let action=Action::Query {identity:task.descriptor().identity.clone()};
    let result=decoded(f,session,task,&action,json!({"result":"task","task":{"identity":task.descriptor().identity,
        "category":"appearance","direction":"upload","state":state,"total_bytes":task.descriptor().total_bytes,
        "verified_bytes":0,"sent_bytes":0,"accepted_sequence":1,"revision":revision,"display_name":null,
        "owner":null,"can_cancel":false,"error":null},"acceptance":null,"receipt":null}));
    (action,result)
}
fn page(f: &ControlFixture, session: &CapturedAppearanceSession, task: &crate::appearance_transfer::CapturedAppearanceTask,
    revision: u64, chunks: Vec<VerifiedTransferChunk>) -> (Action, Response) {
    let action=Action::VerifiedRanges {identity:task.descriptor().identity.clone(),expected_revision:revision,after_offset:None,limit:256};
    let value=serde_json::to_value(Response::VerifiedRanges {page:TransferVerifiedRangesPage {
        identity:task.descriptor().identity.clone(),revision,chunks,next_after_offset:None}}).unwrap();
    let result=decoded(f,session,task,&action,value); (action,result)
}
fn ready(f: &ControlFixture, session: &CapturedAppearanceSession, task: &crate::appearance_transfer::CapturedAppearanceTask) -> UploadMaterial {
    let mut material=UploadMaterial::new();
    for (action,response) in [ticket(f,session,task),query(f,session,task,9,"transferring"),page(f,session,task,9,Vec::new())] {
        material.observe(task,&action,&response);
    }
    material
}

#[test]
fn appearance_upload_endpoint_is_numeric_strict_and_uses_original_native_pin() {
    let (f,_,_,_)=fixture();let pinned=endpoint_for(&f);
    let peer=&f.native.host.workspace_peers[&f.handle];
    assert_eq!(pinned.data.pinned.server_name(),format!("{}.yichen.local",peer.license.device_id().as_str()));
    assert_eq!(pinned.data.pinned.fingerprint().as_str(),peer.fingerprint);
    assert_eq!(pinned.data.endpoint,"192.0.2.40:28450".parse().unwrap());
    for raw in [json!({"ip_octets":[192,0,2,40],"port":0,"ipv6_scope_id":0}),
        json!({"ip_octets":[127,0,0,1],"port":1,"ipv6_scope_id":0}),
        json!({"ip_octets":[0,0,0,0],"port":1,"ipv6_scope_id":0}),
        json!({"ip_octets":[224,0,0,1],"port":1,"ipv6_scope_id":0}),
        json!({"ip_octets":[0,0,0,0,0,0,0,0,0,0,255,255,127,0,0,1],"port":1,"ipv6_scope_id":0}),
        json!({"ip_octets":[192,0,2,40],"port":1,"ipv6_scope_id":2}),
        json!({"ip_octets":[192,0,2],"port":1,"ipv6_scope_id":0})] {
        assert!(serde_json::from_value::<RemoteAddress>(raw).unwrap().socket_addr().is_err());
    }
    for raw in [json!({"ip_octets":[192,0,2,40],"port":1,"ipv6_scope_id":0,"url":"https://caller"}),
        json!({"ip_octets":[192,0,2,40],"port":1.0,"ipv6_scope_id":0}),
        json!({"ip_octets":[192,0,2,256],"port":1,"ipv6_scope_id":0})] {
        assert!(serde_json::from_value::<RemoteAddress>(raw).is_err());
    }
    let ipv6=RemoteAddress {ip_octets:vec![0xfe,0x80,0,0,0,0,0,0,0,0,0,0,0,0,0,1],port:7,ipv6_scope_id:4};
    match ipv6.socket_addr().unwrap() {std::net::SocketAddr::V6(address)=>assert_eq!(address.scope_id(),4),_=>panic!("v6")}
    let native=f.native.host.authenticated().unwrap();
    let base=json!({"current":{"generation":f.native.host.generation,"auth_session_id":native.session_id,
        "formal_person_id":native.root_identity.identity().person_id().as_str(),"workspace_database_key":native.profile.workspace_database_key()},
        "owner_session_handle":"original-owner","session_capture_handle":"native-capture","task_handle":"native-task","transport_epoch":7});
    assert!(serde_json::from_value::<UploadRequest>(base.clone()).is_ok());
    for key in ["ticket","claims","remote_address","offset","bytes","current_override"] {
        let mut bad=base.clone();bad[key]=json!(true);assert!(serde_json::from_value::<UploadRequest>(bad).is_err(),"{key}");
    }
}

#[test]
fn appearance_upload_material_requires_ticket_then_exact_query_revision_and_complete_ranges() {
    let (f,session,task,_)=fixture();let endpoint=endpoint_for(&f);let mut material=UploadMaterial::new();
    let (action,response)=page(&f,&session,&task,9,Vec::new());material.observe(&task,&action,&response);
    assert!(material.begin(&task,endpoint.data.clone(),f.now).is_err());
    let (action,response)=ticket(&f,&session,&task);material.observe(&task,&action,&response);
    assert!(material.begin(&task,endpoint.data.clone(),f.now).is_err());
    let (action,response)=query(&f,&session,&task,9,"transferring");material.observe(&task,&action,&response);
    let (action,response)=page(&f,&session,&task,10,Vec::new());material.observe(&task,&action,&response);
    assert!(material.begin(&task,endpoint.data.clone(),f.now).is_err());
    // A new explicit Query resets only unused read preparation, not a run.
    let (action,response)=query(&f,&session,&task,11,"transferring");material.observe(&task,&action,&response);
    let (action,response)=page(&f,&session,&task,11,Vec::new());material.observe(&task,&action,&response);
    let lease=material.begin(&task,endpoint.data.clone(),f.now).unwrap();
    assert!(material.matches(&lease));assert!(lease.check(f.now).is_ok());
    assert!(material.begin(&task,endpoint.data.clone(),f.now).is_err());
    let (action,response)=query(&f,&session,&task,12,"transferring");material.observe(&task,&action,&response);
    assert!(material.matches(&lease));
    material.finish(&lease,false);
    assert!(lease.check(f.now).is_err());assert!(material.begin(&task,endpoint.data.clone(),f.now).is_err());
}

#[test]
fn appearance_upload_sparse_ranges_keep_original_cursor_digest_and_source_checks() {
    let (f,session,task,bytes)=fixture();let endpoint=endpoint_for(&f);let mut material=UploadMaterial::new();
    for (action,response) in [ticket(&f,&session,&task),query(&f,&session,&task,9,"transferring")] {
        material.observe(&task,&action,&response);
    }
    let chunk=VerifiedTransferChunk {offset:65_536,length:65_536,sha256:crate::appearance_upload::asset_sha256(&bytes[65_536..131_072])};
    let (action,response)=page(&f,&session,&task,9,vec![chunk]);material.observe(&task,&action,&response);
    let mut lease=material.begin(&task,endpoint.data.clone(),f.now).unwrap();
    let mut corrupt=bytes.clone();corrupt[0]^=1;
    let result=crate::appearance_upload::execute(&mut lease,&corrupt,&||Ok(()),&|_|panic!("bad bytes must not reach checkpoint"));
    assert_eq!(result.unwrap_err(),"transfer.integrity");
    assert!(!lease.network_started());
    // Source veto fires before connect, so this exercises no network or live Host.
    let checks=std::cell::Cell::new(0);
    let source=|| {checks.set(checks.get()+1);Err("workspace.appearance_selection_changed".into())};
    let result=crate::appearance_upload::execute(&mut lease,&bytes,&source,&|_|Ok(()));
    assert_eq!(result.unwrap_err(),"workspace.appearance_selection_changed");
    assert_eq!(checks.get(),1);assert!(!lease.network_started());
    material.finish(&lease,false);assert!(material.begin(&task,endpoint.data.clone(),f.now).is_err());
    let mut bad=ready(&f,&session,&task);
    let (action,response)=page(&f,&session,&task,9,Vec::new());bad.observe(&task,&action,&response);
    assert!(bad.begin(&task,endpoint.data.clone(),f.now).is_err(),"duplicate page cannot replace evidence");
}

#[test]
fn appearance_upload_endpoint_and_task_retirement_revoke_captured_material_without_cancel_jobs() {
    let (f,session,task,_)=fixture();
    let endpoint=endpoint_for(&f);let mut material=ready(&f,&session,&task);
    let lease=material.begin(&task,endpoint.data.clone(),f.now).unwrap();
    assert!(lease.check(f.now+60_000).is_err(),"original ticket expires at equality");
    drop(endpoint);assert!(lease.check(f.now).is_err());
    let endpoint=endpoint_for(&f);let mut material=ready(&f,&session,&task);
    let lease=material.begin(&task,endpoint.data.clone(),f.now).unwrap();
    drop(material);assert!(lease.check(f.now).is_err());
    // No authority here exposes a Remote Cancel or creates/retries a task.
}

#[test]
fn appearance_upload_staged_and_unknown_never_replay_or_clear_from_later_control_reads() {
    let (f,session,task,_)=fixture();let endpoint=endpoint_for(&f);
    for success in [true,false] {
        let mut material=ready(&f,&session,&task);
        let lease=material.begin(&task,endpoint.data.clone(),f.now).unwrap();
        // Synthetic state-boundary only: no H2 request is submitted by this test.
        lease.record_upload_attempt();material.finish(&lease,success);
        for (action,response) in [query(&f,&session,&task,10,"transferring"),ticket(&f,&session,&task),page(&f,&session,&task,10,Vec::new())] {
            material.observe(&task,&action,&response);
        }
        let error=material.begin(&task,endpoint.data.clone(),f.now).err().unwrap();
        assert_eq!(error,if success {"workspace.appearance_upload_consumed"} else {"transfer.effect_uncertain"});
        assert_eq!(lease.error("any post-send error".into()),"transfer.effect_uncertain");
    }
}
