"""Android-only smoke tests. Only the external model boundary is simulated."""
from __future__ import annotations

import importlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import platform
import socket
import sqlite3
import sys
import threading
import time
import traceback


CONFIG = {
    "provider": "openai",
    "base_url": "https://model.invalid/v1",
    "model_id": "instrumentation-test-model",
    "api_key": "instrumentation-fixture-not-a-real-key",
    "allow_nonlocal": True,
}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def dependency_smoke():
    modules = {}
    for name, distribution in (
        ("pydantic", "pydantic"), ("pydantic_core", "pydantic_core"),
        ("jsonschema", "jsonschema"), ("rpds", "rpds-py"),
        ("regex", "regex"), ("PIL", "Pillow"),
    ):
        module = importlib.import_module(name)
        modules[name] = {
            "version": importlib.metadata.version(distribution),
            "file": str(module.__file__),
        }

    from pydantic import BaseModel
    from jsonschema import Draft202012Validator
    from rpds import HashTrieMap
    import regex
    from PIL import Image

    class Probe(BaseModel):
        value: int

    require(Probe.model_validate({"value": "34"}).value == 34, "Pydantic validation failed")
    Draft202012Validator({"type": "object", "required": ["value"],
        "properties": {"value": {"type": "integer"}}}).validate({"value": 34})
    require(HashTrieMap({"value": 34})["value"] == 34, "rpds native operation failed")
    require(regex.fullmatch(r"\p{Letter}+", "Android") is not None, "regex native operation failed")
    with Image.new("RGB", (2, 2), (20, 123, 103)) as image:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
    buffer.seek(0)
    with Image.open(buffer) as decoded:
        decoded.load()
        require(decoded.getpixel((0, 0)) == (20, 123, 103), "Pillow PNG round trip failed")
    return {"modules": modules, "native_operations": "passed"}


def wait_for(predicate, seconds, description):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.05)
    raise TimeoutError(f"Timed out after {seconds}s waiting for {description}")


class BridgeProbe:
    def __init__(self, bridge):
        self.bridge = bridge
        self.deliveries = []
        self.acks = []
        self.states = {}

    def poll(self):
        snapshot = json.loads(self.bridge.poll())
        self.states.update((run["run_id"], run) for run in snapshot["runs"])
        owner = self.bridge._owner
        for delivery in snapshot["deliveries"]:
            self.deliveries.append(delivery)
            response_id = delivery["response_id"]
            require(delivery["status"] == "leased", "Outbox did not issue a lease")
            leased = owner.app.runtime.inspect_response(response_id)
            require(leased.status.value == "leased", "Durable outbox lease was not persisted")
            ack = json.loads(self.bridge.ack(response_id, delivery["consumer_id"], delivery["lease_id"]))
            require(ack["ok"] is True, "Bridge acknowledgement failed")
            delivered = owner.app.runtime.inspect_response(response_id)
            require(delivered.status.value == "delivered", "Acknowledgement did not persist delivered status")
            require(delivered.sent_at is not None, "Acknowledgement did not persist sent_at")
            require(response_id not in owner._claims, "Owner retained an acknowledged lease")
            self.acks.append({"response_id": response_id, "status": delivered.status.value})
        return snapshot

    def final(self, run_id, expected_text):
        self.poll()
        state = self.states.get(run_id, {})
        require(state.get("status") not in {"failed", "cancelled", "timed_out"},
                f"Run terminated unexpectedly: {json.dumps(state)}")
        final = next((delivery for delivery in self.deliveries
            if delivery["response"]["run_id"] == run_id
            and delivery["response"]["kind"] == "final"), None)
        if state.get("status") != "completed" or final is None:
            return None
        require(any(item.get("text") == expected_text for item in final["response"]["items"]),
                "Real harness final response did not match the test model response")
        return final

    def input_request(self, run_id):
        self.poll()
        state = self.states.get(run_id, {})
        require(state.get("status") not in {"failed", "cancelled", "timed_out"},
                f"Run terminated before requesting input: {json.dumps(state)}")
        if state.get("status") != "waiting_for_input":
            return None
        return next((item for delivery in self.deliveries
            if delivery["response"]["run_id"] == run_id
            for item in delivery["response"]["items"] if item["kind"] == "input_request"), None)


def assert_mobile_contract(owner, directory):
    require(owner.app.runtime._event_sources == (), "Desktop event sources entered the Android runtime")
    for name in ("_allow_legacy_model_without_invocation_grant", "_allow_legacy_unprojected_input",
                 "_allow_legacy_event_model_route"):
        require(getattr(owner.app.agent_runner, name) is False, f"Legacy exemption enabled: {name}")
    require(owner.status()["listeners"] == [], "Android owner exposed listeners")
    config_file = owner.root / "llm_config" / "channels.json"
    require(CONFIG["api_key"] not in config_file.read_text(encoding="utf-8"), "Fixture key was written to disk")


def run_case(bridge, openai_adapter, real_transport, directory, seconds, mode):
    import httpx
    from core.beichen_hub.contracts.capability import ToolExecutionStatus

    requests = []
    call_id = f"instrumentation-{mode}-call"
    final_text = f"instrumentation fixture after real {mode}"
    tools = []

    def handle(request):
        require(request.method == "POST" and request.url.host == "model.invalid"
                and request.url.path == "/v1/chat/completions", "Unexpected model endpoint")
        require(request.headers["authorization"] == "Bearer " + CONFIG["api_key"], "Test credential was not routed")
        payload = json.loads(request.content)
        require(payload["model"] == CONFIG["model_id"], "Original model route was not used")
        requests.append(payload)
        require(len(requests) <= 2, "Unexpected retry or extra model call")
        if len(requests) == 1:
            tools.extend(tool["function"]["name"] for tool in payload["tools"])
            name = "beichen_list_capabilities" if mode == "tool-loop" else "beichen_request_input"
            require(name in tools, "The real foundational tool was not exposed")
            require("engineering" not in json.dumps(payload["tools"]), "Desktop engineering tools were exposed")
            arguments = {} if mode == "tool-loop" else {"prompt": "instrumentation input prompt"}
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": call_id, "type": "function", "function": {
                    "name": name, "arguments": json.dumps(arguments),
                },
            }]}
            reason = "tool_calls"
        else:
            tool_messages = [item for item in payload["messages"]
                if item.get("role") == "tool" and item.get("tool_call_id") == call_id]
            require(len(tool_messages) == 1, "The real tool result was not returned to the provider")
            result = json.loads(tool_messages[0]["content"])
            require(result["status"] == ToolExecutionStatus.SUCCEEDED.value,
                    f"Real tool execution failed: {result}")
            if mode == "tool-loop":
                require(isinstance(result["output"]["cards"], list), "Real capability cards are missing")
            else:
                require("instrumentation additional input" in json.dumps(payload["messages"]),
                        "Interaction text did not resume the same model transcript")
            message = {"role": "assistant", "content": final_text}
            reason = "stop"
        return httpx.Response(200, json={"id": "instrumentation-fixture", "object": "chat.completion",
            "model": CONFIG["model_id"], "choices": [{"index": 0, "finish_reason": reason,
                "message": message}]})

    def transport(**kwargs):
        return real_transport(**kwargs, transport=httpx.MockTransport(handle))

    openai_adapter.HttpTransport = transport
    status = json.loads(bridge.open(str(directory), json.dumps(CONFIG)))
    require(status["execution"] == "copied_beichen_harness", "The real mobile owner was not opened")
    owner = bridge._owner
    assert_mobile_contract(owner, directory)
    run_id = json.loads(bridge.submit(f"instrumentation {mode}", "instrumentation-session"))["run_id"]
    probe = BridgeProbe(bridge)
    resumed = False
    if mode == "input-resume":
        item = wait_for(lambda: probe.input_request(run_id), seconds, "the real input request")
        bridge.close()
        require(json.loads(bridge.status())["state"] == "closed", "Bridge owner did not close")
        bridge.open(str(directory), json.dumps(CONFIG))
        owner = bridge._owner
        assert_mobile_contract(owner, directory)
        snapshot = probe.poll()
        require(any(run["run_id"] == run_id and run["status"] == "waiting_for_input"
                    and run["session_id"] == "instrumentation-session"
                    for run in snapshot["runs"]), "Pending Run did not survive owner reopen")
        require(len(requests) == 1, "Owner recovery retried the model before receiving input")
        try:
            bridge.interact(run_id, item["interaction_id"], "input",
                "wrong conversation input", "instrumentation-other-session")
        except ValueError as error:
            require(str(error) == "Session does not match the original run.", "Unexpected interaction rejection")
        else:
            raise AssertionError("Interaction was allowed from the wrong conversation")
        require(len(requests) == 1, "Rejected cross-conversation input triggered a model call")
        reply = json.loads(bridge.interact(run_id, item["interaction_id"], "input",
            "instrumentation additional input", "instrumentation-session"))
        require(reply["run_id"] == run_id, "Interaction created a different Run")
        resumed = True
    final = wait_for(lambda: probe.final(run_id, final_text), seconds, "completed Run and final outbox delivery")
    require(probe.states[run_id]["session_id"] == "instrumentation-session",
            "Run projection lost its original conversation")
    require(final["response"]["reply_target"]["address"]["session_id"] == "instrumentation-session",
            "Delivery lost its original conversation")
    require(len(requests) == 2, "The real harness did not execute exactly one tool round trip")
    databases = list(directory.rglob("runtime_state.sqlite3"))
    require(len(databases) == 1, "Expected one real SQLite runtime-state database")
    with sqlite3.connect(databases[0]) as connection:
        rows = connection.execute("SELECT tool_call_id, status FROM tool_executions WHERE run_id = ?",
                                  (run_id,)).fetchall()
    # The row lifecycle is completed; success is stored in the canonical result payload.
    require(len(rows) == 1 and rows[0][1] == "completed", f"Real tool execution was not durable: {rows}")
    durable_result = owner.app.runtime_state.tool_executions.lookup_by_identity(run_id, rows[0][0])
    require(durable_result is not None, "Durable canonical tool result is missing")
    require(durable_result.status == ToolExecutionStatus.SUCCEEDED,
            f"Durable tool result did not succeed: {durable_result.status}")
    expected_capability = "beichen.list_capabilities" if mode == "tool-loop" else "beichen.request_input"
    require(durable_result.run_id == run_id and durable_result.tool_call_id == rows[0][0]
            and durable_result.provider_call_id == call_id
            and durable_result.capability_id == expected_capability,
            "Durable tool result identity did not match the actual invocation")
    final_id = final["response_id"]
    require(not owner._claims, "Some received outbox leases were not acknowledged")
    result = {"run_id": run_id, "run_status": "completed", "model_requests": len(requests),
        "tool_names": tools, "tool_rows": rows, "tool_result_status": durable_result.status.value,
        "tool_capability_id": durable_result.capability_id, "acks": probe.acks,
        "final_response_id": final_id, "same_run_reopened_and_resumed": resumed,
        "runtime_database": str(databases[0]), "status": status}
    bridge.close()
    require(json.loads(bridge.status())["state"] == "closed", "Bridge owner did not close after the case")
    return result


def run_conversation_routing_case(bridge, openai_adapter, real_transport, directory, seconds):
    import httpx

    requests = []
    expected = {}

    def handle(request):
        require(request.url.host == "model.invalid", "Unexpected model endpoint")
        requests.append(json.loads(request.content))
        require(len(requests) <= 2, "Unexpected routing-test model call")
        return httpx.Response(200, json={"id": "conversation-routing-fixture", "choices": [{
            "index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": "routing fixture reply"}}]})

    openai_adapter.HttpTransport = lambda **kwargs: real_transport(**kwargs, transport=httpx.MockTransport(handle))
    bridge.open(str(directory), json.dumps(CONFIG))
    for session in ("android-local-101", "android-local-102"):
        run_id = json.loads(bridge.submit("routing input " + session, session))["run_id"]
        expected[run_id] = session
        wait_for(lambda: bridge._owner.app.runtime.get_run(run_id).status.value == "completed",
                 seconds, "conversation Run completion without UI delivery")
    bridge.close()
    bridge.open(str(directory), json.dumps(CONFIG))
    probe = BridgeProbe(bridge)

    def both_received():
        probe.poll()
        return len({delivery["response"]["run_id"] for delivery in probe.deliveries
                    if delivery["response"]["kind"] == "final"}) == 2

    wait_for(both_received, seconds, "both delayed conversation responses")
    for delivery in probe.deliveries:
        response = delivery["response"]
        require(response["run_id"] in expected, "Unexpected routing Run")
        require(response["reply_target"]["address"]["session_id"] == expected[response["run_id"]],
                "Delayed response changed conversation after reopening")
    require(all(probe.states[run_id]["session_id"] == session for run_id, session in expected.items()),
            "Recovered Run projection lost its original conversation")
    require(len(requests) == 2 and not bridge._owner._claims, "Routing recovery retried a model or lost acknowledgement")
    bridge.close()
    return {"passed": True, "session_count": 2, "model_requests": len(requests),
            "delayed_delivery_after_reopen": True, "run_and_response_sessions_match": True,
            "acks": probe.acks}


def run_smoke_json(data_dir, phase_timeout_seconds=120, java_store=None):
    started = time.monotonic()
    root = Path(data_dir).resolve()
    require(root.parent.name == "instrumentation-smoke", "Test path must be in the instrumentation sandbox")
    require(1 <= phase_timeout_seconds <= 120, "Invalid smoke-test timeout")
    report = {"passed": False, "test_only_model": True, "data_dir": str(root),
        "python": sys.version, "platform": platform.platform(), "checks": {}, "cleanup_errors": []}
    initial_threads = {thread.ident for thread in threading.enumerate()}
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    bridge = None
    openai_adapter = None
    original_transport = None
    owned_roots = {str(root / name) for name in ("tool-loop", "input-resume", "conversation-routing")}
    credential_name = "YICHEN_LLM_OPENAI_ANDROID_KEY"
    old_credential = os.environ.get(credential_name)

    def offline_connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError("Real Internet socket connections are disabled in this test")
        return original_connect(sock, address)

    def offline_connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError("Real Internet socket connections are disabled in this test")
        return original_connect_ex(sock, address)

    try:
        socket.socket.connect = offline_connect
        socket.socket.connect_ex = offline_connect_ex
        report["stage"] = "dependencies"
        report["checks"]["dependencies"] = dependency_smoke()
        report["stage"] = "real_harness_import"
        import android_bridge as bridge
        from mobile_owner import MobileBeichenOwner
        from core.llm_core.remote_call.http_transport import HttpTransport
        from core.llm_core.remote_call.providers.openai import adapter as openai_adapter
        require(bridge._owner is None, "An existing production bridge owner must not be replaced")
        require(java_store is not None and bridge._identity is None, "A dedicated native test identity is required")
        require(MobileBeichenOwner.credential_env == credential_name, "Credential contract changed")
        original_transport = openai_adapter.HttpTransport
        for mode in ("tool-loop", "input-resume"):
            report["stage"] = mode
            bridge.identity_initialize(str(root / mode), java_store, "UTC")
            pending = json.loads(bridge.identity_create("harness-test", "Synthetic harness person", "Android harness test password 2026!", "Test Emulator"))
            bridge.identity_confirm_backup(pending["formal_person_id"])
            report["checks"][mode] = run_case(bridge, openai_adapter, HttpTransport,
                root / mode, phase_timeout_seconds, mode)
            bridge.identity_lock()
            bridge._identity.close()
            bridge._identity = None
            bridge._identity_root = None
        report["stage"] = "conversation-routing"
        bridge.identity_initialize(str(root / "conversation-routing"), java_store, "UTC")
        pending = json.loads(bridge.identity_create("harness-test", "Synthetic routing person", "Android harness test password 2026!", "Test Emulator"))
        bridge.identity_confirm_backup(pending["formal_person_id"])
        report["checks"]["conversation-routing"] = run_conversation_routing_case(
            bridge, openai_adapter, HttpTransport, root / "conversation-routing", phase_timeout_seconds)
        report["passed"] = True
        report["stage"] = "completed"
    except BaseException as error:
        report["error_type"] = type(error).__name__
        report["error"] = str(error)
        report["traceback"] = traceback.format_exc()
    finally:
        if bridge is not None and bridge._owner is not None:
            try:
                require(bridge._owner.root.is_relative_to(root), "Refusing to close a non-test owner")
                bridge.close()
            except BaseException:
                report["cleanup_errors"].append(traceback.format_exc())
        if bridge is not None and bridge._identity is not None:
            bridge.identity_lock()
            bridge._identity.close()
            bridge._identity = None
            bridge._identity_root = None
        if openai_adapter is not None and original_transport is not None:
            openai_adapter.HttpTransport = original_transport
        socket.socket.connect = original_connect
        socket.socket.connect_ex = original_connect_ex
        if os.environ.get(credential_name) != old_credential:
            report["cleanup_errors"].append("Owner did not restore the credential environment")
        new_threads = [thread.name for thread in threading.enumerate()
            if thread.ident not in initial_threads and thread.is_alive()]
        report["remaining_new_threads"] = new_threads
        if any("onebot" in name.lower() or "maintenance" in name.lower() for name in new_threads):
            report["cleanup_errors"].append("Unexpected desktop listener/maintenance thread")
        report["cleanup"] = {
            "bridge_closed": bridge is None or bridge._owner is None,
            "transport_restored": openai_adapter is None or original_transport is None
                or openai_adapter.HttpTransport is original_transport,
            "socket_connections_restored": socket.socket.connect is original_connect
                and socket.socket.connect_ex is original_connect_ex,
            "credential_restored": os.environ.get(credential_name) == old_credential,
        }
        if report["cleanup_errors"]:
            report["passed"] = False
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return json.dumps(report, ensure_ascii=True)
