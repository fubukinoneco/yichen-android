"""Keep the original Beichen renderer/dedup rules, with a truthful SQLite port."""
from __future__ import annotations

import threading
from collections.abc import Callable
from functools import wraps
from typing import Any

from core.beichen_hub.contracts.context import ContextFragment, ContextQuery
from core.beichen_hub.xingshi_graph.context_provider import (
    HostFormalMemoryContextProvider, _recovery_cache_is_active,
)
from xingshi_contracts import MAX_OUTPUT_BYTES, TrustedContextScope, XingshiAccessDenied
from xingshi_sqlite import XingshiMemoryStore


class _DialogueQuery(ContextQuery):
    """Host-only marker for one automatic retrieval, never a wire or storage field."""


def install_dialogue_retrieval(manager, ordinary_input):
    # The bounded provider worker does not inherit the prompt thread's ContextVars.
    # Pass the decision with this query only, without sharing a Run flag or changing
    # the original query that the manager seals, stores and later restores.
    retriever = getattr(manager, "context_retriever", None)
    if retriever is None or not hasattr(retriever, "retrieve"):
        return
    original = retriever.retrieve

    @wraps(original)
    def retrieve(query):
        if ordinary_input.get() is not True or type(query) is not ContextQuery:
            return original(query)
        result = original(_DialogueQuery(**dict(query)))
        return result.model_copy(update={"query": query})

    retriever.retrieve = retrieve


class _ScopedContextBridge:
    def __init__(self, store: XingshiMemoryStore, scope: TrustedContextScope,
                 run_id: str, *, dialogue=False) -> None:
        self._store = store
        self._scope = scope
        self._run_id = run_id
        self._dialogue = dialogue
        self.live_tool_keys = {}

    def request(self, run_id: str, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        if (run_id != self._run_id or operation != "xingshi.business.query"
                or payload.get("dataset") != "formal_memory_context"
                or payload.get("query_text") is not None or payload.get("offset") != 0):
            raise XingshiAccessDenied()
        self._scope.path_dict()
        return self._store.query_formal_memory_context(
            self._scope.auth_scope, path=self._scope.path,
            limit=payload["limit"], offset=0, max_output_bytes=payload["max_output_bytes"],
            _live_tool_keys=self.live_tool_keys,
            _dialogue_run=self._run_id if self._dialogue else None,
        )


class SqliteFormalMemoryContextProvider:
    """Resolve origin ONLY from trusted Run/StandardInformation host state.

    The resolver is not a model route/channel lookup. The source actor, framework
    instance and conversation remain in their original path/source/identity
    zones. A missing/locked scope produces no usable memory, never a fallback
    cross-conversation query or pseudo-notebook context.

    Production callers hold the native authenticated_operation lock across this
    entire query, not only the resolver call, so logout cannot race projection.
    """

    provider_id = "xingshi.host_formal_memory"

    def __init__(self, store: XingshiMemoryStore,
                 scope_resolver: Callable[[ContextQuery], TrustedContextScope], *,
                 result_limit: int = 50, byte_limit: int = MAX_OUTPUT_BYTES,
                 recovery_active: Callable[[], bool] | None = None) -> None:
        # Validate against the original bounds without introducing new limits.
        HostFormalMemoryContextProvider(None, result_limit=result_limit, byte_limit=byte_limit)
        self._store = store
        self._resolve = scope_resolver
        self._result_limit = result_limit
        self._byte_limit = byte_limit
        self._recovery_active = recovery_active
        self._state_lock = threading.Lock()
        self._last_error: str | None = None

    def query(self, query: ContextQuery) -> list[ContextFragment]:
        if _recovery_cache_is_active(self._recovery_active):
            return []
        try:
            scope = self._resolve(query)
            if not isinstance(scope, TrustedContextScope):
                raise XingshiAccessDenied()
            scope.path_dict()
            # A separate per-call bridge avoids sharing one Run's trusted path
            # with another query on a parallel thread.
            bridge = _ScopedContextBridge(self._store, scope, str(query.run_id),
                dialogue=isinstance(query, _DialogueQuery))
            original = HostFormalMemoryContextProvider(
                bridge,
                result_limit=self._result_limit, byte_limit=self._byte_limit,
            )
            fragments = original.query(query)
            error = original.health()["last_error_code"]
            projected = []
            for fragment in fragments:
                metadata = fragment.metadata
                key = bridge.live_tool_keys.get((str(query.run_id), metadata["canonical_memory_id"],
                    metadata["memory_modified_at"]))
                if key and metadata.get("eligible_for_live_source_dedup") is True:
                    metadata = {**metadata, "android_live_tool_key": key}
                projected.append(fragment.model_copy(update={"provenance": "memory:sqlite_formal",
                    "metadata": metadata}))
        except Exception as exc:
            error = type(exc).__name__
            projected = []
        with self._state_lock:
            self._last_error = error
        return projected

    def health(self) -> dict[str, Any]:
        with self._state_lock:
            error = self._last_error
        return {"status": "degraded" if error else "ready", "last_error_code": error,
                "source": "sqlite_formal_memory", "coverage": "m01_initial_storage"}
