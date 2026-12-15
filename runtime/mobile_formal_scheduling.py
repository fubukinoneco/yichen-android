"""Android delta for the original single-Runner formal-task safe boundary.

Only scheduling facts live here. Formal authority, proposals, ACKs, commits and
source consumption remain in the existing formal host and business owners.
"""
from __future__ import annotations

import inspect
import time
from contextlib import nullcontext
from collections import deque
from dataclasses import dataclass
from functools import partial, update_wrapper
from types import FunctionType, MethodType
from typing import Literal
from uuid import uuid4

from core.beichen_hub.agent.runner import AgentRunner
from core.beichen_hub.connectors.framework import FRAMEWORK_ADAPTER, FRAMEWORK_CONNECTOR_ID
from core.beichen_hub.contracts import (
    AgentPendingModelInvocation, AgentPendingTerminalResponse, AgentPendingToolBatch,
    AgentSafeBoundaryCheckpoint, AgentSession, EventType, HubLifecycleStatus, HubResponseKind,
    HubRunStatus, RunDirective, RunDirectiveKind,
)
from core.beichen_hub.coordinator import RunCoordinator, _WorkItem, is_speech_delivery_feedback
from core.beichen_hub.errors import (
    HUB_INPUT_QUEUE_FULL, HUB_RUNTIME_DEGRADED_INGRESS_DENIED,
    HUB_RUNTIME_NOT_RUNNING, HubRuntimeError,
)
from core.beichen_hub.agent.messages import compact_transcript, discard_unexecuted_tail_calls, estimate_messages_tokens
from core.beichen_hub.processor import RunCancelledError
from core.beichen_hub.runtime import BeichenHubRuntime
from core.beichen_hub.runtime_config import BEICHEN_LOGICAL_RUN_CONCURRENCY_LIMIT
from core.beichen_hub.state_store.agent_session_repository import SQLiteAgentSessionRepository
from mobile_formal_runner_process import bind_formal_process
from mobile_image_token_budget import estimate_mobile_messages_tokens
from mobile_journal_compaction import compact_journal_transcript


_Reason = Literal["direct_user_interaction", "later_same_path_input",
                  "personality_model_switch", "formal_task_dependency"]
_TERMINAL = {HubRunStatus.COMPLETED, HubRunStatus.FAILED,
             HubRunStatus.CANCELLED, HubRunStatus.TIMED_OUT}


@dataclass(frozen=True)
class FormalTaskReference:
    formal_run_id: str
    job_id: str

    def __post_init__(self):
        if any(not isinstance(value, str) or not value or len(value) > 256
               or any(character.isspace() for character in value)
               for value in (self.formal_run_id, self.job_id)):
            raise ValueError("invalid formal task reference")


class MobileFormalCheckpoint(AgentSafeBoundaryCheckpoint):
    reason: _Reason = "later_same_path_input"


class MobileFormalSession(AgentSession):
    safe_boundary_checkpoint: MobileFormalCheckpoint | None = None


class MobileFormalDirective(RunDirective):
    safe_boundary_reason: _Reason | None = None


def _method_template(function, *, expected_parameters, replacements):
    """Reuse a pinned local function, without changing its module globals."""
    if (tuple(inspect.signature(function).parameters) != expected_parameters
            or function.__closure__ is not None):
        raise RuntimeError("mobile.formal.local_method_contract_changed")
    namespace = dict(function.__globals__)
    for name, (original, replacement) in replacements.items():
        if namespace.get(name) is not original or name not in function.__code__.co_names:
            raise RuntimeError("mobile.formal.local_method_binding_changed")
        namespace[name] = replacement
    cloned = FunctionType(function.__code__, namespace, function.__name__,
                          function.__defaults__)
    cloned.__kwdefaults__ = function.__kwdefaults__
    return update_wrapper(cloned, function)


class MobileFormalSessionRepository(SQLiteAgentSessionRepository):
    # The original SQL/CAS/lease implementation and the same agent_sessions row
    # remain authoritative; only its JSON reader accepts the extra true reason.
    acquire = _method_template(SQLiteAgentSessionRepository.acquire,
        expected_parameters=("self", "run_id", "root_event_id", "generation"),
        replacements={"AgentSession": (AgentSession, MobileFormalSession)})
    save = _method_template(SQLiteAgentSessionRepository.save,
        expected_parameters=("self", "lease", "session"),
        replacements={"AgentSession": (AgentSession, MobileFormalSession)})
    _decode = _method_template(SQLiteAgentSessionRepository._decode,
        expected_parameters=("self", "row"),
        replacements={"AgentSession": (AgentSession, MobileFormalSession)})


def mobile_formal_session_repository(existing):
    if type(existing) is not SQLiteAgentSessionRepository:
        raise RuntimeError("mobile.formal.session_owner_contract_changed")
    return MobileFormalSessionRepository(existing._database, existing._codec)


class MobileFormalAgentRunner(AgentRunner):
    process = bind_formal_process(AgentRunner.process)
    _compact_session_transcript = _method_template(AgentRunner._compact_session_transcript,
        expected_parameters=("self", "lease", "session"),
        replacements={"compact_transcript": (compact_transcript, compact_journal_transcript),
            "estimate_messages_tokens": (estimate_messages_tokens, estimate_mobile_messages_tokens)})
    _apply_frozen_history_compaction = _method_template(AgentRunner._apply_frozen_history_compaction,
        expected_parameters=("self", "lease", "session", "context_token_budget"),
        replacements={"compact_transcript": (compact_transcript, compact_journal_transcript),
            "estimate_messages_tokens": (estimate_messages_tokens, estimate_mobile_messages_tokens)})
    _safe_boundary_checkpoint = staticmethod(_method_template(
        AgentRunner._safe_boundary_checkpoint,
        expected_parameters=("context", "session", "output", "reason"),
        replacements={"AgentSafeBoundaryCheckpoint":
                      (AgentSafeBoundaryCheckpoint, MobileFormalCheckpoint)}))
    _handoff_to_later_input = _method_template(AgentRunner._handoff_to_later_input,
        expected_parameters=("self", "context", "session", "output"),
        replacements={"AgentSession": (AgentSession, MobileFormalSession)})

    def _yield_at_safe_boundary(self, context, lease, session, *, output, reason=None):
        selected_reason = reason or context.safe_boundary_reason()
        if selected_reason != "formal_task_dependency":
            return super()._yield_at_safe_boundary(context, lease, session,
                output=output, reason=selected_reason)
        checkpoint = self._safe_boundary_checkpoint(context, session, output=output,
            reason=selected_reason)
        pending, transcript = session.pending, list(session.transcript)
        if isinstance(pending, (AgentPendingModelInvocation, AgentPendingToolBatch,
                                AgentPendingTerminalResponse)):
            pending = None
            transcript = discard_unexecuted_tail_calls(transcript)
        session = self._save(lease, session.model_copy(update={"pending": pending,
            "transcript": transcript, "safe_boundary_checkpoint": checkpoint}))
        self._recorder.record_process_event({"event": "agent.formal_task_dependency_checkpoint",
            "run_id": context.run_state.run_id,
            "source_invocation_id": getattr(output, "invocation_id", None)
                or getattr(session.pending, "invocation_id", None)})
        return MobileFormalDirective(kind=RunDirectiveKind.REQUEUE_AT_SAFE_BOUNDARY,
            safe_boundary_reason=selected_reason)


class MobileFormalRunCoordinator(RunCoordinator):
    def __init__(self, *, formal_work_finished, formal_activity, formal_identity=None,
                 formal_response_ready=None, workspace_feedback=None, **kwargs):
        super().__init__(**kwargs)
        if BEICHEN_LOGICAL_RUN_CONCURRENCY_LIMIT != 1:
            raise RuntimeError("mobile.formal.single_runner_contract_changed")
        self._formal_work_finished = formal_work_finished
        self._formal_response_ready = formal_response_ready
        self._formal_activity = formal_activity
        self._formal_identity = formal_identity
        self._physical_activity = {}
        self._requested_formal_tasks = {}
        self._admitted_formal_tasks = {}
        self._pending_formal_tasks = {}
        self._workspace_feedback = workspace_feedback
        self._workspace_feedback_runs = set()
        self._workspace_feedback_checked = set()
        self._workspace_feedback_parked = set()

    def submit(self, event, *, on_accepted=None, continuation_source_run_id=None):
        feedback = self._workspace_feedback
        if feedback is not None and feedback.is_workspace_feedback(event):
            from mobile_workspace.contracts import fail
            fail("feedback_typed_admission_required")
        return super().submit(event, on_accepted=on_accepted,
            continuation_source_run_id=continuation_source_run_id)

    def _enqueue_workspace_feedback_locked(self, run_id):
        if run_id in self._active_runs or any(work.run_id == run_id
                for queue in self._queues.values() for work in queue):
            return
        record = self._repository.get(run_id)
        if record.state.status != HubRunStatus.QUEUED:
            return
        work = _WorkItem(run_id=run_id, scheduling_key=record.scheduling_key,
            generation=self.generation, lease_id=uuid4().hex)
        queue = self._queues.setdefault(record.scheduling_key, deque())
        if not queue:
            self._session_order.append(record.scheduling_key)
        queue.append(work)
        self._capacity_used += 1

    def submit_workspace_feedback(self, purpose, *, on_accepted=None,
                                  continuation_source_run_id=None):
        feedback = self._workspace_feedback
        if feedback is None:
            raise ValueError("workspace feedback owner is unavailable")
        # Identity is pinned before the original condition/Core transaction,
        # and released before any scheduler worker invokes a model.
        with self._formal_identity.authenticated_operation():
            data = feedback.require(purpose)
            if continuation_source_run_id != str(data.task.owner_run_id):
                raise ValueError("workspace feedback continuation changed")
            event = purpose.event
            with self._condition:
                if not self._accepting:
                    raise HubRuntimeError(HUB_RUNTIME_NOT_RUNNING, "Beichen Hub is not accepting events.", retryable=True)
                if data.feedback_run_id is None and self._capacity_used >= self._config.input_queue_size:
                    raise HubRuntimeError(HUB_INPUT_QUEUE_FULL, "Beichen Hub input capacity is full.", retryable=True)
                normalized = self._information_adapter.adapt_workspace_feedback(event, purpose)
                result = feedback.registration.register(event, task=purpose.task,
                    normalized_information=normalized)
                self._workspace_feedback_runs.add(result.run_id)
                self._workspace_feedback_checked.add(result.run_id)
                # Acceptance failure parks this exact durable Run. The generic
                # submit's cancellation handler is intentionally not entered.
                self._enqueue_workspace_feedback_locked(result.run_id)
                try:
                    self._bind_or_inherit_logical_work_thread(event, result.run_id,
                        continuation_source_run_id=continuation_source_run_id)
                    if on_accepted is not None:
                        on_accepted(result)
                    if self._recorder is not None:
                        self._recorder.record_submission(event, result)
                finally:
                    self._condition.notify_all()
                return result

    def park_workspace_feedback(self, run_id):
        with self._condition:
            self._workspace_feedback_runs.add(run_id)
            self._workspace_feedback_checked.add(run_id)
            self._workspace_feedback_parked.add(run_id)
            for key, queue in tuple(self._queues.items()):
                kept = deque(work for work in queue if work.run_id != run_id)
                self._capacity_used -= len(queue) - len(kept)
                if kept:
                    self._queues[key] = kept
                else:
                    self._queues.pop(key, None)
                    self._session_order = deque(item for item in self._session_order if item != key)

    def wake_workspace_feedback(self, run_id):
        with self._condition:
            if not self._generation_active:
                return
            self._workspace_feedback_runs.add(run_id)
            self._workspace_feedback_checked.add(run_id)
            self._workspace_feedback_parked.discard(run_id)
            self._enqueue_workspace_feedback_locked(run_id)
            self._condition.notify_all()

    def _workspace_feedback_ready_locked(self, run_id):
        if run_id in self._workspace_feedback_parked:
            return False
        feedback = self._workspace_feedback
        if feedback is None:
            return True
        return feedback.execution_ready_cached(self._repository.get(run_id))

    def register_formal_task_dependency(self, parent_run_id, task, *, generation):
        with self._condition:
            if (generation != self.generation or not self._generation_active
                    or parent_run_id not in self._active_runs
                    or self._repository.get(parent_run_id).state.status != HubRunStatus.RUNNING
                    or self._admitted_formal_tasks.get(parent_run_id) == task):
                return False
            self._requested_formal_tasks.setdefault(parent_run_id, set()).add(task)
            self._condition.notify_all()
            return True

    def _record_admission_locked(self, run_id, task):
        metadata = self._repository.get(run_id).root_event.source.metadata
        if (metadata.get("formal_run_id") != task.formal_run_id
                or metadata.get("formal_job_id") != task.job_id
                or self._admitted_formal_tasks.get(run_id, task) != task):
            raise ValueError("formal scheduling admission does not match its run")
        self._admitted_formal_tasks[run_id] = task

    def _track_formal_pending_locked(self, run_id):
        task = self._admitted_formal_tasks.get(run_id)
        if task is not None:
            self._pending_formal_tasks.setdefault(task, set()).add(run_id)

    def _untrack_formal_pending_locked(self, run_id):
        task = self._admitted_formal_tasks.get(run_id)
        pending = self._pending_formal_tasks.get(task)
        if pending is not None:
            pending.discard(run_id)
            if not pending:
                self._pending_formal_tasks.pop(task, None)

    def _waits_for_formal_child_locked(self, run_id):
        return any(any(child != run_id for child in self._pending_formal_tasks.get(task, ()))
                   for task in self._requested_formal_tasks.get(run_id, ()))

    def _queued_parent_has_later_message_locked(self, scheduling_key):
        for work in list(self._queues.get(scheduling_key, ()))[1:]:
            if not self._workspace_feedback_ready_locked(work.run_id):
                return False
            event = self._repository.get(work.run_id).trigger_event
            if event.event_type != EventType.MESSAGE and not is_speech_delivery_feedback(event):
                return False
            if (not event.metadata.get("beichen_agent_task_feedback")
                    and str(event.source.metadata.get("reply_policy", "")) in {"no_reply", "silent_task"}):
                if event.execution is not None:
                    return False
                continue
            return True
        return False

    def _queued_parent_waits_for_formal_child_locked(self, scheduling_key):
        queue = self._queues.get(scheduling_key)
        return bool(queue and self._waits_for_formal_child_locked(queue[0].run_id)
                    and not self._queued_parent_has_later_message_locked(scheduling_key))

    def _next_ready_work(self):
        if self._logical_work_threads is not None:
            paths = self._logical_work_threads.queued_handoff_paths()
            self._session_order = deque(sorted(self._session_order, key=lambda key: key not in paths))
        for _ in range(len(self._session_order)):
            key = self._session_order.popleft()
            queue = self._queues.get(key)
            if queue:
                kept = deque()
                for candidate in queue:
                    if self._workspace_feedback_ready_locked(candidate.run_id):
                        kept.append(candidate)
                    else:
                        self._workspace_feedback_parked.add(candidate.run_id)
                self._capacity_used -= len(queue) - len(kept)
                queue = kept
                if queue:
                    self._queues[key] = queue
            if not queue:
                self._queues.pop(key, None)
                continue
            if (key in self._active_sessions or self._queued_parent_waits_for_formal_child_locked(key)
                    or not self._workspace_feedback_ready_locked(queue[0].run_id)
                    or queue[0].not_before_monotonic > time.monotonic()):
                self._session_order.append(key)
                continue
            work = queue.popleft()
            if queue:
                self._session_order.append(key)
            else:
                self._queues.pop(key, None)
            return work
        return None

    def _next_later_input(self, work):
        with self._condition:
            result = super()._next_later_input(work)
            # An admitted but unproved callback is not a reason to discard the
            # owner's response or hand off its model to an unready Run.
            if result is not None and not self._workspace_feedback_ready_locked(result[0]):
                return None
            return result

    def _safe_boundary_reason_locked(self, work):
        if self._personality_switching:
            return "personality_model_switch"
        if self._next_later_input(work) is not None:
            return "later_same_path_input"
        if self._waits_for_formal_child_locked(work.run_id):
            return "formal_task_dependency"
        return super()._safe_boundary_reason_locked(work)

    def _queued_head_is_direct_locked(self, scheduling_key):
        return (not self._queued_parent_waits_for_formal_child_locked(scheduling_key)
                and super()._queued_head_is_direct_locked(scheduling_key))

    def _inherit_later_input_work_thread(self, work, target_run_id):
        if not self._is_work_active(work):
            raise RunCancelledError("run generation is no longer active")
        if self._repository.get(target_run_id).scheduling_key != work.scheduling_key:
            raise ValueError("formal dependency handoff requires the same channel path")
        feedback = self._workspace_feedback
        record = self._repository.get(target_run_id)
        if feedback is not None and record.root_event.source.metadata.get("mobile_workspace") is not None:
            with self._formal_identity.authenticated_operation():
                if feedback.is_workspace_feedback(record.root_event):
                    feedback.source_for_run(str(target_run_id)).require_current()
                else:
                    feedback.store.require_execution(str(target_run_id))
                inherited = super()._inherit_later_input_work_thread(work, target_run_id)
        else:
            inherited = super()._inherit_later_input_work_thread(work, target_run_id)
        with self._condition:
            for task in self._requested_formal_tasks.get(work.run_id, ()):
                self._requested_formal_tasks.setdefault(target_run_id, set()).add(task)
        return inherited

    def _notify_formal_finished(self, run_id):
        # The actual worker has returned and published its response. No
        # scheduler/identity lock is held during original ACK/commit work.
        try:
            self._formal_work_finished(str(run_id), self.generation)
        except Exception as error:
            self._observe({"event": "formal_task.local_settlement_failed", "run_id": run_id,
                "exception_type": type(error).__name__})

    def _execute(self, work):
        with self._condition:
            task = self._admitted_formal_tasks.get(work.run_id)
        if task is not None:
            activity = self._formal_activity()
            activity.__enter__()
            with self._condition:
                self._physical_activity[work.lease_id] = activity
        return super()._execute(work)

    def _work_finished(self, work, future):
        with self._condition:
            activity = self._physical_activity.pop(work.lease_id, None)
        try:
            with self._condition:
                super()._work_finished(work, future)
                record = self._repository.get(work.run_id)
                if work.run_id in self._workspace_feedback_parked:
                    if (self._generation_active and record.state.status == HubRunStatus.QUEUED
                            and self._workspace_feedback_ready_locked(work.run_id)):
                        self._workspace_feedback_parked.discard(work.run_id)
                        self._enqueue_workspace_feedback_locked(work.run_id)
                task = self._admitted_formal_tasks.get(work.run_id)
                if record.state.status != HubRunStatus.QUEUED:
                    self._untrack_formal_pending_locked(work.run_id)
                if record.state.status in _TERMINAL:
                    self._requested_formal_tasks.pop(work.run_id, None)
                    self._admitted_formal_tasks.pop(work.run_id, None)
                    self._workspace_feedback_checked.discard(work.run_id)
                    self._workspace_feedback_runs.discard(work.run_id)
                self._condition.notify_all()
            if task is not None and record.state.status != HubRunStatus.QUEUED:
                self._notify_formal_finished(work.run_id)
            if record.state.status in _TERMINAL and self._workspace_feedback is not None:
                self._workspace_feedback.retire(work.run_id)
        finally:
            if activity is not None:
                activity.__exit__(None, None, None)

    def _publish_for_work(self, work, kind, items, metadata, emission_key=None):
        guard = (self._formal_identity.authenticated_operation()
                 if self._formal_identity is not None else nullcontext())
        with guard:
            response = super()._publish_for_work(work, kind, items, metadata, emission_key)
        if (kind == HubResponseKind.PROGRESS and self._formal_response_ready is not None
                and work.run_id in self._admitted_formal_tasks):
            self._formal_response_ready(str(work.run_id), self.generation)
        return response

    def cancel(self, run_id, *, reason):
        guard = (self._formal_identity.authenticated_operation()
                 if self._formal_identity is not None else nullcontext())
        with guard:
            with self._condition:
                record = super().cancel(run_id, reason=reason)
                task = self._admitted_formal_tasks.get(run_id)
                inactive = run_id not in self._active_runs
                if record.state.status == HubRunStatus.CANCELLED:
                    self._requested_formal_tasks.pop(run_id, None)
                    if inactive:
                        self._untrack_formal_pending_locked(run_id)
                        self._admitted_formal_tasks.pop(run_id, None)
                    self._condition.notify_all()
        # Settlement owns a different formal coordinator; never wait for it
        # with either the identity pin or the execution condition held.
        if task is not None and inactive and record.state.status == HubRunStatus.CANCELLED:
            self._notify_formal_finished(run_id)
        return record

    def stop(self, *, graceful_timeout_seconds):
        # Missing private reproof is not cancellation. Drop only in-memory
        # unclaimed feedback work; original recover_runnable owns the next boot.
        with self._condition:
            for key, queue in tuple(self._queues.items()):
                kept = deque(work for work in queue if self._workspace_feedback_ready_locked(work.run_id))
                self._capacity_used -= len(queue) - len(kept)
                if kept:
                    self._queues[key] = kept
                else:
                    self._queues.pop(key, None)
                    self._session_order = deque(item for item in self._session_order if item != key)
        result = super().stop(graceful_timeout_seconds=graceful_timeout_seconds)
        if not self._generation_active:
            with self._condition:
                self._requested_formal_tasks.clear()
                self._pending_formal_tasks.clear()
        return result


class MobileFormalBeichenRuntime(BeichenHubRuntime):
    def __init__(self, *, formal_host, scheduled_response_router=None,
                 workspace_output_ready=None, workspace_feedback=None, **kwargs):
        super().__init__(**kwargs)
        from mobile_server_guest import GuestRunProcessor
        self._processor = GuestRunProcessor(self._processor, formal_host)
        self._formal_host = formal_host
        self._scheduled_response_router = scheduled_response_router
        self._workspace_output_ready = workspace_output_ready
        self._workspace_feedback = workspace_feedback
        factory = partial(MobileFormalRunCoordinator,
            formal_work_finished=formal_host.formal_child_finished,
            formal_response_ready=formal_host.formal_response_ready,
            formal_activity=formal_host.formal_execution_activity,
            formal_identity=formal_host.identity, workspace_feedback=workspace_feedback)
        self._original_start = MethodType(_method_template(BeichenHubRuntime.start,
            expected_parameters=("self",),
            replacements={"RunCoordinator": (RunCoordinator, factory)}), self)
        if workspace_feedback is not None:
            workspace_feedback.install_claim_guard(self)

    def start(self):
        return self._original_start()

    def submit_workspace_feedback(self, event, *, purpose, on_accepted=None,
                                  continuation_source_run_id=None):
        feedback = self._workspace_feedback
        if feedback is None:
            raise ValueError("workspace feedback owner is unavailable")
        with self._formal_host.identity.authenticated_operation():
            feedback.require(purpose, event=event)
            with self._lock:
                coordinator = self._coordinator
                if (self._lifecycle_status != HubLifecycleStatus.RUNNING
                        or type(coordinator) is not MobileFormalRunCoordinator):
                    raise HubRuntimeError(HUB_RUNTIME_NOT_RUNNING, "Beichen Hub is not running.", retryable=True)
                if (self._logical_work_threads is not None and not self._logical_work_threads_active
                        and self._degraded_ingress_predicate is not None
                        and not self._degraded_ingress_predicate(event)):
                    raise HubRuntimeError(HUB_RUNTIME_DEGRADED_INGRESS_DENIED,
                        "Only the minimal trusted ingress is available while cognition is degraded.", retryable=True)
                if self._recorder is not None:
                    self._recorder.record_inbound_event(event)
                self._expire_waiting_interactions_if_running()
                try:
                    return coordinator.submit_workspace_feedback(purpose, on_accepted=on_accepted,
                        continuation_source_run_id=continuation_source_run_id)
                finally:
                    wait = getattr(self, "mobile_interaction_expiry_wait", None)
                    if wait is not None:
                        wait.notify()

    def rebind_workspace_feedback(self, run_id):
        feedback = self._workspace_feedback
        if feedback is None:
            raise ValueError("workspace feedback owner is unavailable")
        with self._formal_host.identity.authenticated_operation():
            source = feedback.source_for_run(run_id)
            data = source.require_current()
            with self._lock:
                coordinator = self._coordinator
                if (self._lifecycle_status != HubLifecycleStatus.RUNNING
                        or type(coordinator) is not MobileFormalRunCoordinator):
                    raise HubRuntimeError(HUB_RUNTIME_NOT_RUNNING, "Beichen Hub is not running.", retryable=True)
                with coordinator._condition:
                    coordinator._bind_or_inherit_logical_work_thread(data.event, data.feedback_run_id,
                        continuation_source_run_id=str(data.task.owner_run_id))
                    coordinator.wake_workspace_feedback(data.feedback_run_id)

    def rebind_workspace_accepted(self, run_id):
        with self._formal_host.identity.authenticated_operation():
            self._workspace_feedback.store.require_execution(run_id)
            with self._lock:
                coordinator = self._coordinator
                if (self._lifecycle_status != HubLifecycleStatus.RUNNING
                        or type(coordinator) is not MobileFormalRunCoordinator):
                    raise HubRuntimeError(HUB_RUNTIME_NOT_RUNNING, "Beichen Hub is not running.", retryable=True)
                coordinator.wake_workspace_feedback(run_id)

    def _publish_response(self, run_id, trigger_event, kind, items, metadata,
                          emission_key, *, blocking=True):
        router = self._scheduled_response_router
        if kind == HubResponseKind.FINAL and router is not None:
            record = self._repository.get(run_id)
            if router.is_scheduled_run(record):
                return router.publish_scheduled_final(run_id, trigger_event, items,
                    metadata, emission_key, publish=super()._publish_response, blocking=blocking)
        response = super()._publish_response(run_id, trigger_event, kind, items,
            metadata, emission_key, blocking=blocking)
        if response is not None and self._workspace_output_ready is not None:
            try:
                target = response.reply_target
                workspace_id = target.address.get("workspace_id")
                if (target.adapter == FRAMEWORK_ADAPTER
                        and target.metadata.get("connector_id") == FRAMEWORK_CONNECTOR_ID
                        and isinstance(workspace_id, str) and workspace_id
                        and target.instance_id == workspace_id):
                    if "mobile_workspace_route" in trigger_event.source.metadata:
                        from mobile_workspace.origin_contracts import FrameworkPdiFrozenRouteV2
                        route = FrameworkPdiFrozenRouteV2.model_validate(
                            trigger_event.source.metadata["mobile_workspace_route"])
                        if (route.workspace_id != workspace_id
                                or route.account_id != target.address.get("account_id")
                                or route.conversation_id != target.address.get("conversation_id")
                                or route.conversation_kind != target.address.get("scope")
                                or route.origin.kind != target.address.get("transport")):
                            return response
                        # Server scope and its authenticated PDI carrier are distinct.
                        workspace_id = route.host_source_ref.source_workspace_id
                    # The producer may hold the coordinator condition. This is
                    # only an async native hint, never a source/identity query.
                    self._workspace_output_ready(workspace_id)
            except Exception:
                pass
        return response

    def submit_formal_event(self, event, *, task, on_accepted=None,
                            continuation_source_run_id=None):
        if not isinstance(task, FormalTaskReference):
            raise TypeError("a validated formal task reference is required")
        if (event.source.metadata.get("formal_run_id") != task.formal_run_id
                or event.source.metadata.get("formal_job_id") != task.job_id):
            raise ValueError("formal scheduling admission does not match its event")
        # Acceptance synchronously binds the original execution in SQLite.
        # Pin identity before runtime/coordinator locks, as native scheduled
        # reconciliation does, never while waiting for the physical model.
        with self._formal_host.identity.authenticated_operation():
            with self._lock:
                coordinator = self._coordinator
                if (self._lifecycle_status != HubLifecycleStatus.RUNNING
                        or type(coordinator) is not MobileFormalRunCoordinator):
                    raise HubRuntimeError(HUB_RUNTIME_NOT_RUNNING, "Beichen Hub is not running.", retryable=True)
                with coordinator._condition:
                    def accepted(submission):
                        coordinator._record_admission_locked(submission.run_id, task)
                        if on_accepted is not None:
                            on_accepted(submission)

                    result = super().submit_event_with_acceptance(event, on_accepted=accepted,
                        continuation_source_run_id=continuation_source_run_id)
                    if result.run_id in coordinator._active_runs or any(
                            work.run_id == result.run_id for queue in coordinator._queues.values() for work in queue):
                        coordinator._track_formal_pending_locked(result.run_id)
                        coordinator._condition.notify_all()
                    else:
                        coordinator._admitted_formal_tasks.pop(result.run_id, None)
                    return result

    def register_formal_task_dependency(self, parent_run_id, task, *, generation):
        with self._lock:
            coordinator = self._coordinator
            if self._lifecycle_status != HubLifecycleStatus.RUNNING or coordinator is None:
                return False
            return coordinator.register_formal_task_dependency(parent_run_id, task, generation=generation)
