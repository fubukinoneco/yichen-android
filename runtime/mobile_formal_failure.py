"""Read-only, exact-ticket failure evidence without provider text or credentials."""
from core.beichen_hub import errors
from core.beichen_hub.xingshi_graph.formal_failure_diagnostics import (
    XingshiFormalFailureDiagnosticRequest, project_formal_failure_diagnostic,
)


# The older formal diagnostic whitelist omits real Runner codes, including
# CONTEXT-LIMIT-EXCEEDED. Admit only constants from the pinned Hub contract.
HUB_FAILURE_CODES = frozenset(value for name, value in vars(errors).items()
    if name.startswith("HUB_") and isinstance(value, str) and value.startswith("HUB-"))


def failure_projection(host, scope, checkpoint):
    if not checkpoint.get("failure_code") or not checkpoint.get("ticket"):
        return {}
    try:
        request = XingshiFormalFailureDiagnosticRequest(job_ref=checkpoint["ticket"],
            workspace_id=scope.workspace_id, actor_id=scope.person_id)
        record = host.app.runtime_state.run_repository.get(request.job_ref.beichen_run_id)
        diagnostic = project_formal_failure_diagnostic(record, request)
    except Exception:
        # Diagnostic reads cannot mutate or invalidate the authoritative task
        # state. A missing/mismatched record is explicit, never guessed evidence.
        return {"failure_detail_source": "unavailable"}
    result = {"failure_detail_source": diagnostic.detail_source,
        "failure_beichen_status": diagnostic.beichen_status}
    if record.state.failure_code in HUB_FAILURE_CODES:
        result["failure_outer_code"] = record.state.failure_code
    terminal = diagnostic.typed_terminal
    if terminal is not None:
        for key in ("error_code", "error_module", "timeout_subtype", "llm_error_retryable"):
            value = getattr(terminal, key, None)
            if value is not None:
                result["failure_model_" + key] = value
    elif diagnostic.legacy_terminal_error_code is not None:
        result["failure_model_error_code"] = diagnostic.legacy_terminal_error_code
    return result
