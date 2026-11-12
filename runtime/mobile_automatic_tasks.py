"""Android wake transport over the original durable free-plan scheduler.

No polling thread, second plan store, executor, or recovery replay. The owner
must finish cold admission before binding callbacks or accepting new work.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timedelta
import threading
from typing import Any

from core.automation.free_plan_script_port import FreePlanScriptPort
from core.beichen_hub.capabilities.builtins import FoundationCapabilityProvider
from core.beichen_hub.contracts import (
    EventType, HubRunStatus, ScheduleOccurrence, ScheduleOccurrenceStatus, ScheduleOwnership, ScheduledTask, utc_now,
)
from core.beichen_hub.automation_event_policy import (
    AUTOMATION_NOTIFICATION_EVENT, AUTOMATION_SOURCE_INSTANCE, AUTOMATION_SOURCE_MODULE,
)
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.scheduling.repository import SQLiteScheduleRepository
from core.beichen_hub.scheduling.scheduler import ScheduleEventSource
from core.beichen_hub.scheduling.capability_script_runner import CapabilityFreePlanScriptRunner
from core.beichen_hub.scheduling.event_factory import event_for_occurrence, notification_event_for_occurrence
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository


SCHEDULE_CAPABILITIES = frozenset({
    "beichen.schedule.create", "beichen.schedule.list", "beichen.schedule.cancel",
    "beichen.schedule.update", "beichen.schedule.delete",
})


def _original_script_port(value):
    if value is not None and (type(value) is not FreePlanScriptPort
            or type(value._runner) is not CapabilityFreePlanScriptRunner):
        raise ValueError("mobile.schedule.additional_executor_denied")
    return value


def bind_automatic_task_executor(app, current_beichen_authorizer):
    """Rebind the ORIGINAL fixed-capability port after mobile registry composition."""
    from core.beichen_hub.application import _CurrentBeichenScriptAuthorizer
    app.free_plan_script_port = FreePlanScriptPort(
        runner=CapabilityFreePlanScriptRunner(registry=app.capability_registry,
            executor=app.capability_executor, persona_store=app.persona_store),
        authorizer=_CurrentBeichenScriptAuthorizer(current_beichen_authorizer),
    )
    return app.free_plan_script_port


def match_original_automatic_run(repository, runs, record) -> ScheduleOccurrence | None:
    """Match a stored run to its exact original scheduler occurrence; no execution grant."""
    event = record.root_event
    if (runs._database is not repository._database or event.source.adapter != "beichen_internal"
            or event.source.instance_id != AUTOMATION_SOURCE_INSTANCE
            or event.source.module_id != AUTOMATION_SOURCE_MODULE
            or event.metadata.get("trusted_internal_event") is not True
            or event.metadata.get("beichen_automation_task") is not True):
        return None
    if event.event_type == EventType.SCHEDULED_TASK_TRIGGER:
        key = event.payload.metadata.get("occurrence_key")
        schedule_id = event.payload.schedule_id
        review = False
    elif (event.event_type == EventType.SYSTEM_EVENT
            and event.payload.event_name == AUTOMATION_NOTIFICATION_EVENT
            and event.metadata.get("notification") is True):
        key = event.payload.data.get("occurrence_key")
        schedule_id = event.payload.data.get("schedule_id")
        review = True
    else:
        return None
    if not isinstance(key, str) or not isinstance(schedule_id, str):
        return None
    row = repository._database.read_one("""SELECT * FROM schedule_occurrences
        WHERE occurrence_key=? AND schedule_id=?""", (key, schedule_id))
    if row is None:
        return None
    occurrence = ScheduleOccurrence.model_validate(repository._decode_payload(row))
    task = repository.get(schedule_id)
    if (occurrence.occurrence_key != key or occurrence.schedule_id != schedule_id
            or task.schedule_id != schedule_id or task.ownership != ScheduleOwnership.FREE_PLAN):
        return None
    factory = notification_event_for_occurrence if review else event_for_occurrence
    expected = factory(task, occurrence)
    saved_run_id = occurrence.notification_run_id if review else occurrence.run_id
    saved_event_id = occurrence.notification_event_id if review else occurrence.trigger_event_id
    # Registration can commit before the occurrence's submission receipt. In
    # that window the original inbound index is the durable run association.
    if (saved_run_id not in {None, record.state.run_id} or saved_event_id not in {None, event.event_id}
            or record.state.inbound_event_id != event.event_id
            or event.event_id != expected.event_id or event.deduplication_key != expected.deduplication_key
            or event.source != expected.source or event.actor != expected.actor
            or event.session != expected.session or event.reply_target is not None
            or event.metadata != expected.metadata):
        return None
    if review:
        if event.payload.data.get("scheduled_for") != occurrence.scheduled_for.isoformat():
            return None
    elif event.payload.scheduled_for != occurrence.scheduled_for:
        return None
    indexed = runs.find_by_deduplication_key(event.deduplication_key)
    return occurrence if indexed == record else None


class MobileScheduleRepository(SQLiteScheduleRepository):
    """The same original database/codec, with Android delivery quarantine only."""

    def install_android_schema(self) -> None:
        with self._database.transaction() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS mobile_schedule_notification_suppression(
                    occurrence_key TEXT PRIMARY KEY,
                    reason_code TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)

    def abandon_interrupted(self, *, before_workers_started: bool,
                            registered_runs: Mapping[str, str] | None = None) -> dict[str, int]:
        """Cold-only quarantine, after the real run owner has discarded old work.

        Existing receipts remain evidence, never an ACK or an invented terminal
        run status. Future definitions and recurrence times are untouched.
        """
        if before_workers_started is not True:
            raise RuntimeError("mobile.schedule.cold_admission_required")
        abandoned = suppressed = 0
        now = utc_now()
        in_flight = {
            ScheduleOccurrenceStatus.CLAIMED, ScheduleOccurrenceStatus.SUBMITTED,
            ScheduleOccurrenceStatus.COALESCED,
        }
        with self._database.transaction() as connection:
            rows = connection.execute("""
                SELECT * FROM schedule_occurrences
                WHERE status IN ('claimed', 'submitted', 'coalesced')
                   OR notification_pending = 1
            """).fetchall()
            affected: dict[str, list[ScheduleOccurrence]] = {}
            for row in rows:
                item = ScheduleOccurrence.model_validate(self._decode_payload(row))
                if item.notification_prompt and not item.notification_sent:
                    cursor = connection.execute("""
                        INSERT OR IGNORE INTO mobile_schedule_notification_suppression
                        VALUES (?, 'android_process_interrupted', ?)
                    """, (item.occurrence_key, now.isoformat()))
                    suppressed += cursor.rowcount
                if item.status not in in_flight:
                    continue
                receipt = dict(item.receipt or {})
                registered_run_id = (registered_runs or {}).get(item.occurrence_key)
                receipt["android_interruption"] = {
                    "reason_code": "android_process_interrupted",
                    "previous_status": item.status.value,
                    "effect_state": "effect_unknown" if item.run_id is not None or registered_run_id is not None
                        or receipt.get("status") in {"started", "effect_unknown"} else "not_resumed",
                }
                if registered_run_id is not None:
                    receipt["android_interruption"]["registered_run_id"] = registered_run_id
                finished = ScheduleOccurrence.model_validate(item.model_copy(update={
                    "status": ScheduleOccurrenceStatus.FAILED,
                    "result_summary": "android_process_interrupted_not_resumed",
                    "receipt": receipt, "updated_at": now,
                }))
                self._update_occurrence(connection, finished)
                affected.setdefault(item.schedule_id, []).append(item)
                abandoned += 1
            for schedule_id, items in affected.items():
                task = self._get_task(connection, schedule_id)
                abandoned_runs = {item.run_id for item in items if item.run_id is not None}
                update: dict[str, Any] = {}
                if task.last_run_id in abandoned_runs:
                    update["last_run_id"] = None
                if task.pending_coalesced and any(
                    item.status == ScheduleOccurrenceStatus.COALESCED for item in items
                ):
                    update["pending_coalesced"] = False
                if update:
                    update.update(revision=task.revision + 1, updated_at=now)
                    self._update_task(connection, ScheduledTask.model_validate(task.model_copy(update=update)))
        return {"abandoned": abandoned, "notifications_suppressed": suppressed}

    def list_pending_notifications(self, *, limit: int = 100):
        # Apply quarantine before LIMIT so old rows cannot starve new receipts.
        rows = self._database.read_all("""
            SELECT occurrence.* FROM schedule_occurrences AS occurrence
            WHERE notification_pending = 1 AND status IN ('completed', 'failed')
              AND (notification_next_attempt_at IS NULL OR notification_next_attempt_at <= ?)
              AND NOT EXISTS (
                SELECT 1 FROM mobile_schedule_notification_suppression AS suppression
                WHERE suppression.occurrence_key = occurrence.occurrence_key
              )
            ORDER BY updated_at, occurrence_key LIMIT ?
        """, (utc_now().isoformat(), max(1, int(limit))))
        result = []
        for row in rows:
            item = ScheduleOccurrence.model_validate(self._decode_payload(row))
            try:
                task = self.get(item.schedule_id)
            except HubRuntimeError:
                continue
            if item.notification_prompt:
                result.append((task, item))
        return result

    def next_wake_at(self) -> datetime | None:
        row = self._database.read_one("""
            SELECT MIN(wake_at) AS wake_at FROM (
                SELECT next_fire_at AS wake_at FROM scheduled_tasks WHERE status = 'active'
                UNION ALL
                SELECT COALESCE(notification_next_attempt_at, ?) AS wake_at
                FROM schedule_occurrences AS occurrence
                WHERE notification_pending = 1 AND status IN ('completed', 'failed')
                  AND NOT EXISTS (
                    SELECT 1 FROM mobile_schedule_notification_suppression AS suppression
                    WHERE suppression.occurrence_key = occurrence.occurrence_key
                  )
            )
        """, (utc_now().isoformat(),))
        return datetime.fromisoformat(row["wake_at"]) if row and row["wake_at"] else None


    def notification_pending_now(self, occurrence_key: str) -> bool:
        """Revalidate an original review after native foreground admission."""
        return self._database.read_one("""
            SELECT 1 FROM schedule_occurrences AS occurrence
            WHERE occurrence_key = ? AND notification_pending = 1
              AND status IN ('completed', 'failed')
              AND (notification_next_attempt_at IS NULL OR notification_next_attempt_at <= ?)
              AND NOT EXISTS (
                SELECT 1 FROM mobile_schedule_notification_suppression AS suppression
                WHERE suppression.occurrence_key = occurrence.occurrence_key
              )
        """, (occurrence_key, utc_now().isoformat())) is not None


class MobileAutomaticTaskColdGate:
    """Trusted managed component: after original state start, before workers.

    A source pause does not stop this component. A full owner stop revokes the
    gate; the next ordered owner start quarantines its old unfinished work.
    """

    component_name = "android_automatic_task_cold_admission"

    def __init__(self, repository: MobileScheduleRepository, *, run_repository: SQLiteRunRepository):
        if type(run_repository) is not SQLiteRunRepository or run_repository._database is not repository._database:
            raise ValueError("mobile.schedule.same_original_run_repository_required")
        self.repository = repository
        self._runs = run_repository
        self._lock = threading.RLock()
        self._admitted = False
        self._generation = 0
        self._result: dict[str, int] | None = None
        self._last_error: str | None = None

    def start(self) -> None:
        with self._lock:
            if self._admitted:
                return
            try:
                if not self.repository._database.started:
                    raise RuntimeError("mobile.schedule.original_state_not_started")
                self.repository.install_android_schema()
                cancelled_runs, registered_runs = self._discard_original_runs()
                registered_runs.update(self._registration_evidence())
                result = self.repository.abandon_interrupted(before_workers_started=True,
                    registered_runs=registered_runs)
                result["cancelled_runs"] = cancelled_runs
            except Exception as error:
                self._last_error = type(error).__name__
                raise
            self._result = result
            self._generation += 1
            self._last_error = None
            self._admitted = True

    def _discard_original_runs(self) -> tuple[int, dict[str, str]]:
        cancelled = 0
        registered_runs: dict[str, str] = {}
        rows = self.repository._database.read_all("""
            SELECT run_id FROM runs WHERE status IN (?, ?)
        """, (HubRunStatus.QUEUED.value, HubRunStatus.RUNNING.value))
        for row in rows:
            record = self._runs.get(row["run_id"])
            occurrence = match_original_automatic_run(self.repository, self._runs, record)
            if occurrence is None:
                continue
            # The user explicitly approved original cancellation, not a replay
            # or delivery ACK, including the pre-mark_submitted crash window.
            self._runs.cancel_if_active(record.state.run_id, "android_process_interrupted_not_resumed")
            registered_runs[occurrence.occurrence_key] = record.state.run_id
            cancelled += 1
        return cancelled, registered_runs

    def _registration_evidence(self) -> dict[str, str]:
        # A second crash can occur after original cancellation but before the
        # interruption receipt commits. Re-read indexed original registration,
        # including terminal facts, without cancelling or submitting anything.
        evidence: dict[str, str] = {}
        rows = self.repository._database.read_all("""
            SELECT * FROM schedule_occurrences WHERE status IN ('claimed', 'submitted', 'coalesced')
        """)
        for row in rows:
            occurrence = ScheduleOccurrence.model_validate(self.repository._decode_payload(row))
            expected = event_for_occurrence(self.repository.get(occurrence.schedule_id), occurrence)
            record = self._runs.find_by_deduplication_key(expected.deduplication_key)
            if record is not None and match_original_automatic_run(self.repository, self._runs, record) is not None:
                evidence[occurrence.occurrence_key] = record.state.run_id
        return evidence

    def stop(self) -> None:
        with self._lock:
            self._admitted = False

    def admitted(self) -> bool:
        with self._lock:
            return self._admitted

    def health(self) -> Mapping[str, Any]:
        with self._lock:
            return {"status": "healthy" if self._admitted else "degraded"
                    if self._last_error else "stopped", "generation": self._generation,
                    "cold_result": self._result, "last_error": self._last_error}


class MobileScheduleEventSource(ScheduleEventSource):
    """Reuse original claim/event/reconcile semantics, on explicit native signals."""

    def __init__(self, repository: MobileScheduleRepository, *,
                 cold_gate: MobileAutomaticTaskColdGate,
                 arm_alarm: Callable[[datetime | None], Any],
                 admitted: Callable[[], bool],
                 execution_admission: Callable[[ScheduledTask, ScheduleOccurrence], bool],
                 run_registered: Callable[[str], None] | None = None,
                 startup_cutoff: datetime | None = None,
                 operation_guard: Callable[[], Any] = nullcontext,
                 **kwargs):
        if type(cold_gate) is not MobileAutomaticTaskColdGate or cold_gate.repository is not repository:
            raise ValueError("mobile.schedule.same_cold_gate_required")
        _original_script_port(kwargs.get("script_runner"))
        super().__init__(repository, **kwargs)
        self._cold_gate = cold_gate
        self._arm_alarm = arm_alarm
        self._admitted = admitted
        self._execution_admission = execution_admission
        self._run_registered = run_registered
        self._operation_guard = operation_guard
        self._mobile_started = False
        self._mobile_cutoff = startup_cutoff
        self._alarm_state: Any = None
        self._activity_lock = threading.Lock()
        self._active_executions = 0

    def _admission_current(self) -> bool:
        return self._cold_gate.admitted() and self._admitted() is True

    def original_execution_count(self) -> int:
        # The main-thread FGS host must not wait for the scheduler worker lock.
        with self._activity_lock:
            return self._active_executions

    @contextmanager
    def _executing_original(self):
        with self._activity_lock:
            self._active_executions += 1
        try:
            yield
        finally:
            with self._activity_lock:
                self._active_executions -= 1

    def _execution_allowed(self, task, occurrence) -> bool:
        try:
            allowed = self._execution_admission(task, occurrence) is True
        except Exception:
            allowed = False
        return allowed and self._admission_current()

    def start(self, *, submit_event, get_run, script_runner=None, execution_context_provider=None):
        _original_script_port(script_runner)
        with self._operation_guard(), self._lock:
            if not self._admission_current():
                raise RuntimeError("mobile.schedule.admission_required")
            def submit_original(event):
                result = submit_event(event)
                if self._run_registered is not None:
                    try:
                        self._run_registered(result.run_id)
                    except Exception as error:
                        self._notify_result(False, {"event": "schedule.native_projection",
                            "status": "failed", "exception_type": type(error).__name__})
                return result
            self._submit, self._get_run = submit_original, get_run
            if script_runner is not None:
                self._script_runner = script_runner
            self._execution_context_provider = execution_context_provider
            self._started_at = self._mobile_cutoff
            self._startup_reconciled = self._mobile_cutoff is None
            self._stop.clear()
            self._mobile_started = True
            self.definition_changed()

    def stop(self):
        with self._lock:
            self._stop.set()
            self._mobile_started = False
            self._submit = self._get_run = None
            self._alarm_state = self._arm_alarm(None)

    def _recover_claimed(self):
        if self._repository.list_claimed():
            raise RuntimeError("mobile.schedule.unquarantined_claim_denied")

    def _execute_occurrence(self, task, occurrence):
        # A durable original CLAIMED occurrence is real work, including scripts
        # that have no HubRun. Native admission may promote its precise FGS.
        with self._executing_original():
            if not self._execution_allowed(task, occurrence):
                finished = self._repository.mark_submission_failed(
                    occurrence, "mobile.schedule.native_execution_admission_denied")
                self._record_occurrence("schedule.mobile_admission_denied", task, finished)
                return
            super()._execute_occurrence(task, occurrence)

    def _notify_pending(self):
        # Original notify_beichen is a new internal review run, not a passive
        # Android completion notice. It needs the same real foreground gate.
        submit = self._submit
        if submit is None:
            return
        for task, occurrence in self._repository.list_pending_notifications(
            limit=self.config.due_batch_size
        ):
            with self._executing_original():
                try:
                    if not self._execution_allowed(task, occurrence):
                        raise RuntimeError("mobile.schedule.native_execution_admission_denied")
                    if not self._repository.notification_pending_now(occurrence.occurrence_key):
                        continue
                    event = notification_event_for_occurrence(
                        task, occurrence, execution=self._execution_for(task))
                    result = submit(event)
                    self._repository.mark_notification_submitted(
                        occurrence.occurrence_key, event_id=event.event_id, run_id=result.run_id)
                    if self._recorder is not None:
                        self._recorder.record_process_event({
                            "event": "schedule.notification_submitted",
                            "schedule_id": task.schedule_id,
                            "occurrence_key": occurrence.occurrence_key,
                            "run_id": result.run_id,
                        })
                except Exception as error:
                    self._repository.defer_notification(
                        occurrence.occurrence_key, retry_at=utc_now() + timedelta(seconds=5))
                    if self._recorder is not None:
                        self._recorder.record_error(
                            name="scheduler.notification_failed", source_component="beichen.scheduler",
                            payload={"schedule_id": task.schedule_id,
                                     "occurrence_key": occurrence.occurrence_key,
                                     "exception_type": type(error).__name__, "exception_message": str(error)})

    def definition_changed(self):
        """An original mutation/clock/permission event, never a poll."""
        with self._operation_guard(), self._lock:
            try:
                next_at = self._repository.next_wake_at() if self._mobile_started and self._admission_current() else None
                self._alarm_state = self._arm_alarm(next_at)
            except Exception as error:
                # The mutation already committed. Do not lie that its effect failed.
                self._last_error = type(error).__name__
                self._notify_result(False, {"event": "schedule.alarm", "status": "failed",
                                           "exception_type": type(error).__name__})

    def tick_once(self):
        with self._operation_guard(), self._lock:
            if not self._mobile_started or self._stop.is_set() or not self._admission_current():
                raise RuntimeError("mobile.schedule.admission_required")
            try:
                super()._tick()
            except Exception as error:
                self._last_error = type(error).__name__
                self._alarm_state = self._arm_alarm(None)
                self._notify_result(False, {"event": "schedule.tick", "status": "failed",
                                           "exception_type": type(error).__name__})
                raise
            self._last_error = None
            self.definition_changed()
            self._notify_result(True, {"event": "schedule.tick", "status": "succeeded"})

    def terminal_changed(self):
        """Root calls only on the original durable terminal observer, not FINAL."""
        self.tick_once()

    def health(self) -> Mapping[str, Any]:
        with self._lock:
            return {"status": "stopped" if not self._mobile_started else
                    "degraded" if self._last_error else "healthy",
                    "mode": "android_one_shot_alarm", "thread_alive": False,
                    "replay_interrupted": False, "script_executor": "original_capability_port"
                    if self._script_runner is not None else "unavailable",
                    "submitted": self._submitted, "coalesced": self._coalesced,
                    "last_error": self._last_error, "alarm_state": self._alarm_state}


class MobileScheduleSignalWorker:
    """Bounded, event-only transport for original terminal notifications."""

    component_name = "android_automatic_task_signals"

    def __init__(self, tick: Callable[[], Any], *, settled: Callable[[], Any] | None = None):
        self._tick = tick
        self._settled = settled
        self._condition = threading.Condition()
        self._pending = self._executing = self._running = self._accepting = False
        self._thread: threading.Thread | None = None
        self._last_error: str | None = None

    def start(self) -> None:
        with self._condition:
            if self._running:
                return
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("mobile.schedule.signals_cleanup_unknown")
            self._running = self._accepting = True
            self._pending = False
            self._thread = threading.Thread(target=self._loop, name="android-original-schedule-signals", daemon=True)
            self._thread.start()

    def accepting(self) -> bool:
        with self._condition:
            return self._running and self._accepting

    def signal(self) -> bool:
        with self._condition:
            if not self._running or not self._accepting:
                return False
            self._pending = True
            self._condition.notify()
            return True

    def close_admission(self) -> None:
        with self._condition:
            self._accepting = False
            self._pending = False
            self._condition.notify_all()

    def pause_admission(self) -> None:
        with self._condition:
            if self._pending or self._executing:
                raise RuntimeError("mobile.schedule.signals_busy")
            self._accepting = False

    def resume_admission(self) -> None:
        with self._condition:
            if not self._running:
                raise RuntimeError("mobile.schedule.signals_stopped")
            self._accepting = True

    def stop(self, timeout: float = 15.0) -> None:
        with self._condition:
            self._accepting = self._running = self._pending = False
            thread = self._thread
            self._condition.notify_all()
        if thread is not None:
            if thread is threading.current_thread():
                raise RuntimeError("mobile.schedule.signals_self_join_denied")
            thread.join(timeout=max(0.0, timeout))
            if thread.is_alive():
                raise RuntimeError("mobile.schedule.signals_cleanup_unknown")

    def _loop(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: not self._running or self._pending)
                if not self._running:
                    return
                self._pending = False
                self._executing = True
            try:
                self._tick()
                self._last_error = None
            except Exception as error:
                self._last_error = type(error).__name__
            finally:
                with self._condition:
                    self._executing = False
                    self._condition.notify_all()
                if self._settled is not None:
                    try:
                        self._settled()
                    except Exception as error:
                        self._last_error = type(error).__name__

    def snapshot(self) -> Mapping[str, Any]:
        with self._condition:
            return {"running": self._running, "accepting": self._accepting,
                    "pending": self._pending, "executing": self._executing,
                    "thread_alive": self._thread is not None and self._thread.is_alive(),
                    "last_error": self._last_error}

    def health(self) -> Mapping[str, Any]:
        value = dict(self.snapshot())
        value["status"] = "healthy" if value["running"] and not value["last_error"] else "degraded"
        return value


class MobileScheduleService:
    """Original service plus a post-commit wake invalidation, not new handlers."""

    def __init__(self, original, changed: Callable[[], Any]):
        self._original, self._changed = original, changed
        self.last_alarm_error = None

    def __getattr__(self, name):
        return getattr(self._original, name)

    def _mutate(self, name, *args, **kwargs):
        result = getattr(self._original, name)(*args, **kwargs)
        try:
            self._changed()
            self.last_alarm_error = None
        except Exception as error:
            self.last_alarm_error = type(error).__name__
        return result

    def create(self, *args, **kwargs):
        return self._mutate("create", *args, **kwargs)

    def update(self, *args, **kwargs):
        return self._mutate("update", *args, **kwargs)

    def cancel(self, *args, **kwargs):
        return self._mutate("cancel", *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._mutate("delete", *args, **kwargs)


def automatic_task_registrations(persona_store, service):
    """Keep original schemas, hard permissions, effect handlers and receipts."""
    registrations = []
    for item in FoundationCapabilityProvider(persona_store, schedule_service=service).load():
        if item.definition.capability_id not in SCHEDULE_CAPABILITIES:
            continue
        if item.definition.capability_id != "beichen.schedule.list":
            item = replace(item, definition=item.definition.model_copy(update={
                "description": item.definition.description +
                    "北辰自身可管理自动化计划，不依赖北辰核心管理员开关；"
                    "外来请求检查系统解析的真实申请者 automation.manage 权限，planner 字段不授予权限。"
                    "创建计划不授予未来任务执行手机或其他受控操作的权限。"
                    "beichen_governance_effect_denied 表示真实申请者权限拒绝，"
                    "beichen_governance_authorization_unavailable 表示权限无法核验；"
                    "不要通过更改参数反复重试，向用户报告具体错误码。"}))
        registrations.append(item)
    return tuple(registrations)
