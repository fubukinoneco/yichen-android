"""Direct model and Sequence network search, using a bounded Android transport."""
from __future__ import annotations

import ipaddress
import json
import time
from functools import wraps
from urllib.parse import urlsplit

import httpx

from core.beichen_hub.capabilities.provider import CapabilityRegistration
from core.beichen_hub.capabilities.execution_evidence import ToolExecutionOriginKind
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.contracts import CapabilityExposureMode
from core.beichen_hub.xingshi_graph.capabilities import XingshiCapabilityProvider
from core.yichen_llm_workbench.search import (
    MAX_UPSTREAM_RESPONSE_BYTES, SO360_SEARCH_ENDPOINT, WebSearchError,
    _normalize_results, _so360_html,
)
from mobile_search_query_guidance import DEEPSEEK_QUERY_GUIDANCE


MAX_RESPONSE_BYTES = MAX_UPSTREAM_RESPONSE_BYTES
SEARCH_URL = SO360_SEARCH_ENDPOINT
SEARCH_PROVIDER = "so360_html"
HTTP_TIMEOUT_SECONDS = 60
SEARCH_FAILURE_GUIDANCE = (
    "搜索失败时说明真实原因；渠道由工作台内部设置决定，调用者不能指定或自动切换。"
    "需要配置时请用户在搜索渠道设置中操作，不要在对话中索要 Key。"
)


class _ObservedTransport(httpx.BaseTransport):
    def __init__(self, inner, observation):
        self.inner, self.observation = inner, observation

    def handle_request(self, request):
        try:
            response = self.inner.handle_request(request)
            self.observation["http_status"] = response.status_code
            if 300 <= response.status_code < 400:
                target = urlsplit(response.headers.get("location", ""))
                self.observation["redirect_host"] = (target.hostname or "relative")[:160]
                if (target.hostname or "").lower().rstrip(".") == "qcaptcha.so.com":
                    self.observation["failure_kind"] = "provider_challenge"
                    response.close()
                    raise WebSearchError("llm.web_search.rate_limited")
            return response
        except httpx.RequestError as error:
            self.observation["transport_error"] = type(error).__name__
            # Only exception class names, never the query-bearing URL or payload.
            cause = error.__cause__
            self.observation["transport_cause"] = type(cause).__name__ if cause else None
            raise

    def close(self):
        self.inner.close()


def install_search_metadata():
    from core.beichen_hub.capabilities import packages, registry
    # Original prompt projection uses this explicit bootstrap allowlist, not just metadata.
    packages.D0_CAPABILITY_IDS = packages.D0_CAPABILITY_IDS | {"xsy.network.search"}
    if getattr(registry.metadata_for_capability, "android_direct_search", False):
        return
    original = registry.metadata_for_capability
    @wraps(original)
    def metadata(definition):
        result = original(definition)
        if definition.capability_id == "xsy.network.search":
            result = {**result, "exposure_mode": CapabilityExposureMode.DISCOVERABLE,
                      "foundational": True, "prerequisite_kind": None}
        return result
    metadata.android_direct_search = True
    registry.metadata_for_capability = metadata


def _public_url(value):
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in {"https", "http"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or len(value) > 4096 or any(ord(c) < 32 for c in value)):
            return None
        hostname = parsed.hostname.lower()
        if hostname == "localhost" or "." not in hostname or hostname.endswith((".local", ".localhost")):
            return None
        try:
            if not ipaddress.ip_address(hostname).is_global:
                return None
        except ValueError:
            pass
        return value
    except ValueError:
        return None


class AndroidSearchTransport:
    """One original desktop fetch/parser; no supplier fallback or browser state."""
    def __init__(self, *, transport=None, cancelled=None, observation=None):
        self.transport, self.cancelled = transport, cancelled
        self.observation = observation if observation is not None else {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def text(self, query, *, region="wt-wt", safesearch="moderate", max_results=5):
        if (not isinstance(query, str) or not query.strip() or len(query) > 512
                or any(ord(c) < 32 for c in query) or type(max_results) is not int
                or not 1 <= max_results <= 10 or region != "wt-wt" or safesearch != "moderate"):
            raise ValueError("mobile.network.search_arguments_invalid")
        # These legacy arguments validate callers, not supplier-side filters.
        rows = _so360_html(query, region, safesearch, None, max_results, HTTP_TIMEOUT_SECONDS,
            transport=_ObservedTransport(self.transport or httpx.HTTPTransport(retries=0, trust_env=False), self.observation),
            cancelled=self.cancelled)
        normalized, _ = _normalize_results(rows, max_results)
        return [{"title": row.title, "href": row.url, "body": row.snippet}
            for row in normalized if _public_url(row.url) is not None]


def _search_result(arguments, context, diagnostic=None, search_service=None):
    query, limit = str(arguments["query"]), min(int(arguments.get("limit", 5)), 10)
    error_code = None
    observation = {"run_id": str(context.run_id), "query_chars": len(query)}
    started = time.monotonic()
    provider = SEARCH_PROVIDER
    try:
        if search_service is not None:
            reply = search_service(query, limit=limit, cancelled=context.is_cancelled)
            provider = reply["provider"]
            results = [row for row in reply["results"] if _public_url(row.get("href")) is not None]
        else:
            with AndroidSearchTransport(cancelled=context.is_cancelled, observation=observation) as search:
                results = search.text(query, max_results=limit)
    except WebSearchError as error:
        results, error_code = [], error.code
    observation.update(error_code=error_code, result_count=len(results),
        duration_ms=int((time.monotonic() - started) * 1000))
    if diagnostic is not None:
        try:
            diagnostic(json.dumps(observation))
        except Exception:
            pass
    warning = "" if results else (
        "The search provider requires verification or is rate limiting requests. Stop repeated searches; changing keywords is not a remedy. No verification bypass or supplier fallback was attempted."
        if error_code == "llm.web_search.rate_limited" else
        "The configured search source returned no usable results; no supplier fallback was attempted.")
    if not results:
        warning += " " + SEARCH_FAILURE_GUIDANCE
    return {"success": bool(results), "query": query,
        "search_source": provider if results else "unavailable",
        "is_mock": False, "warning": warning,
        "error_code": error_code, "configured_provider": provider if search_service is None or not error_code else "workbench_setting",
        "network_diagnostic": observation,
        "result_count": len(results), "top_5": results[:5], "_full_results": results}


class _SearchHandler:
    def __init__(self, host, handler, diagnostic=None, search_service=None):
        self.host, self.original = host, handler
        self.diagnostic = diagnostic
        self.search_service = search_service

    def execute(self, arguments, context):
        binding = context.caller_binding
        if binding is None and callable(getattr(context, "execution_caller_binding", None)):
            binding = context.execution_caller_binding()
        if (binding is None or binding.origin_kind not in {
                ToolExecutionOriginKind.MODEL, ToolExecutionOriginKind.ABILITY_PROTOCOL}
                or binding.run_id != context.run_id or binding.invocation_id != context.invocation_id
                or (binding.origin_kind == ToolExecutionOriginKind.ABILITY_PROTOCOL and (
                    not binding.parent_operation_id or not binding.protocol_invocation_id or not binding.protocol_node_id))):
            raise HubRuntimeError("mobile.network.caller_required", "Search requires an admitted model or Sequence tool call.")
        host = self.host
        with host.identity.authenticated_operation():
            record = host.trusted_run(str(context.run_id), read_only=True)
            if (context.current_execution_id is None or record.root_event != context.root_event
                    or record.state.status.value != "running" or context.is_cancelled()):
                raise HubRuntimeError("mobile.network.run_binding_invalid", "Search requires an active authenticated Run.")
        # Do not retain identity/SQLite locks during the external network wait.
        result = _search_result(arguments, context, self.diagnostic, self.search_service)
        with host.identity.authenticated_operation():
            record = host.trusted_run(str(context.run_id), read_only=True)
            if (record.root_event != context.root_event or record.state.status.value != "running"
                    or context.is_cancelled()):
                raise HubRuntimeError("mobile.network.result_revoked", "The search result belongs to a revoked Run.")
        return {**result, "route": "search_succeeded" if result.get("success") is True else "search_failed"}


class MobileNetworkSearchProvider:
    provider_id = "android_original_network_search"

    def __init__(self, host, diagnostic=None, search_service=None):
        install_search_metadata()
        self.host = host
        self.diagnostic = diagnostic
        self.search_service = search_service

    def load(self):
        source = next(item for item in XingshiCapabilityProvider(None).load()
            if item.definition.capability_id == "xsy.network.search")
        definition = source.definition.model_copy(update={"timeout_seconds": 120.0, "description":
            "联网搜索／网页搜索／搜索网络资料。直接调用 xsy_network_search，参数为 query（关键词，必填）"
            "和 limit（1到10，默认5），例如 {\"query\":\"安卓14官方文档\",\"limit\":5}。"
            + DEEPSEEK_QUERY_GUIDANCE +
            "无需创建或执行能力。搜索引擎由工作台内部设置决定，返回标题、链接、摘要及真实失败；"
            "仅外发本次查询词，不自动抓取正文。"
            "遇 rate_limited 是搜索服务要求验证或限流，不是手机没联网；停止反复换词查询，向用户说明，不伪造链接或正文。"
            + SEARCH_FAILURE_GUIDANCE})
        return (CapabilityRegistration(definition=definition,
            handler=_SearchHandler(self.host, source.handler, self.diagnostic, self.search_service)),)
