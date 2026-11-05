"""Opt-in bounded real Android business-chain evidence, never production code."""
import json
import logging
import os
from pathlib import Path
import time
import sys
import re
import traceback
import uuid
import ctypes
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_channel_smoke import SingleRequestGuard, BASE, ENDPOINT, MODEL, require

MAX_REQUESTS = 16
MAX_OUTPUT = 2048
AUTHOR_OUTPUT_FALLBACK = 8192
PLAINTEXT_SCAN_MAX_BYTES = 512 * 1024 * 1024
PLAINTEXT_GUARD_CODES = frozenset({
    "plaintext_guard.path_boundary_failed", "plaintext_guard.scan_budget_exceeded",
    "plaintext_guard.credential_marker_found",
})
PREPARE_REJECTION_CODES = frozenset({
    "no_live", "method_not_post", "url_not_allowed", "request_body_limit_exceeded",
    "json_decode_failed", "model_not_allowed", "stream_not_allowed",
    "authorization_mismatch", "credential_in_request_body", "request_budget_exhausted",
})


def _private_filesystem_probe(directory):
    """No identity/secret bytes: exercise the package's filesystem primitives."""
    source = directory / (".io-probe-" + uuid.uuid4().hex)
    target = source.with_suffix(".linked")
    value = {"passed": False, "stage": "exclusive_create"}
    try:
        with source.open("xb") as stream:
            value["stage"] = "write_fsync"
            stream.write(b"1")
            stream.flush()
            os.fsync(stream.fileno())
        value["stage"] = "hard_link"
        os.link(source, target)
        value.update(passed=True, stage="completed")
    except OSError as error:
        value["errno"] = error.errno
    finally:
        for item in (target, source):
            try:
                item.unlink(missing_ok=True)
            except OSError:
                value["cleanup_confirmed"] = False
    return value


class PlaintextCredentialGuardError(RuntimeError):
    def __init__(self, code):
        if code not in PLAINTEXT_GUARD_CODES:
            raise ValueError("plaintext_guard.invalid_failure_code")
        self.code = code
        super().__init__(code)


def _assert_no_plaintext_credential(root, key, *, max_scan_bytes=None):
    budget = PLAINTEXT_SCAN_MAX_BYTES if max_scan_bytes is None else max_scan_bytes
    if type(budget) is not int or not 0 < budget <= 1024 * 1024 * 1024:
        raise ValueError("plaintext_guard.invalid_scan_budget")
    marker = key.encode("utf-8")
    scanned = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise PlaintextCredentialGuardError("plaintext_guard.path_boundary_failed")
        scanned += path.stat().st_size
        if scanned > budget:
            raise PlaintextCredentialGuardError("plaintext_guard.scan_budget_exceeded")
        tail = b""
        with path.open("rb") as stream:
            while chunk := stream.read(65536):
                value = tail + chunk
                if marker in value:
                    raise PlaintextCredentialGuardError("plaintext_guard.credential_marker_found")
                tail = value[-max(0, len(marker) - 1):] if len(marker) > 1 else b""
    return True


def _native_publish_probe(directory, library_path):
    library = ctypes.CDLL(library_path)
    publish = library.yichen_identity_publish_file_no_replace
    publish.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t]
    publish.restype = ctypes.c_int
    source = directory / (".native-publish-" + uuid.uuid4().hex)
    target = source.with_suffix(".target")
    def call(destination):
        first, second = str(source).encode(), str(destination).encode()
        return int(publish(first, len(first), second, len(second)))
    try:
        with source.open("xb") as stream:
            stream.write(b"new")
        with target.open("xb") as stream:
            stream.write(b"existing")
        require(call(target) == 17 and source.read_bytes() == b"new" and target.read_bytes() == b"existing")
        missing = source.with_suffix(".missing") / "target"
        require(call(missing) != 0 and source.read_bytes() == b"new" and not missing.exists())
        target.unlink()
        require(call(target) == 0 and not source.exists() and target.read_bytes() == b"new")
        return {"passed": True, "collision_preserved": True, "failure_preserved": True, "published_without_replace": True}
    finally:
        for item in (target, source):
            item.unlink(missing_ok=True)


class BusinessGuard(SingleRequestGuard):
    REQUEST_BODY_LIMIT = 1024 * 1024

    def __init__(self, key, *, max_requests=MAX_REQUESTS, output_token_limit=MAX_OUTPUT, **kwargs):
        super().__init__(key, **kwargs)
        require(max_requests is None or type(max_requests) is int and 1 <= max_requests <= MAX_REQUESTS)
        require(output_token_limit is None or type(output_token_limit) is int
                and 1 <= output_token_limit <= AUTHOR_OUTPUT_FALLBACK)
        self.max_requests = max_requests
        self.output_token_limit = output_token_limit
        self.calls = []
        self.tool_names = set()
        self._request_diagnostic = threading.local()
        self._first_prepare_rejection = None
        self._first_transport_failure = None

    def _transport_snapshot(self):
        return {"output_policy": "configured_model_or_8192_fallback" if self.output_token_limit is None else "test_cap",
            "test_output_token_limit": self.output_token_limit, "fallback_output_tokens": AUTHOR_OUTPUT_FALLBACK,
            "timeout_policy": "original_request_extensions" if self.output_token_limit is None else "test_cap",
            "request_count": self.count, "response_count": len(self.calls), "response_limit": 64,
            "responses_truncated": len(self.calls) > 64,
            "responses": json.loads(json.dumps(self.calls[-64:])),
            "first_transport_failure": json.loads(json.dumps(self._first_transport_failure))}

    def model_transport_snapshot(self):
        with self.lock:
            return self._transport_snapshot()

    def observe_transport_failure(self, phase, error):
        allowed = {"ReadTimeout", "ReadError", "RemoteProtocolError", "ConnectTimeout", "ConnectError",
            "WriteTimeout", "WriteError", "PoolTimeout", "JSONDecodeError", "UnicodeDecodeError", "HTTPError",
            "RuntimeError", "ValueError"}
        with self.lock:
            if self._first_transport_failure is not None:
                return
            started = getattr(self._request_diagnostic, "started_at", None)
            request = getattr(self._request_diagnostic, "value", {})
            self._first_transport_failure = {
                "request_number": request.get("request_count"),
                "phase": phase if phase in {"read_headers", "read_body", "inspect_body", "close_response"} else "other",
                "error_type": type(error).__name__ if type(error).__name__ in allowed else "other",
                "elapsed_milliseconds": None if started is None else max(0, round((time.monotonic() - started) * 1000)),
                "http_status": self.status if phase in {"read_body", "inspect_body", "close_response"} else None,
                "http_timeout": dict(getattr(self._request_diagnostic, "timeout", {})),
            }
            try:
                self.checkpoint()
            except Exception:
                # Optional diagnostics must not replace the original transport failure.
                pass

    def checkpoint(self):
        if self.marker is not None:
            temporary = self.marker.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as stream:
                json.dump({"request_count": self.count, "http_status": self.status,
                    "model_transport_diagnostics": self._transport_snapshot()}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.marker)

    def _remember_prepare_rejection(self, code, request, *, lock_held=False):
        def remember():
            if self._first_prepare_rejection is not None:
                return
            # Reading the buffered property does not consume an unread stream.
            # Diagnostics must not replace the original short-circuit failure.
            try:
                body_bytes = len(request.content)
            except Exception:
                body_bytes = None
            self._first_prepare_rejection = {
                "code": code, "request_body_bytes": body_bytes,
                "request_body_limit_bytes": self.REQUEST_BODY_LIMIT,
            }
        if lock_held:
            remember()
        else:
            with self.lock:
                remember()

    def prepare_rejection_snapshot(self):
        with self.lock:
            value = self._first_prepare_rejection
            if not isinstance(value, dict):
                return None
            code, body_bytes = value.get("code"), value.get("request_body_bytes")
            limit = value.get("request_body_limit_bytes")
            if (type(code) is not str or code not in PREPARE_REJECTION_CODES
                    or (body_bytes is not None and (type(body_bytes) is not int or body_bytes < 0))
                    or type(limit) is not int or limit != self.REQUEST_BODY_LIMIT):
                return None
            return {"code": code, "request_body_bytes": body_bytes,
                "request_body_limit_bytes": limit}

    def prepare(self, request):
        if self.no_live:
            self._remember_prepare_rejection("no_live", request)
            self.reject()
        if request.method != "POST":
            self._remember_prepare_rejection("method_not_post", request)
            self.reject()
        if str(request.url) != ENDPOINT:
            self._remember_prepare_rejection("url_not_allowed", request)
            self.reject()
        if len(request.content) > self.REQUEST_BODY_LIMIT:
            self._remember_prepare_rejection("request_body_limit_exceeded", request)
            self.reject()
        try:
            payload = json.loads(request.content)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._remember_prepare_rejection("json_decode_failed", request)
            raise
        if payload.get("model") != MODEL:
            self._remember_prepare_rejection("model_not_allowed", request)
            self.reject()
        if payload.get("stream"):
            self._remember_prepare_rejection("stream_not_allowed", request)
            self.reject()
        if request.headers.get("authorization") != "Bearer " + self.key:
            self._remember_prepare_rejection("authorization_mismatch", request)
            self.reject()
        if self.key in request.content.decode():
            self._remember_prepare_rejection("credential_in_request_body", request)
            self.reject()
        # Authoring preserves the actual model configuration; only an absent value gets the approved fallback.
        fallback = False
        if self.output_token_limit is not None:
            payload["max_tokens"] = self.output_token_limit
            payload.pop("max_completion_tokens", None)
        elif payload.get("max_tokens") is None and payload.get("max_completion_tokens") is None:
            payload["max_tokens"] = AUTHOR_OUTPUT_FALLBACK
            fallback = True
        extensions = (dict(request.extensions) if self.output_token_limit is None else
            {"timeout": {"connect": 15.0, "read": 75.0, "write": 15.0, "pool": 5.0}})
        timeout = extensions.get("timeout", {})
        with self.lock:
            if self.max_requests is not None and self.count >= self.max_requests:
                self._remember_prepare_rejection("request_budget_exhausted", request, lock_held=True)
                self.reject_budget()
            self.count += 1
            self._request_diagnostic.value = {"request_count": self.count, "fallback_applied": fallback,
                **{name: payload.get(name) if type(payload.get(name)) is int
                   and 0 < payload[name] < 10_000_000 else None
                   for name in ("max_tokens", "max_completion_tokens")}}
            self._request_diagnostic.started_at = time.monotonic()
            self._request_diagnostic.timeout = {name: value for name, value in timeout.items()
                if name in {"connect", "read", "write", "pool"}
                and (value is None or type(value) in {int, float} and 0 <= value <= 86400)} if isinstance(timeout, dict) else {}
            self.checkpoint()
        return self.httpx.Request("POST", ENDPOINT,
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
            content=json.dumps(payload, ensure_ascii=False).encode(),
            extensions=extensions)

    def reject_budget(self):
        self.blocked += 1
        raise self.httpx.HTTPError("business_test_request_budget_exhausted")

    def inspect_response(self, status, body):
        self.status = status
        if not 200 <= status < 300 or self.key in body.decode("utf-8"):
            self.reject()
        payload = json.loads(body)
        require("error" not in payload and len(payload.get("choices", [])) == 1)
        choice = payload["choices"][0]
        argument_errors = []
        for call in choice["message"].get("tool_calls") or []:
            name = call.get("function", {}).get("name")
            if isinstance(name, str) and name.replace("_", "").isalnum() and len(name) < 100:
                self.tool_names.add(name)
            arguments = call.get("function", {}).get("arguments")
            if isinstance(arguments, str):
                try:
                    parsed = json.loads(arguments)
                except json.JSONDecodeError as error:
                    argument_errors.append({"error_type": "JSONDecodeError", "position": error.pos,
                        "line": error.lineno, "column": error.colno, "argument_chars": len(arguments)})
                else:
                    if not isinstance(parsed, dict):
                        argument_errors.append({"error_type": "not_object", "argument_chars": len(arguments)})
            elif not isinstance(arguments, dict):
                argument_errors.append({"error_type": "not_object"})
        usage = {name: value for name, value in payload.get("usage", {}).items()
                 if name in {"prompt_tokens", "completion_tokens", "total_tokens"} and type(value) is int and 0 <= value < 10_000_000}
        reason = choice.get("finish_reason")
        with self.lock:
            self.calls.append({"status": status, "finish_reason": reason if reason in {
                "stop", "length", "tool_calls", "content_filter"} else "other", "usage": usage,
                **getattr(self._request_diagnostic, "value", {}), "json_argument_errors": argument_errors[:64]})
            # Preserve narrow metadata before the real provider parser can reject the untouched response.
            self.checkpoint()


def _verified_delegation_handoff(owner, run_id):
    record = owner.app.runtime.get_run_record(run_id)
    if record.state.completion_reason != "later_same_path_input":
        return False
    gateway = owner.workbench_gateway
    if gateway is None:
        return False
    with gateway._store.transaction() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM workbench_bindings")]
    rows = [row for row in rows if json.loads(row["binding_json"])["request"]["owner_run_id"] == run_id]
    if len(rows) != 1 or not rows[0]["execution_ref"]:
        return False
    task = owner.app.runtime_state.agent_tasks.get_task(rows[0]["local_task_id"])
    if task.owner_run_id != run_id or task.task_kind != "workbench_task" or task.feedback_accepted_at is None:
        return False
    with gateway._store.transaction() as db:
        callbacks = list(db.execute("SELECT run_id FROM workbench_feedback_runs WHERE local_task_id=?", (task.task_id,)))
    if len(callbacks) != 1:
        return False
    callback_id = callbacks[0]["run_id"]
    callback = owner.app.runtime.get_run_record(callback_id)
    return (callback.root_event.session.session_id == record.root_event.session.session_id
            and gateway.registered_feedback_owner(callback_id, callback) == run_id)


def _complete_beichen(bridge, owner, text, session, deadline, *, allow_delegation_handoff=False):
    run_id = json.loads(bridge.submit(text, session))["run_id"]
    final = None
    cursors, pending = {}, {}
    while time.monotonic() < deadline:
        value = json.loads(bridge.poll(True, json.dumps(cursors)))
        backlog = set()
        for page in value["activity"]:
            cursors[page["run_id"]] = page["cursor"]
            if page["more"]:
                backlog.add(page["run_id"])
        for item in value["deliveries"]:
            response = item["response"]
            own_response = response["run_id"] == run_id
            if not own_response:
                callback = owner.app.runtime.get_run_record(response["run_id"])
                require(allow_delegation_handoff and owner.workbench_gateway.registered_feedback_owner(
                    response["run_id"], callback) == run_id)
            require(response["reply_target"]["address"]["session_id"] == session)
            if own_response and response["kind"] == "final":
                final = "\n".join(part.get("text", "") for part in response["items"])
            pending[item["response_id"]] = item
        for key, item in tuple(pending.items()):
            if item["response"]["run_id"] not in backlog:
                bridge.ack(item["response_id"], item["consumer_id"], item["lease_id"])
                pending.pop(key)
        state = owner.app.runtime.get_run(run_id).status.value
        if state in {"failed", "cancelled", "timed_out"}:
            raise RuntimeError("business_test_beichen_terminal_failure")
        completed = final is not None or (allow_delegation_handoff and _verified_delegation_handoff(owner, run_id))
        if state == "completed" and completed and not pending:
            owner.formal_host.catch_up()
            return run_id, final or ""
        time.sleep(0.2)
    raise RuntimeError("business_test_beichen_deadline")


def _open_shared_catalog(bridge, root, config):
    """Import only this fresh test identity's approved input through real ports."""
    from mobile_channel_catalog import MobileChannelCatalog, MobileRuntimeProjection

    root = Path(root).resolve()
    require(root.parent.name == "instrumentation-business" and root.is_dir())
    require(bridge._identity_root == root and bridge._owner is None)

    def channel(operation, payload):
        value = json.loads(bridge.component_invoke("channels", operation, json.dumps(payload)))
        require(isinstance(value, dict) and "_host_error" not in value)
        return value

    before = channel("catalog.snapshot", {})
    require(before["catalog_revision"] == 1 and not before["channels"])
    require(all(binding is None for roles in before["bindings"].values() for binding in roles.values()))
    imported = channel("catalog.import_legacy", {"expected_revision": before["catalog_revision"],
        "config": {name: config[name] for name in ("provider", "base_url", "model_id", "api_key", "allow_nonlocal")}})
    require(len(imported["channels"]) == 1)
    selected = imported["channels"][0]
    credential = selected["credential"]
    require(credential["credential_present"] is True and credential["generation"] == 1)
    require(credential["storage"] == "session" and credential["remembered"] is False)
    require(selected["available"] is True and imported["model_permissions"]["nonlocal_allowed"] is True)
    require(config["api_key"] not in json.dumps(imported))

    runtime_config = json.dumps({"catalog": True})
    status = json.loads(bridge.open(str(root), runtime_config))
    owner = bridge._owner
    catalog, projection = owner.channel_catalog, owner.channel_projection
    require(type(catalog) is MobileChannelCatalog and catalog is bridge._channel_catalog)
    require(type(projection) is MobileRuntimeProjection and projection.credentials is catalog.credentials)
    require(owner.workbench.credentials is projection.credentials and not owner._uses_environment_key)
    require(owner.app.llm_core_runtime.shared_call_queue is owner.call_queue)
    require(owner.workbench.host._arguments["provider_runtime_host"]._shared_call_queue is owner.call_queue)
    require(owner.channel_id == owner.workbench.channel_id == selected["channel"]["channel_id"])
    require(owner.channel_projection.catalog_revision == imported["catalog_revision"])
    evidence = {"formal_catalog_projection": True, "credential_source_shared": True,
        "credential_storage": "session", "credential_remembered": False,
        "single_channel_queue": True, "environment_credential_path_used": False,
        "catalog_revision": projection.catalog_revision,
        "beichen_binding": imported["bindings"]["beichen"]["primary_chat"],
        "workbench_binding": imported["bindings"]["workbench"]["parent"]}
    return status, runtime_config, evidence


def _run_delegation(bridge, owner, guard, deadline, report):
    report["stage"] = "beichen_delegate_workbench"
    delegated_run, _ = _complete_beichen(bridge, owner,
        "请查找 LLM 工作台的标准 task_submit 工具，把“列出 3 个离线整理读书笔记的方法，每项一句”作为完整独立任务委派；"
        "验收标准是恰好 3 项中文方法、每项可执行。不要替工作台生成结果，不要重复提交。"
        "先确认委派已接纳，待原任务终态反馈后核对结果；不需文件、联网或子智能体。", "android-ui-3", deadline,
        allow_delegation_handoff=True)
    gateway = owner.workbench_gateway
    with gateway._store.transaction() as db:
        candidates = [dict(row) for row in db.execute("SELECT * FROM workbench_bindings")]
    candidates = [row for row in candidates
                  if json.loads(row["binding_json"])["request"]["owner_run_id"] == delegated_run]
    require(len(candidates) == 1 and bool(candidates[0]["execution_ref"]))
    local = candidates[0]["local_task_id"]
    report["stage"] = "beichen_workbench_feedback_ack"
    while time.monotonic() < deadline:
        value = json.loads(bridge.poll())
        require(not value["workbench_feedback"]["errors"])
        for item in value["deliveries"]:
            bridge.ack(item["response_id"], item["consumer_id"], item["lease_id"])
        routing = gateway._store.get(local)
        task = owner.app.runtime_state.agent_tasks.get_task(local)
        if routing["acknowledged"]:
            with gateway._store.transaction() as db:
                feedbacks = list(db.execute("SELECT run_id FROM workbench_feedback_runs WHERE local_task_id=?", (local,)))
            require(len(feedbacks) == 1)
            callback_run = feedbacks[0]["run_id"]
            callback = owner.app.runtime.get_run_record(callback_run)
            require(gateway.registered_feedback_owner(callback_run, callback) == delegated_run)
            require(task.task_kind == "workbench_task" and task.terminal_disposition == "completed")
            require(task.feedback_accepted_at is not None and task.logical_work_thread_ref is not None)
            require(json.loads(routing["report_json"])["execution_ref"] == routing["execution_ref"])
            if callback.state.status.value == "completed":
                break
            require(callback.state.status.value not in {"failed", "cancelled", "timed_out"})
        time.sleep(0.2)
    else:
        raise RuntimeError("business_test_feedback_deadline")
    require("yichen_invoke_tool" in guard.tool_names)
    return {"real_beichen_delegation_original_feedback_and_exact_ack": True}


def _run_user_conversations(bridge, owner, guard, config_json, deadline):
    """Ordinary isolated-user dialogue, actual model and original memory producer."""
    host = owner.formal_host
    installation_root = Path(bridge._identity_root)
    marker = "TRAVEL-71Q"
    work_marker = "WORK-92Z"
    _complete_beichen(bridge, owner, "帮我记一下周末安排：周六下午去看展，预约编号是 " + marker + "。简短确认，不用工具。",
        "android-local-1", deadline)
    first = host.memory.query_formal_memory_context(host.scope, query_text=marker)
    require(bool(first["records"]))
    record_id = first["records"][0]["canonical_memory_id"]
    before = host.memory.get_formal_memory(host.scope, record_id)
    _complete_beichen(bridge, owner, "这段对话记工作内容：下周一整理报告，项目代号是 " + work_marker + "。简短确认，不用工具。",
        "android-local-2", deadline)
    _, recalled = _complete_beichen(bridge, owner, "我这段对话记下的看展预约编号是什么？只回答编号，不用工具。",
        "android-local-1", deadline)
    require(marker in recalled and work_marker not in recalled)
    _, queried = _complete_beichen(bridge, owner,
        "请用 xingshi_query 查询正式记忆里的“看展”，需要时 xingshi_get_record 读原文，告诉我另一段对话中的预约编号。",
        "android-local-2", deadline)
    require(marker in queried and "xingshi_query" in guard.tool_names)
    source_scope = host.scope.source_scope_id
    bridge.close()
    bridge.open(str(installation_root), config_json)
    reopened = bridge._owner.formal_host
    require(reopened.scope.source_scope_id == source_scope)
    require(reopened.memory.get_formal_memory(reopened.scope, record_id) == before)
    require(reopened.governance.status()["beichen_core_enabled"] is False)
    return {"ordinary_user_two_conversations": True, "actual_m01_producer_and_ack": True,
        "same_path_automatic_recall": True, "cross_dialogue_explicit_memory_tool": True,
        "restart_exact_memory_readback": True, "record_level_backlog_before_ack": True,
        "core_admin_not_enabled": True}


def run_retained_conversation_readback_json(data_dir, java_store):
    """Read and reopen a retained synthetic identity; forbid every HTTP request."""
    root = Path(data_dir).resolve()
    report = {"passed": False, "mode": "retained_conversation_readback", "request_count": 0,
              "identity_recreated": False, "synthetic_only": True, "cleanup_confirmed": False}
    bridge = guard = None
    try:
        previous = json.loads((root / "report.json").read_text(encoding="utf-8"))
        require(previous.get("selected_chains") == "conversations" and previous.get("request_count") == 7)
        require(previous.get("stage") == "user_conversation_batch" and previous.get("cleanup_confirmed") is True)
        logging.disable(logging.CRITICAL)
        guard = BusinessGuard("not-a-real-credential", no_live=True, max_requests=1)
        guard.install()
        import android_bridge as bridge
        require(bridge._owner is None and bridge._identity is None)
        initial = json.loads(bridge.identity_initialize(str(root), java_store, "UTC"))
        identities = initial.get("local_identities", [])
        require(len(identities) == 1 and identities[0].get("account_name") == "business-test"
                and identities[0].get("backup_confirmed") is True)
        person = identities[0]["formal_person_id"]
        ready = json.loads(bridge.identity_unlock("business-test", "Android business test password 2026!"))
        require(ready["formal_person_id"] == person and ready["authenticated"] is True)
        config_json = json.dumps({"provider": "openai", "base_url": BASE, "model_id": MODEL,
                                  "allow_nonlocal": True, "api_key": "not-a-real-credential"})
        bridge.open(str(root), config_json)
        host = bridge._owner.formal_host
        scope = host.scope.source_scope_id
        records = {}
        for marker in ("TRAVEL-71Q", "WORK-92Z"):
            found = host.memory.query_formal_memory_context(host.scope, query_text=marker)
            require(bool(found["records"]))
            for item in found["records"]:
                record_id = item["canonical_memory_id"]
                value = host.memory.get_formal_memory(host.scope, record_id)
                require(marker in json.dumps(value, ensure_ascii=False))
                records[record_id] = value
        producer = bridge._owner.app.experience_journal.page(cursor=0, limit=50)
        watermark = host.memory.formal_memory_m01_watermark(host.scope)
        require(watermark == producer.high_watermark and watermark > 0)
        require(not host.governance.status()["beichen_core_enabled"])
        bridge.close()
        bridge.open(str(root), config_json)
        reopened = bridge._owner.formal_host
        require(reopened.scope.source_scope_id == scope)
        require(reopened.memory.formal_memory_m01_watermark(reopened.scope) == watermark)
        require(all(reopened.memory.get_formal_memory(reopened.scope, key) == value for key, value in records.items()))
        require(not reopened.governance.status()["beichen_core_enabled"])
        report.update(passed=True, records_read=len(records), producer_watermark=watermark,
            exact_reopen_records=True, producer_watermark_unchanged=True, core_admin_unchanged_false=True)
    except BaseException as error:
        report.update(failure=type(error).__name__, failure_frames=[
            {"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
            for frame in traceback.extract_tb(error.__traceback__)[-6:]])
    finally:
        try:
            if bridge is not None:
                bridge.close()
                bridge.identity_lock()
            report["cleanup_confirmed"] = True
        except BaseException:
            report["passed"] = False
        if guard is not None:
            report["request_count"] = guard.count
            report["blocked_attempts"] = guard.blocked
            guard.restore()
            if guard.count or guard.blocked:
                report["passed"] = False
    return json.dumps(report, ensure_ascii=False)


def run_business_json(data_dir, config_json, java_store, no_live=False):
    started = time.monotonic()
    cpu_started = time.process_time()
    root = Path(data_dir).resolve()
    report = {"passed": False, "stage": "preflight", "mode": "no_live_preflight" if no_live else "live_business",
              "request_count": 0, "max_requests": MAX_REQUESTS, "max_output_tokens": MAX_OUTPUT,
              "chains": {}, "cleanup_confirmed": False,
              "cleanup_scope": "runtime_owners_and_in_memory_channel_reference",
              "synthetic_identity_retained": True, "protected_material_may_be_retained": True}
    def sample_memory(label):
        from java import jclass
        report.setdefault("memory_samples_pss_kib", {})[label] = int(jclass("android.os.Debug").getPss())
    previous_logging = logging.root.manager.disable
    guard = bridge = None
    try:
        require(root.parent.name == "instrumentation-business" and root.is_dir())
        config = json.loads(config_json)
        workbench_only = config.get("test_workbench_only", False)
        delegation_only = config.get("test_delegation_only", False)
        conversations_only = config.get("test_user_conversations_only", False)
        require(type(workbench_only) is bool and type(delegation_only) is bool and type(conversations_only) is bool)
        require(not delegation_only or workbench_only)
        require(not conversations_only or not workbench_only)
        report["selected_chains"] = "conversations" if conversations_only else "delegation" if delegation_only else "workbench" if workbench_only else "all"
        require(config["provider"] == "openai" and config["base_url"] == BASE and config["model_id"] == MODEL)
        require(config["allow_nonlocal"] is True and isinstance(config["api_key"], str))
        logging.disable(logging.CRITICAL)
        guard = BusinessGuard(config["api_key"], marker=root / "transport-state.json", no_live=no_live,
            max_requests=8 if conversations_only else MAX_REQUESTS)
        report["max_requests"] = guard.max_requests
        guard.install()
        import android_bridge as bridge
        require(bridge._owner is None and bridge._identity is None)
        report["stage"] = "identity_and_keystore"
        bridge.identity_initialize(str(root), java_store, "UTC")
        report["filesystem_probe"] = _private_filesystem_probe(root / "identity" / "Identities")
        report["native_publication_probe"] = _native_publish_probe(root / "identity" / "Identities", bridge._identity.library_path)
        # A synthetic test identity only; production registration is never skipped.
        pending = json.loads(bridge.identity_create("business-test", "Android Synthetic Test", "Android business test password 2026!", "API34 Test Emulator"))
        require(pending["backup_confirmation_required"] is True)
        package = Path(pending["package_path"])
        require(package.is_file() and package.stat().st_size > 0)
        ready = json.loads(bridge.identity_confirm_backup(pending["formal_person_id"]))
        require(ready["authenticated"] is True)
        report["keystore"] = json.loads(str(java_store.protectionInfo()))
        report["chains"]["real_identity_backup_gate_and_keystore"] = True
        report["stage"] = "open_all_owners"
        runtime_config = config_json
        if delegation_only:
            status, runtime_config, report["preflight"] = _open_shared_catalog(bridge, root, config)
            report["chains"]["formal_shared_catalog_projection_and_session_credential"] = True
        else:
            status = json.loads(bridge.open(str(root), runtime_config))
        owner = bridge._owner
        require(status["workbench"]["state"] == "running")
        require(not status["workbench"]["child_agents"] and not status["workbench"]["web_search"])
        require(not owner.formal_host.governance.status()["beichen_core_enabled"])
        sample_memory("owners_started")
        report["chains"]["authenticated_social_bootstrap"] = True
        report["chains"]["original_parent_only_workbench_started"] = True
        if no_live:
            report.update(passed=True, stage="preflight_completed", run_status="not_submitted")
        elif conversations_only:
            report["stage"] = "user_conversation_batch"
            report["chains"].update(_run_user_conversations(bridge, owner, guard, runtime_config, time.monotonic() + 480))
            report.update(passed=True, stage="business_chains_completed", run_status="completed", final_acked=True)
        else:
            deadline = time.monotonic() + 480
            host = owner.formal_host
            stored = None
            if not workbench_only:
                report["stage"] = "formal_memory_write"
                marker = "Q7M-4826-Z9"
                first_id, _ = _complete_beichen(bridge, owner,
                    "仅用于软件测试：请记住，移动记忆检验的随机编号是 " + marker + "。只简短确认，不使用工具。", "android-ui-1", deadline)
                remembered = host.memory.query_formal_memory_context(host.scope, query_text=marker)
                require(bool(remembered["records"]))
                stored = remembered["records"][0]
                report["chains"]["delivered_m01_to_formal_memory"] = True
                report["stage"] = "same_conversation_recall"
                _, reply = _complete_beichen(bridge, owner, "刚才移动记忆检验的随机编号是什么？只回答编号，不用工具。", "android-ui-1", deadline)
                require(marker in reply and owner.formal_context.health()["status"] == "ready")
                report["chains"]["same_path_automatic_memory"] = True
                report["stage"] = "cross_conversation_explicit_tool_recall"
                _, reply = _complete_beichen(bridge, owner,
                    "用 xingshi_query 工具在正式记忆查询“移动记忆检验”，必要时用 xingshi_get_record 精读，告诉我另一段对话中记下的随机编号。", "android-ui-2", deadline)
                require(marker in reply and "xingshi_query" in guard.tool_names)
                report["chains"]["real_model_explicit_memory_tool"] = True
                sample_memory("after_memory_tool")
            round_value = None
            if not delegation_only:
                report["stage"] = "inspiration_submit"
                round_value = json.loads(bridge.inspiration_start("设计一个不愿继承家族商船、却必须替家人守护航线秘密的角色。"))
                require(bool(round_value["execution_ref"]))
                report["stage"] = "inspiration_terminal_validation_ack"
                while time.monotonic() < deadline:
                    round_value = json.loads(bridge.inspiration_get(round_value["round_id"]))
                    if round_value["status"] not in {"running", "submitting"}:
                        break
                    time.sleep(0.3)
                report["inspiration_status"] = round_value["status"]
                report["inspiration_acknowledged"] = round_value["acknowledged"]
                require(round_value["status"] == "succeeded" and round_value["acknowledged"])
                require(len(round_value["result"]["rows"]) == 1)
                report["chains"]["component_to_original_workbench_to_validated_result_ack"] = True
                sample_memory("after_workbench_terminal")
            report["chains"].update(_run_delegation(bridge, owner, guard, deadline, report))
            report["stage"] = "restart_and_readback"
            if stored is None:
                host.catch_up()
                memories = host.memory.query_formal_memory_context(host.scope, query_text="离线整理读书笔记")
                require(bool(memories["records"]))
                stored = memories["records"][0]
            if stored is not None:
                memory_id = stored["canonical_memory_id"]
                before = host.memory.get_formal_memory(host.scope, memory_id)
            source_scope = host.scope.source_scope_id
            bridge.close()
            bridge.open(str(root), runtime_config)
            reopened = bridge._owner.formal_host
            require(reopened.scope.source_scope_id == source_scope)
            if stored is not None:
                require(reopened.memory.get_formal_memory(reopened.scope, memory_id) == before)
                report["chains"]["restart_memory_exact_readback"] = True
            if round_value is not None:
                require(json.loads(bridge.inspiration_get(round_value["round_id"]))["result"] == round_value["result"])
                report["chains"]["restart_component_result_readback"] = True
            report["chains"]["restart_identity_scope_readback"] = True
            report.update(passed=True, stage="business_chains_completed", run_status="completed", final_acked=True)
    except BaseException as error:
        report["failure"] = type(error).__name__
        code = getattr(error, "code", None)
        if isinstance(code, str) and re.fullmatch(r"[a-z][A-Za-z0-9_.]{1,119}", code):
            report["error_code"] = code
        report["failure_frames"] = [{"file": Path(frame.filename).name, "line": frame.lineno,
                                     "function": frame.name}
                                    for frame in traceback.extract_tb(error.__traceback__)[-8:]]
        report["failure_causes"] = []
        cause = error.__cause__ or error.__context__
        seen = {id(error)}
        while cause is not None and id(cause) not in seen and len(report["failure_causes"]) < 8:
            seen.add(id(cause))
            report["failure_causes"].append({"type": type(cause).__name__,
                "errno": getattr(cause, "errno", None),
                "frames": [{"file": Path(frame.filename).name, "line": frame.lineno,
                            "function": frame.name} for frame in traceback.extract_tb(cause.__traceback__)[-6:]]})
            cause = cause.__cause__ or cause.__context__
        report["passed"] = False
    finally:
        if bridge is not None:
            try:
                bridge.close()
                if bridge._identity is not None:
                    bridge.identity_lock()
                    bridge._identity.close()
                    bridge._identity = None
                    bridge._identity_root = None
                report["cleanup_confirmed"] = True
                report["plaintext_credential_not_persisted_in_test_root"] = _assert_no_plaintext_credential(root, guard.key)
            except BaseException:
                report["passed"] = False
                report["cleanup_confirmed"] = False
        if guard is not None:
            report.update(request_count=guard.count, blocked_attempts=guard.blocked,
                          calls=guard.calls, tool_names=sorted(guard.tool_names))
            guard.restore()
        logging.disable(previous_logging)
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        report["process_cpu_seconds"] = round(time.process_time() - cpu_started, 3)
    return json.dumps(report, ensure_ascii=False)
