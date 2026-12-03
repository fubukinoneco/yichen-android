"""Test APK only: two new native chats on the explicitly approved original route."""
from contextvars import ContextVar
import hashlib
import json
import re
import sys
import threading
import time


PERMIT = "022-original-context-to-approved-volcengine"
MAX_REQUESTS = 6
CHANNEL = "android-149a40b4-4cf4-4ace-b9bc-42106edaf1a0"
MODEL = "ark-code-latest"
BASE = "https://ark.cn-beijing.volces.com/api/coding/v3"
# Non-secret pins projected from test-channels/volcengine/channel.json.
ARCHIVE_SHA = "e9cf03bfd5a7fefa10946c87e73033c587e100d1108c8d937c4e5586c5b4d808"
DEFINITION_SHA = "77c445ab4821098938cc2b5804f015e871904d8cf3f756a2d06a116e4b8eebf6"
LOCATOR_SHA = "103c695b16e75d9a5eae6b88190a1805e314522cda09e9a20d04ca5273919828"
IDENTITY_SHA = "f03bacceef9df31975ad80588f397ff8e3e6d8a4555e3d24d359b9198378b63d"
STABLE_IDENTITY = ("formal_person_id", "workspace_database_key", "native_principal_id",
    "device_id", "identity_directory")
CASES = ("short", "long")
ANSWERS = {"short": ("TOTAL=16",), "long": ("EARLY=EMBER-41", "MIDDLE=COBALT-27", "LATE=JADE-63")}
_lock = threading.RLock()
_base = None
_wire = ContextVar("verification_022_live_wire", default=None)
_global_hooks = []
_physical = []
_cases = []
_rejections = {}
_first_rejection = None
_sealed = False
_owner = _observer = None
_auth = _generation = _active = None
_tickets = {}


class Hold(RuntimeError):
    def __init__(self, code, *, rejected=False):
        self.code = "verification_022." + code
        self.rejected = rejected
        super().__init__(self.code)


def need(condition, code):
    if not condition:
        raise Hold(code)


def reject(code):
    global _sealed, _first_rejection
    with _lock:
        _rejections[code] = _rejections.get(code, 0) + 1
        if _first_rejection is None:
            case = _active
            _first_rejection = {"code": code, "case": None if case is None else case["name"],
                "arm_elapsed_ms": None if case is None else elapsed(case)}
        _sealed = True
    raise Hold(code, rejected=True) from None


def reject_from(error, fallback):
    if isinstance(error, Hold):
        if error.rejected:
            raise error
        reject(error.code.removeprefix("verification_022."))
    reject(fallback)


def intact():
    return len(_global_hooks) == 4 and all(getattr(cls, name, None) is installed
        for cls, name, installed in _global_hooks)


def queue_check(queue, channel_id):
    observer = _observer
    if (_sealed or not intact() or _active is None or observer is None
            or queue is not observer._transport.queue or channel_id != CHANNEL
            or getattr(observer._local, "binding", None) is None):
        reject("non_case_model_queue_blocked")
    return observer._local.binding


def enter_physical(request):
    permit = _wire.get()
    if permit is None or request.method != "POST" or str(request.url) != BASE + "/chat/completions":
        reject("non_case_http_blocked")
    case, core_request, record = permit
    try:
        need(authorize(core_request) is case, "wire_case_changed")
        need(_base["sha"](json.loads(request.content)) == record["request_sha256"], "wire_request_changed")
    except Exception as error:
        reject_from(error, "wire_authority_unconfirmed")
    with _lock:
        if _sealed or _active is not case:
            reject("physical_case_no_longer_armed")
        if not intact():
            reject("physical_cold_guard_replaced")
        if "physical_index" in record:
            reject("physical_transport_record_reused")
        if len(_physical) >= MAX_REQUESTS:
            reject("physical_budget_exhausted")
        if time.monotonic() >= case["deadline"]:
            reject("physical_case_deadline_expired")
        index = len(_physical) + 1
        _physical.append({"physical_index": index, "case": case["name"],
            "run_id": record["run_id"], "invocation_id": record["invocation_id"],
            "arm_to_http_ms": elapsed(case)})
        record["physical_index"] = index


def install(payload):
    """Cold guard covers original Core and independent owners before Main opens."""
    global CASES, MAX_REQUESTS
    need(payload in ({"permit": PERMIT}, {"permit": PERMIT, "long_only": True}) and not _global_hooks and "android_bridge" not in sys.modules,
        "explicit_permit_and_cold_process_required")
    if payload.get("long_only") is True:
        CASES, MAX_REQUESTS = ("long",), 1
    import httpx
    from channel_call_queue import ChannelCallQueue
    original_enqueue, original_acquire = ChannelCallQueue.enqueue, ChannelCallQueue.acquire
    sync = httpx.Client._send_single_request
    async_send = httpx.AsyncClient._send_single_request
    need(all(fn.__module__ == "channel_call_queue" for fn in (original_enqueue, original_acquire))
        and sync.__module__ == async_send.__module__ == "httpx._client", "original_admission_hooks_missing")

    def enqueue(queue, channel_id, *, deadline=None):
        binding = queue_check(queue, channel_id)
        ticket = original_enqueue(queue, channel_id, deadline=deadline)
        with _lock:
            _tickets[ticket] = (queue, binding, _active)
        return ticket

    def acquire(queue, ticket, *, cancellation_check=None):
        with _lock:
            issued = _tickets.pop(ticket, None)
        try:
            binding = queue_check(queue, ticket.channel_id)
            if issued != (queue, binding, _active):
                reject("unowned_queue_ticket")
        except Exception:
            if issued is not None and issued[0] is queue:
                queue.cancel(ticket)
            raise
        return original_acquire(queue, ticket, cancellation_check=cancellation_check)

    def send(client, request):
        enter_physical(request)
        return sync(client, request)

    async def send_async(client, request):
        enter_physical(request)
        return await async_send(client, request)

    for cls, name, fn in ((ChannelCallQueue, "enqueue", enqueue), (ChannelCallQueue, "acquire", acquire),
            (httpx.Client, "_send_single_request", send), (httpx.AsyncClient, "_send_single_request", send_async)):
        setattr(cls, name, fn)
        _global_hooks.append((cls, name, fn))
    need(intact(), "cold_guard_install_failed")
    return {"cold_guard_installed": True, "hard_physical_budget": MAX_REQUESTS}


def initialize(original):
    global _base
    base = getattr(original, "__globals__", None)
    need(_base is None and isinstance(base, dict) and all(key in base for key in
        ("_scope", "_state", "_run", "_phone_original_invocation", "_ui_reader", "RegisteredObserver")),
        "registered_probe_missing")
    _base = base


def native_scope(bridge):
    identity = bridge._require_identity()
    current = identity.status()
    need(current.get("authenticated") is True and current.get("auth_method") == "password"
        and current.get("backup_confirmation_required") is False
        and _base["sha"]({key: current[key] for key in STABLE_IDENTITY}) == IDENTITY_SHA,
        "original_password_unlocked_identity_required")
    return (current["auth_session_id"], current["generation"])


def route(owner):
    catalog = owner.channel_catalog
    selected = {"channel_id": CHANNEL, "model_id": MODEL}
    snapshot = catalog.snapshot()
    rows = [row for row in snapshot["channels"] if row["channel"]["channel_id"] == CHANNEL]
    need(snapshot["owner"] == "beichen" and snapshot["model_permissions"]["nonlocal_allowed"] is True
        and snapshot["bindings"]["beichen"]["primary_chat"] == selected
        and snapshot["automatic_fallback"] is False and len(rows) == 1, "approved_primary_route_missing")
    row = rows[0]
    definition = dict(row["channel"])
    definition["models"] = [{**model, "operations": sorted(model["operations"]),
        "capabilities": sorted(model["capabilities"])} for model in definition["models"]]
    credential = row.get("credential") or {}
    need(_base["sha"](definition) == DEFINITION_SHA and row["available"] is True
        and credential.get("credential_present") is True and credential.get("remembered") is True
        and credential.get("storage") == "android_keystore" and credential.get("generation") == 1,
        "approved_route_or_keystore_changed")
    with catalog._authorized(), catalog.database.transaction(write=False) as db:
        locator = db.execute("SELECT channel_id,credential_generation,vault_ref "
            "FROM mobile_channel_protected_credentials WHERE channel_id=?", (CHANNEL,)).fetchone()
    need(locator is not None and _base["sha"](dict(locator)) == LOCATOR_SHA, "approved_keystore_locator_changed")
    projection = owner.channel_projection
    need(projection.beichen_binding == selected and projection.credentials is catalog.credentials,
        "original_runtime_projection_missing")


def begin(bridge):
    global _owner, _observer, _generation
    from core.llm_core.remote_call.http_transport import HttpTransport
    from mobile_channels import QueuedHttpTransport
    from mobile_formal_diagnostics import install_xingshi_tool_diagnostics
    need(not _sealed and intact() and _owner is None, "cold_guard_unavailable")
    need(native_scope(bridge) == _auth, "original_password_session_changed")
    owner = _base["_scope"](bridge)
    need(owner.channel_catalog is bridge._channel_catalog and not owner.local_only, "original_execution_owner_missing")
    route(owner)
    workbench = bridge._workbench_owner
    gateway = owner.workbench_gateway
    automatic = owner.formal_automatic
    need(owner._automatic_activity_count() == 0 and not owner._automatic_maintenance_pending()
        and (automatic is None or automatic.settings()["enabled"] is False)
        and (workbench is None or workbench.identity_change_allowed())
        and (gateway is None or gateway._store.pending_count() == 0), "unrelated_original_work_not_quiet")
    adapter = owner.app.llm_core_runtime.manager._adapters.get(CHANNEL)
    transport = getattr(adapter, "transport", None)
    need(adapter is not None and adapter.channel.adapter == adapter.provider_id == "volcengine"
        and isinstance(transport, QueuedHttpTransport) and transport.queue is owner.call_queue
        and transport.channel_id == CHANNEL and isinstance(transport.transport, HttpTransport)
        and transport.transport.base_url == BASE and transport.credential_check is not None,
        "approved_original_adapter_unavailable")
    demand = owner.call_queue.physical_demand()
    need(demand["physical_call_count"] == demand["waiting_call_count"] == 0
        and demand["admission_closed"] is False, "original_provider_not_idle")

    class Observer(_base["RegisteredObserver"]):
        def _replace(self, owner_, name, value):
            if owner_ is self._http and name == "request_json":
                original = value

                def value(*args, **kwargs):
                    token = _wire.set(None)
                    try:
                        return original(*args, **kwargs)
                    finally:
                        _wire.reset(token)
            return super()._replace(owner_, name, value)

        def _begin_admitted(self, args, kwargs):
            try:
                request = self._local.request
                case = authorize(request)
                body = kwargs["json_body"]
                need(body.get("stream") is False and not body.get("web_search_options")
                    and all(isinstance(tool, dict) and tool.get("type") == "function"
                        for tool in body.get("tools", ()))
                    and all(item.get("role") != "tool" and not item.get("tool_calls")
                        and isinstance(item.get("content"), str) for item in body["messages"])
                    and any(item.get("role") == "user" and case["prompt"] in item["content"]
                        for item in body["messages"]), "unexpected_wire_payload_shape")
                record = super()._begin_admitted(args, kwargs)
                _wire.set((case, request, record))
                return record
            except Exception as error:
                reject_from(error, "original_transport_admission_unconfirmed")

        def _result(self, record, value):
            super()._result(record, value)
            record["arm_to_provider_body_ms"] = elapsed(_active)
            if isinstance(value, dict):
                for choice in value.get("choices") or ():
                    if (choice.get("finish_reason") in {"tool_calls", "function_call"} or any(
                            isinstance(part, dict) and (part.get("tool_calls") or part.get("function_call"))
                            for part in (choice.get("message"), choice.get("delta")))):
                        reject("provider_tool_intent_blocked_before_runner")

    executor = owner.app.capability_executor
    runner = owner.app.agent_runner
    # The first real runner entry installs these same diagnostics around _run_handler.
    # Initialize them before owning the outer, unconditional test effect fence.
    need(runner._capability_executor is executor and install_xingshi_tool_diagnostics(runner) is True
        and getattr(runner, "_mobile_xingshi_tool_diagnostics_installed", False) is True
        and getattr(executor, "_mobile_xingshi_tool_diagnostics_installed", False) is True,
        "original_tool_diagnostics_install_unconfirmed")
    _owner, _generation = owner, owner.app.runtime.generation
    selected = {"channel_id": CHANNEL, "model_id": MODEL, "provider_model_sha256": _base["sha"](MODEL),
        "base_url_sha256": _base["text_sha"](BASE)}
    _observer = Observer(adapter, selected, authorize, max_requests=MAX_REQUESTS)
    state = _base["_state"]
    state.update(observer=_observer, live_owner=owner, sessions=set(), runs=set(), cancel_attempted=set(),
        live_executor=executor, executor_abandoned_before=executor.health()["abandoned_executions"],
        queue_before=owner.app.runtime_state._database.read_one(
            "SELECT COALESCE(MAX(queue_sequence),0) AS value FROM runs")["value"],
        stop_requested=False, stop_confirmed=False)
    # Reuse exact native cancel/quiescence without scanning unrelated new runs.
    _base["_owned_cleanup_records"] = lambda current: [record for case in _cases
        if (record := find_run(current, case)) is not None]
    _observer.install()

    def blocked_tool(*_args, **_kwargs):
        reject("tool_handler_blocked_before_effect")

    _observer._replace(executor, "_run_handler", blocked_tool)
    need(not _sealed and observer_intact(), "observer_install_not_confirmed")
    return {"approved_route_verified": True, "channel_archive_sha256": ARCHIVE_SHA,
        "channel_id": CHANNEL, "model_id": MODEL, "keystore_credential_generation": 1,
        "original_context_permitted": True, "request_rewrite": False, "hard_physical_budget": MAX_REQUESTS}


def observer_intact():
    return observer_issue() is None


def observer_issue():
    if _observer is None or len(_observer._originals) != 4:
        return "original_instance_guards_missing"
    for obj, name, _, _, installed in _observer._originals:
        if obj.__dict__.get(name) is not installed:
            return {"execute": "original_adapter_execute_guard_replaced",
                "request_json": "original_http_json_guard_replaced",
                "stream_sse": "original_http_sse_guard_replaced",
                "_run_handler": "original_tool_effect_guard_replaced"}.get(name, "original_unknown_guard_replaced")
    return None


def prompt(name):
    intro = "Synthetic arithmetic/reading check only. Use only the facts below. Do not call tools, search, access files, delegate, or start background work.\n"
    if name == "short":
        return intro + "There are 9 red and 7 blue counters. Reply in one line, TOTAL=<number of counters>."
    records = [f"{index:03d} | SAMPLE-{index:03d} | rev 1 | TAG-{(index * 37) % 997:03d} | synthetic stock ledger"
        for index in range(180)]
    for index, name, revision, tag in ((8, "EARLY", 4, "EMBER-41"), (87, "MIDDLE", 7, "COBALT-27"),
            (168, "LATE", 2, "JADE-63"), (173, "EARLY", 3, "RED-00"), (176, "MIDDLE", 6, "GRAY-00"),
            (179, "LATE", 1, "GREEN-00")):
        records[index] = f"{index:03d} | {name} | rev {revision} | {tag} | synthetic stock ledger"
    return (intro + "For EARLY, MIDDLE, and LATE find the tag at the highest numeric revision, not the last row. "
        "Reply in that order, one label=tag per paragraph. Do not add unrelated information.\n\n" +
        "\n".join(records))


def arm(owner, payload):
    global _active
    from core.beichen_hub.information_control.contracts import ChannelPath, IngressDomain
    name, session, token, seconds = (payload[key] for key in ("case", "session", "token", "seconds"))
    need(set(payload) == {"case", "session", "token", "seconds"} and len(_cases) < len(CASES)
        and name == CASES[len(_cases)] and isinstance(session, str) and 1 <= len(session) <= 128
        and type(seconds) is int and 60 <= seconds <= 300 and session not in _base["_state"]["sessions"],
        "fixed_case_binding_invalid")
    need(owner is _owner and _active is None and not _sealed and intact() and observer_intact(),
        "case_guard_unavailable")
    receipt = json.loads(_base["_ui_reader"].readMaintenanceOwnedSessionReceipt(session, token))
    need(receipt["session_id"] == session and receipt["test_label_matches"] is True
        and receipt["hidden"] is False and receipt["message_count"] == 0, "fresh_owned_chat_required")
    path = ChannelPath(ingress_domain=IngressDomain.YICHEN_NATIVE, stable_endpoint="beichen-global",
        activity_scope="conversation:" + session).path_key
    started = time.monotonic()
    case = {"name": name, "session": session, "path": path, "prompt": prompt(name), "started": started,
        "deadline": started + seconds, "phases": []}
    _cases.append(case)
    _base["_state"]["sessions"].add(session)
    _active = case
    return {"prompt": case["prompt"]}


def find_run(owner, case):
    rows = owner.app.runtime_state._database.read_all(
        "SELECT run_id FROM runs WHERE queue_sequence>? AND scheduling_key=? LIMIT 2",
        (_base["_state"]["queue_before"], case["path"]))
    need(len(rows) <= 1, "more_than_one_run_for_case")
    if not rows:
        return None
    record = owner.formal_host.trusted_run(rows[0]["run_id"], read_only=True)
    event = record.root_event
    parts = getattr(event.payload, "content", ())
    need(event.source.adapter == "native_frontend" and event.session.session_id == case["session"]
        and event.actor.kind.value == "user" and event.payload.kind == "message"
        and len(parts) == 1 and parts[0].kind == "text" and parts[0].text == case["prompt"]
        and record.scheduling_key == case["path"], "owned_run_input_not_exact")
    return record


def authorize(request):
    import android_bridge as bridge
    from core.llm_core.contracts import Operation
    case = _active
    if _sealed:
        reject("model_guard_sealed")
    if not intact():
        reject("model_cold_admission_guard_replaced")
    issue = observer_issue()
    if issue is not None:
        reject(issue)
    if case is None:
        reject("model_no_armed_case")
    if time.monotonic() >= case["deadline"]:
        reject("model_armed_case_deadline_expired")
    try:
        with bridge._require_identity().authenticated_operation():
            owner = _base["_scope"](bridge)
            need(owner is _owner and native_scope(bridge) == _auth and owner.app.runtime.generation == _generation
                and owner.app.llm_core_runtime.manager._adapters.get(CHANNEL) is _observer.adapter,
                "original_authenticated_runtime_changed")
            route(owner)
            record = find_run(owner, case)
            need(record is not None and str(record.state.run_id) == request.trace_id
                and request.operation == Operation.CHAT and request.stream is False
                and (request.route.channel_id, request.route.model_id) == (CHANNEL, MODEL),
                "original_case_request_binding_changed")
            try:
                _base["_phone_original_invocation"](owner, request, record)
            except _base["ProbeError"] as error:
                reject({"registered.maintenance.phone_original_chat_invocation_required": "original_chat_envelope_rejected",
                    "registered.maintenance.phone_non_runner_model_invocation_forbidden": "original_run_or_agent_invocation_rejected",
                    "registered.maintenance.phone_original_gateway_pending_required": "original_gateway_pending_invocation_rejected",
                    }.get(error.code, "original_gateway_invocation_unconfirmed"))
    except Exception as error:
        reject_from(error, "original_identity_or_authority_unconfirmed")
    return case


def elapsed(case):
    return round((time.monotonic() - case["started"]) * 1000)


def poll(bridge, owner):
    global _active
    case = _active
    need(case is not None, "no_armed_case")
    need(not _sealed, "guard_blocked_case")
    record = find_run(owner, case)
    if record is None:
        return {"settled": False, "run_admitted": False}
    run = str(record.state.run_id)
    status = record.state.status.value
    phase = record.state.phase.value if record.state.phase is not None else None
    phases = case["phases"]
    if len(phases) < 32 and (not phases or (phases[-1]["status"], phases[-1]["phase"]) != (status, phase)):
        phases.append({"status": status, "phase": phase, "arm_elapsed_ms": elapsed(case)})
    result = {"settled": False, "run_admitted": True, "run_id": run, "status": status, "phases_sampled": phases}
    if status not in {"completed", "completed_noop", "failed", "cancelled", "timed_out", "blocked"}:
        return result
    proof = _base["_run"](bridge, case["session"], run)
    if status == "completed" and not proof["final_acked"]:
        return result
    deliveries = owner.app.runtime.inspect_run_responses(run)
    text = [part.text for item in deliveries if item.response is not None and item.response.kind.value == "final"
        for part in item.response.items if part.kind == "text" and part.text.strip()]
    # Export rubric results and paragraph counts, never free-form owner/answer text.
    answer = "\n".join(text)
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    tool_calls = owner.app.runtime_state.tool_executions._database.read_one(
        "SELECT COUNT(*) AS value FROM tool_executions WHERE run_id=?", (run,))["value"]
    result.update(settled=True, delivery=proof, nonempty_final_parts=len(text),
        final_paragraph_count=len([part for part in re.split(r"\n\s*\n", answer) if part.strip()]),
        required_lines_present={key: key in lines for key in ANSWERS[case["name"]]},
        exact_synthetic_rubric=tuple(lines) == ANSWERS[case["name"]], manual_review="inspect_new_chat_on_clone",
        persisted_tool_count=tool_calls, technical_pass=(status == "completed" and tool_calls == 0
            and proof["final_acked"] and proof["ui_final_hashes_match"] and proof["actual_provider_correlated"]
            and proof["ui_receipt_count"] == proof["final_count"]
            and any(row["run_id"] == run for row in _physical)), arm_to_settlement_ms=elapsed(case))
    _active = None
    return result


def summary():
    observed = _observer.snapshot() if _observer is not None else {"request_count": 0, "records": []}
    with _lock:
        return {"max_physical_requests": MAX_REQUESTS, "physical_request_count": len(_physical),
            "physical_requests": list(_physical), "original_transport_observation": observed,
            "count_basis": "guarded_httpx_single_request_admissions_not_provider_billing",
            "guard_rejections": dict(_rejections), "guard_retained_until_process_exit": bool(_global_hooks),
            "first_guard_rejection": _first_rejection,
            "original_instance_guard_issue": None if _observer is None else observer_issue(),
            "cold_http_guards_intact": intact()}


def probe_json(operation, raw="{}"):
    global _sealed, _auth
    try:
        payload = json.loads(raw)
        if operation == "install":
            result = install(payload)
        elif operation in {"summary", "seal"}:
            need(payload == {}, "unexpected_probe_input")
            with _lock:
                if operation == "seal":
                    _sealed = True
            result = summary()
        else:
            import android_bridge as bridge
            with bridge._require_identity().authenticated_operation():
                if operation == "identity" and payload == {}:
                    need(_auth is None, "identity_scope_already_bound")
                    _auth = native_scope(bridge)
                    result = {"password_authenticated": True, "approved_original_identity": True}
                elif operation == "begin" and payload == {}:
                    result = begin(bridge)
                else:
                    owner = _base["_scope"](bridge)
                    need(owner is _owner and native_scope(bridge) == _auth, "original_owner_changed")
                    if operation == "arm":
                        result = arm(owner, payload)
                    elif operation == "poll" and payload == {}:
                        result = poll(bridge, owner)
                    else:
                        raise Hold("unknown_probe_operation")
        return json.dumps({"ok": True, **result}, ensure_ascii=False, allow_nan=False)
    except Exception as error:
        return json.dumps({"ok": False, "error_code": error.code if isinstance(error, Hold)
            else "verification_022.original_observation_unconfirmed"})
