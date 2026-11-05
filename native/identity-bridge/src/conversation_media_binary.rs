//! Existing pinned h2 ranges only, bounded by the current original session.
use std::fs::OpenOptions;
use std::io::Write;
use std::path::Path;
use serde_json::{Value,json};
use yichen_contracts::*;
use yichen_interconnect::binary_data::{BinaryDataClient,BinaryDataLimits,BinaryRangeRequest};
use yichen_interconnect::client::unix_time_ms;
use yichen_transfer::client::UploadCursor;
use yichen_transfer::core::{CoreError,CoreLimits,SourceSnapshot,TransferSource};
use crate::conversation_media_client::{Request,Task,Result,digest,selected_blob_snapshot};

pub(crate) fn publish_download(destination:&Path,bytes:&[u8])
    ->std::result::Result<(),yichen_android_file_publisher::PublishError> {
    use yichen_android_file_publisher::PublishError;
    if !destination.is_absolute() {return Err(PublishError::InvalidPath);}
    let nonce=yichen_interconnect::client::random_hex::<16>()
        .map_err(|error|PublishError::IoFailure(std::io::Error::other(error)))?;
    let temporary=destination.with_extension(format!("{nonce}.part"));
    publish_at(destination,bytes,&temporary)
}
pub(crate) fn publish_cached_download(destination:&Path,bytes:&[u8])
    ->std::result::Result<(),yichen_android_file_publisher::PublishError> {
    let temporary=crate::media_payload_cache::staging_path(destination).map_err(|_|yichen_android_file_publisher::PublishError::InvalidPath)?;
    publish_at(destination,bytes,&temporary)
}
fn publish_at(destination:&Path,bytes:&[u8],temporary:&Path)
    ->std::result::Result<(),yichen_android_file_publisher::PublishError> {
    use yichen_android_file_publisher::PublishError;
    let mut file=OpenOptions::new().write(true).create_new(true).open(&temporary).map_err(PublishError::IoFailure)?;
    let staged=file.write_all(bytes).and_then(|_|file.sync_all()).map_err(PublishError::IoFailure);
    drop(file);
    let result=staged.and_then(|_|yichen_android_file_publisher::publish_no_replace(&temporary,destination));
    if result.is_err() {let _=std::fs::remove_file(&temporary);}
    result
}

fn current(host:u64,request:&Request,task:&Task)->Result<()> {
    crate::hosts().lock().map_err(|_|"identity.host_unavailable")?.get_mut(&host).ok_or("identity.host_unavailable")?
        .conversation_media_check(request,task)
}
struct Bytes<'a> {task:&'a Task}
impl TransferSource for Bytes<'_> {
    fn describe(&self)->std::result::Result<SourceSnapshot,CoreError> {Ok(SourceSnapshot {object:self.task.descriptor.source.clone(),total_bytes:self.task.descriptor.total_bytes})}
    fn read_chunk(&mut self,object:&TransferObjectRef,offset:u64,length:u32)->std::result::Result<Vec<u8>,CoreError> {
        if object!=&self.task.descriptor.source {return Err(CoreError::Conflict);}
        let start=usize::try_from(offset).map_err(|_|CoreError::InvalidContract)?;
        let end=start.checked_add(length as usize).ok_or(CoreError::InvalidContract)?;
        Ok(self.task.bytes.as_ref().and_then(|bytes|bytes.get(start..end)).ok_or(CoreError::Integrity)?.to_vec())
    }
}
pub(crate) fn execute(host:u64,request:&Request,task:&Task)->Result<Value> {
    let descriptor=&task.descriptor;
    let ticket=task.ticket.as_ref().ok_or("workspace.media_transfer_not_ready")?;
    let remaining=ticket.expires_at_unix_ms.checked_sub(unix_time_ms().map_err(str::to_owned)?).filter(|ms|*ms>0).ok_or("remote.session_expired")?;
    let runtime=tokio::runtime::Builder::new_current_thread().enable_all().build().map_err(|_|"transfer.source_unavailable")?;
    let deadline=tokio::time::Instant::now()+std::time::Duration::from_millis(remaining.min(60_000));
    let mut downloaded=Vec::new();
    runtime.block_on(async {
        current(host,request,task)?;
        let client=tokio::time::timeout_at(deadline,BinaryDataClient::connect(task.endpoint.endpoint,&task.endpoint.pinned,BinaryDataLimits::default()))
            .await.map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.source_unavailable")?;
        if descriptor.direction==TransferDirection::Upload {
            let mut pages=task.pages.iter();
            let revision=task.pages.first().ok_or("workspace.media_transfer_not_ready")?.revision;
            let mut cursor=UploadCursor::from_verified_pages(descriptor,revision,CoreLimits::default(),|_|pages.next().cloned().ok_or(CoreError::InvalidContract))
                .map_err(|_|"workspace.media_transfer_invalid")?;
            let mut source=Bytes {task};
            while let Some(chunk)=cursor.read_next(&mut source).map_err(|_|"transfer.integrity")? {
                current(host,request,task)?;
                if !chunk.already_verified {
                    let range=BinaryRangeRequest {transfer_id:descriptor.identity.transfer_id.clone(),object:descriptor.sink.clone(),direction:TransferDirection::Upload,offset:chunk.offset,length:chunk.bytes.len() as u32};
                    let staged=tokio::time::timeout_at(deadline,client.upload(ticket.bearer.expose(),&range,&chunk.bytes,&chunk.sha256))
                        .await.map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.effect_uncertain")?;
                    if staged!=chunk.sha256 {return Err("transfer.integrity".to_owned());}
                }
                current(host,request,task)?;
            }
            if cursor.completed_sha256().map_err(|_|"transfer.integrity")?!=task.binding.blob_ref().sha256() {return Err("transfer.integrity".into());}
        } else {
            let mut offset=0;
            while offset<descriptor.total_bytes {
                current(host,request,task)?;
                let length=descriptor.chunk_length(offset).map_err(|_|"workspace.media_transfer_invalid")?;
                let range=BinaryRangeRequest {transfer_id:descriptor.identity.transfer_id.clone(),object:descriptor.source.clone(),direction:TransferDirection::Download,offset,length};
                let chunk=tokio::time::timeout_at(deadline,client.download(ticket.bearer.expose(),&range)).await
                    .map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.source_unavailable")?;
                if chunk.bytes.len()!=length as usize || digest(&chunk.bytes)!=chunk.sha256 {return Err("transfer.integrity".into());}
                downloaded.extend_from_slice(&chunk.bytes);offset+=u64::from(length);
                current(host,request,task)?;
            }
            if digest(&downloaded)!=task.binding.blob_ref().sha256() {return Err("transfer.integrity".into());}
        }
        current(host,request,task)
    })?;
    if descriptor.direction==TransferDirection::Download {
        let root=task.destination.parent().ok_or("workspace.media_source_invalid")?;
        std::fs::create_dir_all(root).map_err(|_|"transfer.source_unavailable")?;
        let documents=root.parent().ok_or("workspace.media_source_invalid")?;
        let lease=crate::conversation_media_client::download_lease(&task.binding,&task.enqueue.operation_id,task.retain_for_run);
        crate::conversation_media_client::cache_reserve(documents,&task.destination,&task.binding,&lease)?;
        match publish_cached_download(&task.destination,&downloaded) {
            Ok(())=>{},
            Err(yichen_android_file_publisher::PublishError::TargetExists)=>{selected_blob_snapshot(&task.destination,root,task.binding.blob_ref())?;},
            Err(_)=>return Err("transfer.source_unavailable".into()),
        }
        crate::conversation_media_client::cache_commit(documents,&task.destination,&lease)?;
    }
    current(host,request,task)?;
    Ok(json!({"staged":true,"sha256":task.binding.blob_ref().sha256(),"byte_length":descriptor.total_bytes}))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use yichen_android_file_publisher::PublishError;

    #[test]
    fn native_download_closure_interrupted_temp_cannot_poison_later_publication() {
        let root=std::env::temp_dir().join(format!("media-stage-{}-{}",std::process::id(),yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir(&root).unwrap();let destination=root.join("final.bin");let other=root.join("previous-interruption.part");
        fs::write(&other,b"unrelated partial bytes").unwrap();
        let unavailable=root.join("missing-parent").join("final.bin");
        let result=publish_download(&unavailable,b"complete bytes");
        assert!(matches!(result,Err(PublishError::IoFailure(_))));assert!(!destination.exists());
        assert_eq!(fs::read_dir(&root).unwrap().count(),1);assert_eq!(fs::read(&other).unwrap(),b"unrelated partial bytes");
        publish_download(&destination,b"complete bytes").unwrap();
        assert_eq!(fs::read(&destination).unwrap(),b"complete bytes");assert_eq!(fs::read_dir(&root).unwrap().count(),2);
        assert_eq!(fs::read(other).unwrap(),b"unrelated partial bytes");fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn native_download_closure_no_replace_preserves_existing_and_tampered_final() {
        let root=std::env::temp_dir().join(format!("media-no-replace-{}-{}",std::process::id(),yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir(&root).unwrap();let destination=root.join("final.bin");let bytes=b"owned bytes";
        let file=ConversationFileRefV1 {version:1,file_id:"a".repeat(32),sha256:digest(bytes),byte_length:bytes.len() as u64,mime_type:"application/octet-stream".into()};
        for existing in [b"tampered".as_slice(),bytes.as_slice()] {
            fs::write(&destination,existing).unwrap();
            assert!(matches!(publish_download(&destination,bytes),Err(PublishError::TargetExists)));
            assert_eq!(fs::read(&destination).unwrap(),existing);assert_eq!(fs::read_dir(&root).unwrap().count(),1);
            let verified=selected_blob_snapshot(&destination,&root,ConversationTransferBlobRef::File(&file));
            if existing==bytes {assert_eq!(verified.unwrap().as_slice(),bytes);}
            else {assert_eq!(verified.unwrap_err(),"transfer.integrity");}
        }
        fs::remove_dir_all(root).unwrap();
    }
}
