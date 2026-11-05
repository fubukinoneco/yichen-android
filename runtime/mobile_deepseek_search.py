"""Bounded official Search API transport; never a chat/model request."""
from __future__ import annotations

import json
import ssl
import time

import certifi
import httpx

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()
from core.yichen_llm_workbench.search import WebSearchError


SEARCH_ENDPOINT = "https://api.deepseek.com/v1/tools/search"
MAX_RESPONSE_BYTES = 512 * 1024
TIMEOUT_SECONDS = 30
_HTTP_ERRORS = {
    400: "arguments_invalid", 401: "credential_invalid", 402: "balance_insufficient",
    403: "access_denied", 408: "timeout", 413: "request_too_large", 429: "rate_limited",
}


def search(query, *, limit, key, cancelled=lambda: False, transport=None):
    """Return provider-neutral rows. No cookies, redirects, retries or fallback."""
    if (not isinstance(query, str) or not query.strip() or len(query) > 128
            or any(ord(c) < 32 for c in query) or type(limit) is not int or not 1 <= limit <= 10):
        raise WebSearchError("llm.web_search.arguments_invalid")
    if not isinstance(key, str) or not key or len(key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise WebSearchError("llm.web_search.credential_invalid")
    deadline = time.monotonic() + TIMEOUT_SECONDS

    def checkpoint():
        if cancelled():
            raise WebSearchError("llm.web_search.cancelled")
        if time.monotonic() >= deadline:
            raise WebSearchError("llm.web_search.timeout")

    checkpoint()
    try:
        if transport is None:
            # Android uses the packaged CA bundle; never honor SSLKEYLOGFILE.
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.check_hostname = True
            tls.verify_mode = ssl.CERT_REQUIRED
            tls.load_verify_locations(cafile=certifi.where())
            transport = httpx.HTTPTransport(verify=tls, trust_env=False, retries=0)
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False,
                          timeout=TIMEOUT_SECONDS) as client:
            with client.stream("POST", SEARCH_ENDPOINT,
                    headers={"Authorization": "Bearer " + key, "Accept": "application/json",
                             "Accept-Encoding": "identity"},
                    json={"query": query, "count": limit, "need_content": False}) as response:
                checkpoint()
                if response.status_code != 200:
                    reason = _HTTP_ERRORS.get(response.status_code, "upstream_unavailable")
                    raise WebSearchError("llm.web_search." + reason)
                if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                    raise WebSearchError("llm.web_search.response_invalid")
                # Compressed responses are rejected before any decompressor is invoked.
                if response.headers.get("content-encoding", "identity").strip().lower() not in {"", "identity"}:
                    raise WebSearchError("llm.web_search.response_invalid")
                data = bytearray()
                for chunk in response.iter_raw():
                    checkpoint()
                    if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise WebSearchError("llm.web_search.response_too_large")
                    data.extend(chunk)
        checkpoint()
        value = json.loads(data)
        rows = value.get("results") if isinstance(value, dict) else None
        if not isinstance(rows, list) or len(rows) > 50:
            raise WebSearchError("llm.web_search.response_invalid")
        result = []
        for row in rows[:limit]:
            if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in ("title", "url", "snippet", "summary")):
                raise WebSearchError("llm.web_search.response_invalid")
            from mobile_network_search import _public_url
            if len(row["url"]) > 8192 or _public_url(row["url"]) is None:
                continue
            result.append({"title": row["title"][:512], "href": row["url"],
                           "body": (row["summary"] or row["snippet"])[:2000]})
        return result
    except httpx.TimeoutException:
        raise WebSearchError("llm.web_search.timeout") from None
    except httpx.RequestError:
        raise WebSearchError("llm.web_search.upstream_unavailable") from None
    except (ValueError, UnicodeError, RecursionError):
        raise WebSearchError("llm.web_search.response_invalid") from None
