"""Test APK: production Workbench and Android document I/O; mock HTTP only.

run_json(directory, library_path) requires a new component-validation batch
directory. It creates a separate synthetic identity with a test-only memory
secret store. It never opens the registered installation, reads a real key,
replaces DocumentFiles, or bypasses an active original Workbench Attempt.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat
import time


class ProbeFailure(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _require(condition, code):
    if not condition:
        raise ProbeFailure(code)


def _lstat_diagnostics(path):
    """Supplement Path predicates without accepting a different root."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return {"lstat_available": True, "lstat_exists": False,
                "lstat_is_directory": False, "lstat_is_symlink": False}
    except OSError as error:
        return {"lstat_available": False, "lstat_exists": None,
                "lstat_is_directory": None, "lstat_is_symlink": None,
                "lstat_error_type": type(error).__name__}
    return {"lstat_available": True, "lstat_exists": True,
            "lstat_is_directory": stat.S_ISDIR(info.st_mode),
            "lstat_is_symlink": stat.S_ISLNK(info.st_mode)}


def _check_isolated_root(directory, root, diagnostics):
    diagnostics["absolute_input"] = Path(directory).is_absolute()
    diagnostics["expected_leaf"] = root.name == "workbench-documents"
    diagnostics["expected_validation_grandparent"] = root.parent.parent.name == "component-validation"
    _require(diagnostics["absolute_input"], "probe.isolated_root_not_absolute")
    _require(diagnostics["expected_leaf"], "probe.isolated_root_leaf_invalid")
    _require(diagnostics["expected_validation_grandparent"], "probe.isolated_root_layout_invalid")

    def predicate(path, method, key, target):
        try:
            value = bool(getattr(path, method)())
        except (OSError, ValueError) as error:
            target[key] = None
            diagnostics["unavailable_predicate"] = key
            diagnostics["predicate_error_type"] = type(error).__name__
            raise ProbeFailure("probe.isolated_root_check_unavailable") from None
        target[key] = value
        return value

    predicate(root.parent, "is_dir", "parent_is_directory", diagnostics)
    diagnostics["parent_lstat"] = _lstat_diagnostics(root.parent)
    predicate(root, "exists", "target_exists", diagnostics)
    predicate(root, "is_symlink", "target_is_symlink", diagnostics)
    diagnostics["target_lstat"] = _lstat_diagnostics(root)
    diagnostics["ancestors"] = []
    for depth, ancestor in enumerate(root.parents, 1):
        entry = {"depth_from_root": depth}
        diagnostics["ancestors"].append(entry)
        predicate(ancestor, "is_symlink", "pathlib_is_symlink", entry)
        entry.update(_lstat_diagnostics(ancestor))
    diagnostics["ancestors_are_nonsymlink"] = not any(
        entry["pathlib_is_symlink"] for entry in diagnostics["ancestors"])

    _require(diagnostics["parent_is_directory"], "probe.isolated_parent_not_directory")
    _require(not diagnostics["target_is_symlink"], "probe.isolated_root_is_symlink")
    _require(not diagnostics["target_exists"], "probe.isolated_root_already_exists")
    _require(diagnostics["ancestors_are_nonsymlink"], "probe.isolated_root_ancestor_is_symlink")


class MemorySecretStore:
    """Synthetic identity fixture, not Android Keystore acceptance evidence."""

    provider_name = "test-only-memory"
    device_type = "phone"
    hardware_fingerprint = "4" * 64

    def __init__(self):
        self.values = {}

    def store_new(self, reference, secret):
        from mobile_identity import ProtectedStoreError
        if reference in self.values:
            raise ProtectedStoreError(2)
        self.values[reference] = bytearray(secret)

    def load(self, reference):
        from mobile_identity import ProtectedStoreError
        if reference not in self.values:
            raise ProtectedStoreError(1)
        return bytearray(self.values[reference])

    def delete(self, reference):
        from mobile_identity import ProtectedStoreError
        if reference not in self.values:
            raise ProtectedStoreError(1)
        value = self.values.pop(reference)
        value[:] = b"\0" * len(value)

    def clear(self):
        for reference in tuple(self.values):
            self.delete(reference)


def _failure(error):
    code = getattr(error, "code", None)
    trace, sites = error.__traceback__, []
    while trace is not None:
        sites.append({"source_basename": Path(trace.tb_frame.f_code.co_filename).name,
                      "line": trace.tb_lineno})
        trace = trace.tb_next
    return {"error_type": type(error).__name__,
            "error_code": code if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code) else None,
            "call_sites": sites[-6:]}


def _terminal(summary, *, disposition="completed", evidence_refs=None):
    proposal = {"disposition": disposition, "summary": summary,
                "acceptance_review": [{"review_note": "Checked the actual admitted document outcome."}],
                "self_review": "Only actual original tool receipts and canonical evidence are accepted."}
    if evidence_refs is not None:
        proposal["overall_evidence_refs"] = evidence_refs
        proposal["acceptance_review"][0]["evidence_refs"] = evidence_refs
    return {"kind": "terminal", "proposal": proposal}


def _proposal(state, name, arguments):
    matches = [tool for tool in state["tools"] if tool["name"] == "android_documents_" + name]
    _require(len(matches) == 1, "probe.actual_tool_disclosure_missing")
    return {"kind": "progress", "proposal": {
        "summary": "Use the actually disclosed bounded ordinary-document tool.",
        "tool_call": {"descriptor_ref": matches[0]["descriptor_ref"], "arguments": arguments}}}


def _submit(workbench, key, *, component=False):
    caller = workbench.COMPONENT if component else workbench.BEICHEN
    request = {"schema_version": "2.0", "operation": "llm.task.submit",
        "caller_idempotency_key": key, "external_task_ref": "external:" + key,
        "task_port_ref": workbench.PORTS[caller],
        "goal": "Verify one bounded synthetic ordinary-document contract.",
        "acceptance_contract": {"summary": "Verify the permitted document outcome.",
            "criteria": ["Actual permission and effect match the admitted document action."]},
        "context": {"device_probe_chain": key},
        "business_input": {"source": "test-apk-synthetic-issued-task-port"}}
    response = workbench.host.call(caller, request)
    _require(response.admitted, "probe.original_task_not_admitted")
    return caller, response.execution_ref


def _wait_report(workbench, caller, execution_ref, *, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = workbench.host.call(caller, {"schema_version": "2.0",
            "operation": "llm.task.terminal-report.pull", "execution_ref": execution_ref, "limit": 1})
        if response.reports:
            _require(len(response.reports) == 1, "probe.unexpected_report_count")
            return response.reports[0]
        time.sleep(0.03)
    raise ProbeFailure("probe.original_terminal_report_timeout")


def _session(workbench, execution_ref):
    from core.yichen_llm_workbench.v2.standard_task_refs import public_task_ref
    sessions = [session for session in workbench.host._kernel.coordinator.sessions()
                if public_task_ref(origin=session.spec.caller.origin,
                    task_port_ref=session.spec.request.task_port_ref,
                    execution_id=session.execution_id) == execution_ref]
    _require(len(sessions) == 1, "probe.original_session_not_found")
    return sessions[0]


def _ack_terminal(workbench, caller, execution_ref, report, key):
    request = {"schema_version": "2.0", "operation": "llm.task.terminal-report.ack",
        "caller_idempotency_key": key + "-terminal-ack", "report_ref": report.report_ref,
        "disposition": "accepted"}
    receipt = workbench.host.call(caller, request)
    _require(receipt.acknowledged and workbench.host.call(caller, request) == receipt,
             "probe.terminal_ack_not_exact")
    session = _session(workbench, execution_ref)
    _require(session.done.wait(3), "probe.original_owner_not_retired")
    state = session.owner.snapshot()
    _require(state.status.value == "retired" and state.open_attempt_count == 0
             and state.unknown_attempt_count == 0, "probe.original_owner_has_responsibility")
    return session


def run_json(directory, library_path):
    root = Path(directory).absolute()
    result = {"passed": False, "paid_calls": 0, "simulated_http_calls": 0,
              "platform_supported": False, "chains": {}, "isolated_root_preflight": {},
              "scope": "synthetic_identity_original_workbench_real_android_files_mock_http_not_model_quality_or_delegation_feedback"}
    stage = "isolated_root"
    identity = formal = workbench = queue = None
    secret = MemorySecretStore()
    calls = []
    try:
        _check_isolated_root(directory, root, result["isolated_root_preflight"])
        stage = "android_file_port"
        from mobile_document_files import DocumentFiles
        result["platform_supported"] = DocumentFiles.supported()
        _require(result["platform_supported"], "mobile.documents.platform_unavailable")

        import httpx
        from channel_call_queue import ChannelCallQueue
        from mobile_identity import MobileIdentityHost
        from mobile_formal_host import MobileFormalHost
        from mobile_workbench import MobileWorkbench
        from core.yichen_llm_workbench.providers import ProviderClient

        text = "Yichen Workbench actual UTF-8 document\n\u6613\u8fb0\u666e\u901a\u6587\u6863: 123"
        actions = [("create_directory", {"path": "work-products"}),
                   ("create_text", {"path": "work-products/result.txt", "text": text}),
                   ("list", {"path": "work-products", "limit": 5}),
                   ("read_text", {"path": "work-products/result.txt"})]
        denied = [("create_text", {"path": "work-products/result.txt", "text": "must-not-replace"}),
                  ("create_text", {"path": "../escaped.txt", "text": "must-not-escape"})]

        def respond(request):
            _require(request.url.host == "workbench-documents.invalid" and len(calls) < 12,
                     "probe.mock_http_contract_violation")
            body = json.loads(request.content)
            state = json.loads(body["messages"][1]["content"])
            chain = state["context"]["device_probe_chain"]
            calls.append(chain)
            tools = [entry for entry in state["history"]
                     if entry["kind"] == "tool" and entry.get("terminal_state") is not None]
            if chain == "documents-four-actions":
                _require(all(entry["terminal_state"] == "succeeded" for entry in tools),
                         "probe.real_document_action_failed")
                output = _proposal(state, *actions[len(tools)]) if len(tools) < len(actions) else _terminal(
                    "Actual new document and original canonical artifact readback verified.",
                    evidence_refs=state["evidence_refs"])
            elif chain == "documents-denials":
                _require(all(entry["terminal_state"] == "failed" for entry in tools),
                         "probe.forbidden_document_action_not_failed")
                output = _proposal(state, *denied[len(tools)]) if len(tools) < len(denied) else _terminal(
                    "No new effect: original receipts confirm overwrite and path escape were refused.", disposition="blocked")
            elif chain == "inspiration-no-files":
                _require(state["tools"] == [], "probe.inspiration_gained_document_access")
                output = _terminal("Original independent text component has no file tool permission.")
            else:
                raise ProbeFailure("probe.unexpected_model_task")
            return httpx.Response(200, json={"id": "synthetic-workbench-documents-response",
                "object": "chat.completion", "choices": [{"index": 0,
                    "message": {"role": "assistant", "content": json.dumps(output)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130}})

        def factory(channel, runtime, *, asset_manager):
            return ProviderClient(channel, runtime, asset_manager=asset_manager, transport=httpx.MockTransport(respond))

        stage = "synthetic_identity"
        identity = MobileIdentityHost(root / "identity", secret, library_path, allow_test_store=True)
        pending = identity.create("workbench-documents-probe", "Synthetic Workbench documents validation",
                                  "Synthetic Workbench password 2026!", "Test Emulator")
        identity.confirm_backup(pending["formal_person_id"])
        formal = MobileFormalHost(root, identity, canonical_port=identity.canonical_port, timezone_name="UTC")
        queue = ChannelCallQueue()
        stage = "production_workbench"
        workbench = MobileWorkbench(root, base_url="https://workbench-documents.invalid/v1",
            selected_model="synthetic-document-model", formal_host=formal, queue=queue,
            credential_resolver=lambda _reference: "synthetic-test-only-not-real",
            credential_active=lambda: True, physical_provider_factory=factory)
        _require(type(workbench.documents.files) is DocumentFiles, "probe.file_port_replaced")
        _require(workbench.documents.files.root == formal.database.path.parent / "documents",
                 "probe.document_root_not_identity_scoped")
        workbench.start()
        status = workbench.status()["documents"]
        _require(status["available"] and status["accepting_new_actions"]
                 and status["scope"] == "identity_ordinary_documents"
                 and status["task_ports"] == [workbench.PORTS[workbench.BEICHEN]]
                 and len(workbench.documents.bundle.descriptors) == 4, "probe.document_disclosure_invalid")
        result["chains"]["production_scoped_bundle"] = True

        stage = "four_actions_and_canonical_artifacts"
        caller, execution = _submit(workbench, "documents-four-actions")
        report = _wait_report(workbench, caller, execution)
        _require(report.terminal_disposition.value == "completed" and report.artifact_count == 2
                 and report.acceptance_coverage_verified and report.required_evidence_committed
                 and report.structured_self_review_committed, "probe.document_terminal_contract_incomplete")
        session = _session(workbench, execution)
        _require(len(session.artifacts) == 2, "probe.actual_artifacts_missing")
        for artifact in session.artifacts:
            _require(workbench.host._kernel.artifact_store.read_artifact(session.execution_id, artifact) == text.encode("utf-8"),
                     "probe.canonical_readback_mismatch")
        entries = tuple(workbench.documents._attempts.values())
        _require(len(entries) == 4 and sum(bool(entry.acknowledgements) for entry in entries) == 2
                 and all(entry.response is not None and entry.response.result.outcome_known
                         and entry.response.result.status == "succeeded" for entry in entries),
                 "probe.actual_source_receipts_or_artifact_ack_missing")
        target = workbench.documents.files.root / "work-products" / "result.txt"
        _require(target.read_bytes() == text.encode("utf-8") and calls.count("documents-four-actions") == 5,
                 "probe.actual_new_file_mismatch")
        foreign = workbench.host.call(workbench.COMPONENT, {"schema_version": "2.0",
            "operation": "llm.task.get", "execution_ref": execution})
        _require(foreign.error.code == "task_not_found", "probe.foreign_task_visible")
        _ack_terminal(workbench, caller, execution, report, "documents-four-actions")
        workbench.documents.prune()
        _require(workbench.documents.status()["receipt_slots"] == 0, "probe_settled_receipts_not_pruned")
        result["chains"]["real_create_directory_create_text_list_read"] = True
        result["chains"]["two_actual_source_artifact_exact_ack_and_canonical_readback"] = True
        result["chains"]["exact_terminal_ack_replay_and_retired_responsibility"] = True

        stage = "overwrite_and_scope_escape_denied"
        caller, execution = _submit(workbench, "documents-denials")
        report = _wait_report(workbench, caller, execution)
        _require(report.terminal_disposition.value == "blocked" and report.artifact_count == 0,
                 "probe.denied_task_terminal_invalid")
        entries = tuple(workbench.documents._attempts.values())
        _require(len(entries) == 2 and all(entry.response is not None
                 and entry.response.result.outcome_known and entry.response.result.effect is False
                 and entry.response.result.status == "failed" and not entry.response.attachments for entry in entries),
                 "probe.denied_action_has_unknown_or_effect")
        _require(target.read_bytes() == text.encode("utf-8") and not (formal.database.path.parent / "escaped.txt").exists()
                 and calls.count("documents-denials") == 3, "probe.denied_action_changed_files")
        _ack_terminal(workbench, caller, execution, report, "documents-denials")
        workbench.documents.prune()
        result["chains"]["real_native_no_replace_and_path_escape_denied"] = True

        stage = "component_remains_text_only"
        caller, execution = _submit(workbench, "inspiration-no-files", component=True)
        report = _wait_report(workbench, caller, execution)
        _require(report.terminal_disposition.value == "completed" and report.artifact_count == 0
                 and calls.count("inspiration-no-files") == 1, "probe.component_contract_invalid")
        _ack_terminal(workbench, caller, execution, report, "inspiration-no-files")
        result["chains"]["inspiration_original_port_without_file_disclosure"] = True

        stage = "original_temporary_cleanup_retains_ordinary_document"
        artifact_store = workbench.host._kernel.artifact_store.directory
        for path in artifact_store.glob("*.bin"):
            info = path.stat()
            os.utime(path, (info.st_atime - 9 * 86400, info.st_mtime - 9 * 86400))
        workbench.host._kernel._now = lambda: datetime.now(timezone.utc) + timedelta(days=9)
        _require(workbench.maintain()["error"] is None and workbench.host._kernel.coordinator.sessions() == (),
                 "probe.original_history_cleanup_failed")
        _require(not list(artifact_store.glob("*.bin")) and target.read_bytes() == text.encode("utf-8")
                 and not list(target.parent.glob(".yichen-new-*"))
                 and workbench.documents.status()["receipt_slots"] == 0, "probe.cleanup_scope_or_receipt_invalid")
        result["chains"]["original_retention_cleanup_keeps_ordinary_file"] = True
        result["passed"] = True
    except Exception as error:
        result.update(_failure(error))
    finally:
        result["stage"] = stage
        result["simulated_http_calls"] = len(calls)
        cleanup_errors = []
        for name, owner, method in (("workbench", workbench, "stop"), ("queue", queue, "close"),
                                    ("formal", formal, "close"), ("identity", identity, "close"),
                                    ("synthetic_secret", secret, "clear")):
            if owner is not None:
                try:
                    getattr(owner, method)()
                except Exception as error:
                    cleanup_errors.append({"owner": name, **_failure(error)})
        if cleanup_errors:
            result["passed"] = False
            result["cleanup_errors"] = cleanup_errors
    return json.dumps(result)
