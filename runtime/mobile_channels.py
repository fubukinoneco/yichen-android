"""One physical-call FIFO shared by mobile Beichen and the workbench.

The wrapper is installed at the existing transport, not around a whole Run.
Private request-budget and generation hooks are pinned to the immutable source
snapshot; they do not alter provider payloads, authentication or tool contracts.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from pathlib import Path
import threading

from channel_call_queue import (
    ChannelCallCancelled, ChannelCallQueue, ChannelCallTimeout,
    ChannelQueueClosed, ChannelQueueFull,
)
from core.llm_core.config_store import ConfigStore, ConfigStoreError
from core.llm_core.contracts import ChannelsConfig, ErrorInfo, Operation
from core.llm_core.remote_call.base import ProviderAdapter, ProviderError
from core.llm_core.remote_call.http_transport import HttpTransport, _REQUEST_BUDGET
from core.llm_core.runtime import LLMCoreRuntime
from mobile_beichen_usage import UsageReceipt
from mobile_formal_wire_diagnostics import (
    formal_worker_request, forget_formal_request, new_wire_call, observe_core_lifecycle,
    observe_core_result, observed_stream, wire_event, wire_finish, wire_receive,
)


@dataclass
class _SequenceTaskObservation:
    core: object
    request_id: str
    key: tuple[int, str] | None = None
    returned: bool = False


_SEQUENCE_TASK_OBSERVATION = ContextVar("mobile_sequence_task_observation", default=None)
_CORE_REQUEST_CANCELLATION = ContextVar("mobile_core_request_cancellation", default=None)
_CHAT_TIMEOUT_OBSERVATION = ContextVar("mobile_chat_timeout_observation", default=None)
_BEICHEN_USAGE = ContextVar("mobile_beichen_usage", default=None)


def _observe_chat_stage(stage):
    observation = _CHAT_TIMEOUT_OBSERVATION.get()
    if observation is not None:
        observation.stage(stage)


class QueuedHttpTransport:
    def __init__(self, transport: HttpTransport, queue: ChannelCallQueue, channel_id: str,
                 credential_check=None):
        self.transport = transport
        self.queue = queue
        self.channel_id = channel_id
        self.credential_check = credential_check

    def _check_credential(self):
        if self.credential_check is None:
            return
        try:
            self.credential_check()
        except Exception as exc:
            raise ProviderError(ErrorInfo(code="AUTH-001", module="AUTH",
                message="Shared mobile channel authority is unavailable")) from exc

    @staticmethod
    def _queued_cancelled_error():
        return ProviderError(ErrorInfo(code="TASK-CANCELLED", module="TASK",
                                       message="Queued provider call cancelled"))

    @contextmanager
    def _slot(self, diagnostic_call=None):
        budget = _REQUEST_BUDGET.get()
        core_cancellation = _CORE_REQUEST_CANCELLATION.get()
        budget_cancelled = None if budget is None else budget.cancellation_check

        def cancelled():
            return ((budget_cancelled is not None and budget_cancelled())
                    or (core_cancellation is not None and core_cancellation.is_set()))

        def check_admission():
            self._check_credential()
            if budget is not None:
                self.transport._check_budget(budget)
            if core_cancellation is not None and core_cancellation.is_set():
                raise self._queued_cancelled_error()

        try:
            check_admission()
            ticket = self.queue.enqueue(
                self.channel_id, deadline=None if budget is None else budget.deadline,
            )
            _observe_chat_stage("fifo_waiting")
            wire_event(diagnostic_call, "wire.queue.wait")
            lease = self.queue.acquire(
                ticket, cancellation_check=cancelled
                if core_cancellation is not None or budget_cancelled is not None else None,
            )
        except ChannelCallCancelled as exc:
            raise self._queued_cancelled_error() from exc
        except ChannelCallTimeout as exc:
            raise self.transport._total_budget_error() from exc
        except (ChannelQueueClosed, ChannelQueueFull) as exc:
            raise ProviderError(ErrorInfo(code="QUEUE-001", module="QUEUE",
                                          message="Mobile channel admission unavailable", retryable=True)) from exc
        receipt = None
        try:
            _observe_chat_stage("fifo_acquired")
            wire_event(diagnostic_call, "wire.queue.acquired")
            check_admission()
            ledger = _BEICHEN_USAGE.get()
            if ledger is not None:
                receipt = UsageReceipt(ledger)
            yield receipt
        finally:
            lease.release()
            if receipt is not None:
                receipt.finish()

    def request_json(self, *args, **kwargs):
        observation = _CHAT_TIMEOUT_OBSERVATION.get()
        preview = getattr(observation, "preview", None)
        body = kwargs.get("json_body")
        stream = (preview is not None and len(args) == 2 and set(kwargs) <= {"json_body", "timeout_seconds"}
                  and preview.accepts(self.channel_id, args[0], args[1], body))
        call = new_wire_call("sse" if stream else "json", body)
        try:
            with self._slot(call) as receipt:
                wire_event(call, "wire.transport.enter")
                _observe_chat_stage("transport_entered")
                try:
                    if stream:
                        from mobile_native_stream import request_stream
                        result = request_stream(self.transport, observation, body, kwargs.get("timeout_seconds"),
                                                _CORE_REQUEST_CANCELLATION.get())
                    else:
                        result = self.transport.request_json(*args, **kwargs)
                finally:
                    _observe_chat_stage("transport_returned")
                if receipt is not None:
                    receipt.receive(result)
                wire_receive(call, result)
            wire_finish(call)
            return result
        except BaseException as error:
            wire_finish(call, error)
            raise

    def stream_sse(self, *args, **kwargs):
        call = new_wire_call("sse", kwargs.get("json_body"))
        try:
            with self._slot(call) as receipt:
                wire_event(call, "wire.transport.enter")
                stream = iter(self.transport.stream_sse(*args, **kwargs))
                try:
                    yield from observed_stream(stream, call, receipt)
                finally:
                    close = getattr(stream, "close", None)
                    if close is not None:
                        close()
            wire_finish(call)
        except BaseException as error:
            wire_finish(call, error)
            raise

    def stream_json_lines(self, *args, **kwargs):
        call = new_wire_call("json_lines", kwargs.get("json_body"))
        try:
            with self._slot(call) as receipt:
                wire_event(call, "wire.transport.enter")
                stream = iter(self.transport.stream_json_lines(*args, **kwargs))
                try:
                    yield from observed_stream(stream, call, receipt)
                finally:
                    close = getattr(stream, "close", None)
                    if close is not None:
                        close()
            wire_finish(call)
        except BaseException as error:
            wire_finish(call, error)
            raise

    def reconnect(self):
        self.transport.reconnect()

    def close(self):
        # An active synchronous call retains the FIFO lease until it returns.
        self.transport.close()


_WEBSOCKET_SPEECH_OPERATIONS = {
    "qwen": {Operation.SPEECH_TO_TEXT},
    "volcengine": {Operation.SPEECH_TO_TEXT, Operation.TEXT_TO_SPEECH},
}


class _QueuedWebSocketSpeechAdapter(ProviderAdapter):
    """Keep the original WebSocket speech protocol inside the shared FIFO."""

    def __init__(self, adapter):
        super().__init__(adapter.channel, adapter.runtime, adapter.artifacts)
        self.delegate = adapter
        self.provider_id = adapter.provider_id
        self.transport = adapter.transport

    def execute(self, request, progress=None, resume_state=None):
        if request.operation not in _WEBSOCKET_SPEECH_OPERATIONS[self.provider_id]:
            return self.delegate.execute(request, progress, resume_state)
        # These pinned provider operations call ws_connect directly and never
        # use request_json; wrapping HTTP operations here would double-acquire.
        with self.transport._slot():
            result = self.delegate.execute(request, progress, resume_state)
            self.transport._check_credential()
            budget = _REQUEST_BUDGET.get()
            if budget is not None:
                self.transport.transport._check_budget(budget)
            return result

    def stream(self, request):
        yield from self.delegate.stream(request)

    def reconnect(self):
        self.delegate.reconnect()

    def close(self):
        self.delegate.close()

    def health(self):
        return self.delegate.health()


def install_channel_queue(runtime, queue: ChannelCallQueue, *, credential_checks=None):
    for channel_id, adapter in tuple(runtime.manager._adapters.items()):
        from mobile_speech import MobileLocalSpeechAdapter
        if isinstance(adapter, MobileLocalSpeechAdapter):
            if adapter.shared_call_queue is not queue:
                raise ValueError("Local speech is attached to another mobile channel queue")
            continue
        transport = getattr(adapter, "transport", None)
        if isinstance(transport, QueuedHttpTransport):
            if transport.queue is not queue:
                raise ValueError("Provider is already attached to another mobile channel queue")
            if credential_checks is not None:
                transport.credential_check = credential_checks.get(channel_id)
        else:
            if not isinstance(transport, HttpTransport):
                raise ValueError("Mobile shared channels currently require the original HTTP transport")
            adapter.transport = QueuedHttpTransport(transport, queue, channel_id,
                None if credential_checks is None else credential_checks.get(channel_id))
        if adapter.provider_id in _WEBSOCKET_SPEECH_OPERATIONS and not isinstance(adapter, _QueuedWebSocketSpeechAdapter):
            runtime.manager._adapters[channel_id] = _QueuedWebSocketSpeechAdapter(adapter)


class _MobileChannelsConfigView:
    """Expose the published runtime routes without persisting their credentials."""

    def __init__(self, store: ConfigStore, channels):
        self._store = store
        self._channels = channels

    def __getattr__(self, name):
        return getattr(self._store, name)

    def load_channels(self) -> ChannelsConfig:
        return self._channels().model_copy(deep=True)

    def load_all(self):
        # Reuse the original read/error contract, with only channels redirected.
        return ConfigStore.load_all(self)

    def _reject_channel_write(self, *args, **kwargs):
        raise ConfigStoreError("mobile.channels.shared_catalog_required")

    add_channel = _reject_channel_write
    update_channel = _reject_channel_write
    delete_channel = _reject_channel_write
    enable_channels = _reject_channel_write
    replace_channels = _reject_channel_write
    create_channel_from_template = _reject_channel_write
    save_channels = _reject_channel_write

    def _write_model(self, path, model):
        if isinstance(model, ChannelsConfig) or Path(path).resolve() == self.channels_path.resolve():
            self._reject_channel_write()
        return self._store._write_model(path, model)

    def _write_raw_json(self, path, value):
        if Path(path).resolve() == self.channels_path.resolve():
            self._reject_channel_write()
        return self._store._write_raw_json(path, value)


class MobileCoreRuntime(LLMCoreRuntime):
    def __init__(self, config_dir, *, shared_call_queue: ChannelCallQueue,
                 channels_config_override=None, credential_checks=None, speech_port=None,
                 physical_work_settled=None):
        self.shared_call_queue = shared_call_queue
        self._mobile_channels_override = channels_config_override
        self._mobile_credential_checks = credential_checks
        self._mobile_speech_port = speech_port
        self._physical_tasks_lock = threading.RLock()
        self._physical_tasks = set()
        self._sequence_task_observers = {}
        self._physical_work_settled = physical_work_settled
        self._physical_activity_observer = None
        self._physical_activity_error = None
        self._chat_timeouts = None
        self.beichen_usage = None
        self._native_preview_ready = None
        self._mobile_publication_cleanup_unknown = False
        super().__init__(config_dir)

    def bind_chat_timeout_diagnostics(self, runner, sink):
        from mobile_beichen_timeout_diagnostics import ChatTimeoutDiagnostics
        if self._chat_timeouts is not None and self._native_bound_runner is runner:
            self._chat_timeouts._sink = sink if callable(sink) else None
            return
        self._native_bound_runner = runner
        self._chat_timeouts = ChatTimeoutDiagnostics(sink if callable(sink) else None)
        self._chat_timeouts.bind_runner(runner)

    def bind_native_preview_ready(self, notify):
        self._native_preview_ready = notify

    def native_preview(self, run_id, session_id):
        if self._chat_timeouts is not None:
            return self._chat_timeouts.visible_preview(run_id, session_id)

    def submit(self, request):
        # Publication and the original capacity/ownership admission are atomic.
        with self._lifecycle_lock:
            try:
                return super().submit(request)
            except BaseException:
                forget_formal_request(request)
                raise

    def _observe(self, stage, *, record=None, **details):
        if stage == "task.cancelled" and record is not None and details.get("was_running") is False:
            # Core removed an exact queued record without dispatching it.
            # Cancellation can arrive from outside the Sequence waiter thread.
            with self._physical_tasks_lock:
                observation = self._sequence_task_observers.get((record.generation, record.task_id))
                if observation is not None and observation.request_id == record.request.request_id:
                    observation.returned = True
        elif stage in {"request.prepared", "request.rejected"}:
            observation = _SEQUENCE_TASK_OBSERVATION.get()
            if (observation is not None and observation.core is self and record is not None
                    and record.request.request_id == observation.request_id):
                key = (record.generation, record.task_id)
                with self._physical_tasks_lock:
                    if stage == "request.prepared":
                        # Core assigned the actual key before any worker can start.
                        if observation.key is not None:
                            raise RuntimeError("mobile.sequence.llm.physical_observation_reused")
                        observation.key = key
                        self._sequence_task_observers[key] = observation
                    elif observation.key == key:
                        # Core route validation rejected this before enqueueing.
                        observation.returned = True
        super()._observe(stage, record=record, **details)
        observe_core_lifecycle(stage, record=record, **details)

    @contextmanager
    def observe_sequence_task(self, request_id):
        """Keep completion evidence only while the original Sequence waiter needs it."""
        observation = _SequenceTaskObservation(self, request_id)
        token = _SEQUENCE_TASK_OBSERVATION.set(observation)

        def probe(task_id):
            key = observation.key
            if key is None or key[1] != task_id:
                return None
            return self.sequence_task_physically_active(task_id, key[0])

        try:
            yield probe
        finally:
            _SEQUENCE_TASK_OBSERVATION.reset(token)
            with self._physical_tasks_lock:
                if observation.key is not None:
                    self._sequence_task_observers.pop(observation.key, None)

    def _emit(self, record, event_type, **fields):
        result = super()._emit(record, event_type, **fields)
        observe_core_result(record.request, event_type, **fields)
        return result

    def _run_task(self, record):
        key = (record.generation, record.task_id)
        diagnostics = self._chat_timeouts
        chat_wait = None if diagnostics is None else diagnostics.worker_for(record.request)
        if chat_wait is not None:
            from mobile_native_preview import NativePreview
            adapter = self.manager._adapters.get(record.request.route.channel_id)
            preview = NativePreview.for_request(record.request, adapter, chat_wait.session_id)
            if preview is not None and (notify := self._native_preview_ready) is not None:
                preview.on_first_public = partial(notify, chat_wait.run_id, chat_wait.session_id, chat_wait.invocation_id)
            chat_wait.preview = preview
            chat_wait.stage("before_fifo")
        with self._worker_lock, self._task_cancellations_lock:
            ownership = self._task_ownership.get(record.task_id)
            cancellation = (self._task_cancellations.get(record.task_id)
                            if ownership is not None and ownership.generation == key[0] else None)
        with self._physical_tasks_lock:
            self._physical_tasks.add(key)
        try:
            self._publish_physical_activity()
            # Core's provider budget omits cancellation when no deadline is configured.
            token = _CORE_REQUEST_CANCELLATION.set(cancellation)
            chat_token = _CHAT_TIMEOUT_OBSERVATION.set(chat_wait)
            # The workbench and connection probes can use the same queue. A
            # receipt belongs to the executing Beichen worker, never the FIFO.
            usage_token = _BEICHEN_USAGE.set(self.beichen_usage if self.beichen_usage is not None and
                record.request.operation in (Operation.CHAT, Operation.IMAGE_UNDERSTANDING,
                    Operation.EMBEDDING, Operation.RERANK) else None)
            try:
                with formal_worker_request(record.request, record=record):
                    return super()._run_task(record)
            finally:
                _BEICHEN_USAGE.reset(usage_token)
                _CHAT_TIMEOUT_OBSERVATION.reset(chat_token)
                _CORE_REQUEST_CANCELLATION.reset(token)
        finally:
            with self._physical_tasks_lock:
                self._physical_tasks.discard(key)
                observation = self._sequence_task_observers.get(key)
                if observation is not None:
                    observation.returned = True
            try:
                self._publish_physical_activity()
                if self._physical_work_settled is not None:
                    self._physical_work_settled()
            finally:
                if chat_wait is not None:
                    chat_wait.worker_returned()

    def physical_execution_active_count(self):
        """Only original dispatched workers; logical cancellation is not return."""
        with self._physical_tasks_lock:
            return len(self._physical_tasks)

    def bind_physical_activity_observer(self, observer):
        if observer is not None and not callable(observer):
            raise TypeError("physical activity observer must be callable")
        with self._physical_tasks_lock:
            self._physical_activity_observer = observer
        self._publish_physical_activity()

    def _publish_physical_activity(self):
        with self._physical_tasks_lock:
            observer = self._physical_activity_observer
        if observer is not None:
            try:
                # Never hold physical ownership across native/business publication.
                observer()
                self._physical_activity_error = None
            except Exception as error:
                # Projection failure must not replace provider work or its cleanup.
                self._physical_activity_error = type(error).__name__

    def sequence_task_physically_active(self, task_id, generation):
        """A logical cancel/generation switch is not physical completion."""
        with self._physical_tasks_lock:
            key = (generation, task_id)
            if key in self._physical_tasks:
                return True
            observation = self._sequence_task_observers.get(key)
            if observation is not None and observation.returned:
                return False
            with self._worker_lock, self._task_cancellations_lock:
                if generation != self._generation:
                    return None
                return task_id in self._task_ownership or task_id in self._task_cancellations

    def publish_mobile_channels(self, channels, credential_checks):
        """Use the original generation reload only after all physical work ends."""
        with self._lifecycle_lock, self._physical_tasks_lock:
            with self._worker_lock:
                if (self._physical_tasks or self._task_ownership or self._active_workers
                        or not self._input_queue.empty() or self.queue_manager.snapshot()):
                    return False
            previous = (self._mobile_channels_override, self._mobile_credential_checks, self.channels_config)
            lifecycle = (self._generation, self.manager, self._running, self._coordinator, self._executor)
            self._mobile_channels_override = channels
            self._mobile_credential_checks = credential_checks
            self.channels_config = channels.model_copy(deep=True)
            try:
                self.reload_repair()
            except BaseException:
                current = (self._generation, self.manager, self._running, self._coordinator, self._executor)
                self._mobile_publication_cleanup_unknown = current != lifecycle
                if not self._mobile_publication_cleanup_unknown:
                    self._mobile_channels_override, self._mobile_credential_checks, self.channels_config = previous
                raise
            return True

    def _build_generation(self):
        if self._mobile_channels_override is not None:
            self.channels_config = self._mobile_channels_override.model_copy(deep=True)
            if not isinstance(self.config_store, _MobileChannelsConfigView):
                self.config_store = _MobileChannelsConfigView(
                    self.config_store, lambda: self.channels_config,
                )
        super()._build_generation()
        from mobile_speech import install_mobile_speech_adapters
        install_mobile_speech_adapters(self, port=self._mobile_speech_port,
            shared_call_queue=self.shared_call_queue, credential_checks=self._mobile_credential_checks)
        from mobile_deepseek import install_mobile_deepseek_adapters
        install_mobile_deepseek_adapters(self)
        from mobile_minimax import install_mobile_compatible_reasoning
        install_mobile_compatible_reasoning(self)
        from mobile_openai_adapter import install_mobile_openai_adapters
        install_mobile_openai_adapters(self)
        from mobile_ollama import install_mobile_ollama_adapters
        install_mobile_ollama_adapters(self)
        from mobile_voice_messages import install_native_voice_runtime
        install_native_voice_runtime(self)
        install_channel_queue(self, self.shared_call_queue,
                              credential_checks=self._mobile_credential_checks)
