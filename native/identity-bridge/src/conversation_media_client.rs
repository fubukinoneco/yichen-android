//! Private correlation for the original authenticated transfer. No journal,
//! queue, listener or replacement intent is owned by this adapter.
use std::path::{Path,PathBuf};
use std::sync::Arc;
use std::fs;
use std::io::Read;
use serde::{Deserialize,Serialize};
use serde_json::{Value,json};
use sha2::{Digest,Sha256};
use yichen_contracts::*;
use yichen_contracts::{TransferManagementRequest as Action,TransferManagementResponse as Response};
use yichen_interconnect::client::{ConversationMediaTransferExpectation,
    decode_conversation_media_transfer_response, transfer_request,unix_time_ms};
use crate::appearance_transfer::CapturedAppearanceSession;
use crate::appearance_upload::EndpointData;
use crate::xingshi_archive::CurrentBinding;

pub(crate) type Result<T>=std::result::Result<T,String>;
const BAD:&str="workspace.media_transfer_invalid";
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Request {
    pub current:CurrentBinding,
    pub owner_session_handle:String,
    pub session_capture_handle:String,
    pub transport_epoch:u64,
    pub command:Command,
}
#[derive(Deserialize)]
#[serde(tag="kind",rename_all="snake_case",deny_unknown_fields)]
pub(crate) enum Command {
    Capture {binding:ConversationMediaTransferBindingV1,local_path:Option<PathBuf>,#[serde(default)] retain_for_run:bool,
        selected_image_fingerprint:Option<String>},
    Prepare {task_handle:String,action:Action},
    Decode {task_handle:String,prepared_handle:String,response_data:Value},
    Binary {task_handle:String},
    DownloadCommit {task_handle:String},
}
#[derive(Clone)]
pub(crate) struct Task {
    pub session:CapturedAppearanceSession,
    pub endpoint:Arc<EndpointData>,
    pub epoch:u64,
    pub binding:ConversationMediaTransferBindingV1,
    pub context:AuthenticatedTransferContext,
    pub descriptor:UnifiedTransferDescriptor,
    pub enqueue:TransferEnqueueRequest,
    pub bytes:Option<Arc<Vec<u8>>>,
    pub destination:PathBuf,
    pub ticket:Option<TransferTaskTicket>,
    pub pages:Vec<TransferVerifiedRangesPage>,
    pub prepared:Option<(String,Action)>,
    pub running:bool,
    pub staged:bool,
    pub acceptance:Option<TransferReceiverCommitAcceptance>,
    pub receipt:Option<TransferCommitReceipt>,
    pub finish_started:bool,
    pub retain_for_run:bool,
    pub personal_image:Option<PersonalSelectedImage>,
}
#[derive(Clone,PartialEq,Eq)]
pub(crate) struct PersonalSelectedImage { journal:String,fingerprint:String }
impl PersonalSelectedImage {
    pub(crate) fn checked(current:&CurrentBinding,session:&CapturedAppearanceSession,binding:&ConversationMediaTransferBindingV1,
        fingerprint:&str,root:&Path)->Result<Self> {
        let ConversationMediaTransferBindingV1::Upload {binding:upload}=binding else {return Err(BAD.into());};
        let ConversationMediaPublicationV1::Human {mutation_id}=&upload.publication else {return Err(BAD.into());};
        let source=session.local_source_ref();
        if current.formal_person_id!=source.person_id ||
            !matches!(&upload.scope,PdiRelayScopeV1::Personal {workspace_id} if workspace_id==&session.host_source_ref().source_workspace_id) {
            return Err(BAD.into());
        }
        #[derive(Serialize)]
        struct Identity<'a> {workspace:&'a str,person:&'a str,principal:&'a str}
        let principal=crate::host::native_device_principal_id(&source.person_id,&source.device_id)?;
        let identity=serde_json::to_vec(&Identity {workspace:&current.workspace_database_key,person:&source.person_id,principal:&principal}).map_err(|_|BAD)?;
        let journal=format!("personal:{}",digest(&identity));
        let reference=&upload.media_ref;
        crate::media_payload_cache::request(&root.join("documents"),crate::media_payload_cache::Command::RequirePersonalImage {
            scope:cache_scope(binding),journal:journal.clone(),operation:mutation_id.clone(),fingerprint:fingerprint.into(),
            media_id:reference.media_id.clone(),sha256:reference.sha256.clone(),size_bytes:reference.byte_length,
        }).map_err(|_|"transfer.source_unavailable")?;
        Ok(Self {journal,fingerprint:fingerprint.into()})
    }
}
pub(crate) fn digest(bytes:&[u8])->String {format!("{:x}",Sha256::digest(bytes))}

pub(crate) fn selected_snapshot(path:&Path,root:&Path,media:&ConversationMediaRefV1)->Result<Arc<Vec<u8>>> {
    selected_blob_snapshot(path,root,ConversationTransferBlobRef::Image(media))
}
pub(crate) fn selected_blob_snapshot(path:&Path,root:&Path,blob:ConversationTransferBlobRef<'_>)->Result<Arc<Vec<u8>>> {
    blob.validate().map_err(|_|BAD)?;
    if !path.exists() && crate::media_payload_cache::expired(root.parent().unwrap_or(root),path) {return Err(crate::media_payload_cache::EXPIRED.into());}
    let root=root.canonicalize().map_err(|_|"transfer.source_unavailable")?;
    let resolved=path.canonicalize().map_err(|_|"transfer.source_unavailable")?;
    if !resolved.starts_with(&root) || resolved==root || fs::symlink_metadata(path).map_err(|_|BAD)?.file_type().is_symlink() {
        return Err("workspace.media_source_invalid".into());
    }
    let file=fs::File::open(&resolved).map_err(|_|"transfer.source_unavailable")?;
    if !file.metadata().map_err(|_|BAD)?.is_file() {return Err(BAD.into());}
    let mut bytes=Vec::new();file.take(blob.byte_length()+1).read_to_end(&mut bytes).map_err(|_|"transfer.source_unavailable")?;
    if bytes.len() as u64!=blob.byte_length() || digest(&bytes)!=blob.sha256() {return Err("transfer.integrity".into());}
    Ok(Arc::new(bytes))
}
pub(crate) fn human_file_snapshot(root:&Path,file:&ConversationFileRefV1)->Result<Arc<Vec<u8>>> {
    selected_blob_snapshot(&root.join(format!("file-{}.bin",file.sha256)),root,ConversationTransferBlobRef::File(file))
}
pub(crate) fn human_snapshot(root:&Path,media:&ConversationMediaRefV1)->Result<Arc<Vec<u8>>> {
    media.validate().map_err(|_|BAD)?;
    let (edge,bytes)=if media.animated {(320,1024*1024)} else {(512,512*1024)};
    if media.width>edge || media.height>edge || media.byte_length>bytes {return Err(BAD.into());}
    selected_snapshot(&root.join(format!("sticker-{}.bin",media.sha256)),root,media)
}
impl Task {
    pub(crate) fn capture_identity(session:&CapturedAppearanceSession,binding:&ConversationMediaTransferBindingV1,
        path:Option<&Path>)->Result<(AuthenticatedTransferContext,String)> {
        binding.validate().map_err(|_|BAD)?;
        match binding {
            ConversationMediaTransferBindingV1::Upload {binding:upload}=>match &upload.publication {
                ConversationMediaPublicationV1::AiReply {..} if path.is_some()=>{},
                ConversationMediaPublicationV1::Human {..} if path.is_none()=>{},
                _=>return Err(BAD.into()),
            },
            ConversationMediaTransferBindingV1::Download {..}|ConversationMediaTransferBindingV1::FileUpload {..}
                |ConversationMediaTransferBindingV1::FileDownload {..} if path.is_none()=>{},
            _=>return Err(BAD.into()),
        }
        let context=ConversationMediaTransferBindingV1::context_from_session(session.host_source_ref(),session.local_source_ref(),
            session.remote_session(),unix_time_ms().map_err(str::to_owned)?).map_err(|_|BAD)?;
        let operation=pdi_relay_canonical_sha256(&("android.conversation.media.transfer.v1",&context.source_id,&context.actor,binding)).map_err(|_|BAD)?;
        Ok((context,operation))
    }
    pub fn new(session:CapturedAppearanceSession,endpoint:Arc<EndpointData>,epoch:u64,
        binding:ConversationMediaTransferBindingV1,path:Option<PathBuf>,root:&Path,personal_image:Option<PersonalSelectedImage>)->Result<Self> {
        let (context,operation)=Self::capture_identity(&session,&binding,path.as_deref())?;
        let object=binding.object().map_err(|_|BAD)?;
        let receiver=TransferReceiverIntent {preparation_id:operation.clone(),device_id:session.local_source_ref().device_id.clone(),
            storage_owner:session.local_source_ref().person_id.clone(),destination:object.clone()};
        let (direction,resource,bytes)=match &binding {
            ConversationMediaTransferBindingV1::Upload {binding:upload}=>{
                let deliveries=root.join("documents").join("deliveries");
                let bytes=match &upload.publication {
                    ConversationMediaPublicationV1::AiReply {..}=>selected_snapshot(path.as_ref().ok_or(BAD)?,&deliveries,&upload.media_ref)?,
                    ConversationMediaPublicationV1::Human {..} if personal_image.is_some()=>
                        selected_snapshot(&deliveries.join(format!("image-{}.bin",upload.media_ref.sha256)),&deliveries,&upload.media_ref)?,
                    ConversationMediaPublicationV1::Human {..}=>human_snapshot(&deliveries,&upload.media_ref)?,
                    _=>return Err(BAD.into()),
                };
                (TransferDirection::Upload,TransferResourceRequest::ConversationMediaUpload {binding:upload.clone(),source:object.clone()},Some(bytes))
            }
            ConversationMediaTransferBindingV1::Download {binding:download}=>{
                (TransferDirection::Download,TransferResourceRequest::ConversationMediaDownload {binding:download.clone(),receiver},None)
            }
            ConversationMediaTransferBindingV1::FileUpload {binding:upload}=>{
                let bytes=human_file_snapshot(&root.join("documents").join("deliveries"),&upload.file_ref)?;
                (TransferDirection::Upload,TransferResourceRequest::ConversationFileUpload {binding:upload.clone(),source:object.clone()},Some(bytes))
            }
            ConversationMediaTransferBindingV1::FileDownload {binding:download}=>{
                (TransferDirection::Download,TransferResourceRequest::ConversationFileDownload {binding:download.clone(),receiver},None)
            }
            _=>return Err(BAD.into()),
        };
        let descriptor=UnifiedTransferDescriptor {identity:canonical_transfer_identity(&context.source_id,&context.actor,&operation).map_err(|_|BAD)?,
            direction,source:object.clone(),sink:object,total_bytes:binding.blob_ref().byte_length(),chunk_bytes:65_536,
            checksum_algorithm:TransferChecksumAlgorithm::Sha256,expected_sha256:Some(binding.blob_ref().sha256().to_owned())};
        binding.validate_task(&descriptor,&context.actor).map_err(|_|BAD)?;
        let destination=root.join("documents").join("deliveries").join(format!("remote-{}-{}.bin",binding.blob_ref().id(),binding.blob_ref().sha256()));
        Ok(Self {session,endpoint,epoch,binding,context,descriptor,enqueue:TransferEnqueueRequest {operation_id:operation,resource,chunk_bytes:65_536},
            bytes,destination,ticket:None,pages:Vec::new(),prepared:None,running:false,staged:false,acceptance:None,receipt:None,finish_started:false,retain_for_run:false,personal_image})
    }
    pub fn prepare(&mut self,action:Action)->Result<Value> {
        if self.running || self.prepared.is_some() {return Err("transfer.effect_uncertain".into());}
        match &action {
            Action::Enqueue {request} if request==&self.enqueue=>{},
            Action::Query {identity}|Action::RenewTicket {identity}|Action::FinishUpload {identity,..}|Action::VerifiedRanges {identity,..}
                if identity==&self.descriptor.identity=>{},
            Action::PrepareReceiverCommit {proof} if self.staged && proof.claims.descriptor==self.descriptor && proof.claims.context==self.context=>{},
            Action::ReceiverReceipt {proof} if self.acceptance.as_ref()==Some(&proof.claims.acceptance) && proof.claims.receipt.object==self.descriptor.sink=>{},
            _=>return Err(BAD.into()),
        }
        if matches!(action,Action::FinishUpload {..}) {
            if self.finish_started {return Err("transfer.effect_uncertain".into());}
            self.finish_started=true;
        }
        let mut wire=transfer_request(&self.session.remote_session().workspace_id,&self.session.remote_session().session_id,&action,unix_time_ms().map_err(str::to_owned)?).map_err(str::to_owned)?;
        wire.operation="pdi.conversation_media.transfer".into();
        if let Some(idem)=wire.idempotency.as_mut() {idem.scope=wire.operation.clone();}
        wire.validate().map_err(|_|BAD)?;wire.validate_wire_size().map_err(|_|BAD)?;
        let handle=wire.request_id.clone();self.prepared=Some((handle.clone(),action));
        Ok(json!({"prepared_handle":handle,"request_json":serde_json::to_string(&wire).map_err(|_|BAD)?}))
    }
    pub fn decode(&mut self,handle:&str,data:Value)->Result<Response> {
        let (expected,action)=self.prepared.as_ref().ok_or(BAD)?;
        if expected!=handle {return Err(BAD.into());}
        let expected=ConversationMediaTransferExpectation {context:self.context.clone(),binding:self.binding.clone(),descriptor:self.descriptor.clone()};
        let response=decode_conversation_media_transfer_response(data,action,&expected,unix_time_ms().map_err(str::to_owned)?)
            .map_err(|_|BAD)?;
        let acceptance=match &response {
            Response::Task {acceptance,..}=>acceptance.as_ref(),
            Response::ReceiverCommitAccepted {acceptance,..}=>Some(acceptance),
            _=>None,
        };
        if let Some(acceptance)=acceptance {
            let receiver=match &self.enqueue.resource {
                TransferResourceRequest::ConversationMediaDownload {receiver,..}|TransferResourceRequest::ConversationFileDownload {receiver,..}=>receiver,
                _=>return Err(BAD.into()),
            };
            if acceptance.claims.receiver!=*receiver {return Err(BAD.into());}
        }
        match &response {
            Response::Enqueued {ticket,..}|Response::Ticket {ticket,..}=>{
                self.ticket=Some(ticket.clone());
            }
            Response::Task {acceptance,receipt,..}=>{
                if let Some(value)=receipt {
                    self.receipt=Some(value.clone());
                }
                if let Some(value)=acceptance {
                    self.acceptance=Some(value.clone());
                }
            }
            Response::VerifiedRanges {page}=>{
                let Action::VerifiedRanges {after_offset,..}=action else {return Err(BAD.into());};
                if after_offset.is_none() {self.pages.clear();}
                if self.pages.len()>=2 {return Err(BAD.into());}self.pages.push(page.clone());
            }
            Response::ReceiverCommitAccepted {acceptance,..}=>{
                self.acceptance=Some(acceptance.clone());
            }
            _=>return Err(BAD.into()),
        }
        self.prepared=None;
        Ok(response)
    }
}

pub(crate) fn cache_scope(binding:&ConversationMediaTransferBindingV1)->String {
    let (kind,workspace)=match binding.scope() {
        PdiRelayScopeV1::Personal {workspace_id}=>("personal",workspace_id),
        PdiRelayScopeV1::Server {workspace_id,..}=>("server",workspace_id),
    };
    let conversation=match binding {
        ConversationMediaTransferBindingV1::Upload {binding}=>&binding.conversation_id,
        ConversationMediaTransferBindingV1::Download {binding}=>&binding.conversation_id,
        ConversationMediaTransferBindingV1::FileUpload {binding}=>&binding.conversation_id,
        ConversationMediaTransferBindingV1::FileDownload {binding}=>&binding.conversation_id,
        _=>return "unsupported".into(),
    };
    format!("{kind}:{workspace}:{conversation}")
}
pub(crate) fn download_lease(binding:&ConversationMediaTransferBindingV1,operation:&str,inbound:bool)->String {
    if inbound {
        let message=match binding {
            ConversationMediaTransferBindingV1::Download {binding}=>&binding.message_id,
            ConversationMediaTransferBindingV1::FileDownload {binding}=>&binding.message_id,
            _=>return format!("download:{operation}"),
        };
        format!("inbound:{message}:{}",binding.blob_ref().id())
    } else {format!("download:{operation}")}
}
pub(crate) fn cache_reserve(root:&Path,path:&Path,binding:&ConversationMediaTransferBindingV1,lease:&str)->Result<bool> {
    let relative=path.strip_prefix(root).map_err(|_|BAD)?.to_str().ok_or(BAD)?.replace('\\',"/");
    let reserved=crate::media_payload_cache::request(root,crate::media_payload_cache::Command::Reserve {path:relative,sha256:Some(binding.blob_ref().sha256().into()),
        size_bytes:Some(binding.blob_ref().byte_length()),lease:lease.into(),scope:cache_scope(binding)})?;
    Ok(reserved["tracked"]==true)
}
pub(crate) fn cache_commit(root:&Path,path:&Path,lease:&str)->Result<()> {
    let relative=path.strip_prefix(root).map_err(|_|BAD)?.to_str().ok_or(BAD)?.replace('\\',"/");
    crate::media_payload_cache::request(root,crate::media_payload_cache::Command::Commit {path:relative,lease:lease.into(),sha256:None,size_bytes:None})?;Ok(())
}
pub(crate) fn cache_settle(root:&Path,lease:&str)->Result<()> {
    crate::media_payload_cache::request(root,crate::media_payload_cache::Command::Settle {lease:lease.into()})?;Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn conversation_files_human_snapshot_is_fixed_digest_owned_and_allows_empty() {
        let root=std::env::temp_dir().join(format!("human-file-snapshot-{}",std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let file=ConversationFileRefV1 {version:1,file_id:"a".repeat(32),sha256:digest(b""),byte_length:0,mime_type:"application/octet-stream".into()};
        let arbitrary=root.join("arbitrary-empty.bin");fs::write(&arbitrary,b"").unwrap();
        assert!(human_file_snapshot(&root,&file).is_err());
        let path=root.join(format!("file-{}.bin",file.sha256));fs::write(&path,b"").unwrap();
        assert!(human_file_snapshot(&root,&file).unwrap().is_empty());
        fs::write(&path,b"changed").unwrap();assert!(human_file_snapshot(&root,&file).is_err());
        let mut invalid=file;invalid.byte_length=CONVERSATION_FILE_MAX_BYTES+1;
        assert!(human_file_snapshot(&root,&invalid).is_err());
        fs::remove_file(path).unwrap();fs::remove_file(arbitrary).unwrap();fs::remove_dir(root).unwrap();
    }
    #[test]
    fn conversation_media_human_snapshot_uses_only_current_identity_fixed_digest_file() {
        let root=std::env::temp_dir().join(format!("human-sticker-snapshot-{}",std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let media=ConversationMediaRefV1 {version:1,media_id:"a".repeat(32),sha256:digest(b"GIF89a"),byte_length:6,
            mime_type:"image/gif".into(),width:120,height:100,animated:true};
        let arbitrary=root.join("arbitrary.bin");fs::write(&arbitrary,b"GIF89a").unwrap();
        assert!(human_snapshot(&root,&media).is_err());
        let path=root.join(format!("sticker-{}.bin",media.sha256));fs::write(&path,b"GIF89a").unwrap();
        let captured=human_snapshot(&root,&media).unwrap();assert_eq!(captured.as_slice(),b"GIF89a");
        let mut oversized=media.clone();oversized.width=321;assert!(human_snapshot(&root,&oversized).is_err());
        fs::write(&path,b"changed").unwrap();assert!(human_snapshot(&root,&media).is_err());assert_eq!(captured.as_slice(),b"GIF89a");
        fs::remove_file(path).unwrap();fs::remove_file(arbitrary).unwrap();fs::remove_dir(root).unwrap();
    }
    #[test]
    fn conversation_media_owned_snapshot_rejects_other_root_and_modified_bytes() {
        let root=std::env::temp_dir().join(format!("conversation-media-snapshot-{}",std::process::id()));
        fs::create_dir_all(&root).unwrap();let path=root.join("test.bin");fs::write(&path,b"GIF89a").unwrap();
        let media=ConversationMediaRefV1 {version:1,media_id:"a".repeat(32),sha256:digest(b"GIF89a"),byte_length:6,
            mime_type:"image/gif".into(),width:1,height:1,animated:true};
        assert_eq!(selected_snapshot(&path,&root,&media).unwrap().as_slice(),b"GIF89a");
        let mut changed=media.clone();changed.sha256="b".repeat(64);assert!(selected_snapshot(&path,&root,&changed).is_err());
        assert!(selected_snapshot(&path,&root.join("unavailable-other-person"),&media).is_err());
        fs::write(&path,b"changed").unwrap();assert!(selected_snapshot(&path,&root,&media).is_err());
        fs::remove_file(path).unwrap();fs::remove_dir(root).unwrap();
    }
}
