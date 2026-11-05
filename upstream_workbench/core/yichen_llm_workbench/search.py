from __future__ import annotations

import concurrent.futures
import email.utils
import hashlib
import html
import ipaddress
import json
import math
import re
import threading
import time
import weakref
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from .contracts import (
    WebSearchBackend,
    WebSearchProvider,
    WebSearchRequest,
    WebSearchResult,
    WebSearchResultItem,
    WebSearchSafeSearch,
    WebSearchSettingsConfig,
    WebSearchTimeRange,
)


def _build_v2_web_search_service_broker():
    lock = threading.RLock()
    active = threading.local()
    claims: weakref.WeakKeyDictionary[object, weakref.ReferenceType] = (
        weakref.WeakKeyDictionary()
    )
    executions: weakref.WeakKeyDictionary[object, dict[object, tuple[object, ...]]] = (
        weakref.WeakKeyDictionary()
    )

    def claim(service: object, authority: object) -> None:
        from .v2.tools.web import _web_runtime_authority_can_claim_service

        if not _web_runtime_authority_can_claim_service(
            authority,
            service=service,
            kind="search",
        ):
            raise RuntimeError("llm.web_search.v2_owner_invalid")
        with lock:
            if service in claims:
                raise RuntimeError("llm.web_search.v2_owner_conflict")
            claims[service] = weakref.ref(authority)
            executions[service] = {}

    def call_allowed(service: object) -> bool:
        with lock:
            owner_ref = claims.get(service)
            if owner_ref is None:
                return True
            owner = owner_ref()
            return owner is not None and getattr(active, "call", None) == (
                service,
                owner,
            )

    def invoke(
        service: object,
        authority: object,
        backend: object,
        dispatch_capability: object,
        request: object,
        **kwargs,
    ):
        from .v2.tools.web import _web_runtime_authority_can_invoke_service

        with lock:
            owner_ref = claims.get(service)
            owner = owner_ref() if owner_ref is not None else None
            if (
                owner is not authority
                or getattr(active, "call", None) is not None
                or not _web_runtime_authority_can_invoke_service(
                    authority,
                    service=service,
                    backend=backend,
                    dispatch_capability=dispatch_capability,
                    kind="search",
                )
            ):
                raise RuntimeError("llm.web_search.v2_dispatch_unauthorized")
            active.call = (service, authority)
        try:
            return service.search(request, **kwargs)
        finally:
            del active.call

    def release(service: object, authority: object) -> None:
        service_lock = getattr(service, "_lock", None)
        if service_lock is None:
            raise RuntimeError("llm.web_search.v2_owner_release_invalid")
        with service_lock:
            if getattr(service, "_active_futures", None):
                raise RuntimeError("llm.web_search.v2_owner_release_busy")
            with lock:
                owner_ref = claims.get(service)
                owner = owner_ref() if owner_ref is not None else None
                if (
                    owner is not authority
                    or getattr(active, "call", None) is not None
                ):
                    raise RuntimeError("llm.web_search.v2_owner_release_invalid")
                pending = executions.get(service)
                if pending:
                    raise RuntimeError("llm.web_search.v2_owner_release_busy")
                claims.pop(service, None)
                executions.pop(service, None)

    def owner_is_releasable(service: object, authority: object) -> bool:
        """Prove an exact idle service claim without mutating broker state."""

        service_lock = getattr(service, "_lock", None)
        if service_lock is None:
            return False
        with service_lock:
            if getattr(service, "_active_futures", None):
                return False
            with lock:
                owner_ref = claims.get(service)
                owner = owner_ref() if owner_ref is not None else None
                pending = executions.get(service)
                return bool(
                    owner is authority
                    and getattr(active, "call", None) is None
                    and isinstance(pending, dict)
                    and not pending
                )

    def register_execution(
        service: object,
        request: object,
        settings: object,
        cancelled: object,
        measurement_recorder: object,
    ) -> object | None:
        with lock:
            owner_ref = claims.get(service)
            if owner_ref is None:
                return None
            owner = owner_ref()
            if owner is None or getattr(active, "call", None) != (service, owner):
                raise RuntimeError("llm.web_search.v2_dispatch_unauthorized")
            pending = executions.get(service)
            if not isinstance(pending, dict):
                raise RuntimeError("llm.web_search.v2_dispatch_unauthorized")
            token = object()
            pending[token] = (request, settings, cancelled, measurement_recorder)
            return token

    def abandon_execution(service: object, token: object | None) -> None:
        if token is None:
            return
        with lock:
            pending = executions.get(service)
            if isinstance(pending, dict):
                pending.pop(token, None)

    def exact_execution_guard(method):
        if (
            getattr(method, "__module__", None) != __name__
            or getattr(method, "__qualname__", None) != "WebSearchService._execute"
        ):
            raise RuntimeError("llm.web_search.v2_execution_guard_invalid")

        def guarded(
            service: object,
            token: object | None,
            request: object,
            settings: object,
            cancelled: object,
            measurement_recorder: object,
        ):
            if token is not None:
                with lock:
                    pending = executions.get(service)
                    expected = (
                        pending.pop(token, None)
                        if isinstance(pending, dict)
                        else None
                    )
                if (
                    type(expected) is not tuple
                    or len(expected) != 4
                    or any(
                        current is not frozen
                        for current, frozen in zip(
                            (request, settings, cancelled, measurement_recorder),
                            expected,
                            strict=True,
                        )
                    )
                ):
                    raise WebSearchError(
                        "llm.web_search.v2_dispatch_unauthorized"
                    )
            elif service in claims:
                raise WebSearchError("llm.web_search.v2_dispatch_unauthorized")
            return method(
                service,
                request,
                settings,
                cancelled,
                measurement_recorder,
            )

        return guarded

    return (
        claim,
        call_allowed,
        invoke,
        release,
        owner_is_releasable,
        register_execution,
        abandon_execution,
        exact_execution_guard,
    )


(
    _claim_v2_web_search_service,
    _v2_web_search_call_allowed,
    _invoke_v2_web_search_service,
    _release_v2_web_search_service,
    _v2_web_search_service_owner_is_releasable,
    _register_v2_web_search_execution,
    _abandon_v2_web_search_execution,
    _v2_web_search_execution_guard,
) = _build_v2_web_search_service_broker()
del _build_v2_web_search_service_broker


@dataclass(frozen=True, slots=True)
class WebSearchResearchIntent:
    """Controller-declared unknowns for one discovery-only search operation."""

    purpose: str
    unknowns: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.purpose.strip() or len(self.purpose) > 2048:
            raise ValueError("web search research purpose is invalid")
        if not self.unknowns or len(self.unknowns) > 32:
            raise ValueError("web search research unknowns are invalid")
        if any(not item.strip() or len(item) > 1024 for item in self.unknowns):
            raise ValueError("web search research unknown is invalid")


class WebSearchMeasurementRecorder(Protocol):
    """B12 callback that durably brackets every physical provider request."""

    def begin_provider_call(self, provider_ref: str) -> str: ...

    def complete_provider_call(
        self,
        subcall_ref: str,
        *,
        elapsed_ms: int,
        success: bool,
        error_code: str | None,
    ) -> None: ...

    def begin_search_page_get(
        self,
        source_identity_ref: str,
        request_index: int,
    ) -> str: ...

    def begin_page_get(self, source_identity_ref: str, redirect_index: int) -> str: ...

    def complete_page_get(
        self,
        subcall_ref: str,
        *,
        elapsed_ms: int,
        success: bool,
        error_code: str | None,
        transfer_payload_bytes: int | None,
        decompressed_bytes: int | None,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class ValidatedWebSearchResearchDeclaration:
    """Canonical controller declaration validated before provider I/O."""

    query: str
    intent: WebSearchResearchIntent
    query_cluster: tuple[str, ...]
    prior_source_identity_refs: tuple[str, ...]


def validate_research_search_declaration(
    *,
    query: str,
    intent: WebSearchResearchIntent,
    query_cluster: tuple[str, ...],
    prior_source_identity_refs: tuple[str, ...] = (),
) -> ValidatedWebSearchResearchDeclaration:
    """Validate and canonicalize all research-only search relationships."""

    normalized_query = _normalized_research_query(query)
    if not query_cluster or len(query_cluster) > 32:
        raise ValueError("web search query cluster is invalid")
    normalized_items = tuple(
        _normalized_research_query(item) for item in query_cluster
    )
    if len(set(normalized_items)) != len(normalized_items):
        raise ValueError("web search query cluster must be unique")
    normalized_cluster = tuple(sorted(normalized_items))
    if normalized_query not in normalized_cluster:
        raise ValueError("search query is outside its declared query cluster")

    normalized_unknowns = tuple(item.strip() for item in intent.unknowns)
    if len(set(normalized_unknowns)) != len(normalized_unknowns):
        raise ValueError("web search research unknowns must be unique")
    normalized_intent = WebSearchResearchIntent(
        purpose=intent.purpose.strip(),
        unknowns=normalized_unknowns,
    )

    if len(prior_source_identity_refs) > 512:
        raise ValueError("too many prior source identities")
    if any(
        not isinstance(item, str)
        or not item
        or item != item.strip()
        or len(item) > 192
        for item in prior_source_identity_refs
    ):
        raise ValueError("prior source identity is invalid")
    if len(set(prior_source_identity_refs)) != len(prior_source_identity_refs):
        raise ValueError("prior source identities must be unique")
    return ValidatedWebSearchResearchDeclaration(
        query=normalized_query,
        intent=normalized_intent,
        query_cluster=normalized_cluster,
        prior_source_identity_refs=tuple(sorted(prior_source_identity_refs)),
    )


def build_research_search_snapshot(
    search_result: dict[str, Any],
    *,
    intent: WebSearchResearchIntent,
    query_cluster: tuple[str, ...],
    prior_source_identity_refs: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Add research audit facts without treating provider snippets as evidence."""

    declaration = validate_research_search_declaration(
        query=str(search_result.get("query", "")),
        intent=intent,
        query_cluster=query_cluster,
        prior_source_identity_refs=prior_source_identity_refs,
    )
    result_query = declaration.query
    normalized_cluster = declaration.query_cluster
    cluster_sha256 = hashlib.sha256(
        json.dumps(
            normalized_cluster,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    prior = set(declaration.prior_source_identity_refs)
    sources: list[dict[str, Any]] = []
    new_refs: list[str] = []
    duplicate_refs: list[str] = []
    seen: set[str] = set()
    for item in search_result.get("results", []):
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            continue
        normalized_url = _normalize_research_source_url(item["url"])
        identity_sha256 = hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()
        identity_ref = f"web-source:{identity_sha256}"
        duplicate = identity_ref in prior or identity_ref in seen
        seen.add(identity_ref)
        (duplicate_refs if duplicate else new_refs).append(identity_ref)
        sources.append(
            {
                "rank": item.get("rank"),
                "title": item.get("title"),
                "url": normalized_url,
                "snippet": item.get("snippet", ""),
                "published_at": item.get("published_at"),
                "source_identity_ref": identity_ref,
                "novelty": "duplicate_candidate" if duplicate else "new_candidate",
                "evidence_status": "discovery_only",
            }
        )
    return {
        "schema_version": "1.0",
        "kind": "web_search_snapshot",
        "evidence_status": "discovery_only",
        "search_snapshot_is_page_body": False,
        "intent": {
            "purpose": declaration.intent.purpose,
            "unknowns": list(declaration.intent.unknowns),
        },
        "query": result_query,
        "query_cluster": list(normalized_cluster),
        "query_cluster_ref": f"web-query-cluster:{cluster_sha256}",
        "backend": search_result.get("backend"),
        "provider": search_result.get("provider"),
        "retrieved_at_unix_ms": search_result.get("retrieved_at_unix_ms"),
        "truncated": bool(search_result.get("truncated")),
        "sources": sources,
        "novelty": {
            "new_source_identity_refs": new_refs,
            "duplicate_source_identity_refs": duplicate_refs,
            "new_source_count": len(new_refs),
            "duplicate_source_count": len(duplicate_refs),
            "zero_gain": not new_refs,
        },
    }


def _normalized_research_query(value: str) -> str:
    normalized = re.sub(r"\s+", " ", value).strip()
    if not normalized or len(normalized) > 512:
        raise ValueError("research query is invalid")
    return normalized


def _normalize_research_source_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("search source URL is not public-web shaped")
    hostname = parsed.hostname.encode("idna").decode("ascii").lower()
    authority = parsed.netloc.rsplit("@", 1)[-1]
    if authority.endswith(":"):
        raise ValueError("search source URL port is empty")
    port = parsed.port
    if port == 0:
        raise ValueError("search source URL port is zero")
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    display_host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = (
        display_host
        if port in {None, default_port}
        else f"{display_host}:{port}"
    )
    query = urlencode(
        sorted(
            (key, item)
            for key, item in parse_qsl(parsed.query, keep_blank_values=True)
            if key.casefold() not in _TRACKING_QUERY_KEYS
            and not key.casefold().startswith("utm_")
        ),
        doseq=True,
    )
    return urlunsplit(
        (parsed.scheme.lower(), netloc, parsed.path or "/", query, "")
    )


BRAVE_SEARCH_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
SO360_SEARCH_ENDPOINT = "https://www.so.com/s"
BAIDU_SEARCH_ENDPOINT = "https://www.baidu.com/s"
BAIDU_REDIRECT_ENDPOINT = "https://www.baidu.com/link"
BING_RSS_SEARCH_ENDPOINT = "https://cn.bing.com/search"
MAX_UPSTREAM_RESPONSE_BYTES = 2_097_152
MAX_SEARCH_CONCURRENT = 2
MAX_BAIDU_RESULT_CANDIDATES = 12
MAX_BAIDU_REDIRECT_RESOLUTIONS = 12
MAX_WEB_SEARCH_RETRY_AFTER_MS = 3_600_000
LOCAL_PROVIDER_COOLDOWN_SECONDS = 15 * 60
LOCAL_PROVIDER_TRANSIENT_COOLDOWN_SECONDS = 5
LOCAL_NO_API_MIN_INTERVAL_SECONDS = 2.0
_TRACKING_QUERY_KEYS = frozenset(
    {
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "ref_src",
    }
)

DuckDuckGoRunner = Callable[
    [str, str, str, str | None, int, float],
    list[dict[str, Any]],
]
So360Runner = Callable[
    [str, str, str, str | None, int, float],
    list[dict[str, Any]],
]
BaiduRunner = Callable[
    [str, str, str, str | None, int, float],
    list[dict[str, Any]],
]
BingRunner = Callable[
    [str, str, str, str | None, int, float],
    list[dict[str, Any]],
]


class WebSearchError(RuntimeError):
    """Stable, secret-free failure returned by the workbench search service."""

    def __init__(self, code: str, *, retry_after_ms: int | None = None) -> None:
        if not isinstance(code, str) or re.fullmatch(
            r"llm\.web_search\.[a-z0-9_]{1,160}", code
        ) is None:
            raise ValueError("web search error code is invalid")
        super().__init__(code)
        if retry_after_ms is not None and (
            isinstance(retry_after_ms, bool)
            or not 1 <= retry_after_ms <= MAX_WEB_SEARCH_RETRY_AFTER_MS
        ):
            raise ValueError("web search retry_after_ms is outside the supported range")
        self.code = code
        self.retry_after_ms = retry_after_ms


class WebSearchService:
    """Bounded web search execution independent from model provider features."""

    def __init__(
        self,
        settings: WebSearchSettingsConfig,
        *,
        http_transport: httpx.BaseTransport | None = None,
        so360_runner: So360Runner | None = None,
        baidu_runner: BaiduRunner | None = None,
        bing_runner: BingRunner | None = None,
        duckduckgo_runner: DuckDuckGoRunner | None = None,
        monotonic_clock: Callable[[], float] = time.monotonic,
        local_no_api_min_interval_seconds: float = (LOCAL_NO_API_MIN_INTERVAL_SECONDS),
    ) -> None:
        if (
            isinstance(local_no_api_min_interval_seconds, bool)
            or not math.isfinite(local_no_api_min_interval_seconds)
            or not 0 <= local_no_api_min_interval_seconds <= 60
        ):
            raise ValueError(
                "local no-API search interval is outside the supported range"
            )
        self._settings = settings.model_copy(deep=True)
        self._http_transport = http_transport
        self._so360_runner = so360_runner
        self._baidu_runner = baidu_runner
        self._bing_runner = bing_runner
        self._use_builtin_bing = (
            so360_runner is None
            and baidu_runner is None
            and bing_runner is None
            and duckduckgo_runner is None
        )
        # The packaged DuckDuckGo client honors DDGS_PROXY and does not expose
        # a reliable per-client way to ignore it. Keep DuckDuckGo available as
        # an explicit injected adapter, but never use it as the production
        # local-no-API fallback.
        self._duckduckgo_runner = duckduckgo_runner
        self._monotonic_clock = monotonic_clock
        self._local_no_api_min_interval_seconds = local_no_api_min_interval_seconds
        self._local_no_api_active = False
        self._local_no_api_next_start_at = 0.0
        self._provider_cooldowns: dict[
            WebSearchProvider,
            tuple[float, str],
        ] = {}
        self._lock = threading.RLock()
        self._local_no_api_condition = threading.Condition(self._lock)
        self._closed = False
        self._management_configuration_frozen = False
        self._capacity = threading.BoundedSemaphore(MAX_SEARCH_CONCURRENT)
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=MAX_SEARCH_CONCURRENT,
            thread_name_prefix="yichen-web-search",
        )
        self._active_futures: set[concurrent.futures.Future[dict[str, Any]]] = set()

    def start(self) -> None:
        """Reopen an idle service after an application lifecycle stop."""

        with self._lock:
            if not self._closed:
                return
            if self._active_futures:
                raise WebSearchError("llm.web_search.busy")
            try:
                self._executor.shutdown(wait=True, cancel_futures=True)
                executor = concurrent.futures.ThreadPoolExecutor(
                    max_workers=MAX_SEARCH_CONCURRENT,
                    thread_name_prefix="yichen-web-search",
                )
            except Exception as error:
                raise WebSearchError("llm.web_search.unavailable") from error
            self._executor = executor
            self._capacity = threading.BoundedSemaphore(MAX_SEARCH_CONCURRENT)
            self._local_no_api_active = False
            self._closed = False

    def update_settings(self, settings: WebSearchSettingsConfig) -> None:
        validated = WebSearchSettingsConfig.model_validate(
            settings.model_dump(mode="json")
        )
        with self._lock:
            if self._closed:
                raise WebSearchError("llm.web_search.unavailable")
            if self._management_configuration_frozen:
                raise WebSearchError("llm.web_search.configuration_frozen")
            self._settings = validated

    def freeze_management_configuration(self) -> dict[str, Any]:
        """Freeze one secret-free provider/settings snapshot for v2 composition."""

        with self._lock:
            if self._closed:
                raise WebSearchError("llm.web_search.unavailable")
            self._management_configuration_frozen = True
            return self._management_configuration_facts_locked()

    def management_configuration_facts(self) -> dict[str, Any]:
        with self._lock:
            if not self._management_configuration_frozen or self._closed:
                raise WebSearchError("llm.web_search.configuration_unfrozen")
            return self._management_configuration_facts_locked()

    def _management_configuration_facts_locked(self) -> dict[str, Any]:
        settings = self._settings
        return {
            "schema_version": "1.0",
            "backend": settings.backend.value,
            "credential_configured": bool(settings.api_key),
            "default_limit": settings.default_limit,
            "default_region": settings.default_region,
            "default_safesearch": settings.default_safesearch.value,
            "default_time_range": (
                settings.default_time_range.value
                if settings.default_time_range is not None
                else None
            ),
            "request_timeout_seconds": settings.request_timeout_seconds,
            "local_no_api_min_interval_seconds": (
                self._local_no_api_min_interval_seconds
            ),
            "provider_slots": {
                "so360": self._so360_runner is not None,
                "baidu": self._baidu_runner is not None,
                "bing": self._bing_runner is not None or self._use_builtin_bing,
                "duckduckgo": self._duckduckgo_runner is not None,
            },
        }

    @property
    def management_ready(self) -> bool:
        with self._lock:
            return not self._closed

    def search(
        self,
        request: WebSearchRequest,
        *,
        cancelled: Any = None,
        execution_control: object | None = None,
        measurement_recorder: WebSearchMeasurementRecorder | None = None,
    ) -> dict[str, Any]:
        if not _v2_web_search_call_allowed(self):
            raise WebSearchError("llm.web_search.v2_gateway_required")
        control = _validated_v2_execution_control(execution_control)
        if control is not None:
            _raise_if_v2_execution_cancelled(control)
            cancelled = control.cancellation
        if _cancelled(cancelled):
            raise WebSearchError("llm.web_search.cancelled")
        with self._lock:
            if self._closed:
                raise WebSearchError("llm.web_search.unavailable")
            capacity = self._capacity
        if not capacity.acquire(blocking=False):
            raise WebSearchError("llm.web_search.busy")
        with self._lock:
            if self._closed or capacity is not self._capacity:
                capacity.release()
                raise WebSearchError("llm.web_search.unavailable")
            try:
                settings = self._settings.model_copy(deep=True)
                if control is not None:
                    settings = settings.model_copy(
                        update={
                            "request_timeout_seconds": max(
                                0.001,
                                min(
                                    settings.request_timeout_seconds,
                                    control.remaining_timeout_ms() / 1_000,
                                ),
                            )
                        }
                    )
                execution_token = _register_v2_web_search_execution(
                    self,
                    request,
                    settings,
                    cancelled,
                    measurement_recorder,
                )
                future = self._executor.submit(
                    self._execute,
                    execution_token,
                    request,
                    settings,
                    cancelled,
                    measurement_recorder,
                )
            except Exception:
                _abandon_v2_web_search_execution(
                    self,
                    locals().get("execution_token"),
                )
                capacity.release()
                raise
            self._active_futures.add(future)
        future.add_done_callback(
            lambda completed, gate=capacity, token=execution_token: self._search_finished(
                completed,
                gate,
                token,
            )
        )
        cancellation_observed = False
        while True:
            cancellation_observed = bool(
                cancellation_observed
                or control is not None and control.is_cancelled()
                or _cancelled(cancelled)
            )
            try:
                result = future.result(timeout=0.05)
            except concurrent.futures.TimeoutError:
                continue
            except WebSearchError as error:
                if cancellation_observed or _cancelled(cancelled):
                    raise WebSearchError("llm.web_search.cancelled") from error
                raise
            except Exception as error:
                if cancellation_observed or _cancelled(cancelled):
                    raise WebSearchError("llm.web_search.cancelled") from error
                raise WebSearchError("llm.web_search.operation_failed") from error
            if (
                cancellation_observed
                or control is not None and control.is_cancelled()
                or _cancelled(cancelled)
            ):
                raise WebSearchError("llm.web_search.cancelled")
            return result

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._local_no_api_condition.notify_all()
            executor = self._executor
        executor.shutdown(wait=False, cancel_futures=True)

    def _search_finished(
        self,
        future: concurrent.futures.Future[dict[str, Any]],
        capacity: threading.BoundedSemaphore,
        execution_token: object | None,
    ) -> None:
        with self._lock:
            self._active_futures.discard(future)
            self._local_no_api_condition.notify_all()
        # The guarded worker consumes this token on start.  A Future cancelled
        # while queued never enters that guard, so completion must also abandon
        # the same token.  This is intentionally idempotent.
        _abandon_v2_web_search_execution(self, execution_token)
        capacity.release()

    @_v2_web_search_execution_guard
    def _execute(
        self,
        request: WebSearchRequest,
        settings: WebSearchSettingsConfig,
        cancelled: Any,
        measurement_recorder: WebSearchMeasurementRecorder | None,
    ) -> dict[str, Any]:
        _raise_if_cancelled(cancelled)
        limit = request.limit or settings.default_limit
        region = request.region or settings.default_region
        safesearch = request.safesearch or settings.default_safesearch
        time_range = (
            request.time_range
            if request.time_range is not None
            else settings.default_time_range
        )
        if settings.backend is WebSearchBackend.LOCAL_NO_API:
            local_deadline = self._acquire_local_no_api_slot(
                settings.request_timeout_seconds,
                cancelled,
            )
            try:
                remaining = local_deadline - self._monotonic_clock()
                if remaining <= 0:
                    raise WebSearchError("llm.web_search.timeout")
                rows, upstream_truncated, provider = self._search_local_no_api(
                    request.query,
                    limit,
                    region,
                    safesearch,
                    time_range,
                    remaining,
                    cancelled,
                    measurement_recorder,
                )
            finally:
                self._release_local_no_api_slot()
        elif settings.backend is WebSearchBackend.BRAVE_API:
            if not settings.api_key:
                raise WebSearchError("llm.web_search.api_key_missing")
            subcall_ref = (
                measurement_recorder.begin_provider_call(
                    WebSearchProvider.BRAVE_API.value
                )
                if measurement_recorder is not None
                else None
            )
            provider_started = self._monotonic_clock()
            try:
                rows, upstream_truncated = self._search_brave(
                    request.query,
                    limit,
                    region,
                    safesearch,
                    time_range,
                    settings,
                    cancelled,
                )
            except WebSearchError as error:
                if measurement_recorder is not None and subcall_ref is not None:
                    measurement_recorder.complete_provider_call(
                        subcall_ref,
                        elapsed_ms=_duration_ms(
                            provider_started,
                            self._monotonic_clock(),
                        ),
                        success=False,
                        error_code=error.code,
                    )
                raise
            except Exception:
                if measurement_recorder is not None and subcall_ref is not None:
                    measurement_recorder.complete_provider_call(
                        subcall_ref,
                        elapsed_ms=_duration_ms(
                            provider_started,
                            self._monotonic_clock(),
                        ),
                        success=False,
                        error_code="llm.web_search.operation_failed",
                    )
                raise
            if measurement_recorder is not None and subcall_ref is not None:
                measurement_recorder.complete_provider_call(
                    subcall_ref,
                    elapsed_ms=_duration_ms(
                        provider_started,
                        self._monotonic_clock(),
                    ),
                    success=True,
                    error_code=None,
                )
            provider = WebSearchProvider.BRAVE_API
        else:  # pragma: no cover - closed by the configuration contract
            raise WebSearchError("llm.web_search.backend_unsupported")
        results, normalization_truncated = _normalize_results(rows, limit)
        value = WebSearchResult(
            backend=settings.backend,
            provider=provider,
            query=request.query,
            results=results,
            retrieved_at_unix_ms=int(time.time() * 1000),
            truncated=upstream_truncated or normalization_truncated,
        )
        return value.model_dump(mode="json")

    def _acquire_local_no_api_slot(
        self,
        timeout_seconds: float,
        cancelled: Any,
    ) -> float:
        deadline = self._monotonic_clock() + timeout_seconds
        with self._local_no_api_condition:
            while True:
                _raise_if_cancelled(cancelled)
                if self._closed:
                    raise WebSearchError("llm.web_search.unavailable")
                now = self._monotonic_clock()
                remaining = deadline - now
                if remaining <= 0:
                    raise WebSearchError("llm.web_search.timeout")
                interval_remaining = self._local_no_api_next_start_at - now
                if not self._local_no_api_active and interval_remaining <= 0:
                    self._local_no_api_active = True
                    return deadline
                wait_seconds = min(0.05, remaining)
                if not self._local_no_api_active:
                    wait_seconds = min(wait_seconds, max(interval_remaining, 0.001))
                self._local_no_api_condition.wait(timeout=wait_seconds)

    def _release_local_no_api_slot(self) -> None:
        with self._local_no_api_condition:
            self._local_no_api_active = False
            self._local_no_api_next_start_at = max(
                self._local_no_api_next_start_at,
                self._monotonic_clock() + self._local_no_api_min_interval_seconds,
            )
            self._local_no_api_condition.notify_all()

    def _search_local_no_api(
        self,
        query: str,
        limit: int,
        region: str,
        safesearch: WebSearchSafeSearch,
        time_range: WebSearchTimeRange | None,
        timeout_seconds: float,
        cancelled: Any,
        measurement_recorder: WebSearchMeasurementRecorder | None,
    ) -> tuple[list[dict[str, Any]], bool, WebSearchProvider]:
        _raise_if_cancelled(cancelled)
        failures: list[WebSearchError] = []
        deadline = self._monotonic_clock() + timeout_seconds
        providers = [
            WebSearchProvider.SO360_HTML,
            WebSearchProvider.BAIDU_HTML,
        ]
        if self._use_builtin_bing or self._bing_runner is not None:
            providers.append(WebSearchProvider.BING_RSS)
        if self._duckduckgo_runner is not None:
            providers.append(WebSearchProvider.DUCKDUCKGO_HTML)
        available_providers: list[WebSearchProvider] = []
        for provider in providers:
            cooling_error = self._provider_cooling_error(provider)
            if cooling_error is not None:
                failures.append(cooling_error)
                continue
            available_providers.append(provider)
        for index, provider in enumerate(available_providers):
            _raise_if_cancelled(cancelled)
            remaining = deadline - self._monotonic_clock()
            if remaining <= 0:
                failures.append(WebSearchError("llm.web_search.timeout"))
                break
            # Reserve a fair part of the total deadline for each fallback.
            # A fast failure still leaves its unused share to later providers.
            providers_left = len(available_providers) - index
            provider_timeout = remaining / providers_left
            # Built-in Baidu is not one provider I/O: it performs one search
            # page GET plus zero or more redirect-resolution GETs.  Those calls
            # bracket themselves below so an outer receipt cannot hide them.
            uses_internal_baidu_receipts = (
                provider is WebSearchProvider.BAIDU_HTML
                and self._baidu_runner is None
                and measurement_recorder is not None
            )
            subcall_ref = (
                measurement_recorder.begin_provider_call(provider.value)
                if measurement_recorder is not None
                and not uses_internal_baidu_receipts
                else None
            )
            provider_started = self._monotonic_clock()
            try:
                if provider is WebSearchProvider.SO360_HTML:
                    rows, truncated = self._search_so360(
                        query,
                        limit,
                        region,
                        safesearch,
                        time_range,
                        provider_timeout,
                        cancelled,
                    )
                elif provider is WebSearchProvider.BAIDU_HTML:
                    rows, truncated = self._search_baidu(
                        query,
                        limit,
                        region,
                        safesearch,
                        time_range,
                        provider_timeout,
                        cancelled,
                        measurement_recorder,
                    )
                elif provider is WebSearchProvider.BING_RSS:
                    rows, truncated = self._search_bing(
                        query,
                        limit,
                        region,
                        safesearch,
                        time_range,
                        provider_timeout,
                        cancelled,
                    )
                else:
                    rows, truncated = self._search_duckduckgo(
                        query,
                        limit,
                        region,
                        safesearch,
                        time_range,
                        provider_timeout,
                        cancelled,
                    )
            except WebSearchError as error:
                if measurement_recorder is not None and subcall_ref is not None:
                    measurement_recorder.complete_provider_call(
                        subcall_ref,
                        elapsed_ms=_duration_ms(
                            provider_started,
                            self._monotonic_clock(),
                        ),
                        success=False,
                        error_code=error.code,
                    )
                _raise_if_cancelled(cancelled)
                failures.append(self._mark_provider_failed(provider, error))
                continue
            except Exception:
                if measurement_recorder is not None and subcall_ref is not None:
                    measurement_recorder.complete_provider_call(
                        subcall_ref,
                        elapsed_ms=_duration_ms(
                            provider_started,
                            self._monotonic_clock(),
                        ),
                        success=False,
                        error_code="llm.web_search.operation_failed",
                    )
                raise
            if measurement_recorder is not None and subcall_ref is not None:
                measurement_recorder.complete_provider_call(
                    subcall_ref,
                    elapsed_ms=_duration_ms(
                        provider_started,
                        self._monotonic_clock(),
                    ),
                    success=True,
                    error_code=None,
                )
            _raise_if_cancelled(cancelled)
            self._clear_provider_cooldown(provider)
            return rows, truncated, provider
        if failures:
            raise _representative_local_failure(failures)
        raise WebSearchError("llm.web_search.upstream_unavailable")

    def _search_so360(
        self,
        query: str,
        limit: int,
        region: str,
        safesearch: WebSearchSafeSearch,
        time_range: WebSearchTimeRange | None,
        timeout_seconds: float,
        cancelled: Any,
    ) -> tuple[list[dict[str, Any]], bool]:
        _raise_if_cancelled(cancelled)
        requested = min(max(limit * 3, limit + 1), 21)
        try:
            if self._so360_runner is None:
                rows = _so360_html(
                    query,
                    region,
                    safesearch.value,
                    time_range.value if time_range is not None else None,
                    requested,
                    timeout_seconds,
                    transport=self._http_transport,
                    cancelled=cancelled,
                )
            else:
                rows = self._so360_runner(
                    query,
                    region,
                    safesearch.value,
                    time_range.value if time_range is not None else None,
                    requested,
                    timeout_seconds,
                )
            _raise_if_cancelled(cancelled)
        except WebSearchError:
            raise
        except httpx.TimeoutException as error:
            raise WebSearchError("llm.web_search.timeout") from error
        except httpx.RequestError as error:
            raise WebSearchError("llm.web_search.upstream_unavailable") from error
        except Exception as error:
            raise WebSearchError("llm.web_search.upstream_unavailable") from error
        if not isinstance(rows, list):
            raise WebSearchError("llm.web_search.response_invalid")
        bounded = rows[:requested]
        return bounded, len(bounded) > limit

    def _search_baidu(
        self,
        query: str,
        limit: int,
        region: str,
        safesearch: WebSearchSafeSearch,
        time_range: WebSearchTimeRange | None,
        timeout_seconds: float,
        cancelled: Any,
        measurement_recorder: WebSearchMeasurementRecorder | None,
    ) -> tuple[list[dict[str, Any]], bool]:
        _raise_if_cancelled(cancelled)
        requested = min(limit + 2, MAX_BAIDU_RESULT_CANDIDATES)
        try:
            if self._baidu_runner is None:
                rows = _baidu_html(
                    query,
                    region,
                    safesearch.value,
                    time_range.value if time_range is not None else None,
                    requested,
                    timeout_seconds,
                    transport=self._http_transport,
                    monotonic_clock=self._monotonic_clock,
                    result_limit=limit,
                    cancelled=cancelled,
                    measurement_recorder=measurement_recorder,
                )
            else:
                rows = self._baidu_runner(
                    query,
                    region,
                    safesearch.value,
                    time_range.value if time_range is not None else None,
                    requested,
                    timeout_seconds,
                )
            _raise_if_cancelled(cancelled)
        except WebSearchError:
            raise
        except httpx.TimeoutException as error:
            raise WebSearchError("llm.web_search.timeout") from error
        except httpx.RequestError as error:
            raise WebSearchError("llm.web_search.upstream_unavailable") from error
        except Exception as error:
            raise WebSearchError("llm.web_search.upstream_unavailable") from error
        if not isinstance(rows, list):
            raise WebSearchError("llm.web_search.response_invalid")
        bounded = rows[:requested]
        return bounded, len(bounded) > limit

    def _search_bing(
        self,
        query: str,
        limit: int,
        region: str,
        safesearch: WebSearchSafeSearch,
        time_range: WebSearchTimeRange | None,
        timeout_seconds: float,
        cancelled: Any,
    ) -> tuple[list[dict[str, Any]], bool]:
        _raise_if_cancelled(cancelled)
        requested = min(max(limit * 2, limit + 1), 20)
        try:
            if self._bing_runner is None:
                rows = _bing_rss(
                    query,
                    region,
                    safesearch.value,
                    time_range.value if time_range is not None else None,
                    requested,
                    timeout_seconds,
                    transport=self._http_transport,
                    cancelled=cancelled,
                )
            else:
                rows = self._bing_runner(
                    query,
                    region,
                    safesearch.value,
                    time_range.value if time_range is not None else None,
                    requested,
                    timeout_seconds,
                )
            _raise_if_cancelled(cancelled)
        except WebSearchError:
            raise
        except httpx.TimeoutException as error:
            raise WebSearchError("llm.web_search.timeout") from error
        except httpx.RequestError as error:
            raise WebSearchError("llm.web_search.upstream_unavailable") from error
        except Exception as error:
            raise WebSearchError("llm.web_search.upstream_unavailable") from error
        if not isinstance(rows, list):
            raise WebSearchError("llm.web_search.response_invalid")
        bounded = rows[:requested]
        return bounded, len(bounded) > limit

    def _search_duckduckgo(
        self,
        query: str,
        limit: int,
        region: str,
        safesearch: WebSearchSafeSearch,
        time_range: WebSearchTimeRange | None,
        timeout_seconds: float,
        cancelled: Any,
    ) -> tuple[list[dict[str, Any]], bool]:
        _raise_if_cancelled(cancelled)
        # Fetch a small bounded surplus so malformed and duplicate hits do not
        # starve the requested result count after normalization.
        requested = min(max(limit * 3, limit + 1), 21)
        runner = self._duckduckgo_runner
        if runner is None:
            raise WebSearchError("llm.web_search.backend_unavailable")
        try:
            rows = runner(
                query,
                region,
                safesearch.value,
                _duckduckgo_time_range(time_range),
                requested,
                timeout_seconds,
            )
            _raise_if_cancelled(cancelled)
        except WebSearchError:
            raise
        except Exception as error:
            code = _duckduckgo_error_code(error)
            raise WebSearchError(code) from error
        if not isinstance(rows, list):
            raise WebSearchError("llm.web_search.response_invalid")
        bounded = rows[:requested]
        return bounded, len(bounded) > limit

    def _provider_cooling_error(
        self,
        provider: WebSearchProvider,
    ) -> WebSearchError | None:
        now = self._monotonic_clock()
        with self._lock:
            cooldown = self._provider_cooldowns.get(provider)
            if cooldown is None:
                return None
            deadline, code = cooldown
            if deadline > now:
                return WebSearchError(
                    code,
                    retry_after_ms=_bounded_retry_after_ms(deadline - now),
                )
            self._provider_cooldowns.pop(provider, None)
            return None

    def _mark_provider_failed(
        self,
        provider: WebSearchProvider,
        error: WebSearchError,
    ) -> WebSearchError:
        code = str(error)
        cooldown_seconds = (
            error.retry_after_ms / 1_000
            if error.retry_after_ms is not None
            else _local_provider_cooldown_seconds(code)
        )
        with self._lock:
            if cooldown_seconds <= 0:
                self._provider_cooldowns.pop(provider, None)
                return error
            self._provider_cooldowns[provider] = (
                self._monotonic_clock() + cooldown_seconds,
                code,
            )
        return WebSearchError(
            code,
            retry_after_ms=_bounded_retry_after_ms(cooldown_seconds),
        )

    def _clear_provider_cooldown(self, provider: WebSearchProvider) -> None:
        with self._lock:
            self._provider_cooldowns.pop(provider, None)

    def _search_brave(
        self,
        query: str,
        limit: int,
        region: str,
        safesearch: WebSearchSafeSearch,
        time_range: WebSearchTimeRange | None,
        settings: WebSearchSettingsConfig,
        cancelled: Any,
    ) -> tuple[list[dict[str, Any]], bool]:
        _raise_if_cancelled(cancelled)
        params: dict[str, str | int] = {
            "q": query,
            "count": limit,
            "safesearch": safesearch.value,
        }
        country, search_lang = _brave_region(region)
        if country is not None:
            params["country"] = country
        if search_lang is not None:
            params["search_lang"] = search_lang
        freshness = _brave_time_range(time_range)
        if freshness is not None:
            params["freshness"] = freshness
        try:
            with httpx.Client(
                transport=self._http_transport,
                timeout=httpx.Timeout(settings.request_timeout_seconds),
                follow_redirects=False,
                trust_env=False,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "YiChen-LLM-Workbench/0.1",
                    "X-Subscription-Token": settings.api_key,
                },
            ) as client:
                with client.stream(
                    "GET",
                    BRAVE_SEARCH_ENDPOINT,
                    params=params,
                ) as response:
                    _raise_if_cancelled(cancelled)
                    _raise_brave_status(response)
                    payload = _bounded_json_response(
                        response,
                        cancelled=cancelled,
                    )
                _raise_if_cancelled(cancelled)
        except WebSearchError:
            raise
        except httpx.TimeoutException as error:
            raise WebSearchError("llm.web_search.timeout") from error
        except httpx.RequestError as error:
            raise WebSearchError("llm.web_search.upstream_unavailable") from error
        web = payload.get("web")
        if web is None:
            rows: list[dict[str, Any]] = []
        elif isinstance(web, dict) and isinstance(web.get("results"), list):
            rows = [row for row in web["results"][:20] if isinstance(row, dict)]
        else:
            raise WebSearchError("llm.web_search.response_invalid")
        query_info = payload.get("query")
        more_results = (
            bool(query_info.get("more_results_available"))
            if isinstance(query_info, dict)
            else False
        )
        return rows, more_results


del _v2_web_search_execution_guard


class _So360ResultParser(HTMLParser):
    def __init__(self, max_results: int) -> None:
        super().__init__(convert_charrefs=True)
        self.max_results = max_results
        self.results: list[dict[str, Any]] = []
        self.saw_result_container = False
        self.document_text: list[str] = []
        self._document_text_length = 0
        self._stack: list[tuple[str, bool, bool, bool, bool, bool, bool]] = []
        self._capture_url: str | None = None
        self._capture_title: list[str] = []
        self._capture_summary: list[str] = []
        self._active_result_index: int | None = None

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        tag = tag.lower()
        attributes = {
            name.lower(): value for name, value in attrs if isinstance(name, str)
        }
        class_tokens = set((attributes.get("class") or "").split())
        parent_in_result = any(frame[1] for frame in self._stack)
        is_result_container = "res-list" in class_tokens
        in_result = parent_in_result or is_result_container
        if is_result_container:
            self.saw_result_container = True
            self._active_result_index = None
        parent_in_h3 = any(frame[2] for frame in self._stack)
        in_h3 = parent_in_h3 or (tag == "h3" and in_result)
        capture_anchor = (
            tag == "a"
            and in_result
            and in_h3
            and self._capture_url is None
            and len(self.results) < self.max_results
            and bool(attributes.get("data-mdurl"))
        )
        if capture_anchor:
            self._capture_url = attributes["data-mdurl"]
            self._capture_title = []
        parent_in_summary = any(frame[4] for frame in self._stack)
        starts_summary = (
            in_result
            and not parent_in_summary
            and bool(
                class_tokens
                & {
                    "res-list-summary",
                    "res-desc",
                }
            )
        )
        in_summary = parent_in_summary or starts_summary
        if starts_summary:
            self._capture_summary = []
        self._stack.append(
            (
                tag,
                in_result,
                in_h3,
                capture_anchor,
                in_summary,
                starts_summary,
                is_result_container,
            )
        )

    def handle_startendtag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        matched_index = next(
            (
                index
                for index in range(len(self._stack) - 1, -1, -1)
                if self._stack[index][0] == tag
            ),
            None,
        )
        if matched_index is None:
            return
        closed = self._stack[matched_index:]
        del self._stack[matched_index:]
        if any(frame[3] for frame in closed):
            self._finish_anchor_capture()
        if any(frame[5] for frame in closed):
            self._finish_summary_capture()
        if any(frame[6] for frame in closed):
            self._active_result_index = None

    def handle_data(self, data: str) -> None:
        if self._capture_url is not None:
            self._capture_title.append(data)
        if any(frame[4] for frame in self._stack):
            self._capture_summary.append(data)
        if self._document_text_length < 131_072:
            remaining = 131_072 - self._document_text_length
            fragment = data[:remaining]
            self.document_text.append(fragment)
            self._document_text_length += len(fragment)

    def finish(self) -> None:
        if self._capture_url is not None:
            self._finish_anchor_capture()
        if self._capture_summary:
            self._finish_summary_capture()

    def _finish_anchor_capture(self) -> None:
        url = self._capture_url
        title = _normalized_text("".join(self._capture_title), 512)
        self._capture_url = None
        self._capture_title = []
        if url and title:
            self.results.append(
                {
                    "title": title,
                    "url": url,
                    "snippet": "",
                }
            )
            self._active_result_index = len(self.results) - 1

    def _finish_summary_capture(self) -> None:
        snippet = _normalized_text("".join(self._capture_summary), 4096)
        self._capture_summary = []
        index = self._active_result_index
        if snippet and index is not None and index < len(self.results):
            self.results[index]["snippet"] = snippet


class _BaiduResultParser(HTMLParser):
    """Extract only explicit result-title anchors from Baidu result headings."""

    def __init__(self, max_results: int) -> None:
        super().__init__(convert_charrefs=True)
        self.max_results = max_results
        self.results: list[dict[str, Any]] = []
        self.saw_h3_anchor = False
        self.document_text: list[str] = []
        self._document_text_length = 0
        self._stack: list[tuple[str, bool, bool, bool, bool, bool, bool]] = []
        self._capture_href: str | None = None
        self._capture_landurl: str | None = None
        self._capture_title: list[str] = []
        self._capture_summary: list[str] = []
        self._active_result_index: int | None = None

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        tag = tag.lower()
        attributes = {
            name.lower(): value for name, value in attrs if isinstance(name, str)
        }
        class_tokens = set((attributes.get("class") or "").lower().split())
        parent_in_h3 = any(frame[1] for frame in self._stack)
        in_h3 = parent_in_h3 or tag == "h3"
        starts_result_container = tag in {"article", "div", "li"} and any(
            token == "result" or token.startswith("result-") for token in class_tokens
        )
        parent_in_result = any(frame[2] for frame in self._stack)
        in_result = parent_in_result or starts_result_container
        href = attributes.get("href")
        landurl = attributes.get("data-landurl")
        capture_anchor = (
            tag == "a"
            and in_h3
            and in_result
            and self._capture_href is None
            and self._capture_landurl is None
            and len(self.results) < self.max_results
            and bool(href or landurl)
        )
        if capture_anchor:
            self.saw_h3_anchor = True
            self._capture_href = href
            self._capture_landurl = landurl
            self._capture_title = []
        parent_in_summary = any(frame[4] for frame in self._stack)
        starts_summary = (
            in_result
            and self._active_result_index is not None
            and not parent_in_summary
            and any("abstract" in token or "summary" in token for token in class_tokens)
        )
        in_summary = parent_in_summary or starts_summary
        if starts_summary:
            self._capture_summary = []
        self._stack.append(
            (
                tag,
                in_h3,
                in_result,
                capture_anchor,
                in_summary,
                starts_summary,
                starts_result_container,
            )
        )

    def handle_startendtag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        matched_index = next(
            (
                index
                for index in range(len(self._stack) - 1, -1, -1)
                if self._stack[index][0] == tag
            ),
            None,
        )
        if matched_index is None:
            return
        closed = self._stack[matched_index:]
        del self._stack[matched_index:]
        if any(frame[3] for frame in closed):
            self._finish_anchor_capture()
        if any(frame[5] for frame in closed):
            self._finish_summary_capture()
        if any(frame[6] for frame in closed):
            self._active_result_index = None

    def handle_data(self, data: str) -> None:
        if self._capture_href is not None or self._capture_landurl is not None:
            self._capture_title.append(data)
        if any(frame[4] for frame in self._stack):
            self._capture_summary.append(data)
        if self._document_text_length < 131_072:
            remaining = 131_072 - self._document_text_length
            fragment = data[:remaining]
            self.document_text.append(fragment)
            self._document_text_length += len(fragment)

    def finish(self) -> None:
        if self._capture_href is not None or self._capture_landurl is not None:
            self._finish_anchor_capture()
        if self._capture_summary:
            self._finish_summary_capture()

    def _finish_anchor_capture(self) -> None:
        href = self._capture_href
        landurl = self._capture_landurl
        title = _normalized_text("".join(self._capture_title), 512)
        self._capture_href = None
        self._capture_landurl = None
        self._capture_title = []
        if title and (href or landurl):
            self.results.append(
                {
                    "title": title,
                    "href": href,
                    "data_landurl": landurl,
                    "snippet": "",
                }
            )
            self._active_result_index = len(self.results) - 1

    def _finish_summary_capture(self) -> None:
        snippet = _normalized_text("".join(self._capture_summary), 4096)
        self._capture_summary = []
        index = self._active_result_index
        if snippet and index is not None and index < len(self.results):
            self.results[index]["snippet"] = snippet


def _so360_html(
    query: str,
    _region: str,
    _safesearch: str,
    _time_range: str | None,
    max_results: int,
    timeout_seconds: float,
    *,
    transport: httpx.BaseTransport | None = None,
    cancelled: Any = None,
) -> list[dict[str, Any]]:
    _raise_if_cancelled(cancelled)
    try:
        with httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
                "User-Agent": "YiChen-LLM-Workbench/0.1",
            },
        ) as client:
            _raise_if_cancelled(cancelled)
            with client.stream(
                "GET",
                SO360_SEARCH_ENDPOINT,
                params={"q": query},
            ) as response:
                _raise_if_cancelled(cancelled)
                _raise_html_search_status(response)
                content_type = response.headers.get("content-type", "")
                if content_type and not any(
                    kind in content_type.lower()
                    for kind in ("text/html", "application/xhtml+xml")
                ):
                    raise WebSearchError("llm.web_search.response_invalid")
                body = _bounded_response_bytes(response, cancelled=cancelled)
    except WebSearchError:
        raise
    except httpx.TimeoutException as error:
        raise WebSearchError("llm.web_search.timeout") from error
    except httpx.RequestError as error:
        raise WebSearchError("llm.web_search.upstream_unavailable") from error
    _raise_if_cancelled(cancelled)
    parser = _So360ResultParser(max_results)
    try:
        parser.feed(body.decode("utf-8", errors="replace"))
        parser.close()
        parser.finish()
    except (UnicodeError, ValueError) as error:
        raise WebSearchError("llm.web_search.response_invalid") from error
    valid_results = [
        result
        for result in parser.results
        if _normalized_public_url(result.get("url")) is not None
    ]
    document_text = re.sub(r"\s+", " ", "".join(parser.document_text)).lower()
    anti_bot_markers = (
        "安全验证",
        "人机验证",
        "请输入验证码",
        "访问过于频繁",
        "异常访问",
        "访问受限",
        "please verify you are human",
        "unusual traffic",
    )
    if any(marker in document_text for marker in anti_bot_markers):
        raise WebSearchError("llm.web_search.rate_limited")
    body_lower = body[:131_072].lower()
    if any(
        marker in body_lower
        for marker in (b"verifycaptcha", b'name="captcha"', b'id="captcha"')
    ):
        raise WebSearchError("llm.web_search.rate_limited")
    if valid_results:
        return valid_results
    no_result_markers = (
        "抱歉，没有找到",
        "没有找到相关结果",
        "未找到相关结果",
    )
    if any(marker in document_text for marker in no_result_markers):
        return []
    if parser.saw_result_container:
        raise WebSearchError("llm.web_search.response_invalid")
    raise WebSearchError("llm.web_search.response_invalid")


def _baidu_html(
    query: str,
    _region: str,
    _safesearch: str,
    _time_range: str | None,
    max_results: int,
    timeout_seconds: float,
    *,
    transport: httpx.BaseTransport | None = None,
    monotonic_clock: Callable[[], float] = time.monotonic,
    result_limit: int | None = None,
    cancelled: Any = None,
    measurement_recorder: WebSearchMeasurementRecorder | None = None,
) -> list[dict[str, Any]]:
    _raise_if_cancelled(cancelled)
    if timeout_seconds <= 0:
        raise WebSearchError("llm.web_search.timeout")
    desired_results = min(
        max_results,
        result_limit if result_limit is not None else max_results,
    )
    deadline = monotonic_clock() + timeout_seconds
    headers = {
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
        "User-Agent": "YiChen-LLM-Workbench/0.1",
    }
    try:
        with httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            headers=headers,
        ) as client:
            _raise_if_cancelled(cancelled)
            remaining = deadline - monotonic_clock()
            if remaining <= 0:
                raise WebSearchError("llm.web_search.timeout")
            search_subcall_ref = (
                measurement_recorder.begin_search_page_get(
                    "baidu-search:"
                    + hashlib.sha256(query.encode("utf-8")).hexdigest(),
                    0,
                )
                if measurement_recorder is not None
                else None
            )
            search_started = monotonic_clock()
            try:
                with client.stream(
                    "GET",
                    BAIDU_SEARCH_ENDPOINT,
                    params={"wd": query},
                    timeout=httpx.Timeout(remaining),
                ) as response:
                    _raise_if_cancelled(cancelled)
                    _raise_html_search_status(response)
                    content_type = response.headers.get("content-type", "")
                    if content_type and not any(
                        kind in content_type.lower()
                        for kind in ("text/html", "application/xhtml+xml")
                    ):
                        raise WebSearchError("llm.web_search.response_invalid")
                    body = _bounded_response_bytes(response, cancelled=cancelled)
            except WebSearchError as error:
                if measurement_recorder is not None and search_subcall_ref is not None:
                    measurement_recorder.complete_page_get(
                        search_subcall_ref,
                        elapsed_ms=_duration_ms(search_started, monotonic_clock()),
                        success=False,
                        error_code=error.code,
                        transfer_payload_bytes=None,
                        decompressed_bytes=None,
                    )
                raise
            except httpx.TimeoutException:
                if measurement_recorder is not None and search_subcall_ref is not None:
                    measurement_recorder.complete_page_get(
                        search_subcall_ref,
                        elapsed_ms=_duration_ms(search_started, monotonic_clock()),
                        success=False,
                        error_code="llm.web_search.timeout",
                        transfer_payload_bytes=None,
                        decompressed_bytes=None,
                    )
                raise
            except httpx.RequestError:
                if measurement_recorder is not None and search_subcall_ref is not None:
                    measurement_recorder.complete_page_get(
                        search_subcall_ref,
                        elapsed_ms=_duration_ms(search_started, monotonic_clock()),
                        success=False,
                        error_code="llm.web_search.upstream_unavailable",
                        transfer_payload_bytes=None,
                        decompressed_bytes=None,
                    )
                raise
            else:
                if measurement_recorder is not None and search_subcall_ref is not None:
                    measurement_recorder.complete_page_get(
                        search_subcall_ref,
                        elapsed_ms=_duration_ms(search_started, monotonic_clock()),
                        success=True,
                        error_code=None,
                        transfer_payload_bytes=(
                            int(response.num_bytes_downloaded)
                            or len(body)
                        ),
                        decompressed_bytes=len(body),
                    )
            _raise_if_cancelled(cancelled)
            parser = _BaiduResultParser(max_results)
            try:
                parser.feed(_decode_search_html(body, content_type))
                parser.close()
                parser.finish()
            except (UnicodeError, ValueError) as error:
                raise WebSearchError("llm.web_search.response_invalid") from error
            _reject_baidu_abnormal_page(parser, body)
            resolved: dict[int, dict[str, Any]] = {}
            deadline_exhausted = False
            redirect_resolutions = 0
            for index, row in enumerate(parser.results):
                _raise_if_cancelled(cancelled)
                if len(resolved) >= desired_results:
                    break
                direct_url = _first_direct_baidu_result_url(
                    row.get("data_landurl"),
                    row.get("href"),
                )
                if direct_url is not None:
                    resolved[index] = {
                        "title": row["title"],
                        "url": direct_url,
                        "snippet": row.get("snippet", ""),
                    }
                    continue
                redirect_token = _first_baidu_redirect_token(
                    row.get("data_landurl"),
                    row.get("href"),
                )
                if (
                    redirect_token is None
                    or redirect_resolutions >= MAX_BAIDU_REDIRECT_RESOLUTIONS
                ):
                    continue
                redirect_resolutions += 1
                remaining = deadline - monotonic_clock()
                if remaining <= 0:
                    deadline_exhausted = True
                    break
                try:
                    target = _resolve_baidu_redirect(
                        client,
                        redirect_token,
                        remaining,
                        cancelled,
                        measurement_recorder=measurement_recorder,
                        redirect_index=redirect_resolutions,
                        monotonic_clock=monotonic_clock,
                    )
                except WebSearchError:
                    if resolved:
                        break
                    raise
                except httpx.TimeoutException as error:
                    if resolved:
                        break
                    raise WebSearchError("llm.web_search.timeout") from error
                except httpx.RequestError as error:
                    if resolved:
                        break
                    raise WebSearchError(
                        "llm.web_search.upstream_unavailable"
                    ) from error
                if target is not None:
                    resolved[index] = {
                        "title": row["title"],
                        "url": target,
                        "snippet": row.get("snippet", ""),
                    }
                _raise_if_cancelled(cancelled)
            if resolved:
                return [resolved[index] for index in sorted(resolved)[:desired_results]]
            if deadline_exhausted:
                raise WebSearchError("llm.web_search.timeout")
    except WebSearchError:
        raise
    except httpx.TimeoutException as error:
        raise WebSearchError("llm.web_search.timeout") from error
    except httpx.RequestError as error:
        raise WebSearchError("llm.web_search.upstream_unavailable") from error
    document_text = re.sub(
        r"\s+",
        " ",
        "".join(parser.document_text),
    ).casefold()
    if any(
        marker in document_text
        for marker in ("抱歉，没有找到", "没有找到相关结果", "未找到相关结果")
    ):
        return []
    if parser.saw_h3_anchor:
        raise WebSearchError("llm.web_search.response_invalid")
    raise WebSearchError("llm.web_search.response_invalid")


def _bing_rss(
    query: str,
    _region: str,
    _safesearch: str,
    _time_range: str | None,
    max_results: int,
    timeout_seconds: float,
    *,
    transport: httpx.BaseTransport | None = None,
    cancelled: Any = None,
) -> list[dict[str, Any]]:
    _raise_if_cancelled(cancelled)
    try:
        with httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            headers={
                "Accept": "application/rss+xml,application/xml,text/xml",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
                "User-Agent": "YiChen-LLM-Workbench/0.1",
            },
        ) as client:
            _raise_if_cancelled(cancelled)
            with client.stream(
                "GET",
                BING_RSS_SEARCH_ENDPOINT,
                params={"q": query, "format": "rss"},
            ) as response:
                _raise_if_cancelled(cancelled)
                _raise_html_search_status(response)
                content_type = response.headers.get("content-type", "")
                if content_type and not any(
                    kind in content_type.lower()
                    for kind in (
                        "application/rss+xml",
                        "application/xml",
                        "text/xml",
                    )
                ):
                    raise WebSearchError("llm.web_search.response_invalid")
                body = _bounded_response_bytes(response, cancelled=cancelled)
    except WebSearchError:
        raise
    except httpx.TimeoutException as error:
        raise WebSearchError("llm.web_search.timeout") from error
    except httpx.RequestError as error:
        raise WebSearchError("llm.web_search.upstream_unavailable") from error
    _raise_if_cancelled(cancelled)
    try:
        root = ET.fromstring(body)
    except ET.ParseError as error:
        raise WebSearchError("llm.web_search.response_invalid") from error
    if root.tag.casefold() != "rss":
        raise WebSearchError("llm.web_search.response_invalid")
    channel = root.find("channel")
    if channel is None:
        raise WebSearchError("llm.web_search.response_invalid")
    results: list[dict[str, Any]] = []
    for item in channel.findall("item"):
        _raise_if_cancelled(cancelled)
        title = _normalized_text(item.findtext("title"), 512)
        url = _normalized_public_url(item.findtext("link"))
        if not title or url is None:
            continue
        results.append(
            {
                "title": title,
                "url": url,
                "snippet": _normalized_text(item.findtext("description"), 4096),
            }
        )
        if len(results) >= max_results:
            break
    return results


def _decode_search_html(body: bytes, content_type: str) -> str:
    candidates: list[str] = []
    match = re.search(
        r"charset\s*=\s*[\"']?([a-z0-9._-]+)",
        content_type,
        flags=re.IGNORECASE,
    )
    if match is not None:
        candidates.append(match.group(1))
    head = body[:4096].decode("ascii", errors="ignore")
    match = re.search(
        r"charset\s*=\s*[\"']?([a-z0-9._-]+)",
        head,
        flags=re.IGNORECASE,
    )
    if match is not None:
        candidates.append(match.group(1))
    candidates.extend(("utf-8", "gb18030"))
    seen: set[str] = set()
    for candidate in candidates:
        normalized = candidate.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        try:
            return body.decode(candidate)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


def _reject_baidu_abnormal_page(
    parser: _BaiduResultParser,
    body: bytes,
) -> None:
    document_text = re.sub(
        r"\s+",
        " ",
        "".join(parser.document_text),
    ).casefold()
    if any(
        marker in document_text
        for marker in (
            "百度安全验证",
            "请输入验证码",
            "访问过于频繁",
            "异常访问",
            "please verify you are human",
            "unusual traffic",
        )
    ):
        raise WebSearchError("llm.web_search.rate_limited")
    body_lower = body[:131_072].lower()
    if any(
        marker in body_lower
        for marker in (
            b"verifycaptcha",
            b'name="captcha"',
            b'id="captcha"',
            b"wappass.baidu.com/static/captcha",
        )
    ):
        raise WebSearchError("llm.web_search.rate_limited")


def _first_direct_baidu_result_url(*values: object) -> str | None:
    for value in values:
        normalized = _normalized_public_url(value)
        if normalized is not None and not _is_baidu_non_evidence_url(normalized):
            return normalized
    return None


def _first_baidu_redirect_token(*values: object) -> str | None:
    for value in values:
        token = _baidu_redirect_token(value)
        if token is not None:
            return token
    return None


def _baidu_redirect_token(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 8192:
        return None
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme or parsed.netloc:
            if (
                parsed.scheme.lower() not in {"http", "https"}
                or parsed.hostname is None
                or parsed.hostname.lower().rstrip(".")
                not in {"baidu.com", "www.baidu.com"}
                or parsed.username is not None
                or parsed.password is not None
                or parsed.port
                not in {
                    None,
                    80 if parsed.scheme.lower() == "http" else 443,
                }
            ):
                return None
        if parsed.path != "/link":
            return None
        values = [
            item
            for key, item in parse_qsl(parsed.query, keep_blank_values=False)
            if key == "url"
        ]
    except (UnicodeError, ValueError):
        return None
    if len(values) != 1:
        return None
    token = values[0]
    if not re.fullmatch(r"[A-Za-z0-9._~-]{8,2048}", token):
        return None
    return token


def _is_baidu_non_evidence_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        hostname = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return hostname in {
        "baidu.com",
        "www.baidu.com",
        "m.baidu.com",
    } and parsed.path in {
        "/link",
        "/baidu.php",
        "/s",
    }


def _resolve_baidu_redirect(
    client: httpx.Client,
    token: str,
    timeout_seconds: float,
    cancelled: Any,
    *,
    measurement_recorder: WebSearchMeasurementRecorder | None = None,
    redirect_index: int = 0,
    monotonic_clock: Callable[[], float] = time.monotonic,
) -> str | None:
    _raise_if_cancelled(cancelled)
    subcall_ref = (
        measurement_recorder.begin_page_get(
            "baidu-redirect:"
            + hashlib.sha256(token.encode("utf-8")).hexdigest(),
            redirect_index,
        )
        if measurement_recorder is not None
        else None
    )
    started = monotonic_clock()
    try:
        with client.stream(
            "GET",
            BAIDU_REDIRECT_ENDPOINT,
            params={"url": token},
            timeout=httpx.Timeout(timeout_seconds),
        ) as response:
            _raise_if_cancelled(cancelled)
            if response.status_code == 429:
                raise WebSearchError(
                    "llm.web_search.rate_limited",
                    retry_after_ms=_http_retry_after_ms(response),
                )
            if response.status_code >= 500:
                raise WebSearchError("llm.web_search.upstream_unavailable")
            target = None
            if response.status_code in {301, 302, 303, 307, 308}:
                candidate = _normalized_public_url(response.headers.get("location"))
                if candidate is not None and not _is_baidu_non_evidence_url(candidate):
                    target = candidate
    except WebSearchError as error:
        if measurement_recorder is not None and subcall_ref is not None:
            measurement_recorder.complete_page_get(
                subcall_ref,
                elapsed_ms=_duration_ms(started, monotonic_clock()),
                success=False,
                error_code=error.code,
                transfer_payload_bytes=None,
                decompressed_bytes=None,
            )
        raise
    except httpx.TimeoutException:
        if measurement_recorder is not None and subcall_ref is not None:
            measurement_recorder.complete_page_get(
                subcall_ref,
                elapsed_ms=_duration_ms(started, monotonic_clock()),
                success=False,
                error_code="llm.web_search.timeout",
                transfer_payload_bytes=None,
                decompressed_bytes=None,
            )
        raise
    except httpx.RequestError:
        if measurement_recorder is not None and subcall_ref is not None:
            measurement_recorder.complete_page_get(
                subcall_ref,
                elapsed_ms=_duration_ms(started, monotonic_clock()),
                success=False,
                error_code="llm.web_search.upstream_unavailable",
                transfer_payload_bytes=None,
                decompressed_bytes=None,
            )
        raise
    if measurement_recorder is not None and subcall_ref is not None:
        measurement_recorder.complete_page_get(
            subcall_ref,
            elapsed_ms=_duration_ms(started, monotonic_clock()),
            success=True,
            error_code=None,
            transfer_payload_bytes=int(response.num_bytes_downloaded),
            decompressed_bytes=0,
        )
    return target


def _normalize_results(
    rows: Iterable[dict[str, Any]],
    limit: int,
) -> tuple[list[WebSearchResultItem], bool]:
    results: list[WebSearchResultItem] = []
    seen: set[str] = set()
    had_extra = False
    for row in rows:
        url = _normalized_public_url(row.get("url") or row.get("href"))
        title = _normalized_text(row.get("title"), 512)
        if url is None or not title:
            continue
        deduplication_key = _deduplication_url(url)
        if deduplication_key in seen:
            continue
        seen.add(deduplication_key)
        if len(results) >= limit:
            had_extra = True
            break
        snippet = _normalized_text(
            row.get("snippet") or row.get("description") or row.get("body"),
            4096,
        )
        published_at = _normalized_text(
            row.get("published_at") or row.get("page_age"),
            128,
        )
        results.append(
            WebSearchResultItem(
                rank=len(results) + 1,
                title=title,
                url=url,
                snippet=snippet,
                published_at=published_at or None,
            )
        )
    return results, had_extra


def _normalized_text(value: object, maximum: int) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", html.unescape(value)).strip()[:maximum]


def _normalized_public_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 8192:
        return None
    try:
        parsed = urlsplit(value.strip())
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None
        hostname = parsed.hostname.lower().encode("idna").decode("ascii")
        if hostname == "localhost":
            return None
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            return None
        port = parsed.port
    except (UnicodeError, ValueError):
        return None
    rendered_host = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None and not (
        (parsed.scheme.lower() == "http" and port == 80)
        or (parsed.scheme.lower() == "https" and port == 443)
    ):
        rendered_host = f"{rendered_host}:{port}"
    query = urlencode(
        [
            (key, item)
            for key, item in parse_qsl(parsed.query, keep_blank_values=True)
            if key.lower() not in _TRACKING_QUERY_KEYS
            and not key.lower().startswith("utm_")
        ],
        doseq=True,
    )
    return urlunsplit(
        (
            parsed.scheme.lower(),
            rendered_host,
            parsed.path or "/",
            query,
            "",
        )
    )


def _deduplication_url(url: str) -> str:
    parsed = urlsplit(url)
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ""))


def _duckduckgo_time_range(value: WebSearchTimeRange | None) -> str | None:
    if value is None:
        return None
    return {
        WebSearchTimeRange.DAY: "d",
        WebSearchTimeRange.WEEK: "w",
        WebSearchTimeRange.MONTH: "m",
        WebSearchTimeRange.YEAR: "y",
    }[value]


def _brave_time_range(value: WebSearchTimeRange | None) -> str | None:
    if value is None:
        return None
    return {
        WebSearchTimeRange.DAY: "pd",
        WebSearchTimeRange.WEEK: "pw",
        WebSearchTimeRange.MONTH: "pm",
        WebSearchTimeRange.YEAR: "py",
    }[value]


def _brave_region(value: str) -> tuple[str | None, str | None]:
    country, separator, language = value.partition("-")
    if value == "wt-wt":
        return None, None
    return (
        country if len(country) == 2 and country.isalpha() else None,
        language if separator and len(language) == 2 and language.isalpha() else None,
    )


def _raise_html_search_status(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise WebSearchError(
            "llm.web_search.rate_limited",
            retry_after_ms=_http_retry_after_ms(response),
        )
    if 300 <= response.status_code < 400:
        if _is_verification_redirect(response.headers.get("location")):
            raise WebSearchError("llm.web_search.rate_limited")
        raise WebSearchError("llm.web_search.upstream_unavailable")
    if response.status_code >= 500:
        raise WebSearchError("llm.web_search.upstream_unavailable")
    if response.status_code >= 400:
        raise WebSearchError("llm.web_search.request_rejected")


def _is_verification_redirect(location: str | None) -> bool:
    if not location or len(location) > 8192:
        return False
    try:
        parsed = urlsplit(location)
        hostname = (parsed.hostname or "").casefold().rstrip(".")
    except (UnicodeError, ValueError):
        return False
    if hostname in {"verify.so.com", "wappass.baidu.com"} or hostname.startswith(
        ("verify.", "captcha.")
    ):
        return True
    target = f"{parsed.path}?{parsed.query}".casefold()
    return any(
        marker in target
        for marker in (
            "/captcha",
            "verifycaptcha",
            "/verify",
            "m=verify",
            "a=verify",
            "antispider",
            "/challenge",
            "/sorry",
            "wappass",
        )
    )


def _raise_brave_status(response: httpx.Response) -> None:
    if response.status_code in {401, 403}:
        raise WebSearchError("llm.web_search.authentication_failed")
    if response.status_code == 429:
        raise WebSearchError(
            "llm.web_search.rate_limited",
            retry_after_ms=_http_retry_after_ms(response),
        )
    if response.status_code >= 500:
        raise WebSearchError("llm.web_search.upstream_unavailable")
    if response.status_code >= 400:
        raise WebSearchError("llm.web_search.request_rejected")


def _bounded_response_bytes(
    response: httpx.Response,
    *,
    cancelled: Any = None,
) -> bytes:
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_UPSTREAM_RESPONSE_BYTES:
                raise WebSearchError("llm.web_search.response_too_large")
        except ValueError as error:
            raise WebSearchError("llm.web_search.response_invalid") from error
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        _raise_if_cancelled(cancelled)
        size += len(chunk)
        if size > MAX_UPSTREAM_RESPONSE_BYTES:
            raise WebSearchError("llm.web_search.response_too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _bounded_json_response(
    response: httpx.Response,
    *,
    cancelled: Any = None,
) -> dict[str, Any]:
    try:
        payload = json.loads(_bounded_response_bytes(response, cancelled=cancelled))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise WebSearchError("llm.web_search.response_invalid") from error
    if not isinstance(payload, dict):
        raise WebSearchError("llm.web_search.response_invalid")
    return payload


def _duckduckgo_error_code(error: Exception) -> str:
    name = type(error).__name__.lower()
    if "ratelimit" in name:
        return "llm.web_search.rate_limited"
    if "timeout" in name:
        return "llm.web_search.timeout"
    return "llm.web_search.upstream_unavailable"


def _local_provider_cooldown_seconds(code: str) -> float:
    if code in {
        "llm.web_search.rate_limited",
        "llm.web_search.backend_unavailable",
    }:
        return float(LOCAL_PROVIDER_COOLDOWN_SECONDS)
    if code in {
        "llm.web_search.timeout",
        "llm.web_search.upstream_unavailable",
    }:
        return float(LOCAL_PROVIDER_TRANSIENT_COOLDOWN_SECONDS)
    return 0.0


def _representative_local_failure(
    failures: Iterable[WebSearchError],
) -> WebSearchError:
    failures = tuple(failures)
    codes = {str(error) for error in failures}
    representative_code = "llm.web_search.upstream_unavailable"
    for candidate in (
        "llm.web_search.rate_limited",
        "llm.web_search.timeout",
        "llm.web_search.upstream_unavailable",
        "llm.web_search.backend_unavailable",
        "llm.web_search.response_invalid",
        "llm.web_search.response_too_large",
        "llm.web_search.request_rejected",
    ):
        if candidate in codes:
            representative_code = candidate
            break
    retry_hints = [
        error.retry_after_ms for error in failures if error.retry_after_ms is not None
    ]
    # A retry hint is authoritative only when every currently usable provider
    # is cooling. A query-specific failure remains immediately eligible for a
    # different query and must not inherit another provider's long cooldown.
    retry_after_ms = min(retry_hints) if len(retry_hints) == len(failures) else None
    return WebSearchError(
        representative_code,
        retry_after_ms=retry_after_ms,
    )


def _bounded_retry_after_ms(seconds: float) -> int:
    return min(
        MAX_WEB_SEARCH_RETRY_AFTER_MS,
        max(1, math.ceil(seconds * 1_000)),
    )


def _http_retry_after_ms(response: httpx.Response) -> int | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(value)
            seconds = parsed.timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return _bounded_retry_after_ms(seconds)


def _duration_ms(started: float, completed: float) -> int:
    elapsed = max(0.0, completed - started)
    if not math.isfinite(elapsed):
        return 0
    return int(elapsed * 1000)


def _validated_v2_execution_control(value: object | None):
    if value is None:
        return None
    from .v2.tools.execution_context import ToolExecutionControl

    if type(value) is not ToolExecutionControl:
        raise WebSearchError("llm.web_search.v2_dispatch_unauthorized")
    return value


def _raise_if_v2_execution_cancelled(control: object) -> None:
    from .v2.tools.execution_context import ToolExecutionCancelled

    try:
        control.raise_if_cancelled()
    except ToolExecutionCancelled as error:
        raise WebSearchError("llm.web_search.cancelled") from error


def _cancelled(value: Any) -> bool:
    if value is None:
        return False
    is_set = getattr(value, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    if callable(value):
        return bool(value())
    return bool(value)


def _raise_if_cancelled(value: Any) -> None:
    if _cancelled(value):
        raise WebSearchError("llm.web_search.cancelled")
