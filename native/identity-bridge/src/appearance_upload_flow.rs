//! Pure one-step choice for the original Personal appearance upload task.
//! No execution, network, retry loop, task registry, queue or authority lives here.

use yichen_contracts::{
    TransferDirection, TransferManagementRequest as Action,
    TransferManagementResponse as Response, TransferTaskStatus, UnifiedTransferState, UnifiedTransferIdentity,
};

use crate::appearance_transfer::CapturedAppearanceTask;

type Result<T> = std::result::Result<T, &'static str>;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum UploadPhase {
    Fresh,
    Staged,
    Failed,
    Unknown,
    /// The original owner locks this observation-only phase before preparing
    /// FinishUpload or the recovery Query for Committing/EffectUncertain.
    Finalizing,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum UploadStep { Control(Action), Upload, Completed }

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct UploadDecision {
    pub(crate) step: UploadStep,
    pub(crate) next_phase: UploadPhase,
}

fn control(action: Action, phase: UploadPhase) -> UploadDecision {
    UploadDecision { step: UploadStep::Control(action), next_phase: phase }
}

fn query(identity: &UnifiedTransferIdentity, phase: UploadPhase) -> UploadDecision {
    control(Action::Query { identity: identity.clone() }, phase)
}

fn finish(identity: &UnifiedTransferIdentity, revision: u64) -> UploadDecision {
    control(Action::FinishUpload { identity: identity.clone(), expected_revision: revision }, UploadPhase::Finalizing)
}

fn completed(response: &Response) -> bool {
    matches!(response, Response::Task { task, receipt: Some(_), .. } if task.state == UnifiedTransferState::Completed)
}

/// Mechanically follows Desktop appearance_personal_binary_client's original
/// recovery match; callers do not re-Enqueue an already existing operation.
fn recovery(identity: &UnifiedTransferIdentity, status: &TransferTaskStatus) -> Result<Action> {
    match status.state {
        UnifiedTransferState::Queued | UnifiedTransferState::Admitted | UnifiedTransferState::Transferring =>
            Ok(Action::RenewTicket { identity: identity.clone() }),
        UnifiedTransferState::Disconnected => Ok(Action::Resume { identity: identity.clone(), expected_revision: status.revision }),
        UnifiedTransferState::Paused => Err("transfer.paused"),
        _ => Err("transfer.invalid_state"),
    }
}

/// `action` and `response` must come from the original task/prepared slot's
/// successful strict decode. Revalidation here is shape/correlation only: the
/// original Host still checks current capture/selection around every exchange.
/// It must retain Finalizing once returned, even if local preparation then fails.
pub(crate) fn next_step(
    task: &CapturedAppearanceTask, action: &Action, response: &Response,
    phase: UploadPhase, now: u64,
) -> Result<UploadDecision> {
    let descriptor = task.descriptor();
    if descriptor.direction != TransferDirection::Upload || descriptor.chunk_bytes != 65_536 {
        return Err("transfer.invalid_request");
    }
    if now == 0 || now >= task.session_deadline() { return Err("workspace.session_expired"); }
    match action {
        Action::Enqueue { .. } | Action::Query { .. } | Action::RenewTicket { .. }
        | Action::Resume { .. } | Action::FinishUpload { .. } => {}
        Action::VerifiedRanges { after_offset: None, limit: 256, .. } => {}
        _ => return Err("transfer.invalid_request"),
    }
    task.validate_response(action, response, now)?;
    next_step_after_validation(&descriptor.identity, action, response, phase)
}

/// Authority-independent decision only. Each caller must first strictly validate
/// the original task/action/response and its own current source/session fence.
pub(crate) fn next_step_after_validation(identity: &UnifiedTransferIdentity, action: &Action,
    response: &Response, phase: UploadPhase) -> Result<UploadDecision> {
    if matches!(phase, UploadPhase::Unknown | UploadPhase::Failed | UploadPhase::Finalizing) {
        if matches!(action, Action::Query { .. }) {
            return if completed(response) {
                Ok(UploadDecision { step: UploadStep::Completed, next_phase: phase })
            } else { Err("transfer.effect_uncertain") };
        }
        return Ok(query(identity, phase));
    }

    // Desktop always observes Query after FinishUpload, including an immediate
    // Completed response. It never submits a second finish mutation on that path.
    if matches!(action, Action::FinishUpload { .. }) { return Ok(query(identity, UploadPhase::Finalizing)); }

    match response {
        Response::Enqueued { .. } | Response::Ticket { .. } => Ok(query(identity, phase)),
        Response::VerifiedRanges { .. } => Ok(match phase {
            UploadPhase::Fresh => UploadDecision { step: UploadStep::Upload, next_phase: phase },
            UploadPhase::Staged => query(identity, phase),
            _ => unreachable!("observation-only phases returned above"),
        }),
        Response::Task { task: status, .. } => match status.state {
            UnifiedTransferState::Completed => {
                if matches!(action, Action::Query { .. } | Action::Enqueue { .. }) {
                    Ok(UploadDecision { step: UploadStep::Completed, next_phase: phase })
                } else { Ok(query(identity, UploadPhase::Finalizing)) }
            }
            UnifiedTransferState::Committing | UnifiedTransferState::EffectUncertain => {
                if matches!(action, Action::Query { .. }) { Err("transfer.effect_uncertain") }
                else { Ok(query(identity, UploadPhase::Finalizing)) }
            }
            UnifiedTransferState::Verifying => Ok(finish(identity, status.revision)),
            UnifiedTransferState::Paused => Err("transfer.paused"),
            UnifiedTransferState::Failed | UnifiedTransferState::Cancelled | UnifiedTransferState::Revoked => Err("transfer.invalid_state"),
            UnifiedTransferState::Queued | UnifiedTransferState::Admitted | UnifiedTransferState::Transferring | UnifiedTransferState::Disconnected => {
                if matches!(action, Action::Query { .. }) {
                    if phase == UploadPhase::Staged { return Ok(finish(identity, status.revision)); }
                    if status.state == UnifiedTransferState::Disconnected { return Ok(control(recovery(identity, status)?, phase)); }
                    Ok(control(Action::VerifiedRanges { identity: identity.clone(), expected_revision: status.revision,
                        after_offset: None, limit: 256 }, phase))
                } else if phase == UploadPhase::Staged { Ok(query(identity, phase)) }
                else if matches!(action, Action::Enqueue { .. }) { Ok(control(recovery(identity, status)?, phase)) }
                // Original recovery expected Ticket/Enqueued. Repeating Renew or
                // Resume here would introduce an automatic mutation retry loop.
                else { Err("remote.response_binding_invalid") }
            }
        },
        _ => Err("remote.response_binding_invalid"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use yichen_contracts::{TransferEnqueueRequest, TransferReceiverIntent, TransferResourceRequest, TransferVerifiedRangesPage};
    use crate::appearance_publication_owner::tests::{NOW, completed as completed_response, upload_fixture};
    use crate::appearance_transfer::CapturedAppearanceSession;

    // Native identity/profile/proved peer fixture is shared with the pure owner.
    // All remote Task/Ticket/pages remain labelled data, never TLS/H2 execution.
    fn strict(current: &CapturedAppearanceSession, task: &CapturedAppearanceTask, action: &Action, response: Response) -> Response {
        task.prepare(current, action.clone(), NOW).unwrap().decode(current, serde_json::to_value(response).unwrap(), NOW).unwrap()
    }

    fn task_response(current: &CapturedAppearanceSession, task: &CapturedAppearanceTask, state: UnifiedTransferState) -> Response {
        let (_, mut response) = completed_response(current, task);
        let Response::Task { task: status, receipt, .. } = &mut response else { unreachable!() };
        status.state = state; status.revision = 9;
        if state != UnifiedTransferState::Completed { *receipt = None; status.verified_bytes = 0; status.sent_bytes = 0; }
        response
    }

    fn ticket(current: &CapturedAppearanceSession, task: &CapturedAppearanceTask, enqueue: &TransferEnqueueRequest, enqueued: bool) -> (Action, Response) {
        let action = if enqueued { Action::Enqueue { request: enqueue.clone() } }
            else { Action::RenewTicket { identity: task.descriptor().identity.clone() } };
        let binding = json!({"descriptor":task.descriptor(),"context":{
            "source_id":task.descriptor().identity.source_id,"actor":{"kind":"trusted_device","owner_id":current.person_id(),"device_id":current.local_source_ref().device_id},
            "session_binding":current.remote_session().session_id,"connection_epoch":current.remote_session().policy_generation},"expires_at_unix_ms":NOW+60_000});
        let mut response = json!({"result":if enqueued {"enqueued"} else {"ticket"},"binding":binding,
            "ticket":{"ticket_id":"labelled-original-ticket","bearer":"c".repeat(64),"expires_at_unix_ms":NOW+30_000}});
        if enqueued {
            let Response::Task { task: status, .. } = task_response(current, task, UnifiedTransferState::Admitted) else { unreachable!() };
            response["task"] = serde_json::to_value(status).unwrap();
        }
        let decoded = strict(current, task, &action, serde_json::from_value(response).unwrap());
        (action, decoded)
    }

    fn control_action(decision: UploadDecision) -> Action {
        let UploadStep::Control(action) = decision.step else { panic!("expected one control step"); };
        action
    }

    #[test]
    fn upload_flow_original_control_upload_finish_query_receipt_sequence() {
        let (_fixture, current, asset) = upload_fixture(); let task = &asset.captured;
        let (enqueue, response) = ticket(&current, task, &asset.enqueue, true);
        let decision = next_step(task, &enqueue, &response, UploadPhase::Fresh, NOW).unwrap();
        assert_eq!(decision.next_phase, UploadPhase::Fresh);
        let query = control_action(decision); assert_eq!(query, Action::Query { identity: task.descriptor().identity.clone() });
        let response = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Transferring));
        let ranges = control_action(next_step(task, &query, &response, UploadPhase::Fresh, NOW).unwrap());
        assert_eq!(ranges, Action::VerifiedRanges { identity: task.descriptor().identity.clone(), expected_revision: 9, after_offset: None, limit: 256 });
        let page = Response::VerifiedRanges { page: TransferVerifiedRangesPage { identity: task.descriptor().identity.clone(), revision: 9, chunks: vec![], next_after_offset: None } };
        let response = strict(&current, task, &ranges, page);
        assert_eq!(next_step(task, &ranges, &response, UploadPhase::Fresh, NOW).unwrap(), UploadDecision { step: UploadStep::Upload, next_phase: UploadPhase::Fresh });
        let query = control_action(next_step(task, &ranges, &response, UploadPhase::Staged, NOW).unwrap());
        let response = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Verifying));
        let decision = next_step(task, &query, &response, UploadPhase::Staged, NOW).unwrap();
        assert_eq!(decision.next_phase, UploadPhase::Finalizing);
        let finish = control_action(decision); assert_eq!(finish, Action::FinishUpload { identity: task.descriptor().identity.clone(), expected_revision: 9 });
        let response = strict(&current, task, &finish, task_response(&current, task, UnifiedTransferState::Completed));
        let decision = next_step(task, &finish, &response, UploadPhase::Finalizing, NOW).unwrap();
        assert_eq!(decision.next_phase, UploadPhase::Finalizing);
        let query = control_action(decision); let response = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Completed));
        assert_eq!(next_step(task, &query, &response, UploadPhase::Finalizing, NOW).unwrap().step, UploadStep::Completed);
    }

    #[test]
    fn upload_flow_enqueue_completion_and_original_nonterminal_recovery_never_reenqueue() {
        let (_fixture, current, asset) = upload_fixture(); let task = &asset.captured;
        let enqueue = Action::Enqueue { request: asset.enqueue.clone() };
        for state in [UnifiedTransferState::Queued, UnifiedTransferState::Admitted, UnifiedTransferState::Transferring, UnifiedTransferState::Disconnected] {
            let response = strict(&current, task, &enqueue, task_response(&current, task, state));
            let action = control_action(next_step(task, &enqueue, &response, UploadPhase::Fresh, NOW).unwrap());
            let expected = if state == UnifiedTransferState::Disconnected { Action::Resume { identity: task.descriptor().identity.clone(), expected_revision: 9 } }
                else { Action::RenewTicket { identity: task.descriptor().identity.clone() } };
            assert_eq!(action, expected);
            let still_pending = strict(&current, task, &action, task_response(&current, task, state));
            assert_eq!(next_step(task, &action, &still_pending, UploadPhase::Fresh, NOW).unwrap_err(), "remote.response_binding_invalid");
        }
        let response = strict(&current, task, &enqueue, task_response(&current, task, UnifiedTransferState::Completed));
        assert_eq!(next_step(task, &enqueue, &response, UploadPhase::Fresh, NOW).unwrap().step, UploadStep::Completed);
        let (renew, response) = ticket(&current, task, &asset.enqueue, false);
        assert!(matches!(control_action(next_step(task, &renew, &response, UploadPhase::Fresh, NOW).unwrap()), Action::Query { .. }));
        for action in [Action::RenewTicket { identity: task.descriptor().identity.clone() }, Action::Resume { identity: task.descriptor().identity.clone(), expected_revision: 9 }] {
            let response = strict(&current, task, &action, task_response(&current, task, UnifiedTransferState::Completed));
            let decision = next_step(task, &action, &response, UploadPhase::Fresh, NOW).unwrap();
            assert_eq!(decision.next_phase, UploadPhase::Finalizing);
            assert!(matches!(decision.step, UploadStep::Control(Action::Query { .. })));
        }
    }

    #[test]
    fn upload_flow_committing_uncertain_and_finish_enter_one_completion_query_not_another_finish() {
        let (_fixture, current, asset) = upload_fixture(); let task = &asset.captured;
        let enqueue = Action::Enqueue { request: asset.enqueue.clone() };
        for state in [UnifiedTransferState::Committing, UnifiedTransferState::EffectUncertain] {
            let response = strict(&current, task, &enqueue, task_response(&current, task, state));
            let decision = next_step(task, &enqueue, &response, UploadPhase::Fresh, NOW).unwrap();
            assert_eq!(decision.next_phase, UploadPhase::Finalizing);
            let query = control_action(decision);
            for observed in [UnifiedTransferState::Verifying, UnifiedTransferState::Committing, UnifiedTransferState::EffectUncertain,
                UnifiedTransferState::Transferring, UnifiedTransferState::Disconnected, UnifiedTransferState::Paused] {
                let response = strict(&current, task, &query, task_response(&current, task, observed));
                assert_eq!(next_step(task, &query, &response, UploadPhase::Finalizing, NOW).unwrap_err(), "transfer.effect_uncertain");
            }
            let response = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Completed));
            assert_eq!(next_step(task, &query, &response, UploadPhase::Finalizing, NOW).unwrap().step, UploadStep::Completed);
        }
        let response = strict(&current, task, &enqueue, task_response(&current, task, UnifiedTransferState::Verifying));
        let decision = next_step(task, &enqueue, &response, UploadPhase::Fresh, NOW).unwrap();
        assert_eq!(decision.next_phase, UploadPhase::Finalizing);
        let finish = control_action(decision); assert!(matches!(finish, Action::FinishUpload { expected_revision: 9, .. }));
        let response = strict(&current, task, &finish, task_response(&current, task, UnifiedTransferState::Verifying));
        let query = control_action(next_step(task, &finish, &response, UploadPhase::Finalizing, NOW).unwrap());
        let response = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Verifying));
        assert_eq!(next_step(task, &query, &response, UploadPhase::Finalizing, NOW).unwrap_err(), "transfer.effect_uncertain");
    }

    #[test]
    fn upload_flow_failed_unknown_and_finalizing_only_query_exact_completion_never_raw_upload() {
        let (_fixture, current, asset) = upload_fixture(); let task = &asset.captured;
        let (enqueue, enqueued) = ticket(&current, task, &asset.enqueue, true);
        let ranges = Action::VerifiedRanges { identity: task.descriptor().identity.clone(), expected_revision: 9, after_offset: None, limit: 256 };
        let page = strict(&current, task, &ranges, Response::VerifiedRanges { page: TransferVerifiedRangesPage {
            identity: task.descriptor().identity.clone(), revision: 9, chunks: vec![], next_after_offset: None } });
        for phase in [UploadPhase::Failed, UploadPhase::Unknown, UploadPhase::Finalizing] {
            for (action, response) in [(&enqueue, &enqueued), (&ranges, &page)] {
                let decision = next_step(task, action, response, phase, NOW).unwrap();
                assert_eq!(decision.next_phase, phase);
                let query = control_action(decision); assert!(matches!(query, Action::Query { .. }));
                for state in [UnifiedTransferState::Queued, UnifiedTransferState::Verifying, UnifiedTransferState::Failed, UnifiedTransferState::Committing] {
                    let response = strict(&current, task, &query, task_response(&current, task, state));
                    assert_eq!(next_step(task, &query, &response, phase, NOW).unwrap_err(), "transfer.effect_uncertain");
                }
                let response = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Completed));
                assert_eq!(next_step(task, &query, &response, phase, NOW).unwrap().step, UploadStep::Completed);
            }
        }
    }

    #[test]
    fn upload_flow_query_state_priority_uses_original_revision_and_never_unpauses_or_revives() {
        let (_fixture, current, asset) = upload_fixture(); let task = &asset.captured;
        let query = Action::Query { identity: task.descriptor().identity.clone() };
        for state in [UnifiedTransferState::Queued, UnifiedTransferState::Admitted, UnifiedTransferState::Transferring] {
            let response = strict(&current, task, &query, task_response(&current, task, state));
            assert_eq!(control_action(next_step(task, &query, &response, UploadPhase::Fresh, NOW).unwrap()),
                Action::VerifiedRanges { identity: task.descriptor().identity.clone(), expected_revision: 9, after_offset: None, limit: 256 });
            assert_eq!(control_action(next_step(task, &query, &response, UploadPhase::Staged, NOW).unwrap()),
                Action::FinishUpload { identity: task.descriptor().identity.clone(), expected_revision: 9 });
        }
        let response = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Disconnected));
        assert_eq!(control_action(next_step(task, &query, &response, UploadPhase::Fresh, NOW).unwrap()),
            Action::Resume { identity: task.descriptor().identity.clone(), expected_revision: 9 });
        for state in [UnifiedTransferState::Committing, UnifiedTransferState::EffectUncertain] {
            let response = strict(&current, task, &query, task_response(&current, task, state));
            for phase in [UploadPhase::Fresh, UploadPhase::Staged] {
                assert_eq!(next_step(task, &query, &response, phase, NOW).unwrap_err(), "transfer.effect_uncertain");
            }
        }
        for state in [UnifiedTransferState::Paused, UnifiedTransferState::Cancelled, UnifiedTransferState::Revoked, UnifiedTransferState::Failed] {
            let response = strict(&current, task, &query, task_response(&current, task, state));
            for phase in [UploadPhase::Fresh, UploadPhase::Staged] {
                assert_eq!(next_step(task, &query, &response, phase, NOW).unwrap_err(),
                    if state == UnifiedTransferState::Paused { "transfer.paused" } else { "transfer.invalid_state" });
            }
        }
    }

    #[test]
    fn upload_flow_revalidates_exact_task_receipt_page_and_fixed_upload_lane() {
        let (_fixture, current, asset) = upload_fixture(); let task = &asset.captured;
        let query = Action::Query { identity: task.descriptor().identity.clone() };
        let complete = strict(&current, task, &query, task_response(&current, task, UnifiedTransferState::Completed));
        for field in ["identity", "sink", "actor", "sha", "length", "receipt"] {
            let mut bad = complete.clone(); let Response::Task { receipt, .. } = &mut bad else { unreachable!() };
            match field {
                "identity" => receipt.as_mut().unwrap().identity.idempotency_key = "another-operation".into(),
                "sink" => receipt.as_mut().unwrap().object.object_id = "another-object".into(),
                "actor" => receipt.as_mut().unwrap().actor = yichen_contracts::TransferActor::TrustedDevice { owner_id: current.person_id().into(), device_id: "f".repeat(32) },
                "sha" => receipt.as_mut().unwrap().sha256 = "f".repeat(64),
                "length" => receipt.as_mut().unwrap().size_bytes += 1,
                _ => *receipt = None,
            }
            assert!(next_step(task, &query, &bad, UploadPhase::Finalizing, NOW).is_err(), "{field}");
        }
        let ranges = Action::VerifiedRanges { identity: task.descriptor().identity.clone(), expected_revision: 9, after_offset: None, limit: 256 };
        let bad_page = Response::VerifiedRanges { page: TransferVerifiedRangesPage { identity: task.descriptor().identity.clone(), revision: 10, chunks: vec![], next_after_offset: None } };
        assert!(next_step(task, &ranges, &bad_page, UploadPhase::Fresh, NOW).is_err());
        let wrong_limit = Action::VerifiedRanges { identity: task.descriptor().identity.clone(), expected_revision: 9, after_offset: None, limit: 32 };
        let page = Response::VerifiedRanges { page: TransferVerifiedRangesPage { identity: task.descriptor().identity.clone(), revision: 9, chunks: vec![], next_after_offset: None } };
        assert_eq!(next_step(task, &wrong_limit, &page, UploadPhase::Fresh, NOW).unwrap_err(), "transfer.invalid_request");
        let cancel = Action::Cancel { identity: task.descriptor().identity.clone(), expected_revision: 9 };
        assert_eq!(next_step(task, &cancel, &complete, UploadPhase::Fresh, NOW).unwrap_err(), "transfer.invalid_request");
        assert_eq!(next_step(task, &query, &complete, UploadPhase::Fresh, task.session_deadline()).unwrap_err(), "workspace.session_expired");
        let mut enqueue = asset.enqueue.clone(); enqueue.chunk_bytes = 131_072;
        let wrong_chunk = current.capture_task(asset.binding.clone(), enqueue, NOW).unwrap();
        assert_eq!(next_step(&wrong_chunk, &query, &complete, UploadPhase::Fresh, NOW).unwrap_err(), "transfer.invalid_request");
        let mut destination = asset.binding.object().unwrap(); destination.object_id = "original-native-download-staging".into();
        let download = current.capture_task(asset.binding.clone(), TransferEnqueueRequest { operation_id: "original-download".into(), chunk_bytes: 65_536,
            resource: TransferResourceRequest::PersonalAppearanceDownload { source_ref: asset.binding.source_ref.clone(), content_version: asset.binding.content_version.clone(),
                asset_id: asset.binding.asset.asset_id.clone(), receiver: TransferReceiverIntent { preparation_id: "original-native-prepare".into(), device_id: current.local_source_ref().device_id.clone(),
                    storage_owner: "original-native-storage".into(), destination } } }, NOW).unwrap();
        assert_eq!(next_step(&download, &query, &complete, UploadPhase::Fresh, NOW).unwrap_err(), "transfer.invalid_request");
        let mut another_enqueue = asset.enqueue; another_enqueue.operation_id = "another-native-operation".into();
        let another = current.capture_task(asset.binding, another_enqueue, NOW).unwrap();
        assert!(next_step(&another, &query, &complete, UploadPhase::Finalizing, NOW).is_err());
    }
}
