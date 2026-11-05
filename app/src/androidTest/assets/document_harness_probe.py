"""Original Android Harness + actual ordinary files; only HTTP is simulated."""
import json
import re
import time
from pathlib import Path
from mobile_identity import ProtectedStoreError


class MemorySecretStore:
    provider_name = "test-only-memory"
    device_type = "phone"
    hardware_fingerprint = "4" * 64

    def __init__(self):
        self.values = {}

    def store_new(self, reference, secret):
        if reference in self.values:
            raise ProtectedStoreError(2)
        self.values[reference] = bytearray(secret)

    def load(self, reference):
        if reference not in self.values:
            raise ProtectedStoreError(1)
        return bytearray(self.values[reference])

    def delete(self, reference):
        if reference not in self.values:
            raise ProtectedStoreError(1)
        value = self.values.pop(reference)
        value[:] = b"\0" * len(value)

    def clear(self):
        for reference in tuple(self.values):
            self.delete(reference)


def run_json(directory, library_path):
    import httpx
    from core.llm_core.remote_call.http_transport import HttpTransport
    from core.llm_core.remote_call.providers.openai import adapter
    from mobile_identity import MobileIdentityHost
    from mobile_formal_host import MobileFormalHost
    from mobile_owner import MobileBeichenOwner
    from mobile_document_capabilities import PACKAGE_ID

    root = Path(directory).absolute()
    assert root.name == "document-harness" and root.parent.parent.name == "component-validation"
    assert not root.exists() and not root.is_symlink()
    secret = MemorySecretStore()
    identity = host = owner = None
    original_transport = adapter.HttpTransport
    requests = []
    target = "proof.txt"
    content = "易辰原 Harness 文件验证\n非模型质量证明"
    steps = [
        ("beichen_explore_package", {"package_id": PACKAGE_ID}),
        ("beichen_describe_capability", {"name": "android_documents_create_text", "target_kind": "tool"}),
        ("android_documents_create_text", {"path": target, "text": content}),
        ("beichen_describe_capability", {"name": "android_documents_read_text", "target_kind": "tool"}),
        ("android_documents_read_text", {"path": target}),
        ("beichen_describe_capability", {"name": "android_documents_list", "target_kind": "tool"}),
        ("android_documents_list", {"path": ""}),
        ("android_documents_create_text", {"path": target, "text": "must-not-replace"}),
    ]

    def respond(request):
        assert request.url.host == "model.invalid" and len(requests) < 9
        body = json.loads(request.content)
        requests.append(body)
        count = len(requests)
        names = {item["function"]["name"] for item in body["tools"]}
        if count == 1:
            assert "android_documents_create_text" not in names
        if count in {3, 5, 7, 8}:
            assert steps[count - 1][0] in names
        if count <= len(steps):
            name, arguments = steps[count - 1]
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "android-doc-" + str(count), "type": "function", "function": {
                    "name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}]}
            finish = "tool_calls"
        else:
            message = {"role": "assistant", "content": "隔离文件合同执行结束。"}
            finish = "stop"
        return httpx.Response(200, json={"id": "document-harness", "choices": [{
            "index": 0, "finish_reason": finish, "message": message}]})

    stage = "identity"
    try:
        adapter.HttpTransport = lambda **kwargs: HttpTransport(**kwargs, transport=httpx.MockTransport(respond))
        identity = MobileIdentityHost(root / "identity", secret, library_path, allow_test_store=True)
        pending = identity.create("document-harness", "Synthetic document verification",
            "Synthetic document password 2026!", "Test Emulator")
        identity.confirm_backup(pending["formal_person_id"])
        stage = "formal_host"
        host = MobileFormalHost(root, identity, canonical_port=identity.canonical_port, timezone_name="UTC")
        owner = MobileBeichenOwner(root, {"provider": "openai", "base_url": "https://model.invalid/v1",
            "model_id": "fixture", "api_key": "fixture-not-real", "allow_nonlocal": True}, formal_host=host)
        stage = "start"
        owner.start()
        stage = "submit"
        run = owner.submit("在应用普通文档区新建文件，读取和浏览目录，并拒绝覆盖。", "android-documents-test")["run_id"]
        cursors = {}
        pending_deliveries = {}
        final_acked = False
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            stage = "poll"
            value = owner.poll(activity_cursors=cursors)
            backlog = {page["run_id"] for page in value["activity"] if page["more"]}
            for page in value["activity"]:
                cursors[page["run_id"]] = page["cursor"]
            pending_deliveries.update((entry["response_id"], entry) for entry in value["deliveries"])
            for response_id, delivery in tuple(pending_deliveries.items()):
                if delivery["response"]["run_id"] not in backlog:
                    owner.ack(response_id, delivery["consumer_id"], delivery["lease_id"])
                    assert owner.app.runtime.inspect_response(response_id).status.value == "delivered"
                    final_acked |= delivery["response"]["kind"] == "final"
                    del pending_deliveries[response_id]
            state = owner.app.runtime.get_run(run).status.value
            if state in {"completed", "failed", "cancelled", "timed_out"} and final_acked:
                break
            time.sleep(0.05)
        stage = "readback"
        assert state == "completed" and final_acked and len(requests) == 9
        tools = [entry["content"] for entry in requests[-1]["messages"] if entry.get("role") == "tool"]
        def contains_text(value):
            if isinstance(value, dict):
                return any(contains_text(item) for item in value.values())
            if isinstance(value, list):
                return any(contains_text(item) for item in value)
            return value == content
        assert any(contains_text(json.loads(entry)) for entry in tools)
        assert any("proof.txt" in entry for entry in tools)
        assert (root / "documents" / target).read_text(encoding="utf-8") == content
        assert not list((root / "documents").glob(".yichen-new-*"))
        assert not host.governance.status()["beichen_core_enabled"]
        assert not pending_deliveries
        return json.dumps({"passed": True, "paid_calls": 0, "simulated_http_calls": len(requests),
            "original_harness": True, "real_android_document_io": True,
            "discover_describe_execute": True, "exact_final_ack": True,
            "create_read_list_and_no_replace": True,
            "scope": "synthetic_identity_memory_secret_store_not_keystore_or_model_quality"})
    except Exception as error:
        trace = error.__traceback__
        sites = []
        while trace is not None and trace.tb_next is not None:
            sites.append({"source_basename": Path(trace.tb_frame.f_code.co_filename).name, "line": trace.tb_lineno})
            trace = trace.tb_next
        code = getattr(error, "code", None)
        return json.dumps({"passed": False, "paid_calls": 0, "stage": stage,
            "simulated_http_calls": len(requests), "error_type": type(error).__name__,
            "error_code": code if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code) else None,
            "call_sites": sites[-6:],
            "error_site": None if trace is None else {
                "source_basename": Path(trace.tb_frame.f_code.co_filename).name, "line": trace.tb_lineno}})
    finally:
        try:
            if owner is not None:
                owner.stop()
        finally:
            try:
                if host is not None:
                    host.close()
            finally:
                if identity is not None:
                    identity.close()
                secret.clear()
                adapter.HttpTransport = original_transport
