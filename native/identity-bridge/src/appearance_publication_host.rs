//! Private adapters of the original Host's one captured Personal session.
use super::*;
use crate::appearance_transfer::{AppearanceRecoveryObservation, PreparedAppearanceRecoveryQuery};

pub(super) struct ReadonlyAppearanceArchive {
    publication_handle: String,
    publication: AppearancePublicationOwner,
    tasks: Vec<ReadonlyAppearanceTask>,
    prepared: Option<ReadonlyAppearancePrepared>,
    cursor: usize,
}

struct ReadonlyAppearanceTask {
    original: CapturedAppearanceTask,
    observation: Option<AppearanceRecoveryObservation>,
}

struct ReadonlyAppearancePrepared {
    handle: String,
    index: usize,
    query: PreparedAppearanceRecoveryQuery,
}

impl Host {
    /// Only continuous-identity session retirement calls this. Moving only
    /// immutable correlation drops/revokes every original upload and endpoint.
    pub(super) fn retire_appearance_into_readonly(&mut self) {
        let Some(mut slot) = self.appearance_control.take() else { return; };
        let Some((handle, publication)) = slot.publication.take() else { return; };
        if publication.is_published() || self.appearance_recovery.is_some() { return; }
        let tasks = slot.tasks.into_values()
            .filter(|task| task.publication_handle.as_deref() == Some(handle.as_str()) && task.captured.has_observed_remote_task())
            .take(APPEARANCE_TASK_SLOTS)
            .map(|task| ReadonlyAppearanceTask { original: task.captured, observation: None }).collect();
        self.appearance_recovery = Some(ReadonlyAppearanceArchive {
            publication_handle: handle, publication, tasks, prepared: None, cursor: 0,
        });
    }

    fn authorize_appearance_recovery_transport(&self, current: &CurrentBinding, owner: &str, capture: &str)
        -> Result<CapturedAppearanceSession> {
        let captured = self.authorize_appearance_capture(current, owner, capture, now_ms()?)?;
        let slot = self.appearance_slot(owner, capture)?;
        let endpoint = slot.endpoint.as_ref().ok_or("workspace.appearance_transport_stale")?;
        if slot.transport_epoch != Some(endpoint.data.epoch) { return Err("workspace.appearance_transport_stale".into()); }
        endpoint.check_peer(self.workspace_peers.get(captured.peer_handle()).ok_or("workspace.peer_handle_stale")?)?;
        Ok(captured)
    }

    pub(super) fn prepare_appearance_recovery(&mut self, current: &CurrentBinding, owner: &str, capture: &str)
        -> Result<Value> {
        let captured = self.authorize_appearance_recovery_transport(current, owner, capture)?;
        self.freeze_uncertain_appearance_publication();
        let Some(archive) = self.appearance_recovery.as_ref() else {
            return Ok(json!({"native_generation": self.generation, "available": false}));
        };
        archive.publication.require_readonly_recovery_current(&captured, now_ms()?).map_err(str::to_owned)?;
        if archive.tasks.is_empty() {
            return Ok(json!({"native_generation": self.generation, "available": true,
                "query_available": false, "unknown_retained": true, "publication_published": false}));
        }
        let index = archive.cursor % archive.tasks.len();
        let query = archive.tasks[index].original.prepare_readonly_recovery(&captured, now_ms()?).map_err(str::to_owned)?;
        let request_json = serde_json::to_string(query.request()).map_err(|_| "workspace.appearance_serialization_failed")?;
        self.authorize_appearance_recovery_transport(current, owner, capture)?;
        let handle = random_id()?;
        if self.appearance_handle_in_use(&handle) { return Err("workspace.appearance_handle_collision".into()); }
        let archive = self.appearance_recovery.as_mut().expect("checked original readonly archive");
        if archive.prepared.as_ref().is_some_and(|prepared| prepared.handle == handle) {
            return Err("workspace.appearance_handle_collision".into());
        }
        // Replacing a read-only prepared Query never retires a mutation or old Unknown.
        archive.prepared = Some(ReadonlyAppearancePrepared { handle: handle.clone(), index, query });
        Ok(json!({"native_generation": self.generation, "available": true, "query_available": true,
            "prepared_handle": handle, "request_json": request_json, "unknown_retained": true,
            "publication_published": false}))
    }

    fn freeze_uncertain_appearance_publication(&mut self) {
        if self.appearance_recovery.is_some() { return; }
        let Some(slot) = self.appearance_control.as_mut() else { return; };
        let Some((handle, publication)) = slot.publication.as_ref() else { return; };
        let uncertain_metadata = publication.pending_request().is_some_and(|request|
            request.effect == yichen_contracts::RemoteRequestEffect::Mutation);
        let uncertain_task = slot.tasks.values().any(|task| {
            task.publication_handle.as_deref() == Some(handle.as_str()) &&
                (task.completion_observation_only ||
                matches!(task.upload.flow_phase(), Ok(crate::appearance_upload_flow::UploadPhase::Unknown)) ||
                task.prepared.as_ref().is_some_and(|prepared| !prepared.decoded &&
                    prepared.control.request().effect == yichen_contracts::RemoteRequestEffect::Mutation))
        });
        if !uncertain_metadata && !uncertain_task { return; }
        let (handle, publication) = slot.publication.take().expect("checked original publication");
        let original_tasks = std::mem::take(&mut slot.tasks);
        let mut tasks = Vec::new();
        for (task_handle, task) in original_tasks {
            if task.publication_handle.as_deref() != Some(handle.as_str()) {
                slot.tasks.insert(task_handle, task);
            } else if task.captured.has_observed_remote_task() && tasks.len() < APPEARANCE_TASK_SLOTS {
                tasks.push(ReadonlyAppearanceTask { original: task.captured, observation: None });
            }
        }
        self.appearance_recovery = Some(ReadonlyAppearanceArchive {
            publication_handle: handle, publication, tasks, prepared: None, cursor: 0,
        });
    }

    pub(super) fn decode_appearance_recovery(&mut self, current: &CurrentBinding, owner: &str,
        capture: &str, prepared_handle: &str, response: Value) -> Result<Value> {
        appearance_handle(prepared_handle)?;
        let captured = self.authorize_appearance_recovery_transport(current, owner, capture)?;
        let archive = self.appearance_recovery.as_ref().ok_or("workspace.appearance_recovery_unavailable")?;
        let prepared = archive.prepared.as_ref().filter(|prepared| prepared.handle == prepared_handle)
            .ok_or("workspace.appearance_prepared_stale")?;
        let observation = prepared.query.decode(&captured, response, now_ms()?).map_err(str::to_owned)?;
        let index = prepared.index;
        self.authorize_appearance_recovery_transport(current, owner, capture)?;
        let archive = self.appearance_recovery.as_mut().expect("checked original readonly archive");
        if !archive.tasks[index].original.same_task(observation.original_task()) {
            return Err("remote.response_binding_invalid".into());
        }
        let completed = matches!(observation.response(), yichen_contracts::TransferManagementResponse::Task {task, receipt: Some(_), ..}
            if task.state == yichen_contracts::UnifiedTransferState::Completed);
        if completed {
            archive.publication.observe_recovered_asset(&captured, &observation, now_ms()?).map_err(str::to_owned)?;
        }
        let result = json!({"native_generation": self.generation, "observed": true, "completed": completed,
            "response": observation.response(), "unknown_retained": true, "publication_published": false,
            "publication_handle": archive.publication_handle});
        archive.tasks[index].observation = Some(observation);
        archive.cursor = (index + 1) % archive.tasks.len();
        archive.prepared = None;
        Ok(result)
    }

    fn publication_mut(&mut self, handle: &str) -> Result<&mut AppearancePublicationOwner> {
        appearance_handle(handle)?;
        let (original, owner) = self.appearance_control.as_mut().and_then(|slot| slot.publication.as_mut())
            .ok_or("workspace.appearance_publication_stale")?;
        if original != handle { return Err("workspace.appearance_publication_stale".into()); }
        Ok(owner)
    }

    pub(super) fn capture_appearance_publication(&mut self, current: &CurrentBinding, owner: &str,
        capture: &str, manifest_json: &str) -> Result<Value> {
        let captured = self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        if self.appearance_recovery.is_some() { return Err("workspace.appearance_publication_busy".into()); }
        let session = self.authenticated()?;
        let prepared = crate::pixel_appearance_facade::version_owned_manifest(session.root_identity.identity(),
            session.device.license(),&session.profile,self.generation,manifest_json)?;
        let source = serde_json::from_value(prepared["source_ref"].clone()).map_err(|_| "workspace.source_mismatch")?;
        let version = prepared["content_version"].as_str().ok_or("workspace.source_mismatch")?;
        let raw = prepared["manifest_json"].as_str().ok_or("workspace.source_mismatch")?;
        let metadata = crate::appearance_metadata::decode_remote_manifest(&source,version,raw.as_bytes()).map_err(str::to_owned)?;
        let mut publication = AppearancePublicationOwner::capture(&captured,&metadata,now_ms()?).map_err(str::to_owned)?;
        self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        let slot = self.appearance_control.as_ref().expect("authorized original capture");
        let mut retired_publication = None;
        if let Some((handle, existing)) = &slot.publication {
            if existing.source_ref() == publication.source_ref() && existing.content_version() == publication.content_version() {
                let mut result=publication_summary(self.generation,handle,existing);
                let handle=handle.clone();
                if let Ok(existing)=self.publication_mut(&handle) {
                    if let Some(row)=existing.observation("capture") { result["appearance_observation"]=row; }
                }
                return Ok(result);
            }
            if existing.source_ref() != publication.source_ref() || existing.source_ref() != captured.local_source_ref() {
                return Err("workspace.source_mismatch".into());
            }
            use crate::appearance_upload_flow::UploadPhase;
            use yichen_contracts::{TransferManagementResponse as Response,UnifiedTransferState as State};
            let now = now_ms()?;
            let known_tasks = slot.tasks.values().filter(|task| task.publication_handle.as_deref() == Some(handle.as_str()))
                .all(|task| {
                    if task.captured.revalidate(&captured,now).is_err() ||
                        task.captured.binding().source_ref != *existing.source_ref() ||
                        task.captured.binding().content_version != existing.content_version() ||
                        !matches!(task.upload.flow_phase(),Ok(UploadPhase::Fresh | UploadPhase::Staged)) { return false; }
                    let Some(prepared) = task.prepared.as_ref().filter(|prepared| prepared.decoded) else { return false; };
                    let Some(response) = prepared.decoded_response.as_ref() else { return false; };
                    let known = match response {
                        Response::Enqueued {task,..} | Response::Task {task,..} =>
                            !matches!(task.state,State::Committing | State::EffectUncertain),
                        Response::Ticket {..} | Response::VerifiedRanges {..} => true,
                        _ => false,
                    };
                    let settled = matches!(prepared.control.action(),AppearanceAction::Query {..} | AppearanceAction::Enqueue {..}) &&
                        matches!(response,Response::Task {task,receipt:Some(_),..} if task.state == State::Completed);
                    known && (!task.completion_observation_only || settled)
                });
            if existing.pending_request().is_some() || !known_tasks {
                return Err("workspace.appearance_publication_busy".into());
            }
            retired_publication = Some(handle.clone());
        }
        let handle = random_id()?;
        if let Some(epoch)=self.appearance_control.as_ref().and_then(|slot|slot.transport_epoch) {
            publication.begin_observation(self.generation,epoch,raw.as_bytes(),&handle);
        }
        let mut result = publication_summary(self.generation,&handle,&publication);
        if let Some(row)=publication.observation("capture") { result["appearance_observation"]=row; }
        self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        let slot = self.appearance_control.as_mut().expect("authorized original capture");
        if let Some(retired) = retired_publication {
            // Selection retirement drops only known local correlation, never a
            // remote task, an unknown effect or unrelated generic materials.
            slot.tasks.retain(|_,task| task.publication_handle.as_deref() != Some(retired.as_str()));
        }
        slot.publication = Some((handle,publication));
        Ok(result)
    }

    pub(super) fn prepare_appearance_publication(&mut self, current: &CurrentBinding, owner: &str,
        capture: &str, publication: &str, action: AppearancePublicationAction) -> Result<Value> {
        let captured = self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        let now = now_ms()?;
        let generation = self.generation;
        let publication = self.publication_mut(publication)?;
        let request = match action {
            AppearancePublicationAction::Probe {} => publication.prepare_probe(&captured,now),
            AppearancePublicationAction::Part {index} => publication.prepare_part(&captured,index,now),
            AppearancePublicationAction::Commit {} => publication.prepare_commit(&captured,now),
            AppearancePublicationAction::RetirePrepared {request_id} => {
                publication.retire_prepared(&captured,&request_id,now).map_err(str::to_owned)?;
                return Ok(json!({"native_generation":generation,"retired":true}));
            }
        }.map_err(str::to_owned)?;
        let mut result = json!({"native_generation":generation,"request_id":request.request_id,
            "request_json":serde_json::to_string(request).map_err(|_| "workspace.appearance_serialization_failed")?});
        if let Some(row)=publication.observation("prepare") { result["appearance_observation"]=row; }
        self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        Ok(result)
    }

    pub(super) fn decode_appearance_publication(&mut self, current: &CurrentBinding, owner: &str,
        capture: &str, publication: &str, request_id: &str, response: Value) -> Result<Value> {
        let captured = self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        let decoded = self.publication_mut(publication)?.decode(&captured,request_id,response,now_ms()?);
        if decoded.is_err() { if let Ok(owner)=self.publication_mut(publication) { owner.incomplete_observation(); } }
        let decoded = decoded.map_err(|(code,mutation)| if mutation {"transfer.effect_uncertain".to_owned()} else {code.to_owned()})?;
        let current_result=self.authorize_appearance_capture(current,owner,capture,now_ms()?);
        if current_result.is_err() { if let Ok(owner)=self.publication_mut(publication) { owner.incomplete_observation(); } }
        current_result?;
        let mut result=json!({"native_generation":self.generation,"response":decoded});
        if let Ok(owner)=self.publication_mut(publication) {
            if let Some(row)=owner.observation("decode") { result["appearance_observation"]=row; }
        }
        Ok(result)
    }

    pub(super) fn capture_appearance_publication_asset(&mut self, current: &CurrentBinding, owner: &str,
        capture: &str, publication: &str, asset_id: &str) -> Result<Value> {
        let captured = self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        let version = self.publication_mut(publication)?.content_version().to_owned();
        let slot = self.appearance_slot(owner,capture)?;
        let mut existing=None;
        for (handle, original) in &slot.tasks {
            let binding = original.captured.binding();
            if original.publication_handle.as_deref() == Some(publication) && binding.source_ref == *captured.local_source_ref() &&
                binding.content_version == version && binding.asset.asset_id == asset_id {
                original.captured.revalidate(&captured,now_ms()?).map_err(str::to_owned)?;
                existing=Some(json!({"native_generation":self.generation,"task_handle":handle,"descriptor":original.captured.descriptor()}));
                break;
            }
        }
        if let Some(mut result)=existing {
            if let Ok(owner)=self.publication_mut(publication) {
                if let Some(row)=owner.observation("asset") { result["appearance_observation"]=row; }
            }
            return Ok(result);
        }
        if slot.tasks.len() >= APPEARANCE_TASK_SLOTS { return Err("workspace.appearance_task_capacity_exceeded".into()); }
        let preview = self.publication_mut(publication)?.preview_asset(&captured,asset_id,now_ms()?).map_err(str::to_owned)?;
        if self.appearance_slot(owner,capture)?.tasks.values().any(|original|
            original.captured.descriptor().identity == preview.captured.descriptor().identity) {
            return Err("transfer.conflict".into());
        }
        let handle = random_id()?;
        if self.appearance_handle_in_use(&handle) { return Err("workspace.appearance_handle_collision".into()); }
        let material = self.publication_mut(publication)?.prepare_asset(&captured,asset_id,now_ms()?).map_err(str::to_owned)?;
        let descriptor = material.captured.descriptor().clone();
        self.appearance_control.as_mut().expect("authorized capture").tasks.insert(handle.clone(),AppearanceTaskSlot {
            captured:material.captured,prepared:None,upload:UploadMaterial::new(),completion_observation_only:false,
            publication_handle:Some(publication.to_owned()),
        });
        let mut result=json!({"native_generation":self.generation,"task_handle":handle,"descriptor":descriptor});
        if let Ok(owner)=self.publication_mut(publication) {
            if let Some(row)=owner.observation("asset") { result["appearance_observation"]=row; }
        }
        Ok(result)
    }

    pub(super) fn observe_publication_receipt(&mut self, captured: &CapturedAppearanceSession,
        task_handle: &str, task: &CapturedAppearanceTask, action: &AppearanceAction, response: &yichen_contracts::TransferManagementResponse) -> Result<()> {
        use yichen_contracts::{TransferManagementResponse,UnifiedTransferState};
        if matches!(action,AppearanceAction::FinishUpload {..}) ||
            !matches!(response,TransferManagementResponse::Task {task, ..} if task.state == UnifiedTransferState::Completed) { return Ok(()); }
        let slot = self.appearance_control.as_mut().expect("authorized capture");
        let issued = slot.tasks.get(task_handle).and_then(|original| original.publication_handle.as_deref());
        if let Some((handle,publication)) = slot.publication.as_mut() {
            if issued != Some(handle.as_str()) { return Ok(()); }
            if task.binding().source_ref == *publication.source_ref() && task.binding().content_version == publication.content_version() {
                publication.mark_asset_completed(captured,task,action,response,now_ms()?).map_err(str::to_owned)?;
            }
        }
        Ok(())
    }

    pub(super) fn next_appearance_publication_asset(&mut self, current: &CurrentBinding, owner: &str,
        capture: &str, publication: &str, task_handle: &str) -> Result<Value> {
        use crate::appearance_upload_flow::{UploadPhase,UploadStep,UploadDecision,next_step};
        let captured = self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
        let version = self.publication_mut(publication)?.content_version().to_owned();
        let task = self.appearance_slot(owner,capture)?.tasks.get(task_handle).ok_or("workspace.appearance_task_stale")?;
        if task.publication_handle.as_deref() != Some(publication) || task.captured.binding().source_ref != *captured.local_source_ref() ||
            task.captured.binding().content_version != version {
            return Err("workspace.source_mismatch".into());
        }
        let phase = if task.completion_observation_only {UploadPhase::Finalizing} else {task.upload.flow_phase()?};
        let mut decision = if let Some(prepared) = &task.prepared {
            let response = prepared.decoded_response.as_ref().ok_or("workspace.appearance_prepared_busy")?;
            next_step(&task.captured,prepared.control.action(),response,phase,now_ms()?).map_err(str::to_owned)?
        } else {
            if phase != UploadPhase::Fresh { return Err("transfer.effect_uncertain".into()); }
            UploadDecision { step:UploadStep::Control(AppearanceAction::Enqueue {request:task.captured.enqueue_request().clone()}),next_phase:phase }
        };
        // A bounded batch may pause after ranges. Observe the original Task
        // first: it may now be Disconnected and need the original Resume path.
        if phase == UploadPhase::Fresh && task.upload.ticket_expired(now_ms()?) {
            let identity = task.captured.descriptor().identity.clone();
            decision = match decision.step {
                UploadStep::Upload => UploadDecision {step:UploadStep::Control(AppearanceAction::Query {identity}),next_phase:phase},
                UploadStep::Control(AppearanceAction::VerifiedRanges {..}) => UploadDecision {
                    step:UploadStep::Control(AppearanceAction::RenewTicket {identity}),next_phase:phase},
                _ => decision,
            };
        }
        let result: Result<Value>=match decision.step {
            UploadStep::Upload => Ok(json!({"native_generation":self.generation,"step":"upload","task_handle":task_handle})),
            UploadStep::Completed => {
                self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
                self.appearance_control.as_mut().expect("authorized capture").tasks.remove(task_handle);
                Ok(json!({"native_generation":self.generation,"step":"completed","task_handle":task_handle}))
            }
            UploadStep::Control(action) => {
                let control = task.captured.prepare(&captured,action,now_ms()?).map_err(str::to_owned)?;
                let request_json = serde_json::to_string(control.request()).map_err(|_| "workspace.appearance_serialization_failed")?;
                self.authorize_appearance_capture(current,owner,capture,now_ms()?)?;
                let handle = random_id()?;
                if self.appearance_handle_in_use(&handle) { return Err("workspace.appearance_handle_collision".into()); }
                let task = self.appearance_control.as_mut().expect("authorized capture").tasks.get_mut(task_handle).expect("checked original task");
                task.completion_observation_only |= decision.next_phase == UploadPhase::Finalizing;
                task.prepared = Some(AppearancePreparedSlot {handle:handle.clone(),control,decoded:false,decoded_response:None});
                Ok(json!({"native_generation":self.generation,"step":"control","task_handle":task_handle,
                    "prepared_handle":handle,"request_json":request_json}))
            }
        };
        let mut result=result?;
        if let Ok(owner)=self.publication_mut(publication) {
            if let Some(row)=owner.observation("next") { result["appearance_observation"]=row; }
        }
        Ok(result)
    }
}

fn publication_summary(generation: u64, handle: &str, owner: &AppearancePublicationOwner) -> Value {
    json!({"native_generation":generation,"publication_handle":handle,"source_ref":owner.source_ref(),
        "content_version":owner.content_version(),"part_count":owner.part_count(),"next_part":owner.next_part(),
        "published":owner.is_published(),"probed":owner.has_probe(),"pending_request_id":owner.pending_request().map(|request| &request.request_id),
        "missing_asset_ids":owner.remaining_asset_ids()})
}
