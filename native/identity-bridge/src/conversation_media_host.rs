//! Reuse the original private PDI capture and its retirement/epoch fences.
use super::*;
use crate::conversation_media_client::{Request as MediaRequest,Command,PersonalSelectedImage,Task};
use yichen_contracts::*;
use yichen_contracts::TransferManagementRequest as Action;

impl Host {
    fn media_current(&mut self,request:&MediaRequest)->Result<(CapturedAppearanceSession,Arc<crate::appearance_upload::EndpointData>,PathBuf)> {
        self.refresh_resumed_session()?;
        let session=self.authorize_appearance_capture(&request.current,&request.owner_session_handle,&request.session_capture_handle,now_ms()?)?;
        let slot=self.appearance_slot(&request.owner_session_handle,&request.session_capture_handle)?;
        let endpoint=slot.endpoint.as_ref().ok_or("workspace.appearance_transport_stale")?;
        if slot.transport_epoch!=Some(request.transport_epoch) || endpoint.data.epoch!=request.transport_epoch {return Err("workspace.scope_changed".into());}
        endpoint.check_peer(self.workspace_peers.get(session.peer_handle()).ok_or("workspace.peer_handle_stale")?)?;
        let root=self.authenticated()?.profile.paths().identity_directory().join("mobile_runtime");
        Ok((session,endpoint.data.clone(),root))
    }
    pub(crate) fn conversation_media_check(&mut self,request:&MediaRequest,task:&Task)->Result<()> {
        let (current,endpoint,_)=self.media_current(request)?;
        task.session.require_same_current(&current,now_ms()?).map_err(str::to_owned)?;
        if task.epoch!=request.transport_epoch || !Arc::ptr_eq(&task.endpoint,&endpoint) {return Err("workspace.scope_changed".into());}
        Ok(())
    }
    fn media_task(&self,request:&MediaRequest,handle:&str)->Result<&Task> {
        self.appearance_slot(&request.owner_session_handle,&request.session_capture_handle)?.media.get(handle).ok_or_else(||"workspace.media_transfer_stale".into())
    }
    pub(crate) fn conversation_media_control(&mut self,request:&MediaRequest)->Result<Value> {
        let (session,endpoint,root)=self.media_current(request)?;
        match &request.command {
            Command::Capture {binding,local_path,retain_for_run,selected_image_fingerprint}=>{
                let (context,handle)=Task::capture_identity(&session,binding,local_path.as_deref())?;
                let personal_image=selected_image_fingerprint.as_deref()
                    .map(|fingerprint|PersonalSelectedImage::checked(&request.current,&session,binding,fingerprint,&root)).transpose()?;
                let slot=self.appearance_control.as_mut().expect("authorized capture");
                if let Some(existing)=slot.media.get_mut(&handle) {
                    if existing.binding!=*binding || existing.context!=context || existing.personal_image!=personal_image {return Err("transfer.conflict".into());}
                    existing.session.require_same_current(&session,now_ms()?).map_err(str::to_owned)?;
                    if existing.running {return Err("transfer.effect_uncertain".into());}
                    existing.epoch=request.transport_epoch;existing.endpoint=endpoint;
                    existing.retain_for_run|=*retain_for_run;
                    if *retain_for_run && existing.descriptor.direction==TransferDirection::Download && existing.destination.is_file() {
                        let path=existing.destination.strip_prefix(root.join("documents")).map_err(|_|"workspace.media_source_invalid")?.to_string_lossy().replace('\\',"/");
                        let previous=crate::conversation_media_client::download_lease(binding,&existing.enqueue.operation_id,false);
                        let next=crate::conversation_media_client::download_lease(binding,&existing.enqueue.operation_id,true);
                        crate::media_payload_cache::request(&root.join("documents"),crate::media_payload_cache::Command::Bind {path,lease:previous,next_lease:next.clone(),scope:crate::conversation_media_client::cache_scope(binding)})?;
                        crate::conversation_media_client::cache_reserve(&root.join("documents"),&existing.destination,binding,&next)?;
                        crate::conversation_media_client::cache_commit(&root.join("documents"),&existing.destination,&next)?;
                    }
                    // A lost request is not replay permission. The original task
                    // may only be queried, using its same canonical identity.
                    existing.prepared=None;
                    return Ok(json!({"task_handle":handle,"enqueue":existing.enqueue,"descriptor":existing.descriptor,"existing":true,"finish_started":existing.finish_started}));
                }
                let mut task=Task::new(session,endpoint,request.transport_epoch,binding.clone(),local_path.clone(),&root,personal_image)?;
                task.retain_for_run=*retain_for_run;
                if *retain_for_run && task.descriptor.direction==TransferDirection::Download && task.destination.is_file() {
                    let lease=crate::conversation_media_client::download_lease(binding,&task.enqueue.operation_id,true);
                    crate::conversation_media_client::cache_reserve(&root.join("documents"),&task.destination,binding,&lease)?;
                    crate::conversation_media_client::cache_commit(&root.join("documents"),&task.destination,&lease)?;
                }
                slot.media.retain(|_,task|task.receipt.is_none());
                if slot.media.len()>=4 {return Err("workspace.media_transfer_capacity".into());}
                let result=json!({"task_handle":handle,"enqueue":task.enqueue,"descriptor":task.descriptor,"existing":false,"finish_started":false});
                slot.media.insert(handle,task);Ok(result)
            }
            Command::Prepare {task_handle,action}=>{
                let mut task=self.media_task(request,task_handle)?.clone();self.conversation_media_check(request,&task)?;
                let result=task.prepare(action.clone())?;
                self.appearance_control.as_mut().expect("authorized capture").media.insert(task_handle.clone(),task);Ok(result)
            }
            Command::Decode {task_handle,prepared_handle,response_data}=>{
                let mut task=self.media_task(request,task_handle)?.clone();self.conversation_media_check(request,&task)?;
                let queried=matches!(task.prepared.as_ref(),Some((_,Action::Query {..})));
                let response=task.decode(prepared_handle,response_data.clone())?;
                let recovering_commit=queried && matches!(&response,TransferManagementResponse::Task {task,acceptance:Some(_),..}
                    if matches!(task.state,UnifiedTransferState::Committing|UnifiedTransferState::Completed));
                let confirmed_download=matches!(&response,TransferManagementResponse::Task {task,receipt:Some(_),..}
                    if task.state==UnifiedTransferState::Completed && task.direction==TransferDirection::Download);
                if confirmed_download && std::fs::symlink_metadata(&task.destination).is_err_and(|error|error.kind()==std::io::ErrorKind::NotFound) {
                    return Err(crate::media_payload_cache::EXPIRED.into());
                }
                if task.descriptor.direction==TransferDirection::Download && (task.receipt.is_some() || recovering_commit) {
                    crate::conversation_media_client::selected_blob_snapshot(&task.destination,&root.join("documents").join("deliveries"),task.binding.blob_ref())?;
                    if recovering_commit {task.staged=true;}
                }
                if task.receipt.is_some() && task.descriptor.direction==TransferDirection::Download && !task.retain_for_run {
                    crate::conversation_media_client::cache_settle(&root.join("documents"),&crate::conversation_media_client::download_lease(&task.binding,&task.enqueue.operation_id,false))?;
                }
                let result=json!({"response":response,"completed":task.receipt.is_some(),
                    "local_path":if task.receipt.is_some() && task.descriptor.direction==TransferDirection::Download {Some(task.destination.to_string_lossy())} else {None}});
                self.appearance_control.as_mut().expect("authorized capture").media.insert(task_handle.clone(),task);Ok(result)
            }
            Command::DownloadCommit {task_handle}=>{
                let task=self.media_task(request,task_handle)?.clone();self.conversation_media_check(request,&task)?;
                if !task.staged || task.descriptor.direction!=TransferDirection::Download {return Err("workspace.media_transfer_not_ready".into());}
                let device=&self.authenticated()?.device;
                let action=if let Some(acceptance)=&task.acceptance {
                    let original=&acceptance.claims;
                    let receipt=TransferCommitReceipt {identity:original.descriptor.identity.clone(),status:TransferCommitStatus::Committed,object:original.descriptor.sink.clone(),
                        storage_owner:original.receiver.storage_owner.clone(),actor:original.context.actor.clone(),size_bytes:original.descriptor.total_bytes,
                        sha256:original.sha256.clone(),receipt_id:original.descriptor.identity.idempotency_key[..32].to_owned()};
                    Action::ReceiverReceipt {proof:yichen_interconnect::sign_transfer_receiver_receipt(device,TransferReceiverReceiptClaims {
                        protocol_version:1,acceptance:acceptance.clone(),receipt}).map_err(|_|"workspace.media_transfer_invalid")?}
                } else {
                    let receiver=match &task.enqueue.resource {TransferResourceRequest::ConversationMediaDownload {receiver,..}|TransferResourceRequest::ConversationFileDownload {receiver,..}=>receiver.clone(),_=>return Err("workspace.media_transfer_invalid".into())};
                    Action::PrepareReceiverCommit {proof:yichen_interconnect::sign_transfer_received_stream(device,TransferReceivedStreamClaims {
                        protocol_version:1,descriptor:task.descriptor.clone(),context:task.context.clone(),ticket_id:task.ticket.as_ref().ok_or("workspace.media_transfer_not_ready")?.ticket_id.clone(),
                        receiver,sha256:task.binding.blob_ref().sha256().to_owned()}).map_err(|_|"workspace.media_transfer_invalid")?}
                };
                Ok(json!({"action":action}))
            }
            _=>Err("workspace.media_transfer_invalid".into()),
        }
    }
    pub(crate) fn conversation_media_begin_binary(&mut self,request:&MediaRequest,handle:&str)->Result<Task> {
        let mut task=self.media_task(request,handle)?.clone();self.conversation_media_check(request,&task)?;
        if task.running || task.prepared.is_some() {return Err("transfer.effect_uncertain".into());}
        task.running=true;self.appearance_control.as_mut().expect("authorized capture").media.insert(handle.to_owned(),task.clone());Ok(task)
    }
    pub(crate) fn conversation_media_end_binary(&mut self,request:&MediaRequest,handle:&str,task:&Task,result:Result<Value>)->Result<Value> {
        let checked=self.conversation_media_check(request,task);
        if let Some(slot)=self.appearance_control.as_mut().filter(|slot|
            slot.owner_session_handle==request.owner_session_handle && slot.session_capture_handle==request.session_capture_handle) {
            if let Some(current)=slot.media.get_mut(handle) {
                if current.running && task.running && current.descriptor==task.descriptor && current.epoch==task.epoch
                    && Arc::ptr_eq(&current.endpoint,&task.endpoint) {
                    // Retiring a socket invalidates its result, not its own running guard.
                    current.running=false;
                    checked?;current.staged=result.is_ok();return result;
                }
                checked?;return Err("transfer.effect_uncertain".into());
            }
        }
        checked?;Err("workspace.media_transfer_stale".into())
    }
}
