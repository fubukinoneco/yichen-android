"""TEST ONLY W01: one parent proposal and readonly typed feedback, original owners/decoders.

Install before launching MainActivity. No restore API exists: process termination
is the only way back to ordinary networking. No identity, trigger or receipt is replaced.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import threading


from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import urlsplit
CLIENT_VERSION = "yichen.pdi.client.v3"
ROUTE_VERSION = "pdi.desktop.v2"
EVIDENCE = "SIMULATED_MODEL_REAL_AUTHENTICATED_TRANSPORT"
ROUND = re.compile(r"r16-android-w01-[a-z0-9][a-z0-9-]{0,80}")
BOUNDARIES = {"not_real_model_quality_or_supplier_acceptance", "no_authentication_permission_or_receipt_bypass",
    "no_direct_sql_message_insertion", "old_failed_inputs_outputs_and_claims_preserved",
    "test_instrumentation_not_in_formal_release", "no_sending_before_both_endpoint_readiness"}
RUN_COUNTS = ("queued", "running", "waiting_for_input", "waiting_for_confirmation", "completed", "failed", "cancelled", "timed_out")
OUTBOX_COUNTS = ("pending", "leased", "delivered", "dead_letter", "publication_uncertain")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,256}")
HEX = re.compile(r"[0-9a-f]{64}")
MAX_BODY = 2 * 1024 * 1024
PREFLIGHT_STAGES = frozenset(("ready_reader", "ready_contract", "reader_unavailable", "reader_not_quiet",
    "owner_existing", "local_identity", "workspace_health", "workspace_counts", "workspace_quiet",
    "wb_existing_runtime", "wb_parent_tuple", "wb_kernel_active", "wb_provider_tuple", "wb_demand",
    "wb_demand_quiet", "wb_gateway_existing", "wb_gateway_quiet"))
_guard = None


def _require(value):
    if not value:
        raise ValueError("pdi.w01.contract_rejected")


def _json(text, maximum):
    _require(isinstance(text, str) and len(text.encode("utf-8")) <= maximum)
    def unique(items):
        result = {}
        for key, value in items:
            _require(key not in result)
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=unique, parse_constant=lambda _: _require(False))


def _principal(person, device):
    from mobile_workspace.identity_port import _principal as original
    return original(person, device)


def _native_tuple(value):
    _require(type(value) is dict and set(value) == {"person_id", "device_id", "workspace_id"})
    _require(isinstance(value["person_id"], str) and HEX.fullmatch(value["person_id"]))
    _require(isinstance(value["device_id"], str) and re.fullmatch(r"[0-9a-f]{32}", value["device_id"]))
    workspace = value["workspace_id"]
    _require(isinstance(workspace, str) and 0 < len(workspace.encode("utf-8")) <= 512
        and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in workspace))


def _owner():
    import android_bridge
    owner = android_bridge._owner
    _require(owner is not None and owner.workspace_runtime.owner is owner and owner.workspace_runtime.host is owner.formal_host)
    owner.workspace_runtime._require_owner()
    return owner


def _local(guard, owner):
    identity = owner.formal_host.identity
    state = identity.status()
    public = identity.workspace_public_credential()
    expected = guard.routes["local"]
    _require(state.get("authenticated") is True and public.get("native_generation") == state.get("generation"))
    _require((public.get("person_id"), public.get("device_id"), public.get("source_workspace_id")) ==
        (expected["person_id"], expected["device_id"], expected["workspace_id"]))
    _require(state.get("formal_person_id") == expected["person_id"] and state.get("device_id") == expected["device_id"])
    _require(state.get("native_principal_id") == _principal(expected["person_id"], expected["device_id"]))
    return state


def _bound_workbench_owner(owner):
    import android_bridge
    from mobile_workbench_owner import MobileWorkbenchOwner
    from workbench_beichen_gateway import WorkbenchBeichenGateway
    current = android_bridge._workbench_owner
    _require(type(current) is MobileWorkbenchOwner and android_bridge._owner is owner)
    gateway = owner.workbench_gateway
    _require(type(gateway) is WorkbenchBeichenGateway and gateway is owner.formal_host.workbench_gateway
        and gateway.formal_host is owner.formal_host and gateway.application is owner.app
        and gateway._same_readonly_workspace_host(current.formal_host) and current.scope == owner.formal_host.scope
        and gateway._readonly_workbench_owner is not None and gateway._readonly_workbench_owner() is current
        and gateway._readonly_owner_binding is not None and gateway in current._gateways)
    return current, gateway


def _workbench_runtime(owner):
    import android_bridge
    current, _ = _bound_workbench_owner(owner)
    runtime = current.require_runtime()
    _require(runtime.formal_host is current.formal_host and android_bridge._owner is owner
        and android_bridge._workbench_owner is current)
    return current, runtime


def _read_ready(guard):
    guard._preflight_stage("owner_existing")
    owner = _owner()
    guard._preflight_stage("local_identity")
    with owner.formal_host.identity.authenticated_operation():
        _local(guard, owner)
        guard._preflight_stage("workspace_health")
        health = owner.workspace_runtime._owner_diagnostics()
        _require(health.get("available") is True and health.get("owner_state") == "running")
        _require(health.get("execution_activity_available") is True)
        guard._preflight_stage("workspace_counts")
        counts = [health["execution_activity_count"], *(health["run_counts"][key] for key in RUN_COUNTS),
            *(health["outbox_counts"][key] for key in OUTBOX_COUNTS)]
        _require(all(type(value) is int and 0 <= value <= 1_000_000_000 for value in counts))
        guard._preflight_stage("workspace_quiet")
        quiet = health["execution_activity_count"] == 0 and all(health["run_counts"][key] == 0 for key in RUN_COUNTS[:4]) \
            and all(health["outbox_counts"][key] == 0 for key in ("pending", "leased", "publication_uncertain"))
        guard._preflight_stage("workspace_quiet", quiet=quiet)
    # Original WB demand may take kernel locks which reauthorize credentials.
    # Do not hold the native identity lock while reading those owners.
    guard._preflight_stage("wb_existing_runtime")
    workbench, runtime = _workbench_runtime(owner)
    guard._preflight_stage("wb_parent_tuple")
    expected = guard.intent["parent_model"]
    _require(runtime.formal_host is workbench.formal_host
        and (runtime.channel_id, runtime.catalog_model_id, runtime.model_id) ==
            (expected["channel_id"], expected["model_id"], expected["provider_model"]))
    guard._preflight_stage("wb_kernel_active")
    kernel = runtime.host._kernel
    _require(kernel is not None and kernel._phase == "active")
    guard._preflight_stage("wb_provider_tuple")
    with kernel._provider_config_lock:
        channels = kernel._provider_runtime_host._channels_config.channels
        selected = [(channel, model) for channel in channels for model in channel.models
            if channel.channel_id == expected["channel_id"] and model.model_id == expected["model_id"]]
        _require(len(selected) == 1 and selected[0][0].enabled is True
            and selected[0][0].base_url == expected["base_url"]
            and selected[0][1].provider_model == expected["provider_model"])
    guard._preflight_stage("wb_demand")
    demand = workbench.execution_status()
    _require(demand.get("phase") == "running" and demand.get("demand_unknown") is not True)
    guard._preflight_stage("wb_demand_quiet")
    quiet = quiet and demand.get("pending") is False and all(demand.get(key) == 0 for key in (
        "active_task_count", "execution_active_count", "open_attempt_count", "unknown_attempt_count",
        "pending_child_count", "physical_call_count", "waiting_call_count"))
    guard._preflight_stage("wb_demand_quiet", quiet=quiet)
    guard._preflight_stage("wb_gateway_existing")
    _require(owner.workbench_gateway is not None)
    guard._preflight_stage("wb_gateway_quiet")
    quiet = quiet and owner.workbench_gateway._store.pending_count() == 0
    guard._preflight_stage("wb_gateway_quiet", quiet=quiet)
    return {"available": True, "quiet": quiet}


def _safe_health(value):
    _require(isinstance(value, dict))
    if value.get("available") is not True:
        return {"available": False, "error_code": "workspace.owner_diagnostics_unavailable"}
    _require(value.get("owner_state") in {"running", "closed"} and type(value.get("observed_at_unix_ms")) is int
        and 0 < value["observed_at_unix_ms"] <= 253_402_300_799_999 and type(value.get("execution_activity_available")) is bool)
    safe = {"available": True, "owner_state": value["owner_state"], "observed_at_unix_ms": value["observed_at_unix_ms"],
        "execution_activity_available": value["execution_activity_available"]}
    for key, names in (("run_counts", RUN_COUNTS), ("outbox_counts", OUTBOX_COUNTS)):
        counts = {name: value[key][name] for name in names}
        _require(all(type(count) is int and 0 <= count <= 1_000_000_000 for count in counts.values()))
        safe[key] = counts
    if safe["execution_activity_available"]:
        count = value.get("execution_activity_count")
        _require(type(count) is int and 0 <= count <= 1_000_000_000)
        safe["execution_activity_count"] = count
    return safe


def _empty_observations():
    return {"source_connected": False, "source_observation_available": False, "source_sessions_present": False,
        "receiving_enabled": False, "receive_observation_available": False,
        "owner_health": {"available": False, "error_code": "workspace.owner_diagnostics_unavailable"}}


def _read_observations(guard):
    import android_bridge
    from mobile_workspace import identity_port, framework_settings
    result = _empty_observations()
    owner = android_bridge._owner
    if owner is None:
        return result
    host, identity = owner.formal_host, owner.formal_host.identity
    with identity_port._LOCK:
        handles = tuple(identity_port._SESSIONS.get(identity, {}))
    result["source_sessions_present"] = bool(handles)
    try:
        with identity.authenticated_operation():
            _local(guard, owner)
            owner.workspace_runtime._require_owner()
            result["owner_health"] = _safe_health(owner.workspace_runtime._owner_diagnostics())
    except Exception:
        pass
    try:
        _require(len(handles) <= 16)
        for handle in handles:
            context = identity_port.authorize_session(identity, handle)
            source, local = guard.routes["source"], guard.routes["local"]
            if ((context.source_person_id, context.source_device_id, context.source_workspace_id, context.peer_id) ==
                    (source["person_id"], source["device_id"], source["workspace_id"], source["device_id"])
                    and (context.local_person_id, context.local_device_id, context.local_workspace_id) ==
                    (local["person_id"], local["device_id"], local["workspace_id"])
                    and context.source_account_id == _principal(source["person_id"], source["device_id"])
                    and context.local_account_id == _principal(local["person_id"], local["device_id"])
                    and context.transport == "personal" and context.same_owner is True
                    and context.client_version == guard.routes["client_version"]):
                result["source_connected"] = True
        result["source_observation_available"] = True
    except Exception:
        result["source_connected"] = False
    try:
        permission = framework_settings.receive_settings(host, {})
        _require(type(permission.get("join_connected_servers")) is bool)
        result["receiving_enabled"] = permission["join_connected_servers"]
        result["receive_observation_available"] = True
    except Exception:
        pass
    return result


def _read_admission(guard, request):
    owner = _owner()
    host, port = owner.formal_host, owner.workspace_runtime
    with host.identity.authenticated_operation():
        state = _local(guard, owner)
        record = owner.app.runtime_state.run_repository.get(request.trace_id)
        root = record.root_event
        source = port.store.source_for_event(root, inspect_only=True)
        _require(source is not None)
        source.require_current(state)
        _require(source.run_id == request.trace_id == str(record.state.run_id) and record.state.status.value in {"running", "completed"})
        authority = source.authority
        _require(authority["local_person_id"] == state["formal_person_id"] and authority["local_device_id"] == state["device_id"]
            and authority["local_account_id"] == state["native_principal_id"] and authority["local_workspace_key"] == state["workspace_database_key"])
        _require(authority["transport"] == "personal" and authority["same_owner"] is True)
        _require(authority.get("client_version") == CLIENT_VERSION and source.origin_route_version == ROUTE_VERSION
            and source.issued is not None)
        source.require_native_person(host.identity)
        target = root.reply_target
        incoming = source.incoming
        _require(root.source.adapter == "yichen_framework" and root.source.module_id == "yichen.framework.main"
            and target is not None and target.adapter == "yichen_framework" and target.instance_id == authority["source_workspace_id"])
        address = target.address
        _require(address.get("workspace_id") == authority["source_workspace_id"] and address.get("transport") == "personal"
            and address.get("conversation_id") == incoming["conversation"]["id"] and address.get("account_id") == incoming["actor"]["account_id"]
            and address.get("scope") == incoming["conversation"]["kind"])
        _require(root.actor.external_id == incoming["actor"]["account_id"] and incoming["actor"]["kind"] == "user")
        _require(root.payload.kind == "message" and all(part.kind == "text" for part in root.payload.content))
        return {"current": True, "root_status": record.state.status.value, "run_id": request.trace_id, "event_id": incoming["event_id"],
            "local": dict(guard.routes["local"]), "source": {"person_id": authority["source_person_id"],
                "device_id": authority["source_device_id"], "workspace_id": authority["source_workspace_id"]},
            "peer_id": authority["peer_id"], "actor_id": incoming["actor"]["account_id"], "actor_kind": incoming["actor"]["kind"],
            "client_version": authority["client_version"], "origin_route_version": source.origin_route_version,
            "recipient_actor_ref": source.issued.delivery.recipient_actor_ref,
            "target_source_ref": source.issued.delivery.target_source_ref.model_dump(mode="json"),
            "conversation": dict(incoming["conversation"]), "text": "\n".join(part.text for part in root.payload.content)}


def _text(value, maximum=4096):
    _require(isinstance(value, str) and 0 < len(value.encode("utf-8")) <= maximum and "\x00" not in value)


def _deadline(value):
    _require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value))
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def validate_documents(intent, routes, binding):
    """Pure validation shared only with this fixture's offline packager."""
    _require(type(binding) is dict and set(binding) == {"round_id", "intent_sha256", "routes_sha256",
        "model_guard_sha256", "release_apk_sha256", "windows_build_id"})
    _require(isinstance(binding["round_id"], str) and ROUND.fullmatch(binding["round_id"])
        and all(isinstance(value, str) and HEX.fullmatch(value) for key, value in binding.items() if key != "round_id"))
    _require(type(intent) is dict and set(intent) == {"schema_version", "round_id", "state", "evidence_class",
        "real_model_provider_calls_allowed", "original_harness_budgets_and_trigger_unchanged", "windows_build_id",
        "android_release_apk_sha256", "client_version", "host", "phone", "nonce", "expires_at", "goal",
        "acceptance_contract", "root_reply", "parent_summary", "callback_text", "core_model", "parent_model", "boundaries"})
    _require(type(intent["schema_version"]) is int and intent["schema_version"] == 1
        and intent["state"] == "prepared_not_sent" and intent["evidence_class"] == EVIDENCE
        and intent["real_model_provider_calls_allowed"] is False
        and intent["original_harness_budgets_and_trigger_unchanged"] is True and intent["client_version"] == CLIENT_VERSION
        and intent["round_id"] == binding["round_id"] and intent["windows_build_id"] == binding["windows_build_id"]
        and intent["android_release_apk_sha256"] == binding["release_apk_sha256"])
    _require(type(intent["boundaries"]) is dict and set(intent["boundaries"]) == BOUNDARIES
        and all(value is True for value in intent["boundaries"].values()))
    _require(type(routes) is dict and set(routes) == {"schema_version", "round_id", "client_version", "local",
        "source", "sender_actor", "recipient_actor_ref", "target_source_ref", "conversation"}
        and type(routes["schema_version"]) is int and routes["schema_version"] == 1
        and routes["round_id"] == binding["round_id"] and routes["client_version"] == CLIENT_VERSION)
    _require(type(intent["phone"]) is dict and set(intent["phone"]) == {"device_id", "workspace_id"})
    _native_tuple(intent["host"])
    local = {"person_id": intent["host"]["person_id"], **intent["phone"]}
    _native_tuple(local)
    _require(routes["local"] == local and routes["source"] == intent["host"]
        and local["device_id"] != intent["host"]["device_id"]
        and routes["sender_actor"] == {"kind": "user", "account_id": intent["host"]["person_id"]}
        and isinstance(routes["recipient_actor_ref"], str) and re.fullmatch(r"[0-9a-f]{32}", routes["recipient_actor_ref"])
        and routes["target_source_ref"] == {"person_id": local["person_id"], "device_id": local["device_id"],
            "source_workspace_id": local["workspace_id"], "software_id": "beichen"})
    conversation = routes["conversation"]
    _require(type(conversation) is dict and set(conversation) == {"id", "kind"}
        and isinstance(conversation["id"], str) and re.fullmatch(r"[0-9a-f]{32}", conversation["id"])
        and conversation["kind"] == "direct")
    nonce = intent["nonce"]
    _require(isinstance(nonce, str) and re.fullmatch(r"R16-ANDROID-W01-[0-9A-F]{32}", nonce)
        and intent["root_reply"] == "Accepted " + nonce)
    for name in ("goal", "parent_summary", "callback_text"):
        _text(intent[name])
        _require(nonce in intent[name])
    contract = intent["acceptance_contract"]
    _require(type(contract) is dict and set(contract) == {"summary", "criteria"}
        and type(contract["criteria"]) is list and len(contract["criteria"]) == 1)
    _text(contract["summary"], 8192)
    _text(contract["criteria"][0])
    _deadline(intent["expires_at"])
    for name in ("core_model", "parent_model"):
        model = intent[name]
        _require(type(model) is dict and set(model) == {"channel_id", "model_id", "provider_model", "base_url"})
        for value in model.values():
            _text(value, 2048)
        url = urlsplit(model["base_url"])
        _require(url.scheme == "https" and url.hostname and url.hostname.endswith(".invalid") and not url.username
            and not url.password and not url.query and not url.fragment and model["base_url"] == model["base_url"].rstrip("/"))


def _read_root(guard, request):
    value = _read_admission(guard, request)
    _require(value["current"] is True and value["local"] == guard.routes["local"]
        and value["source"] == guard.routes["source"] and value["peer_id"] == guard.routes["source"]["device_id"]
        and value["actor_kind"] == "user" and value["actor_id"] == guard.routes["sender_actor"]["account_id"]
        and value["client_version"] == CLIENT_VERSION and value["origin_route_version"] == ROUTE_VERSION
        and value["recipient_actor_ref"] == guard.routes["recipient_actor_ref"]
        and value["target_source_ref"] == guard.routes["target_source_ref"]
        and value["conversation"] == guard.routes["conversation"] and value["text"] == guard.intent["goal"])
    return value


def _binding(guard, local_task_id):
    from core.beichen_hub.contracts import canonical_json_hash
    owner = _owner()
    _, gateway = _bound_workbench_owner(owner)
    row = gateway._store.get(local_task_id)
    _require(row is not None and gateway._store.abandonment(local_task_id) is None)
    binding = _json(row["binding_json"], MAX_BODY)
    request = _json(row["request_json"], MAX_BODY)
    call_id = binding["request"]["call_id"]
    _require(re.fullmatch(r"call_[0-9a-f]{32}", call_id) and local_task_id == "batk_" + call_id[5:])
    arguments = {"goal": guard.intent["goal"], "acceptance_contract": guard.intent["acceptance_contract"]}
    _require(request == gateway._submit_request(call_id, arguments)
        and binding["direct_arguments_hash"] == canonical_json_hash(arguments)
        and binding["local_task_id"] == local_task_id and binding["request"]["owner_run_id"] == guard.root_id)
    record = owner.app.runtime_state.run_repository.get(guard.root_id)
    task = gateway.agent_tasks.get_task(local_task_id)
    _require(task is not None and str(task.owner_run_id) == guard.root_id and task.task_kind == "workbench_task"
        and binding["session_id"] == str(record.root_event.session.session_id)
        and binding["owner_event_sha256"] == canonical_json_hash(record.root_event.model_dump(mode="json"))
        and task.logical_work_thread_ref is not None
        and task.logical_work_thread_ref.model_dump(mode="json") == binding["request"]["logical_work_thread_ref"]
        and task.task_summary == guard.intent["goal"][:4096])
    return owner, gateway, row, binding, request, task


def _read_parent(guard, client, request, model):
    import android_bridge
    from core.beichen_hub.agent_tasks.contracts import AgentTaskStatus
    from core.yichen_llm_workbench.contracts import JobRequest
    from core.yichen_llm_workbench.v2.task_runtime_ports import CurrentTaskPortService
    from core.yichen_llm_workbench.v2.task_runtime_state import RuntimeAttemptKind, RuntimeAttemptStatus, RuntimeTaskStatus
    _require(type(request) is JobRequest and request.operation.value == "chat")
    root = _read_root(guard, SimpleNamespace(trace_id=guard.root_id))
    _require(root["run_id"] == guard.root_id)
    owner = _owner()
    workbench, runtime = _workbench_runtime(owner)
    kernel = runtime.host._kernel
    _require(kernel is not None and kernel._phase == "active")
    session = kernel.coordinator.get(request.job_id)
    _require(session is not None and session.spec.execution_id == session.spec.root_execution_id == request.job_id
        and session.spec.parent_execution_id is None and session.current_model_token is not None)
    caller_key = session.spec.request.caller_idempotency_key
    _require(isinstance(caller_key, str) and re.fullmatch(r"beichen-submit-call_[0-9a-f]{32}", caller_key))
    local_id = "batk_" + caller_key.removeprefix("beichen-submit-call_")
    bound_owner, gateway, row, binding, original, task = _binding(guard, local_id)
    _require(bound_owner is owner and android_bridge._owner is owner and android_bridge._workbench_owner is workbench
        and gateway is owner.workbench_gateway
        and gateway._readonly_workbench_owner() is workbench and runtime.formal_host is workbench.formal_host
        and task.status is AgentTaskStatus.WAITING and row["report_json"] is None and row["acknowledged"] == 0
        and session.spec.request.model_dump(mode="json") == original
        and session.spec.caller.origin == runtime._origins[runtime.BEICHEN])
    matching = [item for item in kernel.coordinator.sessions()
        if getattr(item.spec.request, "caller_idempotency_key", None) == caller_key]
    _require(len(matching) == 1 and matching[0] is session and not session.children)
    execution_ref = CurrentTaskPortService.execution_ref(session)
    # Before submit returns, the durable original request and unique live owner
    # are the binding. A missing receipt is never interpreted as a wildcard.
    if row["execution_ref"] is None:
        _require(row["submission_json"] is None)
    else:
        _require(row["execution_ref"] == execution_ref and row["submission_json"] is not None)
        submitted = _json(row["submission_json"], MAX_BODY)
        _require(submitted["execution_ref"] == execution_ref and submitted["admitted"] is True)
    executor = kernel._current_provider_executor
    _require(executor._production_kernel is kernel and executor._bound is True)
    with executor._lock:
        attempt_pair = executor._attempts.get((request.job_id, request.step_id))
    _require(attempt_pair is not None)
    task_owner, token = attempt_pair
    with kernel._dispatch_lock, task_owner._lock:
        snapshot = task_owner.snapshot()
        attempt = task_owner.attempt(token)
        _require(kernel._current_tasks.get(request.job_id) is task_owner is session.owner
            and token is session.current_model_token and token.kind is RuntimeAttemptKind.MODEL
            and token.execution_id == request.job_id and token.attempt_id == request.step_id
            and snapshot.status is RuntimeTaskStatus.ACTIVE and snapshot.cancel_ref is None
            and attempt.token is token and attempt.status is RuntimeAttemptStatus.DISPATCHED
            and (token.owner_epoch, token.execution_id, token.attempt_id) in kernel._consumed_dispatches)
    from workbench_provider import QueuedWorkbenchProvider
    provider_runtime = executor._runtime
    with provider_runtime._lock:
        job = provider_runtime._jobs.get(request.key)
        _require(provider_runtime._v2_provider_kernel_owner is kernel and job is not None
            and job.request is request and job.model is model and job.channel is client.channel
            and job.current_task_owned is True and job.state == "running" and not job.cancellation.is_set()
            and type(job.active_provider) is QueuedWorkbenchProvider
            and job.active_provider._physical is client and job.active_provider._invoked is True
            and job.active_provider._ticket is not None and not job.active_provider._is_cancelled())
    _require(kernel._provider_credentials_current(request))
    channel = kernel.current_provider_channel_snapshot(request)
    expected = guard.intent["parent_model"]
    _require(channel is not None and channel.channel_id == client.channel.channel_id == request.channel_id == expected["channel_id"]
        and channel.base_url == client.channel.base_url == expected["base_url"]
        and model.model_id == request.model_id == expected["model_id"] and model.provider_model == expected["provider_model"]
        and row["host_epoch"] == runtime.owner_epoch())
    return {"kind": "parent", "run_id": guard.root_id, "local_task_id": local_id,
        "execution_ref": execution_ref, "execution_id": request.job_id, "attempt_id": request.step_id,
        "owner_epoch": token.owner_epoch, "call_id": binding["request"]["call_id"]}


def _read_callback(guard, request):
    from core.beichen_hub.agent.runner import _governance_caller_binding
    from core.beichen_hub.agent_tasks.contracts import AgentTaskStatus
    from core.beichen_hub.governance.contracts import HardPermission
    owner = _owner()
    host, port = owner.formal_host, owner.workspace_runtime
    with host.identity.authenticated_operation():
        _local(guard, owner)
        source = port.feedback.source_for_run(request.trace_id)
        source.require_current()
        _require(source.run_id == request.trace_id and source.owner_run_id == guard.root_id
            and source.run_id != source.owner_run_id and source.owner_source.run_id == guard.root_id)
        record = owner.app.runtime_state.run_repository.get(request.trace_id)
        _require(record.state.status.value == "running" and record.root_event.reply_target is None)
        local_id = record.root_event.metadata.get("task_id")
        _require(local_id == guard.parent["local_task_id"])
        _, gateway, row, _, _, task = _binding(guard, local_id)
        _require(task.status is AgentTaskStatus.SUCCEEDED and task.terminal_disposition == "completed"
            and task.feedback_accepted_at is not None and str(task.feedback_event_id) == str(record.root_event.event_id))
        mapping = gateway._store.feedback(request.trace_id)
        _require(mapping is not None and mapping["local_task_id"] == local_id
            and mapping["event_id"] == str(record.root_event.event_id)
            and mapping["event_sha256"] == source.event_sha256)
        final = owner.app.information_control.final_information_for_event(str(record.root_event.event_id))
        _require(final.identity.evidence[0].provider == "android.workspace.workbench_feedback.v1"
            and final.identity.evidence[0].evidence_id == source.event_sha256)
        binding = _governance_caller_binding(SimpleNamespace(model_visible_information=final, run_state=record.state))
        for permission in HardPermission:
            _require(host.request(request.trace_id, "beichen.governance.authorize_current",
                {"person_id": binding.principal_id, "permission": permission.value})["allowed"] is False)
            _require(host.request(request.trace_id, "beichen.governance.authorize_beichen",
                {"permission": permission.value})["allowed"] is False)
        _require(row["execution_ref"] == guard.parent["execution_ref"])
        return {"kind": "callback", "run_id": request.trace_id, "local_task_id": local_id,
            "event_sha256": source.event_sha256, "task_revision": task.revision}


def _terminal_report(text):
    from core.yichen_llm_workbench.v2.terminal_reports import TerminalReport
    _json(text, MAX_BODY)
    return TerminalReport.model_validate_json(text)


def _read_completion(guard):
    from core.beichen_hub.agent_tasks.contracts import AgentTaskStatus
    owner = _owner()
    _read_root(guard, SimpleNamespace(trace_id=guard.root_id))
    _, _, row, _, original, task = _binding(guard, guard.parent["local_task_id"])
    if task.status is not AgentTaskStatus.SUCCEEDED or row["report_json"] is None or row["acknowledged"] != 1:
        return False
    report = _terminal_report(row["report_json"])
    _require(report.execution_ref == guard.parent["execution_ref"] == row["execution_ref"]
        and report.external_task_ref == original["external_task_ref"] and report.task_port_ref == original["task_port_ref"]
        and report.terminal_disposition.value == task.terminal_disposition == "completed"
        and report.result_summary == task.result_summary == guard.intent["parent_summary"]
        and task.feedback_accepted_at is not None)
    record = owner.app.runtime_state.run_repository.get(guard.callback_id)
    if record.state.status.value != "completed":
        return False
    owner.workspace_runtime.feedback.inspect_terminal(record)
    _require(record.root_event.reply_target is None and owner.app.runtime.inspect_run_responses(guard.callback_id) == ())
    root = owner.app.runtime_state.run_repository.get(guard.root_id)
    if root.state.status.value != "completed":
        return False
    finals = [item for item in owner.app.runtime.inspect_run_responses(guard.root_id)
        if item.response is not None and item.response.kind.value == "final"]
    if len(finals) != 1 or finals[0].status.value != "delivered":
        return False
    response = finals[0].response
    _require(response.reply_target == root.root_event.reply_target
        and all(part.kind == "text" for part in response.items)
        and "".join(part.text for part in response.items) == guard.intent["root_reply"])
    return True


class _Guard:
    def __init__(self, *, root_reader=None, parent_reader=None, callback_reader=None, completion_reader=None,
                 ready_reader=None, observation_reader=None, clock=None):
        self.lock, self.thread = threading.RLock(), threading.local()
        self.root_reader, self.parent_reader = root_reader or _read_root, parent_reader or _read_parent
        self.callback_reader, self.completion_reader = callback_reader or _read_callback, completion_reader or _read_completion
        self.ready_reader, self.observation_reader = ready_reader or _read_ready, observation_reader or _read_observations
        self.clock = clock or (lambda: datetime.now(timezone.utc).timestamp())
        self.intent = self.routes = self.binding = None
        self.intent_sha = self.root_id = self.callback_id = self.parent = None
        self.stage, self.root_step = "installed_unconfigured", "initial"
        self.armed = self.frozen = self.installed = False
        self.permits, self.calls = {}, {}
        self.counts = {"root": 0, "parent": 0, "callback": 0}
        self.blocked = 0

    def freeze(self):
        with self.lock:
            self.frozen, self.stage = True, "frozen"
            self.permits.clear()

    def deny(self):
        import httpx
        with self.lock:
            self.blocked += 1
            self.freeze()
        raise httpx.HTTPError("pdi.w01.request_rejected") from None

    def active(self):
        _require(self.armed and not self.frozen and self.clock() < _deadline(self.intent["expires_at"]))

    def configure(self, intent_json, routes_json, package_sha, intent_sha, binding_json):
        _require(self.intent is None)
        binding = _json(binding_json, 4096)
        intent, routes = _json(intent_json, 32768), _json(routes_json, 16384)
        validate_documents(intent, routes, binding)
        _require(package_sha == binding["release_apk_sha256"] and intent_sha == binding["intent_sha256"]
            == hashlib.sha256(intent_json.encode()).hexdigest()
            and binding["routes_sha256"] == hashlib.sha256(routes_json.encode()).hexdigest()
            and binding["model_guard_sha256"] == hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            and self.clock() < _deadline(intent["expires_at"]))
        self.intent, self.routes, self.binding, self.intent_sha = intent, routes, binding, intent_sha
        self.stage = "installed_disarmed"

    def observations(self):
        try:
            return self.observation_reader(self) if self.intent else _empty_observations()
        except Exception:
            return _empty_observations()

    def _preflight_stage(self, stage, *, quiet=None):
        sample = getattr(self.thread, "preflight", None)
        if sample is not None and type(stage) is str and stage in PREFLIGHT_STAGES:
            sample["stage"] = stage
            if quiet is False and sample["first_busy_stage"] is None:
                sample["first_busy_stage"] = stage

    @staticmethod
    def _safe_preflight_stage(stage, fallback):
        return stage if type(stage) is str and stage in PREFLIGHT_STAGES else fallback

    def ready(self):
        # Each result carries its own diagnostic sample, never a previous call's stage.
        previous = getattr(self.thread, "preflight", None)
        sample = {"stage": "ready_reader", "first_busy_stage": None}
        self.thread.preflight = sample
        try:
            value = self.ready_reader(self)
            sample["stage"] = "ready_contract"
            _require(set(value) == {"available", "quiet"} and all(type(item) is bool for item in value.values()))
            available, quiet = value["available"], value["quiet"]
            failure = "reader_unavailable" if not available else None if quiet else self._safe_preflight_stage(
                sample["first_busy_stage"], "reader_not_quiet")
            return {**value, "preflight_available": available, "preflight_quiet": available and quiet,
                "first_failed_stage": failure}
        except Exception:
            return {"available": False, "quiet": False, "preflight_available": False, "preflight_quiet": False,
                "first_failed_stage": self._safe_preflight_stage(sample["stage"], "ready_reader")}
        finally:
            if previous is None:
                del self.thread.preflight
            else:
                self.thread.preflight = previous

    @staticmethod
    def connected_ready(value):
        return all(value.get(key) is True for key in ("source_connected", "source_observation_available",
            "receiving_enabled", "receive_observation_available")) and value["owner_health"].get("available") is True

    def arm(self, round_id, intent_sha):
        ready, observations = self.ready(), self.observations()
        with self.lock:
            _require(self.intent is not None and not self.armed and not self.frozen
                and round_id == self.intent["round_id"] and intent_sha == self.intent_sha
                and self.clock() < _deadline(self.intent["expires_at"]))
            if not ready["available"] or not ready["quiet"] or not self.connected_ready(observations):
                return {"armed": False, "stage": "not_ready"}
            self.armed, self.stage = True, "armed"
            return {"armed": True, "stage": "armed", "round_id": round_id, "intent_sha256": intent_sha}

    def core_proof(self, request):
        _require(request.operation.value == "chat" and isinstance(request.trace_id, str)
            and re.fullmatch(r"run_[0-9a-f]{32}", request.trace_id))
        envelope = request.reply_to.get("beichen_hub") if isinstance(request.reply_to, dict) else None
        _require(isinstance(envelope, dict) and envelope.get("run_id") == request.trace_id)
        if self.root_id is not None and request.trace_id != self.root_id:
            _require(self.parent is not None and self.counts["parent"] == 1)
            value = self.callback_reader(self, request)
            _require(value["kind"] == "callback" and value["run_id"] == request.trace_id
                and value["local_task_id"] == self.parent["local_task_id"])
            return value
        value = self.root_reader(self, request)
        _require(value["root_status"] == "running" and value["run_id"] == request.trace_id)
        return {"kind": "root", "run_id": request.trace_id, "event_id": value["event_id"]}

    def _model(self, channel, model_id, provider_model, base_url, *, parent=False):
        expected = self.intent["parent_model" if parent else "core_model"]
        _require((channel, model_id, provider_model, base_url) == tuple(expected[key]
            for key in ("channel_id", "model_id", "provider_model", "base_url")))

    @contextmanager
    def permission(self, adapter, request, stream):
        try:
            with self.lock:
                self.active()
            proof = self.core_proof(request)
            _require(adapter.api_variant == "openai_chat_completions" and adapter.channel.adapter in {"openai", "volcengine"})
            _require(request.route.channel_id == adapter.channel.channel_id)
            from mobile_channels import QueuedHttpTransport
            transport = adapter.transport.transport if isinstance(adapter.transport, QueuedHttpTransport) else adapter.transport
            payload = adapter._chat_completions_payload(request, stream=stream)
            self._model(adapter.channel.channel_id, request.route.model_id, payload["model"], transport.base_url.rstrip("/"))
            if proof["kind"] == "root":
                with self.lock:
                    _require(self.root_id in {None, proof["run_id"]})
                    self.root_id = proof["run_id"]
            with self.wire_permission(proof, request, transport.base_url.rstrip("/") + "/chat/completions", payload):
                yield
        except Exception:
            self.deny()

    @contextmanager
    def wire_permission(self, proof, original, url, payload, client=None, model=None):
        import httpx
        wire = httpx.Request("POST", url, json=payload).content
        _require(len(wire) <= MAX_BODY)
        key = (threading.get_ident(), url, hashlib.sha256(wire).hexdigest())
        with self.lock:
            self.active()
            _require(key not in self.permits)
            self.permits[key] = (proof, original, client, model)
        try:
            yield
        finally:
            with self.lock:
                self.permits.pop(key, None)

    def _call(self, name, arguments):
        call_id = "w01_" + name
        self.calls[name] = call_id
        return {"role": "assistant", "content": None, "tool_calls": [{"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    def _output(self, payload, name):
        call_id = self.calls[name]
        rows = [item for item in payload["messages"] if item.get("role") == "tool" and item.get("tool_call_id") == call_id]
        _require(len(rows) == 1)
        result = _json(rows[0]["content"], MAX_BODY)
        _require(result["status"] == "succeeded")
        return result["output"]

    def root_message(self, payload):
        tools = {item["function"]["name"]: item["function"] for item in payload.get("tools", [])}
        _require(len(tools) == len(payload.get("tools", [])))
        submit = "android_workbench_task_submit"
        if self.root_step == "initial":
            if submit in tools:
                self.root_step = "submitted"
            else:
                _require("beichen_explore_package" in tools)
                self.root_step = "explored"
                return self._call("beichen_explore_package", {"package_id": "beichen.behavior.creation.workbench"})
        elif self.root_step == "explored":
            described = self._output(payload, "beichen_explore_package")
            _require(submit in {item["name"] for item in described["tools"]} and "beichen_describe_capability" in tools)
            self.root_step = "described"
            return self._call("beichen_describe_capability", {"name": submit, "target_kind": "tool"})
        elif self.root_step == "described":
            _require(self._output(payload, "beichen_describe_capability")["target_kind"] == "tool")
            self.root_step = "submitted"
        elif self.root_step == "submitted":
            result = self._output(payload, submit)
            _require(result["status"] == "succeeded" and result["output"]["admitted"] is True)
            local_id = result["output"]["local_task_id"]
            _, _, row, _, _, _ = _binding(self, local_id)
            submitted = _json(row["submission_json"], MAX_BODY)
            _require(submitted["admitted"] is True and submitted["execution_ref"] == row["execution_ref"]
                and isinstance(row["execution_ref"], str) and row["execution_ref"])
            if self.parent is not None:
                _require(self.parent["local_task_id"] == local_id)
            self.root_step = "accepted"
            return {"role": "assistant", "content": self.intent["root_reply"]}
        else:
            _require(False)
        arguments = {"goal": self.intent["goal"], "acceptance_contract": self.intent["acceptance_contract"]}
        _require(submit in tools)
        from jsonschema import Draft202012Validator
        _require(Draft202012Validator(tools[submit]["parameters"]).is_valid(arguments))
        return self._call(submit, arguments)

    def handle(self, request):
        import httpx
        try:
            _require(request.method == "POST" and len(request.content) <= MAX_BODY)
            key = (threading.get_ident(), str(request.url), hashlib.sha256(request.content).hexdigest())
            with self.lock:
                self.active()
                permit = self.permits.pop(key, None)
            _require(permit is not None)
            proof, original, client, model = permit
            fresh = self.parent_reader(self, client, original, model) if proof["kind"] == "parent" else self.core_proof(original)
            _require(fresh == proof)
            payload = _json(request.content.decode("utf-8"), MAX_BODY)
            with self.lock:
                self.active()
                kind = proof["kind"]
                if kind == "parent":
                    _require(self.counts[kind] == 0 and self.parent is None)
                    self.parent = proof
                    proposal = {"kind": "terminal", "proposal": {"disposition": "completed",
                        "summary": self.intent["parent_summary"], "acceptance_review": [{"review_note": "Verified the requested result."}],
                        "self_review": "The result follows this task's independent acceptance contract."}}
                    message = {"role": "assistant", "content": json.dumps(proposal)}
                elif kind == "callback":
                    _require(self.counts[kind] == 0 and self.callback_id is None)
                    self.callback_id = proof["run_id"]
                    message = {"role": "assistant", "content": self.intent["callback_text"]}
                else:
                    _require(self.counts[kind] < 4)
                    message = self.root_message(payload)
                self.counts[kind] += 1
            value = {"id": "simulated_w01_" + key[2][:24], "object": "chat.completion",
                "choices": [{"index": 0, "finish_reason": "tool_calls" if message.get("tool_calls") else "stop", "message": message}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130}}
            if payload.get("stream") is True:
                delta = {name: item for name, item in message.items() if name != "role"}
                if "tool_calls" in delta:
                    delta["tool_calls"] = [{"index": index, **call} for index, call in enumerate(delta["tool_calls"])]
                event = {"id": value["id"], "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
                end = {"id": value["id"], "choices": [{"index": 0, "delta": {}, "finish_reason": value["choices"][0]["finish_reason"]}], "usage": value["usage"]}
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, request=request,
                    content=("data: " + json.dumps(event) + "\n\ndata: " + json.dumps(end) + "\n\ndata: [DONE]\n\n").encode())
            return httpx.Response(200, json=value, request=request)
        except Exception:
            self.deny()

    def install(self):
        import httpx
        _require(not self.installed)
        self.installed = True
        guard = self
        sync_init, async_init = httpx.Client.__init__, httpx.AsyncClient.__init__
        sync_send, async_send = httpx.Client.send, httpx.AsyncClient.send
        def options(kwargs):
            kwargs.update(transport=httpx.MockTransport(guard.handle), mounts={}, proxy=None, trust_env=False,
                follow_redirects=False, event_hooks={})
        def init(client, *args, **kwargs):
            options(kwargs)
            sync_init(client, *args, **kwargs)
            client._pdi_w01_transport = client._transport
        def async_init_guard(client, *args, **kwargs):
            options(kwargs)
            async_init(client, *args, **kwargs)
            client._pdi_w01_transport = client._transport
        def checked(client):
            if client._transport is not getattr(client, "_pdi_w01_transport", None) or not isinstance(client._transport, httpx.MockTransport) or any(client._mounts.values()):
                guard.deny()
        def send(client, *args, **kwargs):
            checked(client)
            return sync_send(client, *args, **kwargs)
        async def async_send_guard(client, *args, **kwargs):
            checked(client)
            return await async_send(client, *args, **kwargs)
        httpx.Client.__init__, httpx.AsyncClient.__init__ = init, async_init_guard
        httpx.Client.send, httpx.AsyncClient.send = send, async_send_guard
        from core.llm_core.remote_call.providers.openai.adapter import OpenAIAdapter
        from core.llm_core.remote_call.providers.volcengine.adapter import VolcengineAdapter
        execute, stream, volc = OpenAIAdapter.execute, OpenAIAdapter.stream, VolcengineAdapter.execute
        def execute_guard(adapter, request, progress=None, resume_state=None):
            with guard.permission(adapter, request, False):
                return execute(adapter, request, progress, resume_state)
        def stream_guard(adapter, request):
            with guard.permission(adapter, request, True):
                yield from stream(adapter, request)
        def volc_guard(adapter, request, progress=None, resume_state=None):
            if request.operation.value != "chat":
                guard.deny()
            return volc(adapter, request, progress, resume_state)
        OpenAIAdapter.execute, OpenAIAdapter.stream, VolcengineAdapter.execute = execute_guard, stream_guard, volc_guard
        from workbench_bootstrap import bootstrap_workbench
        bootstrap_workbench()
        from core.yichen_llm_workbench.providers import ProviderClient
        parent_execute, parent_json = ProviderClient.execute, ProviderClient._request_json
        def parent_execute_guard(client, request, model):
            try:
                guard.active()
                _require(getattr(guard.thread, "parent", None) is None)
                guard.parent_reader(guard, client, request, model)
                guard.thread.parent = (client, request, model)
                return parent_execute(client, request, model)
            except Exception:
                guard.freeze()
                raise
            finally:
                guard.thread.parent = None
        def parent_json_guard(client, method, path, payload, *, wait_for_output=False, maximum_response_bytes=None):
            try:
                guard.active()
                context = getattr(guard.thread, "parent", None)
                _require(context is not None and context[0] is client and method == "POST"
                    and path == "chat/completions" and wait_for_output is True)
                _, original, model = context
                proof = guard.parent_reader(guard, client, original, model)
                guard._model(client.channel.channel_id, original.model_id, payload["model"], client.channel.base_url, parent=True)
                with guard.wire_permission(proof, original, client._url(path), payload, client, model):
                    return parent_json(client, method, path, payload, wait_for_output=wait_for_output,
                        maximum_response_bytes=maximum_response_bytes)
            except Exception:
                guard.deny()
        ProviderClient.execute, ProviderClient._request_json = parent_execute_guard, parent_json_guard

    def snapshot(self):
        if self.intent is not None and self.clock() >= _deadline(self.intent["expires_at"]):
            self.freeze()
        observations, ready = self.observations(), self.ready()
        complete, available = False, True
        try:
            if self.parent is not None and self.callback_id is not None and self.root_step == "accepted":
                complete = self.completion_reader(self)
        except Exception:
            available = False
        with self.lock:
            return {"schema_version": 1, "evidence_class": EVIDENCE, "stage": self.stage,
                "round_id": self.intent["round_id"] if self.intent else None, "intent_sha256": self.intent_sha,
                "armed": self.armed, "frozen": self.frozen, "blocked_requests": self.blocked,
                "ready_to_arm": self.intent is not None and not self.armed and not self.frozen and ready["available"]
                    and ready["quiet"] and self.connected_ready(observations),
                "owner_quiet": ready["available"] and ready["quiet"], "observation_available": available,
                "complete": complete is True and ready["available"] and ready["quiet"] and not self.frozen
                    and self.blocked == 0 and self.counts["parent"] == self.counts["callback"] == 1,
                "mock_http_requests": sum(self.counts.values()), "http_counts": dict(self.counts),
                "real_provider_http_requests": 0, "root_run_id": self.root_id, "callback_run_id": self.callback_id,
                "parent": dict(self.parent) if self.parent else None, **observations,
                "preflight_available": ready["preflight_available"], "preflight_quiet": ready["preflight_quiet"],
                "first_failed_stage": ready["first_failed_stage"]}


def install_json(intent_json, routes_json, package_sha, intent_sha, binding_json=None):
    global _guard
    if _guard is not None:
        _guard.freeze()
        return json.dumps(_guard.snapshot())
    _guard = _Guard()
    _guard.install()
    try:
        _guard.configure(intent_json, routes_json, package_sha, intent_sha, binding_json)
    except Exception:
        _guard.freeze()
    return json.dumps(_guard.snapshot())


def arm_json(round_id, intent_sha):
    if _guard is None:
        return json.dumps({"armed": False, "stage": "not_installed"})
    try:
        return json.dumps(_guard.arm(round_id, intent_sha))
    except Exception:
        _guard.freeze()
        return json.dumps({"armed": False, "stage": "frozen"})


def snapshot_json():
    return json.dumps(_guard.snapshot() if _guard else {"ready_to_arm": False, "complete": False, "stage": "not_installed"})


def freeze_json():
    if _guard is not None:
        _guard.freeze()
    return snapshot_json()



