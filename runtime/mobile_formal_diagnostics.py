"""Bounded formal metadata, delivered directly to the native diagnostic file.

No database, source, prompt, permission or task state is read or changed here.
Detailed observation is opt-in for the xingshi_cloud scope. A failed native
delivery never creates a second Android stdout/logcat copy.
"""
from __future__ import annotations

import json
import re
import time
import threading
from collections import OrderedDict
from collections.abc import Mapping
from functools import wraps
from types import MethodType


PREFIX = "YICHEN_FORMAL_DIAGNOSTIC "
XINGSHI_SCOPE = "xingshi_cloud"
PHASES = frozenset({
    "observe.begin", "observe.end", "tools.begin", "tools.end", "resolve.begin",
    "freeze.begin", "freeze.end", "projection.begin", "projection.end",
    "budget.reject", "budget.ready", "provider_preview.begin", "provider_preview.end",
    "model.begin", "model.end", "model.failed", "model.output", "presentation.begin", "presentation.end",
    "runner.failed", "status.begin", "status.end", "status.failed",
    "source_proof.begin", "source_proof.end", "model_poll.begin", "model_poll.end", "tool.result",
    "source.repeat_deferred", "tool.admitted", "tool.rejected",
    "diagnostics.ready", "diagnostics.registry_evicted", "prepare.failed",
    "wire.worker.begin", "wire.worker.end", "wire.worker.failed", "wire.input",
    "wire.queue.wait", "wire.queue.acquired", "wire.transport.enter",
    "wire.response.first", "wire.stream.progress", "wire.response.end",
    "wire.failed", "wire.output", "wire.observer.failed",
    "step.completed", "step.failed", "step.settlement_failed", "task.completed",
})
IDENTIFIERS = {"run_id": r"run_[0-9a-f]{32}", "invocation_id": r"inv_[0-9a-f]{32}",
    "formal_run_id": r"manual_run_[0-9a-f]{32}|scheduled_run_[0-9a-f]{32}",
    "job_id": r"xjob_[0-9a-f]{32}", "request_id": r"[0-9a-f]{32}",
    "tool_call_id": r"call_[0-9a-f]{32}"}
CODES = frozenset({"step_id", "failure_code", "reject_point", "outcome", "read_kind",
    "observation_kind", "wire_protocol", "finish_reason", "exception_type", "timeout_subtype",
    "error_code", "error_module", "result_branch", "validation_error_type", "validation_field", "task_kind"})
COUNTS = frozenset({"duration_ms", "model_invocation_count", "tool_call_count",
    "pending_tool_result_count", "estimated_request_tokens", "assembly_request_tokens",
    "provider_input_tokens", "provider_input_bytes", "input_budget_tokens", "input_limit_tokens",
    "remaining_input_tokens", "reserved_output_tokens", "fixed_tokens", "transcript_tokens",
    "prior_message_count", "continuation_message_count", "tool_schema_count",
    "presented_unit_count", "processed_unit_count", "active_group_count", "pending_group_count",
    "retired_group_count", "required_unit_count", "material_page_count", "record_group_count",
    "last_ledger_write_unix_ms", "run_count", "job_revision", "checkpoint_revision",
    "text_bytes", "reasoning_bytes", "output_tool_call_count", "wire_call_index", "queue_wait_ms",
    "response_chunk_count", "response_bytes", "request_message_count", "system_message_count",
    "user_message_count", "assistant_message_count", "tool_message_count", "request_text_bytes",
    "request_reasoning_bytes", "request_tool_call_count", "request_argument_bytes",
    "request_argument_key_count", "request_argument_scalar_count", "request_argument_array_count",
    "request_argument_object_count", "usage_input_tokens", "usage_output_tokens",
    "usage_total_tokens", "usage_reasoning_tokens", "tool_argument_bytes", "tool_argument_key_count",
    "tool_argument_scalar_count", "tool_argument_array_count", "tool_argument_object_count", "http_status_code",
    "result_bytes", "catalog_generation", "runtime_generation", "validation_error_count", "completed_steps", "total_steps"})
FLAGS = frozenset({"checkpoint_present", "ledger_cleared", "provider_input_compacted",
    "output_schema_valid", "output_actionable", "output_truncated", "streaming", "first_byte_observed",
    "stream_terminal_seen", "usage_present", "response_empty", "response_error_present",
    "argument_shape_truncated", "input_bytes_estimated", "response_bytes_estimated"})
FINGERPRINTS = frozenset({"input_fingerprint", "output_fingerprint", "tool_arguments_fingerprint"})
TOOL_NAMES = frozenset({"xsy_ledger_write", "xsy_ledger_query", "xsy_ledger_clear",
    "xingshi_formal_context", "xingshi_formal_source", "xingshi_formal_cognition",
    "xingshi_formal_stage", "xingshi_formal_review",
    "xingshi_formal_finish", "xingshi_formal_reflection", "xingshi_query", "xingshi_get_record", "xingshi_get_cognition",
    "xingshi_audit_cognition", "beichen_describe_capability", "xingshi_query_business",
    "xingshi_get_business", "xingshi_mutate_business"})
NORMAL_FAILURE_PHASES = frozenset({"budget.reject", "model.failed", "runner.failed",
    "status.failed", "wire.failed", "wire.worker.failed", "tool.rejected", "prepare.failed", "step.failed", "step.settlement_failed"})
NORMAL_SUMMARY_PHASES = frozenset({"step.completed", "task.completed"})
NORMAL_FIELDS = frozenset(IDENTIFIERS) | frozenset({"step_id", "failure_code", "error_code",
    "error_module", "exception_type", "timeout_subtype", "outcome", "tool_name", "capability_id",
    "http_status_code", "reject_point", "task_kind", "completed_steps", "total_steps"})
_FAILED_OUTCOMES = frozenset({"failed", "denied", "timed_out", "cancelled", "uncertain", "rejected"})
_RESULT_BRANCHES = frozenset({"success", "succeeded", "failed", "applied", "duplicate", "no_effect",
    "validation_failed", "rejected", "conflict", "not_found", "ready", "queued", "pending",
    "waiting", "completed", "committed", "skipped", "cancelled", "denied", "uncertain"})
_CAPABILITY = re.compile(r"beichen\.xingshi\.[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")

_lock = threading.Lock()
_sink = None
_enabled_probe = None
_detail_enabled = False
_sequence = 0
_delivery_failures = 0
_requests = OrderedDict()
_install_lock = threading.Lock()


def configure_sink(sink, *, enabled=None):
    global _sink, _enabled_probe
    with _lock:
        _sink = sink if callable(sink) else None
        _enabled_probe = enabled if callable(enabled) else None
    if callable(sink):
        emit_formal_diagnostic("diagnostics.ready")


def xingshi_detail_debug_enabled():
    """Only a lightweight native preference read, never an owner/status query."""
    try:
        probe = _enabled_probe
        return probe() is True if probe is not None else _detail_enabled is True
    except Exception:
        return False


def _normal_failure(phase, fields):
    return phase in NORMAL_FAILURE_PHASES or (phase == "tool.result" and (
        fields.get("outcome") in _FAILED_OUTCOMES or fields.get("failure_code") is not None))


def register_request(request_id, run_id, invocation_id, formal_run_id, job_id, step_id):
    if not xingshi_detail_debug_enabled():
        return False
    fields = dict(request_id=request_id, run_id=run_id, invocation_id=invocation_id,
                  formal_run_id=formal_run_id, job_id=job_id, step_id=step_id)
    if not all(isinstance(fields[key], str) and re.fullmatch(IDENTIFIERS[key], fields[key])
               for key in ("request_id", "run_id", "invocation_id", "formal_run_id", "job_id")):
        return False
    if not isinstance(step_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,100}", step_id):
        return False
    evicted = None
    with _lock:
        if request_id in _requests:
            return _requests[request_id] == fields
        if len(_requests) >= 128:
            _, evicted = _requests.popitem(last=False)
        _requests[request_id] = fields
    if evicted:
        emit_formal_diagnostic("diagnostics.registry_evicted", **evicted)
    return True


def lookup_request(request_id):
    with _lock:
        value = _requests.get(request_id)
        return dict(value) if value is not None else None


def unregister_request(request_id):
    with _lock:
        _requests.pop(request_id, None)


def register_runner_request(runner, context, request, invocation_id):
    if not xingshi_detail_debug_enabled():
        return
    try:
        source = context.root_event.source
        metadata = source.metadata
        if (getattr(runner, "_mobile_formal_context_owner", None) is None
                or source.adapter != "xingshi_formal"
                or metadata.get("context_policy") != "formal_input_only"
                or metadata.get("tool_policy") != "formal_long_task"):
            return
        register_request(request.request_id, str(context.run_state.run_id), str(invocation_id),
            metadata.get("formal_run_id"), metadata.get("formal_job_id"), metadata.get("formal_step_id"))
    except Exception:
        pass


def emit_formal_diagnostic(phase, **fields):
    global _sequence, _delivery_failures
    started = time.monotonic()
    try:
        if phase not in PHASES:
            return started
        detailed = xingshi_detail_debug_enabled()
        if not detailed and phase not in NORMAL_SUMMARY_PHASES and not _normal_failure(phase, fields):
            return started
        safe = {"event": "formal.diagnostic", "phase": phase, "schema_version": 1}
        for key, value in fields.items():
            if not detailed and key not in NORMAL_FIELDS:
                continue
            if key in IDENTIFIERS and isinstance(value, str) and re.fullmatch(IDENTIFIERS[key], value):
                safe[key] = value
            elif key in CODES and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,100}", value):
                safe[key] = value
            elif key in COUNTS and type(value) is int and 0 <= value <= 2**63 - 1:
                safe[key] = value
            elif key in FLAGS and type(value) is bool:
                safe[key] = value
            elif key == "tool_name" and isinstance(value, str) and value in TOOL_NAMES:
                safe[key] = value
            elif key == "capability_id" and isinstance(value, str) and _CAPABILITY.fullmatch(value):
                safe[key] = value
            elif key in FINGERPRINTS and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
                safe[key] = value
        with _lock:
            sink = _sink
            if sink is not None:
                _sequence += 1
                safe.update(diagnostic_sequence=_sequence, diagnostic_delivery_failures=_delivery_failures,
                            observed_at_unix_ms=int(time.time() * 1000))
        encoded = json.dumps(safe, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        if len(encoded) <= 3000:
            delivered = False
            if sink is not None:
                try:
                    delivered = bool(sink(encoded))
                except Exception:
                    pass
                if not delivered:
                    with _lock:
                        _delivery_failures += 1
            if not delivered and sink is None:
                print(PREFIX + encoded, flush=True)
        elif sink is not None:
            with _lock:
                _delivery_failures += 1
    except Exception:
        pass
    return started


def elapsed_ms(started):
    return max(0, int((time.monotonic() - started) * 1000))


def runner_formal_diagnostic(runner, context, session, phase, invocation_id=None, **fields):
    started = time.monotonic()
    try:
        detailed = xingshi_detail_debug_enabled()
        if not detailed and not _normal_failure(phase, fields):
            return started
        owner = getattr(runner, "_mobile_formal_context_owner", None)
        source = context.root_event.source
        metadata = source.metadata
        if (owner is None or source.adapter != "xingshi_formal"
                or metadata.get("context_policy") != "formal_input_only"
                or metadata.get("tool_policy") != "formal_long_task"):
            return started
        run_id = str(context.run_state.run_id)
        counters = owner.diagnostic_snapshot(run_id) if detailed else {}
        return emit_formal_diagnostic(phase, **{
            **counters, "run_id": run_id, "invocation_id": str(invocation_id) if invocation_id else None,
            "formal_run_id": metadata.get("formal_run_id"), "job_id": metadata.get("formal_job_id"),
            "step_id": metadata.get("formal_step_id"),
            "model_invocation_count": session.model_invocation_count,
            "tool_call_count": session.tool_call_count,
            "pending_tool_result_count": len(session.pending_tool_result_deliveries), **fields,
        })
    except Exception:
        return started


def runner_tool_diagnostic(runner, context, session, phase, tool, *, result=None,
                           invocation_id=None, failure_code=None, reject_point=None, outcome=None):
    """Observe typed admission/results, not arguments or provider-controlled prose."""
    started = time.monotonic()
    try:
        if phase not in {"tool.admitted", "tool.rejected", "tool.result"}:
            return started
        target = result if result is not None else tool
        status = getattr(target, "status", None)
        outcome = outcome or (status.value if hasattr(status, "value") else status)
        failure_code = failure_code or getattr(target, "error_code", None)
        fields = {"outcome": outcome, "failure_code": failure_code}
        detailed = xingshi_detail_debug_enabled()
        if not detailed and not _normal_failure(phase, fields):
            return started
        name = getattr(tool, "tool_name", None) or getattr(tool, "llm_name", None)
        capability = getattr(tool, "capability_id", None) or getattr(target, "capability_id", None)
        source = context.root_event.source
        metadata = source.metadata
        formal = (source.adapter == "xingshi_formal" and metadata.get("tool_policy") == "formal_long_task")
        if not formal and name not in TOOL_NAMES and not (
                isinstance(capability, str) and _CAPABILITY.fullmatch(capability)):
            return started
        run_state = getattr(context, "run_state", None)
        fields.update(run_id=str(getattr(run_state, "run_id", None) or getattr(context, "run_id", None)),
            invocation_id=str(invocation_id or getattr(target, "invocation_id", None)),
            tool_call_id=str(getattr(target, "tool_call_id", None) or getattr(tool, "tool_call_id", None)),
            tool_name=name, capability_id=capability, reject_point=reject_point)
        if formal:
            fields.update(formal_run_id=metadata.get("formal_run_id"), job_id=metadata.get("formal_job_id"),
                step_id=metadata.get("formal_step_id"))
        if detailed:
            fields.update(result_bytes=getattr(target, "result_bytes", None),
                catalog_generation=getattr(target, "catalog_generation", None),
                runtime_generation=getattr(tool, "runtime_generation", None))
            output = getattr(target, "output", None)
            if isinstance(output, Mapping):
                for key in ("disposition", "status", "state"):
                    branch = output.get(key)
                    if isinstance(branch, str) and branch in _RESULT_BRANCHES:
                        fields["result_branch"] = branch
                        break
        return emit_formal_diagnostic(phase, **fields)
    except Exception:
        return started


def _tool_rejection_point(result):
    from core.beichen_hub.errors import (HUB_CAPABILITY_ARGUMENTS_INVALID,
        HUB_CAPABILITY_CATALOG_MISMATCH, HUB_CAPABILITY_CATALOG_STALE)
    code = getattr(result, "error_code", None)
    if code == HUB_CAPABILITY_ARGUMENTS_INVALID:
        return "input_schema"
    if code in {HUB_CAPABILITY_CATALOG_MISMATCH, HUB_CAPABILITY_CATALOG_STALE}:
        return "catalog"
    status = getattr(result, "status", None)
    status = status.value if hasattr(status, "value") else status
    return "authority" if status == "denied" else "confirmation" if status == "confirmation_required" else None


def install_xingshi_tool_diagnostics(runner):
    """Instance-only observers of existing executor admission and typed deliveries."""
    try:
        with _install_lock:
            if getattr(runner, "_mobile_xingshi_tool_diagnostics_installed", False):
                return True
            append = runner._append_tool_results
            executor = runner._capability_executor
            run_handler = executor._run_handler
            if not callable(append) or not callable(run_handler):
                return False

            @wraps(append)
            def observed_append(_self, context, lease, session, calls, results, *, count_failures=False):
                value = append(context, lease, session, calls, results, count_failures=count_failures)
                try:
                    for call, result in zip(calls, results):
                        status = getattr(result, "status", None)
                        status = status.value if hasattr(status, "value") else status
                        if not xingshi_detail_debug_enabled() and status == "succeeded" and getattr(result, "error_code", None) is None:
                            continue
                        point = _tool_rejection_point(result)
                        runner_tool_diagnostic(runner, context, session,
                            "tool.rejected" if point is not None else "tool.result", call,
                            result=result, reject_point=point)
                except Exception:
                    pass
                return value

            @wraps(run_handler)
            def observed_handler(_self, request, registration, context):
                try:
                    runner_tool_diagnostic(runner, context, None, "tool.admitted", request,
                        outcome="admitted", reject_point="capability_policy_passed")
                except Exception:
                    pass
                return run_handler(request, registration, context)

            runner._append_tool_results = MethodType(observed_append, runner)
            if not getattr(executor, "_mobile_xingshi_tool_diagnostics_installed", False):
                executor._run_handler = MethodType(observed_handler, executor)
                executor._mobile_xingshi_tool_diagnostics_installed = True
            runner._mobile_xingshi_tool_diagnostics_installed = True
            return True
    except Exception:
        return False
