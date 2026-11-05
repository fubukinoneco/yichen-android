"""Test APK only: two original Runs and one ordinary scheduled FINAL receipt.

The Kotlin driver owns Alarm/FGS/notification evidence. This module neither
fires a schedule nor acknowledges a response or creates an internal event.
"""
import json
from datetime import timedelta

from core.beichen_hub.contracts import ScheduleOccurrence, occurrence_key_for, utc_now
from core.beichen_hub.governance.contracts import HardPermission


class ScheduledProbeError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _check(value, code):
    if not value:
        raise ScheduledProbeError("scheduled_platform." + code)


class RegisteredScheduledPlatformProbe:
    def __init__(self, bridge, registered, session):
        self.bridge, self.registered = bridge, registered
        self.state = registered["_state"]
        _check(session in self.state["sessions"], "session_not_test_owned")
        host = registered["_scope"](bridge)
        _check(host.governance.authorize_beichen(HardPermission.AUTOMATION_MANAGE).get("allowed") is True,
            "core_permission_required")
        self.session = session
        self.batch = self.state["token"]
        self.name = "p2_" + self.batch.replace("-", "")
        self.due = (utc_now() + timedelta(minutes=4)).replace(microsecond=0)
        self.creator = self.schedule_id = self.future = None
        self.task = None
        self.proof = None
        self.deleted = False

    def begin(self):
        content = ("Give a brief completion summary for this synthetic scheduled task, reference " +
            self.batch + ". Finish the task normally. Do not create another schedule, invoke workbench, "
            "request input, or create files.")
        arguments = {"name_zh": "P2 " + self.batch[:8], "name_en": self.name,
            "content": content, "goal": "Return the synthetic completion to the original creator conversation.",
            "kind": "once", "run_at": self.due.isoformat(), "execution_mode": "non_automation_script",
            "make_up": False, "planner": "Registered P2 platform test", "notify_beichen": False}
        self.content = content
        self.arguments = arguments
        return {"batch_id": self.batch, "session_id": self.session,
            "due_at_millis": int(self.due.timestamp() * 1000),
            "task_text": ("Use the original beichen_describe_capability for beichen.schedule.create if its tool "
                "is not yet exposed. Create exactly one authorized future mobile test task using the original "
                "beichen_schedule_create tool, with these exact arguments: " + json.dumps(arguments) +
                ". Do not execute it now, create another task, or send its future result now. "
                "Do not enable notify_beichen: that is an extra internal review, not the system notification. "
                "Finish this creator conversation normally after the original creation result."),
            "restore_required": False}

    def _owner(self):
        return self.bridge._require_owner()

    def _tools(self, owner, run_id):
        with self.registered["_readonly"](self.state["runtime_db"]) as db:
            calls = [row[0] for row in db.execute(
                "SELECT tool_call_id FROM tool_executions WHERE run_id=? AND result_payload IS NOT NULL",
                (run_id,))]
        return [owner.app.runtime_state.tool_executions.lookup_by_identity(run_id, call) for call in calls]

    def _same_definition(self, task):
        _check(task.created_by_run_id == self.creator and task.name_en == self.name
            and task.kind.value == "once" and task.run_at == self.due
            and task.execution_mode.value == "non_automation_script" and not task.notify_beichen
            and not task.make_up and len(task.content) == 1
            and task.content[0].kind == "text" and task.content[0].text == self.content,
            "task_definition_changed")
        if self.task is not None:
            _check(task.source == self.task.source
                and task.actor == self.task.actor and task.session == self.task.session
                and task.reply_target == self.task.reply_target, "task_origin_changed")

    def creator_confirmation(self, run_id):
        owner = self._owner()
        record = owner.formal_host.trusted_run(run_id)
        _check(record.root_event.session.session_id == self.session, "creator_session_changed")
        pending = record.state.pending_interaction
        if record.state.status.value != "waiting_for_confirmation":
            _check(record.state.status.value != "waiting_for_input", "creator_input_not_authorized")
            return {"ready": False, "run_status": record.state.status.value}
        _check(pending is not None and pending.kind.value == "confirmation"
            and pending.metadata.get("capability_id") == "beichen.schedule.create", "creator_confirmation_not_authorized")
        repository = owner.app.runtime_state.tool_executions
        row = repository._database.read_one("SELECT * FROM tool_executions WHERE run_id=? AND tool_call_id=?",
            (run_id, pending.metadata.get("tool_call_id")))
        _check(row is not None and row["result_payload"] is not None, "creator_request_missing")
        request, result = repository._decode_request(row), repository._decode_result(row)
        _check(request.arguments == self.arguments and request.capability_id == "beichen.schedule.create"
            and request.run_id == run_id and request.invocation_id == pending.requested_by_invocation_id
            and request.arguments_hash == pending.metadata.get("arguments_hash")
            and result.status.value == "confirmation_required", "creator_request_changed")
        return {"ready": True, "run_id": run_id, "session_id": self.session,
            "interaction_id": str(pending.interaction_id), "exact_task_arguments_verified": True}

    def bind(self, creator):
        _check(self.creator is None and creator in self.state["runs"], "creator_binding_invalid")
        owner = self._owner()
        record = owner.app.runtime_state.run_repository.get(creator)
        _check(record.state.status.value == "completed" and
            record.root_event.session.session_id == self.session, "creator_not_completed")
        tools = [item for item in self._tools(owner, creator) if item is not None and
            item.llm_name == "beichen_schedule_create" and item.status.value == "succeeded"]
        _check(len(tools) == 1 and isinstance(tools[0].output, dict), "one_original_create_required")
        identifier = tools[0].output.get("schedule_id")
        _check(isinstance(identifier, str) and identifier, "schedule_result_missing")
        self.creator, self.schedule_id = creator, identifier
        task = owner.app.schedule_service._repository.get(identifier)
        self._same_definition(task)
        _check(task.source == record.root_event.source and task.actor == record.root_event.actor
            and task.session == record.root_event.session and task.reply_target == record.root_event.reply_target,
            "creator_provenance_changed")
        self.task = task
        _check((self.due - utc_now()).total_seconds() >= 15, "future_window_lost")
        return {"bound": True, "batch_id": self.batch, "creator_run_id": creator,
            "schedule_id": identifier, "session_id": self.session,
            "due_at_millis": int(self.due.timestamp() * 1000), "notify_beichen": False,
            "restore_required": True}

    def observe(self):
        _check(self.schedule_id is not None and not self.deleted, "observation_order_invalid")
        owner = self._owner()
        repository = owner.app.schedule_service._repository
        key = occurrence_key_for(self.schedule_id, self.due)
        row = repository._database.read_one("SELECT * FROM schedule_occurrences WHERE occurrence_key=?", (key,))
        if row is None:
            return {"phase": "awaiting_natural_occurrence", "completed": False, "restore_required": True}
        occurrence = ScheduleOccurrence.model_validate(repository._decode_payload(row))
        _check(occurrence.schedule_id == self.schedule_id and occurrence.plan_revision == self.task.revision,
            "occurrence_definition_changed")
        if occurrence.run_id is None:
            return {"phase": "awaiting_original_run_binding", "completed": False, "restore_required": True}
        _check(self.future in {None, occurrence.run_id}, "future_run_changed")
        record = owner.app.runtime_state.run_repository.get(occurrence.run_id)
        _check(owner.native_outbound.is_scheduled_run(record) and record.root_event.reply_target is None
            and record.root_event.payload.schedule_id == self.schedule_id
            and record.root_event.payload.metadata.get("occurrence_key") == key, "future_origin_invalid")
        self.future = occurrence.run_id
        self.state["runs"].add(self.future)
        status = record.state.status.value
        if status != "completed":
            _check(status not in {"failed", "cancelled", "timed_out"}, "future_terminal_failure")
            return {"phase": "original_run", "run_id": self.future, "run_status": status,
                "completed": False, "restore_required": True}
        origin = {"schedule_id": self.schedule_id, "occurrence_key": key}
        deliveries = [item for item in owner.app.runtime.inspect_run_responses(self.future)
            if item.response is not None and item.response.kind.value == "final"
            and item.response.metadata.get("mobile_scheduled_origin") == origin]
        _check(len(deliveries) <= 1, "duplicate_scheduled_delivery")
        if not deliveries or deliveries[0].status.value != "delivered":
            return {"phase": "awaiting_original_ui_ack", "run_id": self.future,
                "run_status": status, "completed": False, "restore_required": True}
        item = deliveries[0]
        response = item.response
        texts = [part.text for part in response.items if part.kind == "text" and part.text.strip()]
        _check(owner.native_outbound.validate_delivery(str(response.response_id)) is None
            and str(response.run_id) == self.future
            and "mobile_outbound_intent_id" not in response.metadata
            and response.reply_target is not None
            and response.reply_target.address.get("session_id") == self.session
            and bool(texts) and all(part.kind == "text" for part in response.items), "original_final_receipt_invalid")
        with self.registered["_readonly"](self.state["ui"]) as db:
            receipt = db.execute("SELECT session_id FROM ui_deliveries WHERE response_id=?",
                (str(response.response_id),)).fetchone()
            visible = db.execute("SELECT hidden FROM ui_conversations WHERE session_id=?", (self.session,)).fetchone()
            previews = {row[0] for row in db.execute("SELECT text FROM ui_messages WHERE session_id=? AND role='HUB'",
                (self.session,))}
        _check(receipt is not None and receipt[0] == self.session and visible is not None
            and visible[0] == 0 and all(text in previews for text in texts), "original_ui_persistence_missing")
        incoming = owner.app.information_control._repository.query(event_id=record.root_event.event_id)
        expressed = owner.app.information_control._repository.query(response_id=str(response.response_id))
        _check(incoming is not None and expressed is not None and expressed.status.value == "journaled"
            and expressed.journal_receipt is not None
            and expressed.final_information.path == incoming.final_information.path, "original_m01_missing")
        self.proof = {"verified": True, "completed": True, "batch_id": self.batch,
            "creator_run_id": self.creator, "run_id": self.future, "schedule_id": self.schedule_id,
            "session_id": self.session, "occurrence_key": key, "run_status": status,
            "internal_identity_retained": True, "original_tool_created": True,
            "original_final_verified": True, "original_final_response_id": str(response.response_id),
            "original_outbound_acked": True, "ui_receipt_count": 1, "ui_preview_matches": True,
            "original_m01_journaled": True, "notify_beichen": False,
            "platform_proven_by_python": False, "restore_required": True}
        return dict(self.proof)

    def delete(self):
        if self.deleted:
            return {"deleted": True, "restore_required": False}
        if self.schedule_id is None:
            return {"deleted": False, "restore_required": False, "reason": "no_bound_schedule"}
        owner = self._owner()
        task = owner.app.schedule_service._repository.get(self.schedule_id)
        self._same_definition(task)
        from mobile_automation_commands import invoke_automation
        result = invoke_automation(owner, "free_delete", {"schedule_id": self.schedule_id,
            "expected_definition": task.model_dump(mode="json")})
        _check(result.get("applied") is True and result["detail"]["item"]["status"] == "deleted",
            "original_delete_not_applied")
        self.deleted = True
        return {"deleted": True, "original_cas_delete": True, "schedule_id": self.schedule_id,
            "restore_required": False}

    def finish(self):
        _check(self.proof is not None and self.deleted
            and self.state["runs"] == {self.creator, self.future}, "two_original_runs_not_complete")
        return {**self.proof, "dedicated_task_deleted": True, "restore_required": False,
            "scope": "original_schedule_creator_and_future_final_outbox_ui_ack"}


def create_registered_scheduled_platform_probe(bridge, registered, session):
    return RegisteredScheduledPlatformProbe(bridge, registered, session)
