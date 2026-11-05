"""Bounded, non-authoritative diagnostics from one already computed inventory."""
from .contracts import MobileWorkspaceError


ACTIVATION_REASON_CODES = frozenset({
    "accepted_ack_pending", "accepted_run_binding_invalid", "accepted_run_missing",
    "agent_feedback_pending", "agent_feedback_unverifiable", "agent_producer_pending",
    "capability_producer_unverifiable", "interaction_pending", "inventory_cancelled",
    "inventory_capacity_exceeded", "inventory_changed", "inventory_deadline_exceeded",
    "inventory_fence_busy", "inventory_owner_unverifiable", "inventory_payload_corrupt",
    "inventory_resource_exhausted", "inventory_schema_unverifiable", "inventory_source_unverifiable",
    "inventory_sql_unverifiable", "inventory_sqlite_initialization_unverifiable", "inventory_storage_missing", "inventory_storage_unverifiable",
    "inventory_temp_storage_unverifiable", "inventory_unverifiable", "late_producer_unverifiable",
    "inventory_temp_context_unverifiable", "inventory_temp_cache_path_unverifiable",
    "inventory_temp_uid_unverifiable", "inventory_temp_cache_stat_unverifiable",
    "inventory_temp_cache_kind_unverifiable", "inventory_temp_cache_owner_unverifiable",
    "inventory_temp_spill_create_unverifiable", "inventory_temp_spill_stat_unverifiable",
    "inventory_temp_spill_kind_unverifiable", "inventory_temp_spill_owner_unverifiable",
    "inventory_temp_spill_mode_unverifiable", "inventory_temp_spill_canonical_unverifiable",
    "inventory_temp_environment_unverifiable", "inventory_temp_spill_identity_unverifiable",
    "inventory_temp_spill_setgid_unverifiable",
    "legacy_peer_binding_changed", "logical_child_work_pending", "logical_thread_outbox_pending",
    "logical_thread_pending", "orphan_core_admission", "orphan_response", "outbound_intent_pending",
    "outbox_dead_letter", "outbox_delivery_unverifiable", "outbox_history_missing", "outbox_leased",
    "outbox_pending", "outbox_publication_uncertain", "physical_producer_pending", "related_run_missing",
    "response_claim_pending", "run_lease_active", "run_not_terminal", "run_quarantined",
    "scheduled_producer_pending", "terminal_response_pending", "tool_execution_pending",
    "tool_execution_requires_review", "unaccepted_admission", "workbench_abandoned_requires_review",
    "workbench_binding_unverifiable", "workbench_feedback_pending", "workbench_feedback_unverifiable",
    "workbench_inventory_unverifiable", "workbench_settlement_unverifiable",
})
ACTIVATION_COUNT_NAMES = frozenset({
    "admissions", "unaccepted_admissions", "ack_debt", "response_claims", "related_runs", "responses",
    "tool_executions", "agent_tasks", "workbench_bindings", "workbench_abandoned", "scanned_rows",
    "decoded_work_bytes", "compressed_work_bytes", "cache_peak_entries", "cache_peak_bytes",
    "active_candidates", "proof_retained_bytes", "scan_elapsed_milliseconds", "history_milliseconds",
    "closure_consume_milliseconds", "scan_attempts", "closure_executions", "payload_check_calls",
    "original_codec_decode_calls", "bounded_zlib_preflight_calls", "original_zlib_decode_calls",
    "history_payload_check_calls", "history_zlib_preflight_calls", "history_original_zlib_decode_calls",
    "seed_udf_calls", "handoff_udf_calls", "workbench_owner_decode_calls", "record_point_reads",
    "event_point_reads", "root_index_reads", "root_canonical_encode_calls",
})
MAX_ACTIVATION_DIAGNOSTIC_COUNT = 2**53 - 1
_REPORT_FIELDS = frozenset({"local_clear", "blocked", "activation_ready", "host_gate_required", "reasons", "counts"})


def _safe_inventory(report):
    if (type(report) is not dict or len(report) != len(_REPORT_FIELDS)
            or any(type(name) is not str for name in report) or set(report) != _REPORT_FIELDS
            or report["local_clear"] is not False or report["blocked"] is not True
            or report["activation_ready"] is not False or report["host_gate_required"] is not True):
        return None
    reasons, counts = report["reasons"], report["counts"]
    if (type(reasons) is not list or not 1 <= len(reasons) <= len(ACTIVATION_REASON_CODES)
            or any(type(code) is not str or code not in ACTIVATION_REASON_CODES for code in reasons)
            or len(set(reasons)) != len(reasons) or type(counts) is not dict
            or len(counts) > len(ACTIVATION_COUNT_NAMES)
            or any(type(name) is not str or name not in ACTIVATION_COUNT_NAMES
                or type(count) is not int or not 0 <= count <= MAX_ACTIVATION_DIAGNOSTIC_COUNT
                for name, count in counts.items())):
        return None
    return {"local_clear": False, "blocked": True, "activation_ready": False, "host_gate_required": True,
        "reasons": sorted(reasons), "counts": {name: counts[name] for name in sorted(counts)}}


class ActivationBlockedError(MobileWorkspaceError):
    def __init__(self, report):
        super().__init__("workspace.activation_blocked")
        self._activation_inventory = _safe_inventory(report)


def activation_inventory(error):
    if type(error) is not ActivationBlockedError or error.code != "workspace.activation_blocked":
        return None
    return _safe_inventory(error._activation_inventory)
