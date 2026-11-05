"""Bounded test-only transport and passive original Inspiration diagnostics.

The original JavaScript controller remains the only terminal pull/ACK consumer.
No owner, identity, task, model response, or component state is created here.
"""
import json
import hashlib
import logging
import os
import sqlite3
import stat
from datetime import datetime
from contextlib import contextmanager
from pathlib import Path
import re
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from business_chains_probe import BusinessGuard
from live_channel_smoke import BASE, ENDPOINT, MODEL

MAX_REQUESTS = 8
MAX_OUTPUT = 8192
MAX_SNAPSHOT = 2 * 1024 * 1024
_PORT = "port:component-inspiration"
_PHASES = {"setup", "generating", "stopping", "results", "combine", "completed",
           "completed_with_failures", "stopped"}
_state = {"guard": None, "refs": {}, "session_id": None, "projection": None}


class ProbeError(Exception):
    pass


def _check(condition, code):
    if not condition:
        raise ProbeError(code)


def _json(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False)


def _parse(raw, maximum):
    _check(isinstance(raw, str) and len(raw.encode("utf-8")) <= maximum, "diagnostic_input_too_large")
    return json.loads(raw)


def _safe_id(value):
    _check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value), "unsafe_diagnostic_id")
    return value


def _failure(error):
    result = {"ok": False, "error_code": str(error) if isinstance(error, ProbeError)
              else "component_native_diagnostic_failed"}
    for name in ("preflight", "evidence_directory_check"):
        if name in _state:
            result[name] = _state[name]
    trace = error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    if trace is not None:
        basename = Path(trace.tb_frame.f_code.co_filename).name
        if re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", basename):
            result["error_site"] = {"source_basename": basename, "line": trace.tb_lineno}
    return _json(result)


def _check_evidence_directory(directory):
    diagnostic = {"absolute": directory.is_absolute(), "is_dir": None,
                  "leaf_symlink": None, "parents_symlink": None,
                  "inspected_parent_count": 0, "symlink_parent_depths": [], "complete": False}
    _state["evidence_directory_check"] = diagnostic
    stage = "leaf_is_dir"
    try:
        diagnostic["is_dir"] = directory.is_dir()
        stage = "leaf_no_follow_stat"
        leaf = directory.lstat()
        diagnostic["leaf_symlink"] = directory.is_symlink() or stat.S_ISLNK(leaf.st_mode)
        diagnostic["leaf_is_directory_no_follow"] = stat.S_ISDIR(leaf.st_mode)
        diagnostic["parents_symlink"] = False
        for depth, parent in enumerate(directory.parents, 1):
            stage = "ancestor_no_follow_stat"
            diagnostic["checking_parent_depth"] = depth
            # Some pathlib versions suppress selected OS errors in predicates.
            # An explicit lstat keeps inaccessible ancestors fail-closed.
            info = parent.lstat()
            redirected = parent.is_symlink() or stat.S_ISLNK(info.st_mode)
            diagnostic["inspected_parent_count"] += 1
            if redirected:
                diagnostic["parents_symlink"] = True
                diagnostic["symlink_parent_depths"].append(depth)
            _check(stat.S_ISDIR(info.st_mode) or redirected, "unsafe_evidence_directory")
        diagnostic.pop("checking_parent_depth", None)
        diagnostic["complete"] = True
    except BaseException as error:
        diagnostic["failed_check"] = stage
        if isinstance(error, OSError):
            diagnostic["os_error_errno"] = error.errno
        raise ProbeError("unsafe_evidence_directory") from None
    _check(diagnostic["absolute"] and diagnostic["is_dir"]
        and diagnostic["leaf_is_directory_no_follow"] and not diagnostic["leaf_symlink"]
        and not diagnostic["parents_symlink"], "unsafe_evidence_directory")


class ComponentGuard(BusinessGuard):
    def prepare(self, request):
        if request.method != "POST" or str(request.url) != ENDPOINT or len(request.content) > 128 * 1024:
            self.reject()
        try:
            payload = json.loads(request.content)
        except (ValueError, UnicodeError):
            self.reject()
        if (not isinstance(payload, dict) or payload.get("model") != MODEL or payload.get("stream")
                or request.headers.get("authorization") != "Bearer " + self.key
                or self.key in request.content.decode("utf-8")):
            self.reject()
        # Prove the production origin set the budget; tests must not add it.
        if (type(payload.get("max_tokens")) is not int or payload["max_tokens"] != MAX_OUTPUT
                or any(name in payload for name in ("max_completion_tokens", "max_output_tokens", "num_predict"))):
            self.reject()
        with self.lock:
            if self.no_live or self.count >= MAX_REQUESTS:
                self.reject_budget()
            self.count += 1
            self.checkpoint()
        return self.httpx.Request("POST", ENDPOINT,
            headers={"authorization": "Bearer " + self.key, "content-type": "application/json"},
            content=request.content,
            extensions={"timeout": {"connect": 15.0, "read": 75.0, "write": 15.0, "pool": 5.0}})

    def inspect_response(self, status, body):
        super().inspect_response(status, body)
        # Even finish_reason is supplied by the remote peer, not safe free text.
        reason = self.calls[-1]["finish_reason"]
        if reason is not None and (not isinstance(reason, str)
                or reason not in {"stop", "length", "tool_calls", "content_filter"}):
            self.calls[-1]["finish_reason"] = "other"


def _binding(snapshot):
    return tuple(snapshot[field] for field in ("identity_directory", "formal_person_id",
        "workspace_database_key", "native_principal_id", "auth_session_id", "generation", "device_id"))


def _authorized(bridge, *, connected):
    identity = bridge._require_identity()
    with identity.authenticated_operation() as snapshot:
        host = bridge._formal_host
        _check(host is not None and host.identity is identity, "formal_owner_unavailable")
        host.governance.authorize(host.scope, action="inspiration.component")
        if _state.get("binding") is not None:
            _check(_state["binding"] == _binding(snapshot) and host is _state["formal_host"], "identity_scope_changed")
        owner = bridge._require_owner() if connected else None
        if owner is not None:
            _check(owner.formal_host is host and host.app is owner.app, "runtime_scope_changed")
        return host, owner, _binding(snapshot)


@contextmanager
def _readonly_sqlite(path):
    from core.yichen_llm_workbench.v2.store.store import _PinnedDirectoryAuthority
    with _PinnedDirectoryAuthority((path.parent,), create=False):
        before = path.lstat()
        _check(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, "preflight_unsafe_database")
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            yield db
            after = path.lstat()
            _check((before.st_dev, before.st_ino) == (after.st_dev, after.st_ino), "preflight_database_changed")
        finally:
            db.rollback()
            db.close()


def _sqlite_counts(path, queries, *, optional=False):
    _check(not any(part.is_symlink() for part in (path, *path.parents)), "preflight_unsafe_database")
    if not path.exists():
        _check(not path.is_symlink(), "preflight_unsafe_database")
        return {name: 0 for name, *_ in queries}
    result = {}
    with _readonly_sqlite(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name, table, predicate, params in queries:
            if optional and table not in tables:
                result[name] = 0
                continue
            _check(table in tables, "preflight_storage_contract_missing")
            # All identifiers and predicates come from the inspected original
            # schema, never from JavaScript, credentials or user content.
            result[name] = db.execute("SELECT COUNT(*) FROM " + table + " WHERE " + predicate, params).fetchone()[0]
    return result


def _workbench_history_counts(root):
    _check(not any(part.is_symlink() for part in (root, *root.parents)), "preflight_unsafe_history")
    from core.yichen_llm_workbench.v2.business_journal import BusinessJournal
    from core.yichen_llm_workbench.v2.contracts import FinalLedgerRecord, TaskOriginEnvelope, canonical_sha256
    from core.yichen_llm_workbench.v2.standard_task_refs import public_task_ref
    from core.yichen_llm_workbench.v2.store.store import _PinnedDirectoryAuthority, _read_pinned_regular_file
    from core.yichen_llm_workbench.v2.terminal_reports import (
        TerminalReportAckDisposition, TerminalReportDeliveryReceipt, TerminalReportStore, derive_terminal_report,
    )

    class ReadOnlyJournal(BusinessJournal):
        def __init__(self, directory):
            self.directory, self.max_event_bytes = directory, 2 * 1024 * 1024
            self._lock, self._writers, self._closed = threading.RLock(), {}, False
            self._authority = _PinnedDirectoryAuthority((directory,), create=False, borrow_live_epoch=False)
            self._authority.__enter__()
            self._directory_fd = None if os.name == "nt" else next(int(handle)
                for path, handle, _, _ in self._authority._handles if path == directory)

        def create_root(self, *_args, **_kwargs):
            raise ProbeError("preflight_read_only_journal")

    result = {"workbench_nonterminal_tasks": 0, "workbench_unacked_tasks": 0,
              "workbench_unresolved_roots": 0, "workbench_terminal_history": 0}
    journal_path = root / "business-history"
    admissions, terminals, pending, terminal_open, acknowledgements = {}, {}, {}, {}, {}
    scanned = 0
    if journal_path.exists():
        with ReadOnlyJournal(journal_path) as journal:
            names = os.listdir(journal.directory if os.name == "nt" else journal._directory_fd)
            _check(len(names) <= 512 and all(re.fullmatch(r"[0-9a-f]{64}\.jsonl", name) for name in names),
                   "preflight_journal_catalog_unknown")
            catalog = journal.catalog(limit=1000)
            _check(catalog.next_name is None and len(catalog.entries) == len(names), "preflight_journal_catalog_unreadable")
            for entry in catalog.entries:
                root_id, offset = entry.root_execution_id, 0
                outstanding = pending.setdefault(root_id, set())
                while True:
                    page = journal.read(root_id, offset=offset, limit=1000)
                    _check(not page.diagnostics, "preflight_journal_unreadable")
                    for event in page.events:
                        location, payload = event.location, event.payload
                        scanned += location.length
                        _check(scanned <= 64 * 1024 * 1024, "preflight_history_scan_limit")
                        kind, execution = location.kind, location.execution_id
                        attempt = (execution, location.attempt_id)
                        # This is the original passive history responsibility
                        # fold. Prompt/message/summary text is never projected.
                        if kind in {"model_request", "tool_request", "external_outcome_unknown"}:
                            outstanding.add(attempt)
                        elif kind == "model_response":
                            if (payload.get("physically_started") is False or payload.get("body_complete") is True
                                    and type(payload.get("status_code")) is int):
                                outstanding.discard(attempt)
                        elif kind == "external_outcome_resolved":
                            outstanding.discard(attempt)
                            if terminal_open.get(execution, 0):
                                terminal_open[execution] -= 1
                        elif kind == "tool_result":
                            usage = payload.get("cumulative_usage", {})
                            unknown = not isinstance(usage, dict) or any(isinstance(value, dict)
                                and value.get("state") == "unknown" for value in usage.values())
                            if (payload.get("outcome_known") is True and not unknown
                                    or "outcome_known" not in payload and payload.get("executed") is False):
                                outstanding.discard(attempt)
                            else:
                                outstanding.add(attempt)
                        if kind == "task_admitted":
                            _check(execution not in admissions, "preflight_duplicate_task_record")
                            origin = TaskOriginEnvelope.model_validate(payload["origin"], strict=False)
                            admissions[execution] = (root_id, location.parent_execution_id,
                                public_task_ref(origin=origin, task_port_ref=payload["request"]["task_port_ref"], execution_id=execution))
                        elif kind == "task_terminal":
                            _check(execution not in terminals and type(payload.get("open_responsibilities")) is int
                                and payload["open_responsibilities"] >= 0, "preflight_terminal_metadata_invalid")
                            finalized = datetime.fromisoformat(payload.get("finalized_at", location.timestamp))
                            _check(finalized.tzinfo is not None, "preflight_terminal_metadata_invalid")
                            terminals[execution] = (canonical_sha256(payload), int(finalized.timestamp() * 1000))
                            terminal_open[execution] = payload["open_responsibilities"]
                            if payload["open_responsibilities"] == 0:
                                outstanding.difference_update({key for key in outstanding if key[0] == execution})
                        elif kind == "terminal_report_ack":
                            disposition = TerminalReportAckDisposition(payload["disposition"])
                            at = payload["acknowledged_at_unix_ms"]
                            _check(type(at) is int and at >= 0, "preflight_ack_metadata_invalid")
                            acknowledgements[payload["report_ref"]] = (disposition, at)
                    if page.next_offset is None:
                        break
                    offset = page.next_offset
            result["workbench_unresolved_roots"] = sum(bool(values) or any(
                terminal_open.get(execution, 0) for execution, item in admissions.items() if item[0] == root_id)
                for root_id, values in pending.items())
    else:
        _check(not journal_path.is_symlink(), "preflight_unsafe_history")
    _check(not set(terminals).difference(admissions), "preflight_terminal_without_admission")
    for execution, (_, parent, ref) in admissions.items():
        if execution not in terminals:
            result["workbench_nonterminal_tasks"] += 1
        elif parent is None:
            digest, finalized_at = terminals[execution]
            ack = acknowledgements.get("terminal-report:" + canonical_sha256([ref, digest]))
            result["workbench_terminal_history"] += 1
            result["workbench_unacked_tasks"] += ack is None or ack[1] < finalized_at
    # The current kernel also exposes original legacy final records passively.
    # Reuse its exact terminal/receipt validators; never instantiate that store.
    legacy = root / "final_ledger"
    if legacy.exists():
        with _PinnedDirectoryAuthority((legacy,), create=False):
            files = tuple(legacy.glob("*.json"))
            _check(len(files) <= 512, "preflight_history_scan_limit")
            for path in files:
                raw = _read_pinned_regular_file(path, max_bytes=2 * 1024 * 1024)
                scanned += len(raw)
                _check(scanned <= 64 * 1024 * 1024, "preflight_history_scan_limit")
                record = FinalLedgerRecord.model_validate_json(raw)
                _check(path.name == hashlib.sha256(record.task_execution_id.encode()).hexdigest() + ".json",
                       "preflight_legacy_identity_mismatch")
                if record.task_execution_id in terminals:
                    continue
                result["workbench_terminal_history"] += 1
                receipt = legacy / "receipts" / path.stem / "terminal_report" / "receipt.json"
                if not receipt.exists():
                    _check(not receipt.is_symlink(), "preflight_unsafe_history")
                    result["workbench_unacked_tasks"] += 1
                    continue
                with _PinnedDirectoryAuthority((receipt.parent,), create=False):
                    proof = TerminalReportDeliveryReceipt.model_validate_json(_read_pinned_regular_file(receipt, max_bytes=1024 * 1024))
                TerminalReportStore._validate_receipt_against_record(proof, record=record, report=derive_terminal_report(record))
    else:
        _check(not legacy.is_symlink(), "preflight_unsafe_history")
    return result


def _storage_preflight(host):
    root = host.database.path.parent
    result = _sqlite_counts(root / "runtime_state" / "beichen_hub" / "runtime_state.sqlite3", (
        ("nonterminal_runs", "runs", "status NOT IN ('completed','failed','cancelled','timed_out')", ()),
        ("unacked_responses", "response_outbox", "status != 'delivered'", ()),
        ("pending_agent_tasks", "agent_tasks", "status='waiting' OR (feedback_event_id IS NOT NULL AND feedback_accepted_at IS NULL)", ()),
        ("uncertain_tools", "tool_executions", "status IN ('reserved','uncertain','confirmation_required','timed_out')", ()),
    ))
    result.update(_sqlite_counts(host.database.path, (
        ("unacked_mobile_inspiration", "mobile_inspiration_rounds", "workspace_id=? AND acked=0", (host.scope.workspace_id,)),
    ), optional=True))
    result.update(_sqlite_counts(root / "beichen-workbench" / "bindings.sqlite3", (
        ("unacked_workbench_feedback", "workbench_bindings", "person_id=? AND workspace_id=? AND acknowledged=0",
         (host.scope.person_id, host.scope.workspace_id)),
    )))
    result.update(_workbench_history_counts(root / "workbench" / "v2_kernel"))
    blockers = {name: count for name, count in result.items() if name != "workbench_terminal_history" and count}
    _state["preflight"] = {**result, "quiescent": not blockers, "historical_terminal_records_preserved": True,
                           "scope": "readonly_original_storage_metadata_no_recovery"}
    _check(not blockers, "preflight_existing_unfinished_business")
    return _state["preflight"]


def install_guard(configJSON, evidence_dir):
    """Call before HubOwner configures a model, after normal UI authentication."""
    try:
        config = _parse(configJSON, 16 * 1024)
        _check(isinstance(config, dict) and set(config) == {
            "provider", "base_url", "model_id", "api_key", "allow_nonlocal"}, "invalid_channel_fields")
        _check(config["provider"] == "openai" and config["base_url"] == BASE
            and config["model_id"] == MODEL and config["allow_nonlocal"] is True
            and isinstance(config["api_key"], str) and 1 <= len(config["api_key"]) <= 4096
            and config["api_key"].strip() == config["api_key"], "unauthorized_channel")
        raise ProbeError("fixture_unsupported_independent_workbench_credentials_required")
        directory = Path(evidence_dir)
        _check_evidence_directory(directory)
        marker = directory / "transport-state.json"
        _check(not marker.exists() and not marker.with_suffix(".tmp").exists(), "evidence_marker_already_exists")
        import android_bridge as bridge
        with bridge._lock:
            _check(_state["guard"] is None and bridge._owner is None, "guard_install_order_invalid")
            host, _, binding = _authorized(bridge, connected=False)
            _check(host.app is None, "preflight_existing_model_activity")
            from workbench_filesystem import install_posix_directory_handles
            install_posix_directory_handles()
            preflight = _storage_preflight(host)
            _authorized(bridge, connected=False)
            guard = ComponentGuard(config["api_key"], marker=marker)
            previous_logging = logging.root.manager.disable
            logging.disable(logging.CRITICAL)
            try:
                guard.install()
            except BaseException:
                guard.restore()
                logging.disable(previous_logging)
                raise
            _state.update(guard=guard, formal_host=host, binding=binding,
                          started_ms=time.time_ns() // 1_000_000)
        return _json({"ok": True, "max_requests": MAX_REQUESTS, "max_output_tokens": MAX_OUTPUT,
                      "request_count": 0, "same_registered_identity": True, "preflight": preflight,
                      "evidence_directory_check": _state["evidence_directory_check"]})
    except BaseException as error:
        return _failure(error)


def _snapshot_metadata(snapshot):
    _check(isinstance(snapshot, dict), "snapshot_shape_invalid")
    session = snapshot.get("session")
    if session is None:
        return {}, {"session_present": False, "execution_count": 0}
    _check(isinstance(session, dict) and session.get("schema_version") == "1", "session_schema_invalid")
    session_id = _safe_id(session["generation_session_id"])
    if _state["session_id"] is None:
        created = datetime.fromisoformat(session["created_at"].replace("Z", "+00:00"))
        _check(created.tzinfo is not None and int(created.timestamp() * 1000) >= _state["started_ms"] - 1000,
               "session_predates_this_test")
    else:
        _check(session_id == _state["session_id"], "diagnostic_session_changed")
    template = session["template"]
    entries = template["row_axis"]["entries"]
    fields = template["fields"]
    _check(1 <= len(entries) <= 64 and 1 <= len(fields) <= 32, "template_bounds_invalid")
    row_ids = {_safe_id(row["row_entry_id"]) for row in entries}
    field_ids = {_safe_id(field["field_id"]) for field in fields}
    _check(len(row_ids) == len(entries) and len(field_ids) == len(fields), "template_ids_not_unique")
    field_schema = {field["field_id"]: (field["required"], field["max_length"]) for field in fields}
    phase = session["phase"]
    _check(phase in _PHASES and len(session["rounds"]) <= 16, "session_bounds_invalid")
    refs, valid_rows, combined_rows, rejected_history, maximum_revision = {}, 0, 0, 0, 0
    for round_ in session["rounds"]:
        round_id = _safe_id(round_["round_id"])
        groups = [round_["attempts"], *round_["attempt_history"]]
        _check(sum(len(group) for group in groups) <= 32, "attempt_bounds_invalid")
        for attempt in (item for group in groups for item in group):
            ref = attempt.get("execution_ref")
            if ref is None:
                continue
            _check(isinstance(ref, str) and re.fullmatch(r"task:[0-9a-f]{64}", ref), "execution_ref_invalid")
            kind, row_id, revision = "batch", None, None
            object_id = attempt["business_object_id"]
            if object_id != "round:" + round_id:
                _check(object_id.startswith("row:" + round_id + ":"), "attempt_object_mismatch")
                row_id, raw_revision = object_id[len("row:" + round_id + ":"):].rsplit(":", 1)
                revision = int(raw_revision)
                _check(row_id in row_ids and revision > 0, "attempt_row_mismatch")
                kind = "single_row"
            metadata = {"session_id": session_id, "round_id": round_id, "round_index": round_["round_index"],
                "external_task_ref": _safe_id(attempt["external_task_ref"]), "kind": kind,
                "row_id": row_id, "candidate_revision": revision, "row_ids": row_ids, "fields": field_schema}
            _check(ref not in refs or refs[ref] == metadata, "execution_ref_rebound")
            refs[ref] = metadata
        for row in round_["rows"]:
            values = row["values"]
            _check(row["row_entry_id"] in row_ids and isinstance(values, dict) and set(values) == field_ids
                and all(isinstance(value, str) for value in values.values()), "projected_row_schema_invalid")
            valid_rows += row["status"] == "valid"
            combined_rows += bool(row.get("combined_text"))
            rejected_history += len(row.get("rejected_history", []))
            maximum_revision = max(maximum_revision, row["candidate_revision"])
        rejected_history += len(round_["rejected_rows"])
    _check(len(refs) <= 16, "execution_count_exceeded")
    active = snapshot.get("active_execution_ref")
    _check(active is None or active in refs, "active_execution_not_in_session")
    timing = snapshot.get("delivery_timing") or {}
    result = {"session_present": True, "generation_session_id": session_id, "phase": phase,
        "round_count": len(session["rounds"]), "template_row_count": len(row_ids), "template_field_count": len(field_ids),
        "execution_count": len(refs), "valid_rows": valid_rows, "combined_rows": combined_rows,
        "rejected_history_count": rejected_history, "maximum_candidate_revision": maximum_revision,
        "active_execution_present": active is not None, "controller_ack_committed": timing.get("ack_committed") is True}
    return refs, result


def _rich_schema(raw, metadata):
    result = {"rich_schema_closed": False, "rich_identity_matches": False, "rich_row_count": 0,
              "rich_field_count": len(metadata["fields"]), "result_kind": metadata["kind"]}
    if not isinstance(raw, str) or len(raw) > 16_384:
        return result
    try:
        value = json.loads(raw)
        keys = ({"schema_version", "generation_session_id", "round_id", "round_index", "rows"}
            if metadata["kind"] == "batch" else {"schema_version", "generation_session_id", "round_id",
                "row_entry_id", "candidate_revision", "values"})
        if not isinstance(value, dict) or set(value) != keys:
            return result
        matches = (value["schema_version"] == "1" and value["generation_session_id"] == metadata["session_id"]
                   and value["round_id"] == metadata["round_id"])
        if metadata["kind"] == "batch":
            matches = matches and value["round_index"] == metadata["round_index"]
            rows, expected = value["rows"], metadata["row_ids"]
        else:
            matches = matches and value["candidate_revision"] == metadata["candidate_revision"]
            rows, expected = [{"row_entry_id": value["row_entry_id"], "values": value["values"]}], {metadata["row_id"]}
        result["rich_identity_matches"] = bool(matches)
        if (not isinstance(rows, list) or len(rows) != len(expected)
                or any(not isinstance(row, dict) or set(row) != {"row_entry_id", "values"} for row in rows)
                or {row["row_entry_id"] for row in rows} != expected):
            return result
        for row in rows:
            values = row["values"]
            if not isinstance(values, dict) or set(values) != set(metadata["fields"]):
                return result
            for field_id, (required, maximum) in metadata["fields"].items():
                text = values[field_id]
                if not isinstance(text, str) or not text.strip() or text.strip().lower() == "null":
                    return result
                if text.strip() == "\u6682\u65e0":
                    if required or text != "\u6682\u65e0":
                        return result
                elif (len(text.encode("utf-16-le")) // 2 > maximum
                    or any(ord(char) <= 8 or ord(char) in (11, 12, 127) or 14 <= ord(char) <= 31 for char in text)):
                    return result
        result.update(rich_schema_closed=bool(matches), rich_row_count=len(rows))
    except (TypeError, ValueError, KeyError, UnicodeError):
        pass
    return result


def _read_tasks(owner, refs):
    from core.yichen_llm_workbench.v2.contracts import canonical_sha256
    from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskTerminalReportAckRequest
    workbench = getattr(owner, "workbench", None)
    _check(workbench is not None, "fixture_unsupported_independent_workbench_credentials_required")
    host = workbench.host
    _check(host.phase == "running", "workbench_not_running")
    kernel = host._kernel
    origin = owner.workbench._origins[owner.workbench.COMPONENT]
    tasks = []
    # Short identity authorization has already ended. Never invert the native
    # identity lock with the original coordinator/provider locks.
    with kernel.coordinator._lock:
        current = {kernel.task_port_service.execution_ref(item): item for item in kernel.coordinator.sessions()
                   if item.spec.parent_execution_id is None and item.spec.caller.origin == origin
                   and item.spec.request.task_port_ref == _PORT}
        for ref, metadata in refs.items():
            session = current.get(ref)
            _check(session is not None and session.spec.request.external_task_ref == metadata["external_task_ref"]
                and int(session.created_at.timestamp() * 1000) >= _state["started_ms"] - 1000, "execution_not_test_owned")
            digest = session.terminal_business_sha256
            report_ref = None if digest is None else "terminal-report:" + canonical_sha256([ref, digest])
            ack = session.acknowledgements.get(report_ref)
            # CurrentTaskCoordinator retains (original typed request, time),
            # unlike the passive history port's (disposition, time) projection.
            if ack is not None:
                _check(isinstance(ack, tuple) and len(ack) == 2
                    and type(ack[0]) is StandardTaskTerminalReportAckRequest
                    and ack[0].report_ref == report_ref and type(ack[1]) is int and ack[1] >= 0,
                    "terminal_ack_invalid")
            disposition = None if ack is None else ack[0].disposition.value
            _check(disposition in {None, "accepted", "dropped"}, "terminal_ack_invalid")
            task = {"execution_ref": ref, "lifecycle_state": session.lifecycle.value,
                "terminal_disposition": None if session.terminal_disposition is None else session.terminal_disposition.value,
                "terminal_acked": ack is not None, "ack_disposition": disposition,
                "physical_done": session.done.is_set(), "error_count": len(session.errors),
                "error_codes": [item.code for item in session.errors
                    if re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", item.code)]}
            task.update(_rich_schema(session.summary, metadata))
            tasks.append(task)
    with owner.call_queue._condition:
        queue_channels = len(owner.call_queue._channels)
    return tasks, queue_channels


def inspect_snapshot(snapshotJSON):
    try:
        _check(_state["guard"] is not None, "guard_not_installed")
        snapshot = _parse(snapshotJSON, MAX_SNAPSHOT)
        refs, projection = _snapshot_metadata(snapshot)
        import android_bridge as bridge
        with bridge._lock:
            _, owner, _ = _authorized(bridge, connected=True)
            for ref, metadata in refs.items():
                _check(ref not in _state["refs"] or _state["refs"][ref] == metadata, "execution_ref_rebound")
            tasks, queue_channels = _read_tasks(owner, refs)
            _authorized(bridge, connected=True)
            _state["refs"].update(refs)
            _state["projection"] = projection
            if projection["session_present"]:
                _state["session_id"] = projection["generation_session_id"]
        return _json({"ok": True, **projection, "tasks": tasks, "model_queue_channels": queue_channels,
                      "diagnostic_is_read_only": True})
    except BaseException as error:
        return _failure(error)


read_only_workbench_execution = inspect_snapshot


def finish_guard_json():
    guard = _state["guard"]
    result = {"ok": guard is not None, "max_requests": MAX_REQUESTS, "max_output_tokens": MAX_OUTPUT,
        "cleanup_confirmed": False, "transport_guard_retained": guard is not None,
        "transport_fail_closed": guard is not None, "restart_required": guard is not None}
    if "preflight" in _state:
        result["preflight"] = _state["preflight"]
    if guard is None:
        return _json(result)
    # Do not restore constructor hooks while a timed-out task could create a
    # later client. This test process requires restart before another live run.
    with guard.lock:
        guard.no_live = True
        result.update(request_count=guard.count, blocked_attempts=guard.blocked,
                      verified_response_count=len(guard.calls))
    try:
        import android_bridge as bridge
        with bridge._lock:
            _, owner, _ = _authorized(bridge, connected=True)
            tasks, channels = _read_tasks(owner, _state["refs"])
            _authorized(bridge, connected=True)
            pending = bridge._component_workbench
            pending_count = len(pending.pending) if pending is not None else 0
            admission_unknown = pending is not None and pending.admission_unknown
        quiet = bool(tasks) and all(task["lifecycle_state"] == "terminal" and task["physical_done"]
                                   and task["terminal_acked"] for task in tasks)
        result.update(execution_count=len(tasks), terminal_ack_count=sum(task["terminal_acked"] for task in tasks),
            model_queue_channels=channels, component_pending_count=pending_count,
            component_admission_unknown=admission_unknown, all_tasks_completed=bool(tasks) and all(
                task["terminal_disposition"] == "completed" for task in tasks),
            cleanup_confirmed=quiet and channels == 0 and pending_count == 0 and not admission_unknown
                and result["verified_response_count"] == result["request_count"],
            cleanup_scope="test_tasks_read_only_guard_frozen_process_restart_required")
    except BaseException:
        result["error_code"] = "component_quiescence_unconfirmed"
    return _json(result)
