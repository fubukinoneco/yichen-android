//! Exact client-side correlation for the new byte resource; old transfer/text
//! codecs and authentication capabilities retain their original contracts.
use yichen_contracts::*;

#[derive(Clone)]
pub struct ConversationMediaTransferExpectation {
    pub context: AuthenticatedTransferContext,
    pub binding: ConversationMediaTransferBindingV1,
    pub descriptor: UnifiedTransferDescriptor,
}
impl ConversationMediaTransferExpectation {
    pub fn from_enqueue(
        context: AuthenticatedTransferContext,
        binding: ConversationMediaTransferBindingV1,
        request: &TransferEnqueueRequest,
    ) -> Result<Self, &'static str> {
        request.validate().map_err(|_| "transfer.invalid_request")?;
        let object = binding.object().map_err(|_| "transfer.invalid_request")?;
        let (source, sink, direction) = match (&binding, &request.resource) {
            (
                ConversationMediaTransferBindingV1::Upload { binding: expected },
                TransferResourceRequest::ConversationMediaUpload { binding, source },
            ) if binding == expected => (source.clone(), object, TransferDirection::Upload),
            (
                ConversationMediaTransferBindingV1::Download { binding: expected },
                TransferResourceRequest::ConversationMediaDownload { binding, receiver },
            ) if binding == expected => (
                object,
                receiver.destination.clone(),
                TransferDirection::Download,
            ),
            (
                ConversationMediaTransferBindingV1::FrameworkDownload { binding: expected },
                TransferResourceRequest::FrameworkConversationMediaDownload { binding, receiver },
            ) if binding == expected => (
                object,
                receiver.destination.clone(),
                TransferDirection::Download,
            ),
            (
                ConversationMediaTransferBindingV1::FileUpload { binding: expected },
                TransferResourceRequest::ConversationFileUpload { binding, source },
            ) if binding == expected => (source.clone(), object, TransferDirection::Upload),
            (
                ConversationMediaTransferBindingV1::FileDownload { binding: expected },
                TransferResourceRequest::ConversationFileDownload { binding, receiver },
            ) if binding == expected => (object, receiver.destination.clone(), TransferDirection::Download),
            _ => return Err("transfer.invalid_request"),
        };
        let descriptor = UnifiedTransferDescriptor {
            identity: canonical_transfer_identity(
                &context.source_id,
                &context.actor,
                &request.operation_id,
            )
            .map_err(|_| "transfer.invalid_request")?,
            direction,
            source,
            sink,
            total_bytes: binding.blob_ref().byte_length(),
            chunk_bytes: request.chunk_bytes,
            checksum_algorithm: TransferChecksumAlgorithm::Sha256,
            expected_sha256: Some(binding.blob_ref().sha256().to_owned()),
        };
        let expected = Self {
            context,
            binding,
            descriptor,
        };
        expected.validate()?;
        Ok(expected)
    }
    pub fn validate(&self) -> Result<(), &'static str> {
        self.context
            .validate()
            .map_err(|_| "remote.response_binding_invalid")?;
        self.binding
            .validate_task(&self.descriptor, &self.context.actor)
            .map_err(|_| "remote.response_binding_invalid")?;
        if self.context.source_id != self.descriptor.identity.source_id {
            return Err("remote.response_binding_invalid");
        }
        Ok(())
    }
}

pub fn decode_conversation_media_transfer_response(
    data: serde_json::Value,
    action: &TransferManagementRequest,
    expected: &ConversationMediaTransferExpectation,
    now: u64,
) -> Result<TransferManagementResponse, &'static str> {
    let response = serde_json::from_value(data).map_err(|_| "remote.response_invalid")?;
    validate_conversation_media_transfer_response(&response, action, expected, now)?;
    Ok(response)
}
pub fn validate_conversation_media_transfer_response(
    response: &TransferManagementResponse,
    action: &TransferManagementRequest,
    expected: &ConversationMediaTransferExpectation,
    now: u64,
) -> Result<(), &'static str> {
    use TransferManagementRequest as A;
    use TransferManagementResponse as R;
    let invalid = "remote.response_binding_invalid";
    expected.validate()?;
    action.validate().map_err(|_| invalid)?;
    let descriptor = &expected.descriptor;
    let check_identity = |identity: &UnifiedTransferIdentity| -> Result<(), &'static str> {
        identity.validate().map_err(|_| invalid)?;
        if identity.source_id != expected.context.source_id
            || !matches!(action, A::Queue { .. }) && identity != &descriptor.identity
        {
            return Err(invalid);
        }
        Ok(())
    };
    let check_task = |task: &TransferTaskStatus| -> Result<(), &'static str> {
        check_identity(&task.identity)?;
        if task.category!=TransferTaskCategory::File||task.revision==0||task.accepted_sequence==0
            ||task.total_bytes>CONVERSATION_MEDIA_MAX_BYTES||task.verified_bytes>task.total_bytes||task.sent_bytes>task.total_bytes
            ||!matches!(action,A::Queue {..})&&(task.total_bytes!=descriptor.total_bytes||task.direction!=descriptor.direction)
            ||task.owner.as_ref().is_some_and(|owner|!matches!(&expected.context.actor,TransferActor::ServerMember {member_id,..} if member_id==&owner.member_id)){return Err(invalid);}
        if task.state == UnifiedTransferState::Completed && task.verified_bytes != task.total_bytes {
            return Err(invalid);
        }
        if let Some(error) = &task.error {
            error.validate().map_err(|_| invalid)?;
        }
        Ok(())
    };
    let check_acceptance =
        |acceptance: &TransferReceiverCommitAcceptance| -> Result<(), &'static str> {
            acceptance.validate().map_err(|_| invalid)?;
            if acceptance.claims.descriptor != *descriptor
                || acceptance.claims.context.actor != expected.context.actor
                || acceptance.claims.context.source_id != expected.context.source_id
                || matches!(action, A::PrepareReceiverCommit { .. })
                    && acceptance.claims.context != expected.context
            {
                return Err(invalid);
            }
            Ok(())
        };
    let identity = match action {
        A::Enqueue { request } => {
            let original = ConversationMediaTransferExpectation::from_enqueue(
                expected.context.clone(),
                expected.binding.clone(),
                request,
            )?;
            if original.descriptor != expected.descriptor {
                return Err(invalid);
            }
            None
        }
        A::Queue { .. } => None,
        A::Query { identity }
        | A::RenewTicket { identity }
        | A::Pause { identity, .. }
        | A::Resume { identity, .. }
        | A::Cancel { identity, .. }
        | A::FinishUpload { identity, .. }
        | A::VerifiedRanges { identity, .. } => Some(identity),
        A::PrepareReceiverCommit { proof } => Some(&proof.claims.descriptor.identity),
        A::ReceiverReceipt { proof } => Some(&proof.claims.receipt.identity),
    };
    if let Some(identity) = identity {
        check_identity(identity)?;
    }
    let kind = match action {
        A::Enqueue { .. } => matches!(response, R::Enqueued { .. } | R::Task { .. }),
        A::RenewTicket { .. } | A::Resume { .. } => {
            matches!(response, R::Ticket { .. } | R::Task { .. })
        }
        A::PrepareReceiverCommit { .. } => matches!(response, R::ReceiverCommitAccepted { .. }),
        A::Queue { .. } => matches!(response, R::Queue { .. }),
        A::VerifiedRanges { .. } => matches!(response, R::VerifiedRanges { .. }),
        _ => matches!(response, R::Task { .. }),
    };
    if !kind {
        return Err(invalid);
    }
    match response {
        R::Enqueued {
            binding, ticket, ..
        }
        | R::Ticket { binding, ticket } => {
            if binding.descriptor != *descriptor
                || binding.context != expected.context
                || binding.expires_at_unix_ms <= now
                || ticket.ticket_id.is_empty()
                || ticket.ticket_id.len() > 128
                || !ticket.ticket_id.is_ascii()
                || ticket.expires_at_unix_ms <= now
                || ticket.expires_at_unix_ms > binding.expires_at_unix_ms
            {
                return Err(invalid);
            }
            ticket.bearer.validate().map_err(|_| invalid)?;
            if let R::Enqueued { task, .. } = response {
                check_task(task)?;
            }
        }
        R::Task {
            task,
            acceptance,
            receipt,
        } => {
            check_task(task)?;
            if let Some(acceptance) = acceptance {
                check_acceptance(acceptance)?;
            }
            if let Some(receipt) = receipt {
                receipt.validate().map_err(|_| invalid)?;
                if receipt.identity != descriptor.identity
                    || receipt.actor != expected.context.actor
                    || receipt.object != descriptor.sink
                    || receipt.size_bytes != descriptor.total_bytes
                    || Some(&receipt.sha256) != descriptor.expected_sha256.as_ref()
                    || task.state != UnifiedTransferState::Completed
                {
                    return Err(invalid);
                }
            }
            if task.state == UnifiedTransferState::Completed && receipt.is_none() {
                return Err(invalid);
            }
        }
        R::ReceiverCommitAccepted { acceptance, task } => {
            check_task(task)?;
            check_acceptance(acceptance)?;
            let A::PrepareReceiverCommit { proof } = action else {
                return Err(invalid);
            };
            if acceptance.claims != proof.claims {
                return Err(invalid);
            }
        }
        R::VerifiedRanges { page } => {
            page.validate().map_err(|_| invalid)?;
            check_identity(&page.identity)?;
            let A::VerifiedRanges {
                expected_revision,
                after_offset,
                limit,
                ..
            } = action
            else {
                return Err(invalid);
            };
            if page.revision != *expected_revision
                || page.chunks.len() > *limit as usize
                || page.chunks.iter().any(|chunk| {
                    after_offset.is_some_and(|offset| chunk.offset <= offset)
                        || descriptor.chunk_length(chunk.offset).ok() != Some(chunk.length)
                })
                || page.next_after_offset.is_some() && page.chunks.len() != *limit as usize
            {
                return Err(invalid);
            }
        }
        R::Queue {
            tasks,
            next_sequence,
        } => {
            let A::Queue {
                after_sequence,
                limit,
            } = action
            else {
                return Err(invalid);
            };
            if tasks.len() > *limit as usize
                || next_sequence.is_some_and(|next| next <= *after_sequence)
            {
                return Err(invalid);
            }
            let mut previous = *after_sequence;
            for task in tasks {
                check_task(task)?;
                if task.accepted_sequence <= previous
                    || next_sequence.is_some_and(|next| task.accepted_sequence > next)
                {
                    return Err(invalid);
                }
                previous = task.accepted_sequence;
            }
        }
        R::ComponentUserDataPrepared { .. } => return Err(invalid),
    }
    Ok(())
}
