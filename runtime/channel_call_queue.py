"""Bounded FIFO admission for physical calls sharing a canonical channel ID.

This is an unconnected migration primitive, not a provider or agent scheduler.
Both callers must share the same queue instance and resolve the same channel ID.
IDs retain the Workbench contract's printable-ASCII, 1..128 character shape; no
normalization, source priority, request, context, or credential storage occurs.

Each channel admits one active lease. FIFO follows the atomic enqueue order,
not thread scheduling at acquire. Capacities count waiting tickets only, except
max_channels, which bounds channels with waiting or active calls. Empty channels
are removed. Deadlines are absolute time.monotonic() values for WAITING only.
Expiry is processed at operations and Condition wakeups, without a worker thread.

cancel() and close() never interrupt a provider or release an active call. Its
owner must release the lease only after physical completion or acknowledged
cancellation cleanup. A context manager is suitable only for synchronous calls
whose scope does not exit before that cleanup. Do not lease an entire agent task.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from types import TracebackType


class ChannelQueueClosed(RuntimeError):
    """Admission is closed; active leases remain owned by their callers."""


class ChannelQueueFull(RuntimeError):
    """A configured waiting/channel bound rejects admission without enqueueing."""


class ChannelCallCancelled(RuntimeError):
    """A waiting ticket was explicitly removed before it became active."""


class ChannelCallTimeout(TimeoutError):
    """The waiting deadline elapsed; no physical call was admitted."""


class ChannelQueueOwnershipError(ValueError):
    """The handle is foreign, forged, reused, or inappropriate for this action."""


class CallState(str, Enum):
    WAITING = "waiting"
    ACTIVE = "active"
    RELEASED = "released"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    CLOSED = "closed"


class ChannelCallTicket:
    """An opaque, single-acquire admission ticket minted by enqueue()."""

    __slots__ = ("_queue", "_channel_id", "_deadline", "_state", "_wait_claimed")

    def __init__(self, queue: ChannelCallQueue, channel_id: str, deadline: float | None):
        self._queue = queue
        self._channel_id = channel_id
        self._deadline = deadline
        self._state = CallState.WAITING
        self._wait_claimed = False

    @property
    def channel_id(self) -> str:
        return self._channel_id

    @property
    def state(self) -> CallState:
        with self._queue._condition:
            self._queue._expire_waiting(time.monotonic())
            return self._state


class ChannelCallLease:
    """A completion capability minted by acquire(), with no thread affinity."""

    __slots__ = ("_queue", "_ticket", "_released")

    def __init__(self, queue: ChannelCallQueue, ticket: ChannelCallTicket):
        self._queue = queue
        self._ticket = ticket
        self._released = False

    @property
    def channel_id(self) -> str:
        return self._ticket.channel_id

    def release(self) -> bool:
        """Acknowledge physical completion; repeated acknowledgements return False."""
        return self._queue.release(self)

    def __enter__(self) -> ChannelCallLease:
        with self._queue._condition:
            self._queue._require_active_lease(self)
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        self.release()
        return False


@dataclass(slots=True)
class _Channel:
    pending: deque[ChannelCallTicket] = field(default_factory=deque)
    active: ChannelCallLease | None = None


class ChannelCallQueue:
    def __init__(
        self,
        *,
        max_pending: int = 64,
        max_pending_per_channel: int = 16,
        max_channels: int = 16,
    ):
        for value in (max_pending, max_pending_per_channel, max_channels):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("queue bounds must be positive integers")
        self._max_pending = max_pending
        self._max_pending_per_channel = max_pending_per_channel
        self._max_channels = max_channels
        self._condition = threading.Condition()
        self._channels: dict[str, _Channel] = {}
        self._pending_count = 0
        self._closed = False

    @property
    def closed(self) -> bool:
        with self._condition:
            return self._closed

    def physical_demand(self) -> dict[str, int | bool]:
        """Read original leases; logical cancellation is not physical release."""
        with self._condition:
            return {"physical_call_count": sum(channel.active is not None for channel in self._channels.values()),
                    "waiting_call_count": self._pending_count, "admission_closed": self._closed}

    def enqueue(self, channel_id: str, *, deadline: float | None = None) -> ChannelCallTicket:
        """Enroll in FIFO order; no physical-call slot is held until acquire()."""
        if (not isinstance(channel_id, str) or not 1 <= len(channel_id) <= 128 or
                any(not "\x21" <= char <= "\x7e" for char in channel_id)):
            raise ValueError("canonical channel_id must match the Workbench identifier contract")
        if deadline is not None:
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
                raise ValueError("deadline must be a finite monotonic timestamp")
            try:
                deadline = float(deadline)
            except OverflowError as error:
                raise ValueError("deadline must be a finite monotonic timestamp") from error
            if not math.isfinite(deadline):
                raise ValueError("deadline must be a finite monotonic timestamp")
        with self._condition:
            if self._closed:
                raise ChannelQueueClosed("channel call queue is closed")
            now = time.monotonic()
            self._expire_waiting(now)
            if deadline is not None and deadline <= now:
                raise ChannelCallTimeout("waiting deadline elapsed before admission")
            channel = self._channels.get(channel_id)
            if self._pending_count >= self._max_pending:
                raise ChannelQueueFull("total waiting capacity exhausted")
            if channel is not None and len(channel.pending) >= self._max_pending_per_channel:
                raise ChannelQueueFull("channel waiting capacity exhausted")
            if channel is None and len(self._channels) >= self._max_channels:
                raise ChannelQueueFull("concurrent channel capacity exhausted")
            ticket = ChannelCallTicket(self, channel_id, deadline)
            if channel is None:
                channel = _Channel()
                self._channels[channel_id] = channel
            channel.pending.append(ticket)
            self._pending_count += 1
            self._condition.notify_all()
            return ticket

    def acquire(
        self, ticket: ChannelCallTicket, *, cancellation_check: Callable[[], bool] | None = None,
    ) -> ChannelCallLease:
        """Wait once for this ticket; lock bookkeeping never encloses the call."""
        with self._condition:
            self._require_ticket(ticket)
            if ticket._wait_claimed:
                raise ChannelQueueOwnershipError("ticket has already been acquired or awaited")
            ticket._wait_claimed = True
            try:
                while True:
                    self._expire_waiting(time.monotonic())
                    if ticket._state is CallState.WAITING and cancellation_check is not None and cancellation_check():
                        self._remove_waiting(ticket, CallState.CANCELLED)
                    self._raise_terminal(ticket)
                    channel = self._channels[ticket.channel_id]
                    if channel.active is None and channel.pending[0] is ticket:
                        lease = ChannelCallLease(self, ticket)
                        channel.pending.popleft()
                        self._pending_count -= 1
                        channel.active = lease
                        ticket._state = CallState.ACTIVE
                        return lease
                    # Include preceding tickets so an abandoned expiring head
                    # cannot indefinitely block a waiter without its own deadline.
                    deadlines = [item._deadline for item in channel.pending if item._deadline is not None]
                    remaining = min(threading.TIMEOUT_MAX, max(0.0, min(deadlines) - time.monotonic())) if deadlines else None
                    if cancellation_check is not None:
                        remaining = 0.1 if remaining is None else min(0.1, remaining)
                    self._condition.wait(remaining)
            except BaseException:
                if ticket._state is CallState.WAITING:
                    self._remove_waiting(ticket, CallState.CANCELLED)
                raise

    def cancel(self, ticket: ChannelCallTicket) -> bool:
        """Remove a WAITING ticket immediately; ACTIVE and terminal tickets return False."""
        with self._condition:
            self._require_ticket(ticket)
            self._expire_waiting(time.monotonic())
            if ticket._state is not CallState.WAITING:
                return False
            self._remove_waiting(ticket, CallState.CANCELLED)
            return True

    def release(self, lease: ChannelCallLease) -> bool:
        """Only the exact live lease can release; close/cancel/deadlines cannot."""
        with self._condition:
            if not isinstance(lease, ChannelCallLease) or lease._queue is not self:
                raise ChannelQueueOwnershipError("lease does not belong to this queue")
            if lease._released:
                return False
            channel = self._require_active_lease(lease)
            channel.active = None
            lease._released = True
            lease._ticket._state = CallState.RELEASED
            self._prune(lease.channel_id)
            self._condition.notify_all()
            return True

    def close(self) -> None:
        """Reject new admission and fail waiters, retaining all active ownership."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            for channel_id, channel in list(self._channels.items()):
                for ticket in channel.pending:
                    ticket._state = CallState.CLOSED
                channel.pending.clear()
                self._prune(channel_id)
            self._pending_count = 0
            self._condition.notify_all()

    def _require_ticket(self, ticket: ChannelCallTicket) -> None:
        if not isinstance(ticket, ChannelCallTicket) or ticket._queue is not self:
            raise ChannelQueueOwnershipError("ticket does not belong to this queue")
        if ticket._state is CallState.WAITING:
            channel = self._channels.get(ticket.channel_id)
            if channel is None or ticket not in channel.pending:
                raise ChannelQueueOwnershipError("ticket was not enrolled by this queue")

    def _require_active_lease(self, lease: ChannelCallLease) -> _Channel:
        channel = self._channels.get(lease.channel_id)
        if lease._queue is not self or lease._released or channel is None or channel.active is not lease:
            raise ChannelQueueOwnershipError("lease is not the active call owner")
        return channel

    @staticmethod
    def _raise_terminal(ticket: ChannelCallTicket) -> None:
        if ticket._state is CallState.CANCELLED:
            raise ChannelCallCancelled("waiting call was cancelled")
        if ticket._state is CallState.EXPIRED:
            raise ChannelCallTimeout("waiting deadline elapsed")
        if ticket._state is CallState.CLOSED:
            raise ChannelQueueClosed("channel call queue is closed")
        if ticket._state is not CallState.WAITING:
            raise ChannelQueueOwnershipError("ticket no longer awaits admission")

    def _expire_waiting(self, now: float) -> None:
        for channel in list(self._channels.values()):
            for ticket in list(channel.pending):
                if ticket._deadline is not None and ticket._deadline <= now:
                    self._remove_waiting(ticket, CallState.EXPIRED)

    def _remove_waiting(self, ticket: ChannelCallTicket, state: CallState) -> None:
        channel = self._channels[ticket.channel_id]
        channel.pending.remove(ticket)
        self._pending_count -= 1
        ticket._state = state
        self._prune(ticket.channel_id)
        self._condition.notify_all()

    def _prune(self, channel_id: str) -> None:
        channel = self._channels[channel_id]
        if channel.active is None and not channel.pending:
            del self._channels[channel_id]
