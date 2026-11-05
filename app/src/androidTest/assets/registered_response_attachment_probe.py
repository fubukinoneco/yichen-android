"""Passive P4 evidence from the original registered ordinary-document Run.

No tool, export, permission, model, response consumption or ACK is performed.
Native Save As and exact synthetic URI readback stay in the test driver.
"""
import json
from pathlib import Path
import re

from core.beichen_hub.capabilities.execution_evidence import ToolEvidenceTier
from core.beichen_hub.contracts import ResponseAttachmentItem, ToolExecutionRequest, ToolExecutionStatus


MAX_ROWS = 64
CREATE = "beichen.android.documents.create_text"
DELIVER = "beichen.android.documents.deliver_file"
NAME = re.compile(r"^yichen-response-[0-9a-f]{32}\.txt$")


class ResponseAttachmentProbeError(RuntimeError):
    pass


def _check(value, code):
    if not value:
        raise ResponseAttachmentProbeError("registered_response_attachment." + code)


class RegisteredResponseAttachmentProbe:
    def __init__(self, bridge, state, expected_json):
        _check(isinstance(expected_json, str) and len(expected_json) <= 2048, "fixture_invalid")
        expected = json.loads(expected_json)
        _check(isinstance(expected, dict) and set(expected) == {"filename", "text"}
            and isinstance(expected["filename"], str) and NAME.fullmatch(expected["filename"])
            and isinstance(expected["text"], str) and 1 <= len(expected["text"].encode("utf-8")) <= 1024,
            "fixture_invalid")
        _check(isinstance(state, dict) and all(isinstance(state.get(key), set) for key in ("runs", "sessions", "old_runs")),
            "registered_state_missing")
        self.bridge, self.state, self.expected = bridge, state, expected
        self.root = Path(state["root"]).resolve()
        host = bridge._formal_host
        identity = bridge._require_identity()
        _check(host is not None and host.identity is identity and host.database.path.parent.resolve() == self.root,
            "registered_scope_changed")
        identity.authorize(host.scope, action="mobile.runtime.boundary")
        target = self.root / "documents" / expected["filename"]
        _check(not target.exists() and not target.is_symlink(), "new_private_target_exists")

    def _record(self, session, run_id):
        _check(session in self.state["sessions"] and run_id in self.state["runs"]
            and run_id not in self.state["old_runs"], "run_not_registered_test_owned")
        owner = self.bridge._require_owner()
        _check(owner.formal_host is self.bridge._formal_host and Path(owner.root).resolve() == self.root,
            "registered_scope_changed")
        record = owner.formal_host.trusted_run(run_id, read_only=True)
        _check(record.root_event.session.session_id == session
            and record.root_event.source.adapter == "native_frontend"
            and record.root_event.metadata.get("beichen_agent_task_feedback") is not True,
            "original_user_run_invalid")
        return owner, record

    def inspect(self, session, run_id):
        try:
            owner, record = self._record(session, run_id)
            _check(record.state.status.value == "completed", "original_run_not_completed")
            repository = owner.app.runtime_state.tool_executions
            rows = repository._database.read_all("SELECT tool_call_id FROM tool_executions WHERE run_id=? LIMIT ?",
                (run_id, MAX_ROWS + 1))
            _check(len(rows) <= MAX_ROWS, "tool_evidence_budget_exceeded")
            created, delivered, attachments = False, False, set()
            filename, size = self.expected["filename"], len(self.expected["text"].encode("utf-8"))
            for row in rows:
                result = repository.lookup_by_identity(run_id, row["tool_call_id"])
                if result is None or result.capability_id not in {CREATE, DELIVER} or result.status != ToolExecutionStatus.SUCCEEDED:
                    continue
                projection = repository.project_evidence(str(result.execution_id), ToolEvidenceTier.T0)
                _check(projection.complete and projection.next_offset is None, "original_t0_incomplete")
                request = ToolExecutionRequest.model_validate(projection.content["request"])
                _check(request.run_id == run_id and request.tool_call_id == result.tool_call_id
                    and request.capability_id == result.capability_id, "original_execution_binding_invalid")
                if result.capability_id == CREATE:
                    _check(request.arguments == {"path": filename, "text": self.expected["text"]}
                        and result.output.get("created") is True and result.output.get("path") == filename
                        and result.output.get("size_bytes") == size, "original_created_fixture_mismatch")
                    created = True
                else:
                    _check(request.arguments.get("path") == filename
                        and request.arguments.get("filename", filename) == filename
                        and request.arguments.get("media_type", "file") == "file"
                        and result.output.get("status") == "queued_for_delivery"
                        and result.output.get("filename") == filename and result.output.get("size_bytes") == size
                        and len(result.response_attachments) == 1, "original_delivered_fixture_mismatch")
                    attachment = result.response_attachments[0]
                    _check(attachment.filename == filename and attachment.media_type.value == "file"
                        and attachment.size_bytes == size and attachment.metadata.get("source") == "android_ordinary_document",
                        "original_attachment_mismatch")
                    attachments.add(str(attachment.attachment_id))
                    delivered = True
            _check(created and delivered, "original_document_tools_missing")
            candidates = []
            for row in owner.app.runtime.inspect_run_responses(run_id):
                if row.response.kind.value != "progress" or row.status.value != "delivered":
                    continue
                for item in row.response.items:
                    if isinstance(item, ResponseAttachmentItem) and str(item.attachment.attachment_id) in attachments:
                        _check(str(row.response.run_id) == run_id and row.response.reply_target is not None
                            and row.response.reply_target.address.get("session_id") == session,
                            "original_attachment_target_changed")
                        candidates.append({"response_id": str(row.response_id), "attachment_id": str(item.attachment.attachment_id)})
            _check(1 <= len(candidates) <= MAX_ROWS, "progress_attachment_not_delivered")
            return json.dumps({"ok": True, "completed": True, "run_id": run_id, "filename": filename,
                "size_bytes": size, "create_verified": created, "delivery_verified": delivered,
                "progress_attachment_delivered": True, "attachments": candidates, "error_code": ""}, separators=(",", ":"))
        except ResponseAttachmentProbeError as error:
            return json.dumps({"ok": False, "error_code": str(error)})
        except Exception:
            return json.dumps({"ok": False, "error_code": "registered_response_attachment.original_readback_unavailable"})


def create_registered_response_attachment_probe_checked(bridge, state, expected_json):
    try:
        probe = RegisteredResponseAttachmentProbe(bridge, state, expected_json)
        return {"ok": True, "probe": probe, "error_code": "", "error_type": ""}
    except ResponseAttachmentProbeError as error:
        return {"ok": False, "probe": None, "error_code": str(error), "error_type": type(error).__name__}
    except Exception as error:
        return {"ok": False, "probe": None, "error_code": "registered_response_attachment.original_setup_unavailable",
            "error_type": type(error).__name__}
