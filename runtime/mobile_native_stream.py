"""Observe one approved primary model stream beneath the existing JSON adapter.

Keep the channel's real HTTP owner, deadlines, cancellation, credentials and
FIFO. Only a fully assembled answer may return to the normal provider parser.
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx

from core.llm_core.contracts import ErrorInfo
from core.llm_core.remote_call.base import ProviderError
from core.llm_core.remote_call._async_client_owner import ClientInitializationError
from core.llm_core.remote_call.http_transport import _REQUEST_BUDGET
from mobile_stream_wire import ChatStream, ResponsesStream, InvalidStream, StreamCapacityExceeded, _MAX_BYTES


_TERMINAL_DRAIN_SECONDS = 0.05


def _unknown(stage):
    return ProviderError(ErrorInfo(code="REMOTE-006", module="REMOTE",
        message="The native chat stream did not establish a terminal result.",
        details={"diagnostic_response_stage": stage, "result_unknown": True}))


async def _read_exchange(client, transport, preview, payload, timeout, check, *, deadline=None):
    assembly = (ChatStream if preview.path == "/chat/completions" else ResponsesStream)(
        emit_public_text=preview.feed)
    check()
    sent_ns = time.monotonic_ns()
    async with client.stream("POST", transport._url(preview.path), json=payload,
                             headers=transport._request_headers(), timeout=httpx.Timeout(timeout)) as response:
        if not response.is_success:
            # Never log remote error bodies or load an unbounded chunked body.
            transport._raise_for_status(httpx.Response(response.status_code, headers=response.headers,
                                                        content=b"", request=response.request))
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        # Some compatible servers ignore stream=true. Accept only their original
        # complete JSON, never replay the POST or simulate deltas from it.
        plain_json = kind == "application/json" or kind.endswith("+json")
        pending = bytearray()
        size = 0
        chunks = response.aiter_bytes()
        async for chunk in chunks:
            check()
            if size == 0 and chunk:
                preview.observe_first_response_bytes((time.monotonic_ns() - sent_ns) // 1_000_000)
            size += len(chunk)
            if size > _MAX_BYTES:
                raise StreamCapacityExceeded("stream response exceeds the configured bound")
            if plain_json:
                pending.extend(chunk)
                continue
            offset = 0
            while (end := chunk.find(b"\n", offset)) >= 0:
                pending.extend(chunk[offset:end])
                wire_size = len(pending) + 1
                line = pending.rstrip(b"\r").decode("utf-8", "strict")
                pending.clear()
                if assembly.feed(line, wire_size=wire_size):
                    result = assembly.finish()
                    connection = response.headers.get("connection", "").lower()
                    if (response.http_version == "HTTP/1.1" and "close" not in connection
                            and ("content-length" in response.headers or "transfer-encoding" in response.headers)
                            and (deadline is None or time.monotonic() + _TERMINAL_DRAIN_SECONDS < deadline)):
                        # Let a promptly available HTTP terminator return the connection
                        # to the pool, but never require EOF to deliver a complete SSE result.
                        try:
                            async with asyncio.timeout(_TERMINAL_DRAIN_SECONDS):
                                await anext(chunks, None)
                        except (TimeoutError, httpx.HTTPError):
                            pass
                    return result, "stream_terminal"
                offset = end + 1
            pending.extend(chunk[offset:])
        if plain_json:
            result = json.loads(pending)
            if not isinstance(result, dict) or not ("choices" in result or "output" in result):
                raise InvalidStream("unrecognized response")
            return result, "json_terminal"
        if pending:
            raise InvalidStream("unterminated stream")
        return assembly.finish(), "stream_terminal"


async def _exchange(client, transport, preview, payload, timeout_seconds, budget, cancel):
    timeout = transport.timeout_seconds if timeout_seconds is None else timeout_seconds

    def cancelled():
        return (cancel is not None and cancel.is_set()) or (
            budget is not None and budget.cancellation_check is not None and budget.cancellation_check())

    def check():
        if cancel is not None and cancel.is_set():
            raise ProviderError(ErrorInfo(code="TASK-CANCELLED", module="TASK", message="provider request cancelled"))
        if budget is not None:
            transport._check_budget(budget)

    check()
    deadline = budget.deadline if budget is not None else None
    remaining = max(0.001, deadline - time.monotonic()) if deadline is not None else None
    request = asyncio.create_task(_read_exchange(client, transport, preview, payload,
                                  min(timeout, remaining) if remaining is not None else timeout, check,
                                  deadline=deadline))
    jobs = {request}
    if cancel is not None or (budget is not None and budget.cancellation_check is not None):
        jobs.add(asyncio.create_task(transport._wait_for_cancellation(cancelled)))
    try:
        done, _ = await asyncio.wait(jobs, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
        check()
        if request not in done:
            raise _unknown("event_stream_deadline")
        return await request
    finally:
        for job in jobs:
            if not job.done():
                job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


def request_stream(transport, observation, body, timeout_seconds, cancel):
    preview = observation.preview
    if not preview.start():
        raise _unknown("event_stream_replay")
    payload = {**body, "stream": True}
    if preview.path == "/chat/completions":
        payload.setdefault("stream_options", {"include_usage": True})
    budget = _REQUEST_BUDGET.get()
    outcome = "interrupted"
    generation = None
    try:
        generation = transport._borrow_generation()
        owner = transport._async_owner(generation)
        result, outcome = owner.run(
            lambda client: _exchange(client, transport, preview, payload, timeout_seconds, budget, cancel),
            before_initialization=lambda: transport._check_budget(budget) if budget is not None else None)
        return result
    except ClientInitializationError as exc:
        transport._replace_failed_generation(generation)
        raise exc.error
    except ProviderError as exc:
        # A provider may have accepted the request. An automatic JSON fallback
        # would duplicate work, usage and possibly an already completed turn.
        if exc.error.retryable:
            raise ProviderError(exc.error.model_copy(update={"retryable": False}),
                                status_code=exc.status_code, retry_after=exc.retry_after) from None
        raise
    except (httpx.HTTPError, ValueError, RecursionError, UnicodeError) as exc:
        stage = ("event_stream_capacity" if isinstance(exc, StreamCapacityExceeded)
                 else "event_stream_io" if isinstance(exc, httpx.HTTPError) else "event_stream_shape")
        raise _unknown(stage) from None
    finally:
        if generation is not None:
            transport._release_generation(generation)
        observation.finish_preview(outcome)
