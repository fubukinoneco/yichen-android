"""Content-free failure projections from already authorized Workbench evidence."""
from __future__ import annotations

import json
import re

from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.sidecar_protocol import SidecarHostGatewayError
from core.yichen_llm_workbench.v2.provider_runtime import _RUNTIME_TERMINAL_DIAGNOSTIC_CODES
from xingshi_contracts import XingshiError


_CODE = re.compile(r"^(?:beichen|mobile|xingshi|yichen|llm)\.[a-z0-9_.-]{1,145}$")
_SIDECAR_CODES = frozenset({"sidecar.host_request_timed_out"})
_XINGSHI_DETAILS = frozenset({
    "xingshi.sqlite.closed_or_nested_transaction",
    "xingshi.sqlite.schema_version_unsupported",
    "mobile.memory.m01_evidence_integrity_failed",
})
_PROVIDER_CODES = _RUNTIME_TERMINAL_DIAGNOSTIC_CODES | frozenset({
    "llm.provider_output_budget_unbound", "llm.provider_output_budget_invalid",
    "llm.provider_output_budget_unsupported", "llm.provider_credentials_changed",
    "llm.channel_queue_scope_mismatch", "llm.channel_queue_cancelled",
    "llm.channel_queue_timeout", "llm.channel_queue_closed", "llm.channel_queue_full",
})


def feedback_error_code(error):
    if isinstance(error, XingshiError):
        detail = error.args[0] if len(error.args) == 1 else None
        return detail if isinstance(detail, str) and detail in _XINGSHI_DETAILS else error.code
    if isinstance(error, (SidecarHostGatewayError, HubRuntimeError)):
        code = error.code
        if isinstance(code, str) and (_CODE.fullmatch(code)
                or isinstance(error, SidecarHostGatewayError) and code in _SIDECAR_CODES):
            return code
    return type(error).__name__


def transcript_failure_diagnostics(result):
    """Never parse provider bodies or infer a cause from a free-text message."""
    diagnostics = []
    for event in result.get("events", ())[:64]:
        if not isinstance(event, dict) or event.get("status") != "model_response":
            continue
        summary = event.get("summary")
        if not isinstance(summary, str) or len(summary) > 8192 or event.get("summary_truncated"):
            continue
        try:
            payload = json.loads(summary)
        except (ValueError, RecursionError):
            continue
        if not isinstance(payload, dict):
            continue
        error = payload.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        status = payload.get("status_code")
        http_failure = type(status) is int and 400 <= status <= 599
        if not isinstance(code, str) or code not in _PROVIDER_CODES:
            code = "mobile.workbench.provider_http_" + str(status) if http_failure else None
        if code is not None:
            item = {"phase": "workbench.model_response", "error_code": code}
            if type(status) is int and 100 <= status <= 599:
                item["status"] = "http_" + str(status)
            diagnostics.append(item)
    return diagnostics
