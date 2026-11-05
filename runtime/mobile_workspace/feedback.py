"""W01's one-purpose, run-bound Workbench feedback source.

The original Host-issued root snapshot is re-read by the existing transport.
Only this owner can combine that private capture with an actual terminal Task
and Core mapping. Purposes share the existing bounded session evidence map;
they are neither wire DTOs nor another business queue or durable proof table.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import secrets
import time
from types import MethodType

from core.beichen_hub.agent_tasks.repository import SQLiteAgentTaskRepository
from core.beichen_hub.contracts import HubRunStatus, SubmissionResult
from core.beichen_hub.processor import RunCancelledError
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from mobile_workbench_feedback_validation import build_workbench_feedback_from_task

from . import identity_port
from .contracts import digest, fail
from .feedback_registration import WorkspaceFeedbackRegistration
from .origin_contracts import PDI_CLIENT_VERSION_V3


_SEAL = object()
_ACTIVE = frozenset({"queued", "running", "waiting_for_input", "waiting_for_confirmation"})


@dataclass(frozen=True, slots=True)
class _FeedbackPurpose:
    owner: object = field(repr=False)
    session: object = field(repr=False)
    root: object = field(repr=False)
    task: object
    event: object
    owner_path: object
    root_sha256: str
    owner_event_sha256: str
    event_sha256: str
    feedback_run_id: str | None
    _seal: object = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class WorkspaceFeedbackSource:
    """Distinct from AcceptedWorkspaceSource: owner and feedback Runs differ."""
    _purpose: _FeedbackPurpose = field(repr=False)

    @property
    def owner_source(self):
        return self._purpose.root

    @property
    def owner_run_id(self):
        return self.owner_source.run_id

    @property
    def run_id(self):
        return self._purpose.feedback_run_id

    @property
    def event_sha256(self):
        return self._purpose.event_sha256

    def require_current(self):
        return self._purpose.owner.require(self._purpose, executable=True)


class WorkspaceFeedbackOwner:
    def __init__(self, workspace, application):
        self.workspace, self.store, self.application = workspace, workspace.store, application
        self.host = self.store.host
        self.runs = application.runtime_state.run_repository
        self.tasks = application.runtime_state.agent_tasks
        self.registration = WorkspaceFeedbackRegistration(self.runs, self.tasks.repository)
        self._scan_session = None
        self._scan_after = ""
        self._claim_original = None

    @property
    def gateway(self):
        gateway = self.host.workbench_gateway
        if gateway is None or gateway.application is not self.application or gateway.formal_host is not self.host:
            fail("feedback_owner_unavailable")
        return gateway

    @staticmethod
    def _root_hash(source):
        return digest({"authority": source.authority, "incoming": source.incoming,
            "binding": source.binding, "run_id": source.run_id,
            "issued": source.issued.model_dump(mode="json") if source.issued is not None else None,
            "framework": source.framework_message.model_dump(mode="json") if source.framework_message is not None else None,
            "route": source.framework_route.model_dump(mode="json") if source.framework_route is not None else None,
            "native_person": source._native_person_basis_json, "selector": source._selector_source_json})

    def _entries(self, session):
        with identity_port._LOCK:
            return tuple((handle, purpose) for handle, purpose in session._issued_sources.items()
                if type(purpose) is _FeedbackPurpose and purpose._seal is _SEAL and purpose.owner is self)

    def _current_purposes(self):
        with identity_port._LOCK:
            sessions = tuple(identity_port._SESSIONS.get(self.host.identity, {}).values())
        return tuple((handle, purpose) for session in sessions for handle, purpose in self._entries(session))

    def _root_current(self, purpose, snapshot):
        root = purpose.root
        if (root.run_id is None or root.origin_route_version != "pdi.desktop.v2"
                or root.issued is None or root._selector_source_json is None
                or self._root_hash(root) != purpose.root_sha256):
            fail("feedback_root_changed")
        root.require_recipient(snapshot, self.store.authority(purpose.session))
        binding = identity_port.selector_source(self.host.identity, purpose.session.peer_handle,
            store=self.store, current=snapshot)
        self.store.require_selector_evidence(root, binding)
        owner = self.host.trusted_run(root.run_id, read_only=True)
        if (owner.root_event.metadata.get("beichen_agent_task_feedback") is True
                or digest(owner.root_event.model_dump(mode="json")) != purpose.owner_event_sha256):
            fail("feedback_root_changed")
        return owner

    def _data(self, purpose, *, event=None, executable=False):
        with self.runs._database.transaction() as connection:
            data = self.registration.validator.validate_in_transaction(connection,
                event or purpose.event, expected_task=purpose.task,
                expected_feedback_run_id=purpose.feedback_run_id)
            if (data.owner_path != purpose.owner_path
                    or digest(data.owner.root_event.model_dump(mode="json")) != purpose.owner_event_sha256
                    or digest(data.event.model_dump(mode="json")) != purpose.event_sha256
                    or executable and (data.feedback_run_id != purpose.feedback_run_id
                        or data.feedback_run_id is None or data.task.feedback_accepted_at is None)):
                fail("feedback_binding_changed")
            return data

    def require(self, purpose, *, event=None, executable=False):
        with self.host.identity.authenticated_operation() as snapshot:
            self.workspace._require_owner()
            if (type(purpose) is not _FeedbackPurpose or purpose._seal is not _SEAL or purpose.owner is not self
                    or identity_port.authorize_session(self.host.identity, purpose.session.session_handle) is not purpose.session
                    or purpose.session.client_version != PDI_CLIENT_VERSION_V3):
                fail("feedback_purpose_stale")
            with identity_port._LOCK:
                if not any(original is purpose for _, original in self._entries(purpose.session)):
                    fail("feedback_purpose_stale")
            self._root_current(purpose, snapshot)
            data = self._data(purpose, event=event, executable=executable)
            self.gateway.require_workspace_feedback_task(data)
            return data

    def _inspect_task(self, task_id, owner_run_id, *, expected_run_id=None):
        task = self.tasks.get_task(task_id)
        if task is None or str(task.owner_run_id) != owner_run_id:
            fail("feedback_task_mismatch")
        owner = self.runs.get(owner_run_id)
        event = build_workbench_feedback_from_task(task, owner.root_event)
        with self.runs._database.transaction() as connection:
            data = self.registration.validator.validate_in_transaction(connection, event,
                expected_task=task, expected_feedback_run_id=expected_run_id)
        self.gateway.require_workspace_feedback_task(data)
        return data

    def _publish(self, purpose):
        session = purpose.session
        with identity_port._LOCK:
            if identity_port._SESSIONS.get(self.host.identity, {}).get(session.session_handle) is not session:
                fail("feedback_purpose_stale")
            previous = [(handle, original) for handle, original in self._entries(session)
                if original.task.task_id == purpose.task.task_id]
            if previous and previous[0][1] == purpose:
                return previous[0][1]
            if not previous and len(session._issued_sources) >= identity_port._MAX_CAPTURED_SOURCES:
                fail("source_capture_capacity_exceeded")
            for handle, _ in previous:
                session._issued_sources.pop(handle, None)
            session._issued_sources[secrets.token_urlsafe(32)] = purpose
        return purpose

    def prepare(self, session, captured, *, task_id, owner_run_id, feedback_run_id):
        """Hand off temporary root capture to an independent exact purpose."""
        with self.host.identity.authenticated_operation() as snapshot:
            self.workspace._require_owner()
            captured = identity_port.require_issued_source(self.host.identity, session, captured)
            root = self.store.source_for_run(owner_run_id, recipient=session)
            if (root is None or root.issued != captured.issued
                    or root.framework_message.host_source_ref != captured.host_source_ref):
                fail("feedback_root_changed")
            if not root.has_native_person_basis:
                # Ordinary/BOT rows have no original sealed session contract.
                # A fresh DTO must not silently upgrade their continuation.
                fail("feedback_source_unsupported")
            data = self._inspect_task(task_id, owner_run_id, expected_run_id=feedback_run_id)
            if data.feedback_run_id != feedback_run_id:
                fail("feedback_run_mismatch")
            purpose = _FeedbackPurpose(self, session, root, data.task, data.event, data.owner_path,
                self._root_hash(root), digest(data.owner.root_event.model_dump(mode="json")),
                digest(data.event.model_dump(mode="json")), data.feedback_run_id, _seal=_SEAL)
            self._root_current(purpose, snapshot)
            # Existing Core mapping is reconciled, never submitted a second time.
            if data.feedback_run_id is not None:
                self.gateway.register_workspace_feedback(data)
                self.tasks.acknowledge_feedback(task_id, feedback_event_id=data.event.event_id)
                data = self._inspect_task(task_id, owner_run_id, expected_run_id=data.feedback_run_id)
                purpose = _FeedbackPurpose(self, session, root, data.task, data.event, data.owner_path,
                    purpose.root_sha256, purpose.owner_event_sha256,
                    digest(data.event.model_dump(mode="json")), data.feedback_run_id, _seal=_SEAL)
            purpose = self._publish(purpose)
            self.require(purpose, executable=data.feedback_run_id is not None)
            self.gateway.resume_workspace_feedback(task_id)
            if data.feedback_run_id is not None:
                self.wake(data.feedback_run_id)
            return {"prepared": True, "task_id": task_id, "owner_run_id": owner_run_id,
                "feedback_run_id": data.feedback_run_id}

    def for_submission(self, event, owner_run_id):
        matches = [purpose for _, purpose in self._current_purposes()
            if str(purpose.task.owner_run_id) == str(owner_run_id)
            and purpose.event.event_id == event.event_id]
        if len(matches) != 1:
            fail("feedback_reproof_required")
        purpose = matches[0]
        self.require(purpose)
        with self.runs._database.transaction() as connection:
            data = self.registration.validator.validate_in_transaction(connection, event,
                expected_task=purpose.task, expected_feedback_run_id=purpose.feedback_run_id)
        # Intake time may differ on delivery; freeze the actual first Core bytes,
        # or keep the persisted bytes when this is an exact duplicate.
        return self._publish(_FeedbackPurpose(self, purpose.session, purpose.root,
            data.task, data.event, data.owner_path, purpose.root_sha256,
            purpose.owner_event_sha256, digest(data.event.model_dump(mode="json")),
            purpose.feedback_run_id, _seal=_SEAL))

    def after_delivery(self, task_id, submission):
        """Only the original Task ACK may turn prepared feedback executable."""
        candidates = [purpose for _, purpose in self._current_purposes() if purpose.task.task_id == task_id]
        if len(candidates) != 1:
            fail("feedback_reproof_required")
        prepared = candidates[0]
        with self.host.identity.authenticated_operation() as snapshot:
            identity_port.authorize_session(self.host.identity, prepared.session.session_handle)
            self._root_current(prepared, snapshot)
            data = self._inspect_task(task_id, str(prepared.task.owner_run_id), expected_run_id=str(submission.run_id))
            before_ack = data.task.model_copy(update={"feedback_accepted_at": prepared.task.feedback_accepted_at,
                "revision": prepared.task.revision})
            expected_revision = prepared.task.revision + (prepared.task.feedback_accepted_at is None)
            if (before_ack != prepared.task or data.task.feedback_accepted_at is None
                    or data.task.revision != expected_revision
                    or data.event.model_copy(update={"received_at": prepared.event.received_at}) != prepared.event):
                fail("feedback_ack_changed")
            purpose = _FeedbackPurpose(self, prepared.session, prepared.root, data.task, data.event,
                data.owner_path, prepared.root_sha256, prepared.owner_event_sha256,
                digest(data.event.model_dump(mode="json")), data.feedback_run_id, _seal=_SEAL)
            purpose = self._publish(purpose)
            self.require(purpose, executable=True)
            self.wake(data.feedback_run_id)

    def source_for_run(self, run_id):
        purposes = [purpose for _, purpose in self._current_purposes() if purpose.feedback_run_id == str(run_id)]
        if len(purposes) != 1:
            fail("feedback_reproof_required")
        purpose = purposes[0]
        self.require(purpose, executable=True)
        return WorkspaceFeedbackSource(purpose)

    def inspect_terminal(self, record):
        """Only exclude settled feedback from playback, never authorize it."""
        if record.state.status.value in _ACTIVE:
            fail("feedback_binding_changed")
        task_id = record.root_event.metadata.get("task_id")
        task = self.tasks.get_task(task_id) if isinstance(task_id, str) else None
        if task is None:
            fail("feedback_task_mismatch")
        data = self._inspect_task(task.task_id, str(task.owner_run_id),
            expected_run_id=str(record.state.run_id))
        root = self.store.source_for_event(data.owner.root_event, inspect_only=True)
        if (root is None or root.run_id != str(task.owner_run_id) or root.issued is None
                or data.event != record.root_event or task.feedback_accepted_at is None):
            fail("feedback_binding_changed")

    def is_workspace_feedback(self, event):
        """A reject/classification check, never a grant from copied metadata."""
        if event.source.metadata.get("mobile_workspace") is not None and event.metadata.get("beichen_agent_task_feedback") is True:
            return True
        rows = self.runs._database.read_all(
            "SELECT owner_run_id FROM agent_tasks WHERE feedback_event_id=? OR task_id IN "
            "(SELECT task_id FROM agent_tasks WHERE 'beichen-agent-task-feedback:' || task_id=?)",
            (event.event_id, event.deduplication_key))
        for row in rows:
            owner = self.runs.get(row["owner_run_id"])
            if owner.root_event.source.metadata.get("mobile_workspace") is not None:
                return True
        duplicate = self.runs.find_by_deduplication_key(event.deduplication_key)
        return bool(duplicate is not None and duplicate.root_event.metadata.get("beichen_agent_task_feedback") is True
            and duplicate.root_event.source.metadata.get("mobile_workspace") is not None)

    def ready_cached(self, run_id):
        now = time.time_ns() // 1_000_000
        return any(purpose.feedback_run_id == str(run_id) and purpose.task.feedback_accepted_at is not None
            and not purpose.session._appearance_retiring and purpose.session.expires_at_unix_ms > now
            for _, purpose in self._current_purposes())

    def execution_ready_cached(self, record):
        if self.is_workspace_feedback(record.root_event):
            return self.ready_cached(str(record.state.run_id))
        if record.root_event.source.metadata.get("mobile_workspace") is None:
            return True
        try:
            return self.store.execution_ready_cached(record)
        except Exception:
            return False

    def retire(self, run_id):
        with identity_port._LOCK:
            for handle, purpose in self._current_purposes():
                if purpose.feedback_run_id == str(run_id):
                    purpose.session._issued_sources.pop(handle, None)

    def close(self):
        with identity_port._LOCK:
            for handle, purpose in self._current_purposes():
                purpose.session._issued_sources.pop(handle, None)
        self._scan_session, self._scan_after = None, ""

    def wake(self, run_id):
        runtime = self.application.runtime
        if getattr(runtime, "_coordinator", None) is not None:
            runtime.rebind_workspace_feedback(str(run_id))

    def install_claim_guard(self, runtime):
        """Keep the exact repository; guard only its existing execution CAS."""
        original = self.runs.claim_for_execution
        if getattr(original, "__func__", None) is not SQLiteRunRepository.claim_for_execution:
            fail("feedback_repository_contract_changed")
        self._claim_original = original

        def claim(repository, run_id, *, generation, lease_id):
            record = repository.get(run_id)
            typed = self.is_workspace_feedback(record.root_event)
            if not typed and record.root_event.source.metadata.get("mobile_workspace") is None:
                return original(run_id, generation=generation, lease_id=lease_id)
            root_authorized = False
            try:
                with self.host.identity.authenticated_operation():
                    if not typed:
                        # The original CAS opens BEGIN IMMEDIATE itself. Pin
                        # its existing Core lock across source read and claim,
                        # rather than nesting another SQLite transaction.
                        with repository._database._lock:
                            self.store.require_execution(str(run_id))
                            root_authorized = True
                            return original(run_id, generation=generation, lease_id=lease_id)
                    source = self.source_for_run(str(run_id))
                    purpose = source._purpose
                    return self.registration.claim(purpose.event, task=purpose.task,
                        owner_event_sha256=purpose.owner_event_sha256, run_id=run_id,
                        generation=generation, lease_id=lease_id)
            except Exception as error:
                if root_authorized:
                    # Original CAS/information failures keep their original
                    # failure path; they are not source-reproof pauses.
                    raise
                coordinator = runtime._coordinator
                if coordinator is not None:
                    coordinator.park_workspace_feedback(str(run_id))
                self.retire(str(run_id))
                raise RunCancelledError("workspace.feedback_reproof_required" if typed
                    else "workspace.accepted_reproof_required") from error

        self.runs.claim_for_execution = MethodType(claim, self.runs)

    def pending(self, session, *, limit):
        """Bounded rotating scan; current purposes cannot starve later Tasks."""
        with self.host.identity.authenticated_operation() as snapshot:
            self.workspace._require_owner()
            if identity_port.authorize_session(self.host.identity, session.session_handle) is not session:
                fail("feedback_purpose_stale")
            if session.client_version != PDI_CLIENT_VERSION_V3:
                fail("incompatible")
            if self._scan_session is not session:
                self._scan_session, self._scan_after = session, ""
            authority = self.store.authority(session)
            with self.store.database.transaction(write=False) as connection:
                roots = connection.execute("SELECT run_id FROM mobile_workspace_admissions "
                    "WHERE origin_route_version='pdi.desktop.v2' AND run_id IS NOT NULL "
                    "AND json_extract(authority_json,'$.session_source_key')=? ORDER BY run_id",
                    (self.store.recipient_key(authority),)).fetchall()
            root_ids = [row["run_id"] for row in roots]
            rows = self.runs._database.read_all("SELECT t.*,e.run_id AS feedback_run_id,r.status AS feedback_status "
                "FROM agent_tasks t LEFT JOIN inbound_events e ON e.event_id=t.feedback_event_id "
                "LEFT JOIN runs r ON r.run_id=e.run_id WHERE t.task_kind='workbench_task' "
                "AND t.finished_at IS NOT NULL AND t.feedback_event_id IS NOT NULL "
                "AND t.owner_run_id IN (SELECT value FROM json_each(?)) "
                "AND (t.feedback_accepted_at IS NULL OR r.status IN ('queued','running','waiting_for_input','waiting_for_confirmation')) "
                "AND t.task_id>? ORDER BY t.task_id LIMIT ?", (json.dumps(root_ids), self._scan_after, limit))
            if not rows:
                self._scan_after = ""
                return {"items": []}
            self._scan_after = rows[-1]["task_id"]
            items = []
            for row in rows:
                task = SQLiteAgentTaskRepository._decode(row)
                if any(purpose.task == task and purpose.feedback_run_id == row["feedback_run_id"]
                        and purpose.session is session for _, purpose in self._entries(session)):
                    continue
                source = self.store.source_for_run(str(task.owner_run_id), recipient=session)
                if source is None or source.issued is None:
                    fail("feedback_root_changed")
                source.require_recipient(snapshot, authority)
                self._inspect_task(task.task_id, str(task.owner_run_id), expected_run_id=row["feedback_run_id"])
                items.append({"task_id": task.task_id, "owner_run_id": str(task.owner_run_id),
                    "feedback_run_id": row["feedback_run_id"],
                    "delivery": source.issued.delivery.model_dump(mode="json"),
                    "origin_route_version": "pdi.desktop.v2"})
            return {"items": items}
