//! Message-owned downloads through the original member owner/control pool/h2.
use super::*;
use std::path::Path;
use yichen_contracts::{TransferManagementRequest as Action,TransferManagementResponse as Response};
use yichen_interconnect::binary_data::{BinaryDataClient,BinaryDataLimits,BinaryRangeRequest};
use yichen_transfer::client::UploadCursor;
use yichen_transfer::core::{CoreError,CoreLimits,SourceSnapshot,TransferSource};

fn decode_media_response(data:Value,action:&Action,binding:&ConversationMediaTransferBindingV1,
    descriptor:&UnifiedTransferDescriptor,identity_context:&AuthenticatedTransferContext,now:u64)
    ->Result<(Response,AuthenticatedTransferContext)> {
    let response:Response=serde_json::from_value(data).map_err(|_|"remote.response_invalid")?;
    let issued=match &response {
        Response::Enqueued {binding:grant,..}|Response::Ticket {binding:grant,..}=>Some((&grant.descriptor,&grant.context)),
        _=>None,
    };
    let context=if let Some((issued_descriptor,issued_context))=issued {
        if issued_descriptor!=descriptor || issued_context.source_id!=identity_context.source_id
            || issued_context.actor!=identity_context.actor || issued_context.session_binding!=identity_context.session_binding {
            return Err("remote.response_binding_invalid");
        }
        // Tickets bind this connection; a queried acceptance keeps its original context.
        issued_context.clone()
    } else {
        identity_context.clone()
    };
    let expected=ConversationMediaTransferExpectation {context:context.clone(),binding:binding.clone(),descriptor:descriptor.clone()};
    validate_conversation_media_transfer_response(&response,action,&expected,now)?;
    Ok((response,context))
}

struct Media<'a> {owner:&'a Owner,snapshot:AuthSnapshot,deadline:Instant,endpoint:Option<std::net::SocketAddr>,
    descriptor:UnifiedTransferDescriptor,context:AuthenticatedTransferContext,binding:ConversationMediaTransferBindingV1}
impl Media<'_> {
    fn check(&self)->Result<()> {
        if Instant::now()>=self.deadline {return Err("transfer.effect_uncertain");}
        require_snapshot(self.owner,&self.snapshot)
    }
    fn manage(&mut self,action:&Action)->std::result::Result<Response,ClientError> {
        self.check()?;
        let request=transfer_request(&self.snapshot.session.workspace_id,&self.snapshot.session.session_id,action,unix_time_ms()?)?;
        let mut lease=control_lease(self.owner,&self.snapshot,ControlLane::LegacyResource,self.deadline)?;
        let wire=exchange(&mut lease,RemoteWireRequest::Session {request:Box::new(request.clone())})?;
        self.check()?;
        let data=session_response(&request,wire)?;
        let (response,context)=decode_media_response(data,action,&self.binding,&self.descriptor,&self.context,unix_time_ms()?)?;
        self.check()?;self.context=context;self.endpoint=Some(lease.peer_addr());lease.finish_success();Ok(response)
    }
    fn bytes(&self,ticket:&TransferTaskTicket)->Result<Vec<u8>> {
        self.check()?;
        let endpoint=self.endpoint.ok_or("remote.connection_failed")?;
        let pinned=pin_for_state(&self.snapshot.state)?;
        let runtime=tokio::runtime::Builder::new_current_thread().enable_all().build().map_err(|_|"transfer.source_unavailable")?;
        let remaining=ticket.expires_at_unix_ms.checked_sub(unix_time_ms()?).filter(|ms|*ms>0).ok_or("remote.session_expired")?;
        let deadline=tokio::time::Instant::now()+Duration::from_millis(remaining.min(45_000));
        runtime.block_on(async {
            self.check()?;
            let binary=tokio::time::timeout_at(deadline,BinaryDataClient::connect(endpoint,&pinned,BinaryDataLimits::default()))
                .await.map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.source_unavailable")?;
            let mut bytes=Vec::new();let mut offset=0;
            while offset<self.descriptor.total_bytes {
                self.check()?;
                let length=self.descriptor.chunk_length(offset).map_err(|_|INVALID)?;
                let range=BinaryRangeRequest {transfer_id:self.descriptor.identity.transfer_id.clone(),object:self.descriptor.source.clone(),
                    direction:TransferDirection::Download,offset,length};
                let chunk=tokio::time::timeout_at(deadline,binary.download(ticket.bearer.expose(),&range)).await
                    .map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.source_unavailable")?;
                if chunk.bytes.len()!=length as usize || crate::conversation_media_client::digest(&chunk.bytes)!=chunk.sha256 {return Err("transfer.integrity");}
                bytes.extend_from_slice(&chunk.bytes);offset+=u64::from(length);self.check()?;
            }
            if crate::conversation_media_client::digest(&bytes)!=self.binding.blob_ref().sha256() {return Err("transfer.integrity");}
            self.check()?;Ok(bytes)
        })
    }
    fn upload_bytes(&self,ticket:&TransferTaskTicket,bytes:&[u8],pages:Vec<TransferVerifiedRangesPage>)->Result<()> {
        self.check()?;
        let endpoint=self.endpoint.ok_or("remote.connection_failed")?;
        let pinned=pin_for_state(&self.snapshot.state)?;
        let runtime=tokio::runtime::Builder::new_current_thread().enable_all().build().map_err(|_|"transfer.source_unavailable")?;
        let remaining=ticket.expires_at_unix_ms.checked_sub(unix_time_ms()?).filter(|ms|*ms>0).ok_or("remote.session_expired")?;
        let deadline=tokio::time::Instant::now()+Duration::from_millis(remaining.min(45_000));
        runtime.block_on(async {
            self.check()?;
            let binary=tokio::time::timeout_at(deadline,BinaryDataClient::connect(endpoint,&pinned,BinaryDataLimits::default()))
                .await.map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.source_unavailable")?;
            let revision=pages.first().ok_or(INVALID)?.revision;
            let mut pages=pages.into_iter();
            let mut cursor=UploadCursor::from_verified_pages(&self.descriptor,revision,CoreLimits::default(),|_|pages.next().ok_or(CoreError::InvalidContract)).map_err(|_|INVALID)?;
            let mut source=UploadBytes {bytes,descriptor:&self.descriptor};
            while let Some(chunk)=cursor.read_next(&mut source).map_err(|_|"transfer.integrity")? {
                self.check()?;
                if !chunk.already_verified {
                    let range=BinaryRangeRequest {transfer_id:self.descriptor.identity.transfer_id.clone(),object:self.descriptor.sink.clone(),direction:TransferDirection::Upload,
                        offset:chunk.offset,length:chunk.bytes.len() as u32};
                    let digest=tokio::time::timeout_at(deadline,binary.upload(ticket.bearer.expose(),&range,&chunk.bytes,&chunk.sha256)).await
                        .map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.effect_uncertain")?;
                    if digest!=chunk.sha256 {return Err("transfer.integrity");}
                }
                self.check()?;
            }
            if cursor.completed_sha256().map_err(|_|"transfer.integrity")?!=self.binding.blob_ref().sha256() {return Err("transfer.integrity");}
            self.check()
        })
    }
}

struct UploadBytes<'a> {bytes:&'a [u8],descriptor:&'a UnifiedTransferDescriptor}
impl TransferSource for UploadBytes<'_> {
    fn describe(&self)->std::result::Result<SourceSnapshot,CoreError> {Ok(SourceSnapshot {object:self.descriptor.source.clone(),total_bytes:self.descriptor.total_bytes})}
    fn read_chunk(&mut self,object:&TransferObjectRef,offset:u64,length:u32)->std::result::Result<Vec<u8>,CoreError> {
        if object!=&self.descriptor.source {return Err(CoreError::Conflict);}
        let start=usize::try_from(offset).map_err(|_|CoreError::InvalidContract)?;
        let end=start.checked_add(length as usize).ok_or(CoreError::InvalidContract)?;
        self.bytes.get(start..end).map(|bytes|bytes.to_vec()).ok_or(CoreError::Integrity)
    }
}

pub(super) fn upload(owner:&Owner,binding:ConversationMediaUploadBindingV1,selected_image:bool)->Result<Value> {
    upload_binding(owner,ConversationMediaTransferBindingV1::Upload {binding},selected_image)
}
pub(super) fn file_upload(owner:&Owner,binding:ConversationFileUploadBindingV1)->Result<Value> {
    upload_binding(owner,ConversationMediaTransferBindingV1::FileUpload {binding},false)
}
enum UploadSource<'a> {
    Human { selected_image: bool },
    GuestRun { run_id: &'a str, scope: &'a str },
}
fn upload_binding(owner:&Owner,media:ConversationMediaTransferBindingV1,selected_image:bool)->Result<Value> {
    media.validate().map_err(|_|INVALID)?;
    let human=match &media {
        ConversationMediaTransferBindingV1::Upload {binding}=>matches!(binding.publication,ConversationMediaPublicationV1::Human {..}),
        ConversationMediaTransferBindingV1::FileUpload {binding}=>matches!(binding.publication,ConversationMediaPublicationV1::Human {..}),
        _=>false,
    };
    if !human {return Err(INVALID);}
    let deadline=Instant::now()+Duration::from_secs(60);
    let snapshot=ensure_authentication(owner,deadline)?;
    upload_binding_at(owner,media,UploadSource::Human {selected_image},snapshot,deadline)
}

pub(super) fn upload_guest(owner:&Owner,binding:ConversationMediaUploadBindingV1,
    run_id:&str,scope:&str,snapshot:AuthSnapshot,deadline:Instant)->Result<()> {
    if !matches!(&binding.publication,ConversationMediaPublicationV1::GuestReply {source_workspace_id,..}
        if source_workspace_id==&owner.scope.personal_workspace_id) {return Err(INVALID);}
    upload_binding_at(owner,ConversationMediaTransferBindingV1::Upload {binding},
        UploadSource::GuestRun {run_id,scope},snapshot,deadline).map(|_|())
}

fn guest_png_snapshot(root:&Path, run_id:&str, scope:&str, reference:&ConversationMediaRefV1)
    ->std::result::Result<Arc<Vec<u8>>,String> {
    if reference.mime_type!="image/png" || reference.animated || reference.byte_length>8*1024*1024 {
        return Err("transfer.source_unavailable".into());
    }
    let name=format!("file-{}.bin",reference.sha256);
    crate::media_payload_cache::request(root.parent().ok_or(INVALID)?,
        crate::media_payload_cache::Command::RequireGuestRunImage {
            scope:scope.into(),run_id:run_id.into(),sha256:reference.sha256.clone(),size_bytes:reference.byte_length,
        })?;
    let bytes=crate::conversation_media_client::selected_snapshot(&root.join(name),root,reference)?;
    if bytes.len()<33 || &bytes[..16]!=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        || bytes[16..20]!=reference.width.to_be_bytes() || bytes[20..24]!=reference.height.to_be_bytes() {
        return Err("transfer.integrity".into());
    }
    Ok(bytes)
}

fn upload_binding_at(owner:&Owner,media:ConversationMediaTransferBindingV1,source:UploadSource<'_>,
    snapshot:AuthSnapshot,deadline:Instant)->Result<Value> {
    media.validate().map_err(|_|INVALID)?;
    require_snapshot(owner,&snapshot)?;
    let scope=media.scope();
    let session=&snapshot.session;
    if !matches!(scope,PdiRelayScopeV1::Server {server_id,workspace_id} if Some(server_id)==session.server_id.as_ref() && workspace_id==&session.workspace_id)
        || !session.granted_capabilities.iter().any(|cap|cap=="conversation.write") {return Err("remote.capability_forbidden");}
    let actor=TransferActor::ServerMember {member_id:session.member_id.clone().ok_or(STALE)?,device_id:owner.scope.device_id.clone()};
    let operation=match &media {
        ConversationMediaTransferBindingV1::Upload {binding}=>pdi_relay_canonical_sha256(&("android.conversation.media.upload.v1",&session.workspace_id,&actor,binding)),
        ConversationMediaTransferBindingV1::FileUpload {binding}=>pdi_relay_canonical_sha256(&("android.conversation.file.upload.v1",&session.workspace_id,&actor,binding)),
        _=>return Err(INVALID),
    }.map_err(|_|INVALID)?;
    let object=media.object().map_err(|_|INVALID)?;
    let descriptor=UnifiedTransferDescriptor {identity:canonical_transfer_identity(&session.workspace_id,&actor,&operation).map_err(|_|INVALID)?,
        direction:TransferDirection::Upload,source:object.clone(),sink:object.clone(),total_bytes:media.blob_ref().byte_length(),chunk_bytes:65_536,
        checksum_algorithm:TransferChecksumAlgorithm::Sha256,expected_sha256:Some(media.blob_ref().sha256().to_owned())};
    media.validate_task(&descriptor,&actor).map_err(|_|INVALID)?;
    let context=AuthenticatedTransferContext {source_id:session.workspace_id.clone(),actor,session_binding:session.session_id.clone(),connection_epoch:session.policy_generation};
    let root=crate::hosts().lock().map_err(|_|STALE)?.get_mut(&owner.host).ok_or(STALE)?.server_media_root(&owner.scope).map_err(|_|STALE)?;
    let (bytes,resource)=match (&media,source) {
        (ConversationMediaTransferBindingV1::Upload {binding},UploadSource::Human {selected_image:true}) => {
            let ConversationMediaPublicationV1::Human {mutation_id} = &binding.publication else {return Err(INVALID);};
            let reference=&binding.media_ref;
            let member=session.member_id.as_deref().ok_or(STALE)?;
            let server=session.server_id.as_deref().ok_or(STALE)?;
            let journal=format!("server:{server}:{}:{member}:{}:{}",session.workspace_id,session.person_id,session.device_id);
            let name=format!("image-{}.bin",reference.sha256);
            crate::media_payload_cache::request(root.parent().ok_or(INVALID)?,crate::media_payload_cache::Command::RequireServerImage {
                path:format!("deliveries/{name}"),journal,operation:mutation_id.clone(),media_id:reference.media_id.clone(),
                sha256:reference.sha256.clone(),size_bytes:reference.byte_length,
            }).map_err(|_|"transfer.source_unavailable")?;
            (crate::conversation_media_client::selected_snapshot(&root.join(name),&root,reference),
                TransferResourceRequest::ConversationMediaUpload {binding:binding.clone(),source:object})
        },
        (ConversationMediaTransferBindingV1::Upload {binding},UploadSource::Human {selected_image:false})=>(crate::conversation_media_client::human_snapshot(&root,&binding.media_ref),
            TransferResourceRequest::ConversationMediaUpload {binding:binding.clone(),source:object}),
        (ConversationMediaTransferBindingV1::FileUpload {binding},UploadSource::Human {selected_image:false})=>(crate::conversation_media_client::human_file_snapshot(&root,&binding.file_ref),
            TransferResourceRequest::ConversationFileUpload {binding:binding.clone(),source:object}),
        (ConversationMediaTransferBindingV1::Upload {binding},UploadSource::GuestRun {run_id,scope})=>(guest_png_snapshot(&root,run_id,scope,&binding.media_ref),
            TransferResourceRequest::ConversationMediaUpload {binding:binding.clone(),source:object}),
        _=>return Err(INVALID),
    };
    let bytes=bytes.map_err(|_|"transfer.source_unavailable")?;
    let mut port=Media {owner,snapshot,deadline,endpoint:None,descriptor,context,binding:media};
    let identity=port.descriptor.identity.clone();
    let mut response=match port.manage(&Action::Query {identity:identity.clone()}) {
        Ok(value)=>value,
        Err(ClientError::Remote(error)) if error.code=="transfer.request_not_found"=>port.manage(&Action::Enqueue {request:TransferEnqueueRequest {
            operation_id:operation,resource,chunk_bytes:65_536}}).map_err(|e|remote_code(&e))?,
        Err(error)=>return Err(remote_code(&error)),
    };
    let mut ticket=None;let mut uploaded=false;let mut finish_started=false;
    for _ in 0..12 {
        match response {
            Response::Enqueued {ticket:value,..}|Response::Ticket {ticket:value,..}=>{
                ticket=Some(value);response=port.manage(&Action::Query {identity:identity.clone()}).map_err(|e|remote_code(&e))?;
            }
            Response::Task {task,receipt,..}=>{
                if task.state==UnifiedTransferState::Completed {
                    if receipt.is_none() {return Err(INVALID);}
                    port.check()?;
                    return Ok(completed(owner,&port.binding,None));
                }
                if finish_started || !matches!(task.state,UnifiedTransferState::Queued|UnifiedTransferState::Admitted|UnifiedTransferState::Transferring) {return Err("transfer.effect_uncertain");}
                let Some(ticket)=ticket.as_ref() else {response=port.manage(&Action::RenewTicket {identity:identity.clone()}).map_err(|e|remote_code(&e))?;continue;};
                if uploaded && task.verified_bytes==task.total_bytes {
                    finish_started=true;
                    response=port.manage(&Action::FinishUpload {identity:identity.clone(),expected_revision:task.revision}).map_err(|e|remote_code(&e))?;
                } else {
                    let mut pages=Vec::new();let mut after=None;
                    loop {
                        let Response::VerifiedRanges {page}=port.manage(&Action::VerifiedRanges {identity:identity.clone(),expected_revision:task.revision,after_offset:after,limit:256}).map_err(|e|remote_code(&e))? else {return Err(INVALID);};
                        after=page.next_after_offset;pages.push(page);
                        if after.is_none() {break;}
                        if pages.len()>=2 {return Err(INVALID);}
                    }
                    port.upload_bytes(ticket,&bytes,pages)?;uploaded=true;
                    response=port.manage(&Action::Query {identity:identity.clone()}).map_err(|e|remote_code(&e))?;
                }
            }
            _=>return Err(INVALID),
        }
    }
    Err("transfer.effect_uncertain")
}

pub(super) fn download(owner:&Owner,binding:ConversationMediaDownloadBindingV1)->Result<Value> {
    download_binding(owner,ConversationMediaTransferBindingV1::Download {binding})
}
pub(super) fn file_download(owner:&Owner,binding:ConversationFileDownloadBindingV1)->Result<Value> {
    download_binding(owner,ConversationMediaTransferBindingV1::FileDownload {binding})
}
fn download_binding(owner:&Owner,media:ConversationMediaTransferBindingV1)->Result<Value> {
    media.validate().map_err(|_|INVALID)?;
    let deadline=Instant::now()+Duration::from_secs(60);
    let snapshot=ensure_authentication(owner,deadline)?;
    download_binding_at(owner,media,snapshot,deadline,None)
}
pub(super) fn download_guest(owner:&Owner,binding:ConversationMediaDownloadBindingV1,snapshot:AuthSnapshot,deadline:Instant,lease:&str)->Result<Value> {
    download_binding_at(owner,ConversationMediaTransferBindingV1::Download {binding},snapshot,deadline,Some(lease))
}
fn download_binding_at(owner:&Owner,media:ConversationMediaTransferBindingV1,snapshot:AuthSnapshot,deadline:Instant,guest_lease:Option<&str>)->Result<Value> {
    media.validate().map_err(|_|INVALID)?;
    require_snapshot(owner,&snapshot)?;
    let session=&snapshot.session;
    if !matches!(media.scope(),PdiRelayScopeV1::Server {server_id,workspace_id} if Some(server_id)==session.server_id.as_ref() && workspace_id==&session.workspace_id)
        || !session.granted_capabilities.iter().any(|cap|cap=="conversation.read") {return Err("remote.capability_forbidden");}
    let actor=TransferActor::ServerMember {member_id:session.member_id.clone().ok_or(STALE)?,device_id:owner.scope.device_id.clone()};
    let operation=match &media {
        ConversationMediaTransferBindingV1::Download {binding}=>pdi_relay_canonical_sha256(&("android.conversation.media.download.v1",&session.workspace_id,&actor,binding)),
        ConversationMediaTransferBindingV1::FileDownload {binding}=>pdi_relay_canonical_sha256(&("android.conversation.file.download.v1",&session.workspace_id,&actor,binding)),
        _=>return Err(INVALID),
    }.map_err(|_|INVALID)?;
    let object=media.object().map_err(|_|INVALID)?;
    let receiver=TransferReceiverIntent {preparation_id:operation.clone(),device_id:owner.scope.device_id.clone(),storage_owner:session.person_id.clone(),destination:object.clone()};
    let descriptor=UnifiedTransferDescriptor {identity:canonical_transfer_identity(&session.workspace_id,&actor,&operation).map_err(|_|INVALID)?,
        direction:TransferDirection::Download,source:object.clone(),sink:object,total_bytes:media.blob_ref().byte_length(),chunk_bytes:65_536,
        checksum_algorithm:TransferChecksumAlgorithm::Sha256,expected_sha256:Some(media.blob_ref().sha256().to_owned())};
    media.validate_task(&descriptor,&actor).map_err(|_|INVALID)?;
    let context=AuthenticatedTransferContext {source_id:session.workspace_id.clone(),actor,session_binding:session.session_id.clone(),connection_epoch:session.policy_generation};
    let root=crate::hosts().lock().map_err(|_|STALE)?.get_mut(&owner.host).ok_or(STALE)?.server_media_root(&owner.scope).map_err(|_|STALE)?;
    let destination=root.join(format!("server-{}-{}-{}.bin",session.workspace_id,media.blob_ref().id(),media.blob_ref().sha256()));
    let resource=match &media {
        ConversationMediaTransferBindingV1::Download {binding}=>TransferResourceRequest::ConversationMediaDownload {binding:binding.clone(),receiver:receiver.clone()},
        ConversationMediaTransferBindingV1::FileDownload {binding}=>TransferResourceRequest::ConversationFileDownload {binding:binding.clone(),receiver:receiver.clone()},
        _=>return Err(INVALID),
    };
    let mut port=Media {owner,snapshot,deadline,endpoint:None,descriptor,context,binding:media};
    let identity=port.descriptor.identity.clone();
    let mut response=match port.manage(&Action::Query {identity:identity.clone()}) {
        Ok(value)=>value,
        Err(ClientError::Remote(error)) if error.code=="transfer.request_not_found"=>port.manage(&Action::Enqueue {request:TransferEnqueueRequest {
            operation_id:operation,resource,chunk_bytes:65_536}}).map_err(|e|remote_code(&e))?,
        Err(error)=>return Err(remote_code(&error)),
    };
    let download_lease=format!("download:{}",identity.transfer_id);
    let cache_lease=guest_lease.unwrap_or(&download_lease);
    let mut ticket=None;
    let mut staged=false;
    let mut guest_pinned=false;
    for _ in 0..10 {
        match response {
            Response::Enqueued {ticket:value,..}|Response::Ticket {ticket:value,..}=>{
                ticket=Some(value);response=port.manage(&Action::Query {identity:identity.clone()}).map_err(|e|remote_code(&e))?;
            }
            Response::Task {task,receipt,acceptance}=>{
                if task.state==UnifiedTransferState::Completed {
                    if receipt.is_none() {return Err(INVALID);}
                    if acceptance.as_ref().is_some_and(|value|value.claims.receiver!=receiver) {return Err(INVALID);}
                    if fs::symlink_metadata(&destination).is_err_and(|error|error.kind()==std::io::ErrorKind::NotFound) {return Err(crate::media_payload_cache::EXPIRED);}
                    let documents=root.parent().ok_or(INVALID)?;
                    if let Some(lease)=guest_lease {
                        // A completed Human transfer may only have a cached owner. Pin it for the guest before admission.
                        if !guest_pinned {retain_guest_download(documents,&destination,&port.binding,lease)?;}
                    } else {
                        if !staged {crate::conversation_media_client::selected_blob_snapshot(&destination,&root,port.binding.blob_ref()).map_err(media_file_error)?;}
                        crate::conversation_media_client::cache_settle(documents,cache_lease).map_err(|_|INVALID)?;
                    }
                    port.check()?;
                    return Ok(completed(owner,&port.binding,Some(&destination)));
                }
                if !matches!(task.state,UnifiedTransferState::Queued|UnifiedTransferState::Admitted|UnifiedTransferState::Transferring|UnifiedTransferState::Committing) {return Err("transfer.effect_uncertain");}
                if let Some(acceptance)=acceptance {
                    let claims=download_receipt_claims(&receiver,acceptance)?;
                    if !staged {
                        crate::conversation_media_client::selected_blob_snapshot(&destination,&root,port.binding.blob_ref()).map_err(media_file_error)?;
                        staged=true;
                    }
                    let action=receiver_receipt(owner,&port,claims)?;
                    response=port.manage(&action).map_err(|e|remote_code(&e))?;continue;
                }
                let Some(ticket)=ticket.as_ref() else {response=port.manage(&Action::RenewTicket {identity:identity.clone()}).map_err(|e|remote_code(&e))?;continue;};
                if !staged {
                    let bytes=port.bytes(ticket)?;
                    port.check()?;fs::create_dir_all(&root).map_err(|_|"transfer.source_unavailable")?;
                    let documents=root.parent().ok_or(INVALID)?;
                    let tracked=crate::conversation_media_client::cache_reserve(documents,&destination,&port.binding,cache_lease).map_err(|_|INVALID)?;
                    if guest_lease.is_some() && !tracked {return Err(INVALID);}
                    match crate::conversation_media_binary::publish_cached_download(&destination,&bytes) {
                        Ok(())=>{},
                        Err(yichen_android_file_publisher::PublishError::TargetExists)=>{crate::conversation_media_client::selected_blob_snapshot(&destination,&root,port.binding.blob_ref()).map_err(|_|"transfer.integrity")?;},
                        Err(_)=>return Err("transfer.source_unavailable"),
                    }
                    crate::conversation_media_client::cache_commit(documents,&destination,cache_lease).map_err(|_|INVALID)?;
                    guest_pinned=guest_lease.is_some();
                    port.check()?;staged=true;
                }
                let claims=TransferReceivedStreamClaims {protocol_version:1,descriptor:port.descriptor.clone(),context:port.context.clone(),ticket_id:ticket.ticket_id.clone(),receiver:receiver.clone(),sha256:port.binding.blob_ref().sha256().to_owned()};
                let proof=crate::hosts().lock().map_err(|_|STALE)?.get_mut(&owner.host).ok_or(STALE)?.server_media_stream(&owner.scope,claims).map_err(|_|STALE)?;
                let action=Action::PrepareReceiverCommit {proof};
                response=port.manage(&action).map_err(|e|remote_code(&e))?;
            }
            Response::ReceiverCommitAccepted {acceptance,..}=>{
                let action=receiver_receipt(owner,&port,download_receipt_claims(&receiver,acceptance)?)?;
                response=port.manage(&action).map_err(|e|remote_code(&e))?;
            }
            _=>return Err(INVALID),
        }
    }
    Err("transfer.effect_uncertain")
}

fn retain_guest_download(documents:&Path,destination:&Path,binding:&ConversationMediaTransferBindingV1,lease:&str)->Result<()> {
    if !crate::conversation_media_client::cache_reserve(documents,destination,binding,lease).map_err(|_|INVALID)? {
        return Err(INVALID);
    }
    crate::conversation_media_client::cache_commit(documents,destination,lease).map_err(|_|"transfer.integrity")?;
    if !destination.is_file() {return Err(crate::media_payload_cache::EXPIRED);}
    Ok(())
}
fn media_file_error(error:String)->&'static str {if error==crate::media_payload_cache::EXPIRED {crate::media_payload_cache::EXPIRED} else {"transfer.integrity"}}
fn download_receipt_claims(receiver:&TransferReceiverIntent,acceptance:TransferReceiverCommitAcceptance)->Result<TransferReceiverReceiptClaims> {
    if acceptance.claims.receiver!=*receiver {return Err(INVALID);}
    let original=&acceptance.claims;
    let receipt=TransferCommitReceipt {identity:original.descriptor.identity.clone(),status:TransferCommitStatus::Committed,object:original.descriptor.sink.clone(),
        storage_owner:original.receiver.storage_owner.clone(),actor:original.context.actor.clone(),size_bytes:original.descriptor.total_bytes,
        sha256:original.sha256.clone(),receipt_id:original.descriptor.identity.idempotency_key[..32].to_owned()};
    Ok(TransferReceiverReceiptClaims {protocol_version:1,acceptance,receipt})
}
fn receiver_receipt(owner:&Owner,port:&Media<'_>,claims:TransferReceiverReceiptClaims)->Result<Action> {
    port.check()?;
    let proof=crate::hosts().lock().map_err(|_|STALE)?.get_mut(&owner.host).ok_or(STALE)?.server_media_receipt(&owner.scope,
        claims).map_err(|_|STALE)?;
    Ok(Action::ReceiverReceipt {proof})
}
fn completed(owner:&Owner,binding:&ConversationMediaTransferBindingV1,path:Option<&std::path::Path>)->Value {
    let mut result=json!({"owner_handle":owner.handle,"native_generation":owner.scope.current.generation,"epoch":owner.epoch});
    match binding.blob_ref() {
        ConversationTransferBlobRef::Image(media)=>result["media_ref"]=json!(media),
        ConversationTransferBlobRef::File(file)=>result["file_ref"]=json!(file),
    }
    if let Some(path)=path {result["local_path"]=json!(path.to_string_lossy());} else {result["completed"]=json!(true);}
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn guest_media_verifies_protected_original_png_and_rejects_changed_bytes_and_shape() {
        use crate::media_payload_cache::{Command,request};
        let root=std::env::temp_dir().join(format!("guest-outbound-png-{}",random_hex::<16>().unwrap()));
        let deliveries=root.join("deliveries");fs::create_dir_all(&deliveries).unwrap();
        let png=hex::decode(concat!("89504e470d0a1a0a0000000d4948445200000002000000020802000000fdd49a73",
            "0000001649444154789c63145a7f8381818189818181818101001290019d4087e5590000000049454e44ae426082")).unwrap();
        let sha256=crate::conversation_media_client::digest(&png);
        let media=ConversationMediaRefV1 {version:1,media_id:"1".repeat(32),sha256:sha256.clone(),
            byte_length:png.len() as u64,mime_type:"image/png".into(),width:2,height:2,animated:false};
        let run_id=format!("run_{}","a".repeat(32));let lease=format!("run:{run_id}");
        let scope=format!("local:server-guest:{}:direct:{}","b".repeat(64),"e".repeat(32));
        let path=format!("deliveries/file-{sha256}.bin");
        request(&root,Command::Reserve {path:path.clone(),sha256:Some(sha256.clone()),size_bytes:Some(png.len() as u64),
            lease:lease.clone(),scope:scope.clone()}).unwrap();
        fs::write(root.join(&path),&png).unwrap();
        request(&root,Command::Commit {path:path.clone(),lease,sha256:None,size_bytes:None}).unwrap();
        assert_eq!(guest_png_snapshot(&deliveries,&run_id,&scope,&media).unwrap().as_slice(),png.as_slice());
        let mut swapped=media.clone();swapped.height=1;
        assert_eq!(guest_png_snapshot(&deliveries,&run_id,&scope,&swapped).unwrap_err(),"transfer.integrity");
        let mut changed=png;changed[40]^=1;fs::write(root.join(&path),changed).unwrap();
        assert_eq!(guest_png_snapshot(&deliveries,&run_id,&scope,&media).unwrap_err(),"transfer.integrity");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn completed_server_guest_download_pins_only_the_original_managed_blob() {
        use crate::conversation_media_client::{cache_commit,cache_reserve,cache_settle,digest};
        use crate::media_payload_cache::{Command,request};
        let root=std::env::temp_dir().join(format!("guest-inbound-png-{}",random_hex::<16>().unwrap()));
        let deliveries=root.join("deliveries");fs::create_dir_all(&deliveries).unwrap();
        let raw=b"synthetic receiver payload";
        let (_,mut binding,_,context,_)=fixture(false,true);
        let ConversationMediaTransferBindingV1::Download {binding:value}=&mut binding else {panic!("image download required")};
        value.media_ref.sha256=digest(raw);
        value.media_ref.byte_length=raw.len() as u64;
        let lease=format!("server-inbound:{}:{}:{}","f".repeat(64),value.conversation_id,value.message_id);
        let destination=deliveries.join(format!("server-{}-{}-{}.bin",context.source_id,value.media_ref.media_id,value.media_ref.sha256));
        let viewer="download:original-viewer";
        fs::write(&destination,raw).unwrap();
        assert_eq!(retain_guest_download(&root,&destination,&binding,&lease),Err(INVALID));
        assert_eq!(fs::read(&destination).unwrap().as_slice(),raw);
        fs::remove_file(&destination).unwrap();
        assert!(cache_reserve(&root,&destination,&binding,viewer).unwrap());
        fs::write(&destination,raw).unwrap();
        cache_commit(&root,&destination,viewer).unwrap();
        cache_settle(&root,viewer).unwrap();
        retain_guest_download(&root,&destination,&binding,&lease).unwrap();
        cache_settle(&root,viewer).unwrap();
        let cache=request(&root,Command::Owners {after:None,limit:16}).unwrap();
        assert!(cache["owners"].as_array().unwrap().iter().any(|entry|entry["lease"]==lease && entry["state"]=="protected"));
        assert_eq!(fs::read(&destination).unwrap().as_slice(),raw);
        fs::remove_dir_all(root).unwrap();
    }

    fn fixture(file:bool,download:bool)->(Action,ConversationMediaTransferBindingV1,UnifiedTransferDescriptor,
        AuthenticatedTransferContext,Response) {
        let context=AuthenticatedTransferContext {source_id:"a".repeat(32),actor:TransferActor::ServerMember {
            member_id:"b".repeat(32),device_id:"c".repeat(32)},session_binding:"server-session".into(),connection_epoch:7};
        let scope=PdiRelayScopeV1::Server {server_id:"d".repeat(32),workspace_id:context.source_id.clone()};
        let publication=ConversationMediaPublicationV1::Human {mutation_id:"e".repeat(32)};
        let media=ConversationMediaRefV1 {version:1,media_id:"1".repeat(32),sha256:"2".repeat(64),byte_length:65_537,
            mime_type:"image/png".into(),width:2,height:3,animated:false};
        let file_ref=ConversationFileRefV1 {version:1,file_id:"3".repeat(32),sha256:crate::conversation_media_client::digest(b""),
            byte_length:0,mime_type:"application/octet-stream".into()};
        let binding=match (file,download) {
            (false,false)=>ConversationMediaTransferBindingV1::Upload {binding:ConversationMediaUploadBindingV1 {
                version:1,scope,conversation_id:"4".repeat(32),publication,media_ref:media}},
            (false,true)=>ConversationMediaTransferBindingV1::Download {binding:ConversationMediaDownloadBindingV1 {
                version:1,scope,conversation_id:"4".repeat(32),message_id:"5".repeat(32),media_ref:media}},
            (true,false)=>ConversationMediaTransferBindingV1::FileUpload {binding:ConversationFileUploadBindingV1 {
                version:1,scope,conversation_id:"4".repeat(32),publication,file_ref}},
            (true,true)=>ConversationMediaTransferBindingV1::FileDownload {binding:ConversationFileDownloadBindingV1 {
                version:1,scope,conversation_id:"4".repeat(32),message_id:"5".repeat(32),file_ref}},
        };
        let object=binding.object().unwrap();
        let receiver=TransferReceiverIntent {preparation_id:"native-receiver".into(),device_id:"c".repeat(32),
            storage_owner:"6".repeat(64),destination:object.clone()};
        let resource=match &binding {
            ConversationMediaTransferBindingV1::Upload {binding}=>TransferResourceRequest::ConversationMediaUpload {binding:binding.clone(),source:object},
            ConversationMediaTransferBindingV1::Download {binding}=>TransferResourceRequest::ConversationMediaDownload {binding:binding.clone(),receiver},
            ConversationMediaTransferBindingV1::FileUpload {binding}=>TransferResourceRequest::ConversationFileUpload {binding:binding.clone(),source:object},
            ConversationMediaTransferBindingV1::FileDownload {binding}=>TransferResourceRequest::ConversationFileDownload {binding:binding.clone(),receiver},
            _=>unreachable!(),
        };
        let request=TransferEnqueueRequest {operation_id:"7".repeat(64),resource,chunk_bytes:65_536};
        let expected=ConversationMediaTransferExpectation::from_enqueue(context.clone(),binding.clone(),&request).unwrap();
        let task=TransferTaskStatus {identity:expected.descriptor.identity.clone(),category:TransferTaskCategory::File,
            direction:expected.descriptor.direction,state:UnifiedTransferState::Admitted,total_bytes:expected.descriptor.total_bytes,
            verified_bytes:0,sent_bytes:0,accepted_sequence:1,revision:1,display_name:None,owner:None,can_cancel:true,error:None};
        let response=Response::Enqueued {binding:TransferTaskBinding {descriptor:expected.descriptor.clone(),
            context:AuthenticatedTransferContext {connection_epoch:99,..context.clone()},expires_at_unix_ms:1_000},
            ticket:TransferTaskTicket {ticket_id:"native-ticket".into(),bearer:RemoteRegistrationSecret::new("8".repeat(64)).unwrap(),
                expires_at_unix_ms:500},task};
        (Action::Enqueue {request},binding,expected.descriptor,context,response)
    }

    #[test]
    fn server_media_response_keeps_upload_cancel_and_host_owned_epoch() {
        for download in [false,true] {
            let (action,binding,descriptor,context,response)=fixture(false,download);
            let (decoded,host_context)=decode_media_response(serde_json::to_value(response).unwrap(),&action,&binding,&descriptor,&context,10).unwrap();
            assert_eq!(host_context.connection_epoch,99);
            assert_ne!(host_context.connection_epoch,context.connection_epoch);
            let Response::Enqueued {task,..}=decoded else {panic!("original Enqueue response required")};
            assert!(task.can_cancel);
            assert_eq!(task.direction==TransferDirection::Download,download);
        }
    }

    #[test]
    fn server_media_response_rejects_other_identity_session_and_descriptor() {
        let (action,binding,descriptor,context,response)=fixture(false,false);
        for change in 0..7 {
            let mut changed=response.clone();
            let Response::Enqueued {binding:grant,..}=&mut changed else {unreachable!()};
            match change {
                0=>grant.context.source_id="9".repeat(32),
                1=>grant.context.actor=TransferActor::ServerMember {member_id:"9".repeat(32),device_id:"c".repeat(32)},
                2=>grant.context.actor=TransferActor::ServerMember {member_id:"b".repeat(32),device_id:"9".repeat(32)},
                3=>grant.context.session_binding="other-session".into(),
                4=>grant.descriptor.source.object_id="9".repeat(32),
                5=>grant.descriptor.total_bytes+=1,
                _=>grant.context.connection_epoch=0,
            }
            assert!(decode_media_response(serde_json::to_value(changed).unwrap(),&action,&binding,&descriptor,&context,10).is_err(),"mutation {change}");
        }
    }

    #[test]
    fn server_media_response_allows_empty_file_upload_download_and_task_status() {
        for download in [false,true] {
            let (action,binding,descriptor,context,response)=fixture(true,download);
            let (decoded,host_context)=decode_media_response(serde_json::to_value(response).unwrap(),&action,&binding,&descriptor,&context,10).unwrap();
            let Response::Enqueued {mut task,..}=decoded else {unreachable!()};
            assert_eq!(task.total_bytes,0);
            let query=Action::Query {identity:descriptor.identity.clone()};
            let response=Response::Task {task:task.clone(),acceptance:None,receipt:None};
            assert!(decode_media_response(serde_json::to_value(response).unwrap(),&query,&binding,&descriptor,&host_context,10).is_ok());
            task.state=UnifiedTransferState::Completed;task.can_cancel=false;
            let receipt=TransferCommitReceipt {identity:descriptor.identity.clone(),status:TransferCommitStatus::Committed,
                object:descriptor.sink.clone(),storage_owner:"6".repeat(64),actor:host_context.actor.clone(),size_bytes:0,
                sha256:binding.blob_ref().sha256().to_owned(),receipt_id:"9".repeat(32)};
            let acceptance=if download {
                let Action::Enqueue {request}=&action else {unreachable!()};
                let TransferResourceRequest::ConversationFileDownload {receiver,..}=&request.resource else {unreachable!()};
                Some(TransferReceiverCommitAcceptance {claims:TransferReceivedStreamClaims {protocol_version:1,descriptor:descriptor.clone(),
                    context:host_context.clone(),ticket_id:"native-ticket".into(),receiver:receiver.clone(),
                    sha256:binding.blob_ref().sha256().to_owned()},accepted_revision:1,accepted_at_unix_ms:1})
            } else {None};
            let response=Response::Task {task,acceptance,receipt:Some(receipt)};
            assert!(decode_media_response(serde_json::to_value(response).unwrap(),&query,&binding,&descriptor,&context,10).is_ok());
        }
        let (mut action,mut binding,mut descriptor,context,mut response)=fixture(false,false);
        let ConversationMediaTransferBindingV1::Upload {binding:upload}=&mut binding else {unreachable!()};
        upload.media_ref.byte_length=0;descriptor.total_bytes=0;
        let Action::Enqueue {request}=&mut action else {unreachable!()};
        let TransferResourceRequest::ConversationMediaUpload {binding:request_binding,..}=&mut request.resource else {unreachable!()};
        request_binding.media_ref.byte_length=0;
        let Response::Enqueued {binding:grant,task,..}=&mut response else {unreachable!()};
        grant.descriptor=descriptor.clone();task.total_bytes=0;
        assert!(decode_media_response(serde_json::to_value(response).unwrap(),&action,&binding,&descriptor,&context,10).is_err());
    }

    fn acceptance_for(action:&Action,descriptor:&UnifiedTransferDescriptor,context:AuthenticatedTransferContext)->TransferReceiverCommitAcceptance {
        let Action::Enqueue {request}=action else {unreachable!()};
        let receiver=match &request.resource {
            TransferResourceRequest::ConversationMediaDownload {receiver,..}|TransferResourceRequest::ConversationFileDownload {receiver,..}=>receiver,
            _=>unreachable!(),
        };
        TransferReceiverCommitAcceptance {claims:TransferReceivedStreamClaims {protocol_version:1,descriptor:descriptor.clone(),context,
            ticket_id:"original-ticket".into(),receiver:receiver.clone(),sha256:descriptor.expected_sha256.clone().unwrap()},
            accepted_revision:2,accepted_at_unix_ms:1}
    }

    #[test]
    fn native_download_closure_query_preserves_history_and_prepare_requires_current_context() {
        let (enqueue,binding,descriptor,context,response)=fixture(true,true);
        let Response::Enqueued {mut task,..}=response else {unreachable!()};
        task.state=UnifiedTransferState::Committing;task.revision=2;task.can_cancel=false;
        let original=AuthenticatedTransferContext {session_binding:"historical-session".into(),connection_epoch:99,..context.clone()};
        let acceptance=acceptance_for(&enqueue,&descriptor,original);
        let query=Action::Query {identity:descriptor.identity.clone()};
        let response=Response::Task {task:task.clone(),acceptance:Some(acceptance.clone()),receipt:None};
        let (decoded,still_current)=decode_media_response(serde_json::to_value(&response).unwrap(),&query,&binding,&descriptor,&context,10).unwrap();
        assert_eq!(decoded,response);assert_eq!(still_current,context);
        for change in 0..4 {
            let mut changed=response.clone();
            let Response::Task {acceptance:Some(value),..}=&mut changed else {unreachable!()};
            match change {
                0=>value.claims.context.source_id="9".repeat(32),
                1=>value.claims.context.actor=TransferActor::ServerMember {member_id:"9".repeat(32),device_id:"c".repeat(32)},
                2=>value.claims.context.actor=TransferActor::ServerMember {member_id:"b".repeat(32),device_id:"9".repeat(32)},
                _=>value.claims.descriptor.total_bytes+=1,
            }
            assert!(decode_media_response(serde_json::to_value(changed).unwrap(),&query,&binding,&descriptor,&context,10).is_err());
        }
        let current=acceptance_for(&enqueue,&descriptor,context.clone());
        let prepare=Action::PrepareReceiverCommit {proof:TransferReceivedStreamProof {claims:current.claims.clone(),device_signature:"a".repeat(128)}};
        let response=Response::ReceiverCommitAccepted {acceptance:current,task};
        assert!(decode_media_response(serde_json::to_value(&response).unwrap(),&prepare,&binding,&descriptor,&context,10).is_ok());
        for change in 0..2 {
            let mut changed=response.clone();
            let Response::ReceiverCommitAccepted {acceptance,..}=&mut changed else {unreachable!()};
            if change==0 {acceptance.claims.context.session_binding="historical-session".into();}
            else {acceptance.claims.context.connection_epoch=99;}
            assert!(decode_media_response(serde_json::to_value(changed).unwrap(),&prepare,&binding,&descriptor,&context,10).is_err());
        }
    }

    #[test]
    fn native_download_closure_accepted_task_uses_original_receipt_without_ticket() {
        let (enqueue,binding,descriptor,context,_)=fixture(true,true);
        let acceptance=acceptance_for(&enqueue,&descriptor,AuthenticatedTransferContext {
            session_binding:"historical-session".into(),connection_epoch:99,..context});
        let receiver=acceptance.claims.receiver.clone();
        let root=std::env::temp_dir().join(format!("server-media-receipt-{}-{}",std::process::id(),random_hex::<16>().unwrap()));
        fs::create_dir(&root).unwrap();let destination=root.join("original-empty-file.bin");fs::write(&destination,b"").unwrap();
        // This accepted continuation has no ticket and cannot prepare a new stream.
        crate::conversation_media_client::selected_blob_snapshot(&destination,&root,binding.blob_ref()).unwrap();
        let claims=download_receipt_claims(&receiver,acceptance.clone()).unwrap();
        claims.validate().unwrap();assert_eq!(claims.acceptance,acceptance);
        assert_eq!(claims.receipt.identity,descriptor.identity);assert_eq!(claims.receipt.actor,acceptance.claims.context.actor);
        assert_eq!(claims.receipt.storage_owner,receiver.storage_owner);assert_eq!(claims.receipt.size_bytes,0);
        for change in 0..4 {
            let mut wrong=receiver.clone();
            match change {
                0=>wrong.preparation_id="different-intent".into(),
                1=>wrong.device_id="9".repeat(32),
                2=>wrong.storage_owner="9".repeat(64),
                _=>wrong.destination.object_id="9".repeat(32),
            }
            assert_eq!(download_receipt_claims(&wrong,acceptance.clone()).unwrap_err(),INVALID);
        }
        fs::write(&destination,b"changed").unwrap();
        assert_eq!(crate::conversation_media_client::selected_blob_snapshot(&destination,&root,binding.blob_ref()).unwrap_err(),"transfer.integrity");
        assert_eq!(fs::read(&destination).unwrap(),b"changed");fs::remove_file(&destination).unwrap();
        assert!(crate::conversation_media_client::selected_blob_snapshot(&destination,&root,binding.blob_ref()).is_err());
        assert!(!destination.exists());fs::remove_dir(root).unwrap();
    }
}
