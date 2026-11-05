//! Fixed ServerMember appearance adapter. The original owner, short control leases and
//! transfer task are reused; this module owns no identity, executor or queue.
use super::*;
use std::ffi::c_void;
use crate::appearance_publish::{canonical, content_parts, digest};
use yichen_contracts::{TransferManagementRequest as Action, TransferManagementResponse as Response};
use yichen_interconnect::binary_data::{BinaryDataClient, BinaryDataLimits, BinaryRangeRequest};
use crate::appearance_upload_flow::UploadStep;
use yichen_transfer::client::UploadCursor;
use yichen_transfer::core::{CoreError, CoreLimits, SourceSnapshot, TransferSource};

const BAD: &str = "remote.response_binding_invalid";

#[derive(Clone,Copy,Debug,PartialEq,Eq,Serialize,Deserialize)]
#[serde(rename_all="snake_case")]
enum UploadStage {Receiving,FinishPending,Completed,Failed,Cancelled,Revoked}
impl UploadStage {
    fn terminal(self)->bool {matches!(self,Self::Failed|Self::Cancelled|Self::Revoked)}
}

/// Only the selected original operation is held in memory; every operation keeps its checkpoint.
#[derive(Clone)]
pub(super) struct UploadContinuation {
    identity: UnifiedTransferIdentity, session_digest:String, version: String,
    asset: crate::pixel_appearance::AppearanceAssetDigest, stage: UploadStage,
    descriptor: Option<UnifiedTransferDescriptor>,
}

struct SelectedBytes<'a> {descriptor: &'a UnifiedTransferDescriptor, bytes: &'a [u8]}
impl TransferSource for SelectedBytes<'_> {
    fn describe(&self)->std::result::Result<SourceSnapshot,CoreError> {
        Ok(SourceSnapshot {object:self.descriptor.source.clone(),total_bytes:self.descriptor.total_bytes})
    }
    fn read_chunk(&mut self,object:&TransferObjectRef,offset:u64,length:u32)->std::result::Result<Vec<u8>,CoreError> {
        if object!=&self.descriptor.source {return Err(CoreError::Conflict);}
        let start=usize::try_from(offset).map_err(|_|CoreError::InvalidContract)?;
        let end=start.checked_add(length as usize).ok_or(CoreError::InvalidContract)?;
        Ok(self.bytes.get(start..end).ok_or(CoreError::InvalidContract)?.to_vec())
    }
}

impl UploadContinuation {
    fn new(session:&RemoteAuthenticatedSession,version:&str,asset:&crate::pixel_appearance::AppearanceAssetDigest)->Result<Self> {
        let operation_id=digest(&serde_json::to_vec(&json!(["appearance-publish",session.workspace_id,session.member_id,
            session.device_id,version,asset.asset_id])).map_err(|_|INVALID)?);
        let actor=TransferActor::ServerMember {member_id:session.member_id.clone().ok_or(STALE)?,device_id:session.device_id.clone()};
        Ok(Self {identity:canonical_transfer_identity(&session.workspace_id,&actor,&operation_id).map_err(|_|INVALID)?,
            session_digest:scope_digest("server-member-appearance-session.v1",&session.session_id)?,version:version.to_owned(),
            asset:asset.clone(),stage:UploadStage::Receiving,descriptor:None})
    }
    fn same_original(&self,other:&Self)->Result<()> {
        if self.identity!=other.identity || self.version!=other.version || self.asset!=other.asset
            || self.descriptor.as_ref().zip(other.descriptor.as_ref()).is_some_and(|(a,b)|a!=b) {
            return Err("server.appearance_recovery_unavailable");
        }
        Ok(())
    }
    fn enqueue(&self)->Action {
        Action::Enqueue {request:TransferEnqueueRequest {operation_id:self.identity.idempotency_key.clone(),chunk_bytes:65_536,
            resource:TransferResourceRequest::AppearanceUpload {version:self.version.clone(),asset_id:self.asset.asset_id.clone(),
                source:TransferObjectRef {domain:"pixel.appearance".into(),object_id:self.asset.asset_id.clone(),
                    version:self.asset.sha256.clone(),binding_generation:1}}}}
    }
    fn validate_descriptor(&self,d:&UnifiedTransferDescriptor)->Result<()> {
        d.validate().map_err(|_|BAD)?;
        if d.identity!=self.identity || d.direction!=TransferDirection::Upload || d.source.domain!="pixel.appearance"
            || d.source.object_id!=self.asset.asset_id || d.source.version!=self.asset.sha256 || d.source.binding_generation!=1
            || d.expected_sha256.as_ref()!=Some(&self.asset.sha256) || d.total_bytes!=self.asset.byte_length
            || d.chunk_bytes!=65_536 || d.checksum_algorithm!=TransferChecksumAlgorithm::Sha256 {return Err(BAD);}
        Ok(())
    }
    fn begin_action(&self)->Result<Action> {
        if self.stage.terminal() {return Err("transfer.invalid_state");}
        Ok(if self.stage==UploadStage::Receiving && self.descriptor.is_none() {self.enqueue()}
            else {Action::Query {identity:self.identity.clone()}})
    }
    fn validate(&self,action:&Action,response:&Response)->Result<()> {
        match action {
            Action::Enqueue {request} if request.operation_id==self.identity.idempotency_key && request.chunk_bytes==65_536
                && matches!(&request.resource,TransferResourceRequest::AppearanceUpload {version,asset_id,source}
                    if version==&self.version && asset_id==&self.asset.asset_id && source.domain=="pixel.appearance"
                        && source.object_id==self.asset.asset_id && source.version==self.asset.sha256 && source.binding_generation==1)=>{},
            Action::Query {identity} | Action::RenewTicket {identity} | Action::Resume {identity,..}
                | Action::FinishUpload {identity,..} if identity==&self.identity=>{},
            Action::VerifiedRanges {identity,after_offset:None,limit:256,..} if identity==&self.identity=>{},
            _=>return Err(BAD),
        }
        match response {
            Response::Enqueued {binding,..} | Response::Ticket {binding,..} => {
                let d=&binding.descriptor;
                self.validate_descriptor(d)?;
                if self.descriptor.as_ref().is_some_and(|original|original!=d) {return Err(BAD);}
            }
            Response::Task {task,receipt,..} => {
                if task.identity!=self.identity || task.direction!=TransferDirection::Upload
                    || task.total_bytes!=self.asset.byte_length || task.category!=TransferTaskCategory::Appearance {return Err(BAD);}
                if task.state==UnifiedTransferState::Completed {
                    let receipt=receipt.as_ref().ok_or(BAD)?;
                    if receipt.sha256!=self.asset.sha256 || receipt.size_bytes!=self.asset.byte_length
                        || receipt.status!=TransferCommitStatus::Committed || receipt.identity!=self.identity
                        || receipt.object.domain!="pixel.appearance"
                        || receipt.object.version!=self.asset.sha256 || receipt.object.binding_generation!=1
                        || self.descriptor.as_ref().is_some_and(|d|receipt.object!=d.sink) {return Err(BAD);}
                }
            }
            Response::VerifiedRanges {page} => {
                if page.identity!=self.identity || page.next_after_offset.is_some() {return Err(BAD);}
            }
            _=>return Err(BAD),
        }
        Ok(())
    }
    fn observe_response(&mut self,response:&Response) {
        if let Response::Task {task,..}=response {
            self.stage=match task.state {
                UnifiedTransferState::Completed=>UploadStage::Completed,
                UnifiedTransferState::Failed=>UploadStage::Failed,
                UnifiedTransferState::Cancelled=>UploadStage::Cancelled,
                UnifiedTransferState::Revoked=>UploadStage::Revoked,
                UnifiedTransferState::Committing|UnifiedTransferState::EffectUncertain=>UploadStage::FinishPending,
                _=>self.stage,
            };
        }
    }
    fn decide(&self,action:&Action,response:&Response,has_ticket:bool)->Result<Option<UploadStep>> {
        self.validate(action,response)?;
        if self.stage.terminal() {return Err("transfer.invalid_state");}
        if self.stage==UploadStage::FinishPending && matches!(action,Action::Query {..})
            && matches!(response,Response::Task {task,receipt:None,..}
                if task.verified_bytes==task.total_bytes && task.total_bytes==self.asset.byte_length
                    && matches!(task.state,UnifiedTransferState::Admitted|UnifiedTransferState::Transferring
                        |UnifiedTransferState::Verifying|UnifiedTransferState::Committing)) {return Ok(None);}
        let query=||Some(UploadStep::Control(Action::Query {identity:self.identity.clone()}));
        if matches!(action,Action::FinishUpload {..}) {return Ok(query());}
        if self.stage!=UploadStage::Receiving {
            return if matches!(action,Action::Query {..}|Action::Enqueue {..})
                && matches!(response,Response::Task {task,receipt:Some(_),..} if task.state==UnifiedTransferState::Completed) {
                Ok(Some(UploadStep::Completed))
            } else if matches!(action,Action::Query {..}) {Err("transfer.effect_uncertain")} else {Ok(query())};
        }
        match response {
            Response::Enqueued {..}|Response::Ticket {..}=>Ok(query()),
            Response::VerifiedRanges {..} if has_ticket && self.descriptor.is_some()=>Ok(Some(UploadStep::Upload)),
            Response::Task {task,..}=>match task.state {
                UnifiedTransferState::Completed=>Ok(Some(UploadStep::Completed)),
                UnifiedTransferState::Committing|UnifiedTransferState::EffectUncertain=>
                    if matches!(action,Action::Query {..}) {Err("transfer.effect_uncertain")} else {Ok(query())},
                UnifiedTransferState::Paused=>Err("transfer.paused"),
                UnifiedTransferState::Failed|UnifiedTransferState::Cancelled|UnifiedTransferState::Revoked=>Err("transfer.invalid_state"),
                UnifiedTransferState::Verifying|UnifiedTransferState::Queued|UnifiedTransferState::Admitted
                    |UnifiedTransferState::Transferring|UnifiedTransferState::Disconnected=>{
                    if !matches!(action,Action::Query {..}|Action::Enqueue {..}) {
                        return if task.state==UnifiedTransferState::Verifying {Ok(query())} else {Err(BAD)};
                    }
                    if task.state==UnifiedTransferState::Disconnected {
                        return Ok(Some(UploadStep::Control(Action::Resume {identity:self.identity.clone(),expected_revision:task.revision})));
                    }
                    if task.state!=UnifiedTransferState::Verifying && !has_ticket {
                        return Ok(Some(UploadStep::Control(Action::RenewTicket {identity:self.identity.clone()})));
                    }
                    if task.verified_bytes==self.asset.byte_length {
                        return Ok(Some(UploadStep::Control(Action::FinishUpload {identity:self.identity.clone(),expected_revision:task.revision})));
                    }
                    if task.state==UnifiedTransferState::Verifying {return Err(BAD);}
                    Ok(Some(UploadStep::Control(Action::VerifiedRanges {identity:self.identity.clone(),expected_revision:task.revision,after_offset:None,limit:256})))
                }
            },
            _=>Err(BAD),
        }
    }
}

fn part_completion(selected:&Selection,result:&Value)->Result<Option<BTreeSet<String>>> {
    if result.as_object().is_none_or(|v|v.len()!=2) || result["complete"].as_bool().is_none() {return Err(BAD);}
    let ids=result["missing_asset_ids"].as_array().ok_or(BAD)?;
    let mut unique=BTreeSet::new();
    if ids.len()>512 {return Err(BAD);}
    for id in ids {
        let id=id.as_str().ok_or(BAD)?;
        if !unique.insert(id.to_owned()) || !selected.content.assets.iter().any(|a|a.asset_id==id) {return Err(BAD);}
    }
    if result["complete"]==true {Ok(Some(unique))}
    else if ids.is_empty() {Ok(None)} else {Err(BAD)}
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    current: CurrentBinding, owner_handle: String, epoch: u64,
    manifest_json: String, asset_id: Option<String>,
}

#[derive(Clone,Serialize,Deserialize)]
#[serde(deny_unknown_fields)]
struct UploadCheckpoint {
    schema_version:u32, source_digest:String, session_digest:String,
    identity:UnifiedTransferIdentity, version:String,
    asset:crate::pixel_appearance::AppearanceAssetDigest, descriptor:Option<UnifiedTransferDescriptor>,
    #[serde(default,skip_serializing_if="Option::is_none")]
    stage:Option<UploadStage>,
}
fn legacy_checkpoint_path(owner:&Owner,snapshot:&AuthSnapshot)->PathBuf {
    metadata_path(&owner.scope,&snapshot.state.license.claims.server_id,&snapshot.session.workspace_id).with_extension("appearance.json")
}
fn keyed_checkpoint_path(legacy:&std::path::Path,operation_id:&str)->PathBuf {
    legacy.with_extension(format!("{operation_id}.json"))
}
fn source_digest(session:&RemoteAuthenticatedSession)->Result<String> {
    scope_digest("server-member-appearance-source.v1",(&session.server_id,&session.workspace_id,
        &session.member_id,&session.person_id,&session.device_id))
}
fn checkpoint(owner:&Owner,snapshot:&AuthSnapshot,original:&UploadContinuation)->Result<()> {
    require_snapshot(owner,snapshot)?;
    let row=checkpoint_row(original,&snapshot.session)?;
    save_checkpoint(owner,&keyed_checkpoint_path(&legacy_checkpoint_path(owner,snapshot),&original.identity.idempotency_key),&row,&||require_snapshot(owner,snapshot))
}
fn checkpoint_row(original:&UploadContinuation,session:&RemoteAuthenticatedSession)->Result<UploadCheckpoint> {
    Ok(UploadCheckpoint {schema_version:2,source_digest:source_digest(session)?,
        session_digest:original.session_digest.clone(),
        identity:original.identity.clone(),version:original.version.clone(),asset:original.asset.clone(),descriptor:original.descriptor.clone(),
        stage:Some(original.stage)})
}
fn save_checkpoint(owner:&Owner,path:&std::path::Path,row:&UploadCheckpoint,current:&dyn Fn()->Result<()>)->Result<()> {
    let bytes=serde_json::to_vec(row).map_err(|_|"server.appearance_recovery_unavailable")?;
    if bytes.len()>65_536 {return Err("server.appearance_recovery_unavailable");}
    fs::create_dir_all(&owner.scope.metadata_dir).map_err(|_|"server.appearance_recovery_unavailable")?;
    let temporary=path.with_extension(format!("{}.tmp",random_hex::<16>()?));
    let result=(|| {
        let mut file=OpenOptions::new().write(true).create_new(true).open(&temporary).map_err(|_|"server.appearance_recovery_unavailable")?;
        file.write_all(&bytes).and_then(|_|file.sync_all()).map_err(|_|"server.appearance_recovery_unavailable")?;
        current()?;
        local_publish(owner,||fs::rename(&temporary,path).map_err(|_|"server.appearance_recovery_unavailable"))
    })();
    if result.is_err() {let _=fs::remove_file(temporary);}
    result
}
fn read_checkpoint(path:&std::path::Path)->Result<Option<UploadCheckpoint>> {
    let metadata=match fs::metadata(path) {
        Ok(value)=>value,Err(error) if error.kind()==std::io::ErrorKind::NotFound=>return Ok(None),
        Err(_)=>return Err("server.appearance_recovery_unavailable"),
    };
    if metadata.len()>65_536 {return Err("server.appearance_recovery_unavailable");}
    serde_json::from_slice(&fs::read(path).map_err(|_|"server.appearance_recovery_unavailable")?)
        .map(Some).map_err(|_|"server.appearance_recovery_unavailable")
}
fn migrate_checkpoint(owner:&Owner,legacy:&std::path::Path,session:&RemoteAuthenticatedSession,current:&dyn Fn()->Result<()>)->Result<()> {
    let Some(row)=read_checkpoint(legacy)? else {return Ok(());};
    if row.schema_version!=1 {return Err("server.appearance_recovery_unavailable");}
    let original=restore_original(row,session)?;
    let path=keyed_checkpoint_path(legacy,&original.identity.idempotency_key);
    if let Some(row)=read_checkpoint(&path)? {
        // The keyed record wins even after completion; the read-only singleton cannot revive it.
        restore_original(row,session)?.same_original(&original)?;
    } else {
        save_checkpoint(owner,&path,&checkpoint_row(&original,session)?,current)?;
    }
    Ok(())
}
fn restore_checkpoint(owner:&Owner,snapshot:&AuthSnapshot,expected:UploadContinuation)->Result<(bool,Arc<Mutex<UploadContinuation>>)> {
    require_snapshot(owner,snapshot)?;
    let legacy=legacy_checkpoint_path(owner,snapshot);
    migrate_checkpoint(owner,&legacy,&snapshot.session,&||require_snapshot(owner,snapshot))?;
    let previous=owner.state.lock().map_err(|_|STALE)?.appearance_upload.clone();
    if let Some(previous)=previous {
        let original=previous.lock().map_err(|_|STALE)?;
        if original.identity==expected.identity {
            original.same_original(&expected)?;
            drop(original);return Ok((false,previous));
        }
    }
    let row=read_checkpoint(&keyed_checkpoint_path(&legacy,&expected.identity.idempotency_key))?;
    let restored=row.is_some();
    let original=if let Some(row)=row {
        let original=restore_original(row,&snapshot.session)?;
        original.same_original(&expected)?;original
    } else {
        checkpoint(owner,snapshot,&expected)?;expected
    };
    require_snapshot(owner,snapshot)?;
    let slot=Arc::new(Mutex::new(original));
    owner.state.lock().map_err(|_|STALE)?.appearance_upload=Some(slot.clone());
    Ok((restored,slot))
}
fn find_pending_checkpoint(owner:&Owner,snapshot:&AuthSnapshot,selected:&Selection)->Result<Option<(bool,Arc<Mutex<UploadContinuation>>)>> {
    require_snapshot(owner,snapshot)?;
    if selected.content.assets.len()>512 {return Err(INVALID);}
    let legacy=legacy_checkpoint_path(owner,snapshot);
    migrate_checkpoint(owner,&legacy,&snapshot.session,&||require_snapshot(owner,snapshot))?;
    let previous=owner.state.lock().map_err(|_|STALE)?.appearance_upload.clone();
    if let Some(previous)=previous {
        let original=previous.lock().map_err(|_|STALE)?;
        if original.stage==UploadStage::FinishPending && original.version==selected.content.content_version {
            if let Some(asset)=selected.content.assets.iter().find(|asset|asset.asset_id==original.asset.asset_id) {
                original.same_original(&UploadContinuation::new(&snapshot.session,&selected.content.content_version,asset)?)?;
                drop(original);return Ok(Some((false,previous)));
            }
        }
    }
    for asset in &selected.content.assets {
        let expected=UploadContinuation::new(&snapshot.session,&selected.content.content_version,asset)?;
        let Some(row)=read_checkpoint(&keyed_checkpoint_path(&legacy,&expected.identity.idempotency_key))? else {continue;};
        let original=restore_original(row,&snapshot.session)?;
        original.same_original(&expected)?;
        if original.stage!=UploadStage::FinishPending {continue;}
        require_snapshot(owner,snapshot)?;
        let slot=Arc::new(Mutex::new(original));
        owner.state.lock().map_err(|_|STALE)?.appearance_upload=Some(slot.clone());
        return Ok(Some((true,slot)));
    }
    Ok(None)
}
fn restore_original(row:UploadCheckpoint,session:&RemoteAuthenticatedSession)->Result<UploadContinuation> {
    let actor=TransferActor::ServerMember {member_id:session.member_id.clone().ok_or(STALE)?,device_id:session.device_id.clone()};
    if !matches!(row.schema_version,1|2) || row.source_digest!=source_digest(session)? || validate_transfer_sha256(&row.version).is_err()
        || validate_transfer_sha256(&row.session_digest).is_err() || validate_transfer_sha256(&row.asset.sha256).is_err()
        || row.asset.asset_id!=row.asset.sha256[..32] || row.asset.mime_type!="image/png" || !(1..=1_400_000).contains(&row.asset.byte_length)
        || row.identity!=canonical_transfer_identity(&session.workspace_id,&actor,&row.identity.idempotency_key).map_err(|_|BAD)?
        || row.identity!=UploadContinuation::new(session,&row.version,&row.asset)?.identity {
        return Err("server.appearance_recovery_unavailable");
    }
    let stage=match (row.schema_version,row.stage) {
        (1,None)=>if row.descriptor.is_none() {UploadStage::Receiving} else {UploadStage::FinishPending},
        (2,Some(stage))=>stage,
        _=>return Err("server.appearance_recovery_unavailable"),
    };
    let original=UploadContinuation {identity:row.identity,session_digest:row.session_digest,version:row.version,asset:row.asset,
        stage,descriptor:row.descriptor};
    // A checkpoint carries original immutable facts and progress, never a restored ticket.
    if let Some(descriptor)=&original.descriptor {original.validate_descriptor(descriptor).map_err(|_|"server.appearance_recovery_unavailable")?;}
    Ok(original)
}

struct Selection {
    content: crate::pixel_appearance::ComputedAppearance,
    encoded: String,
}
impl Selection {
    fn new(manifest: &str, person: &str, member: &str) -> Result<Self> {
        let content = crate::pixel_appearance::prepare_owned_manifest(manifest.as_bytes(), person)
            .map_err(|_| "pixel_room.appearance_invalid")?;
        let assets: Vec<_> = content.assets.iter().map(|a| ServerPixelRoomAssetMetadata {
            asset_id: a.asset_id.clone(), owner_member_id: member.to_owned(),
            purpose: ServerPixelRoomAssetPurpose::Material, asset_kind: ServerPixelRoomAssetKind::Image,
            mime_type: a.mime_type.clone(), display_name: format!("{}.png", a.asset_id),
            byte_length: a.byte_length, sha256: a.sha256.clone(), state: ServerPixelRoomAssetState::Ready,
            created_at_unix_ms: 1, updated_at_unix_ms: 1,
        }).collect();
        for asset in &assets {asset.validate().map_err(|_| "pixel_room.appearance_invalid")?;}
        let encoded = serde_json::to_string(&json!({"character":content.character,"assets":assets})).map_err(|_| INVALID)?;
        content_parts(&encoded)?;
        Ok(Self {content,encoded})
    }
}

fn new_observation(selected:&Selection,session:&RemoteAuthenticatedSession,authentication_generation:u64,
    native_generation:u64,epoch:u64)->Option<crate::appearance_observation::PublicationObservation> {
    let session_binding=crate::appearance_observation::digest((&session.session_id,authentication_generation))?;
    crate::appearance_observation::PublicationObservation::new("server",
        (&session.server_id,&session.workspace_id,&session.member_id,&session.person_id,&session.device_id),
        &session_binding,native_generation,epoch,&selected.content.content_version,
        &crate::appearance_observation::bytes_digest(selected.encoded.as_bytes()),selected.content.assets.len())
}

fn resource_request(session: &RemoteAuthenticatedSession, operation: &str, arguments: Value)
    -> Result<RemoteRequestEnvelope<Value>> {
    session.validate().map_err(|_| STALE)?;
    if session.kind != RemoteAuthenticatedSessionKind::ServerMember || session.member_id.is_none() {return Err(STALE);}
    if !matches!(operation,"pixel_room.appearance.own_probe"|"pixel_room.appearance.publish.part"|"pixel_room.appearance.publish.commit") {return Err(INVALID);}
    let spec=mobile_server_member_operation(operation).ok_or(INVALID)?;
    let effect=spec.effect;
    if !session.granted_capabilities.iter().any(|c|c==spec.required_capability) {return Err("remote.capability_forbidden");}
    let key = digest(&serde_json::to_vec(&canonical(&json!([operation,arguments]))).map_err(|_| INVALID)?);
    let resource = WorkspaceRemoteResourceRequest {workspace_id:session.workspace_id.clone(),content_id:spec.content_id.into(),
        operation:operation.to_owned(),effect,idempotency_key:(effect == RemoteRequestEffect::Mutation).then(||key[..32].to_owned()),arguments};
    resource.validate().map_err(|_| INVALID)?;
    let payload=serde_json::to_value(resource).map_err(|_| INVALID)?;
    let fingerprint=digest(&serde_json::to_vec(&canonical(&payload)).map_err(|_| INVALID)?);
    let request=RemoteRequestEnvelope {protocol_version:REMOTE_PROTOCOL_CURRENT_VERSION,
        trace:TraceContext::root(random_hex::<16>()?,random_hex::<8>()?).map_err(|_| INVALID)?,request_id:random_hex::<16>()?,
        workspace_id:session.workspace_id.clone(),scope:RemoteRequestScope::Session {session_id:session.session_id.clone()},
        operation:WORKSPACE_REMOTE_RESOURCE_INVOKE_OPERATION.into(),effect,client_time_unix_ms:unix_time_ms()?,payload,
        idempotency:if effect == RemoteRequestEffect::Mutation {Some(IdempotencyContext::new(key[..32].to_owned(),fingerprint,
            WORKSPACE_REMOTE_RESOURCE_INVOKE_OPERATION).map_err(|_| INVALID)?)} else {None}};
    request.validate().map_err(|_| INVALID)?;
    request.validate_wire_size().map_err(|_| INVALID)?;
    Ok(request)
}

struct Port<'a> {owner:&'a Owner,snapshot:AuthSnapshot,session:RemoteAuthenticatedSession,current:&'a dyn Fn()->Result<()>,
    attempted:&'a AtomicBool,deadline:std::time::Instant,endpoint:Option<std::net::SocketAddr>,
    observation:Option<Arc<Mutex<crate::appearance_observation::PublicationObservation>>>}
impl Port<'_> {
    fn observe(&self, update:impl FnOnce(&mut crate::appearance_observation::PublicationObservation)) {
        if let Some(slot)=&self.observation { if let Ok(mut row)=slot.lock() { update(&mut row); } }
    }
    fn check(&self)->Result<()> {
        (self.current)()?;
        if std::time::Instant::now()>=self.deadline {return Err("transfer.effect_uncertain");}
        self.owner.check()?;
        require_snapshot(self.owner,&self.snapshot)?;
        Ok(())
    }
    fn exchange<T>(&mut self,request:&RemoteRequestEnvelope<Value>,decode:impl FnOnce(Value)->Result<T>)->Result<T> {
        self.check()?;
        let mut lease=control_lease(self.owner,&self.snapshot,ControlLane::LegacyResource,self.deadline).map_err(|e|remote_code(&e))?;
        self.check()?;
        if request.effect == RemoteRequestEffect::Mutation {self.attempted.store(true,Ordering::Release);}
        DIAGNOSTIC_CONTEXT.with(|context|if let Some(value)=context.borrow_mut().as_mut() {value["dispatch_started"]=json!(true);});
        let value=diagnostic("native_wire",|| {
            let wire=exchange(&mut lease,RemoteWireRequest::Session {request:Box::new(request.clone())});
            self.check()?;
            decode(session_response(request,wire.map_err(|e|remote_code(&e))?).map_err(|e|remote_code(&e))?)
        })?;
        self.check()?;
        self.endpoint=Some(lease.peer_addr());
        lease.finish_success();
        Ok(value)
    }
    fn resource<T>(&mut self,operation:&str,args:Value,decode:impl FnOnce(Value)->Result<T>)->Result<T> {
        let request=resource_request(&self.session,operation,args)?;
        operation_context(self.owner,&self.snapshot,operation,&request,false);
        self.exchange(&request,|value| {
            let result:WorkspaceRemoteResourceResult=serde_json::from_value(value).map_err(|_|BAD)?;
            result.validate().map_err(|_|BAD)?;
            if result.content_id!="server.pixel_room" || result.operation!=operation {return Err(BAD);}
            decode(result.data)
        })
    }
    fn manage(&mut self,action:&Action,original:&UploadContinuation)->Result<Response> {
        let request=transfer_request(&self.session.workspace_id,&self.session.session_id,action,unix_time_ms()?)?;
        let action_name=match action {
            Action::Enqueue {..}=>"transfer.enqueue",Action::Query {..}=>"transfer.query",
            Action::RenewTicket {..}=>"transfer.renew_ticket",Action::Resume {..}=>"transfer.resume",
            Action::VerifiedRanges {..}=>"transfer.verified_ranges",Action::FinishUpload {..}=>"transfer.finish_upload",
            _=>return Err(INVALID),
        };
        wire_context(self.owner,&self.snapshot,action_name,request.effect,&request,false);
        let session=self.session.clone();let device=self.owner.scope.device_id.clone();
        self.exchange(&request,|value| {
            let response:Response=serde_json::from_value(value).map_err(|_|BAD)?;
            validate_transfer_response(&response,action,&session,&device,unix_time_ms()?)?;
            original.validate(action,&response)?;
            Ok(response)
        })
    }
    fn metadata(&mut self,selected:&Selection)->Result<Value> {
        self.check()?;
        if self.observe_pending(selected)? {
            // One original receipt was observed, not a Host missing-assets summary.
            return Ok(json!({"content_version":selected.content.content_version,"published":false,"missing_asset_ids":[]}));
        }
        let version=&selected.content.content_version;
        let session=self.session.clone();
        let probe=self.resource("pixel_room.appearance.own_probe",json!({"content_version":version}),|probe| {
            let fields=probe.as_object().ok_or(BAD)?;
            if fields.len()!=4 || !fields.contains_key("content_version")
                || probe["member_id"]!=session.member_id.as_deref().ok_or(STALE)?
                || probe["person_id"]!=session.person_id || probe["unchanged"].as_bool().is_none()
                || probe["unchanged"]==true && probe["content_version"]!=*version
                || !(probe["content_version"].is_null() || probe["content_version"].as_str().is_some_and(|v|validate_transfer_sha256(v).is_ok())) {return Err(BAD);}
            Ok(probe)
        })?;
        if probe["unchanged"]==true {
            if probe["content_version"]!=*version {return Err(BAD);}
            self.observe(|row|row.summary(0,true));
            return Ok(json!({"content_version":version,"published":true,"missing_asset_ids":[]}));
        }
        let parts=content_parts(&selected.encoded)?;
        let mut missing=None;
        for (index,range) in parts.iter().enumerate() {
            let complete=self.resource("pixel_room.appearance.publish.part",json!({"content_version":version,"part_index":index,
                "part_count":parts.len(),"total_byte_length":selected.encoded.len(),"fragment":&selected.encoded[range.clone()]}),
                |result|part_completion(selected,&result))?;
            if let Some(complete)=complete {missing=Some(complete);break;}
        }
        let missing=missing.ok_or("transfer.effect_uncertain")?;
        self.observe(|row|row.summary(missing.len(),false));
        if missing.is_empty() {
            self.resource("pixel_room.appearance.publish.commit",json!({"content_version":version,"expected_version":probe["content_version"]}),|result| {
                if result.as_object().is_none_or(|v|v.len()!=2) || result["content_version"]!=*version || result["changed"].as_bool().is_none() {return Err(BAD);}
                Ok(())
            })?;
            self.observe(|row|row.published());
        }
        Ok(json!({"content_version":version,"published":missing.is_empty(),"missing_asset_ids":missing}))
    }
    fn observe_transfer_response(&mut self,original:&mut UploadContinuation,action:&Action,response:&Response,has_ticket:bool)->Result<Option<UploadStep>> {
        original.validate(action,response)?;
        let previous_stage=original.stage;
        original.observe_response(response);
        if previous_stage!=original.stage {checkpoint(self.owner,&self.snapshot,original)?;}
        let step=original.decide(action,response,has_ticket)?;
        if matches!(step,Some(UploadStep::Completed)) {
            if let Response::Task {receipt:Some(receipt),..}=response {self.observe(|row|row.receipt(receipt));}
        }
        Ok(step)
    }
    fn observe_pending(&mut self,selected:&Selection)->Result<bool> {
        let Some((restored,slot))=find_pending_checkpoint(self.owner,&self.snapshot,selected)? else {return Ok(false);};
        if restored {self.observe(|row|row.incomplete());}
        let mut original=slot.lock().map_err(|_|STALE)?;
        self.observe(|row|row.task(&original.identity,&original.identity.idempotency_key,&original.asset.sha256));
        let action=Action::Query {identity:original.identity.clone()};
        let response=self.manage(&action,&original)?;
        match self.observe_transfer_response(&mut original,&action,&response,false)? {
            None|Some(UploadStep::Completed)=>Ok(true),
            _=>Err(BAD),
        }
    }
    fn upload(&mut self,selected:&Selection,id:&str,raw:&[u8])->Result<Value> {
        self.check()?;
        let asset=selected.content.assets.iter().find(|a|a.asset_id==id).ok_or(INVALID)?;
        if raw.len() as u64 != asset.byte_length || digest(raw)!=asset.sha256 {return Err("transfer.integrity");}
        let version=&selected.content.content_version;
        let expected=UploadContinuation::new(&self.session,version,asset)?;
        self.observe(|row|row.task(&expected.identity,&expected.identity.idempotency_key,&asset.sha256));
        let (restored,slot)=restore_checkpoint(self.owner,&self.snapshot,expected)?;
        if restored {self.observe(|row|row.incomplete());}
        let mut original=slot.lock().map_err(|_|STALE)?;
        let mut action=original.begin_action()?;
        let mut ticket=None;
        let mut response=self.manage(&action,&original)?;
        for _ in 0..24 {
            self.check()?;
            if let Response::Enqueued {binding,ticket:issued,..} | Response::Ticket {binding,ticket:issued}=&response {
                if binding.context.session_binding!=self.session.session_id {return Err(BAD);}
                original.validate(&action,&response)?;
                original.descriptor=Some(binding.descriptor.clone());
                checkpoint(self.owner,&self.snapshot,&original)?;
                ticket=Some(issued.clone());
            }
            match self.observe_transfer_response(&mut original,&action,&response,ticket.is_some())? {
                None=>return Ok(json!({"content_version":version,"asset_id":id,"completed":false,"byte_length":asset.byte_length})),
                Some(UploadStep::Control(next))=>{
                    if matches!(next,Action::FinishUpload {..}) {
                        // A restart after this durable boundary may only query the original finish.
                        original.stage=UploadStage::FinishPending;
                        checkpoint(self.owner,&self.snapshot,&original)?;
                    }
                    action=next;response=self.manage(&action,&original)?;
                }
                Some(UploadStep::Upload)=>{
                    let Response::VerifiedRanges {page}=&response else {return Err(BAD);};
                    let d=original.descriptor.clone().ok_or(BAD)?;
                    let ticket=ticket.as_ref().ok_or(BAD)?;
                    self.upload_ranges(&d,ticket,page,raw)?;
                    action=Action::Query {identity:original.identity.clone()};
                    response=self.manage(&action,&original)?;
                }
                Some(UploadStep::Completed)=>{
                    return Ok(json!({"content_version":version,"asset_id":id,"completed":true,"byte_length":asset.byte_length}));
                }
            }
        }
        Err("transfer.effect_uncertain")
    }

    fn upload_ranges(&mut self,d:&UnifiedTransferDescriptor,ticket:&TransferTaskTicket,
        page:&TransferVerifiedRangesPage,raw:&[u8])->Result<()> {
        let mut supplied=false;
        let mut cursor=UploadCursor::from_verified_pages(d,page.revision,CoreLimits::default(),|after| {
            if supplied || after.is_some() {return Err(CoreError::InvalidContract);}
            supplied=true;Ok(page.clone())
        }).map_err(|_|BAD)?;
        let mut source=SelectedBytes {descriptor:d,bytes:raw};
        self.check()?;
        let endpoint=self.endpoint.ok_or("remote.connection_failed")?;
        let pinned=pin_for_state(&self.snapshot.state)?;
        let runtime=tokio::runtime::Builder::new_current_thread().enable_all().build().map_err(|_|"transfer.source_unavailable")?;
        let deadline=tokio::time::Instant::now()+std::time::Duration::from_millis(
            ticket.expires_at_unix_ms.checked_sub(unix_time_ms()?).filter(|n|*n>0).ok_or("remote.session_expired")?.min(20_000));
        runtime.block_on(async {
            self.check()?;
            let binary=tokio::time::timeout_at(deadline,BinaryDataClient::connect(endpoint,&pinned,BinaryDataLimits::default()))
                .await.map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.source_unavailable")?;
            loop {
                self.check()?;
                let Some(chunk)=cursor.read_next(&mut source).map_err(|_|"transfer.integrity")? else {break;};
                if !chunk.already_verified {
                    self.check()?;
                    self.attempted.store(true,Ordering::Release);
                    self.observe(|row|row.range_attempt());
                    let range=BinaryRangeRequest {transfer_id:d.identity.transfer_id.clone(),object:d.sink.clone(),
                        direction:TransferDirection::Upload,offset:chunk.offset,length:chunk.bytes.len() as u32};
                    let staged=tokio::time::timeout_at(deadline,binary.upload(ticket.bearer.expose(),&range,&chunk.bytes,&chunk.sha256)).await;
                    self.check()?;
                    let staged=staged.map_err(|_|"transfer.effect_uncertain")?.map_err(|_|"transfer.effect_uncertain")?;
                    if staged!=chunk.sha256 {return Err("transfer.integrity");}
                    self.observe(|row|row.range_confirmed(chunk.bytes.len() as u64));
                } else {
                    self.observe(|row|row.range_skipped(chunk.bytes.len() as u64));
                }
                self.check()?;
            }
            if cursor.completed_sha256().map_err(|_|"transfer.integrity")?!=d.expected_sha256.as_deref().ok_or(BAD)? {return Err("transfer.integrity");}
            self.check()
        })
    }
}

fn result_envelope(result:Result<Value>,attempted:bool)->Value {
    match result {
        Ok(value)=>json!({"ok":true,"result":value}),
        Err(code)=>json!({"ok":false,"error":safe_diagnostic_code(code),
            "effect":if attempted {"unknown"} else {"no_effect"}}),
    }
}

/// A private fixed ABI: only a sealed local source supplies manifest/PNG and a
/// veto callback. Neither tickets, URLs, session grants nor paths enter here.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_identity_server_member_appearance(
    host:u64,input:*const u8,input_len:usize,png:*const u8,png_len:usize,
    source_check:Option<crate::appearance_upload::SourceCheck>,context:*mut c_void,
    output:*mut *mut u8,output_len:*mut usize,
)->i32 {
    let attempted=AtomicBool::new(false);
    DIAGNOSTICS.with(|rows|rows.borrow_mut().clear());
    DIAGNOSTIC_CONTEXT.with(|context|*context.borrow_mut()=None);
    let mut observation:Option<Arc<Mutex<crate::appearance_observation::PublicationObservation>>>=None;
    let mut observation_call="metadata";
    let mut projected=None;
    let result=std::panic::catch_unwind(std::panic::AssertUnwindSafe(||->Result<Value>{
        let bytes=unsafe {crate::input_bytes_with_limit(input,input_len,160*1024)}.ok_or(INVALID)?;
        let request:Input=serde_json::from_slice(bytes).map_err(|_| INVALID)?;
        let callback=source_check.ok_or(INVALID)?;
        let current=|| if unsafe {callback(context)}==0 {Ok(())} else {Err("pixel_room.appearance_selection_changed")};
        current()?;
        let owner=select(host,&request.owner_handle,request.epoch,Some(&request.current))?;
        let _publication=owner.publication_gate.lock().map_err(|_|STALE)?;
        let result=std::panic::catch_unwind(std::panic::AssertUnwindSafe(||->Result<Value>{
        // Reuse the original member refresh owner before starting a new pass.
        // Never replace a captured session in the middle of metadata or H2 I/O.
        let snapshot=ensure_authentication(&owner,Instant::now()+Duration::from_secs(15))?;
        current()?;
        let session=snapshot.session.clone();
        let selected=Selection::new(&request.manifest_json,&owner.scope.current.formal_person_id,session.member_id.as_deref().ok_or(STALE)?)?;
        let previous=owner.state.lock().map_err(|_|STALE)?.appearance_upload.clone();
        if let Some(previous)=previous {
            if previous.lock().map_err(|_|STALE)?.version!=selected.content.content_version {
                owner.state.lock().map_err(|_|STALE)?.appearance_upload=None;
            }
        }
        let candidate=new_observation(&selected,&session,snapshot.generation,owner.scope.current.generation,owner.epoch);
        if let Some(mut candidate)=candidate {
            if let Ok(mut state)=owner.state.lock() {
                let existing=state.appearance_observation.as_ref().and_then(|slot|slot.lock().ok().map(|row|row.clone()));
                if existing.as_ref().is_some_and(|row|row.same_binding(&candidate)) {
                    observation=state.appearance_observation.clone();
                } else {
                    // A new auth/cold observation cannot account for an earlier task's network work.
                    if existing.as_ref().is_some_and(|row|row.same_publication(&candidate))
                        || state.appearance_observation.is_some() && existing.is_none() || state.appearance_upload.is_some() {
                        candidate.incomplete();
                    }
                    if let Some(sequence)=state.appearance_observation_sequence.checked_add(1) {
                        if candidate.bind_instance(sequence) {
                            state.appearance_observation_sequence=sequence;
                            let slot=Arc::new(Mutex::new(candidate));
                            state.appearance_observation=Some(slot.clone()); observation=Some(slot);
                        } else {
                            state.appearance_observation_sequence=u64::MAX; state.appearance_observation=None;
                        }
                    } else { state.appearance_observation=None; }
                }
            }
        }
        let mut port=Port {owner:&owner,snapshot,session,current:&current,attempted:&attempted,endpoint:None,
            deadline:std::time::Instant::now()+std::time::Duration::from_secs(75),observation:observation.clone()};
        let result=if let Some(id)=request.asset_id {
            observation_call="upload";
            let raw=unsafe {crate::input_bytes_with_limit(png,png_len,crate::appearance_upload::MAX_ASSET_BYTES)}.ok_or(INVALID)?;
            port.upload(&selected,&id,raw)?
        } else {
            if png_len!=0 {return Err(INVALID);}
            port.metadata(&selected)?
        };
        port.check()?;
        Ok(json!({"owner_handle":owner.handle,"epoch":owner.epoch,"native_generation":owner.scope.current.generation,"result":result}))
        })).unwrap_or(Err("server.client_unavailable"));
        // Seal the call observation while the original publication gate is still held.
        projected=observation.as_ref().and_then(|slot| {
            let mut row=slot.lock().ok()?;
            if result.is_err() {row.incomplete();}
            row.snapshot(observation_call)
        });
        result
    })).unwrap_or(Err("server.client_unavailable"));
    let mut envelope=result_envelope(result,attempted.load(Ordering::Acquire));
    if let Some(row)=projected {envelope["appearance_observation"]=row;}
    DIAGNOSTICS.with(|rows|envelope["diagnostics"]=json!(std::mem::take(&mut *rows.borrow_mut())));
    unsafe {crate::response_with_limit(Ok(envelope),output,output_len,Some((32*1024,"transfer.effect_uncertain")))}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn server_appearance_failure_preserves_safe_cause_independently_of_unknown_effect() {
        for (code,expected) in [("server.client_remote_rejected","server.client_remote_rejected"),
            ("remote.response_binding_invalid","remote.response_binding_invalid"),
            ("transfer.effect_uncertain","transfer.effect_uncertain"),
            ("PRIVATE_REMOTE_BODY","server_member.operation_failed")] {
            for attempted in [false,true] {
                assert_eq!(result_envelope(Err(code),attempted),json!({"ok":false,"error":expected,
                    "effect":if attempted {"unknown"} else {"no_effect"}}));
            }
        }
    }
    fn session()->RemoteAuthenticatedSession {
        RemoteAuthenticatedSession {schema_version:REMOTE_AUTH_SESSION_SCHEMA_VERSION,session_id:"1".repeat(32),
            kind:RemoteAuthenticatedSessionKind::ServerMember,server_id:Some("2".repeat(32)),workspace_id:"3".repeat(32),
            person_id:"4".repeat(64),device_id:"5".repeat(32),member_id:Some("6".repeat(32)),
            granted_capabilities:vec!["pixel_room.appearance.write".into(),"pixel_room.read".into()],policy_generation:7,
            created_at_unix_ms:1,idle_expires_at_unix_ms:u64::MAX-1,expires_at_unix_ms:u64::MAX}
    }
    fn manifest(name:&str)->String {
        let sha="a".repeat(64);
        serde_json::to_string(&json!({"schema_version":1,"character":{"id":"synthetic-character","name":name,
            "image":{"kind":"asset","assetRef":&sha[..32],"width":2,"height":2},
            "contactPoints":{"idle":{"down":{"x":1.0,"y":-0.0}}}},
            "assets":[{"id":&sha[..32],"sha256":sha,"byte_length":64,"width":2,"height":2}],
            "contact_numbers":[{"action":"idle","direction":"down","x":"d:1.0","y":"d:-0.0"}]})).unwrap()
    }
    fn upload_fixture()->(UploadContinuation,Action,RemoteAuthenticatedSession,Vec<u8>) {
        let s=session();let raw=vec![7u8;131_089];let sha=digest(&raw);
        let asset=crate::pixel_appearance::AppearanceAssetDigest {asset_id:sha[..32].to_owned(),sha256:sha.clone(),byte_length:raw.len() as u64,mime_type:"image/png".into()};
        let mut original=UploadContinuation::new(&s,&"b".repeat(64),&asset).unwrap();
        let source=TransferObjectRef {domain:"pixel.appearance".into(),object_id:sha[..32].to_owned(),version:sha.clone(),binding_generation:1};
        let descriptor=UnifiedTransferDescriptor {identity:original.identity.clone(),direction:TransferDirection::Upload,source:source.clone(),
            sink:TransferObjectRef {object_id:"original-staging".into(),..source.clone()},total_bytes:raw.len() as u64,
            chunk_bytes:65_536,checksum_algorithm:TransferChecksumAlgorithm::Sha256,expected_sha256:Some(sha.clone())};
        original.descriptor=Some(descriptor);
        let enqueue=original.enqueue();
        (original,enqueue,s,raw)
    }
    fn status(original:&UploadContinuation,s:&RemoteAuthenticatedSession,state:UnifiedTransferState)->Response {
        let done=state==UnifiedTransferState::Completed;
        let d=original.descriptor.as_ref().unwrap();
        Response::Task {task:TransferTaskStatus {identity:original.identity.clone(),category:TransferTaskCategory::Appearance,
            direction:TransferDirection::Upload,state,total_bytes:original.asset.byte_length,
            verified_bytes:if done || state==UnifiedTransferState::Verifying {original.asset.byte_length} else {0},sent_bytes:if done {original.asset.byte_length} else {0},
            accepted_sequence:1,revision:9,display_name:None,owner:None,can_cancel:false,error:None},acceptance:None,
            receipt:done.then(||TransferCommitReceipt {identity:original.identity.clone(),status:TransferCommitStatus::Committed,
                object:d.sink.clone(),storage_owner:"host-storage-principal".into(),actor:TransferActor::ServerMember {
                    member_id:s.member_id.clone().unwrap(),device_id:s.device_id.clone()},size_bytes:original.asset.byte_length,
                sha256:original.asset.sha256.clone(),receipt_id:"e".repeat(32)})}
    }
    fn strict(original:&UploadContinuation,s:&RemoteAuthenticatedSession,action:&Action,response:&Response,has_ticket:bool)->Result<Option<UploadStep>> {
        validate_transfer_response(response,action,s,&s.device_id,1_000)?;
        original.decide(action,response,has_ticket)
    }
    #[test]
    fn server_upload_finish_response_always_queries_and_lost_finish_never_finishes_twice() {
        let (mut original,_,s,_)=upload_fixture();
        let query=Action::Query {identity:original.identity.clone()};
        let verifying=status(&original,&s,UnifiedTransferState::Verifying);
        let Some(UploadStep::Control(finish))=strict(&original,&s,&query,&verifying,true).unwrap() else {panic!("finish expected")};
        assert!(matches!(finish,Action::FinishUpload {expected_revision:9,..}));
        original.stage=UploadStage::FinishPending;
        for state in [UnifiedTransferState::Verifying,UnifiedTransferState::Committing,UnifiedTransferState::Completed] {
            assert_eq!(strict(&original,&s,&finish,&status(&original,&s,state),false).unwrap(),Some(UploadStep::Control(query.clone())));
        }
        for state in [UnifiedTransferState::Admitted,UnifiedTransferState::Transferring,UnifiedTransferState::Verifying,UnifiedTransferState::Committing] {
            let mut response=status(&original,&s,state);
            let Response::Task {task,..}=&mut response else {unreachable!()};task.verified_bytes=task.total_bytes;
            assert_eq!(strict(&original,&s,&query,&response,false).unwrap(),None);
            let Response::Task {task,..}=&mut response else {unreachable!()};task.verified_bytes-=1;
            assert!(strict(&original,&s,&query,&response,false).is_err());
        }
        for state in [UnifiedTransferState::Queued,UnifiedTransferState::Disconnected,UnifiedTransferState::Paused,UnifiedTransferState::EffectUncertain] {
            let mut response=status(&original,&s,state);
            let Response::Task {task,..}=&mut response else {unreachable!()};task.verified_bytes=task.total_bytes;
            assert!(strict(&original,&s,&query,&response,false).is_err());
        }
        let mut bad=status(&original,&s,UnifiedTransferState::Completed);
        let Response::Task {task,..}=&mut bad else {unreachable!()};task.state=UnifiedTransferState::Verifying;
        assert!(strict(&original,&s,&query,&bad,false).is_err());
        assert_eq!(strict(&original,&s,&query,&verifying,false).unwrap(),None);
        assert_eq!(strict(&original,&s,&query,&status(&original,&s,UnifiedTransferState::Completed),false).unwrap(),Some(UploadStep::Completed));
    }
    #[test]
    fn server_upload_receiving_rebinds_current_session_but_finish_pending_only_queries() {
        let (mut original,_,s,_)=upload_fixture();
        let identity=original.identity.clone();
        let query=Action::Query {identity:identity.clone()};
        let mut changed=s.clone();changed.session_id="f".repeat(32);
        assert_eq!(original.begin_action().unwrap(),query);
        for state in [UnifiedTransferState::Queued,UnifiedTransferState::Admitted,UnifiedTransferState::Transferring] {
            let mut response=status(&original,&changed,state);
            let Response::Task {task,..}=&mut response else {unreachable!()};
            task.sent_bytes=task.total_bytes;
            assert_eq!(strict(&original,&changed,&query,&response,false).unwrap(),Some(UploadStep::Control(Action::RenewTicket {identity:identity.clone()})));
            assert_eq!(strict(&original,&changed,&query,&response,true).unwrap(),Some(UploadStep::Control(Action::VerifiedRanges {
                identity:identity.clone(),expected_revision:9,after_offset:None,limit:256})));
        }
        assert_eq!(strict(&original,&changed,&query,&status(&original,&changed,UnifiedTransferState::Disconnected),false).unwrap(),
            Some(UploadStep::Control(Action::Resume {identity:identity.clone(),expected_revision:9})));
        for state in [UnifiedTransferState::Committing,UnifiedTransferState::EffectUncertain] {
            let response=status(&original,&changed,state);original.observe_response(&response);
            assert_eq!(original.stage,UploadStage::FinishPending);
            assert_eq!(original.begin_action().unwrap(),query);
            assert_eq!(strict(&original,&changed,&query,&status(&original,&changed,UnifiedTransferState::Verifying),true).unwrap(),None);
            assert!(strict(&original,&changed,&query,&response,true).is_err());
        }
    }
    #[test]
    fn server_checkpoint_legacy_none_reuses_exact_enqueue_and_some_only_observes() {
        let (original,enqueue,s,_)=upload_fixture();
        let row=UploadCheckpoint {schema_version:1,source_digest:source_digest(&s).unwrap(),session_digest:original.session_digest.clone(),
            identity:original.identity.clone(),version:original.version.clone(),asset:original.asset.clone(),descriptor:original.descriptor.clone(),stage:None};
        let encoded=serde_json::to_string(&row).unwrap();
        assert!(!encoded.contains(&s.session_id));
        for field in ["session_id", "bearer", "ticket_id", "account_grant", "password"] {assert!(!encoded.contains(field));}
        let decoded:UploadCheckpoint=serde_json::from_str(&encoded).unwrap();
        let restored=restore_original(decoded,&s).unwrap();
        assert_eq!(restored.stage,UploadStage::FinishPending);
        let query=restored.begin_action().unwrap();
        assert_eq!(query,Action::Query {identity:original.identity.clone()});
        assert!(strict(&restored,&s,&query,&status(&original,&s,UnifiedTransferState::Transferring),false).is_err());
        assert_eq!(strict(&restored,&s,&query,&status(&original,&s,UnifiedTransferState::Completed),false).unwrap(),Some(UploadStep::Completed));
        let mut missing=row.clone();missing.descriptor=None;
        let restored=restore_original(missing,&s).unwrap();
        assert_eq!(restored.stage,UploadStage::Receiving);assert_eq!(restored.begin_action().unwrap(),enqueue);
        assert_eq!(serde_json::to_vec(&restored.enqueue()).unwrap(),serde_json::to_vec(&enqueue).unwrap());
        assert_eq!(strict(&restored,&s,&query,&status(&original,&s,UnifiedTransferState::Completed),false).unwrap(),Some(UploadStep::Completed));
        assert!(restored.descriptor.is_none());
        for field in ["source","identity","asset","descriptor"] {
            let mut wrong=row.clone();
            match field {
                "source"=>wrong.source_digest="f".repeat(64),
                "identity"=>wrong.identity.source_id="f".repeat(32),
                "asset"=>wrong.asset.byte_length+=1,
                _=>wrong.descriptor.as_mut().unwrap().source.version="f".repeat(64),
            }
            assert!(restore_original(wrong,&s).is_err(),"{field}");
        }
        let mut another=s.clone();another.device_id="f".repeat(32);
        assert!(restore_original(row,&another).is_err());
    }
    #[test]
    fn server_checkpoint_receiving_cold_recovery_keeps_full_operation_and_fingerprint() {
        let (original,enqueue,s,_)=upload_fixture();
        let mut changed=s.clone();changed.session_id="f".repeat(32);
        for descriptor in [None,original.descriptor.clone()] {
            let mut row=checkpoint_row(&original,&s).unwrap();row.descriptor=descriptor;
            let restored=restore_original(serde_json::from_slice(&serde_json::to_vec(&row).unwrap()).unwrap(),&changed).unwrap();
            assert_eq!(restored.stage,UploadStage::Receiving);
            assert_eq!(restored.identity,original.identity);
            assert_eq!(restored.identity.idempotency_key.len(),64);
            assert_eq!(serde_json::to_vec(&restored.enqueue()).unwrap(),serde_json::to_vec(&enqueue).unwrap());
            assert_eq!(restored.session_digest,original.session_digest);
            if restored.descriptor.is_none() {assert_eq!(restored.begin_action().unwrap(),enqueue);}
            else {
                let query=restored.begin_action().unwrap();
                assert_eq!(query,Action::Query {identity:original.identity.clone()});
                assert_eq!(strict(&restored,&changed,&query,&status(&original,&changed,UnifiedTransferState::Transferring),false).unwrap(),
                    Some(UploadStep::Control(Action::RenewTicket {identity:original.identity.clone()})));
            }
        }
    }
    #[test]
    fn server_checkpoint_keyed_selection_and_terminal_records_cannot_be_reset_by_legacy() {
        let fixture=super::super::tests::Fixture::new();let owner=fixture.owner();
        let (mut original,_,s,_)=upload_fixture();
        let legacy=metadata_path(&owner.scope,s.server_id.as_deref().unwrap(),&s.workspace_id).with_extension("appearance.json");
        let mut legacy_row=checkpoint_row(&original,&s).unwrap();
        legacy_row.schema_version=1;legacy_row.stage=None;legacy_row.descriptor=None;
        save_checkpoint(&owner,&legacy,&legacy_row,&||owner.check()).unwrap();
        let legacy_bytes=fs::read(&legacy).unwrap();
        migrate_checkpoint(&owner,&legacy,&s,&||owner.check()).unwrap();
        let path=keyed_checkpoint_path(&legacy,&original.identity.idempotency_key);
        let restored=restore_original(read_checkpoint(&path).unwrap().unwrap(),&s).unwrap();
        assert_eq!(restored.stage,UploadStage::Receiving);assert!(restored.descriptor.is_none());

        let next=UploadContinuation::new(&s,&"c".repeat(64),&original.asset).unwrap();
        let next_path=keyed_checkpoint_path(&legacy,&next.identity.idempotency_key);
        save_checkpoint(&owner,&next_path,&checkpoint_row(&next,&s).unwrap(),&||owner.check()).unwrap();
        assert_ne!(path,next_path);assert!(path.file_name().unwrap().to_str().unwrap().contains(&original.identity.idempotency_key));
        assert_eq!(restore_original(read_checkpoint(&next_path).unwrap().unwrap(),&s).unwrap().begin_action().unwrap(),next.enqueue());
        for stage in [UploadStage::FinishPending,UploadStage::Completed,UploadStage::Failed,UploadStage::Cancelled,UploadStage::Revoked] {
            original.stage=stage;
            save_checkpoint(&owner,&path,&checkpoint_row(&original,&s).unwrap(),&||owner.check()).unwrap();
            let bytes=fs::read(&path).unwrap();
            migrate_checkpoint(&owner,&legacy,&s,&||owner.check()).unwrap();
            assert_eq!(fs::read(&path).unwrap(),bytes);
            assert_eq!(fs::read(&legacy).unwrap(),legacy_bytes);
            let restored=restore_original(read_checkpoint(&path).unwrap().unwrap(),&s).unwrap();
            assert_eq!(restored.stage,stage);assert_eq!(restored.identity,original.identity);
            if stage.terminal() {assert_eq!(restored.begin_action().unwrap_err(),"transfer.invalid_state");}
            else {
                let query=restored.begin_action().unwrap();
                assert_eq!(query,Action::Query {identity:original.identity.clone()});
                if stage==UploadStage::FinishPending {
                    assert_eq!(strict(&restored,&s,&query,&status(&original,&s,UnifiedTransferState::Verifying),false).unwrap(),None);
                } else {assert!(strict(&restored,&s,&query,&status(&original,&s,UnifiedTransferState::Verifying),false).is_err());}
            }
            assert_eq!(restore_original(read_checkpoint(&next_path).unwrap().unwrap(),&s).unwrap().stage,UploadStage::Receiving);
        }
        let mut conflict=legacy_row;conflict.asset.byte_length+=1;
        save_checkpoint(&owner,&legacy,&conflict,&||owner.check()).unwrap();
        let terminal=fs::read(&path).unwrap();
        assert!(migrate_checkpoint(&owner,&legacy,&s,&||owner.check()).is_err());
        assert_eq!(fs::read(&path).unwrap(),terminal);
    }
    #[test]
    fn server_finish_pending_checkpoints_settle_before_metadata_without_creating_new_operations() {
        let fixture=super::super::tests::Fixture::new();let owner=fixture.owner();
        let (state,_)=super::super::tests::signed_state(&fixture);*owner.state.lock().unwrap()=state;
        let snapshot=auth_snapshot(&owner).unwrap();let s=snapshot.session.clone();
        let mut input:Value=serde_json::from_str(&manifest("Synthetic pending receipts")).unwrap();
        for (direction,sha) in [("up","b".repeat(64)),("left","c".repeat(64))] {
            input["character"]["directionImages"][direction]=json!({"kind":"asset","assetRef":&sha[..32],"width":2,"height":2});
            input["assets"].as_array_mut().unwrap().push(json!({"id":&sha[..32],"sha256":sha,"byte_length":64,"width":2,"height":2}));
        }
        let selected=Selection::new(&serde_json::to_string(&input).unwrap(),&s.person_id,s.member_id.as_deref().unwrap()).unwrap();
        let legacy=legacy_checkpoint_path(&owner,&snapshot);
        assert!(find_pending_checkpoint(&owner,&snapshot,&selected).unwrap().is_none());
        for asset in &selected.content.assets {
            let original=UploadContinuation::new(&s,&selected.content.content_version,asset).unwrap();
            assert!(!keyed_checkpoint_path(&legacy,&original.identity.idempotency_key).exists());
        }
        let mut originals=Vec::new();
        for asset in &selected.content.assets {
            let mut original=UploadContinuation::new(&s,&selected.content.content_version,asset).unwrap();
            let source=TransferObjectRef {domain:"pixel.appearance".into(),object_id:asset.asset_id.clone(),version:asset.sha256.clone(),binding_generation:1};
            original.descriptor=Some(UnifiedTransferDescriptor {identity:original.identity.clone(),direction:TransferDirection::Upload,
                source:source.clone(),sink:TransferObjectRef {object_id:format!("original-staging-{}",asset.asset_id),..source},
                total_bytes:asset.byte_length,chunk_bytes:65_536,checksum_algorithm:TransferChecksumAlgorithm::Sha256,expected_sha256:Some(asset.sha256.clone())});
            original.stage=UploadStage::FinishPending;checkpoint(&owner,&snapshot,&original).unwrap();originals.push(original);
        }
        let mut legacy_row=checkpoint_row(&originals[0],&s).unwrap();legacy_row.schema_version=1;legacy_row.stage=None;
        save_checkpoint(&owner,&legacy,&legacy_row,&||owner.check()).unwrap();let legacy_bytes=fs::read(&legacy).unwrap();
        let mut other_version=UploadContinuation::new(&s,&"d".repeat(64),&selected.content.assets[0]).unwrap();
        other_version.stage=UploadStage::FinishPending;checkpoint(&owner,&snapshot,&other_version).unwrap();
        let mut other_source=s.clone();other_source.member_id=Some("f".repeat(32));
        let mut foreign=UploadContinuation::new(&other_source,&selected.content.content_version,&selected.content.assets[0]).unwrap();
        foreign.stage=UploadStage::FinishPending;
        let foreign_path=keyed_checkpoint_path(&legacy,&foreign.identity.idempotency_key);
        save_checkpoint(&owner,&foreign_path,&checkpoint_row(&foreign,&other_source).unwrap(),&||owner.check()).unwrap();
        let foreign_bytes=fs::read(&foreign_path).unwrap();
        owner.state.lock().unwrap().appearance_upload=Some(Arc::new(Mutex::new(originals[2].clone())));
        let mut row=new_observation(&selected,&s,snapshot.generation,owner.scope.current.generation,owner.epoch).unwrap();
        row.summary(3,false);let observation=Arc::new(Mutex::new(row));let attempted=AtomicBool::new(false);
        let current=||owner.check();
        let mut port=Port {owner:&owner,snapshot:snapshot.clone(),session:s.clone(),current:&current,attempted:&attempted,
            deadline:Instant::now()+Duration::from_secs(75),endpoint:None,observation:Some(observation.clone())};

        let (restored,slot)=find_pending_checkpoint(&owner,&snapshot,&selected).unwrap().unwrap();assert!(!restored);
        {
            let mut original=slot.lock().unwrap();assert_eq!(original.identity,originals[2].identity);
            let query=original.begin_action().unwrap();assert!(matches!(query,Action::Query {..}));
            let response=status(&original,&s,UnifiedTransferState::Verifying);
            assert_eq!(strict(&original,&s,&query,&response,false).unwrap(),None);
            port.observe(|row|row.task(&original.identity,&original.identity.idempotency_key,&original.asset.sha256));
            assert_eq!(port.observe_transfer_response(&mut original,&query,&response,false).unwrap(),None);
            assert_eq!(restore_original(read_checkpoint(&keyed_checkpoint_path(&legacy,&original.identity.idempotency_key)).unwrap().unwrap(),&s).unwrap().stage,UploadStage::FinishPending);
        }
        let pending=observation.lock().unwrap().snapshot("metadata").unwrap();
        assert_eq!(pending["remaining_missing_asset_count"],3);assert_eq!(pending["published"],false);
        assert!(pending["publication_payload_bytes"].is_null() && pending["receipt_digest"].is_null());

        // Selection is independent of Host missing: each step observes only the original Query.
        for index in [2usize,0,1] {
            let (restored,slot)=find_pending_checkpoint(&owner,&snapshot,&selected).unwrap().unwrap();
            assert_eq!(restored,index!=2);if restored {port.observe(|row|row.incomplete());}
            let mut original=slot.lock().unwrap();assert_eq!(original.identity,originals[index].identity);
            let query=original.begin_action().unwrap();assert!(matches!(query,Action::Query {..}));
            let response=status(&original,&s,UnifiedTransferState::Completed);
            assert_eq!(strict(&original,&s,&query,&response,false).unwrap(),Some(UploadStep::Completed));
            port.observe(|row|row.task(&original.identity,&original.identity.idempotency_key,&original.asset.sha256));
            assert_eq!(port.observe_transfer_response(&mut original,&query,&response,false).unwrap(),Some(UploadStep::Completed));
            assert_eq!(restore_original(read_checkpoint(&keyed_checkpoint_path(&legacy,&original.identity.idempotency_key)).unwrap().unwrap(),&s).unwrap().stage,UploadStage::Completed);
            let result=observation.lock().unwrap().snapshot("metadata").unwrap();
            assert_eq!(result["remaining_missing_asset_count"],3);assert_eq!(result["published"],false);
            assert!(result["publication_payload_bytes"].is_null() && result["receipt_digest"].as_str().is_some_and(|value|validate_transfer_sha256(value).is_ok()));
        }
        assert!(find_pending_checkpoint(&owner,&snapshot,&selected).unwrap().is_none());
        for original in &originals {
            let row=read_checkpoint(&keyed_checkpoint_path(&legacy,&original.identity.idempotency_key)).unwrap().unwrap();
            assert_eq!(restore_original(row,&s).unwrap().stage,UploadStage::Completed);
        }
        assert_eq!(fs::read(&legacy).unwrap(),legacy_bytes);assert_eq!(fs::read(&foreign_path).unwrap(),foreign_bytes);
        assert_eq!(restore_original(read_checkpoint(&keyed_checkpoint_path(&legacy,&other_version.identity.idempotency_key)).unwrap().unwrap(),&s).unwrap().stage,UploadStage::FinishPending);
        assert!(!attempted.load(Ordering::Acquire));
    }
    #[test]
    fn server_upload_ticket_queries_then_reads_exact_verified_ranges_before_bytes() {
        let (original,enqueue,s,_)=upload_fixture();let d=original.descriptor.as_ref().unwrap();
        let ticket=serde_json::from_value(json!({"ticket_id":"original-ticket","bearer":"c".repeat(64),"expires_at_unix_ms":60_000})).unwrap();
        let response=Response::Enqueued {binding:TransferTaskBinding {descriptor:d.clone(),context:AuthenticatedTransferContext {
            source_id:s.workspace_id.clone(),actor:TransferActor::ServerMember {member_id:s.member_id.clone().unwrap(),device_id:s.device_id.clone()},
            session_binding:s.session_id.clone(),connection_epoch:s.policy_generation},expires_at_unix_ms:90_000},
            ticket,task:match status(&original,&s,UnifiedTransferState::Admitted) {Response::Task {task,..}=>task,_=>unreachable!()}};
        let Some(UploadStep::Control(query))=strict(&original,&s,&enqueue,&response,true).unwrap() else {panic!("query expected")};
        assert_eq!(query,Action::Query {identity:original.identity.clone()});
        let Some(UploadStep::Control(ranges))=strict(&original,&s,&query,&status(&original,&s,UnifiedTransferState::Transferring),true).unwrap() else {panic!("ranges expected")};
        assert_eq!(ranges,Action::VerifiedRanges {identity:original.identity.clone(),expected_revision:9,after_offset:None,limit:256});
        let page=Response::VerifiedRanges {page:TransferVerifiedRangesPage {identity:original.identity.clone(),revision:9,chunks:vec![],next_after_offset:None}};
        assert_eq!(strict(&original,&s,&ranges,&page,true).unwrap(),Some(UploadStep::Upload));
        assert!(strict(&original,&s,&ranges,&page,false).is_err());
        let mut bad=page;let Response::VerifiedRanges {page}=&mut bad else {unreachable!()};page.revision=10;
        assert!(strict(&original,&s,&ranges,&bad,true).is_err());
    }
    #[test]
    fn server_upload_sparse_cursor_sends_only_missing_ranges_and_hashes_all_local_bytes() {
        let (original,_,_,raw)=upload_fixture();let d=original.descriptor.as_ref().unwrap();
        let verified=VerifiedTransferChunk {offset:65_536,length:65_536,sha256:digest(&raw[65_536..131_072])};
        let page=TransferVerifiedRangesPage {identity:original.identity.clone(),revision:9,chunks:vec![verified],next_after_offset:None};
        let mut cursor=UploadCursor::from_verified_pages(d,9,CoreLimits::default(),|after| {assert!(after.is_none());Ok(page.clone())}).unwrap();
        let mut source=SelectedBytes {descriptor:d,bytes:&raw};let mut sent=Vec::new();let mut checked=0;
        while let Some(chunk)=cursor.read_next(&mut source).unwrap() {checked+=1;if !chunk.already_verified {sent.push((chunk.offset,chunk.bytes.len()));}}
        assert_eq!(sent,vec![(0,65_536),(131_072,17)]);assert_eq!(checked,3);
        assert_eq!(cursor.completed_sha256().unwrap(),original.asset.sha256);
        let mut bad=page;bad.chunks[0].sha256="f".repeat(64);
        let mut cursor=UploadCursor::from_verified_pages(d,9,CoreLimits::default(),|_|Ok(bad.clone())).unwrap();
        assert!(cursor.read_next(&mut source).unwrap().is_some());assert!(cursor.read_next(&mut source).is_err());
    }
    #[test]
    fn server_appearance_observation_counts_original_sparse_cursor_and_metadata_only_zero() {
        let (original,_,s,raw)=upload_fixture(); let d=original.descriptor.as_ref().unwrap();
        let manifest_for=|name| {
            let mut value:Value=serde_json::from_str(&manifest(name)).unwrap();
            value["assets"][0]["id"]=json!(original.asset.asset_id);
            value["assets"][0]["sha256"]=json!(original.asset.sha256);
            value["assets"][0]["byte_length"]=json!(original.asset.byte_length);
            value["character"]["image"]["assetRef"]=json!(original.asset.asset_id);
            value.to_string()
        };
        let selected=Selection::new(&manifest_for("Original"),&s.person_id,s.member_id.as_deref().unwrap()).unwrap();
        let mut observation=new_observation(&selected,&s,7,3,9).unwrap();
        observation.summary(1,false);
        observation.task(&original.identity,&original.identity.idempotency_key,&original.asset.sha256);
        let page=TransferVerifiedRangesPage {identity:original.identity.clone(),revision:9,
            chunks:vec![VerifiedTransferChunk {offset:65_536,length:65_536,sha256:digest(&raw[65_536..131_072])}],next_after_offset:None};
        let mut cursor=UploadCursor::from_verified_pages(d,9,CoreLimits::default(),|_|Ok(page.clone())).unwrap();
        let mut source=SelectedBytes {descriptor:d,bytes:&raw};
        while let Some(chunk)=cursor.read_next(&mut source).unwrap() {
            if chunk.already_verified {observation.range_skipped(chunk.bytes.len() as u64);}
            else {observation.range_attempt();observation.range_confirmed(chunk.bytes.len() as u64);}
        }
        assert_eq!(cursor.completed_sha256().unwrap(),original.asset.sha256);
        let query=Action::Query {identity:original.identity.clone()};
        let response=status(&original,&s,UnifiedTransferState::Completed);
        assert_eq!(strict(&original,&s,&query,&response,false).unwrap(),Some(UploadStep::Completed));
        if let Response::Task {receipt:Some(receipt),..}=&response {observation.receipt(receipt);}
        observation.summary(0,true);
        let row=observation.snapshot("metadata").unwrap();
        assert_eq!(row["upload_call_count"],2); assert_eq!(row["confirmed_payload_bytes"],65_553);
        assert_eq!(row["verified_skip_payload_bytes"],65_536); assert_eq!(row["publication_payload_bytes"],65_553);
        assert_eq!(row["first_missing_asset_count"],1); assert_eq!(row["remaining_missing_asset_count"],0);
        assert_eq!(row["native_scope_complete"],true); assert!(row["receipt_digest"].as_str().is_some());
        let metadata=Selection::new(&manifest_for("Metadata only"),&s.person_id,s.member_id.as_deref().unwrap()).unwrap();
        assert_eq!(metadata.content.assets,selected.content.assets);
        let mut zero=new_observation(&metadata,&s,7,3,9).unwrap();
        assert!(!zero.same_scope(&observation)); zero.summary(0,false); zero.published();
        let row=zero.snapshot("metadata").unwrap();
        assert_eq!(row["content_version"],metadata.content.content_version);
        assert_eq!(row["manifest_sha256"],crate::appearance_observation::bytes_digest(metadata.encoded.as_bytes()));
        assert_eq!(row["native_scope_complete"],true); assert_eq!(row["publication_payload_bytes"],0);
        let mut changed_auth=new_observation(&metadata,&s,8,3,9).unwrap();
        assert!(changed_auth.same_publication(&zero)); assert!(!changed_auth.same_scope(&zero));
        changed_auth.incomplete(); changed_auth.summary(0,true);
        assert!(changed_auth.snapshot("metadata").unwrap()["publication_payload_bytes"].is_null());
    }
    #[test]
    fn server_upload_completed_receipt_must_match_original_asset_sink_actor_and_identity() {
        let (mut original,_,s,_)=upload_fixture();original.stage=UploadStage::FinishPending;
        let query=Action::Query {identity:original.identity.clone()};
        for field in ["hash","size","sink","actor","identity","missing"] {
            let mut response=status(&original,&s,UnifiedTransferState::Completed);
            let Response::Task {receipt,..}=&mut response else {unreachable!()};
            match field {
                "hash"=>receipt.as_mut().unwrap().sha256="f".repeat(64),
                "size"=>receipt.as_mut().unwrap().size_bytes+=1,
                "sink"=>receipt.as_mut().unwrap().object.object_id="other-staging".into(),
                "actor"=>receipt.as_mut().unwrap().actor=TransferActor::ServerMember {member_id:"f".repeat(32),device_id:s.device_id.clone()},
                "identity"=>receipt.as_mut().unwrap().identity.idempotency_key="other-operation".into(),
                _=>*receipt=None,
            }
            assert!(strict(&original,&s,&query,&response,false).is_err(),"{field}");
        }
    }
    #[test]
    fn server_upload_without_descriptor_accepts_only_original_completed_receipt_without_inventing_sink() {
        let (original,_,s,_)=upload_fixture();
        let response=status(&original,&s,UnifiedTransferState::Completed);
        let mut missing=original.clone();missing.descriptor=None;missing.stage=UploadStage::FinishPending;
        let query=missing.begin_action().unwrap();
        let Response::Task {receipt:Some(receipt),..}=&response else {unreachable!()};
        assert_ne!(receipt.storage_owner,s.workspace_id);
        assert_eq!(strict(&missing,&s,&query,&response,false).unwrap(),Some(UploadStep::Completed));
        assert!(missing.descriptor.is_none());
        for field in ["hash","size","domain","version","generation","actor","identity","state","category","direction","missing"] {
            let mut bad=response.clone();
            let Response::Task {task,receipt,..}=&mut bad else {unreachable!()};
            match field {
                "hash"=>receipt.as_mut().unwrap().sha256="f".repeat(64),
                "size"=>receipt.as_mut().unwrap().size_bytes+=1,
                "domain"=>receipt.as_mut().unwrap().object.domain="other.domain".into(),
                "version"=>receipt.as_mut().unwrap().object.version="f".repeat(64),
                "generation"=>receipt.as_mut().unwrap().object.binding_generation=2,
                "actor"=>receipt.as_mut().unwrap().actor=TransferActor::ServerMember {member_id:"f".repeat(32),device_id:s.device_id.clone()},
                "identity"=>receipt.as_mut().unwrap().identity.idempotency_key="other-operation".into(),
                "state"=>task.state=UnifiedTransferState::Transferring,
                "category"=>task.category=TransferTaskCategory::File,
                "direction"=>task.direction=TransferDirection::Download,
                _=>*receipt=None,
            }
            assert!(strict(&missing,&s,&query,&bad,false).is_err(),"{field}");
        }
        for state in [UnifiedTransferState::Failed,UnifiedTransferState::Cancelled,UnifiedTransferState::Revoked] {
            let mut receiving=original.clone();let response=status(&original,&s,state);
            receiving.observe_response(&response);
            assert!(receiving.stage.terminal());assert!(receiving.begin_action().is_err());
        }
    }
    #[test]
    fn server_metadata_already_complete_stage_stops_after_first_fragment_and_validates_missing_closure() {
        let s=session();let selected=Selection::new(&manifest("Default"),&s.person_id,s.member_id.as_deref().unwrap()).unwrap();
        let complete=json!({"complete":true,"missing_asset_ids":[selected.content.assets[0].asset_id]});
        let mut sent=0;
        for _ in content_parts(&"x".repeat(50_000)).unwrap() {
            sent+=1;if part_completion(&selected,&complete).unwrap().is_some() {break;}
        }
        assert_eq!(sent,1);
        assert!(part_completion(&selected,&json!({"complete":false,"missing_asset_ids":[]})).unwrap().is_none());
        for bad in [json!({"complete":true,"missing_asset_ids":["f".repeat(32)]}),
            json!({"complete":false,"missing_asset_ids":[selected.content.assets[0].asset_id]}),
            json!({"complete":true,"missing_asset_ids":[selected.content.assets[0].asset_id,selected.content.assets[0].asset_id]})] {
            assert!(part_completion(&selected,&bad).is_err());
        }
    }
    #[test]
    fn server_member_appearance_projects_native_owner_and_same_version_without_personal_admission() {
        let raw=manifest("Default");
        let s=session();
        let selected=Selection::new(&raw,&s.person_id,s.member_id.as_deref().unwrap()).unwrap();
        let pure=crate::pixel_appearance::prepare_owned_manifest(raw.as_bytes(),&s.person_id).unwrap();
        assert_eq!(selected.content.content_version,pure.content_version);
        let encoded:Value=serde_json::from_str(&selected.encoded).unwrap();
        assert_eq!(encoded["character"]["ownerId"],s.person_id);
        assert_eq!(encoded["assets"][0]["owner_member_id"],s.member_id.as_deref().unwrap());
        assert!(selected.encoded.contains("-0.0"));
        let renamed=Selection::new(&manifest("Metadata only"),&s.person_id,s.member_id.as_deref().unwrap()).unwrap();
        assert_ne!(renamed.content.content_version,selected.content.content_version);
        assert_eq!(renamed.content.assets,selected.content.assets);
        let restored=Selection::new(&raw,&s.person_id,s.member_id.as_deref().unwrap()).unwrap();
        assert_eq!(restored.content.content_version,selected.content.content_version);
        let mut forged:Value=serde_json::from_str(&raw).unwrap();forged["character"]["ownerId"]=json!("f".repeat(64));
        assert!(Selection::new(&forged.to_string(),&s.person_id,s.member_id.as_deref().unwrap()).is_err());
    }
    #[test]
    fn server_member_appearance_fixed_resource_authority_and_stable_mutation_keys() {
        let s=session();
        let probe=resource_request(&s,"pixel_room.appearance.own_probe",json!({"content_version":"a".repeat(64)})).unwrap();
        assert_eq!(probe.effect,RemoteRequestEffect::ReadOnly);assert!(probe.idempotency.is_none());
        let args=json!({"content_version":"a".repeat(64),"expected_version":null});
        let commit=resource_request(&s,"pixel_room.appearance.publish.commit",args.clone()).unwrap();
        let again=resource_request(&s,"pixel_room.appearance.publish.commit",args).unwrap();
        assert_eq!(commit.idempotency,again.idempotency);
        assert_eq!(commit.operation,WORKSPACE_REMOTE_RESOURCE_INVOKE_OPERATION);
        assert_eq!(commit.payload["content_id"],"server.pixel_room");
        assert_eq!(commit.scope,RemoteRequestScope::Session {session_id:s.session_id.clone()});
        for forbidden in ["pdi.appearance.publish.commit","pixel_room.appearance.publish.chunk","pixel_room.world_presence_update"] {
            assert!(resource_request(&s,forbidden,json!({})).is_err());
        }
        let mut personal=s.clone();personal.kind=RemoteAuthenticatedSessionKind::TrustedDevice;
        personal.server_id=None;personal.member_id=None;
        assert!(resource_request(&personal,"pixel_room.appearance.own_probe",json!({})).is_err());
        let mut no_read=s.clone();no_read.granted_capabilities=vec!["pixel_room.appearance.write".into()];
        assert!(resource_request(&no_read,"pixel_room.appearance.own_probe",json!({})).is_err());
        let mut no_write=s;no_write.granted_capabilities=vec!["pixel_room.read".into()];
        assert!(resource_request(&no_write,"pixel_room.appearance.publish.commit",json!({})).is_err());
    }
}
