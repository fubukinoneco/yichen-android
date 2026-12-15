"""Bind an ordinary Android primary chat wait to its exact Core worker."""
from __future__ import annotations

import json
import re
import threading
import time
from functools import wraps

from core.beichen_hub.connectors.native import (
    NATIVE_CONNECTOR_ID, NATIVE_RUNTIME_ADAPTER, NATIVE_RUNTIME_INSTANCE_ID,
)
from core.beichen_hub.contracts import ActorKind, EventType
from core.beichen_hub.errors import HUB_LLM_INVOCATION_TIMEOUT, HubRuntimeError
from core.llm_core.contracts import Operation


class _ChatWait:
    def __init__(self, run_id, invocation_id, request_id, sink):
        self.run_id = run_id
        self.invocation_id = invocation_id
        self.request_id = request_id
        self._sink = sink
        self._lock = threading.Lock()
        self._started = self._stage_started = time.monotonic()
        self._stage = "before_worker"
        self._transport_calls = 0
        self._timed_out = self._worker_returned = False
        self.session_id = None
        self.preview = None

    def finish_preview(self, outcome):
        summary = self.preview.close(outcome)
        self._emit({**summary, "run_id": self.run_id, "invocation_id": self.invocation_id,
                    "request_id": self.request_id})

    def stage(self, stage):
        with self._lock:
            self._stage = stage
            self._stage_started = time.monotonic()
            if stage == "transport_entered":
                self._transport_calls += 1

    def timed_out(self):
        with self._lock:
            self._timed_out = True
            value = self._snapshot("invocation_timeout")
        self._emit(value)

    def worker_returned(self):
        with self._lock:
            self._worker_returned = True
            value = self._snapshot("worker_returned_after_timeout") if self._timed_out else None
        if value is not None:
            self._emit(value)

    def _snapshot(self, observation):
        now = time.monotonic()
        return {
            "category": "beichen_chat_timeout", "schema_version": 1, "observation": observation,
            "error_code": HUB_LLM_INVOCATION_TIMEOUT,
            "run_id": self.run_id, "invocation_id": self.invocation_id, "request_id": self.request_id,
            "stage": self._stage, "transport_calls": self._transport_calls,
            "worker_returned": self._worker_returned,
            "elapsed_ms": int((now - self._started) * 1000),
            "stage_age_ms": int((now - self._stage_started) * 1000),
        }

    def _emit(self, value):
        if self._sink is None:
            return
        try:
            self._sink(json.dumps(value, separators=(",", ":")))
        except Exception:
            # Diagnostic delivery cannot replace the original result or exception.
            pass


class ChatTimeoutDiagnostics:
    def __init__(self, sink):
        self._sink = sink
        self._lock = threading.Lock()
        self._pending = {}

    def bind_runner(self, runner):
        original = runner._invoke_primary

        @wraps(original)
        def invoke_primary(*, context, request, invocation_id):
            root = context.root_event
            run_id = context.run_state.run_id
            request_id = request.request_id
            observation = None
            if (root.source.adapter == NATIVE_RUNTIME_ADAPTER and root.source.module_id == NATIVE_CONNECTOR_ID
                    and root.source.instance_id == NATIVE_RUNTIME_INSTANCE_ID
                    and root.event_type is EventType.MESSAGE and root.actor.kind is ActorKind.USER
                    and root.direct_user_interaction and request.operation is Operation.CHAT and not request.stream
                    and re.fullmatch(r"run_[0-9a-f]{32}", run_id)
                    and re.fullmatch(r"inv_[0-9a-f]{32}", invocation_id)
                    and re.fullmatch(r"[0-9a-f]{32}", request_id)):
                with self._lock:
                    if request_id not in self._pending:
                        observation = _ChatWait(run_id, invocation_id, request_id, self._sink)
                        observation.session_id = getattr(getattr(root, "session", None), "session_id", None)
                        self._pending[request_id] = observation
            try:
                return original(context=context, request=request, invocation_id=invocation_id)
            except HubRuntimeError as error:
                if observation is not None and error.code == HUB_LLM_INVOCATION_TIMEOUT:
                    observation.timed_out()
                raise
            finally:
                if observation is not None:
                    with self._lock:
                        self._pending.pop(request_id, None)

        runner._invoke_primary = invoke_primary

    def visible_preview(self, run_id, session_id):
        with self._lock:
            current = [wait for wait in self._pending.values()
                       if wait.run_id == run_id and wait.session_id == session_id and wait.preview is not None]
            if len(current) != 1:
                return None
            return current[0].preview.snapshot(session_id, current[0].invocation_id)

    def worker_for(self, request):
        # Core workers do not inherit the Hub thread's context; use the existing
        # gateway envelope to join only the exact live request and invocation.
        with self._lock:
            observation = self._pending.get(request.request_id)
        if observation is None or request.trace_id != observation.run_id:
            return None
        envelope = request.reply_to.get("beichen_hub") if isinstance(request.reply_to, dict) else None
        if (isinstance(envelope, dict) and envelope.get("protocol") == "beichen.llm.reply.v1"
                and envelope.get("run_id") == observation.run_id
                and envelope.get("invocation_id") == observation.invocation_id):
            return observation
        return None
