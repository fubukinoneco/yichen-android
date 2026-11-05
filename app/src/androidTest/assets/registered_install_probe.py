"""Test-APK-only evidence on the currently UI-authenticated installation.

No replacement identity/owner, direct SQL mutation, fake source or forged ACK.
Ordinary input/delivery use MainActivity; opt-in formal admissions and steps use
the original module interfaces on that same owner and the approved batch guard.
"""
import hashlib
import hmac
from contextlib import ExitStack, contextmanager
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from business_chains_probe import (BusinessGuard, BASE, MODEL, MAX_REQUESTS, MAX_OUTPUT,
                                   PlaintextCredentialGuardError, PLAINTEXT_GUARD_CODES)

_state = {}
_ui_receipt_reader = None
_TERMINAL = {"completed", "failed", "cancelled", "timed_out"}
_TOOLS = {"xingshi_query", "xingshi_get_record", "yichen_search_tools",
          "yichen_describe_tool", "yichen_invoke_tool", "yichen_get_task",
          "beichen_outbound_send_text"}
_DIAGNOSTIC_OPERATIONS = frozenset({
    "preflight", "preflight_voice", "preflight_attachments", "preflight_automatic", "preflight_scheduled", "preflight_response_attachment", "guard", "guard_formal", "guard_inspiration",
    "guard_sequence", "guard_tool_author", "guard_managed", "guard_frontend", "guard_voice", "guard_attachments", "guard_automatic", "guard_scheduled", "guard_response_attachment",
    "catalog_reuse", "catalog_session_load", "register_session", "catalog_ready",
    "connected", "demand_connection", "runs", "run", "voice_prepare", "voice_settings",
    "voice_begin", "voice_arm", "voice_cancel_observe", "voice_observe", "voice_detach",
    "voice_restored", "voice_finish", "sequence_begin", "sequence_observe", "sequence_bind",
    "tool_author_begin", "tool_author_observe", "tool_author_bind", "tool_author_reuse_begin", "tool_author_reuse_observe",
    "sequence_reuse_begin", "sequence_reuse_observe", "managed_bind", "managed_reuse_begin", "managed_reuse_observe",
    "frontend_reuse_begin", "frontend_reuse_observe",
    "frontend_begin", "frontend_observe", "frontend_bind", "frontend_consent_observe",
    "managed_previous_cleanup", "managed_prepare", "managed_after_mcp_reconnect",
    "managed_begin", "managed_observe", "managed_cleanup", "memory", "delegation", "integrity",
    "channel_save_begin", "channel_save_before_save", "channel_save_saved", "channel_save_applied", "channel_save_restored",
    "attachments_observe", "attachments_storage",
    "automatic_begin", "automatic_observe",
    "scheduled_begin", "scheduled_creator_confirmation", "scheduled_bind", "scheduled_observe", "scheduled_delete",
})
_DIAGNOSTIC_STAGES = frozenset({"identity_scope", "preflight", "dispatch_scope", "fixture_read",
                                "owner_entry", "run_read", "binding_pin"})


class ProbeError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _check(value, code):
    if not value:
        raise ProbeError(code)


def set_ui_receipt_reader(reader):
    global _ui_receipt_reader
    _check(not _state and _ui_receipt_reader is None and reader is not None, "ui_receipt_reader_order_invalid")
    _ui_receipt_reader = reader


def _ui_final_snapshot(session, response_ids):
    if _ui_receipt_reader is not None:
        value = json.loads(_ui_receipt_reader.readRegisteredUiSnapshot(
            session, str(_state["ui"]), json.dumps(response_ids)))
        _check(isinstance(value, dict) and set(value) == {"source", "session_id", "label", "hidden", "texts", "receipts"}
            and value["source"] == "original_ConversationStore" and value["session_id"] == session
            and isinstance(value["label"], str) and value["hidden"] is False
            and isinstance(value["texts"], list) and len(value["texts"]) <= 1000
            and all(isinstance(text, str) for text in value["texts"])
            and isinstance(value["receipts"], dict) and set(value["receipts"]) == set(response_ids)
            and all(target is None or isinstance(target, str) for target in value["receipts"].values()),
            "ui_receipt_owner_snapshot_invalid")
        return set(value["texts"]), value["receipts"]
    # HOST_ONLY fixtures have one SQLite implementation, not the APK's Android UI owner.
    with _readonly(_state["ui"]) as db:
        texts = {row[0] for row in db.execute("SELECT text FROM ui_messages WHERE session_id=? AND role='HUB'", (session,))}
        receipts = {}
        for response_id in response_ids:
            row = db.execute("SELECT session_id FROM ui_deliveries WHERE response_id=?", (response_id,)).fetchone()
            receipts[response_id] = row[0] if row is not None else None
        return texts, receipts


def _formal_selection(raw):
    from registered_formal_chains_probe import TASK_KINDS
    value = json.loads(raw) if raw else list(TASK_KINDS)
    _check(isinstance(value, list) and value and
           value == [kind for kind in TASK_KINDS if kind in value], "formal_selection_invalid")
    return tuple(value)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        _check(key not in value, "duplicate_input_field")
        value[key] = item
    return value


def _formal_input(raw):
    from mobile_channel_catalog import MobileChannelCatalog
    config = json.loads(raw, object_pairs_hook=_unique_object)
    _check(isinstance(config, dict) and set(config) == {"schema_version", "channel", "model_id",
           "credential_value", "remember_credential", "allow_nonlocal"}, "invalid_channel_fields")
    _check(config["schema_version"] == "1.0" and config["remember_credential"] is False
           and config["allow_nonlocal"] is True, "unauthorized_channel")
    try:
        draft = MobileChannelCatalog._validate_definition(config["channel"])
    except (TypeError, ValueError):
        raise ProbeError("invalid_channel_definition") from None
    models = [model for model in draft.models if model.model_id == config["model_id"]]
    _check(draft.provider_id == "volcengine" and draft.adapter == "volcengine" and draft.channel_role == "chat"
           and draft.enabled is True and draft.base_url == BASE and draft.auth_kind == "bearer"
           and len(models) == 1 and models[0].provider_model == MODEL
           and "chat" in models[0].operations and "tool_calling" in models[0].capabilities,
           "unauthorized_channel")
    key = config["credential_value"]
    _check(isinstance(key, str) and 1 <= len(key) <= 4096 and key.strip(), "unauthorized_channel")
    _check(key not in json.dumps(draft.model_dump(mode="json")), "credential_in_channel_definition")
    return draft, config["model_id"], key


@contextmanager
def _readonly(path):
    _check(path.is_file() and not path.is_symlink(), "native_diagnostic_file_unavailable")
    resolved = path.resolve()
    if sys.platform == "win32" and resolved.drive.startswith("\\\\?\\") and len(resolved.drive) == 6:
        resolved = Path(resolved.drive[4:] + resolved.root, *resolved.parts[1:])
    connection = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True, timeout=2)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    try:
        yield connection
    finally:
        connection.close()


def _count(connection, table, where="1"):
    present = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    return int(connection.execute("SELECT count(*) FROM " + table + " WHERE " + where).fetchone()[0]) if present else 0


def _ui_digest(path, sessions=None):
    digest = hashlib.sha256()
    if _ui_receipt_reader is not None:
        value = json.loads(_ui_receipt_reader.readRegisteredUiPreservation(str(path), json.dumps(sessions)))
        _check(isinstance(value, dict) and set(value) == {"source", "session_ids", "rows"}
            and value["source"] == "original_ConversationStore" and isinstance(value["session_ids"], list)
            and all(isinstance(session, str) for session in value["session_ids"])
            and (sessions is None or value["session_ids"] == list(sessions)) and isinstance(value["rows"], list),
            "ui_preservation_owner_snapshot_invalid")
        size = 0
        for fields in value["rows"]:
            _check(isinstance(fields, list) and all(isinstance(field, list) and len(field) == 2
                and isinstance(field[0], str) and (field[1] is None or type(field[1]) in {str, int, float})
                for field in fields), "ui_preservation_owner_row_invalid")
            encoded = json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode()
            size += len(encoded)
            _check(size <= 32 * 1024 * 1024, "old_ui_integrity_budget_exceeded")
            digest.update(len(encoded).to_bytes(8, "big")); digest.update(encoded)
        return value["session_ids"], digest.hexdigest()
    with _readonly(path) as db:
        ids = [row[0] for row in db.execute("SELECT session_id FROM ui_conversations ORDER BY session_id")] if sessions is None else sessions
        size = 0
        for session in ids:
            for table, order in (("ui_conversations", "session_id"), ("ui_messages", "position"), ("ui_deliveries", "response_id")):
                for row in db.execute("SELECT * FROM " + table + " WHERE session_id=? ORDER BY " + order, (session,)):
                    # Native navigation saves the viewport. It is not conversation content.
                    # Keep draft, label, hidden state, offsets, messages and receipts strict.
                    fields = [(key, row[key]) for key in row.keys()
                              if table != "ui_conversations" or key not in {"scroll_y", "follow_bottom"}]
                    value = json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode()
                    size += len(value)
                    _check(size <= 32 * 1024 * 1024, "old_ui_integrity_budget_exceeded")
                    digest.update(len(value).to_bytes(8, "big")); digest.update(value)
    return ids, digest.hexdigest()


def _binding(snapshot):
    return tuple(snapshot[name] for name in ("identity_directory", "formal_person_id", "workspace_database_key",
                                            "native_principal_id", "auth_session_id", "generation", "device_id"))


def _retained_error(reason, entries=()):
    code = "preflight_retained_workbench_" + reason
    if entries:
        # The existing Kotlin failure channel preserves only error_code.
        code += ":" + json.dumps({"entries": list(entries)[:8]}, ensure_ascii=True, separators=(",", ":"))
    raise ProbeError(code)


def _retained_json(raw):
    try:
        def constant(_value):
            raise ValueError("nonfinite")
        return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=constant)
    except (ValueError, TypeError, ProbeError):
        _retained_error("invalid_json")


class _RetainedWorkbenchFiles:
    """Test-only, bounded metadata inventory and pinned reads of known records."""
    DIRECTORIES = frozenset({"", "v2_control", "v2_kernel", "v2_kernel/assets",
        "v2_kernel/assets/inputs", "v2_kernel/assets/outputs",
        "v2_kernel/business-history", "v2_kernel/current-artifacts",
        "v2_control/managed_assets", "v2_control/managed_assets/skills",
        "v2_control/managed_assets/skills/sha256"})
    MAX_ENTRIES = 4096
    MAX_FILE_BYTES = 8 * 1024 * 1024
    MAX_READ_BYTES = 32 * 1024 * 1024

    def __init__(self, root, stack):
        from core.yichen_llm_workbench.v2.store.store import _PinnedDirectoryAuthority, _PinnedRegularFileAuthority
        self.root, self.stack = root, stack
        self.directory_type, self.file_type = _PinnedDirectoryAuthority, _PinnedRegularFileAuthority
        self.authorities, self.read_bytes = {}, 0

    @staticmethod
    def signature(info):
        return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
                info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def authority(self, relative):
        if relative not in self.authorities:
            self.authorities[relative] = self.stack.enter_context(self.directory_type(
                (self.root / relative,), create=False, borrow_live_epoch=False))
        value = self.authorities[relative]
        value.verify()
        return value

    def directory_fd(self, relative, authority):
        return next(int(handle) for path, handle, _identity, _final in authority._handles
                    if path == self.root / relative)

    def scan(self):
        from core.yichen_llm_workbench.v2.store.store import TaskExecutionStore
        found, unknown = {}, []

        def visit(relative):
            authority = self.authority(relative)
            directory = self.root / relative
            found[relative] = self.signature(directory.lstat())
            target = directory if os.name == "nt" else self.directory_fd(relative, authority)
            with os.scandir(target) as iterator:
                for item in iterator:
                    if len(found) >= self.MAX_ENTRIES:
                        _retained_error("inventory_bound_exceeded")
                    name = (Path(relative) / item.name).as_posix()
                    # Windows DirEntry caches incomplete inode/link metadata.
                    info = (directory / item.name).lstat() if os.name == "nt" else item.stat(follow_symlinks=False)
                    found[name] = self.signature(info)
                    kind = "directory" if stat.S_ISDIR(info.st_mode) else "file" if stat.S_ISREG(info.st_mode) else "other"
                    redirected = stat.S_ISLNK(info.st_mode) or TaskExecutionStore._is_redirected_path(directory / item.name)
                    if redirected:
                        kind = "redirected"
                    known_file = (name in {"v2_control/settings.json", "v2_control/production-root-authority.lock",
                            "v2_control/managed_catalog.json"}
                        or relative == "v2_control/managed_assets/skills/sha256" and re.fullmatch(r"[0-9a-f]{64}\.md", item.name)
                        or relative == "v2_kernel/business-history" and re.fullmatch(r"[0-9a-f]{64}\.jsonl", item.name)
                        or relative == "v2_kernel/current-artifacts" and re.fullmatch(r"[0-9a-f]{64}-[0-9a-f]{64}\.bin", item.name))
                    if not redirected and kind == "directory" and name in self.DIRECTORIES:
                        visit(name)
                    elif not redirected and kind == "file" and info.st_nlink == 1 and known_file:
                        pass
                    else:
                        unknown.append({"name": name[:256], "type": kind})
            authority.verify()

        visit("")
        if unknown:
            # Keep the established gap code for unsupported producer layouts.
            raise ProbeError("preflight_native_workbench_catalog_port_missing:" +
                json.dumps({"entries": sorted(unknown, key=lambda item: item["name"])[:8]},
                    ensure_ascii=True, separators=(",", ":")))
        return found

    def read(self, relative, inventory):
        path = self.root / relative
        if relative.startswith("v2_kernel/current-artifacts/"):
            _retained_error("artifact_content_read_forbidden")
        size = inventory[relative][4]
        self.read_bytes += size
        if size > self.MAX_FILE_BYTES or self.read_bytes > self.MAX_READ_BYTES:
            _retained_error("read_bound_exceeded")
        parent = Path(relative).parent.as_posix()
        authority = self.authority(parent)
        if os.name == "nt":
            with self.file_type(path, max_bytes=self.MAX_FILE_BYTES, create_parent=False,
                                parent_authority=authority) as reader:
                before = self.signature(os.fstat(reader._file.fileno()))
                # Windows path/fd ctime semantics differ; compare each within its API.
                if before[:6] != inventory[relative][:6] or self.signature(path.lstat()) != inventory[relative]:
                    _retained_error("inventory_changed")
                payload = reader.read_bytes()
                if self.signature(os.fstat(reader._file.fileno())) != before:
                    _retained_error("inventory_changed")
        else:
            descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
                dir_fd=self.directory_fd(parent, authority))
            with os.fdopen(descriptor, "rb", buffering=0) as reader:
                before = os.fstat(reader.fileno())
                if not stat.S_ISREG(before.st_mode) or self.signature(before) != inventory[relative]:
                    _retained_error("inventory_changed")
                payload = reader.read(size + 1)
                if len(payload) != size or self.signature(os.fstat(reader.fileno())) != inventory[relative]:
                    _retained_error("inventory_changed")
        authority.verify()
        if self.signature(path.lstat()) != inventory[relative]:
            _retained_error("inventory_changed")
        return payload


def _retained_journal(raw, filename):
    from datetime import datetime
    from core.yichen_llm_workbench.v2.business_journal import BusinessJournal, _filename
    class Decoder:
        decode = BusinessJournal._decode
    decoder = Decoder()
    events, root, index, offset, ids = [], None, None, 0, set()
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n") or index is not None:
            _retained_error("journal_tail_invalid")
        value = _retained_json(line)
        if not isinstance(value, dict):
            _retained_error("journal_record_invalid")
        try:
            if "journal_index" in value:
                index = BusinessJournal._index(value, root)
            else:
                if type(value.get("schema")) is not int:
                    _retained_error("journal_record_invalid")
                event = decoder.decode(line, offset, root)
                root = event.location.root_execution_id
                if (event.location.sequence != len(events) + 1 or event.location.event_id in ids
                        or event.location.parent_execution_id is not None or event.location.execution_id != root):
                    _retained_error("journal_scope_or_sequence_invalid")
                if event.location.kind not in {"model_request", "model_response", "tool_request", "tool_result",
                        "external_outcome_unknown", "external_outcome_resolved"} and event.location.attempt_id is not None:
                    _retained_error("journal_attempt_scope_invalid")
                ids.add(event.location.event_id)
                events.append(event)
                if len(events) > 10000:
                    _retained_error("journal_record_bound_exceeded")
        except (ValueError, TypeError, KeyError, OverflowError):
            _retained_error("journal_record_invalid")
        offset += len(line)
    if not events or index is None:
        _retained_error("journal_not_closed")
    if (_filename(root) != filename or index[2] != len(events)
            or index[1] != max(datetime.fromisoformat(event.location.timestamp) for event in events)):
        _retained_error("journal_index_mismatch")
    return root, events


def _retained_task(events, scope, *, managed_skill_refs=(), skill_assets=None, used_skill_assets=None):
    from datetime import datetime
    from core.yichen_llm_workbench.v2.budget import BudgetLimitVector
    from core.yichen_llm_workbench.v2.contracts import TaskOriginEnvelope
    from core.yichen_llm_workbench.v2.measurements import MeasuredBudgetVector
    from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskSubmitRequest
    from core.yichen_llm_workbench.v2.task_runtime_history import CurrentTaskHistoryPort
    from core.yichen_llm_workbench.v2.task_runtime_ports import CurrentTaskPortService
    from core.yichen_llm_workbench.v2.task_runtime_tools import tool_outcome_is_resolved
    from core.yichen_llm_workbench.v2.tools.tool_attempt_records import ToolBackendOutcome
    from core.yichen_llm_workbench.v2.main_agent import TerminalProposal
    from core.yichen_llm_workbench.v2.contracts import canonical_sha256
    admitted, terminal, attempts, acknowledgements = None, None, {}, []
    remaining = None

    def tool_known(payload, attempt):
        if payload.get("error") == "tool_adapter_failed" and payload.get("outcome_known") is True:
            return True
        if set(payload) == {"error", "executed"} and payload["executed"] is False:
            return True
        outcome = ToolBackendOutcome.model_validate_json(json.dumps(payload))
        if outcome.attempt_ref != attempt:
            _retained_error("attempt_scope_mismatch")
        return tool_outcome_is_resolved(outcome)

    for event in events:
        location, payload = event.location, event.payload
        kind, attempt = location.kind, location.attempt_id
        if kind == "task_admitted":
            if set(payload) != {"request", "display", "origin", "created_at", "origin_kind", "caller_ref"}:
                _retained_error("admission_record_invalid")
            if admitted is not None or terminal is not None or attempts:
                _retained_error("duplicate_or_late_admission")
            origin = TaskOriginEnvelope.model_validate_json(json.dumps(payload["origin"]))
            request = StandardTaskSubmitRequest.model_validate_json(json.dumps(payload["request"]))
            expected = {"port:beichen": ("beichen", "beichen:android"),
                        "port:component-inspiration": ("component", "component:yichen.inspiration_generator")}
            if request.task_port_ref not in expected:
                from mobile_sequence_managed_nodes import _identifier
                context = request.context
                skill_ref = context.get("skill_ref")
                if not isinstance(skill_ref, str) or not skill_ref.startswith("android:skill-source:"):
                    _retained_error("managed_skill_source_unproven")
                skill_id = _identifier(skill_ref[len("android:skill-source:"):])
                entry_ref = "android:skill:" + skill_id
                digest = context.get("skill_source_sha256")
                # These are the exact original managed Skill caller/port and
                # submit bindings, not permission inferred from a prefix.
                caller = "sequence-skill-" + canonical_sha256(entry_ref)[:24]
                if (entry_ref not in managed_skill_refs or origin.authenticated is not True
                        or set(context) != {"skill_ref", "skill_source_sha256", "output_schema"}
                        or skill_assets is None or not isinstance(digest, str) or digest not in skill_assets
                        or request.goal != skill_assets[digest]
                        or not isinstance(request.external_task_ref, str)
                        or not request.external_task_ref.startswith("sequence-skill:")
                        or request.caller_idempotency_key != request.external_task_ref):
                    _retained_error("managed_skill_source_unproven")
                expected["port:" + caller] = ("beichen", "beichen:android:" + caller)
                if used_skill_assets is not None:
                    used_skill_assets.add(digest)
            if (origin.owner.owner_namespace != "yichen.android" or origin.owner.owner_id != scope.person_id
                    or request.task_port_ref not in expected or origin.beichen_consultation_allowed
                    or (origin.origin_kind.value, origin.caller_ref) != expected[request.task_port_ref]
                    or (payload.get("origin_kind"), payload.get("caller_ref")) != expected[request.task_port_ref]):
                _retained_error("task_owner_scope_mismatch")
            admitted = event
        elif admitted is None:
            _retained_error("missing_admission")
        elif kind in {"model_request", "tool_request"}:
            if terminal is not None or attempt in attempts:
                _retained_error("late_or_duplicate_attempt")
            if kind == "tool_request" and (payload.get("execution_id") != location.execution_id
                    or payload.get("attempt_ref") != attempt or payload.get("step_id") != attempt):
                _retained_error("attempt_scope_mismatch")
            attempts[attempt] = {"kind": kind.split("_")[0], "pending": True,
                                 "transport_call_id": payload.get("transport_call_id")}
        elif kind in {"model_response", "tool_result", "external_outcome_unknown"}:
            if terminal is not None:
                _retained_error("late_attempt_outcome")
            item = attempts.get(attempt)
            target = "tool" if kind == "tool_result" else "model"
            known = (tool_known(payload, attempt) if target == "tool" else
                kind == "model_response" and (payload.get("physically_started") is False or
                    payload.get("body_complete") is True and type(payload.get("status_code")) is int
                    and 100 <= payload["status_code"] <= 599))
            if item is None:
                not_started = (payload.get("physically_started") is False if target == "model" else
                    payload.get("executed") is False or payload.get("error") == "tool_adapter_failed"
                    and payload.get("outcome_known") is True)
                if kind != "external_outcome_unknown" and not (known and not_started):
                    _retained_error("attempt_request_missing")
                item = attempts.setdefault(attempt, {"kind": target, "pending": True})
            if item["kind"] != target or not item["pending"]:
                _retained_error("attempt_outcome_conflict")
            item["pending"] = not known
            if (kind == "model_response" and not known
                    and set(payload) == {"transport_call_id", "status_code", "body", "body_complete", "error"}
                    and type(payload.get("transport_call_id")) is str and payload["transport_call_id"]
                    and payload["transport_call_id"] == item.get("transport_call_id")
                    and payload["status_code"] is None and payload["body"] is None
                    and payload["body_complete"] is False
                    and payload["error"] == {"type": "ProviderExecutionError", "code": "llm.provider_generation_timeout"}):
                item["local_timeout_candidate"] = True
        elif kind == "external_outcome_resolved":
            item = attempts.get(attempt)
            if (item is None or not item["pending"] or item["kind"] != "tool"
                    or payload.get("kind") != "tool" or not tool_known(payload.get("outcome", {}), attempt)):
                _retained_error("resolution_unproven")
            item["pending"] = False
            if terminal is not None:
                remaining -= 1
                if remaining < 0:
                    _retained_error("responsibility_count_mismatch")
        elif kind == "task_terminal":
            if terminal is not None or type(payload.get("open_responsibilities")) is not int:
                _retained_error("terminal_invalid")
            flags = {"acceptance_coverage_verified", "required_evidence_committed", "structured_self_review_committed"}
            if (set(payload) != {"disposition", "summary", "finalized_at", "terminal", "usage", "artifacts",
                    "errors", "evidence", "child_reply_budget", "open_responsibilities", *flags}
                    or any(type(payload[flag]) is not bool for flag in flags)):
                _retained_error("terminal_record_invalid")
            child_budget = payload["child_reply_budget"]
            if (not isinstance(child_budget, dict) or set(child_budget) != {"granted", "used", "unused", "provider_funded_usage"}
                    or any(type(child_budget[name]) is not int or child_budget[name] != 0
                        for name in ("granted", "used", "unused"))):
                _retained_error("child_responsibility_unproven")
            BudgetLimitVector.model_validate_json(json.dumps(child_budget["provider_funded_usage"]))
            if payload["terminal"] is not None:
                TerminalProposal.model_validate_json(json.dumps(payload["terminal"]))
            elif payload["disposition"] == "completed":
                _retained_error("terminal_report_unproven")
            remaining = payload["open_responsibilities"]
            # Original model FAILED is emitted only after physical_finished and
            # consume_terminal. Remote generation remains unknown, not successful.
            if (remaining == 0 and payload["disposition"] == "failed" and payload["terminal"] is None
                    and payload["summary"] == "Task stopped: provider_failed"
                    and payload["errors"] == [{"code": "CurrentTaskError",
                        "sanitized_summary": "Task stopped: provider_failed", "retryable": False}]
                    and payload["errors"][0]["retryable"] is False):
                for item in attempts.values():
                    if item.get("local_timeout_candidate"):
                        item["pending"] = False
                        item["remote_outcome_unknown"] = True
            if remaining < sum(item["pending"] for item in attempts.values()):
                _retained_error("responsibility_count_mismatch")
            MeasuredBudgetVector.model_validate_json(json.dumps(payload["usage"]))
            terminal = event
        elif kind == "terminal_report_ack":
            if terminal is None:
                _retained_error("ack_before_terminal")
            acknowledgements.append(event)
        elif kind not in {"task_cancelled", "consultation", "usage"} or terminal is not None:
            _retained_error("unsupported_history_event")
    if terminal is None:
        _retained_error("admission_not_terminal")
    if remaining != 0 or any(item["pending"] for item in attempts.values()):
        _retained_error("attempt_or_responsibility_unresolved")
    session = CurrentTaskHistoryPort._from_events(admitted, terminal)
    if (session.created_at.tzinfo is None or session.finalized_at.tzinfo is None
            or not session.created_at <= datetime.fromisoformat(admitted.location.timestamp)
                <= session.finalized_at <= datetime.fromisoformat(terminal.location.timestamp)):
        _retained_error("terminal_time_invalid")
    report = CurrentTaskPortService.report(session)
    if report is None or report.terminal_disposition.value == "completed" and not all((
            report.acceptance_coverage_verified, report.required_evidence_committed, report.structured_self_review_committed)):
        _retained_error("terminal_report_unproven")
    return session, report, acknowledgements, len(attempts), sum(
        bool(item.get("remote_outcome_unknown")) for item in attempts.values())


def _retained_workbench_inventory(root, scope):
    from datetime import datetime
    from workbench_bootstrap import bootstrap_workbench
    bootstrap_workbench()
    from workbench_filesystem import install_posix_directory_handles
    install_posix_directory_handles()
    from core.yichen_llm_workbench.v2.control_settings import ControlSettingsAuthorityDocument
    from core.yichen_llm_workbench.v2.config import WorkbenchV2Settings
    from core.yichen_llm_workbench.v2.management_catalog import (
        ManagedSkillEntry, _ManagedCatalogAuthorityDocument, _validate_skill_content,
    )
    try:
        info = root.lstat()
    except FileNotFoundError:
        return {"complete": True, "journal_roots": 0, "terminal_tasks": 0, "accepted_reports": 0,
                "artifact_entries": 0, "artifact_contents_read": False, "execution_restored": False,
                "historical_remote_model_outcomes_unknown": 0}
    if not stat.S_ISDIR(info.st_mode) or root.is_symlink():
        _retained_error("root_redirected")
    try:
        with ExitStack() as stack:
            files = _RetainedWorkbenchFiles(root, stack)
            inventory = files.scan()
            managed_path = "v2_control/managed_catalog.json"
            managed = None
            if managed_path in inventory:
                raw = files.read(managed_path, inventory)
                _retained_json(raw)
                managed = _ManagedCatalogAuthorityDocument.model_validate_json(raw)
            skill_assets, current_skill_assets, used_skill_assets = {}, set(), set()
            managed_skill_refs = set()
            if managed is not None:
                managed_skill_refs.update(item.entry_ref for item in managed.catalog.entries if isinstance(item, ManagedSkillEntry))
                managed_skill_refs.update(item.entry_ref for item in managed.apply_receipts if item.mutation_kind == "put_skill")
            for path in sorted(inventory):
                if path.startswith("v2_control/managed_assets/skills/sha256/"):
                    raw = files.read(path, inventory)
                    digest = Path(path).stem
                    text = raw.decode("utf-8", errors="strict")
                    _validate_skill_content(text)
                    if hashlib.sha256(raw).hexdigest() != digest:
                        _retained_error("managed_asset_changed")
                    skill_assets[digest] = text
            if skill_assets and managed is None:
                _retained_error("managed_asset_source_unproven")
            if managed is not None:
                for entry in managed.catalog.entries:
                    if isinstance(entry, ManagedSkillEntry):
                        text = skill_assets.get(entry.content_sha256)
                        if text is None or len(text.encode("utf-8")) != entry.content_bytes:
                            _retained_error("managed_asset_changed")
                        current_skill_assets.add(entry.content_sha256)
            settings_path = "v2_control/settings.json"
            if settings_path in inventory:
                raw = files.read(settings_path, inventory)
                value = _retained_json(raw)
                settings = (ControlSettingsAuthorityDocument.model_validate_json(raw).settings
                    if value.get("document_kind") == "workbench_control_settings_authority"
                    else WorkbenchV2Settings.model_validate_json(raw))
                if settings.allowed_child_model_refs or settings.child_slots_per_main != 0 or settings.active_main_slots != 1:
                    _retained_error("settings_not_parent_only")
            lock = "v2_control/production-root-authority.lock"
            if lock in inventory and inventory[lock][4] != 1:
                _retained_error("authority_marker_invalid")
            tasks, acks, roots, attempt_count, remote_unknown_count = {}, [], set(), 0, 0
            for path in sorted(inventory):
                if path.startswith("v2_kernel/business-history/"):
                    execution, events = _retained_journal(files.read(path, inventory), Path(path).name)
                    if execution in roots:
                        _retained_error("duplicate_journal_root")
                    roots.add(execution)
                    if events[0].location.kind == "terminal_report_ack":
                        if not re.fullmatch(r"history-ack:[0-9a-f]{32}", execution) or any(
                                event.location.kind != "terminal_report_ack" for event in events):
                            _retained_error("ack_journal_unproven")
                        acks.extend(events)
                    else:
                        session, report, receipts, count, remote_unknown = _retained_task(events, scope,
                            managed_skill_refs=managed_skill_refs, skill_assets=skill_assets, used_skill_assets=used_skill_assets)
                        if report.report_ref in tasks:
                            _retained_error("duplicate_terminal_report")
                        tasks[report.report_ref] = (session, report)
                        acks.extend(receipts)
                        attempt_count += count
                        remote_unknown_count += remote_unknown
            if roots and not {"v2_control", settings_path, lock, "v2_kernel", "v2_kernel/assets",
                    "v2_kernel/assets/inputs", "v2_kernel/assets/outputs", "v2_kernel/business-history",
                    "v2_kernel/current-artifacts"}.issubset(inventory):
                _retained_error("producer_layout_incomplete")
            accepted = set()
            for ack in acks:
                value = ack.payload
                fields = {"report_ref", "disposition", "request_sha256", "acknowledged_at_unix_ms"}
                if ack.location.root_execution_id.startswith("history-ack:"):
                    fields.add("target_root_execution_id")
                if set(value) != fields:
                    _retained_error("ack_record_invalid")
                match = tasks.get(value.get("report_ref"))
                if match is None:
                    _retained_error("ack_report_missing")
                session, report = match
                target = value.get("target_root_execution_id", ack.location.root_execution_id)
                if (target != session.spec.root_execution_id or report.report_ref in accepted
                        or value.get("disposition") != "accepted"
                        or type(value.get("acknowledged_at_unix_ms")) is not int
                        or value["acknowledged_at_unix_ms"] < report.finalized_at_unix_ms
                        or value["acknowledged_at_unix_ms"] > int(datetime.fromisoformat(
                            ack.location.timestamp).timestamp() * 1000)
                        or re.fullmatch(r"[0-9a-f]{64}", value.get("request_sha256", "")) is None):
                    _retained_error("ack_scope_or_identity_invalid")
                accepted.add(report.report_ref)
            if accepted != set(tasks):
                _retained_error("terminal_ack_missing")
            if set(skill_assets) - current_skill_assets - used_skill_assets:
                _retained_error("managed_asset_source_unproven")
            scopes = {hashlib.sha256(session.spec.execution_id.encode()).hexdigest() for session, _report in tasks.values()}
            artifacts = [path for path in inventory if path.startswith("v2_kernel/current-artifacts/")]
            if any(Path(path).name.split("-")[0] not in scopes for path in artifacts):
                _retained_error("artifact_owner_unproven")
            if files.scan() != inventory:
                _retained_error("inventory_changed")
            return {"complete": True, "journal_roots": len(roots), "terminal_tasks": len(tasks),
                "accepted_reports": len(accepted), "settled_attempts": attempt_count, "artifact_entries": len(artifacts),
                    "historical_remote_model_outcomes_unknown": remote_unknown_count,
                "artifact_contents_read": False, "artifact_content_integrity_verified": False, "execution_restored": False}
    except ProbeError:
        raise
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        _retained_error("record_or_filesystem_unproven")


def _scope(bridge):
    identity = bridge._require_identity()
    snapshot = identity.status()
    _check(snapshot.get("authenticated") is True and _binding(snapshot) == _state["binding"], "identity_scope_changed")
    host = bridge._formal_host
    _check(host is not None, "formal_host_unavailable")
    host.governance.authorize(host.scope, action="formal_memory.read")
    _check(host.governance.status()["beichen_core_enabled"] == _state["core"], "core_eligibility_changed")
    return host


def _workbench_fixture_state(bridge, host):
    """Read the independent fixture precondition without creating its owner."""
    root = host.database.path.parent
    path = root / "workbench-channels" / "catalog.sqlite3"
    if path.exists():
        with _readonly(path) as db:
            row = db.execute("SELECT person_id,workspace_id FROM mobile_channel_state WHERE singleton=1").fetchone()
            _check(row is not None and tuple(row) == (host.scope.person_id, host.scope.workspace_id),
                   "fixture_workbench_scope_mismatch")
            _check(all(_count(db, table) == 0 for table in (
                "mobile_channels", "mobile_channel_bindings", "mobile_channel_protected_credentials",
                "mobile_channel_vault_cleanup")), "fixture_workbench_catalog_not_empty")
    lifecycle = root / "workbench" / "mobile_runtime.sqlite3"
    if lifecycle.exists():
        with _readonly(lifecycle) as db:
            row = db.execute("SELECT person_id,workspace_id,enabled,cleanup_unknown FROM mobile_workbench_lifecycle WHERE singleton=1").fetchone()
            _check(row is not None and tuple(row[:2]) == (host.scope.person_id, host.scope.workspace_id),
                   "fixture_workbench_scope_mismatch")
            _check(row["enabled"] == 0 and row["cleanup_unknown"] == 0, "fixture_workbench_not_cleanly_off")
    owner = getattr(bridge, "_workbench_owner", None)
    if owner is not None:
        snapshot = owner.snapshot()
        _check(owner.formal_host is host and not snapshot["enabled"]
               and snapshot["phase"] == "off"
               and not snapshot["cancellation_pending"] and not snapshot["cleanup_unknown"]
               and not snapshot["publication_pending"] and not owner.available,
               "fixture_workbench_not_cleanly_off")
    return {"workbench_off": True, "workbench_catalog_empty": True,
            "workbench_runtime_created": False}


def _catalog_inventory(path, scope, *, voice=False):
    if not path.exists():
        return None
    with _readonly(path) as db:
        _check(_count(db, "mobile_channel_protected_credentials") == 0
               and _count(db, "mobile_channel_vault_cleanup") == 0,
               "preflight_existing_protected_credentials")
        state = db.execute("SELECT * FROM mobile_channel_state WHERE singleton=1").fetchone()
        _check(state is not None and state["person_id"] == scope.person_id
               and state["workspace_id"] == scope.workspace_id, "preflight_catalog_scope_mismatch")
        channels = [dict(row) for row in db.execute("SELECT * FROM mobile_channels ORDER BY channel_id")]
        bindings = [dict(row) for row in db.execute("SELECT * FROM mobile_channel_bindings ORDER BY owner,role")]
        if voice:
            from mobile_speech import BUILTIN_SPEECH_CHANNEL_ID, BUILTIN_SPEECH_MODELS
            for row in bindings:
                if row["channel_id"] == BUILTIN_SPEECH_CHANNEL_ID:
                    _check(row["owner"] == "beichen" and row["role"] in BUILTIN_SPEECH_MODELS
                           and row["model_id"] == BUILTIN_SPEECH_MODELS[row["role"]],
                           "preflight_voice_builtin_binding_invalid")
        else:
            active_bindings = [row for row in bindings if row["owner"] == "beichen"]
            _check(len(channels) <= 1 and len(active_bindings) <= 1
                   and (channels or not active_bindings), "preflight_existing_channel_catalog")
        return {"state": dict(state), "channels": channels, "bindings": bindings}


def _verify_catalog_reuse(bridge, definition, model_id):
    from mobile_channel_catalog import ProviderChannelDraft
    host = _scope(bridge)
    voice = _state.get("voice_catalog") is True
    inventory = _catalog_inventory(_state["root"] / "shared-channels" / "catalog.sqlite3", host.scope, voice=voice)
    previous = _state["catalog_inventory"]
    if previous is None and inventory is not None:
        _check(not inventory["channels"] and not inventory["bindings"]
               and inventory["state"]["revision"] == 1
               and inventory["state"]["local_allowed"] == inventory["state"]["nonlocal_allowed"] == 0,
               "preflight_catalog_changed")
    else:
        _check(inventory == previous, "preflight_catalog_changed")
    expected = ProviderChannelDraft.model_validate_json(
        json.dumps(definition, allow_nan=False, separators=(",", ":"))).model_dump(mode="json")
    rows = inventory["channels"] if inventory is not None else []
    if not rows:
        _check(not voice, "preflight_voice_original_chat_configuration_required")
        return {"catalog_empty": True, "expected_credential_generation": 0}
    identifier = expected["channel_id"]
    selected_rows = [row for row in rows if row["channel_id"] == identifier] if voice else rows
    _check(len(selected_rows) == 1, "preflight_catalog_definition_mismatch")
    actual = ProviderChannelDraft.model_validate_json(selected_rows[0]["definition_json"]).model_dump(mode="json")
    _check(actual == expected, "preflight_catalog_definition_mismatch")
    bindings = {(row["owner"], row["role"]): (row["channel_id"], row["model_id"])
                for row in inventory["bindings"]}
    bindings = {key: value for key, value in bindings.items() if key[0] == "beichen"}
    expected_bindings = {("beichen", "primary_chat"): (identifier, model_id)}
    _check(all(bindings.get(key) == value for key, value in expected_bindings.items()) if voice else
           bindings == expected_bindings, "preflight_catalog_bindings_mismatch")
    _check((inventory["state"]["local_allowed"] in (0, 1) if voice else inventory["state"]["local_allowed"] == 0)
           and inventory["state"]["nonlocal_allowed"] == 1, "preflight_catalog_permissions_mismatch")
    generation = selected_rows[0]["credential_generation"]
    _check(type(generation) is int and generation > 0, "preflight_catalog_generation_invalid")
    return {"catalog_empty": False, "expected_credential_generation": generation,
            "definition_preserved": True, "bindings_preserved": True, "permissions_preserved": True}


def _runtime_preflight_inventory(bridge, host, root, connection):
    """Exclude only individually verified discarded work; never turn it into ACK."""
    nonterminal = _count(connection, "runs", "status NOT IN ('completed','failed','cancelled','timed_out')")
    responses = {row["response_id"]: row["run_id"] for row in connection.execute(
        "SELECT response_id,run_id FROM response_outbox WHERE status != 'delivered' LIMIT 257")}
    tasks = {row["task_id"]: row["owner_run_id"] for row in connection.execute(
        "SELECT task_id,owner_run_id FROM agent_tasks WHERE status='waiting' OR feedback_accepted_at IS NULL LIMIT 257")}
    tools = {row["execution_id"]: row["run_id"] for row in connection.execute(
        "SELECT execution_id,run_id FROM tool_executions WHERE status IN ('reserved','uncertain','confirmation_required') LIMIT 257")}
    _check(max(len(responses), len(tasks), len(tools)) <= 256, "preflight_unfinished_inventory_bound")
    discarded_responses, cancelled_tasks, abandoned_tools = set(), set(), set()
    candidates = set(responses.values()) | set(tasks.values()) | set(tools.values())
    audited_runs = 0
    if candidates and connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_cold_start_abandoned_runs'").fetchone():
        admission = getattr(bridge, "_process_admission", None)
        _check(admission is not None, "preflight_native_cold_start_required")
        admission.require_ready(host)
        from mobile_cold_start import read_cold_start_runtime_record
        for run_id in sorted(candidates):
            record = read_cold_start_runtime_record(root, host, connection, run_id)
            if record is None:
                continue
            _check(record["verified"] is True and record["run_id"] == run_id and
                   record["workspace_id"] == host.scope.workspace_id, "preflight_abandonment_scope_invalid")
            audited_runs += 1
            for item in record["responses"]:
                if responses.get(item["response_id"]) == run_id:
                    discarded_responses.add(item["response_id"])
            for item in record["agent_tasks"]:
                if tasks.get(item["task_id"]) == run_id:
                    cancelled_tasks.add(item["task_id"])
            for item in record["tool_executions"]:
                if tools.get(item["execution_id"]) == run_id:
                    abandoned_tools.add(item["execution_id"])
        admission.require_ready(host)
    counts = {"nonterminal_runs": nonterminal,
              "unacked_responses": len(responses) - len(discarded_responses),
              "pending_tasks": len(tasks) - len(cancelled_tasks),
              "uncertain_tools": len(tools) - len(abandoned_tools)}
    _check(not any(counts.values()), "preflight_existing_unfinished_business")
    return {**counts, "cold_start_audited_runs": audited_runs,
            "discarded_responses_not_acked": len(discarded_responses),
            "cancelled_tasks_not_feedback_acked": len(cancelled_tasks),
            "abandoned_tool_effects_unknown": len(abandoned_tools)}


def _preflight(bridge, expected_root, token, *, voice=False):
    _check(re.fullmatch(r"[a-f0-9-]{36}", token) is not None and not _state, "invalid_probe_initialization")
    _check(bridge._identity_root == Path(expected_root).resolve(), "wrong_registered_installation")
    _check(bridge._owner is None, "preflight_existing_model_activity")
    snapshot = bridge._require_identity().status()
    _check(snapshot.get("authenticated") is True and not snapshot.get("backup_confirmation_required"), "ui_unlock_and_backup_required")
    host = bridge._formal_host
    _check(host is not None and host.app is None, "preflight_existing_model_activity")
    host.governance.authorize(host.scope, action="formal_memory.read")
    root = host.database.path.parent
    runtime_db = root / "runtime_state" / "beichen_hub" / "runtime_state.sqlite3"
    old_runs = set()
    counts = {}
    if runtime_db.exists():
        with _readonly(runtime_db) as db:
            counts = _runtime_preflight_inventory(bridge, host, root, db)
            old_runs = {row[0] for row in db.execute("SELECT run_id FROM runs")}
    with _readonly(host.database.path) as db:
        _check(_count(db, "mobile_inspiration_rounds", "acked=0") == 0, "preflight_existing_inspiration")
    bindings = root / "beichen-workbench" / "bindings.sqlite3"
    if bindings.exists():
        with _readonly(bindings) as db:
            _check(_count(db, "workbench_bindings", "acknowledged=0") == 0, "preflight_existing_workbench_feedback")
    catalog = root / "shared-channels" / "catalog.sqlite3"
    catalog_inventory = _catalog_inventory(catalog, host.scope, voice=voice)
    workbench_fixture = _workbench_fixture_state(bridge, host)
    ui = Path(snapshot["identity_directory"]) / "ui" / "conversations.sqlite3"
    old_sessions, digest = _ui_digest(ui)
    _state.update(binding=_binding(snapshot), core=host.governance.status()["beichen_core_enabled"],
                  root=root, runtime_db=runtime_db, ui=ui, old_runs=old_runs, old_sessions=old_sessions,
                  old_digest=digest, sessions=set(), runs=set(), token=token, guard=None,
                  catalog_inventory=catalog_inventory, voice_catalog=voice,
                  previous_logging=logging.root.manager.disable)
    return {"authenticated": True, "formal_ready": True, "existing_sessions": len(old_sessions),
            "preflight_scope": "beichen_sqlite_idle_and_independent_workbench_off_empty",
            "legacy_workbench_history_not_replayed": True,
            "recovery_validated": False, **workbench_fixture, **counts}


def _delegation_binding(owner, run_id):
    path = _state["root"] / "beichen-workbench" / "bindings.sqlite3"
    with _readonly(path) as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM workbench_bindings")
                if json.loads(row["binding_json"])["request"]["owner_run_id"] == run_id]
    _check(len(rows) <= 1, "delegation_duplicate_submissions")
    if not rows:
        return None
    row = rows[0]
    if not row["acknowledged"]:
        return row
    task = owner.app.runtime_state.agent_tasks.get_task(row["local_task_id"])
    _check(task is not None and task.owner_run_id == run_id and task.task_kind == "workbench_task"
           and task.status.value == "succeeded" and task.terminal_disposition == "completed"
           and task.feedback_accepted_at is not None and task.logical_work_thread_ref is not None,
           "delegation_terminal_failed")
    from core.yichen_llm_workbench.v2.terminal_reports import TerminalReport
    report = TerminalReport.model_validate_json(row["report_json"])
    _check(report.execution_ref == row["execution_ref"] and report.terminal_disposition.value == "completed"
           and report.acceptance_coverage_verified and report.required_evidence_committed
           and report.structured_self_review_committed,
           "delegation_report_scope_mismatch")
    with _readonly(path) as db:
        feedback = db.execute("SELECT run_id FROM workbench_feedback_runs WHERE local_task_id=?", (row["local_task_id"],)).fetchall()
    _check(len(feedback) == 1, "delegation_feedback_not_unique")
    callback_id = feedback[0][0]
    callback = owner.app.runtime_state.run_repository.get(callback_id)
    original = owner.app.runtime_state.run_repository.get(run_id)
    _check(callback.root_event.session.session_id == original.root_event.session.session_id
           and owner.workbench_gateway.registered_feedback_owner(callback_id, callback) == run_id,
           "delegation_feedback_not_registered")
    return {**row, "callback_id": callback_id, "terminal_result": report.result_summary}


def _proactive_delivery_proof(owner, session, callback_id, expected_result):
    from mobile_conversation_routes import INTENT_METADATA
    deliveries = [item for item in owner.app.runtime.inspect_run_responses(callback_id)
                  if item.response is not None and INTENT_METADATA in item.response.metadata]
    count, acked, visible, result_count, ids = len(deliveries), 0, 0, 0, []
    with _readonly(_state["ui"]) as db:
        target = db.execute("SELECT hidden FROM ui_conversations WHERE session_id=?", (session,)).fetchone()
        _check(target is not None and target[0] == 0, "delegation_target_not_visible")
        previews = {row[0] for row in db.execute("SELECT text FROM ui_messages WHERE session_id=? AND role='HUB'", (session,))}
        for item in deliveries:
            intent = owner.native_outbound.validate_delivery(str(item.response_id))
            _check(intent.origin_run_id == callback_id and item.response.reply_target.address.get("session_id") == session,
                   "delegation_proactive_target_changed")
            _check(intent.status.value not in {"failed", "cancelled", "publication_uncertain", "quarantined"},
                   "delegation_proactive_delivery_failed")
            if expected_result in intent.text:
                result_count += 1
            receipt = db.execute("SELECT session_id FROM ui_deliveries WHERE response_id=?", (str(item.response_id),)).fetchone()
            if receipt is not None:
                _check(receipt[0] == session, "ui_delivery_original_target_changed")
                if intent.text in previews:
                    visible += 1
            if item.status.value == "delivered" and intent.status.value == "acked":
                _check(len(intent.segments) == 1 and intent.segments[0].status.value == "acked"
                       and intent.segments[0].platform_receipt_id == str(item.response_id), "delegation_proactive_receipt_invalid")
                acked += 1
            ids.append(str(item.response_id))
    return {"proactive_delivery_count": count, "proactive_acked_count": acked,
            "proactive_ui_receipt_and_preview_count": visible, "proactive_response_ids": ids,
            "proactive_contains_terminal_result": result_count > 0,
            "proactive_ui_delivery_verified": count > 0 and count == acked == visible and result_count > 0}


def _run(bridge, session, run_id):
    from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_IN_PROGRESS, HubRuntimeError

    _check(session in _state["sessions"], "diagnostic_session_not_test_owned")
    owner = bridge._require_owner()
    host = _scope(bridge)
    record = owner.app.runtime_state.run_repository.get(run_id)
    _check(record.root_event.session.session_id == session and run_id not in _state["old_runs"], "diagnostic_run_not_test_owned")
    expected = host.governance.trusted_host_scope(session)
    _check(record.root_event.source.metadata.get("beichen_trusted_host_scope") == expected, "diagnostic_run_scope_mismatch")
    if record.root_event.metadata.get("beichen_agent_task_feedback") is True:
        registered = owner.workbench_gateway.registered_feedback_owner(run_id, record)
        _check(registered in _state["runs"], "diagnostic_feedback_not_registered")
    _state["runs"].add(run_id)
    deliveries = owner.app.runtime.inspect_run_responses(run_id)
    final = [item for item in deliveries if item.response is not None and item.response.kind.value == "final"]
    for item in final:
        _check(str(item.response.run_id) == run_id and item.response.reply_target is not None
               and item.response.reply_target.address.get("session_id") == session, "final_reply_target_mismatch")
    receipt_count = 0
    final_preview = bool(final)
    if final:
        previews, receipts = _ui_final_snapshot(session, [str(item.response_id) for item in final])
        for item in final:
            target = receipts[str(item.response_id)]
            if target is not None:
                _check(target == session, "ui_delivery_original_target_changed")
                receipt_count += 1
            texts = [part.text for part in item.response.items if getattr(part, "kind", None) == "text" and part.text.strip()]
            final_preview = final_preview and bool(texts) and all(text in previews for text in texts)
    tool_names = set()
    with _readonly(_state["runtime_db"]) as db:
        calls = db.execute("SELECT tool_call_id FROM tool_executions WHERE run_id=? AND result_payload IS NOT NULL", (run_id,)).fetchall()
    for call in calls:
        try:
            result = owner.app.runtime_state.tool_executions.lookup_by_identity(run_id, call[0])
        except HubRuntimeError as error:
            # Original human continuation can reopen a selected result between
            # these reads. It is unfinished, never a successful tool or ACK.
            if error.code == HUB_CAPABILITY_EXECUTION_IN_PROGRESS and record.state.status.value not in _TERMINAL:
                continue
            raise
        if result is not None and result.status.value == "succeeded" and result.llm_name in _TOOLS:
            tool_names.add(result.llm_name)
    handoff = False
    if record.state.status.value == "completed" and record.state.completion_reason == "later_same_path_input":
        binding = _delegation_binding(owner, run_id)
        handoff = binding is not None and "callback_id" in binding
    return {"run_id": run_id, "session_id": session, "run_status": record.state.status.value,
            "completion_reason": record.state.completion_reason, "verified_delegation_handoff": handoff,
            "final_count": len(final), "final_acked": bool(final) and all(item.status.value == "delivered" for item in final),
            "ui_receipt_count": receipt_count, "final_preview_matches": final_preview,
            "recall_marker_in_final": any(_state["marker"] in getattr(part, "text", "") for item in final for part in item.response.items),
            "successful_tools": sorted(tool_names)}


def _dispatch(bridge, operation, first, second, *, diagnostics=None):
    diagnostics = {} if diagnostics is None else diagnostics
    diagnostics["diagnostic_stage"] = "dispatch_scope"
    host = _scope(bridge)
    if operation in {"guard", "guard_formal", "guard_inspiration", "guard_sequence", "guard_tool_author", "guard_managed", "guard_frontend", "guard_voice", "guard_attachments", "guard_automatic", "guard_scheduled", "guard_response_attachment"}:
        draft, model_id, key = _formal_input(first)
        _check(_state["guard"] is None and bridge._owner is None, "guard_install_order_invalid")
        logging.disable(logging.CRITICAL)
        if operation == "guard_formal":
            from registered_formal_budget import RegisteredFormalBudget
            guard = RegisteredFormalBudget(bridge, key, marker=Path(second) / "transport-state.json",
                expected_binding=_state["binding"], max_batches=6, max_requests=None)
            _state.update(formal_budget=True, formal_sources={}, formal_results={},
                verified_formal_beichen_runs=set(), formal_probe=None, formal_segment=None)
        elif operation == "guard_inspiration":
            from registered_inspiration_guard import RegisteredInspirationGuard
            guard = RegisteredInspirationGuard(key, marker=Path(second) / "transport-state.json")
        elif operation == "guard_sequence":
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json", max_requests=None, output_token_limit=None)
            _state.update(sequence_enabled=True, sequence_probe=None)
        elif operation == "guard_tool_author":
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json", max_requests=None, output_token_limit=None)
            _state.update(tool_author_enabled=True, tool_author_probe=None)
        elif operation == "guard_frontend":
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json", max_requests=None, output_token_limit=None)
            _state.update(frontend_enabled=True, frontend_probe=None)
        elif operation == "guard_voice":
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json", max_requests=None)
            _state.update(voice_enabled=True, voice_probe=None)
        elif operation in {"guard_attachments", "guard_response_attachment"}:
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json", max_requests=None)
            _state.update(attachments_enabled=True)
        elif operation == "guard_automatic":
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json", max_requests=None)
            _state.update(automatic_enabled=True, automatic_probe=None)
        elif operation == "guard_scheduled":
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json", max_requests=None)
            _state.update(scheduled_enabled=True, scheduled_probe=None)
        elif operation == "guard_managed":
            from registered_managed_guard import RegisteredManagedGuard
            guard = RegisteredManagedGuard(key, marker=Path(second) / "transport-state.json", max_requests=None, output_token_limit=None)
            _state.update(managed_enabled=True, managed_probe=None)
        else:
            guard = BusinessGuard(key, marker=Path(second) / "transport-state.json")
        guard.install()
        _state["guard"] = guard
        _state["channel"] = draft.model_dump(mode="json")
        _state["model_id"] = model_id
        _state["marker"] = "REG-" + _state["token"].replace("-", "")[-12:].upper()
        return {"request_count": 0, "max_requests": guard.max_requests, "memory_marker": _state["marker"],
                "channel_id": draft.channel_id, "model_id": model_id}
    if operation in {"catalog_reuse", "catalog_session_load"}:
        _check(_state["guard"] is not None and bridge._owner is None, "catalog_reuse_order_invalid")
        reuse = _verify_catalog_reuse(bridge, _state["channel"], _state["model_id"])
        if operation == "catalog_reuse":
            return reuse
        _check(not reuse["catalog_empty"], "catalog_session_requires_existing_definition")
        draft, model_id, key = _formal_input(first)
        _check(draft.model_dump(mode="json") == _state["channel"] and model_id == _state["model_id"]
               and hmac.compare_digest(key, _state["guard"].key),
               "catalog_session_definition_mismatch")
        from pydantic import SecretStr
        catalog = bridge._ensure_channel_catalog()
        return catalog.load_session_credential(draft.channel_id, SecretStr(key),
            expected_revision=_state["catalog_inventory"]["state"]["revision"],
            expected_generation=reuse["expected_credential_generation"])
    if operation == "register_session":
        _check(re.fullmatch(r"android-local-[1-9][0-9]*", first) is not None and first not in _state["old_sessions"], "session_not_new")
        if _ui_receipt_reader is not None:
            value = json.loads(_ui_receipt_reader.readRegisteredUiSnapshot(first, str(_state["ui"]), "[]"))
            _check(value.get("source") == "original_ConversationStore" and value.get("session_id") == first
                and type(value.get("hidden")) is bool, "ui_session_owner_snapshot_invalid")
            row = (value.get("label"), int(value["hidden"]))
        else:
            with _readonly(_state["ui"]) as db:
                row = db.execute("SELECT label,hidden FROM ui_conversations WHERE session_id=?", (first,)).fetchone()
        _check(row is not None and row[0].startswith("\u6d4b\u8bd5 ") and _state["token"][:8] in row[0] and row[1] == 0, "session_test_label_missing")
        if bridge._owner is not None:
            _check(bridge._require_owner().native_outbound._available(first), "native_conversation_target_port_unavailable")
        else:
            _check(host.app is None, "preflight_owner_phase_changed")
        _state["sessions"].add(first)
        return {"session_id": first}
    if operation == "catalog_ready":
        _check(bridge._owner is None and host.app is None, "catalog_configuration_prewarmed_runtime")
        _check(_state["guard"] is not None and _state["guard"].count == 0,
               "catalog_configuration_started_model")
        return {"runtime_prewarmed": False, **_workbench_fixture_state(bridge, host)}
    if operation == "connected":
        owner = bridge._require_owner()
        _check(owner.formal_host is host and owner.status()["state"] == "running", "wrong_runtime_owner")
        from mobile_channel_catalog import MobileChannelCatalog, MobileRuntimeProjection
        catalog, projection = owner.channel_catalog, owner.channel_projection
        selected = {"channel_id": _state["channel"]["channel_id"], "model_id": _state["model_id"]}
        _check(type(catalog) is MobileChannelCatalog and catalog is bridge._channel_catalog
               and type(projection) is MobileRuntimeProjection and projection.credentials is catalog.credentials
               and catalog.owner == "beichen" and not owner._uses_environment_key,
               "formal_beichen_credential_source_mismatch")
        snapshot = catalog.snapshot()
        selected_rows = [row for row in snapshot["channels"] if row["channel"]["channel_id"] == selected["channel_id"]]
        _check(len(selected_rows) == 1 and selected_rows[0]["channel"] == _state["channel"]
               and projection.catalog_revision == snapshot["catalog_revision"]
               and projection.beichen_binding == selected,
               "formal_catalog_projection_mismatch")
        credential = selected_rows[0]["credential"]
        _check(credential["credential_present"] is True and credential["storage"] == "session"
               and credential["remembered"] is False, "credential_not_session_only")
        _check(owner.app.llm_core_runtime.shared_call_queue is owner.call_queue,
               "physical_beichen_model_queue_mismatch")
        _check(all(owner.native_outbound._available(session) for session in _state.get("sessions", ())),
               "native_conversation_target_port_unavailable")
        result = {"formal_ready": True, "runtime_running": True,
                "beichen_channel": selected["channel_id"], "formal_catalog_projection": True,
                "credential_owner": "beichen", "beichen_channel_queue": True,
                "credential_storage": "session", "credential_remembered": False,
                "environment_credential_path_used": False, "catalog_revision": projection.catalog_revision,
                **_workbench_fixture_state(bridge, host)}
        return result
    if operation == "demand_connection":
        _check(isinstance(_state.get("connection_proof"), dict), "real_demand_connection_not_observed")
        return dict(_state["connection_proof"])
    if operation == "automatic_begin":
        _check(_state.get("automatic_enabled") is True and type(_state.get("guard")) is BusinessGuard
               and _state["guard"].max_requests is None
               and not _state.get("formal_budget")
               and isinstance(_state.get("connection_proof"), dict)
               and _state.get("automatic_probe") is None, "automatic_probe_order_invalid")
        from registered_automatic_observation_probe import create_registered_automatic_observation_probe
        driver = create_registered_automatic_observation_probe(bridge, globals(), first,
            mode=second or "first_natural")
        _state["automatic_probe"] = driver
        return driver.begin()
    if operation == "automatic_observe":
        _check(_state.get("automatic_probe") is not None, "automatic_probe_order_invalid")
        return _state["automatic_probe"].observe()
    if operation == "scheduled_begin":
        _check(_state.get("scheduled_enabled") is True and _state.get("scheduled_probe") is None,
               "scheduled_probe_order_invalid")
        from registered_scheduled_platform_probe import create_registered_scheduled_platform_probe
        driver = create_registered_scheduled_platform_probe(bridge, globals(), first)
        _state["scheduled_probe"] = driver
        return driver.begin()
    if operation in {"scheduled_creator_confirmation", "scheduled_bind", "scheduled_observe", "scheduled_delete"}:
        driver = _state.get("scheduled_probe")
        _check(_state.get("scheduled_enabled") is True and driver is not None, "scheduled_probe_order_invalid")
        if operation == "scheduled_creator_confirmation":
            return driver.creator_confirmation(first)
        if operation == "scheduled_bind":
            return driver.bind(first)
        return driver.observe() if operation == "scheduled_observe" else driver.delete()
    if operation == "attachments_observe":
        from registered_attachment_read_probe import inspect_attachment_run
        return inspect_attachment_run(bridge, globals(), first, second)
    if operation == "attachments_storage":
        _check(_state.get("attachments_enabled") is True, "attachments_guard_required")
        from registered_storage_selection_probe import inspect_uploaded_json
        return json.loads(inspect_uploaded_json(bridge, first))
    if operation == "channel_save_begin":
        _check((_state.get("formal_budget") is True or _state.get("attachments_enabled") is True)
               and _state.get("guard") is not None
               and isinstance(_state.get("connection_proof"), dict), "running_channel_save_order_invalid")
        from registered_running_channel_save_probe import active_window, create_registered_running_channel_save_probe
        driver = _state.get("running_channel_save_probe")
        if driver is not None:
            _check(driver.session == first and driver.run_id == second, "running_channel_save_run_changed")
        run = _run(bridge, first, second)
        if driver is None:
            window = active_window(run, _state["guard"].count, "begin")
            if not window["active_observed"]:
                return window
            driver = create_registered_running_channel_save_probe(bridge, globals(), first, second)
            _state["running_channel_save_probe"] = driver
        return driver.begin(run)
    if operation in {"channel_save_before_save", "channel_save_saved", "channel_save_applied", "channel_save_restored"}:
        _check((_state.get("formal_budget") is True or _state.get("attachments_enabled") is True)
               and _state.get("running_channel_save_probe") is not None,
               "running_channel_save_order_invalid")
        driver = _state["running_channel_save_probe"]
        return {"channel_save_before_save": driver.before_save, "channel_save_saved": driver.saved,
                "channel_save_applied": driver.applied, "channel_save_restored": driver.restored}[operation]()
    if operation == "runs":
        _check(first in _state["sessions"], "diagnostic_session_not_test_owned")
        if bridge._owner is None:
            _check(host.app is None and not _state["runs"], "preflight_owner_phase_changed")
            return {"run_ids": []}
        owner = bridge._require_owner()
        with _readonly(_state["runtime_db"]) as db:
            candidates = [row[0] for row in db.execute("SELECT run_id FROM runs ORDER BY queue_sequence DESC LIMIT 128")
                if row[0] not in _state["old_runs"] and row[0] not in _state.get("verified_formal_beichen_runs", set())]
        ids = []
        for run_id in candidates:
            record = owner.app.runtime_state.run_repository.get(run_id)
            _check(record.root_event.session.session_id in _state["sessions"], "unexpected_non_test_run")
            if record.root_event.session.session_id == first and not record.root_event.metadata.get("beichen_agent_task_feedback"):
                ids.append(run_id)
        return {"run_ids": ids}
    if operation == "run":
        return _run(bridge, first, second)
    if operation == "voice_prepare":
        _check(_state.get("voice_enabled") is True and _state.get("voice_probe") is None,
               "voice_probe_order_invalid")
        from registered_voice_probe import create_registered_voice_probe
        _state["voice_probe"] = create_registered_voice_probe(bridge, globals())
        return _state["voice_probe"].remember()
    if operation in {"voice_settings", "voice_begin", "voice_arm", "voice_cancel_observe", "voice_observe",
                     "voice_detach", "voice_restored", "voice_finish"}:
        _check(_state.get("voice_enabled") is True and _state.get("voice_probe") is not None,
               "voice_probe_order_invalid")
        driver = _state["voice_probe"]
        if operation == "voice_arm":
            return driver.arm(first)
        if operation == "voice_cancel_observe":
            return driver.observe_cancel(first)
        if operation == "voice_observe":
            result = driver.observe(first, second)
            if result.get("verified") is True:
                _dispatch(bridge, "connected", "", "")
            return result
        return {"voice_settings": driver.settings, "voice_begin": driver.begin, "voice_detach": driver.detach,
                "voice_restored": driver.restored, "voice_finish": driver.finish}[operation]()
    if operation == "tool_author_begin":
        _check(_state.get("tool_author_enabled") is True and _state.get("tool_author_probe") is None,
               "tool_author_probe_order_invalid")
        from registered_tool_author_probe import create_registered_tool_author_probe
        driver = create_registered_tool_author_probe(bridge, globals())
        _state["tool_author_probe"] = driver
        return driver.begin()
    if operation in {"tool_author_observe", "tool_author_bind", "managed_bind"}:
        kind = "managed" if operation == "managed_bind" else "tool_author"
        _check(_state.get(kind + "_enabled") is True and _state.get(kind + "_probe") is not None,
               kind + "_probe_order_invalid")
        driver = _state[kind + "_probe"]
        return driver.observe(first, second) if operation.endswith("_observe") else driver.bind_owner(first, second, diagnostics=diagnostics)
    if operation in {"tool_author_reuse_begin", "tool_author_reuse_observe", "sequence_reuse_begin", "sequence_reuse_observe",
                     "managed_reuse_begin", "managed_reuse_observe", "frontend_reuse_begin", "frontend_reuse_observe"}:
        kind, action = operation.rsplit("_reuse_", 1)
        _check(_state.get(kind + "_enabled") is True and _state.get(kind + "_probe") is not None,
               kind + "_probe_order_invalid")
        driver = _state[kind + "_probe"]
        return driver.reuse_begin() if action == "begin" else driver.reuse_observe(first, second)
    if operation == "sequence_begin":
        _check(_state.get("sequence_enabled") is True and _state.get("sequence_probe") is None,
               "sequence_probe_order_invalid")
        from registered_sequence_probe import create_registered_sequence_probe
        driver = create_registered_sequence_probe(bridge, globals())
        _state["sequence_probe"] = driver
        return driver.begin()
    if operation == "sequence_observe":
        _check(_state.get("sequence_enabled") is True and _state.get("sequence_probe") is not None,
               "sequence_probe_order_invalid")
        return _state["sequence_probe"].observe(first, second)
    if operation == "sequence_bind":
        _check(_state.get("sequence_enabled") is True and _state.get("sequence_probe") is not None,
               "sequence_probe_order_invalid")
        diagnostics["diagnostic_stage"] = "fixture_read"
        _workbench_fixture_state(bridge, host)
        return _state["sequence_probe"].bind_owner(first, second, diagnostics=diagnostics)
    if operation == "frontend_begin":
        _check(_state.get("frontend_enabled") is True and _state.get("frontend_probe") is None,
               "frontend_probe_order_invalid")
        from registered_frontend_sequence_probe import create_registered_frontend_sequence_probe
        driver = create_registered_frontend_sequence_probe(bridge, globals())
        _state["frontend_probe"] = driver
        return driver.begin()
    if operation == "frontend_observe":
        _check(_state.get("frontend_enabled") is True and _state.get("frontend_probe") is not None,
               "frontend_probe_order_invalid")
        return _state["frontend_probe"].observe(first, second)
    if operation == "frontend_bind":
        _check(_state.get("frontend_enabled") is True and _state.get("frontend_probe") is not None,
               "frontend_probe_order_invalid")
        diagnostics["diagnostic_stage"] = "fixture_read"
        _workbench_fixture_state(bridge, host)
        return _state["frontend_probe"].bind_owner(first, second, diagnostics=diagnostics)
    if operation == "frontend_consent_observe":
        _check(_state.get("frontend_enabled") is True and _state.get("frontend_probe") is not None,
               "frontend_probe_order_invalid")
        return _state["frontend_probe"].observe_consent(first, second)
    if operation == "managed_previous_cleanup":
        from registered_managed_cleanup import cleanup_registered_managed_entries
        return cleanup_registered_managed_entries(bridge, globals())
    if operation == "managed_prepare":
        _check(_state.get("managed_enabled") is True and _state.get("managed_probe") is None,
               "managed_probe_order_invalid")
        from registered_managed_sequence_probe import create_registered_managed_sequence_probe
        driver = create_registered_managed_sequence_probe(bridge, globals())
        _state["managed_probe"] = driver
        return driver.prepare(first)
    if operation in {"managed_after_mcp_reconnect", "managed_begin", "managed_observe", "managed_cleanup"}:
        _check(_state.get("managed_enabled") is True and _state.get("managed_probe") is not None,
               "managed_probe_order_invalid")
        driver = _state["managed_probe"]
        if operation == "managed_observe":
            return driver.observe(first, second)
        return {"managed_after_mcp_reconnect": driver.after_mcp_reconnect,
                "managed_begin": driver.begin, "managed_cleanup": driver.cleanup}[operation]()
    if operation == "memory":
        _check(first in _state["runs"], "diagnostic_run_not_test_owned")
        page = host.memory.query_formal_memory_context(host.scope, query_text=_state["marker"], limit=10)
        with _readonly(host.database.path) as db:
            ids = {row[0] for row in db.execute("SELECT canonical_memory_id FROM formal_memory_records WHERE workspace_id=? AND source_run_id=?", (host.scope.workspace_id, first))}
        verified = [record["record_id"] for record in page["records"] if record["record_id"] in ids]
        return {"m01_verified_records": len(verified), "formal_memory_ids": verified}
    if operation == "delegation":
        owner = bridge._require_owner()
        original = _run(bridge, first, second)
        row = _delegation_binding(owner, second)
        if row is None:
            return {"binding_count": 0, "completed": False}
        result = {"binding_count": 1, "completed": False, "local_task_id": row["local_task_id"], "execution_ref": row["execution_ref"]}
        if "callback_id" not in row:
            return result
        callback_id = row["callback_id"]
        callback = owner.app.runtime_state.run_repository.get(callback_id)
        proof = _run(bridge, first, callback_id)
        _check(proof["run_status"] not in {"failed", "cancelled", "timed_out"}, "delegation_callback_failed")
        _check(callback.root_event.reply_target is None, "delegation_callback_reply_contract_changed")
        delivery = _proactive_delivery_proof(owner, first, callback_id, row["terminal_result"])
        original_complete = original["run_status"] == "completed" and (original["verified_delegation_handoff"] or (
            original["final_acked"] and original["final_preview_matches"]
            and original["final_count"] == original["ui_receipt_count"]))
        result.update(feedback_run_id=callback_id, original_completion_reason=original["completion_reason"],
                      original_handoff_verified=original["verified_delegation_handoff"],
                      feedback_acknowledged=True, callback_reply_target_unchanged=True,
                      proactive_send_tool_succeeded="beichen_outbound_send_text" in proof["successful_tools"], **delivery)
        result["completed"] = (original_complete and proof["run_status"] == "completed"
            and result["proactive_send_tool_succeeded"] and delivery["proactive_ui_delivery_verified"])
        return result
    if operation == "integrity":
        _check(_ui_digest(_state["ui"], _state["old_sessions"])[1] == _state["old_digest"], "existing_conversation_changed")
        return {"existing_conversations_unchanged": True, "core_eligibility_unchanged": True}
    raise ProbeError("unknown_diagnostic_operation")


def _diagnostic_machine_code(code):
    if not isinstance(code, str):
        return None
    if re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", code):
        return code
    if re.fullmatch(r"HUB-[A-Z0-9-]{1,156}", code):
        from core.beichen_hub import errors
        if any(name.startswith("HUB_") and isinstance(value, str) and value == code
               for name, value in vars(errors).items()):
            return code
    return None


def _probe_failure(error, diagnostics):
    try:
        original_code = getattr(error, "code", None)
    except BaseException:
        original_code = None
    code = _diagnostic_machine_code(original_code)
    error_type = type(error).__name__
    if re.fullmatch(r"[A-Za-z_]{1,80}", error_type) is None:
        error_type = "OriginalSetupError"
    operation, stage = diagnostics.get("operation"), diagnostics.get("diagnostic_stage")
    metadata = {"operation": operation if isinstance(operation, str) and operation in _DIAGNOSTIC_OPERATIONS
                else "unknown_diagnostic_operation",
        "diagnostic_stage": stage if isinstance(stage, str) and stage in _DIAGNOSTIC_STAGES else "native_call",
        "error_type": error_type}
    if code is not None:
        metadata["error_code"] = code
    elif not isinstance(error, ProbeError):
        metadata["error_code"] = "native_diagnostic_failed"
    if isinstance(error, sqlite3.Error):
        try:
            sqlite_code = getattr(error, "sqlite_errorcode", None)
            sqlite_name = getattr(error, "sqlite_errorname", None)
        except BaseException:
            sqlite_code = sqlite_name = None
        if type(sqlite_code) is int and 0 <= sqlite_code <= 2_147_483_647:
            metadata["sqlite_errorcode"] = sqlite_code
            if (isinstance(sqlite_name, str) and re.fullmatch(r"SQLITE_[A-Z0-9_]{1,64}", sqlite_name)
                    and type(vars(sqlite3).get(sqlite_name)) is int
                    and vars(sqlite3)[sqlite_name] == sqlite_code):
                metadata["sqlite_errorname"] = sqlite_name
        trace, sites = error.__traceback__, []
        while trace is not None:
            frame_code = trace.tb_frame.f_code
            basename = frame_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
            function = frame_code.co_name
            if (re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", basename)
                    and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", function)
                    and 0 < trace.tb_lineno <= 2_147_483_647):
                sites.append({"source_basename": basename, "function_name": function, "line": trace.tb_lineno})
            trace = trace.tb_next
        metadata["error_sites"] = sites[-6:]
    return {"ok": False,
        "error_code": original_code if isinstance(error, ProbeError) else code or "native_diagnostic_failed",
        "error_type": error_type, "failure_diagnostics": metadata}


def probe_json(operation, first="", second=""):
    diagnostics = {"operation": operation if isinstance(operation, str) and operation in _DIAGNOSTIC_OPERATIONS
                   else "unknown_diagnostic_operation", "diagnostic_stage": "identity_scope"}
    try:
        import android_bridge as bridge
        if operation == "connected":
            # Owner status can wait for the scheduler; its admission reads native identity.
            # Pin authority briefly, never hold it across those original owner locks.
            with bridge._lock:
                with bridge._require_identity().authenticated_operation():
                    host = _scope(bridge)
                    owner = bridge._require_owner()
                    runtime, catalog, projection = owner.app.runtime, owner.channel_catalog, owner.channel_projection
                    generation = runtime.generation
            diagnostics["diagnostic_stage"] = "dispatch_scope"
            result = _dispatch(bridge, operation, first, second, diagnostics=diagnostics)
            with bridge._lock:
                with bridge._require_identity().authenticated_operation():
                    _check(_scope(bridge) is host and bridge._require_owner() is owner
                        and owner.app.runtime is runtime and runtime.generation == generation
                        and owner.channel_catalog is catalog and bridge._channel_catalog is catalog
                        and owner.channel_projection is projection, "connected_runtime_changed")
                    _check(catalog.snapshot()["catalog_revision"] == result["catalog_revision"],
                        "formal_catalog_projection_mismatch")
                    _state["connection_proof"] = result
        elif operation in {"automatic_begin", "automatic_observe"}:
            # Original ports own their short authority/transaction boundaries.
            # Do not pin identity while waiting for the organizer or host lock.
            with bridge._lock:
                with bridge._require_identity().authenticated_operation():
                    _scope(bridge)
            diagnostics["diagnostic_stage"] = "dispatch_scope"
            result = _dispatch(bridge, operation, first, second, diagnostics=diagnostics)
            with bridge._lock:
                with bridge._require_identity().authenticated_operation():
                    _scope(bridge)
        else:
            with bridge._lock:
                with bridge._require_identity().authenticated_operation():
                    diagnostics["diagnostic_stage"] = "preflight" if operation in {"preflight", "preflight_voice", "preflight_attachments", "preflight_automatic", "preflight_scheduled", "preflight_response_attachment"} else "dispatch_scope"
                    result = (_preflight(bridge, first, second, voice=operation in {"preflight_voice", "preflight_attachments", "preflight_automatic", "preflight_scheduled", "preflight_response_attachment"})
                              if operation in {"preflight", "preflight_voice", "preflight_attachments", "preflight_automatic", "preflight_scheduled", "preflight_response_attachment"} else _dispatch(bridge, operation, first, second,
                                                                                           diagnostics=diagnostics))
        return json.dumps({"ok": True, **result}, ensure_ascii=True)
    except BaseException as error:
        return json.dumps(_probe_failure(error, diagnostics), ensure_ascii=True, allow_nan=False)


def automatic_restore_json():
    """Finally/watchdog share the observer's original, non-retrying settings CAS."""
    try:
        import android_bridge as bridge
        with bridge._lock:
            result = _state.get("automatic_restore_unknown")
            driver = _state.get("automatic_probe")
        if result is None:
            result = ({"observer_started": False, "settings_restored": False,
                       "restore_required": False, "restore_attempted": False}
                      if driver is None else {"observer_started": True, **driver.restore()})
        return json.dumps({"ok": True, **result}, ensure_ascii=True, allow_nan=False)
    except BaseException as error:
        result = {"observer_started": _state.get("automatic_probe") is not None,
            "settings_restored": False, "restore_required": True, "restore_attempted": True,
            "restore_outcome": "unknown", "restore_failure_code":
                _diagnostic_machine_code(getattr(error, "code", None)) or "automatic_observation.restore_failed"}
        _state["automatic_restore_unknown"] = result
        return json.dumps({"ok": True, **result}, ensure_ascii=True, allow_nan=False)


def formal_json(operation, first="", second=""):
    """Test-only caller scheduling; original ports own every business mutation.

    Unlike readonly probe_json, this entry does not hold an outer identity lock
    while waiting on the original business lock. Each original port authorizes
    its own operation; the fixed registered binding is checked before and after.
    """
    guard = _state.get("guard")
    try:
        import android_bridge as bridge
        from registered_formal_budget import RegisteredFormalBudget
        from registered_formal_chains_probe import RegisteredFormalChainsProbe, TASK_KINDS
        _check(_state.get("formal_budget") is True and type(guard) is RegisteredFormalBudget,
               "formal_budget_not_installed")
        _scope(bridge)
        if operation in {"prepare", "connected"} and not second:
            selected = _formal_selection(first)
            _state["formal_expected_kinds"] = selected
            if operation == "connected":
                if not guard._owner_bound:
                    guard.bind_connected_owner()
                else:
                    guard._assert_binding()
                host = bridge._require_owner().formal_host
            else:
                _check(bridge._owner is None and bridge._formal_host.app is None,
                       "formal_metadata_preparation_prewarmed_runtime")
                listed = json.loads(bridge.component_invoke("formal_memory", "list", '{"limit":50,"offset":0}'))
                _check("_host_error" not in listed, "formal_original_setup_required")
                host = _scope(bridge)
            _check(host._business_store is not None and host._formal_coordinator is not None,
                   "formal_original_setup_required")
            from datetime import datetime
            from zoneinfo import ZoneInfo
            with _readonly(host.database.path) as db:
                row = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                                 (host.scope.workspace_id,)).fetchone()
            _check(row is not None, "formal_timezone_unavailable")
            today = datetime.fromtimestamp(host.now() / 1000, ZoneInfo(row[0])).date()
            iso = today.isocalendar()
            periods = {kind: today.isoformat() for kind in TASK_KINDS[:3]}
            periods.update(weekly_journal=f"{iso.year:04d}-W{iso.week:02d}",
                           monthly_journal=today.strftime("%Y-%m"), yearly_journal=str(today.year))
            _state["formal_periods"] = periods
            result = {"timezone_name": row[0], "periods": periods, "selected_kinds": list(selected),
                      "clock_changed": False, "original_ports_initialized": True,
                      "runtime_started": operation == "connected", "runtime_prewarmed": False}
        elif operation == "open" and not first and not second:
            _check(_state["formal_probe"] is None and _state["formal_segment"] is None,
                   "previous_formal_batch_open")
            _state["formal_segment"] = guard.open_batch(max_requests=None)
            result = guard.snapshot()
        elif operation == "source":
            _check(first in _state["runs"] and first not in _state["formal_sources"],
                   "formal_source_not_test_owned")
            ids = json.loads(second)
            _check(isinstance(ids, list) and 1 <= len(ids) <= 50
                   and all(isinstance(value, str) and value for value in ids), "formal_source_invalid")
            _state["formal_sources"][first] = ids
            result = {"registered_source_count": len(_state["formal_sources"])}
        elif operation == "begin":
            _check(first in _state["formal_expected_kinds"] and first not in _state["formal_results"]
                   and second == _state["formal_periods"][first], "formal_period_or_kind_unavailable")
            _check(_state["formal_probe"] is None and _state["formal_segment"] is not None,
                   "formal_probe_already_attached")
            driver = RegisteredFormalChainsProbe(bridge, _state["formal_segment"],
                expected_binding=_state["binding"], registered_sources=_state["formal_sources"],
                token=_state["token"], deadline_seconds=1800)
            guard.attach_probe(driver)
            _state["formal_probe"] = driver
            result = driver.begin_chain(first, second)
        elif operation == "advance" and not first and not second:
            driver = _state["formal_probe"]
            _check(driver is not None, "formal_probe_not_attached")
            result = driver.advance_once()
            if result.get("state") == "completed":
                chain = result["chain"]
                _state["formal_results"][chain["task_kind"]] = chain
                _state["verified_formal_beichen_runs"].add(chain["beichen_run_id"])
        elif operation == "review" and not first and not second:
            driver = _state["formal_probe"]
            _check(driver is not None, "formal_probe_not_attached")
            from registered_formal_result_review import RegisteredFormalResultReview
            reviewer = _state.get("formal_reviewer")
            if reviewer is None:
                reviewer = RegisteredFormalResultReview(driver)
                _state["formal_reviewer"] = reviewer
            _check(driver.current is None and len(driver.results) == 1, "formal_chain_not_completed")
            chain = next(iter(driver.results.values()))
            result = reviewer.review_chain(driver, task_kind=chain["task_kind"], period_key=chain["period_key"])
        elif operation == "close" and not first and not second:
            result = guard.finish_batch()
            _state["formal_probe"] = _state["formal_segment"] = None
        elif operation == "finish" and not first and not second:
            _check(set(_state["formal_results"]) == set(_state["formal_expected_kinds"]), "selected_formal_chains_not_complete")
            _check(_state["formal_probe"] is None and _state["formal_segment"] is None,
                   "formal_batch_still_open")
            result = guard.finish()
        elif operation == "snapshot" and not first and not second:
            result = {"budget": guard.snapshot(), "chains": dict(_state["formal_results"])}
        else:
            raise ProbeError("formal_operation_unavailable")
        _scope(bridge)
        return json.dumps({"ok": result.get("ok", True), **result}, ensure_ascii=True, allow_nan=False)
    except BaseException as error:
        if guard is not None:
            guard.no_live = True
        code = getattr(error, "code", None)
        if isinstance(error, ProbeError):
            code = str(error)
        if not isinstance(code, str) or re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", code) is None:
            code = "native_formal_diagnostic_failed"
        diagnostics = {"budget": guard.snapshot()} if guard is not None else {}
        driver = _state.get("formal_probe")
        if driver is not None:
            diagnostics["probe"] = driver.snapshot()
        return json.dumps({"ok": False, "error_code": code, "error_type": type(error).__name__,
                           "transport_fail_closed": True, "automatic_retry": False,
                           "failure_diagnostics": diagnostics}, ensure_ascii=True, allow_nan=False)


def finish_json():
    guard = _state.get("guard")
    result = {"request_count": guard.count if guard else 0, "max_requests": guard.max_requests if guard else MAX_REQUESTS,
              "max_output_tokens": getattr(guard, "output_token_limit", MAX_OUTPUT), "blocked_attempts": guard.blocked if guard else 0,
              "cleanup_confirmed": False}
    if isinstance(guard, BusinessGuard):
        result["model_transport_diagnostics"] = guard.model_transport_snapshot()
    try:
        import android_bridge as bridge
        with bridge._lock:
            voice_closed = _state.get("voice_enabled") is True
            host = _scope(bridge)
            if voice_closed:
                driver = _state.get("voice_probe")
                _check(driver is not None, "voice_probe_missing")
                owner = driver.cleaned_owner()
            else:
                owner = bridge._require_owner()
                _check(owner.status()["state"] == "running", "runtime_not_running")
                for run_id in _state["runs"] | _state.get("verified_formal_beichen_runs", set()):
                    record = owner.app.runtime_state.run_repository.get(run_id)
                    _check(record.state.status.value == "completed", "test_run_still_active_or_failed")
                    _check(all(item.status.value == "delivered" for item in owner.app.runtime.inspect_run_responses(run_id)), "test_response_not_acked")
            with owner.call_queue._condition:
                _check(not owner.call_queue._channels, "physical_model_call_not_quiescent")
            with _readonly(_state["runtime_db"]) as db:
                if voice_closed:
                    for run_id in _state["runs"]:
                        row = db.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
                        _check(row is not None and row[0] == "completed", "test_run_still_active_or_failed")
                        rows = db.execute("SELECT status FROM response_outbox WHERE run_id=? LIMIT 257", (run_id,)).fetchall()
                        _check(0 < len(rows) <= 256 and all(row[0] == "delivered" for row in rows), "test_response_not_acked")
                inventory = _runtime_preflight_inventory(bridge, host, _state["root"], db)
                result["final_runtime_inventory"] = inventory
            with _readonly(host.database.path) as db:
                _check(_count(db, "mobile_inspiration_rounds", "acked=0") == 0, "inspiration_not_acked")
            _check(_ui_digest(_state["ui"], _state["old_sessions"])[1] == _state["old_digest"], "existing_conversation_changed")
            catalog = owner.channel_catalog
            credential_reader = (_readonly(_state["root"] / "shared-channels" / "catalog.sqlite3") if voice_closed else
                                 catalog.database.transaction(write=False))
            with credential_reader as db:
                _check(_count(db, "mobile_channel_protected_credentials") == 0, "credential_not_session_only")
            if voice_closed:
                result["old_credential_generations_rejected"] = driver._catalog_restored()
                result["catalog_definitions_bindings_permissions_preserved"] = True
            from business_chains_probe import _assert_no_plaintext_credential
            _check(guard is not None and _assert_no_plaintext_credential(bridge._identity_root, guard.key),
                   "plaintext_credential_persisted")
            result["plaintext_credential_not_persisted_in_installation"] = True
            result["credential_storage"] = "session"
            result["credential_remembered"] = False
            result["existing_conversations_unchanged"] = True
            result["cleanup_confirmed"] = True
            result["cleanup_scope"] = ("test_business_quiescent_catalog_cas_runtime_retained"
                                       if voice_closed and bridge._owner is owner else
                                       "test_business_quiescent_catalog_cas_runtime_closed" if voice_closed else
                                       "test_business_quiescent_channel_guard_retained")
            result["runtime_connection_retained"] = not voice_closed or bridge._owner is owner
            result["transport_guard_retained"] = True
            result["core_eligibility_unchanged"] = True
            if _state.get("sequence_enabled"):
                _check(_state.get("sequence_probe") is not None, "sequence_probe_missing")
                result["sequence_execution_proof"] = _state["sequence_probe"].finish()
                _check(result["sequence_execution_proof"].get("verified") is True, "sequence_proof_incomplete")
            if _state.get("tool_author_enabled"):
                _check(_state.get("tool_author_probe") is not None, "tool_author_probe_missing")
                result["tool_author_execution_proof"] = _state["tool_author_probe"].finish()
                _check(result["tool_author_execution_proof"].get("verified") is True, "tool_author_proof_incomplete")
            if _state.get("frontend_enabled"):
                _check(_state.get("frontend_probe") is not None, "frontend_probe_missing")
                result["frontend_execution_proof"] = _state["frontend_probe"].finish()
                _check(result["frontend_execution_proof"].get("verified") is True, "frontend_proof_incomplete")
            if _state.get("voice_enabled"):
                _check(_state.get("voice_probe") is not None, "voice_probe_missing")
                result["voice_execution_proof"] = _state["voice_probe"].finish()
                _check(result["voice_execution_proof"].get("verified") is True, "voice_proof_incomplete")
            if _state.get("scheduled_enabled"):
                _check(_state.get("scheduled_probe") is not None, "scheduled_probe_missing")
                result["scheduled_execution_proof"] = _state["scheduled_probe"].finish()
                _check(result["scheduled_execution_proof"].get("verified") is True, "scheduled_proof_incomplete")
            if _state.get("managed_enabled"):
                _check(_state.get("managed_probe") is not None, "managed_probe_missing")
                result["managed_execution_proof"] = _state["managed_probe"].finish()
                _check(result["managed_execution_proof"]["verified"] is True, "managed_proof_incomplete")
                result["business_cleanup_confirmed"] = True
                result["cleanup_confirmed"] = False
                result["full_cleanup_confirmed"] = False
                result["cleanup_scope"] = "new_managed_entries_only_published_graph_retained"
                result["retained_protocol_id"] = result["managed_execution_proof"]["retained_protocol_id"]
            if _state.get("formal_budget"):
                budget = guard.snapshot()
                _check(budget["batch_count"] <= 6 and budget["active_batch"] is None
                       and budget["physical_inflight"] == budget["unknown_physical_responsibilities"] == 0
                       and set(budget["completed_kinds"]) == set(_state["formal_expected_kinds"]), "formal_budget_not_settled")
                result["formal_selected_kinds"] = list(_state["formal_expected_kinds"])
                result["formal_budget"] = budget
                result["formal_chains"] = dict(_state["formal_results"])
                reviewer = _state.get("formal_reviewer")
                _check(reviewer is not None, "formal_result_review_missing")
                result["formal_result_reviews"] = reviewer.snapshot()
            _check(guard is not None and guard.blocked == 0, "test_transport_rejected_request")
    except BaseException as error:
        if guard is not None:
            guard.no_live = True
        result["cleanup_confirmed"] = False
        result["transport_fail_closed"] = True
        result["restart_required"] = True
        code = str(error) if isinstance(error, ProbeError) else None
        result["cleanup_error_code"] = code if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", code) else "native_cleanup_failed"
        result["cleanup_error_type"] = type(error).__name__
        if type(error) is PlaintextCredentialGuardError and error.code in PLAINTEXT_GUARD_CODES:
            result["cleanup_error_code"] = error.code
            result["operation"] = "finish"
            result["diagnostic_stage"] = "business_chains_probe._assert_no_plaintext_credential"
            result["failure_phase"] = "verify_quiescent_test_completion"
        authoring = {kind: driver.snapshot() for kind in ("tool_author", "sequence", "managed", "frontend")
            if (driver := _state.get(kind + "_probe")) is not None}
        if authoring:
            result["authoring_failure_diagnostics"] = authoring
    return json.dumps(result, ensure_ascii=True)


def freeze_json():
    guard = _state.get("guard")
    if guard is not None:
        guard.no_live = True
    diagnostics = {}
    if _state.get("formal_budget") and guard is not None:
        diagnostics["budget"] = guard.snapshot()
        driver = _state.get("formal_probe")
        if driver is not None:
            diagnostics["probe"] = driver.snapshot()
    managed = _state.get("managed_probe")
    return json.dumps({"request_count": guard.count if guard else 0, "max_requests": guard.max_requests if guard else MAX_REQUESTS,
                       "model_transport_diagnostics": guard.model_transport_snapshot() if isinstance(guard, BusinessGuard) else None,
                       "blocked_attempts": guard.blocked if guard else 0,
                       "transport_fail_closed": True, "cleanup_confirmed": False,
                       "restart_required": True, "formal_failure_diagnostics": diagnostics,
                       "managed_failure_diagnostics": managed.snapshot() if managed is not None else None}, ensure_ascii=True)
