//! Real native identity/proved peer and original shared control helpers. The
//! successful remote TLS session is a labelled owner-boundary fixture, not H2.
use super::*;
use crate::appearance_transfer::{CapturedAppearanceSession, NativeAppearanceScope};
use yichen_contracts::{
    PersonalAppearanceTransferAsset, PersonalAppearanceTransferBinding,
    RemoteAuthenticatedSession, RemoteAuthenticatedSessionKind, RemoteRequestEffect,
    TransferEnqueueRequest, TransferManagementRequest as Action, TransferResourceRequest,
};

struct ControlFixture {
    native: Fixture,
    handle: String,
    credential: String,
    session: RemoteAuthenticatedSession,
    now: u64,
    invitation: Value,
}

#[test]
fn conversation_media_uses_original_native_capture_task_and_unknown_finish_fence() {
    use crate::conversation_media_client::Task;
    use crate::appearance_upload::{CapturedEndpoint,RemoteAddress};
    use yichen_contracts::*;
    let f=ControlFixture::new_inner(true,true);
    let session=f.capture().unwrap();
    let endpoint=CapturedEndpoint::new(19,RemoteAddress {ip_octets:vec![192,0,2,44],port:9342,ipv6_scope_id:0},
        &f.native.host.workspace_peers[&f.handle]).unwrap();
    let root=f.native.host.authenticated().unwrap().profile.paths().identity_directory().join("mobile_runtime");
    let directory=root.join("documents").join("deliveries");fs::create_dir_all(&directory).unwrap();
    let path=directory.join("labelled-test.gif");fs::write(&path,b"GIF89a").unwrap();
    let media=ConversationMediaRefV1 {version:1,media_id:"a".repeat(32),sha256:crate::conversation_media_client::digest(b"GIF89a"),
        byte_length:6,mime_type:"image/gif".into(),width:1,height:1,animated:true};
    let scope=PdiRelayScopeV1::Personal {workspace_id:session.host_source_ref().source_workspace_id.clone()};
    let delivery=PdiDeliveryRefV1 {scope:scope.clone(),recipient_actor_ref:"b".repeat(32),target_source_ref:session.local_source_ref().clone(),
        event_id:"c".repeat(32),event_sha256:"d".repeat(64),origin_sha256:"e".repeat(64)};
    let binding=ConversationMediaTransferBindingV1::Upload {binding:ConversationMediaUploadBindingV1 {version:1,scope,conversation_id:"f".repeat(32),
        publication:ConversationMediaPublicationV1::AiReply {publication_id:"publication-original".into(),delivery},media_ref:media}};
    let mut task=Task::new(session.clone(),endpoint.data.clone(),19,binding.clone(),Some(path.clone()),&root).unwrap();
    let again=Task::new(session.clone(),endpoint.data.clone(),19,binding,Some(path),&root).unwrap();
    assert_eq!(task.descriptor.identity,again.descriptor.identity);
    assert_eq!(task.context.source_id,ConversationMediaTransferBindingV1::source_namespace(session.host_source_ref(),session.local_source_ref()).unwrap());
    let enqueue=task.prepare(Action::Enqueue {request:task.enqueue.clone()}).unwrap();
    let wire:Value=serde_json::from_str(enqueue["request_json"].as_str().unwrap()).unwrap();
    assert_eq!(wire["operation"],"pdi.conversation_media.transfer");
    assert!(!wire.to_string().contains("local_path"));
    task.prepared=None;
    assert!(task.prepare(Action::Query {identity:UnifiedTransferIdentity {transfer_id:"foreign".into(),..task.descriptor.identity.clone()}}).is_err());
    task.prepare(Action::FinishUpload {identity:task.descriptor.identity.clone(),expected_revision:1}).unwrap();
    task.prepared=None;
    assert_eq!(task.prepare(Action::FinishUpload {identity:task.descriptor.identity.clone(),expected_revision:1}).unwrap_err(),"transfer.effect_uncertain");
    assert!(task.prepare(Action::Query {identity:task.descriptor.identity.clone()}).is_ok());
    assert_eq!(session.remote_session().granted_capabilities.len(),9);
}
#[test]
fn conversation_media_download_fresh_and_recovered_commits_keep_original_bytes_identity_and_context() {
    use crate::conversation_media_client::{Request as MediaRequest,Task};
    use yichen_contracts::*;
    fn request(f:&ControlFixture,capture:&str,command:Value)->MediaRequest {
        let mut input=facade_tests::authorized_input(f,capture,facade_tests::OWNER);
        input["transport_epoch"]=json!(19);input["command"]=command;
        serde_json::from_value(input).unwrap()
    }
    fn control(f:&mut ControlFixture,capture:&str,command:Value)->std::result::Result<Value,String> {
        let request=request(f,capture,command);f.native.host.conversation_media_control(&request)
    }
    fn connect(f:&mut ControlFixture)->String {
        let capture=facade_tests::capture(f,facade_tests::OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
        let mut input=facade_tests::authorized_input(f,&capture,facade_tests::OWNER);
        input["transport_epoch"]=json!(19);
        input["remote_address"]=json!({"ip_octets":[192,0,2,44],"port":9342,"ipv6_scope_id":0});
        facade_tests::invoke(f,"appearance_transport_capture_private",input).unwrap();capture
    }
    fn captured(f:&ControlFixture,handle:&str)->Task {
        f.native.host.appearance_control.as_ref().unwrap().media[handle].clone()
    }
    fn status(task:&Task,state:UnifiedTransferState,revision:u64)->TransferTaskStatus {
        let verified_bytes=if matches!(state,UnifiedTransferState::Committing|UnifiedTransferState::Completed) {task.descriptor.total_bytes} else {0};
        TransferTaskStatus {identity:task.descriptor.identity.clone(),category:TransferTaskCategory::File,
            direction:TransferDirection::Download,state,total_bytes:task.descriptor.total_bytes,
            verified_bytes,sent_bytes:verified_bytes,accepted_sequence:1,revision,display_name:None,owner:None,can_cancel:false,error:None}
    }
    fn decode(f:&mut ControlFixture,capture:&str,handle:&str,action:TransferManagementRequest,response:TransferManagementResponse)
        ->std::result::Result<Value,String> {
        let prepared=control(f,capture,json!({"kind":"prepare","task_handle":handle,"action":action})).unwrap();
        control(f,capture,json!({"kind":"decode","task_handle":handle,"prepared_handle":prepared["prepared_handle"],"response_data":response}))
    }
    let mut f=ControlFixture::new_inner(true,true);
    let capture=connect(&mut f);
    let now=f.now;
    let media=ConversationMediaRefV1 {version:1,media_id:"a".repeat(32),sha256:crate::conversation_media_client::digest(b"GIF89a"),
        byte_length:6,mime_type:"image/gif".into(),width:1,height:1,animated:true};
    let binding=ConversationMediaTransferBindingV1::Download {binding:ConversationMediaDownloadBindingV1 {version:1,
        scope:PdiRelayScopeV1::Personal {workspace_id:f.session.workspace_id.clone()},conversation_id:"b".repeat(32),
        message_id:"c".repeat(32),media_ref:media}};
    let first=control(&mut f,&capture,json!({"kind":"capture","binding":binding})).unwrap();
    let handle=first["task_handle"].as_str().unwrap().to_owned();
    let original=captured(&f,&handle);
    let query=TransferManagementRequest::Query {identity:original.descriptor.identity.clone()};
    control(&mut f,&capture,json!({"kind":"prepare","task_handle":handle,"action":query})).unwrap();
    // The labelled remote Query miss clears preparation, never the frozen task.
    let again=control(&mut f,&capture,json!({"kind":"capture","binding":binding})).unwrap();
    assert_eq!(again["task_handle"],first["task_handle"]);
    let ticket=TransferTaskTicket {ticket_id:"original-media-ticket".into(),bearer:RemoteRegistrationSecret::new("d".repeat(64)).unwrap(),
        expires_at_unix_ms:now+30_000};
    decode(&mut f,&capture,&handle,TransferManagementRequest::Enqueue {request:original.enqueue.clone()},
        TransferManagementResponse::Enqueued {binding:TransferTaskBinding {descriptor:original.descriptor.clone(),context:original.context.clone(),
            expires_at_unix_ms:now+60_000},ticket,task:status(&original,UnifiedTransferState::Admitted,1)}).unwrap();
    decode(&mut f,&capture,&handle,query.clone(),TransferManagementResponse::Task {
        task:status(&original,UnifiedTransferState::Transferring,1),acceptance:None,receipt:None}).unwrap();
    // Synthetic binary boundary only: the real native current fences and proof
    // generator run below; this is not TLS/H2 or image-decoder evidence.
    fs::create_dir_all(original.destination.parent().unwrap()).unwrap();fs::write(&original.destination,b"GIF89a").unwrap();
    let binary=request(&f,&capture,json!({"kind":"binary","task_handle":handle}));
    let running=f.native.host.conversation_media_begin_binary(&binary,&handle).unwrap();
    f.native.host.conversation_media_end_binary(&binary,&handle,&running,Ok(json!({"staged":true}))).unwrap();
    let fresh=control(&mut f,&capture,json!({"kind":"download_commit","task_handle":handle})).unwrap();
    let prepare:TransferManagementRequest=serde_json::from_value(fresh["action"].clone()).unwrap();
    let TransferManagementRequest::PrepareReceiverCommit {proof}=&prepare else {panic!("fresh download must prove the received stream");};
    assert_eq!(proof.claims.context,original.context);
    let device_key=f.native.host.authenticated().unwrap().device.license().device_public_key().clone();
    yichen_interconnect::verify_transfer_received_stream(proof,&original.descriptor,&original.context.actor,&device_key).unwrap();
    let mut wrong=proof.clone();wrong.claims.context.session_binding="unproved-new-session".into();
    assert!(control(&mut f,&capture,json!({"kind":"prepare","task_handle":handle,
        "action":TransferManagementRequest::PrepareReceiverCommit {proof:wrong}})).is_err());
    let acceptance=TransferReceiverCommitAcceptance {claims:proof.claims.clone(),accepted_revision:2,accepted_at_unix_ms:f.now};
    decode(&mut f,&capture,&handle,prepare,TransferManagementResponse::ReceiverCommitAccepted {
        acceptance:acceptance.clone(),task:status(&original,UnifiedTransferState::Committing,2)}).unwrap();
    let committed=control(&mut f,&capture,json!({"kind":"download_commit","task_handle":handle})).unwrap();
    let finish:TransferManagementRequest=serde_json::from_value(committed["action"].clone()).unwrap();
    let TransferManagementRequest::ReceiverReceipt {proof}=&finish else {panic!("accepted stream must return its original receipt");};
    yichen_interconnect::verify_transfer_receiver_receipt(proof,&original.descriptor,&original.context.actor,&device_key).unwrap();
    let receipt=proof.claims.receipt.clone();
    let done=TransferManagementResponse::Task {task:status(&original,UnifiedTransferState::Completed,3),
        acceptance:Some(acceptance.clone()),receipt:Some(receipt.clone())};
    let completed=decode(&mut f,&capture,&handle,finish,done.clone()).unwrap();
    assert_eq!(completed["completed"],true);assert_eq!(PathBuf::from(completed["local_path"].as_str().unwrap()),original.destination);
    let mut another=binding.clone();
    if let ConversationMediaTransferBindingV1::Download {binding}=&mut another {binding.message_id="e".repeat(32);}
    let next=control(&mut f,&capture,json!({"kind":"capture","binding":another})).unwrap();
    assert_ne!(next["task_handle"],first["task_handle"]);
    assert_eq!(captured(&f,next["task_handle"].as_str().unwrap()).destination,original.destination,
        "equal media bytes may share a file, but never a publication-owned task");
    facade_tests::retire(&mut f,facade_tests::OWNER,&capture,json!({"kind":"session"})).unwrap();
    f.session.session_id="next-private-successful-media-session".into();f.session.policy_generation+=1;
    let recovered_capture=connect(&mut f);
    let recovered=control(&mut f,&recovered_capture,json!({"kind":"capture","binding":binding})).unwrap();
    assert_eq!(recovered["task_handle"],first["task_handle"]);
    assert_ne!(captured(&f,&handle).context,acceptance.claims.context);
    let accepted=TransferManagementResponse::Task {task:status(&original,UnifiedTransferState::Committing,2),
        acceptance:Some(acceptance.clone()),receipt:None};
    for change in 0..3 {
        let mut other=accepted.clone();
        if let TransferManagementResponse::Task {acceptance:Some(value),..}=&mut other {
            match change {
                0=>value.claims.receiver.preparation_id="other-intent".into(),
                1=>value.claims.context.source_id="other-source".into(),
                _=>{
                    if let TransferActor::TrustedDevice {device_id,..}=&mut value.claims.context.actor {*device_id="e".repeat(32);}
                    value.claims.receiver.device_id="e".repeat(32);
                }
            }
        }
        assert!(decode(&mut f,&recovered_capture,&handle,query.clone(),other).is_err());
        control(&mut f,&recovered_capture,json!({"kind":"capture","binding":binding})).unwrap();
    }
    for missing in [true,false] {
        if missing {fs::remove_file(&original.destination).unwrap();} else {fs::write(&original.destination,b"WRONG!").unwrap();}
        assert!(decode(&mut f,&recovered_capture,&handle,query.clone(),accepted.clone()).is_err());
        assert!(!captured(&f,&handle).staged);
        assert!(control(&mut f,&recovered_capture,json!({"kind":"download_commit","task_handle":handle})).is_err());
        control(&mut f,&recovered_capture,json!({"kind":"capture","binding":binding})).unwrap();
        fs::write(&original.destination,b"GIF89a").unwrap();
    }
    decode(&mut f,&recovered_capture,&handle,query.clone(),accepted).unwrap();
    let recovered_commit=control(&mut f,&recovered_capture,json!({"kind":"download_commit","task_handle":handle})).unwrap();
    let finish:TransferManagementRequest=serde_json::from_value(recovered_commit["action"].clone()).unwrap();
    let TransferManagementRequest::ReceiverReceipt {proof}=&finish else {panic!("recovery must not renew tickets or create a received-stream proof");};
    assert_eq!(proof.claims.acceptance,acceptance);assert_eq!(proof.claims.receipt,receipt);
    assert_eq!(proof.claims.acceptance.claims.context,original.context);
    yichen_interconnect::verify_transfer_receiver_receipt(proof,&original.descriptor,&original.context.actor,&device_key).unwrap();
    assert_eq!(decode(&mut f,&recovered_capture,&handle,finish,done.clone()).unwrap()["completed"],true);
    let mut incomplete=done.clone();
    if let TransferManagementResponse::Task {task,..}=&mut incomplete {task.verified_bytes-=1;}
    assert!(decode(&mut f,&recovered_capture,&handle,query.clone(),incomplete).is_err());
    control(&mut f,&recovered_capture,json!({"kind":"capture","binding":binding})).unwrap();
    for missing in [true,false] {
        if missing {fs::remove_file(&original.destination).unwrap();} else {fs::write(&original.destination,b"WRONG!").unwrap();}
        assert!(decode(&mut f,&recovered_capture,&handle,query.clone(),done.clone()).is_err(),
            "a completed Host task cannot replace missing or changed local bytes");
        control(&mut f,&recovered_capture,json!({"kind":"capture","binding":binding})).unwrap();
        fs::write(&original.destination,b"GIF89a").unwrap();
    }
    assert_eq!(decode(&mut f,&recovered_capture,&handle,query,done).unwrap()["completed"],true);
    assert_eq!(captured(&f,&handle).context.session_binding,"next-private-successful-media-session");
    assert_eq!(captured(&f,&handle).acceptance.unwrap().claims.context,original.context);
}

mod conversation_media_short_connection {
    use super::*;
    use crate::conversation_media_client::{Request as MediaRequest,Task};
    use yichen_contracts::*;

    fn request(f:&ControlFixture,capture:&str,epoch:u64,command:Value)->MediaRequest {
        let mut input=facade_tests::authorized_input(f,capture,facade_tests::OWNER);
        input["transport_epoch"]=json!(epoch);input["command"]=command;
        serde_json::from_value(input).unwrap()
    }
    fn control(f:&mut ControlFixture,capture:&str,epoch:u64,command:Value)->std::result::Result<Value,String> {
        let request=request(f,capture,epoch,command);f.native.host.conversation_media_control(&request)
    }
    fn connect(f:&mut ControlFixture,capture:&str,epoch:u64) {
        let mut input=facade_tests::authorized_input(f,capture,facade_tests::OWNER);
        input["transport_epoch"]=json!(epoch);
        input["remote_address"]=json!({"ip_octets":[192,0,2,44],"port":9342,"ipv6_scope_id":0});
        facade_tests::invoke(f,"appearance_transport_capture_private",input).unwrap();
    }
    fn retire(f:&mut ControlFixture,capture:&str,epoch:u64) {
        facade_tests::invoke(f,"appearance_transport_retire_private",json!({"owner_session_handle":facade_tests::OWNER,
            "session_capture_handle":capture,"transport_epoch":epoch})).unwrap();
    }
    fn fixture()->(ControlFixture,String) {
        let mut f=ControlFixture::new_inner(true,true);
        let capture=facade_tests::capture(&mut f,facade_tests::OWNER).unwrap()["session_capture_handle"].as_str().unwrap().to_owned();
        connect(&mut f,&capture,19);(f,capture)
    }
    fn captured(f:&ControlFixture,handle:&str)->Task {
        f.native.host.appearance_control.as_ref().unwrap().media[handle].clone()
    }
    fn download(f:&ControlFixture)->ConversationMediaTransferBindingV1 {
        // Frozen PNG metadata only; this state test never opens the image.
        ConversationMediaTransferBindingV1::Download {binding:ConversationMediaDownloadBindingV1 {version:1,
            scope:PdiRelayScopeV1::Personal {workspace_id:f.session.workspace_id.clone()},conversation_id:"b".repeat(32),
            message_id:"c".repeat(32),media_ref:ConversationMediaRefV1 {version:1,media_id:"a".repeat(32),
                sha256:"688eec216037c391e0d1d549da4b9751fed11bc485e659419976b313ff706c7a".into(),
                byte_length:22_849,mime_type:"image/png".into(),width:128,height:93,animated:false}}}
    }

    #[test]
    fn rebind_keeps_the_original_task_and_known_receipts() {
        let (mut f,capture)=fixture();let binding=download(&f);
        let first=control(&mut f,&capture,19,json!({"kind":"capture","binding":binding})).unwrap();
        let handle=first["task_handle"].as_str().unwrap().to_owned();
        let original=captured(&f,&handle);
        let query=TransferManagementRequest::Query {identity:original.descriptor.identity.clone()};
        control(&mut f,&capture,19,json!({"kind":"prepare","task_handle":handle,"action":query})).unwrap();
        let TransferResourceRequest::ConversationMediaDownload {receiver,..}=&original.enqueue.resource else {unreachable!()};
        let acceptance=TransferReceiverCommitAcceptance {claims:TransferReceivedStreamClaims {protocol_version:1,
            descriptor:original.descriptor.clone(),context:original.context.clone(),ticket_id:"original-ticket".into(),
            receiver:receiver.clone(),sha256:original.binding.blob_ref().sha256().into()},accepted_revision:2,accepted_at_unix_ms:f.now};
        let receipt=TransferCommitReceipt {identity:original.descriptor.identity.clone(),status:TransferCommitStatus::Committed,
            object:original.descriptor.sink.clone(),storage_owner:receiver.storage_owner.clone(),actor:original.context.actor.clone(),
            size_bytes:original.descriptor.total_bytes,sha256:original.binding.blob_ref().sha256().into(),receipt_id:"original-receipt".into()};
        let stored=f.native.host.appearance_control.as_mut().unwrap().media.get_mut(&handle).unwrap();
        stored.acceptance=Some(acceptance.clone());stored.receipt=Some(receipt.clone());stored.staged=true;
        retire(&mut f,&capture,19);connect(&mut f,&capture,20);
        let again=control(&mut f,&capture,20,json!({"kind":"capture","binding":binding})).unwrap();
        let rebound=captured(&f,&handle);
        assert_eq!(again["task_handle"],first["task_handle"]);
        assert_eq!(rebound.descriptor,original.descriptor);assert_eq!(rebound.context,original.context);
        assert_eq!(rebound.enqueue,original.enqueue);assert_eq!(rebound.destination,original.destination);
        assert_eq!(rebound.acceptance,Some(acceptance));assert_eq!(rebound.receipt,Some(receipt));
        assert!(rebound.staged && rebound.prepared.is_none());assert_eq!(rebound.epoch,20);
        let endpoint=&f.native.host.appearance_control.as_ref().unwrap().endpoint.as_ref().unwrap().data;
        assert!(Arc::ptr_eq(&rebound.endpoint,endpoint));assert!(!Arc::ptr_eq(&rebound.endpoint,&original.endpoint));
        assert_eq!(control(&mut f,&capture,19,json!({"kind":"prepare","task_handle":handle,"action":query})).unwrap_err(),"workspace.scope_changed");
        control(&mut f,&capture,20,json!({"kind":"prepare","task_handle":handle,"action":query})).unwrap();
    }

    #[test]
    fn running_is_released_only_by_its_own_binary_completion() {
        let (mut f,capture)=fixture();let binding=download(&f);
        let first=control(&mut f,&capture,19,json!({"kind":"capture","binding":binding})).unwrap();
        let handle=first["task_handle"].as_str().unwrap().to_owned();
        // The real begin/end boundary is exercised without running TLS/H2.
        let old_request=request(&f,&capture,19,json!({"kind":"binary","task_handle":handle}));
        let old_run=f.native.host.conversation_media_begin_binary(&old_request,&handle).unwrap();
        retire(&mut f,&capture,19);connect(&mut f,&capture,20);
        assert_eq!(control(&mut f,&capture,20,json!({"kind":"capture","binding":binding})).unwrap_err(),"transfer.effect_uncertain");
        assert!(captured(&f,&handle).running);
        assert_eq!(f.native.host.conversation_media_end_binary(&old_request,&handle,&old_run,Err("workspace.scope_changed".into())).unwrap_err(),"workspace.scope_changed");
        assert!(!captured(&f,&handle).running);assert!(!captured(&f,&handle).staged);
        control(&mut f,&capture,20,json!({"kind":"capture","binding":binding})).unwrap();
        let new_request=request(&f,&capture,20,json!({"kind":"binary","task_handle":handle}));
        let new_run=f.native.host.conversation_media_begin_binary(&new_request,&handle).unwrap();
        assert!(f.native.host.conversation_media_end_binary(&old_request,&handle,&old_run,Err("workspace.scope_changed".into())).is_err());
        assert!(captured(&f,&handle).running,"a late old endpoint cannot clear the later run");
        assert_eq!(f.native.host.conversation_media_end_binary(&new_request,&handle,&new_run,Err("transfer.source_unavailable".into())).unwrap_err(),"transfer.source_unavailable");
        assert!(!captured(&f,&handle).running);
    }

    #[test]
    fn existing_upload_rebind_does_not_reopen_its_original_snapshot() {
        let (mut f,capture)=fixture();let bytes=b"GIF89a";
        let root=f.native.host.authenticated().unwrap().profile.paths().identity_directory().join("mobile_runtime").join("documents").join("deliveries");
        fs::create_dir_all(&root).unwrap();
        let media=ConversationMediaRefV1 {version:1,media_id:"a".repeat(32),sha256:crate::conversation_media_client::digest(bytes),
            byte_length:bytes.len() as u64,mime_type:"image/gif".into(),width:1,height:1,animated:true};
        let path=root.join(format!("sticker-{}.bin",media.sha256));fs::write(&path,bytes).unwrap();
        let binding=ConversationMediaTransferBindingV1::Upload {binding:ConversationMediaUploadBindingV1 {version:1,
            scope:PdiRelayScopeV1::Personal {workspace_id:f.session.workspace_id.clone()},conversation_id:"b".repeat(32),
            publication:ConversationMediaPublicationV1::Human {mutation_id:"c".repeat(32)},media_ref:media}};
        let first=control(&mut f,&capture,19,json!({"kind":"capture","binding":binding})).unwrap();
        let handle=first["task_handle"].as_str().unwrap().to_owned();let original=captured(&f,&handle);
        let finish=TransferManagementRequest::FinishUpload {identity:original.descriptor.identity.clone(),expected_revision:1};
        control(&mut f,&capture,19,json!({"kind":"prepare","task_handle":handle,"action":finish})).unwrap();
        fs::remove_file(path).unwrap();retire(&mut f,&capture,19);connect(&mut f,&capture,20);
        let again=control(&mut f,&capture,20,json!({"kind":"capture","binding":binding})).unwrap();
        let rebound=captured(&f,&handle);
        assert_eq!(again["task_handle"],first["task_handle"]);assert_eq!(rebound.descriptor,original.descriptor);
        assert_eq!(rebound.context,original.context);assert!(rebound.finish_started && rebound.prepared.is_none());
        assert!(Arc::ptr_eq(rebound.bytes.as_ref().unwrap(),original.bytes.as_ref().unwrap()));
        assert_eq!(control(&mut f,&capture,20,json!({"kind":"prepare","task_handle":handle,"action":finish})).unwrap_err(),"transfer.effect_uncertain");
        let query=TransferManagementRequest::Query {identity:original.descriptor.identity.clone()};
        control(&mut f,&capture,20,json!({"kind":"prepare","task_handle":handle,"action":query})).unwrap();
        assert_eq!(control(&mut f,&capture,20,json!({"kind":"capture","binding":binding,"local_path":"not-an-owned-source"})).unwrap_err(),"workspace.media_transfer_invalid");
        let mut different=binding;
        if let ConversationMediaTransferBindingV1::Upload {binding}=&mut different {binding.publication=ConversationMediaPublicationV1::Human {mutation_id:"e".repeat(32)};}
        assert_eq!(control(&mut f,&capture,20,json!({"kind":"capture","binding":different})).unwrap_err(),"transfer.source_unavailable");
    }
}

impl ControlFixture {
    fn new(proved: bool) -> Self {
        Self::new_inner(proved, false)
    }
    fn new_inner(proved: bool, real_tls: bool) -> Self {
        let mut native=Fixture::new();let snapshot=native.ready();
        let (mut invitation,remote)=workspace_peer(&native);
        if real_tls {
            let tls=yichen_interconnect::generate_tls_identity(remote.license().device_id().as_str()).unwrap();
            invitation.claims.tls_certificate_der_base64=workspace_proof::encode_base64url(tls.certificate_der());
            invitation.claims.tls_certificate_sha256=tls.fingerprint().as_str().into();
            invitation.host_device_signature=hex(remote.sign_device(&SignatureDomain::new("workspace.deviceinvite").unwrap(),
                &serde_json::to_vec(&invitation.claims).unwrap()).as_bytes());
        }
        let original_invitation=serde_json::to_value(&invitation).unwrap();
        let peer=native.host.dispatch(Request::WorkspaceVerifyPeer {current:workspace_current(&snapshot),peer:workspace_input(invitation)},None).unwrap();
        let handle=peer["peer_handle"].as_str().unwrap().to_owned();let now=now_ms().unwrap();
        let version=workspace_proof::Version {major:0,minor:1};
        let trace=workspace_proof::Trace {trace_id:"1".repeat(32),span_id:"2".repeat(16),parent_span_id:None};
        let hello=workspace_proof::Hello {protocol_support:workspace_proof::Support {minimum:version,current:version},trace:trace.clone(),
            handshake_id:"appearance-native-handshake".into(),target_workspace_id:"source-workspace".into(),
            person_id:snapshot["formal_person_id"].as_str().unwrap().into(),device_id:snapshot["device_id"].as_str().unwrap().into(),
            intent:"trusted_device_authentication".into(),requested_capabilities:workspace_proof::CAPABILITIES_V3.iter().map(|v|v.to_string()).collect(),
            client_nonce:"3".repeat(64),client_time_unix_ms:now};
        let credential=native.host.dispatch(Request::WorkspacePublicCredential {current:workspace_current(&snapshot),peer_handle:Some(handle.clone()),
            hello:Some(hello.clone()),client_version:Some(workspace_proof::CLIENT_VERSION_V3.into())},None).unwrap();
        if proved {
            let challenge=workspace_proof::Challenge {protocol_version:version,trace,handshake_id:hello.handshake_id.clone(),challenge_id:"appearance-native-challenge".into(),
                server_id:remote.license().device_id().as_str().into(),workspace_id:"source-workspace".into(),server_nonce:"4".repeat(64),issued_at_unix_ms:now-100,expires_at_unix_ms:now+60_000};
            native.host.dispatch(Request::WorkspaceChallengeProof {current:workspace_current(&snapshot),peer_handle:handle.clone(),hello,challenge},None).unwrap();
        }
        let credential=format!("{:x}",Sha256::digest(serde_json::to_vec(&credential["client_credential"]["claims"]).unwrap()));
        // Capture checks the original native typed-claims digest, not Value key order.
        let credential=if proved { native.host.workspace_peers[&handle].session_contract(native.host.generation,&handle).unwrap()["credential_binding"].as_str().unwrap().to_owned() } else {credential};
        let session=RemoteAuthenticatedSession {schema_version:1,session_id:"private-successful-appearance-session".into(),kind:RemoteAuthenticatedSessionKind::TrustedDevice,
            server_id:None,workspace_id:"source-workspace".into(),person_id:snapshot["formal_person_id"].as_str().unwrap().into(),
            device_id:snapshot["device_id"].as_str().unwrap().into(),member_id:None,granted_capabilities:workspace_proof::CAPABILITIES_V3.iter().map(|v|v.to_string()).collect(),
            policy_generation:17,created_at_unix_ms:now-100,idle_expires_at_unix_ms:now+900_000,expires_at_unix_ms:now+3_600_000};
        Self {native,handle,credential,session,now,invitation:original_invitation}
    }
    fn capture(&self) -> std::result::Result<CapturedAppearanceSession,&'static str> {
        let s=self.native.host.authenticated().unwrap();
        CapturedAppearanceSession::capture_after_private_pdi_success(NativeAppearanceScope {
            generation:self.native.host.generation,auth_session_id:&s.session_id,identity:s.root_identity.identity(),device:s.device.license(),
            profile:&s.profile,peer_handle:&self.handle,peer:&self.native.host.workspace_peers[&self.handle],
        },&self.session,&self.credential,self.now)
    }
    fn binding(&self) -> PersonalAppearanceTransferBinding {
        let s=self.native.host.authenticated().unwrap();
        PersonalAppearanceTransferBinding {
            host_source_ref:yichen_contracts::PdiHostSourceRefV1 {person_id:self.session.person_id.clone(),
                device_id:self.native.host.workspace_peers[&self.handle].license.device_id().as_str().into(),source_workspace_id:self.session.workspace_id.clone()},
            source_ref:yichen_contracts::PdiSoftwareSourceRefV1 {person_id:self.session.person_id.clone(),device_id:self.session.device_id.clone(),
                source_workspace_id:s.profile.personal_workspace_id().into(),software_id:"beichen".into()},
            content_version:"b".repeat(64),asset:PersonalAppearanceTransferAsset {asset_id:"a".repeat(32),sha256:"a".repeat(64),byte_length:100,mime_type:"image/png".into()},
        }
    }
    fn enqueue(&self, binding:&PersonalAppearanceTransferBinding) -> TransferEnqueueRequest {
        TransferEnqueueRequest {operation_id:"appearance-original-operation".into(),chunk_bytes:65_536,
            resource:TransferResourceRequest::PersonalAppearanceUpload {source_ref:binding.source_ref.clone(),content_version:binding.content_version.clone(),
                asset_id:binding.asset.asset_id.clone(),source:binding.object().unwrap()}}
    }
}

#[test]
fn appearance_transfer_capture_requires_original_proved_peer_and_exact_private_session() {
    let unproved=ControlFixture::new(false);
    assert_eq!(unproved.capture().unwrap_err(),"workspace.session_contract_unproven");
    let mut f=ControlFixture::new(true);let original=f.capture().unwrap();
    for field in ["workspace","person","device","caps","policy"] {
        let prior=f.session.clone();
        match field {"workspace"=>f.session.workspace_id="foreign".into(),"person"=>f.session.person_id="f".repeat(64),
            "device"=>f.session.device_id="f".repeat(32),"caps"=>f.session.granted_capabilities=workspace_proof::CAPABILITIES.iter().map(|v|v.to_string()).collect(),
            _=>f.session.policy_generation=0}
        assert!(f.capture().is_err(),"{field}");f.session=prior;
    }
    f.credential="e".repeat(64);assert_eq!(f.capture().unwrap_err(),"workspace.incompatible");
    assert_eq!(original.clone(),original);
}

#[test]
fn appearance_transfer_original_envelope_effect_fingerprint_and_wire_key() {
    let f=ControlFixture::new(true);let session=f.capture().unwrap();let binding=f.binding();let enqueue=f.enqueue(&binding);
    let task=session.capture_task(binding.clone(),enqueue.clone(),f.now).unwrap();
    let id=task.descriptor().identity.clone();
    let actions=vec![Action::Enqueue {request:enqueue},Action::Query {identity:id.clone()},Action::Queue {after_sequence:0,limit:40},
        Action::VerifiedRanges {identity:id.clone(),expected_revision:1,after_offset:None,limit:40},
        Action::RenewTicket {identity:id.clone()},Action::Pause {identity:id.clone(),expected_revision:1},
        Action::Resume {identity:id.clone(),expected_revision:1},Action::Cancel {identity:id.clone(),expected_revision:1},
        Action::FinishUpload {identity:id,expected_revision:1}];
    for action in actions {
        let (effect,key)=yichen_interconnect::client::transfer_effect_and_key(&action);
        let prepared=task.prepare(&session,action.clone(),f.now).unwrap();let request=prepared.request();
        assert_eq!(request.operation,"pdi.appearance.transfer");assert_eq!(request.workspace_id,f.session.workspace_id);
        assert_eq!(request.effect,effect);assert_eq!(request.payload,serde_json::to_value(&action).unwrap());
        assert_eq!(request.scope,yichen_contracts::RemoteRequestScope::Session {session_id:f.session.session_id.clone()});
        match (&request.idempotency,key) {
            (Some(actual),Some(key))=>{assert_eq!(effect,RemoteRequestEffect::Mutation);
                assert_eq!(actual.key,yichen_contracts::transfer_operation_wire_key(key).unwrap());
                assert_eq!(actual.request_fingerprint,format!("{:x}",Sha256::digest(serde_json::to_vec(&request.payload).unwrap())));
                assert_eq!(actual.scope,"pdi.appearance.transfer");},
            (None,None)=>assert_eq!(effect,RemoteRequestEffect::ReadOnly),_=>panic!("original idempotency mapping"),
        }
    }
    let expected_source=PersonalAppearanceTransferBinding::source_namespace(&binding.host_source_ref,&binding.source_ref).unwrap();
    assert_eq!(task.descriptor().identity.source_id,expected_source);
    assert_ne!(task.descriptor().identity.source_id,f.session.workspace_id);
    assert_eq!(task.descriptor().sink.version,binding.asset.sha256);
    assert_eq!(task.descriptor().sink.binding_generation,1);
}

#[test]
fn appearance_transfer_strict_response_uses_frozen_native_context_not_response_values() {
    let f=ControlFixture::new(true);let captured=f.capture().unwrap();let binding=f.binding();let enqueue=f.enqueue(&binding);
    let task=captured.capture_task(binding.clone(),enqueue.clone(),f.now).unwrap();
    let prepared=task.prepare(&captured,Action::Enqueue {request:enqueue},f.now).unwrap();
    let context=serde_json::json!({"source_id":task.descriptor().identity.source_id,"actor":{"kind":"trusted_device","owner_id":f.session.person_id,"device_id":f.session.device_id},
        "session_binding":f.session.session_id,"connection_epoch":f.session.policy_generation});
    let response=serde_json::json!({"result":"ticket","binding":{"descriptor":task.descriptor(),"context":context,"expires_at_unix_ms":f.now+60_000},
        "ticket":{"ticket_id":"original-ticket","bearer":"c".repeat(64),"expires_at_unix_ms":f.now+30_000}});
    // Enqueue requires Enqueued or Task, never a Ticket. Query Task shape is
    // checked separately below; the wrong-result vector must remain rejected.
    assert!(prepared.decode(&captured,response.clone(),f.now).is_err());
    let renew=task.prepare(&captured,Action::RenewTicket {identity:task.descriptor().identity.clone()},f.now).unwrap();
    let mut response=response;
    assert!(renew.decode(&captured,response.clone(),f.now).is_ok());
    for field in ["epoch","session","actor","hash","foreign","extra"] {
        let mut bad=response.clone();
        match field {"epoch"=>bad["binding"]["context"]["connection_epoch"]=json!(f.session.policy_generation+1),
            "session"=>bad["binding"]["context"]["session_binding"]=json!("foreign-session"),
            "actor"=>bad["binding"]["context"]["actor"]["device_id"]=json!("f".repeat(32)),
            "hash"=>bad["binding"]["descriptor"]["sink"]["version"]=json!("f".repeat(64)),
            "foreign"=>bad["binding"]["descriptor"]["identity"]["source_id"]=json!("foreign-source"),
            _=>bad["binding"]["context"]["owner"]=json!(true)}
        assert!(renew.decode(&captured,bad,f.now).is_err(),"{field}");
    }
    response["ticket"]["expires_at_unix_ms"]=json!(f.now);
    assert!(renew.decode(&captured,response,f.now).is_err());
}

#[test]
fn appearance_transfer_fences_generation_private_session_queue_and_foreign_actions() {
    let mut f=ControlFixture::new(true);let captured=f.capture().unwrap();let binding=f.binding();let enqueue=f.enqueue(&binding);
    let task=captured.capture_task(binding.clone(),enqueue.clone(),f.now).unwrap();
    let mut wrong=task.descriptor().identity.clone();wrong.transfer_id="foreign-task".into();
    assert!(task.prepare(&captured,Action::Query {identity:wrong},f.now).is_err());
    let mut legacy=enqueue;legacy.resource=TransferResourceRequest::AppearanceUpload {version:binding.content_version.clone(),asset_id:binding.asset.asset_id.clone(),source:binding.object().unwrap()};
    assert!(task.prepare(&captured,Action::Enqueue {request:legacy},f.now).is_err());
    let mut foreign=binding.clone();foreign.host_source_ref.source_workspace_id="foreign-host".into();
    assert!(captured.capture_task(foreign.clone(),f.enqueue(&foreign),f.now).is_err());
    let mut other_source=binding.clone();other_source.source_ref.source_workspace_id="other-source-workspace".into();
    assert!(captured.capture_task(other_source.clone(),f.enqueue(&other_source),f.now).is_err());
    let download=TransferEnqueueRequest {operation_id:"original-other-source-download".into(),chunk_bytes:65_536,
        resource:TransferResourceRequest::PersonalAppearanceDownload {source_ref:other_source.source_ref.clone(),
            content_version:other_source.content_version.clone(),asset_id:other_source.asset.asset_id.clone(),
            receiver:yichen_contracts::TransferReceiverIntent {preparation_id:"native-prepare".into(),device_id:f.session.device_id.clone(),
                storage_owner:"native-source-cache".into(),destination:other_source.object().unwrap()}}};
    let other_task=captured.capture_task(other_source,download,f.now).unwrap();
    assert!(other_task.prepare(&captured,Action::Queue {after_sequence:0,limit:40},f.now).is_err());
    f.session.policy_generation+=1;let different=f.capture().unwrap();
    assert!(task.prepare(&different,Action::Query {identity:task.descriptor().identity.clone()},f.now).is_err());
    assert!(task.prepare(&captured,Action::Query {identity:task.descriptor().identity.clone()},f.session.idle_expires_at_unix_ms).is_err());
    f.native.host.generation+=1;let newer=f.capture().unwrap();
    assert!(task.prepare(&newer,Action::Queue {after_sequence:0,limit:40},f.now).is_err());
}

#[path = "appearance_control_facade_tests.rs"]
mod facade_tests;

#[path = "appearance_upload_host_tests.rs"]
mod upload_tests;

#[path = "appearance_upload_abi_tests.rs"]
mod upload_abi_tests;

#[path = "appearance_publication_host_tests.rs"]
mod publication_tests;
