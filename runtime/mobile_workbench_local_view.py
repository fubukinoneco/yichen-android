"""Passive views of the authenticated workspace's original Workbench stores."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import threading

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.v2 import standard_port_contracts as p
from core.yichen_llm_workbench.v2.business_journal import (
    BusinessJournal, JournalCatalogPage, JournalError, _MAX_EVENT_BYTES,
)
from core.yichen_llm_workbench.v2.contracts import (
    OwnerRef, TaskLifecycleState, TaskLookupDisposition, canonical_sha256,
)
from core.yichen_llm_workbench.v2.control_settings import WorkbenchV2SettingsStore
from core.yichen_llm_workbench.v2.name_catalog import NameCatalog
from core.yichen_llm_workbench.v2.standard_control_port import (
    CONTROL_COMMAND_CATALOG_REVISION, CONTROL_COMMAND_DESCRIPTORS, parse_standard_control_request,
)
from core.yichen_llm_workbench.v2.store.store import _PinnedDirectoryAuthority
from core.yichen_llm_workbench.v2.task_runtime_history import CurrentTaskHistoryPort
from core.yichen_llm_workbench.v2.task_runtime_ports import CurrentControlPortService, CurrentTaskPortService
from workbench_filesystem import install_posix_directory_handles
from xingshi_contracts import AuthenticatedXingshiScope


READ_OPERATIONS = frozenset({
    "llm.control.catalog", "llm.control.snapshot", "llm.control.observation.task.list",
    "llm.control.observation.task.get", "llm.control.observation.task.transcript",
})


def _failure(code, message):
    return p.StandardPortProtocolError(p.StandardPortError(code=code, message=message, retryable=False))


@dataclass(frozen=True)
class _ReadScope:
    owner: OwnerRef
    caller_ref: str = "host:android-workbench-management"


class _ReadOnlyBusinessJournal(BusinessJournal):
    def __init__(self, directory):
        # Keep the original bounded/no-follow reader, but never create its root.
        self.directory = Path(directory).absolute()
        self.max_event_bytes = _MAX_EVENT_BYTES
        self._lock = threading.RLock()
        self._writers = {}
        self._closed = False
        self._authority = _PinnedDirectoryAuthority((self.directory,), create=False, borrow_live_epoch=False)
        self._authority.__enter__()
        self._directory_fd = None
        if os.name != "nt":
            self._directory_fd = next(int(handle) for path, handle, _identity, _final in self._authority._handles
                                      if path == self.directory)


class _ReadOnlySettingsStore(WorkbenchV2SettingsStore):
    def __init__(self, directory):
        # Original path_lock creates parents; load itself needs no writer lock.
        self.config_dir = Path(directory).resolve()
        self.settings_path = self.config_dir / "settings.json"
        self._legacy_route_resolver = None


class _AbsentJournal:
    def catalog(self, **_kwargs):
        return JournalCatalogPage((), None)

    def read(self, *_args, **_kwargs):
        raise JournalError("business history does not exist")


class MobileWorkbenchLocalView:
    """A read projection, not a task/control runtime or an authentication owner.

    The caller must hold the original formal identity authenticated_operation
    and recheck governance workbench.call before and after each result. Its root
    is MobileBeichenOwner.root; its scope is that same formal_host.scope.
    """

    execution_ref = staticmethod(CurrentTaskPortService.execution_ref)

    def __init__(self, root, *, scope, clock=None):
        if type(scope) is not AuthenticatedXingshiScope:
            raise TypeError("Local Workbench views require the original authenticated scope")
        self.root = Path(root).resolve() / "workbench"
        self.scope = scope
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.settings_store = _ReadOnlySettingsStore(self.root / "v2_control")
        self._lock = threading.RLock()
        self._closed = False
        self._cursors = {}
        self.journal = None
        self._read_scope = _ReadScope(OwnerRef(owner_namespace="yichen.android", owner_id=scope.person_id))

    def status(self):
        return {"state": "local-read-only", "read_only": True, "execution_ready": False,
                "settings_initialized": self.settings_store.settings_path.is_file(),
                "management": {"standard_control_port": False, "local_observation": True,
                               "task_cancel": False}}

    def close(self):
        with self._lock:
            self._closed = True
            self._cursors.clear()

    def call_control(self, payload):
        with self._lock:
            if self._closed:
                raise RuntimeError("mobile.workbench.local_view_closed")
            request = parse_standard_control_request(payload)
            if request.operation not in READ_OPERATIONS:
                raise _failure("mobile.workbench.local_view_read_only", "This view does not execute control commands.")
            if isinstance(request, (p.StandardControlCatalogRequest, p.StandardControlSnapshotRequest)):
                return self._settings(request).model_dump(mode="json")
            with self._history() as sessions:
                if isinstance(request, p.StandardControlTaskObservationListRequest):
                    response = self._list(request, sessions)
                else:
                    session = next((item for item in sessions if self.execution_ref(item) == request.execution_ref), None)
                    if isinstance(request, p.StandardControlTaskTranscriptRequest):
                        # Reuse the exact original sanitization, cursor and DTO projection.
                        response = CurrentControlPortService._transcript(self, request, session, self._read_scope)
                    else:
                        response = self._get(request, session, sessions)
                return response.model_dump(mode="json")

    def _settings(self, request):
        if not self.settings_store.settings_path.exists():
            raise _failure("mobile.workbench.settings_uninitialized", "Workbench settings have not been initialized.")
        settings = self.settings_store.load()
        if isinstance(request, p.StandardControlCatalogRequest):
            return p.StandardControlCatalogResponse(catalog_revision=CONTROL_COMMAND_CATALOG_REVISION,
                settings_revision=settings.revision,
                commands=tuple(item for item in CONTROL_COMMAND_DESCRIPTORS if item.command_ref in READ_OPERATIONS))
        names = NameCatalog.load_managed().health()
        return p.StandardControlSnapshotResponse(
            settings=p.StandardControlSettingsProjection(settings_revision=settings.revision,
                active_main_slots=settings.active_main_slots, child_slots_per_main=settings.child_slots_per_main,
                compression_target_tokens=settings.compression_target_tokens,
                agent_name_display_locale=settings.agent_name_display_locale),
            model_settings=p.StandardControlModelSettingsProjection(
                default_main_model_ref=settings.default_main_model_ref,
                role_default_model_refs=settings.role_default_model_refs,
                allowed_child_model_refs=settings.allowed_child_model_refs,
                child_model_selection_policy=settings.child_model_selection_policy,
                default_reasoning_option_ref=settings.default_reasoning_option_ref),
            model_options=None,
            name_catalog=p.StandardNameCatalogHealthProjection(catalog_revision=names.catalog_revision,
                default_locale=names.default_locale, available_main_names=names.available_main_names,
                available_child_names=names.available_child_names, status=names.status),
        )

    @contextmanager
    def _history(self):
        # Journal and legacy reads share the original sandbox ancestor adapter.
        install_posix_directory_handles()
        kernel_root = self.root / "v2_kernel"
        directory = kernel_root / "business-history"
        journal = _ReadOnlyBusinessJournal(directory) if directory.exists() else _AbsentJournal()
        self.journal = journal
        try:
            history = CurrentTaskHistoryPort(journal=journal, legacy_data_root=kernel_root, clock=self.clock)
            sessions = history.sessions()
            yield tuple(item for item in sessions if item.spec.caller.origin.owner == self._read_scope.owner)
        finally:
            self.journal = None
            if isinstance(journal, BusinessJournal):
                journal.close()

    def _summary(self, session):
        original = CurrentTaskPortService.summary(self, session)
        return p.StandardObservedTaskSummary(**original.model_dump(mode="python"),
                                            origin_kind=session.spec.caller.origin.origin_kind)

    def _list(self, request, sessions):
        tasks = tuple(sorted((self._summary(item) for item in sessions
            if (not request.lifecycle_states or item.lifecycle in request.lifecycle_states)
            and (not request.terminal_dispositions or item.terminal_disposition in request.terminal_dispositions)),
            key=lambda item: (item.created_at_unix_ms, item.execution_ref)))
        scope = canonical_sha256([self._read_scope.owner.model_dump(mode="json"),
                                  self._read_scope.caller_ref, p.ControlTaskScope.WORKBENCH_MANAGEMENT.value])
        start = 0
        if request.cursor is not None:
            parts = request.cursor.split(":")
            indexes = [index for index, item in enumerate(tasks) if len(parts) == 3
                       and item.execution_ref == f"task:{parts[2]}"]
            if len(parts) != 3 or parts[1] != scope or not indexes:
                raise _failure("control_cursor_invalid", "Observation cursor belongs to another read scope.")
            start = indexes[0] + 1
        page = tasks[start:start + request.limit]
        cursor = f"cursor:{scope}:{page[-1].execution_ref[5:]}" if page and start + len(page) < len(tasks) else None
        return p.StandardControlTaskObservationListResponse(tasks=page, next_cursor=cursor)

    def _get(self, request, session, sessions):
        if session is None:
            return p.StandardControlTaskObservationGetResponse(execution_ref=request.execution_ref,
                disposition=TaskLookupDisposition.NOT_FOUND, task=None, observation=None, observation_error=None,
                error=p.StandardPortError(code="task_not_found", message="Task is not visible.", retryable=False))
        children = tuple(item for item in sessions if item.spec.parent_execution_id == session.spec.execution_id)
        observation = p.StandardControlTaskStateProjection(execution_ref=request.execution_ref,
            lifecycle_state=session.lifecycle, phase=None, terminal_disposition=session.terminal_disposition,
            generation=None, cancel_requested=None, emergency_fused=False, consultation_open=False,
            child_assignments=len(children), child_results=len(children),
            updated_at_unix_ms=int(session.updated_at.timestamp() * 1000), budget=None, timing_capture=None)
        report = CurrentTaskPortService.report(session)
        delivery = None
        delivery_error = None
        if report is None:
            delivery_error = p.StandardPortError(code="terminal_report_unavailable",
                message="The original terminal report is unavailable.", retryable=False)
        else:
            ack = session.acknowledgements.get(report.report_ref)
            delivery = p.StandardObservedTaskDelivery(state="pending" if ack is None else ack[0].value,
                acknowledged_at_unix_ms=None if ack is None else ack[1],
                result_summary=session.summary[:4096], result_summary_truncated=len(session.summary) > 4096)
        return p.StandardControlTaskObservationGetResponse(execution_ref=request.execution_ref,
            disposition=TaskLookupDisposition.FINAL, task=self._summary(session), observation=observation,
            observation_error=None, delivery=delivery, delivery_error=delivery_error, error=None)
