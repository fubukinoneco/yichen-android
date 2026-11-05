"""W01 data registration on the original Core database and repository.

Only the non-interaction Run/inbound/information insertion is specialized.
The immutable repository instance, codec, schema and transaction still own
every row. This module issues no source permission or execution readiness.
"""
from __future__ import annotations

from dataclasses import replace

from core.beichen_hub.contracts import EventType, HubRunState, HubRunStatus, SubmissionResult, utc_now
from core.beichen_hub.errors import HUB_INVALID_TRANSITION, HubRuntimeError
from core.beichen_hub.run_repository import RunRecord
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from mobile_workbench_feedback_validation import WorkbenchFeedbackValidator
from .contracts import digest


class WorkspaceFeedbackRegistration:
    def __init__(self, runs, tasks):
        if type(runs) is not SQLiteRunRepository:
            raise RuntimeError("workspace.feedback_repository_contract_changed")
        self.runs = runs
        self.validator = WorkbenchFeedbackValidator(runs, tasks)

    def register(self, event, *, task, normalized_information):
        """Validate both duplicate paths and insert all three facts atomically."""
        runs = self.runs
        with runs._database.transaction() as connection:
            data = self.validator.validate_in_transaction(connection, event,
                expected_task=task, normalized_information=normalized_information)
            if data.feedback_run_id is not None:
                record = self.validator._read_run(connection, data.feedback_run_id)
                return SubmissionResult(event_id=data.event.event_id,
                    run_id=record.state.run_id, accepted=True, duplicate=True,
                    current_status=record.state.status)
            state = HubRunState.create(event.event_id)
            record = RunRecord(state=state, root_event=event, trigger_event=event,
                scheduling_key=data.owner_path.path_key,
                queue_sequence=runs._next_queue_sequence(connection))
            runs._insert_record(connection, record)
            runs._insert_event(connection, event, state.run_id)
            runs._register_information(connection, event, state.run_id,
                normalized_information=normalized_information)
            # Registration hooks cannot silently replace the Task/owner/event.
            self.validator.validate_in_transaction(connection, event,
                expected_task=task, expected_feedback_run_id=state.run_id,
                normalized_information=normalized_information)
            return SubmissionResult(event_id=event.event_id, run_id=state.run_id,
                accepted=True, scheduled=True, current_status=state.status)

    def claim(self, event, *, task, owner_event_sha256, run_id, generation, lease_id):
        """Restrict the original non-interaction execution CAS in one Core txn.

        The owned source guard must already pin current native/root authority.
        This small CAS follows the immutable repository's claim_for_execution;
        it does not replace its generic path or issue execution permission.
        """
        runs = self.runs
        with runs._database.transaction() as connection:
            data = self.validator.validate_in_transaction(connection, event,
                expected_task=task, expected_feedback_run_id=run_id)
            if data.event != event or digest(data.owner.root_event.model_dump(mode="json")) != owner_event_sha256:
                raise ValueError("workbench feedback execution snapshot changed")
            record = runs._get_in_transaction(connection, run_id)
            if record.state.status != HubRunStatus.QUEUED:
                raise HubRuntimeError(HUB_INVALID_TRANSITION, "Only a queued run can be claimed.")
            claimed = replace(record, state=record.state.transition(HubRunStatus.RUNNING),
                execution_lease_id=lease_id, execution_generation=generation, recovered_from_crash=False)
            runs._update_record(connection, claimed)
            if (runs._information_control is not None
                    and claimed.trigger_event.event_type != EventType.SYSTEM_EVENT):
                runs._information_control.claim_inbound_in_transaction(connection,
                    claimed.trigger_event.event_id, claimed.state.run_id,
                    claimed.state.started_at or utc_now())
            self.validator.validate_in_transaction(connection, event,
                expected_task=task, expected_feedback_run_id=run_id)
            return claimed
