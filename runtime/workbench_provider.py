"""Single-physical-call FIFO adapter for the original Workbench provider port."""

from __future__ import annotations

import threading
import time

from channel_call_queue import (
    ChannelCallCancelled, ChannelCallQueue, ChannelCallTimeout,
    ChannelQueueClosed, ChannelQueueFull,
)
from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.providers import (
    ProviderExecutionError, _request_generation_timeout_seconds,
)


class QueuedWorkbenchProvider:
    """The caller owns the queue; cancel/close never release an active execute."""

    def __init__(self, physical_provider, *, queue: ChannelCallQueue, channel, runtime,
                 dispatch_authority_check=None):
        if not isinstance(queue, ChannelCallQueue):
            raise TypeError("Workbench requires the shared ChannelCallQueue")
        if any(not callable(getattr(physical_provider, name, None)) for name in ("execute", "abort", "close")):
            raise TypeError("Physical Workbench provider contract is incomplete")
        if dispatch_authority_check is not None and not callable(dispatch_authority_check):
            raise TypeError("Physical dispatch authority must be a trusted callable")
        self._physical = physical_provider
        self._queue = queue
        self._channel_id = channel.channel_id
        self._runtime = runtime
        self._dispatch_authority_check = dispatch_authority_check
        self._lock = threading.Lock()
        self._cancelled = threading.Event()
        self._cancellation = None
        self._ticket = None
        self._invoked = False

    def bind_execution_context(self, invocation_id, cancellation):
        self._cancellation = cancellation
        bind = getattr(self._physical, "bind_execution_context", None)
        if callable(bind):
            bind(invocation_id, cancellation)

    def bind_wire_observer(self, observer):
        bind = getattr(self._physical, "bind_wire_observer", None)
        if not callable(bind):
            raise TypeError("Physical Workbench provider must preserve wire evidence")
        bind(observer)

    def bind_asset_context(self, request):
        bind = getattr(self._physical, "bind_asset_context", None)
        if callable(bind):
            bind(request)

    def _is_cancelled(self):
        return self._cancelled.is_set() or (
            self._cancellation is not None and self._cancellation.is_set()
        )

    def execute(self, request, model):
        if request.channel_id != self._channel_id:
            raise ProviderExecutionError("llm.channel_queue_scope_mismatch", "Provider channel differs from its canonical queue scope.")
        with self._lock:
            if self._invoked:
                raise ProviderExecutionError("llm.provider_execution_conflict", "One physical provider admits one Workbench attempt.")
            self._invoked = True
        if self._is_cancelled():
            raise ProviderExecutionError("llm.channel_queue_cancelled", "Call was cancelled before physical admission.")
        timeout = _request_generation_timeout_seconds(request, self._runtime.generation_read_timeout_seconds)
        lease = None
        try:
            ticket = self._queue.enqueue(self._channel_id, deadline=time.monotonic() + timeout)
            with self._lock:
                self._ticket = ticket
            lease = self._queue.acquire(ticket, cancellation_check=self._is_cancelled)
            if self._is_cancelled():
                raise ChannelCallCancelled("cancelled immediately after queue admission")
            if (self._dispatch_authority_check is not None
                    and self._dispatch_authority_check(request) is not True):
                raise ProviderExecutionError("llm.provider_credentials_changed",
                    "Current shared credential authority rejected physical dispatch.", retryable=False)
            return self._physical.execute(request, model)
        except (ChannelCallCancelled, ChannelCallTimeout, ChannelQueueClosed, ChannelQueueFull) as error:
            code = {
                ChannelCallCancelled: "llm.channel_queue_cancelled",
                ChannelCallTimeout: "llm.channel_queue_timeout",
                ChannelQueueClosed: "llm.channel_queue_closed",
                ChannelQueueFull: "llm.channel_queue_full",
            }[type(error)]
            raise ProviderExecutionError(code, "Physical model call was not admitted.", retryable=False) from error
        finally:
            # Synchronous execute's actual exit is the physical completion fence.
            # An abort receipt, task terminal state or closed queue cannot do this.
            if lease is not None:
                lease.release()
            with self._lock:
                self._ticket = None

    def abort(self):
        self._cancelled.set()
        with self._lock:
            ticket = self._ticket
        if ticket is not None:
            self._queue.cancel(ticket)
        return self._physical.abort()

    def close(self):
        self._cancelled.set()
        with self._lock:
            ticket = self._ticket
        if ticket is not None:
            self._queue.cancel(ticket)
        self._physical.close()

