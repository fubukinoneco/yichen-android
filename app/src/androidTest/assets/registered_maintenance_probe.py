"""Test APK only: original registered owners, bounded metadata and live receipts.

No channel import, secret input, replacement Runner, request rewrite or SQL
mutation. Native module calls and UI delivery remain MainActivity-owned.
"""
from copy import deepcopy
from contextlib import ExitStack
import hashlib
import json
import re
import stat
import threading
import time


MAX_VIEW_BYTES = 4 * 1024 * 1024
MAX_ATTEMPTS = 64
_state = {}
_ui_reader = None
_cleanup_lock = threading.RLock()
_public_bindings = None

PUBLIC_BINDINGS_PERSON = "33a36d77933e61d876ae896165cc794555fbf4132e6ac4d6f547ad12ef1180be"
PUBLIC_BINDINGS_DEVICE = "5277aabead760f2a2faa4b827c997a9b"
PUBLIC_BINDINGS_WORKSPACE = "6968c33921c671a1b758d876cd416691"


class ProbeError(RuntimeError):
    def __init__(self, code):
        self.code = "registered.maintenance." + code
        super().__init__(self.code)


def check(value, code):
    if not value:
        raise ProbeError(code)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _public_bindings_json(action):
    try:
        return canonical({"ok": True, **action()})
    except Exception:
        if _public_bindings is not None:
            _public_bindings["failed"] = True
            _public_bindings["catalogs"].clear()
        return canonical({"ok": False, "hold_required": True,
            "error_code": "registered.maintenance.public_model_bindings_unavailable"})


def install_public_model_bindings_deny_json():
    """Only a fresh test-owned Python may install this process-lifetime deny."""
    def install():
        global _public_bindings
        import sys
        check(_public_bindings is None and "android_bridge" not in sys.modules,
            "public_model_bindings_cold_start_required")
        from channel_call_queue import ChannelCallQueue
        state = {"blocked": 0, "failed": False, "catalogs": {}, "queue_class": ChannelCallQueue}
        def deny(_queue, _channel_id, *, deadline=None):
            state["blocked"] += 1
            raise ProbeError("public_model_bindings_model_calls_forbidden")
        state["deny"] = deny
        _public_bindings = state
        ChannelCallQueue.enqueue = deny
        return {"guard_installed": True, "guard_retained": True,
            "before_original_bridge_initialization": True, "real_provider_calls_allowed": False}
    return _public_bindings_json(install)


def _public_bindings_guard():
    state = _public_bindings
    check(state is not None and not state["failed"] and state["blocked"] == 0
        and state["queue_class"].enqueue is state["deny"], "public_model_bindings_guard_unavailable")
    return state


def public_model_bindings_deny_receipt_json():
    state = _public_bindings
    installed = state is not None and state["queue_class"].enqueue is state["deny"]
    return canonical({"ok": installed, "guard_installed": installed, "guard_retained": installed,
        "blocked_call_count": state["blocked"] if state is not None else 0,
        "real_provider_calls_allowed": False, "before_original_bridge_initialization": installed})


def _public_auth_binding(current):
    check(current.get("authenticated") is True and not current.get("backup_confirmation_required")
        and type(current.get("generation")) is int and 0 < current["generation"] <= 2**53,
        "public_model_bindings_auth_unavailable")
    return tuple(current[key] for key in ("formal_person_id", "device_id", "native_principal_id",
        "auth_session_id", "generation", "workspace_database_key"))


def _public_bindings_fence():
    state = _public_bindings_guard()
    import sys
    bridge = sys.modules.get("android_bridge")
    check(bridge is state.get("bridge") and bridge is not None, "public_model_bindings_owner_changed")
    with bridge._lock:
        identity = bridge._require_identity()
        check(identity is state.get("identity"), "public_model_bindings_owner_changed")
        with identity.authenticated_operation() as current:
            check(_public_auth_binding(current) == state.get("auth"), "public_model_bindings_auth_changed")
    return state


def public_model_bindings_begin_json():
    def begin():
        state = _public_bindings_guard()
        check("auth" not in state, "public_model_bindings_already_started")
        import sys
        bridge = sys.modules.get("android_bridge")
        check(bridge is not None, "public_model_bindings_original_bridge_missing")
        with bridge._lock:
            identity = bridge._require_identity()
            with identity.authenticated_operation() as current:
                public = identity.workspace_public_credential()
                check((current.get("formal_person_id"), current.get("device_id")) ==
                    (PUBLIC_BINDINGS_PERSON, PUBLIC_BINDINGS_DEVICE)
                    and (public.get("person_id"), public.get("device_id"), public.get("source_workspace_id")) ==
                    (PUBLIC_BINDINGS_PERSON, PUBLIC_BINDINGS_DEVICE, PUBLIC_BINDINGS_WORKSPACE)
                    and public.get("native_generation") == current.get("generation"),
                    "public_model_bindings_synthetic_identity_required")
                state.update(bridge=bridge, identity=identity, auth=_public_auth_binding(current))
        return {"synthetic_identity_verified": True}
    return _public_bindings_json(begin)


def _public_test_endpoint(value):
    from urllib.parse import urlsplit
    if (not isinstance(value, str) or not 1 <= len(value) <= 2048
            or any(not "\x21" <= char <= "\x7e" for char in value)
            or any(char in value for char in ("?", "#", "\\")) or value.endswith("/")):
        return False
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        return (value.startswith("https://") and parsed.scheme == "https" and host is not None
            and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+invalid", host) is not None
            and re.fullmatch(re.escape(host) + r"(?::[0-9]{1,5})?", parsed.netloc) is not None
            and parsed.username is None and parsed.password is None and not parsed.query and not parsed.fragment
            and (parsed.port is None or 1 <= parsed.port <= 65535))
    except ValueError:
        return False


def _public_catalog_projection(snapshot, owner):
    check(owner in ("beichen", "workbench"), "public_model_bindings_owner_invalid")
    revision = snapshot.get("catalog_revision") if type(snapshot) is dict else None
    valid_revision = type(revision) is int and 0 < revision <= 2**53
    result = {"owner": owner, "catalog_revision": revision if valid_revision else None, "status": "unavailable"}
    def unavailable(reason):
        return {**result, "reason": reason}
    if type(snapshot) is not dict or snapshot.get("owner") != owner or not valid_revision:
        return unavailable("catalog_shape_invalid")
    rows = snapshot.get("channels")
    if type(rows) is not list or len(rows) > 256:
        return unavailable("catalog_shape_invalid")
    if not rows:
        return unavailable("no_channels")
    bindings = snapshot.get("bindings")
    roles = bindings.get(owner) if type(bindings) is dict else None
    role = "primary_chat" if owner == "beichen" else "parent"
    binding = roles.get(role) if type(roles) is dict else None
    if binding is None:
        return unavailable("selected_binding_missing")
    if type(binding) is not dict or set(binding) != {"channel_id", "model_id"}:
        return unavailable("selected_binding_invalid")
    def identifier(value):
        return isinstance(value, str) and 1 <= len(value) <= 128 and all("\x21" <= char <= "\x7e" for char in value)
    if not all(identifier(binding[key]) for key in ("channel_id", "model_id")):
        return unavailable("selected_binding_invalid")
    candidates = [row["channel"] for row in rows if type(row) is dict and type(row.get("channel")) is dict
        and row["channel"].get("channel_id") == binding["channel_id"]]
    if len(candidates) != 1:
        return unavailable("selected_channel_not_unique")
    channel = candidates[0]
    models = channel.get("models")
    if type(models) is not list or len(models) > 256:
        return unavailable("selected_model_invalid")
    selected = [model for model in models if type(model) is dict and model.get("model_id") == binding["model_id"]]
    if len(selected) != 1:
        return unavailable("selected_model_not_unique")
    provider_model = selected[0].get("provider_model")
    if not isinstance(provider_model, str) or not 1 <= len(provider_model) <= 2048 or any(
            not "\x21" <= char <= "\x7e" for char in provider_model):
        return unavailable("selected_model_invalid")
    if not _public_test_endpoint(channel.get("base_url")):
        return unavailable("non_test_endpoint_withheld")
    return {**result, "status": "available", "model": {"channel_id": binding["channel_id"],
        "model_id": binding["model_id"], "provider_model": provider_model, "base_url": channel["base_url"]}}


def _public_unique_object(pairs):
    value = {}
    for key, item in pairs:
        check(key not in value, "public_model_bindings_duplicate_json_key")
        value[key] = item
    return value


def public_model_bindings_project_json(owner, raw):
    """The original snapshot stays in this process; only this whitelist can leave it."""
    def project():
        state = _public_bindings_fence()
        expected = ("beichen", "workbench")
        check(len(state["catalogs"]) < 2 and owner == expected[len(state["catalogs"])],
            "public_model_bindings_fixed_catalog_order_required")
        check(isinstance(raw, str) and len(raw.encode("utf-8")) <= MAX_VIEW_BYTES,
            "public_model_bindings_snapshot_budget_exceeded")
        snapshot = json.loads(raw, object_pairs_hook=_public_unique_object)
        projected = _public_catalog_projection(snapshot, owner)
        _public_bindings_fence()
        state["catalogs"][owner] = projected
        return {"catalog_projected": True}
    return _public_bindings_json(project)


def public_model_bindings_finish_json():
    def finish():
        state = _public_bindings_fence()
        check(tuple(state["catalogs"]) == ("beichen", "workbench") and not state.get("finished"),
            "public_model_bindings_two_fixed_catalogs_required")
        state["finished"] = True
        available = all(row["status"] == "available" for row in state["catalogs"].values())
        return {"identity": {"person_id": PUBLIC_BINDINGS_PERSON, "device_id": PUBLIC_BINDINGS_DEVICE,
            "workspace_id": PUBLIC_BINDINGS_WORKSPACE, "native_generation": state["auth"][4]},
            "catalogs": state["catalogs"], "exact_binding_fields_available": available, "hold_required": not available,
            "binding_metadata_only": True, "execution_readiness_proven": False,
            "normal_main_initialization_unchanged": True, "extra_provider_key_or_private_file_reads": False}
    return _public_bindings_json(finish)


def sha(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def text_sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def catalog_digest(snapshot):
    check(snapshot.get("owner") in {"beichen", "workbench"} and isinstance(snapshot.get("channels"), list)
        and len(snapshot["channels"]) <= 256, "catalog_shape_invalid")
    channels = []
    for row in snapshot["channels"]:
        definition, credential = row["channel"], row.get("credential")
        check("api_key" not in definition and "credential_value" not in definition, "catalog_secret_shape_invalid")
        channels.append({"channel": definition, "credential": None if credential is None else {
            key: credential[key] for key in ("generation", "storage", "remembered", "credential_present")}})
    return sha({"owner": snapshot["owner"], "catalog_revision": snapshot["catalog_revision"],
        "channels": sorted(channels, key=lambda row: row["channel"]["channel_id"]),
        "bindings": snapshot["bindings"], "model_permissions": snapshot["model_permissions"]})


def physical_route(definition, model_id):
    models = [item for item in definition["models"] if item["model_id"] == model_id]
    check(len(models) == 1, "selected_model_not_unique")
    return sha({"provider_id": definition["provider_id"], "adapter": definition["adapter"],
        "base_url": definition["base_url"], "provider_model": models[0]["provider_model"]})


def catalog_summary(snapshot):
    rows = []
    for item in snapshot["channels"]:
        definition, credential = item["channel"], item.get("credential")
        rows.append({"channel_id": definition["channel_id"], "adapter": definition["adapter"],
            "channel_role": definition["channel_role"], "model_ids": [model["model_id"] for model in definition["models"]],
            "definition_sha256": sha(definition), "available": item["available"],
            "thinking_mode": definition.get("options", {}).get("android_deepseek_thinking_mode", "default")
                if definition["adapter"] == "deepseek" else "not_deepseek",
            "credential": None if credential is None else {key: credential[key] for key in
                ("generation", "storage", "remembered", "credential_present")}})
    selected = snapshot["bindings"][snapshot["owner"]].get("primary_chat" if snapshot["owner"] == "beichen" else "parent")
    if selected is not None:
        definition = next(item["channel"] for item in snapshot["channels"]
            if item["channel"]["channel_id"] == selected["channel_id"])
        selected = {**selected, "adapter": definition["adapter"],
            "physical_route_sha256": physical_route(definition, selected["model_id"])}
    return {"owner": snapshot["owner"], "catalog_revision": snapshot["catalog_revision"],
        "catalog_sha256": catalog_digest(snapshot), "channel_count": len(rows), "channels": rows,
        "selected": selected, "model_permissions_sha256": sha(snapshot["model_permissions"])}


def usage_projection(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "input_tokens", "output_tokens",
                "prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "cache_creation_input_tokens",
                "cache_read_input_tokens", "reasoning_tokens"):
        count = value.get(key)
        if type(count) is int and 0 <= count <= 2**53:
            result[key] = count
    for parent in ("prompt_tokens_details", "completion_tokens_details", "input_tokens_details", "output_tokens_details"):
        detail = value.get(parent)
        if isinstance(detail, dict):
            for key in ("cached_tokens", "reasoning_tokens", "audio_tokens", "accepted_prediction_tokens", "rejected_prediction_tokens"):
                count = detail.get(key)
                if type(count) is int and 0 <= count <= 2**53:
                    result[parent + "." + key] = count
    return result


def wire_projection(body):
    check(isinstance(body, dict), "wire_body_invalid")
    messages = body.get("messages", [])
    check(isinstance(messages, list) and len(messages) <= 10000, "wire_messages_invalid")
    totals = {"message_count": len(messages), "assistant_count": 0, "tool_result_count": 0,
        "content_utf8_bytes": 0, "assistant_reasoning_utf8_bytes": 0, "tool_result_utf8_bytes": 0}
    for item in messages:
        check(isinstance(item, dict), "wire_message_invalid")
        role, content = item.get("role"), item.get("content")
        size = len(content.encode("utf-8")) if isinstance(content, str) else len(canonical(content).encode("utf-8"))
        totals["content_utf8_bytes"] += size
        if role == "assistant":
            totals["assistant_count"] += 1
            reasoning = item.get("reasoning_content")
            if isinstance(reasoning, str):
                totals["assistant_reasoning_utf8_bytes"] += len(reasoning.encode("utf-8"))
        if role == "tool":
            totals["tool_result_count"] += 1
            totals["tool_result_utf8_bytes"] += size
    tools = body.get("tools", [])
    totals.update(tool_definition_count=len(tools) if isinstance(tools, list) else 0,
        tool_definitions_utf8_bytes=len(canonical(tools).encode("utf-8")),
        request_utf8_bytes=len(canonical(body).encode("utf-8")), request_sha256=sha(body),
        provider_model_sha256=sha(body.get("model")),
        thinking_type=body.get("thinking", {}).get("type", "unset") if isinstance(body.get("thinking"), dict) else "unset")
    return totals


class RegisteredObserver:
    """Observe original instance calls; every positional/keyword value is forwarded."""
    def __init__(self, adapter, expected, authorize, *, max_requests, phone_batch_nonce=None):
        phone = isinstance(phone_batch_nonce, str) and re.fullmatch(r"[a-f0-9]{32}", phone_batch_nonce) is not None
        check(phone_batch_nonce is None or phone, "phone_batch_nonce_invalid")
        check(max_requests is None or type(max_requests) is int and 1 <= max_requests <= (432 if phone else MAX_ATTEMPTS), "request_budget_invalid")
        check(not phone or max_requests == 432, "phone_batch_fixed_budget_required")
        self.adapter, self.expected, self.authorize = adapter, expected, authorize
        self._phone_nonce, self._phone_case = phone_batch_nonce, None
        self._phone_rejections = []
        self._phone_failed_cases, self._phone_tickets = set(), {}
        self._phone_unassigned_rejections = 0
        self.max_requests = max_requests
        self._lock, self._local = threading.RLock(), threading.local()
        self.records, self._originals = [], []
        self._active_executions = self._in_flight = 0
        self._stopping = self._closed = False
        self._guard_failure = None

    def phone_case_begin(self, nonce, case_id, session_id=None):
        with self._lock:
            check(nonce == self._phone_nonce and nonce is not None, "phone_batch_nonce_changed")
            check(self._active_executions == self._in_flight == 0 and not self._stopping, "phone_previous_case_not_idle")
            expected = 1 if self._phone_case is None else self._phone_case["index"] + 1
            check(case_id == "P%02d" % expected and expected <= 18, "phone_fixed_case_order_changed")
            self._phone_case = {"index": expected, "case_id": case_id, "started": time.monotonic(),
                "start_count": len(self.records), "ready": threading.Event(), "session_id": session_id, "run_id": None}

    def phone_bind_run(self, nonce, session_id, run_id):
        with self._lock:
            case = self._phone_case
            check(nonce == self._phone_nonce and case is not None and case["session_id"] == session_id,
                "phone_dispatch_not_current_case")
            check(case["run_id"] in (None, run_id), "phone_more_than_one_case_run")
            case["run_id"] = run_id

    def _phone_reject(self, error):
        if self._phone_nonce is None or getattr(error, "_phone_observer", None) is self:
            return
        error._phone_observer = self
        with self._lock:
            case_id = None if self._phone_case is None else self._phone_case["case_id"]
            if case_id is None:
                self._phone_unassigned_rejections += 1
            else:
                self._phone_failed_cases.add(case_id)
            if len(self._phone_rejections) < 128:
                self._phone_rejections.append({"case_id": case_id, "error_code": error.code,
                    "physical_request_started": False, "charged_call_claimed": False})

    def _phone_admission_error(self, error):
        self._phone_reject(error if isinstance(error, ProbeError)
            else ProbeError("phone_original_admission_unconfirmed"))

    def phone_case_ready(self, nonce, case_id):
        with self._lock:
            check(nonce == self._phone_nonce and self._phone_case is not None
                and self._phone_case["case_id"] == case_id, "phone_case_binding_changed")
            self._phone_case["ready"].set()

    def _phone_admit(self):
        if self._phone_nonce is None:
            return None
        try:
            with self._lock:
                case = self._phone_case
                check(not self._stopping and not self._closed, "live_guard_stopping")
                check(case is not None, "phone_case_not_started")
            remaining = 360 - (time.monotonic() - case["started"])
            check(remaining > 0, "phone_case_time_budget_exceeded")
            check(case["ready"].wait(min(10, remaining)), "phone_case_setup_not_ready")
            with self._lock:
                check(not self._stopping and not self._closed, "live_guard_stopping")
                check(case is self._phone_case, "phone_case_changed_during_dispatch")
                check(time.monotonic() - case["started"] < 360, "phone_case_time_budget_exceeded")
                check(len(self.records) - case["start_count"] < 24, "phone_case_request_budget_exceeded")
            return case["case_id"]
        except ProbeError as error:
            self._phone_reject(error)
            raise

    def _phone_queue_authority(self, queue, channel_id):
        check(not self._stopping and not self._closed, "live_guard_stopping")
        check(self._queued and queue is self._transport.queue and channel_id == self.expected["channel_id"]
            and getattr(self._local, "binding", None) is not None
            and getattr(self._local, "phone_case", None) is self._phone_case,
            "phone_unobserved_model_owner_forbidden")
        self.authorize(self._local.request)

    def _install_phone_queue_guard(self):
        from channel_call_queue import ChannelCallQueue
        original_enqueue, original_acquire = ChannelCallQueue.enqueue, ChannelCallQueue.acquire

        def enqueue(queue, channel_id, *, deadline=None):
            try:
                self._phone_queue_authority(queue, channel_id)
                ticket = original_enqueue(queue, channel_id, deadline=deadline)
                with self._lock:
                    self._phone_tickets[ticket] = (dict(self._local.binding), self._phone_case)
                return ticket
            except BaseException as error:
                self._phone_admission_error(error)
                raise

        def acquire(queue, ticket, *, cancellation_check=None):
            lease = None
            try:
                self._phone_queue_authority(queue, ticket.channel_id)
                with self._lock:
                    issued = self._phone_tickets.get(ticket)
                    check(issued is not None and issued[0] == self._local.binding and issued[1] is self._phone_case,
                        "phone_unobserved_queue_ticket_forbidden")
                lease = original_acquire(queue, ticket, cancellation_check=cancellation_check)
                self._phone_queue_authority(queue, ticket.channel_id)
                return lease
            except BaseException as error:
                if lease is not None:
                    lease.release()
                self._phone_admission_error(error)
                raise
            finally:
                with self._lock:
                    self._phone_tickets.pop(ticket, None)

        self._replace(ChannelCallQueue, "enqueue", enqueue)
        self._replace(ChannelCallQueue, "acquire", acquire)

    def install(self):
        check(not self._originals and getattr(self.adapter, "transport", None) is not None, "observer_install_invalid")
        from core.llm_core.remote_call.http_transport import HttpTransport
        from mobile_channels import QueuedHttpTransport
        self._transport = self.adapter.transport
        self._queued = isinstance(self._transport, QueuedHttpTransport)
        self._http = self._transport.transport if self._queued else self._transport
        check(isinstance(self._http, HttpTransport), "original_http_transport_missing")
        check(not self._queued or self._transport.channel_id == self.expected["channel_id"],
            "original_queue_route_changed")
        if self._phone_nonce is not None:
            from channel_call_queue import ChannelCallQueue
            check(all(getattr(getattr(ChannelCallQueue, name), "__module__", None) == "channel_call_queue"
                for name in ("enqueue", "acquire")), "phone_existing_queue_guard_forbidden")
        original_execute = self.adapter.execute
        def execute(request, progress=None, resume_state=None):
            prior = getattr(self._local, "binding", None)
            prior_request = getattr(self._local, "request", None)
            prior_case = getattr(self._local, "phone_case", None)
            dispatched = False
            with self._lock:
                check(not self._stopping and not self._closed, "live_guard_stopping")
                self._active_executions += 1
            try:
                self.authorize(request)
                check(request.route.channel_id == self.expected["channel_id"] and request.route.model_id == self.expected["model_id"],
                    "original_selected_route_changed")
                envelope = request.reply_to.get("beichen_hub") if isinstance(request.reply_to, dict) else None
                check(isinstance(envelope, dict) and envelope.get("run_id") == request.trace_id
                    and isinstance(envelope.get("invocation_id"), str), "original_gateway_binding_missing")
                self._local.binding = {"run_id": request.trace_id, "invocation_id": envelope["invocation_id"]}
                self._local.request = request
                if self._phone_nonce is not None:
                    self._phone_admit()
                    self._local.phone_case = self._phone_case
                    self.authorize(request)
                dispatched = True
                return original_execute(request, progress=progress, resume_state=resume_state)
            except BaseException as error:
                if isinstance(error, ProbeError) or not dispatched:
                    self._phone_admission_error(error)
                if self.max_requests is None and isinstance(error, ProbeError):
                    with self._lock:
                        self._guard_failure = {"error_code": error.code,
                            "classification": "test_observer_guard_failure_not_provider_failure"}
                raise
            finally:
                self._local.binding = prior
                self._local.request = prior_request
                self._local.phone_case = prior_case
                with self._lock:
                    self._active_executions -= 1
        self._replace(self.adapter, "execute", execute)
        # Observe after the original FIFO and credential admission, not before it.
        transport = self._http
        original_json = transport.request_json
        def request_json(*args, **kwargs):
            record = self._begin(args, kwargs)
            try:
                value = original_json(*args, **kwargs)
                with self._lock:
                    self._result(record, value)
                    record["outcome"] = "response_received"
                return value
            except BaseException as error:
                with self._lock:
                    record["outcome"] = "error"
                    record["error_type"] = type(error).__name__
                raise
            finally:
                with self._lock:
                    self._in_flight -= 1
        self._replace(transport, "request_json", request_json)
        original_stream = transport.stream_sse
        def stream_sse(*args, **kwargs):
            record = self._begin(args, kwargs)
            try:
                for event in original_stream(*args, **kwargs):
                    with self._lock:
                        self._result(record, event)
                    yield event
                with self._lock:
                    record["outcome"] = "response_received"
            except BaseException as error:
                with self._lock:
                    record["outcome"] = "error"
                    record["error_type"] = type(error).__name__
                raise
            finally:
                with self._lock:
                    self._in_flight -= 1
        self._replace(transport, "stream_sse", stream_sse)
        if self._phone_nonce is not None:
            self._install_phone_queue_guard()
        return self

    def _replace(self, owner, name, value):
        self._originals.append((owner, name, name in owner.__dict__, owner.__dict__.get(name), value))
        setattr(owner, name, value)

    def _begin(self, args, kwargs):
        try:
            return self._begin_admitted(args, kwargs)
        except BaseException as error:
            self._phone_admission_error(error)
            raise

    def _begin_admitted(self, args, kwargs):
        phone_case = self._phone_admit()
        check(getattr(self._local, "binding", None) is not None, "transport_outside_original_gateway")
        if phone_case is not None:
            self.authorize(self._local.request)
        check(args[:2] == ("POST", "/chat/completions"), "unexpected_original_transport_operation")
        body = kwargs.get("json_body")
        projected = wire_projection(body)
        check(projected["provider_model_sha256"] == self.expected["provider_model_sha256"], "physical_model_changed")
        check(self.adapter.transport is self._transport
            and (not self._queued or self._transport.transport is self._http
                and self._transport.channel_id == self.expected["channel_id"]), "original_transport_changed")
        check(text_sha(self._http.base_url) == self.expected["base_url_sha256"], "physical_endpoint_changed")
        with self._lock:
            check(not self._stopping and not self._closed, "live_guard_stopping")
            check(self.max_requests is None or len(self.records) < self.max_requests, "live_request_budget_exceeded")
            if phone_case is not None:
                check(self._phone_case["case_id"] == phone_case
                    and len(self.records) - self._phone_case["start_count"] < 24, "phone_case_request_budget_exceeded")
                check(time.monotonic() - self._phone_case["started"] < 360, "phone_case_time_budget_exceeded")
            repeated = [item for item in self.records if item["request_sha256"] == projected["request_sha256"]]
            record = {**self._local.binding, **projected, "request_index": len(self.records) + 1,
                "same_wire_preceding_attempts": len(repeated), "same_wire_prior_response_received":
                    any(item["outcome"] == "response_received" for item in repeated), "outcome": "in_flight", "usage": {}}
            self.records.append(record)
            if phone_case is not None:
                record["phone_case_id"] = phone_case
            self._in_flight += 1
        return record

    @staticmethod
    def _result(record, value):
        if isinstance(value, dict):
            record["usage"].update(usage_projection(value.get("usage")))
            identifier = value.get("id")
            if isinstance(identifier, str):
                record["provider_response_id_sha256"] = text_sha(identifier)

    def snapshot(self):
        with self._lock:
            result = {"request_count": len(self.records), "max_requests": self.max_requests,
                "in_flight_count": self._in_flight, "active_execution_count": self._active_executions,
                "new_requests_blocked": self._stopping, "guard_installed": bool(self._originals),
                "original_request_unchanged": True, "headers_or_credentials_read": False,
                "records": deepcopy(self.records)}
            if self.max_requests is None:
                result["test_guard_failure"] = deepcopy(self._guard_failure)
            if self._phone_nonce is not None:
                result["phone_case_request_counts"] = {"P%02d" % index: sum(
                    row.get("phone_case_id") == "P%02d" % index for row in self.records) for index in range(1, 19)}
                result["phone_rejections"] = deepcopy(self._phone_rejections)
                result["phone_case_failed"] = {"P%02d" % index: "P%02d" % index in self._phone_failed_cases
                    for index in range(1, 19)}
                result["phone_unassigned_rejection_count"] = self._phone_unassigned_rejections
                result["phone_queue_guard_intact"] = bool(self._originals) and all(owner.__dict__.get(name) is installed
                    for owner, name, _, _, installed in self._originals)
                result["physical_charge_claimed"] = False
                result["request_count_basis"] = "original_http_transport_admitted_attempts_including_errors"
            return result

    def seal(self):
        with self._lock:
            self._stopping = True
            if self._phone_case is not None:
                self._phone_case["ready"].set()

    def close(self, *, passive=False):
        with self._lock:
            if not passive:
                self._stopping = True
            check(self._active_executions == self._in_flight == 0, "observer_work_still_active")
            check(not self._phone_tickets, "phone_queue_tickets_still_active")
            # Validate the whole overlay set before restoring any one method.
            check(all(owner.__dict__.get(name) is installed for owner, name, _, _, installed in self._originals),
                "observer_replaced_by_other_owner")
            self._stopping = True
            for owner, name, existed, prior, installed in reversed(self._originals):
                if existed:
                    setattr(owner, name, prior)
                else:
                    delattr(owner, name)
            self._originals.clear()
            self._closed = True


def set_ui_reader(reader):
    global _ui_reader
    check(not _state and _ui_reader is None and reader is not None, "ui_reader_order_invalid")
    _ui_reader = reader


def _scope(bridge):
    identity = bridge._require_identity()
    current = identity.status()
    binding = tuple(current[key] for key in ("identity_directory", "formal_person_id", "workspace_database_key",
        "native_principal_id", "auth_session_id", "generation", "device_id"))
    check(current["authenticated"] and not current.get("backup_confirmation_required"), "original_identity_not_ready")
    if "identity_binding" not in _state:
        _state["identity_binding"] = binding
    check(_state["identity_binding"] == binding, "original_identity_scope_changed")
    owner = bridge._require_owner()
    check(owner.formal_host is bridge._formal_host and owner.app is owner.formal_host.app
        and not owner._uses_environment_key, "original_owner_binding_changed")
    return owner


def _retained_summary(owner):
    root = owner.app.project_root / "runtime_state" / "beichen_hub"
    result = {}
    for name in ("local_tool_authoring.sqlite3", "sequence_authoring.sqlite3", "framework_sequence_guidance.sqlite3"):
        path = root / name
        try:
            status = path.lstat()
        except FileNotFoundError:
            result[name] = {"exists": False, "initialized": False}
            continue
        check(stat.S_ISREG(status.st_mode), "retained_store_not_regular")
        with path.open("rb") as source:
            header = source.read(16)
        result[name] = {"exists": True, "bytes": status.st_size,
            "basic_sqlite_header_valid": status.st_size >= 100 and header == b"SQLite format 3\x00"}
    return result


def _protected_digest(catalog):
    # These are opaque vault references and generations, never vault ciphertext
    # or provider key values. Hash inside the original authorized owner scope.
    with catalog._authorized(), catalog.database.transaction(write=False) as db:
        rows = [dict(row) for row in db.execute("SELECT channel_id,credential_generation,vault_ref "
            "FROM mobile_channel_protected_credentials ORDER BY channel_id")]
    check(len(rows) <= 256, "protected_metadata_budget_exceeded")
    return sha(rows)


def _persona_static(state):
    # Per-conversation active selections are runtime state, not a profile edit.
    value = state.model_dump(mode="json", exclude={"active_work_modes"})
    value["work_modes"] = sorted(value["work_modes"], key=lambda mode: mode["mode_id"])
    return value


def _persona_retention(owner, view=None):
    from core.beichen_hub.contracts import PersonaState
    from core.beichen_hub.prompting.persona_store import _persona_static_revision
    state, revision = owner.app.persona_store.snapshot_with_static_revision()
    actual = owner.persona_content.snapshot()
    check(view is None or view == actual, "persona_public_owner_mismatch")
    check(actual["expected_base_revision"] == revision, "persona_revision_changed_during_read")
    check(len(canonical(_persona_static(state)).encode("utf-8")) <= MAX_VIEW_BYTES,
        "persona_metadata_budget_exceeded")
    history = []
    for index, path in enumerate(owner.app.persona_store.governed_history_paths(), 1):
        try:
            info = path.lstat()
        except FileNotFoundError:
            history.append({"slot": index, "exists": False})
            continue
        check(stat.S_ISREG(info.st_mode) and info.st_size <= MAX_VIEW_BYTES, "persona_history_file_invalid")
        with path.open("rb") as source:
            content = source.read(MAX_VIEW_BYTES + 1)
        check(len(content) <= MAX_VIEW_BYTES, "persona_history_budget_exceeded")
        historical = PersonaState.model_validate_json(content)
        history.append({"slot": index, "exists": True, "static_revision": _persona_static_revision(historical),
            "configuration_sha256": sha(_persona_static(historical)),
            "original_file_sha256": hashlib.sha256(content).hexdigest()})
    permanent = {"configuration_sha256": sha(_persona_static(state)), "static_revision": revision,
        "effective_appearance_sha256": sha(actual["appearance"]),
        "global_work_mode_id": actual["work_mode_selection"]["mode_id"],
        "global_scope_sha256": sha(actual["work_mode_selection"]["scope_key"]), "governed_history": history}
    return {"permanent_configuration_sha256": sha(permanent), **permanent,
        "work_mode_count": len(state.work_modes), "schema_version": state.schema_version,
        "excludes_conversation_selections_and_proposal_deadlines": True}


def _initialized_retention(owner):
    from contextlib import closing
    import sqlite3
    from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri
    from mobile_user_data_retention import _read_marker, preflight
    from xingshi_business_contracts import DATASETS
    root, host = owner.app.project_root, owner.formal_host
    initialized = sorted(_read_marker(root / ".user-data-retention.json"))
    files = {}
    for kind in initialized:
        preflight(root, kind)
        files[kind] = {"previously_initialized": True, "original_file_preflight_passed": True}
    host.governance.authorize(host.scope, action="formal_memory.read")
    if host.namespace_registry is not None:
        host.namespace_registry.require_active()
    scopes = sorted({scope.workspace_id for scope in host.cognition_scopes})
    check(1 <= len(scopes) <= 64, "cognition_scope_budget_exceeded")
    datasets = {}
    with closing(sqlite3.connect(sqlite_file_uri(host.database.path) + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        installed = [table in present for table, key in DATASETS.values()]
        check(all(installed) or not any(installed), "cognition_dataset_schema_partial")
        for name, (table, key) in DATASETS.items():
            if table not in present:
                datasets[name] = {"installed": False}
                continue
            clauses = ",".join("?" for _ in scopes)
            size = db.execute(f"SELECT COUNT(*) AS n,COALESCE(SUM(length(CAST({key} AS BLOB))),0) AS key_bytes "
                f"FROM {table} WHERE workspace_id IN ({clauses})", scopes).fetchone()
            check(size["n"] <= 10000 and size["key_bytes"] <= 2 * 1024 * 1024,
                "cognition_metadata_budget_exceeded")
            rows = [{"scope_sha256": sha(row["workspace_id"]), "id": row[key], "revision": row["revision"]}
                for row in db.execute(f"SELECT workspace_id,{key},revision FROM {table} "
                    f"WHERE workspace_id IN ({clauses}) ORDER BY workspace_id,{key}", scopes)]
            check(len(rows) == size["n"], "cognition_metadata_snapshot_changed")
            datasets[name] = {"installed": True, "record_count": len(rows), "identity_revision_sha256": sha(rows)}
    return {"initialized_kinds": initialized, "original_files": files, "datasets": datasets,
        "authorized_scope_sha256": sha(scopes), "dataset_count": len(DATASETS),
        "record_json_read_or_output": False, "fingerprint_contract": "owned_record_identity_and_revision_not_content"}


def _memory_content_retention(owner):
    """Test-only scoped physical-row fingerprints; never return memory content."""
    from contextlib import closing
    import sqlite3
    from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri
    host = owner.formal_host
    host.governance.authorize(host.scope, action="formal_memory.read")
    if host.namespace_registry is not None:
        host.namespace_registry.require_active()
    for scope in host.cognition_scopes:
        host.cognition_view(scope).governance.authorize(scope, action="formal_memory.read")
    scopes = sorted({scope.workspace_id for scope in host.cognition_scopes})
    check(1 <= len(scopes) <= 64, "memory_retention_scope_budget_exceeded")
    tables = ("formal_memory_records", "formal_memory_revisions")
    result, total_bytes, total_rows = {}, 0, 0
    with closing(sqlite3.connect(sqlite_file_uri(host.database.path) + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check(all(table in present for table in tables), "memory_retention_schema_missing")
        clauses = ",".join("?" for _ in scopes)
        for table in tables:
            columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            quoted = ['"' + column.replace('"', '""') + '"' for column in columns]
            byte_sum = "+".join(f'COALESCE(length(CAST({column} AS BLOB)),0)' for column in quoted)
            size = db.execute(f"SELECT COUNT(*),COALESCE(SUM({byte_sum}),0) FROM {table} "
                f"WHERE workspace_id IN ({clauses})", scopes).fetchone()
            total_rows += size[0]
            total_bytes += size[1]
            check(total_rows <= 10000 and total_bytes <= 256 * 1024 * 1024,
                "memory_retention_content_budget_exceeded")
            digest, count = hashlib.sha256(), 0
            for row in db.execute(f"SELECT * FROM {table} WHERE workspace_id IN ({clauses}) "
                    "ORDER BY workspace_id,canonical_memory_id,revision", scopes):
                item = {"scope_sha256": sha(row["workspace_id"]),
                    "record_id": row["canonical_memory_id"], "revision": row["revision"],
                    "physical_row_sha256": sha(dict(row))}
                digest.update(canonical(item).encode("utf-8") + b"\n")
                count += 1
            check(count == size[0], "memory_retention_snapshot_changed")
            result[table] = {"record_count": count, "complete_physical_rows_sha256": digest.hexdigest()}
    return {"fingerprint_contract": "scoped_complete_physical_record_and_revision_rows",
        "record_content_output": False, "tables": result}


def _user_pin_retention(owner):
    from mobile_sequence_framework_assets import STANDARD_GUIDE_IDS
    activation = owner.app.sequence_activation_owner.store
    with activation.lock:
        pins = [{"protocol_id": key[0], "version": key[1], "definition_sha256": key[2]}
            for key in activation.protocols if key[0] not in STANDARD_GUIDE_IDS]
        check(len(pins) <= 2048, "user_protocol_pin_budget_exceeded")
        pins.sort(key=lambda item: (item["protocol_id"], item["version"], item["definition_sha256"]))
        heads = [{"protocol_id": key, **value} for key, value in activation.heads.items()
            if key not in STANDARD_GUIDE_IDS]
    return {"retained_exact_pin_count": len(pins), "retained_exact_pins_sha256": sha(pins),
        "lifecycle_sha256": sha(sorted(heads, key=lambda item: item["protocol_id"]))}


def _formal_history_metadata(page):
    if page is None:
        return {"history_observed": False, "history_total": None, "history_page_complete": False, "history": []}
    check(isinstance(page, dict) and isinstance(page.get("records"), list) and len(page["records"]) <= 25
        and type(page.get("total")) is int and page["total"] >= len(page["records"]), "formal_history_page_invalid")
    return {"history_observed": True, "history_total": page["total"], "history_page_complete": page["total"] <= 25,
        "history": [{key: item.get(key) for key in (
            "run_id", "task_kind", "period_key", "run_status", "job_state", "dispatch_state",
            "recovery_required", "cold_start_abandoned", "unknown_effects", "completed_steps",
            "total_steps", "organized_through_unix_ms")} for item in page["records"]]}


def phone_live_prerequisites(owner, snapshot, automatic):
    """Bounded projection of the original owner's existing read interfaces only."""
    from core.beichen_hub.model_roles import MODEL_ROLE_OPERATIONS
    selected = snapshot["bindings"]["beichen"].get("primary_chat")
    roles = owner.app.model_role_settings.get()["roles"]
    check(type(roles) is dict and set(roles) == set(MODEL_ROLE_OPERATIONS), "phone_prerequisites_roles_invalid")
    core = owner.formal_host.governance.status()["beichen_core_enabled"]
    nonlocal_allowed = snapshot["model_permissions"]["nonlocal_allowed"]
    check(type(core) is bool and type(nonlocal_allowed) is bool and type(automatic["enabled"]) is bool
          and type(automatic["revision"]) is int, "phone_prerequisites_boolean_metadata_invalid")
    enabled = []
    for binding in roles.values():
        if binding is not None:
            check(type(binding) is dict and type(binding.get("enabled")) is bool, "phone_prerequisites_binding_invalid")
            if binding["enabled"]:
                enabled.append(binding)
    def same(binding):
        return (type(binding) is dict and type(selected) is dict
                and all(binding.get(key) == selected.get(key) for key in ("channel_id", "model_id")))
    capabilities, operations = [], []
    if selected is not None:
        check(type(selected) is dict and set(selected) == {"channel_id", "model_id"}, "phone_prerequisites_selection_invalid")
        rows = [row["channel"] for row in snapshot["channels"] if row["channel"]["channel_id"] == selected["channel_id"]]
        check(len(rows) == 1, "phone_prerequisites_selected_channel_not_unique")
        models = [model for model in rows[0]["models"] if model["model_id"] == selected["model_id"]]
        check(len(models) == 1, "phone_prerequisites_selected_model_not_unique")
        for field in ("capabilities", "operations"):
            values = models[0][field]
            check(type(values) is list and len(values) <= 32 and all(type(item) is str and
                  re.fullmatch(r"[a-z][a-z0-9_]{0,63}", item) for item in values), "phone_prerequisites_model_metadata_invalid")
        capabilities, operations = list(models[0]["capabilities"]), list(models[0]["operations"])
    return {"source": "original_owner_catalog_governance_and_roles_readonly",
            "beichen_core_enabled": core, "nonlocal_allowed": nonlocal_allowed,
            "selected_model_capabilities": capabilities, "selected_model_operations": operations,
            "primary_role_matches_selected": same(roles["primary_chat"]) and roles["primary_chat"].get("enabled") is True,
            "vision_role_empty": roles["vision"] is None, "enabled_role_count": len(enabled),
            "all_enabled_roles_same_selected_route": selected is not None and all(same(binding) for binding in enabled),
            "automatic": {"enabled": automatic["enabled"], "revision": automatic["revision"]},
            "credential_values_read": False, "writes_performed": 0, "model_requests_started_by_projection": 0}


def _readonly(bridge, values):
    owner = _scope(bridge)
    check(set(values) == {"beichen", "workbench", "persona", "active", "history", "sequence", "formal", "formal_history", "automatic"},
        "readonly_inputs_invalid")
    from mobile_sequence_guidance import standard_guidance_protocols
    from core.beichen_hub.contracts import sequence_canonical_hash
    expected = {protocol.protocol_id: protocol for protocol in standard_guidance_protocols()}
    check(len(expected) == 5, "current_standard_guides_not_five")
    protocols = values["sequence"]["protocols"]
    current = {item["protocol_id"]: item for item in protocols}
    guides = []
    for identifier, protocol in expected.items():
        actual = current.get(identifier)
        check(actual is not None and actual == protocol.model_dump(mode="json"), "current_standard_guide_changed")
        guides.append({"protocol_id": identifier, "version": protocol.version,
            "definition_sha256": sequence_canonical_hash(actual)})
    custom = [{"protocol_id": item["protocol_id"], "version": item["version"], "definition_sha256": sha(item)}
        for item in protocols if item["protocol_id"] not in expected]
    registry = values["sequence"]["registry"]
    tools = [{"capability_id": item["capability_id"], "definition_hash": item["definition_hash"]}
        for item in registry["tools"]]
    catalogs = {key: catalog_summary(values[key]) for key in ("beichen", "workbench")}
    # Public metadata must be the same actual catalog this original owner uses.
    check(catalogs["beichen"]["catalog_sha256"] == catalog_digest(owner.channel_catalog.snapshot()),
        "native_catalog_owner_mismatch")
    persona = _persona_retention(owner, values["persona"])
    initialized = _initialized_retention(owner)
    pin_retention = _user_pin_retention(owner)
    _state.update(catalogs=catalogs, persona_sha256=persona["permanent_configuration_sha256"],
        user_protocols_sha256=sha(sorted(custom, key=lambda item: item["protocol_id"])),
        registry_sha256=sha(sorted(tools, key=lambda item: item["capability_id"])),
        automatic_enabled=values["automatic"]["enabled"],
        protected_metadata_sha256=_protected_digest(owner.channel_catalog))
    retention = {"persona_permanent_configuration_sha256": persona["permanent_configuration_sha256"],
        "user_protocols_sha256": _state["user_protocols_sha256"], "registry_sha256": _state["registry_sha256"],
        "user_protocol_pins": pin_retention, "initialized_user_stores": initialized,
        "memory_content": _memory_content_retention(owner)}
    return {"phone_live_prerequisites": phone_live_prerequisites(owner, values["beichen"], values["automatic"]),
        "catalogs": catalogs, "persona": {**persona,
        "active_proposal_count": values["active"]["total"], "history_proposal_count": values["history"]["total"]},
        "sequence": {"current_guides": guides, "user_protocol_count": len(custom),
            "user_protocols_sha256": _state["user_protocols_sha256"], "registry_capability_count": len(tools),
            "registry_sha256": _state["registry_sha256"], "node_owner_bindings": values["sequence"]["node_owner_bindings"],
            "framework_retained_version_count": values["sequence"]["framework_assets"]["retained_versions"],
            "framework_retained_rejection_count": len(values["sequence"]["framework_assets"]["rejected"])},
        "formal": {"status": values["formal"]["health"].get("status"),
            "formal_business_status": values["formal"]["health"].get("formal_business_status"),
            "manual_ready": values["formal"]["manual"].get("ready"),
            "coordinator_initialized": values["formal"]["manual"].get("coordinator_initialized"),
            **_formal_history_metadata(values["formal_history"])},
        "automatic": {"enabled": values["automatic"]["enabled"], "revision": values["automatic"]["revision"]},
        "retained_stores": _retained_summary(owner), "retention_baseline": retention,
        "model_requests_started_by_probe": 0,
        "channel_or_core_permissions_changed": False}


def _phone_original_invocation(owner, request, record):
    from core.beichen_hub.contracts.agent import AgentPendingModelInvocation
    from core.llm_core.contracts import Operation
    envelope = request.reply_to.get("beichen_hub") if isinstance(request.reply_to, dict) else None
    check(request.operation == Operation.CHAT and isinstance(envelope, dict)
        and envelope.get("run_id") == request.trace_id, "phone_original_chat_invocation_required")
    session = owner.app.runtime_state.agent_sessions.get(str(request.trace_id))
    pending = None if session is None else session.pending
    check(record.state.status.value == "running" and record.state.phase.value == "calling_model"
        and record.state.current_invocation_id == envelope.get("invocation_id")
        and record.root_event.source.adapter == "native_frontend"
        and record.root_event.actor.kind.value == "user"
        and record.root_event.actor.external_id == _state["identity_binding"][3]
        and record.root_event.source.metadata.get("beichen_trusted_host_scope") ==
            owner.formal_host.governance.trusted_host_scope(record.root_event.session.session_id)
        and session is not None and session.root_event_id == record.root_event.event_id
        and session.last_generation == owner.app.runtime.generation
        and isinstance(pending, AgentPendingModelInvocation)
        and pending.invocation_id == envelope.get("invocation_id")
        and (pending.channel_id, pending.model_id) == (request.route.channel_id, request.route.model_id),
        "phone_non_runner_model_invocation_forbidden")
    gateway = owner.app.llm_gateway
    gateway_generation = gateway.generation
    with gateway._pending_lock:
        original = gateway._pending.get(envelope["invocation_id"])
        check(original is not None and original.request_id == request.request_id
            and str(original.run_id) == str(request.trace_id)
            and original.gateway_generation == envelope.get("gateway_generation") == gateway_generation,
            "phone_original_gateway_pending_required")


def _install_phone_observer(bridge, owner, observer):
    from mobile_channels import QueuedHttpTransport
    check(isinstance(observer.adapter.transport, QueuedHttpTransport)
        and observer.adapter.transport.queue is owner.call_queue, "phone_original_queued_transport_required")
    with bridge._lock, ExitStack() as locks:
        workbench = getattr(bridge, "_workbench_owner", None)
        check(workbench is None or workbench.identity_change_allowed(), "phone_workbench_not_idle")
        queues = {owner.call_queue}
        if workbench is not None:
            queues.add(workbench.queue)
        for queue in sorted(queues, key=id):
            locks.enter_context(queue._condition)
            demand = queue.physical_demand()
            check(demand["physical_call_count"] == demand["waiting_call_count"] == 0
                and demand["admission_closed"] is False, "phone_preexisting_model_calls_not_idle")
        # Holding original queue locks closes the gap between idle proof and installing both admission fences.
        gateway = owner.workbench_gateway
        port = None if gateway is None else gateway.workbench
        check(port is None or callable(getattr(port, "call_beichen", None)), "phone_task_port_unavailable")
        check(gateway is None or callable(getattr(gateway, "_submit_request", None))
            and gateway._store.pending_count() == 0, "phone_preexisting_task_feedback_not_idle")
        observer.install()
        if gateway is not None:
            original_call = port.call_beichen

            def reject_task_request(call_id, arguments):
                # Both registered and legacy Task admissions validate here before creating a durable wait.
                error = ProbeError("phone_independent_model_task_forbidden")
                observer._phone_reject(error)
                raise error

            def call_beichen(run_id, payload):
                if isinstance(payload, dict) and payload.get("operation") == "llm.task.submit":
                    error = ProbeError("phone_independent_model_task_forbidden")
                    observer._phone_reject(error)
                    raise error
                return original_call(run_id, payload)

            observer._replace(gateway, "_submit_request", reject_task_request)
            observer._replace(port, "call_beichen", call_beichen)
        return observer


def _begin_live(bridge, payload, *, allow_unbounded=False, phone_batch_nonce=None):
    owner = _scope(bridge)
    check(_state.get("observer") is None, "live_observer_already_installed")
    expected = _state["catalogs"]["beichen"]
    check(set(payload) == {"channel_id", "model_id", "catalog_sha256", "max_requests"}, "live_inputs_invalid")
    check(type(allow_unbounded) is bool and (payload["max_requests"] is not None or allow_unbounded),
        "explicit_unbounded_reproduction_consent_required")
    check(not _state["automatic_enabled"], "concurrent_automatic_organizing_requires_separate_acceptance")
    check(expected["selected"] is not None and payload["catalog_sha256"] == expected["catalog_sha256"]
        and all(payload[key] == expected["selected"][key] for key in ("channel_id", "model_id")), "expected_source_catalog_changed")
    check(catalog_digest(owner.channel_catalog.snapshot()) == payload["catalog_sha256"], "source_catalog_changed")
    row = next(item for item in owner.channel_catalog.snapshot()["channels"]
        if item["channel"]["channel_id"] == payload["channel_id"])
    check(row["available"] and row["credential"] is not None and row["credential"]["credential_present"]
        and row["credential"]["remembered"] and row["credential"]["storage"] == "android_keystore", "registered_keystore_route_required")
    projection, catalog = owner.channel_projection, owner.channel_catalog
    check(projection.credentials is catalog.credentials and catalog is bridge._channel_catalog
        and projection.beichen_binding == {key: payload[key] for key in ("channel_id", "model_id")},
        "original_runtime_projection_mismatch")
    adapter = owner.app.llm_core_runtime.manager._adapters.get(payload["channel_id"])
    check(adapter is not None and adapter.channel.adapter == row["channel"]["adapter"], "actual_adapter_mismatch")
    model = next(item for item in row["channel"]["models"] if item["model_id"] == payload["model_id"])
    selected = {"channel_id": payload["channel_id"], "model_id": payload["model_id"],
        "provider_model_sha256": sha(model["provider_model"]), "base_url_sha256": text_sha(row["channel"]["base_url"].rstrip("/"))}
    phone_runtime_generation = owner.app.runtime.generation if phone_batch_nonce is not None else None
    phone_roles = sha(owner.app.model_role_settings.get()["roles"]) if phone_batch_nonce is not None else None
    def authorize(request):
        actual = _scope(bridge)
        check(actual is owner and actual.app.llm_core_runtime.manager._adapters.get(payload["channel_id"]) is adapter
            and catalog_digest(catalog.snapshot()) == payload["catalog_sha256"], "original_dispatch_owner_or_catalog_changed")
        record = actual.formal_host.trusted_run(request.trace_id, read_only=True)
        check(record.root_event.session.session_id in _state.get("sessions", set()), "dispatch_not_test_session")
        if phone_batch_nonce is not None:
            with bridge._require_identity().authenticated_operation():
                check(_scope(bridge) is owner and owner.app.runtime.generation == phone_runtime_generation
                    and sha(owner.app.model_role_settings.get()["roles"]) == phone_roles, "phone_runtime_or_model_roles_changed")
                check(record.queue_sequence > _state["queue_before"]
                    and record.root_event.session.session_id == _state.get("phone_active_session"),
                    "phone_dispatch_not_current_case")
                _phone_original_invocation(owner, request, record)
                observer.phone_bind_run(phone_batch_nonce, record.root_event.session.session_id, str(request.trace_id))
    executor = owner.app.capability_executor
    executor_before = executor.health()
    check(type(executor_before.get("abandoned_executions")) is int, "live_executor_baseline_invalid")
    observer = RegisteredObserver(adapter, selected, authorize, max_requests=payload["max_requests"],
        phone_batch_nonce=phone_batch_nonce)
    if phone_batch_nonce is None:
        observer.install()
    else:
        _install_phone_observer(bridge, owner, observer)
    _state.update(observer=observer, live_owner=owner, sessions=set(), runs=set(), cancel_attempted=set(),
        passive_full_source_observation=allow_unbounded,
        live_executor=executor, executor_abandoned_before=executor_before["abandoned_executions"],
        stop_requested=False, stop_confirmed=False,
        queue_before=owner.app.runtime_state._database.read_one("SELECT COALESCE(MAX(queue_sequence),0) AS value FROM runs")["value"])
    return {"channel_id": payload["channel_id"], "model_id": payload["model_id"],
        "credential_generation": row["credential"]["generation"], "credential_storage": "android_keystore",
        "max_requests": payload["max_requests"], "request_rewrite": False}


def _runs(bridge, session):
    owner = _scope(bridge)
    check(session in _state["sessions"], "session_not_test_owned")
    rows = owner.app.runtime_state._database.read_all("SELECT run_id FROM runs WHERE queue_sequence>? ORDER BY queue_sequence LIMIT 33",
        (_state["queue_before"],))
    check(len(rows) <= 32, "new_run_observation_budget_exceeded")
    ids = []
    for row in rows:
        record = owner.formal_host.trusted_run(row["run_id"], read_only=True)
        check(record.root_event.session.session_id in _state["sessions"], "unexpected_non_test_run")
        if record.root_event.session.session_id == session:
            ids.append(row["run_id"])
    return {"run_ids": ids}


def _run(bridge, session, run_id):
    owner = _scope(bridge)
    check(session in _state["sessions"], "session_not_test_owned")
    record = owner.formal_host.trusted_run(run_id, read_only=True)
    check(record.root_event.session.session_id == session and record.queue_sequence > _state["queue_before"], "run_not_test_owned")
    _state["runs"].add(run_id)
    deliveries = owner.app.runtime.inspect_run_responses(run_id)
    finals = [item for item in deliveries if item.response is not None and item.response.kind.value == "final"]
    text_hashes = []
    for item in finals:
        check(item.response.reply_target is not None and item.response.reply_target.address.get("session_id") == session,
            "original_final_target_changed")
        text_hashes.extend(text_sha(part.text) for part in item.response.items
            if getattr(part, "kind", None) == "text" and part.text.strip())
    ui = json.loads(_ui_reader.readMaintenanceUiReceipt(session, canonical([str(item.response_id) for item in finals])))
    requests = [item for item in _state["observer"].snapshot()["records"] if item["run_id"] == run_id]
    outputs = []
    from mobile_deepseek import _read_exact_trace
    for request in requests:
        if request["outcome"] != "response_received":
            continue
        database = owner.app.xingshi_graph.trace_repository._database
        rows = database.read_all("SELECT trace_record_id FROM trace_records WHERE run_id=? AND invocation_id=? AND category='model_output' LIMIT 2",
            (run_id, request["invocation_id"]))
        if not rows:
            continue
        raw, event_id = _read_exact_trace(database, run_id=run_id, invocation_id=request["invocation_id"],
            category="model_output", name="model.output.adapted", component="beichen.agent_runner")
        check(event_id == record.root_event.event_id and raw["invocation_id"] == request["invocation_id"], "m01_output_binding_changed")
        response_id = raw.get("provider_metadata", {}).get("provider_response_id")
        response_match = isinstance(response_id, str) and text_sha(response_id) == request.get("provider_response_id_sha256")
        outputs.append({"invocation_id": request["invocation_id"], "output_sha256": sha(raw),
            "actual_provider_response_id_matches": response_match})
    return {"run_id": run_id, "session_id": session, "status": record.state.status.value,
        "final_count": len(finals), "final_acked": bool(finals) and all(item.status.value == "delivered" for item in finals),
        "ui_receipt_count": sum(ui["receipts"].get(str(item.response_id)) == session for item in finals),
        "final_text_sha256": text_hashes, "ui_final_hashes_match": bool(text_hashes) and all(value in ui["hub_text_sha256"] for value in text_hashes),
        "model_output_count": len(outputs), "model_outputs": outputs, "actual_http_request_count": len(requests),
        "actual_provider_correlated": bool(outputs) and all(item["actual_provider_response_id_matches"] for item in outputs)}


def _formal_cleanup(bridge, owner, *, cancel):
    callback = _state.get("formal_cleanup")
    if callback is None:
        return {"quiescent": True, "cleanup_unknown": False, "run_ids": [], "formal_run_ids": []}
    check(callable(callback), "formal_cleanup_binding_invalid")
    result = callback(bridge, cancel)
    check(isinstance(result, dict) and type(result.get("quiescent")) is bool
        and type(result.get("cleanup_unknown")) is bool
        and isinstance(result.get("run_ids"), list) and len(result["run_ids"]) <= 32
        and isinstance(result.get("formal_run_ids"), list) and len(result["formal_run_ids"]) <= 32
        and len(canonical(result).encode("utf-8")) <= 16 * 1024, "formal_cleanup_receipt_invalid")
    for run_id in result["run_ids"]:
        record = owner.app.runtime_state.run_repository.get(run_id)
        check(record is not None and record.queue_sequence > _state["queue_before"]
            and record.root_event.source.adapter == "xingshi_formal", "formal_cleanup_run_not_new_owned")
        formal = record.root_event.source.metadata.get("formal_run_id")
        check(formal in result["formal_run_ids"], "formal_cleanup_run_binding_changed")
        view = owner.formal_host._data_view_for_formal_run(formal)
        coordinator = view.ensure_manual_coordinator(execution=False)
        binding = coordinator.kernel.trusted_execution(run_id, record)
        check(binding["formal_run_id"] == formal, "formal_cleanup_trusted_execution_changed")
    return result


def _owned_cleanup_records(owner):
    rows = owner.app.runtime_state._database.read_all(
        "SELECT run_id FROM runs WHERE queue_sequence>? ORDER BY queue_sequence LIMIT 33", (_state["queue_before"],))
    check(len(rows) <= 32, "shutdown_run_observation_budget_exceeded")
    records = []
    for row in rows:
        record = owner.app.runtime_state.run_repository.get(row["run_id"])
        check(record is not None, "shutdown_run_record_missing")
        if record.root_event.session.session_id not in _state["sessions"]:
            continue
        # The real formal child has its own ticket authority, not Main's map.
        if record.root_event.source.adapter == "xingshi_formal":
            continue
        trusted = owner.formal_host.trusted_run(row["run_id"], read_only=True)
        check(trusted == record and record.queue_sequence > _state["queue_before"], "shutdown_run_binding_changed")
        records.append(record)
    return records


def _shutdown_snapshot(bridge, owner, formal):
    from core.beichen_hub.contracts.run import TERMINAL_STATUSES
    observer = _state["observer"]
    observed = observer.snapshot()
    records = _owned_cleanup_records(owner)
    owned_ids = {str(record.state.run_id) for record in records} | set(formal["run_ids"])
    check(all(row["run_id"] in owned_ids for row in observed["records"]), "shutdown_run_ownership_unknown")
    check(_ui_reader is not None, "shutdown_native_owner_reader_missing")
    native = json.loads(_ui_reader.readMaintenanceShutdownReceipt())
    check(isinstance(native, dict) and type(native.get("idle")) is bool
        and native.get("source") == "original_Main_owner", "shutdown_native_receipt_invalid")
    coordinator = owner.app.runtime._coordinator
    check(coordinator is not None, "shutdown_runtime_coordinator_missing")
    with coordinator._condition:
        active, queued = coordinator.active_count, coordinator.queued_count
    check(owner.app.capability_executor is _state["live_executor"], "shutdown_original_executor_changed")
    execution = owner.app.capability_executor.health()
    counts = {key: execution.get(key) for key in
        ("active_executions", "abandoned_executions", "abandoned_running_executions")}
    check(all(type(value) is int and value >= 0 for value in counts.values()), "shutdown_executor_receipt_invalid")
    baseline = _state["executor_abandoned_before"]
    new_unknown = counts["abandoned_executions"] > baseline
    terminal = all(record.state.status in TERMINAL_STATUSES for record in records)
    independent_models_idle = True
    phone_guard_intact = True
    if observer._phone_nonce is not None:
        workbench = getattr(bridge, "_workbench_owner", None)
        independent_models_idle = workbench is None or workbench.identity_change_allowed()
        gateway = owner.workbench_gateway
        independent_models_idle = independent_models_idle and (gateway is None or gateway._store.pending_count() == 0)
        phone_guard_intact = observed["phone_queue_guard_intact"]
    quiescent = (terminal and formal["quiescent"] and not formal["cleanup_unknown"] and native["idle"]
        and active == queued == observed["in_flight_count"] == observed["active_execution_count"] == 0
        and counts["active_executions"] == counts["abandoned_running_executions"] == 0 and not new_unknown
        and independent_models_idle and phone_guard_intact)
    return {"quiescent": quiescent, "cleanup_unknown": formal["cleanup_unknown"] or new_unknown,
        "observer_guard_retained": True, "new_requests_blocked": observed["new_requests_blocked"],
        "in_flight_count": observed["in_flight_count"], "active_execution_count": observed["active_execution_count"],
        "owned_runs": [{"run_id": str(record.state.run_id), "status": record.state.status.value} for record in records],
        "owned_runs_terminal": terminal, "native_owner_idle": native["idle"],
        "coordinator_active_count": active, "coordinator_queued_count": queued, "capability_executor": counts,
        "preexisting_abandoned_execution_count": baseline, "new_unknown_execution": new_unknown,
        **({"independent_model_owners_idle": independent_models_idle, "phone_guard_intact": phone_guard_intact}
            if observer._phone_nonce is not None else {}),
        "formal_cleanup": formal, "test_records_and_audit_retained": True, "effects_replayed": False}


def _stop_owned(bridge):
    with _cleanup_lock:
        observer = _state.get("observer")
        if observer is None:
            return {"quiescent": True, "cleanup_unknown": False, "observer_guard_retained": False,
                "live_guard_installed": False, "test_records_and_audit_retained": True}
        # Seal before authorization: a locked or changed identity must not open
        # the request budget back up during failed cleanup.
        observer.seal()
        _state["stop_requested"] = True
        with bridge._require_identity().authenticated_operation():
            owner = _scope(bridge)
            check(owner is _state["live_owner"], "shutdown_original_owner_changed")
            formal = _formal_cleanup(bridge, owner, cancel=True)
            from core.beichen_hub.contracts.run import TERMINAL_STATUSES
            for record in _owned_cleanup_records(owner):
                run_id = str(record.state.run_id)
                if record.state.status in TERMINAL_STATUSES or run_id in _state["cancel_attempted"]:
                    continue
                check(run_id in owner.runs, "shutdown_main_run_cancel_authority_missing")
                native = json.loads(_ui_reader.requestMaintenanceOwnedCancel(record.root_event.session.session_id, run_id))
                check(native.get("source") == "original_Main_owner" and type(native.get("requested")) is bool
                    and type(native.get("native_run_matches")) is bool and type(native.get("native_busy")) is bool,
                    "shutdown_native_cancel_receipt_invalid")
                if native["native_run_matches"]:
                    if native["requested"]:
                        _state["cancel_attempted"].add(run_id)
                    continue
                _state["cancel_attempted"].add(run_id)
                # Exact original local-entry cancellation. Never select a Run
                # from native activeRunId or enumerate the owner's other Runs.
                reply = json.loads(bridge.cancel(run_id))
                check(reply.get("ok") is True, "shutdown_original_cancel_unconfirmed")
            result = _shutdown_snapshot(bridge, owner, formal)
            _state["stop_confirmed"] = result["quiescent"]
            return result


def _close(bridge):
    with _cleanup_lock:
        observer = _state.get("observer")
        if observer is None:
            return {"observer_restored": True, "observer_guard_retained": False,
                "test_conversations_and_audit_retained": True}
        observer.seal()
        check(_state.get("stop_requested") and _state.get("stop_confirmed"), "observer_shutdown_not_confirmed")
        with bridge._require_identity().authenticated_operation():
            owner = _scope(bridge)
            check(owner is _state["live_owner"], "shutdown_original_owner_changed")
            formal = _formal_cleanup(bridge, owner, cancel=False)
            result = _shutdown_snapshot(bridge, owner, formal)
            check(result["quiescent"], "observer_shutdown_not_quiescent")
            observer.close()
            _state["observer"] = None
            return {**result, "observer_restored": True, "observer_guard_retained": False,
                "test_conversations_and_audit_retained": True}


def _observe_quiescence(bridge):
    """A passive proof; never seal, cancel, renew or close an active owner."""
    owner = _scope(bridge)
    observer = _state.get("observer")
    if observer is None:
        check(_ui_reader is not None, "shutdown_native_owner_reader_missing")
        native = json.loads(_ui_reader.readMaintenanceShutdownReceipt())
        check(native.get("source") == "original_Main_owner" and type(native.get("idle")) is bool,
            "shutdown_native_receipt_invalid")
        return {"quiescent": native["idle"], "cleanup_unknown": False, "read_only_quiescence_proven": native["idle"],
            "observer_guard_retained": False, "stop_or_cancel_performed": False}
    check(_state.get("passive_full_source_observation") is True and owner is _state["live_owner"],
        "passive_full_source_observation_required")
    formal = _formal_cleanup(bridge, owner, cancel=False)
    result = _shutdown_snapshot(bridge, owner, formal)
    return {**result, "read_only_quiescence_proven": result["quiescent"], "stop_or_cancel_performed": False,
        "test_guard_failure": observer.snapshot().get("test_guard_failure")}


def _close_observed_quiescent(bridge):
    with _cleanup_lock:
        result = _observe_quiescence(bridge)
        check(result["quiescent"] and not result["cleanup_unknown"], "passive_original_work_not_quiescent")
        observer = _state.get("observer")
        if observer is not None:
            observer.close(passive=True)
            _state["observer"] = None
        return {**result, "observer_restored": True, "observer_guard_retained": False,
            "stop_or_cancel_performed": False, "test_records_and_audit_retained": True}


def _dispatch(bridge, operation, payload):
    if operation == "readonly":
        return _readonly(bridge, payload)
    if operation == "close":
        check(not payload, "close_inputs_invalid")
        return _close(bridge)
    if operation == "stop_owned":
        check(not payload, "stop_inputs_invalid")
        return _stop_owned(bridge)
    if operation == "observe_quiescence":
        check(not payload, "passive_observation_inputs_invalid")
        return _observe_quiescence(bridge)
    if operation == "close_observed_quiescent":
        check(not payload, "passive_close_inputs_invalid")
        return _close_observed_quiescent(bridge)
    owner = _scope(bridge)
    if operation == "begin_live":
        return _begin_live(bridge, payload)
    if operation == "register_session":
        check(set(payload) == {"session_id"} and _ui_reader is not None, "session_inputs_invalid")
        session = payload["session_id"]
        ui = json.loads(_ui_reader.readMaintenanceUiReceipt(session, "[]"))
        check(ui["session_id"] == session and not ui["hidden"] and ui["message_count"] == 0, "new_session_not_empty")
        _state["sessions"].add(session)
        return {"session_id": session}
    if operation == "runs":
        return _runs(bridge, payload["session_id"])
    if operation == "run":
        return _run(bridge, payload["session_id"], payload["run_id"])
    if operation == "finish":
        check(catalog_digest(owner.channel_catalog.snapshot()) == _state["catalogs"]["beichen"]["catalog_sha256"], "channel_configuration_not_preserved")
        check(_protected_digest(owner.channel_catalog) == _state["protected_metadata_sha256"], "credential_reference_not_preserved")
        persona = _persona_retention(owner)
        check(persona["permanent_configuration_sha256"] == _state["persona_sha256"], "persona_permanent_configuration_not_preserved")
        observer = _state.get("observer")
        return {"channels_preserved": True, "credential_generations_and_vault_references_unchanged": True,
            "persona_permanent_configuration_preserved": True,
            "credential_values_read_or_replaced": False,
            "observations": observer.snapshot() if observer is not None else {"request_count": 0}}
    raise ProbeError("operation_unavailable")


def probe_json(operation, raw="{}"):
    try:
        check(isinstance(raw, str) and len(raw.encode("utf-8")) <= MAX_VIEW_BYTES, "diagnostic_input_budget_exceeded")
        payload = json.loads(raw)
        check(isinstance(payload, dict), "diagnostic_inputs_invalid")
        import android_bridge as bridge
        if operation in {"close", "stop_owned"}:
            value = _dispatch(bridge, operation, payload)
        else:
            with bridge._require_identity().authenticated_operation():
                value = _dispatch(bridge, operation, payload)
        return canonical({"ok": True, **value})
    except Exception as error:
        code = getattr(error, "code", None)
        if not isinstance(code, str) or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code) is None:
            code = "registered.maintenance.original_operation_failed"
        result = {"ok": False, "error_code": code, "error_type": type(error).__name__}
        if operation in {"close", "stop_owned"}:
            observer = _state.get("observer")
            result.update(quiescent=False, cleanup_unknown=True, observer_guard_retained=observer is not None)
            if observer is not None:
                observed = observer.snapshot()
                result.update({key: observed[key] for key in
                    ("in_flight_count", "active_execution_count", "new_requests_blocked", "guard_installed")})
        return canonical(result)
