//! Actual native Host and C ABI, with synthetic signed TLS/session material.
//! No test submits HTTP/H2: the data-plane callback vetoes its second call,
//! before BinaryDataClient::connect. Manual lease settlement is labelled below.
use super::*;
use super::facade_tests::{OWNER,authorized_input,capture,current,decode,identity,invoke,prepare_request,retire,ticket};
use crate::appearance_upload::{UploadLease,UploadRequest};
use std::ffi::c_void;
use std::sync::atomic::{AtomicBool,AtomicUsize,Ordering};
use std::sync::mpsc;
use std::time::Duration;

struct UploadFixture {
    native: ControlFixture,
    capture: String,
    task: Value,
    raw: Vec<u8>,
    request: Value,
}
impl UploadFixture {
    fn new(ready: bool) -> Self {
        let mut native=ControlFixture::new_inner(true,true);
        let capture=capture(&mut native,OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
        // A hash/snapshot fixture, not a PNG decoder or actual remote task proof.
        let raw:Vec<u8>=(0..150_000).map(|index|(index%251) as u8).collect();
        let mut binding=native.binding();binding.asset.byte_length=raw.len() as u64;
        binding.asset.sha256=crate::appearance_upload::asset_sha256(&raw);
        let enqueue=native.enqueue(&binding);
        let mut input=authorized_input(&native,&capture,OWNER);
        input["binding"]=serde_json::to_value(binding).unwrap();input["enqueue"]=serde_json::to_value(enqueue).unwrap();
        let task=invoke(&mut native,"appearance_control_task_capture_private",input).unwrap();
        let mut input=authorized_input(&native,&capture,OWNER);
        input["transport_epoch"]=json!(7);input["remote_address"]=address();
        invoke(&mut native,"appearance_transport_capture_private",input).unwrap();
        let mut request=authorized_input(&native,&capture,OWNER);
        request["task_handle"]=task["task_handle"].clone();request["transport_epoch"]=json!(7);
        let mut result=Self {native,capture,task,raw,request};
        if ready {result.fill();}result
    }
    fn typed_request(&self) -> UploadRequest {serde_json::from_value(self.request.clone()).unwrap()}
    fn digest(&self) -> String {crate::appearance_upload::asset_sha256(&self.raw)}
    fn begin(&mut self) -> Result<UploadLease> {
        let request=self.typed_request();let length=self.raw.len();let hash=self.digest();
        self.native.native.host.begin_appearance_upload(&request,length,&hash)
    }
    fn exchange(&mut self, action: Action, response: Value) -> Value {
        let prepared=prepare_request(&mut self.native,&self.capture,&self.task,action).unwrap();
        let result=decode(&mut self.native,&self.capture,&self.task,&prepared,response).unwrap();
        retire(&mut self.native,OWNER,&self.capture,json!({"kind":"prepared","task_handle":self.task["task_handle"],
            "prepared_handle":prepared["prepared_handle"]})).unwrap();result
    }
    fn fill(&mut self) {
        let response=ticket(&self.native,&self.task);
        self.exchange(Action::RenewTicket {identity:identity(&self.task)},response);
        self.exchange(Action::Query {identity:identity(&self.task)},query(&self.task,9));
        self.exchange(Action::VerifiedRanges {identity:identity(&self.task),expected_revision:9,after_offset:None,limit:256},
            ranges(&self.task,9));
    }
    fn capture_endpoint(&mut self, epoch: u64, address: Value) -> Result<Value> {
        let mut input=authorized_input(&self.native,&self.capture,OWNER);
        input["transport_epoch"]=json!(epoch);input["remote_address"]=address;
        invoke(&mut self.native,"appearance_transport_capture_private",input)
    }
    fn retire_endpoint(&mut self, epoch: u64, owner: &str) -> Result<Value> {
        invoke(&mut self.native,"appearance_transport_retire_private",json!({"owner_session_handle":owner,
            "session_capture_handle":self.capture,"transport_epoch":epoch}))
    }
}
fn address() -> Value {json!({"ip_octets":[192,0,2,40],"port":28450,"ipv6_scope_id":0})}
fn query(task: &Value, revision: u64) -> Value {
    json!({"result":"task","task":{"identity":task["descriptor"]["identity"],"category":"appearance",
        "direction":"upload","state":"transferring","total_bytes":task["descriptor"]["total_bytes"],
        "verified_bytes":0,"sent_bytes":0,"accepted_sequence":1,"revision":revision,"display_name":null,
        "owner":null,"can_cancel":false,"error":null},"acceptance":null,"receipt":null})
}
fn ranges(task: &Value, revision: u64) -> Value {
    json!({"result":"verified_ranges","page":{"identity":task["descriptor"]["identity"],"revision":revision,
        "chunks":[],"next_after_offset":null}})
}

#[test]
fn appearance_upload_abi_transport_watermark_strict_shapes_owner_and_old_retire() {
    let mut f=UploadFixture::new(false);
    assert_eq!(f.capture_endpoint(7,address()).unwrap().as_object().unwrap().len(),3);
    let mut changed=address();changed["port"]=json!(28451);
    assert_eq!(f.capture_endpoint(7,changed).unwrap_err(),"workspace.appearance_transport_stale");
    assert_eq!(f.retire_endpoint(7,"foreign-owner").unwrap_err(),"workspace.source_mismatch");
    f.retire_endpoint(7,OWNER).unwrap();
    assert_eq!(f.capture_endpoint(7,address()).unwrap_err(),"workspace.appearance_transport_stale");
    assert_eq!(f.capture_endpoint(6,address()).unwrap_err(),"workspace.appearance_transport_stale");
    f.capture_endpoint(8,address()).unwrap();f.retire_endpoint(7,OWNER).unwrap();
    let slot=f.native.native.host.appearance_control.as_ref().unwrap();
    assert_eq!(slot.transport_epoch,Some(8));assert_eq!(slot.endpoint.as_ref().unwrap().data.epoch,8);
    for field in ["pin","url","peer_handle","source_ref","ticket"] {
        let mut input=authorized_input(&f.native,&f.capture,OWNER);
        input["transport_epoch"]=json!(9);input["remote_address"]=address();input[field]=json!(true);
        assert_eq!(invoke(&mut f.native,"appearance_transport_capture_private",input).unwrap_err(),"identity.request_invalid","{field}");
    }
    let mut input=authorized_input(&f.native,&f.capture,OWNER);
    input["transport_epoch"]=json!(9);input["remote_address"]=address();input["remote_address"]["port"]=json!(28450.0);
    assert_eq!(invoke(&mut f.native,"appearance_transport_capture_private",input).unwrap_err(),"identity.request_invalid");
    let mut retired=json!({"owner_session_handle":OWNER,"session_capture_handle":f.capture,"transport_epoch":8});
    retired["current"]=current(&f.native);
    assert_eq!(invoke(&mut f.native,"appearance_transport_retire_private",retired).unwrap_err(),"identity.request_invalid");
}

#[test]
fn appearance_upload_abi_only_original_decoded_material_enters_task_and_prepared_stays_owned() {
    let mut f=UploadFixture::new(false);
    assert_eq!(f.begin().err().unwrap(),"workspace.appearance_upload_not_ready");
    let prepared=prepare_request(&mut f.native,&f.capture,&f.task,Action::RenewTicket {identity:identity(&f.task)}).unwrap();
    let mut bad=ticket(&f.native,&f.task);bad["binding"]["context"]["session_binding"]=json!("foreign");
    assert!(decode(&mut f.native,&f.capture,&f.task,&prepared,bad).is_err());
    let task=&f.native.native.host.appearance_control.as_ref().unwrap().tasks[f.task["task_handle"].as_str().unwrap()];
    assert!(!task.prepared.as_ref().unwrap().decoded);assert!(task.prepared.as_ref().unwrap().decoded_response.is_none());
    let response=ticket(&f.native,&f.task);decode(&mut f.native,&f.capture,&f.task,&prepared,response).unwrap();
    let task=&f.native.native.host.appearance_control.as_ref().unwrap().tasks[f.task["task_handle"].as_str().unwrap()];
    assert!(matches!(task.prepared.as_ref().unwrap().decoded_response.as_ref(),
        Some(yichen_contracts::TransferManagementResponse::Ticket {..})));
    assert_eq!(f.begin().err().unwrap(),"workspace.appearance_prepared_busy");
    retire(&mut f.native,OWNER,&f.capture,json!({"kind":"prepared","task_handle":f.task["task_handle"],
        "prepared_handle":prepared["prepared_handle"]})).unwrap();
    f.exchange(Action::Query {identity:identity(&f.task)},query(&f.task,9));
    f.exchange(Action::VerifiedRanges {identity:identity(&f.task),expected_revision:10,after_offset:None,limit:256},ranges(&f.task,10));
    assert_eq!(f.begin().err().unwrap(),"workspace.appearance_upload_not_ready");
    f.exchange(Action::Query {identity:identity(&f.task)},query(&f.task,11));
    f.exchange(Action::VerifiedRanges {identity:identity(&f.task),expected_revision:11,after_offset:None,limit:256},ranges(&f.task,11));
    let lease=f.begin().unwrap();
    assert_eq!(prepare_request(&mut f.native,&f.capture,&f.task,Action::Query {identity:identity(&f.task)}).unwrap_err(),
        "workspace.appearance_upload_busy");
    let request=f.typed_request();
    assert_eq!(f.native.native.host.complete_appearance_upload(&request,&lease,Err("test.no_network".into())).unwrap_err(),"test.no_network");
    assert_eq!(f.begin().err().unwrap(),"workspace.appearance_upload_consumed");
}

#[test]
fn appearance_upload_abi_begin_rechecks_current_owner_task_pin_and_raw_integrity() {
    let mut f=UploadFixture::new(true);
    for field in ["owner_session_handle","task_handle","session_capture_handle"] {
        let mut request=f.request.clone();request[field]=json!("foreign");
        let request:UploadRequest=serde_json::from_value(request).unwrap();
        let hash=f.digest();
        assert!(f.native.native.host.begin_appearance_upload(&request,f.raw.len(),&hash).is_err(),"{field}");
    }
    for field in ["generation","auth_session_id","formal_person_id","workspace_database_key"] {
        let mut request=f.request.clone();request["current"][field]=if field=="generation" {json!(f.native.native.host.generation+1)} else {json!("foreign")};
        let request:UploadRequest=serde_json::from_value(request).unwrap();
        let hash=f.digest();
        assert_eq!(f.native.native.host.begin_appearance_upload(&request,f.raw.len(),&hash).err().unwrap(),
            "identity.authenticated_scope_mismatch","{field}");
    }
    let request=f.typed_request();let hash=f.digest();
    assert_eq!(f.native.native.host.begin_appearance_upload(&request,f.raw.len()-1,&hash).err().unwrap(),"transfer.integrity");
    assert_eq!(f.native.native.host.begin_appearance_upload(&request,f.raw.len(),&"f".repeat(64)).err().unwrap(),"transfer.integrity");
    let original=f.native.native.host.workspace_peers[&f.native.handle].fingerprint.clone();
    f.native.native.host.workspace_peers.get_mut(&f.native.handle).unwrap().fingerprint="f".repeat(64);
    // A changed native peer pin first invalidates the sealed current capture.
    assert_eq!(f.native.native.host.authorize_appearance_capture(&request.current,&request.owner_session_handle,
        &request.session_capture_handle,now_ms().unwrap()).err().unwrap(),"workspace.scope_changed");
    // The separate later endpoint-pin fence also remains strict, but is not reached by begin.
    let slot=f.native.native.host.appearance_control.as_ref().unwrap();
    let peer=&f.native.native.host.workspace_peers[&f.native.handle];
    assert_eq!(slot.endpoint.as_ref().unwrap().check_peer(peer).unwrap_err(),"workspace.appearance_transport_stale");
    assert_eq!(f.begin().err().unwrap(),"workspace.scope_changed");
    f.native.native.host.workspace_peers.get_mut(&f.native.handle).unwrap().fingerprint=original;
    assert!(f.begin().is_ok());
}

#[test]
fn appearance_upload_abi_post_attempt_fences_revoke_without_settling_replacement_or_retrying() {
    for event in ["endpoint","task","session","native_lock","pin"] {
        let mut f=UploadFixture::new(true);let request=f.typed_request();let lease=f.begin().unwrap();
        // Synthetic IO-state boundary, not an actual upload or H2 success.
        lease.record_upload_attempt();
        match event {
            "endpoint"=>{f.retire_endpoint(7,OWNER).unwrap();},
            "task"=>{retire(&mut f.native,OWNER,&f.capture,json!({"kind":"task","task_handle":f.task["task_handle"]})).unwrap();},
            "session"=>{retire(&mut f.native,OWNER,&f.capture,json!({"kind":"session"})).unwrap();},
            "native_lock"=>{f.native.native.host.dispatch(Request::Lock,None).unwrap();},
            _=>{f.native.native.host.workspace_peers.get_mut(&f.native.handle).unwrap().certificate.push('A');},
        }
        assert!(f.native.native.host.checkpoint_appearance_upload(&request,&lease).is_err(),"{event}");
        let hash=f.digest();
        assert_eq!(f.native.native.host.complete_appearance_upload(&request,&lease,Ok(hash)).unwrap_err(),"transfer.effect_uncertain","{event}");
        if event=="endpoint" || event=="pin" {
            assert!(f.native.native.host.appearance_control.as_ref().unwrap().tasks.contains_key(f.task["task_handle"].as_str().unwrap()));
        }
    }
}

fn without_required_resume_vault(f: &mut UploadFixture) {
    let binding=resume::Binding {version:1,grant_id:"a".repeat(32),policy:"app_private_keystore".into(),
        formal_person_id:f.native.session.person_id.clone(),account_name:ACCOUNT.into(),display_name:"fixture".into(),
        identity_public_key_hex:"b".repeat(64),device_id:f.native.session.device_id.clone(),native_principal_id:"c".repeat(64),
        hardware_fingerprint:"1".repeat(64),workspace_database_key:f.request["current"]["workspace_database_key"].as_str().unwrap().into(),
        identity_directory:"local".into(),package_sha256:"d".repeat(64),duration_days:3,boot_count:1,
        issued_at_unix_ms:f.native.now,expires_at_unix_ms:f.native.now+3*resume::DAY_MS,
        issued_at_elapsed_ms:1,expires_at_elapsed_ms:1+3*resume::DAY_MS};
    f.native.native.host.session.as_mut().unwrap().resumed=Some(binding);
    assert!(f.native.native.host.resume_vault.is_none());
}

#[test]
fn appearance_upload_abi_original_resume_refresh_blocks_begin_and_checkpoint_but_not_cleanup() {
    let mut f=UploadFixture::new(true);without_required_resume_vault(&mut f);
    assert_eq!(f.begin().err().unwrap(),"identity.authenticated_scope_unavailable");
    assert!(f.native.native.host.session.is_none());assert!(f.native.native.host.appearance_control.is_none());
    f.retire_endpoint(7,OWNER).unwrap();
    let mut f=UploadFixture::new(true);let request=f.typed_request();let lease=f.begin().unwrap();
    without_required_resume_vault(&mut f);
    assert!(f.native.native.host.checkpoint_appearance_upload(&request,&lease).is_err());
    assert!(f.native.native.host.session.is_none());assert!(lease.check(now_ms().unwrap()).is_err());
    f.retire_endpoint(7,OWNER).unwrap();
}

struct ExportedHost { handle: u64, _fixture: UploadFixture }
impl ExportedHost {
    fn new(mut fixture: UploadFixture) -> Self {
        // Safe replacement keeps the Drop-owned root alive. No ptr::read,
        // ManuallyDrop, credential copy or unsafe move from the fixture.
        let parked=Host::new(Configuration {root:fixture.native.native.root.join("parked-empty-host"),
            hardware_fingerprint:"1".repeat(64)},fixture.native.native.store.clone()).unwrap();
        let host=std::mem::replace(&mut fixture.native.native.host,parked);
        let handle=crate::NEXT_HANDLE.fetch_add(1,Ordering::Relaxed);
        assert_ne!(handle,0);assert!(crate::hosts().lock().unwrap().insert(handle,host).is_none());
        Self {handle,_fixture:fixture}
    }
}
impl Drop for ExportedHost {fn drop(&mut self) {if let Ok(mut all)=crate::hosts().lock() {all.remove(&self.handle);}}}

unsafe fn consume(code: i32, output: *mut u8, size: usize) -> Value {
    assert_eq!(code,0);assert!(!output.is_null());assert!(size>0 && size<=16_384);
    let result=serde_json::from_slice(unsafe {std::slice::from_raw_parts(output,size)});
    unsafe {crate::yichen_identity_free(output,size)};
    result.unwrap()
}
fn native_call(handle: u64, value: &Value) -> Value {
    let bytes=serde_json::to_vec(value).unwrap();let mut output=std::ptr::null_mut();let mut size=0;
    let code=unsafe {crate::yichen_identity_call(handle,bytes.as_ptr(),bytes.len(),None,std::ptr::null_mut(),&mut output,&mut size)};
    unsafe {consume(code,output,size)}
}

struct Veto {
    calls: AtomicUsize,
    outside_hosts: AtomicBool,
    owner_action_ok: AtomicBool,
    owner_action: Option<(u64,Value)>,
}
impl Veto {fn new(owner_action: Option<(u64,Value)>) -> Self {
    Self {calls:AtomicUsize::new(0),outside_hosts:AtomicBool::new(false),owner_action_ok:AtomicBool::new(false),owner_action}
}}
unsafe extern "C" fn second_veto(context: *mut c_void) -> i32 {
    let state=unsafe {&*(context.cast::<Veto>())};
    let call=state.calls.fetch_add(1,Ordering::AcqRel)+1;
    if call==1 {return 0;}
    if call==2 {
        let (tx,rx)=mpsc::channel();let action=state.owner_action.clone();
        let spawned=std::thread::Builder::new().name("appearance-offline-owner-probe".into()).spawn(move || {
            let ok=if let Some((handle,action))=action {native_call(handle,&action)["ok"]==true}
                else {match crate::hosts().lock() {Ok(guard)=>{drop(guard);true},Err(_)=>false}};
            let _=tx.send(ok);
        });
        if let Ok(thread)=spawned {
            if let Ok(ok)=rx.recv_timeout(Duration::from_secs(3)) {
                state.outside_hosts.store(true,Ordering::Release);state.owner_action_ok.store(ok,Ordering::Release);
                let _=thread.join();
            }
        }
    }
    1
}
fn assert_veto_precedes_connect() {
    // A safety sentinel: refuse to run this offline ABI test if the known veto
    // point moves after connect. This is not a fake BinaryDataClient result.
    let source=include_str!("appearance_upload.rs");
    let body=&source[source.find("pub(crate) fn execute(").unwrap()..];
    assert!(body.find("source_current()?; checkpoint(lease)?;").unwrap()<body.find("BinaryDataClient::connect(").unwrap());
}
fn upload_call(host: &ExportedHost, request: &Value, raw: &[u8], veto: &Veto) -> Value {
    let request=serde_json::to_vec(request).unwrap();let mut output=std::ptr::null_mut();let mut size=0;
    let code=unsafe {crate::yichen_identity_appearance_upload(host.handle,request.as_ptr(),request.len(),raw.as_ptr(),raw.len(),
        Some(second_veto),(veto as *const Veto).cast_mut().cast(),&mut output,&mut size)};
    unsafe {consume(code,output,size)}
}

#[test]
fn appearance_upload_abi_raw_bounds_second_source_veto_and_actual_response_free_without_network() {
    assert_veto_precedes_connect();
    let fixture=UploadFixture::new(true);let request=fixture.request.clone();let raw=fixture.raw.clone();
    let host=ExportedHost::new(fixture);let veto=Veto::new(None);
    let mut extra=request.clone();extra["ticket"]=json!({"bearer":"caller"});
    assert_eq!(upload_call(&host,&extra,&raw,&veto)["error"],"workspace.request_invalid");
    assert_eq!(upload_call(&host,&request,&[],&veto)["error"],"workspace.request_invalid");
    let over=vec![0;crate::appearance_upload::MAX_ASSET_BYTES+1];
    assert_eq!(upload_call(&host,&request,&over,&veto)["error"],"workspace.request_invalid");
    assert_eq!(veto.calls.load(Ordering::Acquire),0);
    let mut output=std::ptr::null_mut();let mut size=0;
    let encoded=serde_json::to_vec(&request).unwrap();
    let code=unsafe {crate::yichen_identity_appearance_upload(host.handle,encoded.as_ptr(),encoded.len(),raw.as_ptr(),raw.len(),
        None,std::ptr::null_mut(),&mut output,&mut size)};
    assert_eq!(unsafe {consume(code,output,size)}["error"],"workspace.appearance_source_unavailable");
    let oversized=vec![b' ';crate::appearance_upload::MAX_REQUEST_BYTES+1];
    let code=unsafe {crate::yichen_identity_appearance_upload(host.handle,oversized.as_ptr(),oversized.len(),raw.as_ptr(),raw.len(),
        Some(second_veto),(&veto as *const Veto).cast_mut().cast(),&mut output,&mut size)};
    assert_eq!(unsafe {consume(code,output,size)}["error"],"workspace.request_invalid");
    assert_eq!(unsafe {crate::yichen_identity_appearance_upload(host.handle,std::ptr::null(),0,std::ptr::null(),0,
        Some(second_veto),(&veto as *const Veto).cast_mut().cast(),std::ptr::null_mut(),std::ptr::null_mut())},1);
    assert_eq!(veto.calls.load(Ordering::Acquire),0);
    let corrupt_veto=Veto::new(None);let mut corrupt=raw.clone();corrupt[0]^=1;
    assert_eq!(upload_call(&host,&request,&corrupt,&corrupt_veto)["error"],"transfer.integrity");
    assert_eq!(corrupt_veto.calls.load(Ordering::Acquire),1);
    let result=upload_call(&host,&request,&raw,&veto);
    assert_eq!(result["ok"],false);assert_eq!(result["error"],"workspace.scope_changed");
    assert_eq!(veto.calls.load(Ordering::Acquire),3);assert!(veto.outside_hosts.load(Ordering::Acquire));
    assert!(veto.owner_action_ok.load(Ordering::Acquire));
    let again=Veto::new(None);
    assert_eq!(upload_call(&host,&request,&raw,&again)["error"],"workspace.appearance_upload_consumed");
    assert_eq!(again.calls.load(Ordering::Acquire),1);
}

#[test]
fn appearance_upload_abi_concurrent_endpoint_retire_progresses_outside_hosts_before_connect() {
    assert_veto_precedes_connect();
    let fixture=UploadFixture::new(true);let request=fixture.request.clone();let raw=fixture.raw.clone();
    let action=json!({"op":"appearance_transport_retire_private","owner_session_handle":OWNER,
        "session_capture_handle":fixture.capture,"transport_epoch":7});
    let host=ExportedHost::new(fixture);let veto=Veto::new(Some((host.handle,action)));
    let result=upload_call(&host,&request,&raw,&veto);
    assert_eq!(result["error"],"workspace.appearance_transport_stale");
    assert!(veto.outside_hosts.load(Ordering::Acquire));assert!(veto.owner_action_ok.load(Ordering::Acquire));
    assert_eq!(veto.calls.load(Ordering::Acquire),3);
    let (missing,epoch,tasks)={
        let all=crate::hosts().lock().unwrap();let slot=all[&host.handle].appearance_control.as_ref().unwrap();
        (slot.endpoint.is_none(),slot.transport_epoch,slot.tasks.len())
    };
    assert!(missing);assert_eq!(epoch,Some(7));assert_eq!(tasks,1);
}

#[test]
fn appearance_upload_abi_settlement_is_staging_only_and_hash_conflict_remains_unknown() {
    for correct in [true,false] {
        let mut f=UploadFixture::new(true);let request=f.typed_request();let lease=f.begin().unwrap();
        // Test-only settlement input, not evidence of an executed H2 upload.
        lease.record_upload_attempt();
        let hash=if correct {f.digest()} else {"f".repeat(64)};
        let result=f.native.native.host.complete_appearance_upload(&request,&lease,Ok(hash));
        if correct {
            let value=result.unwrap();assert_eq!(value.as_object().unwrap().len(),6);
            assert_eq!(value["staged"],true);assert_eq!(value["sha256"],f.digest());
            assert!(value.get("receipt").is_none());assert!(value.get("completed").is_none());
        } else {assert_eq!(result.unwrap_err(),"transfer.effect_uncertain");}
        f.exchange(Action::Query {identity:identity(&f.task)},query(&f.task,10));
        assert_eq!(f.begin().err().unwrap(),if correct {"workspace.appearance_upload_consumed"} else {"transfer.effect_uncertain"});
    }
}
