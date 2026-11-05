"""Opt-in real transport probe; never imported by the production application."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import shutil
import threading
import time

BASE = "https://ark.cn-beijing.volces.com/api/coding/v3"
ENDPOINT = BASE + "/chat/completions"
MODEL = "ark-code-latest"
MAX_BODY = 128 * 1024
MAX_OUTPUT_TOKENS = 1024
PROMPT = "Reply with exactly this short text: Android live check OK. Do not call any tools."


def require(value):
    if not value:
        raise RuntimeError("live_test_contract_failed")


class SingleRequestGuard:
    def __init__(self, key, *, marker=None, no_live=False):
        import httpx
        self.httpx = httpx
        self.key = key
        self.marker = marker
        self.no_live = no_live
        self.lock = threading.Lock()
        self.count = 0
        self.blocked = 0
        self.status = None
        self.usage = {}
        self.finish_reason = None
        self.original_sync = httpx.Client.__init__
        self.original_async = httpx.AsyncClient.__init__

    def checkpoint(self):
        if self.marker is not None:
            temporary = self.marker.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as stream:
                json.dump({"request_count": self.count, "http_status": self.status}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.marker)

    def reject(self):
        with self.lock:
            self.blocked += 1
        raise self.httpx.HTTPError("live_test_transport_rejected") from None

    def prepare(self, request):
        if self.no_live:
            self.reject()
        if request.method != "POST" or str(request.url) != ENDPOINT:
            self.reject()
        if len(request.content) > MAX_BODY:
            self.reject()
        try:
            payload = json.loads(request.content)
            require(payload.get("model") == MODEL and not payload.get("stream"))
            require(self.key not in request.content.decode("utf-8"))
            require(request.headers.get("authorization") == "Bearer " + self.key)
            # TEST ONLY: cap output and prohibit tools without changing model replies.
            payload["max_tokens"] = MAX_OUTPUT_TOKENS
            payload.pop("max_completion_tokens", None)
            payload.pop("tools", None)
            payload["tool_choice"] = "none"
            body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
            require(len(body) <= MAX_BODY)
        except Exception:
            self.reject()
        with self.lock:
            if self.count:
                self.blocked += 1
                raise self.httpx.HTTPError("live_test_request_budget_exhausted") from None
            self.count += 1
            # Persist reservation before any network call. One means attempted, not proven sent.
            self.checkpoint()
        headers = {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"}
        return self.httpx.Request("POST", ENDPOINT, headers=headers, content=body,
            extensions={"timeout": {"connect": 20.0, "read": 60.0, "write": 20.0, "pool": 5.0}})

    def inspect_response(self, status, body):
        self.status = status
        if not 200 <= status < 300:
            self.reject()
        try:
            payload = json.loads(body)
            require(isinstance(payload, dict) and "error" not in payload)
            choices = payload.get("choices")
            require(isinstance(choices, list) and len(choices) == 1)
            message = choices[0]["message"]
            require(not message.get("tool_calls") and not message.get("function_call"))
            require(isinstance(message.get("content"), str))
            require(self.key not in body.decode("utf-8"))
            reason = choices[0].get("finish_reason")
            self.finish_reason = reason if reason in {"stop", "length", "tool_calls", "content_filter"} else "other"
            usage = payload.get("usage", {})
            self.usage = {name: value for name, value in usage.items()
                if name in {"prompt_tokens", "completion_tokens", "total_tokens"}
                and isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10000000}
        except Exception:
            self.reject()

    def install(self):
        httpx = self.httpx
        guard = self

        class SyncTransport(httpx.BaseTransport):
            def __init__(self):
                self.inner = httpx.HTTPTransport(retries=0, verify=True, trust_env=False)

            def handle_request(self, request):
                outbound = guard.prepare(request)
                response = None
                phase = "read_headers"
                try:
                    response = self.inner.handle_request(outbound)
                    guard.status = response.status_code
                    guard.checkpoint()
                    phase = "read_body"
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BODY:
                            guard.reject()
                    phase = "inspect_body"
                    guard.inspect_response(response.status_code, bytes(body))
                    # Body is decoded. Preserve the upstream media type, but
                    # never carry compressed encoding/length onto these bytes.
                    headers = [(name, value) for name, value in response.headers.multi_items()
                               if name == "content-type"]
                    return httpx.Response(response.status_code, headers=headers, content=bytes(body), request=request)
                except Exception as error:
                    observe = getattr(guard, "observe_transport_failure", None)
                    if observe is not None:
                        observe(phase, error)
                    raise httpx.HTTPError("live_test_remote_failure") from None
                finally:
                    if response is not None:
                        try:
                            response.close()
                        except Exception as error:
                            observe = getattr(guard, "observe_transport_failure", None)
                            if observe is not None:
                                observe("close_response", error)
                            raise

            def close(self):
                self.inner.close()

        class AsyncTransport(httpx.AsyncBaseTransport):
            def __init__(self):
                self.inner = httpx.AsyncHTTPTransport(retries=0, verify=True, trust_env=False)

            async def handle_async_request(self, request):
                outbound = guard.prepare(request)
                response = None
                phase = "read_headers"
                try:
                    response = await self.inner.handle_async_request(outbound)
                    guard.status = response.status_code
                    guard.checkpoint()
                    phase = "read_body"
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BODY:
                            guard.reject()
                    phase = "inspect_body"
                    guard.inspect_response(response.status_code, bytes(body))
                    headers = [(name, value) for name, value in response.headers.multi_items()
                               if name == "content-type"]
                    return httpx.Response(response.status_code, headers=headers, content=bytes(body), request=request)
                except Exception as error:
                    observe = getattr(guard, "observe_transport_failure", None)
                    if observe is not None:
                        observe(phase, error)
                    raise httpx.HTTPError("live_test_remote_failure") from None
                finally:
                    if response is not None:
                        try:
                            await response.aclose()
                        except Exception as error:
                            observe = getattr(guard, "observe_transport_failure", None)
                            if observe is not None:
                                observe("close_response", error)
                            raise

            async def aclose(self):
                await self.inner.aclose()

        def options(kwargs, transport):
            kwargs.update(transport=transport, mounts={}, proxy=None, trust_env=False,
                follow_redirects=False, event_hooks={})

        def sync_init(client, *args, **kwargs):
            options(kwargs, SyncTransport())
            guard.original_sync(client, *args, **kwargs)

        def async_init(client, *args, **kwargs):
            options(kwargs, AsyncTransport())
            guard.original_async(client, *args, **kwargs)

        httpx.Client.__init__ = sync_init
        httpx.AsyncClient.__init__ = async_init
        self.checkpoint()

    def restore(self):
        self.httpx.Client.__init__ = self.original_sync
        self.httpx.AsyncClient.__init__ = self.original_async
        self.key = ""


def run_live_json(data_dir, config_json, timeout_seconds=110, no_live_request=False, java_store=None):
    started = time.monotonic()
    report = {"passed": False, "stage": "preflight", "http_success": False,
        "run_status": "not_started", "ack_count": 0, "final_acked": False,
        "request_count": 0, "max_output_tokens": MAX_OUTPUT_TOKENS,
        "max_request_bytes": MAX_BODY, "test_only_tool_choice": "none"}
    report["mode"] = "no_live_preflight" if no_live_request else "live"
    root = Path(data_dir).resolve()
    bridge = guard = None
    owned = False
    root_valid = False
    previous_logging = logging.root.manager.disable
    credential_name = "YICHEN_LLM_OPENAI_ANDROID_KEY"
    previous_key = os.environ.get(credential_name)
    try:
        require(root.parent.name == "instrumentation-live" and root.is_dir())
        root_valid = True
        require(1 <= timeout_seconds <= 110)
        report["stage"] = "config_validation"
        config = json.loads(config_json)
        require(set(config) == {"provider", "base_url", "model_id", "api_key", "allow_nonlocal"})
        require(config["provider"] == "openai" and config["base_url"] == BASE)
        require(config["model_id"] == MODEL and config["allow_nonlocal"] is True)
        require(isinstance(config["api_key"], str) and 1 <= len(config["api_key"]) <= 4096)
        logging.disable(logging.CRITICAL)
        report["stage"] = "transport_guard_install"
        guard = SingleRequestGuard(config["api_key"], marker=root / "transport-state.json", no_live=no_live_request)
        guard.install()
        import android_bridge as bridge
        require(bridge._owner is None)
        require(java_store is not None and bridge._identity is None)
        bridge.identity_initialize(str(root), java_store, "UTC")
        pending = json.loads(bridge.identity_create("live-test", "Synthetic live person", "Android live test password 2026!", "Test Emulator"))
        bridge.identity_confirm_backup(pending["formal_person_id"])
        report["stage"] = "open"
        status = json.loads(bridge.open(str(root), config_json))
        owned = True
        require(status["execution"] == "copied_beichen_harness" and status["listeners"] == [])
        owner = bridge._owner
        require(owner.root.is_relative_to(root) and owner.app.runtime._event_sources == ())
        if no_live_request:
            require(guard.count == 0)
            report.update(passed=True, stage="preflight_completed", run_status="not_submitted",
                request_count_evidence="transport_budget_checkpoint")
            return_preflight = True
        else:
            return_preflight = False
        if return_preflight:
            # Use the common finally path to close the real owner and restore credentials.
            raise PreflightComplete()
        report["stage"] = "submit"
        run_id = json.loads(bridge.submit(PROMPT, "instrumentation-live"))["run_id"]
        report["stage"] = "poll"
        deadline = time.monotonic() + timeout_seconds
        final_text = None
        while time.monotonic() < deadline:
            snapshot = json.loads(bridge.poll())
            for state in snapshot["runs"]:
                if state["run_id"] == run_id:
                    report["run_status"] = state["status"]
            for delivery in snapshot["deliveries"]:
                response = delivery["response"]
                require(response["run_id"] == run_id and delivery["status"] == "leased")
                response_id = delivery["response_id"]
                require(owner.app.runtime.inspect_response(response_id).status.value == "leased")
                require(json.loads(bridge.ack(response_id, delivery["consumer_id"], delivery["lease_id"]))["ok"])
                durable = owner.app.runtime.inspect_response(response_id)
                require(durable.status.value == "delivered" and durable.sent_at is not None)
                report["ack_count"] += 1
                if response["kind"] == "final":
                    final_text = " ".join(item["text"] for item in response["items"]
                        if isinstance(item.get("text"), str))
                    report["final_acked"] = True
            if report["run_status"] in {"completed", "failed", "cancelled", "timed_out"}:
                if report["run_status"] != "completed" or report["final_acked"]:
                    break
            if report["run_status"] == "waiting_for_input":
                break
            time.sleep(0.1)
        require(guard.count == 1 and guard.status is not None and 200 <= guard.status < 300)
        require(report["run_status"] == "completed" and report["final_acked"])
        require(guard.finish_reason == "stop" and final_text and not owner._claims)
        # Only a bounded, known synthetic reply is eligible for the report.
        expected = "Android live check OK."
        report["reply_matches_synthetic_text"] = final_text.strip() == expected
        report["reply_preview"] = expected if final_text.strip() == expected else "[nonmatching reply omitted]"
        report["passed"] = final_text.strip() == expected
        report["stage"] = "completed" if report["passed"] else "reply_mismatch"
    except PreflightComplete:
        pass
    except BaseException as error:
        report["failure"] = "incomplete_or_contract_failed"
        report["error_type"] = (type(error).__name__ if type(error).__name__ in {
            "RuntimeError", "ValueError", "TypeError", "KeyError", "ImportError", "ModuleNotFoundError",
            "OSError", "PermissionError", "JSONDecodeError", "AttributeError"} else "other_exception")
    finally:
        cleanup = True
        if owned and bridge is not None:
            try:
                require(bridge._owner is not None and bridge._owner.root.is_relative_to(root))
                bridge.close()
                require(bridge._owner is None)
            except BaseException:
                cleanup = False
        if cleanup and bridge is not None and bridge._identity is not None:
            try:
                bridge.identity_lock()
                bridge._identity.close()
                bridge._identity = None
                bridge._identity_root = None
            except BaseException:
                cleanup = False
        if guard is not None:
            report.update(request_count=guard.count, blocked_attempts=guard.blocked,
                http_status=guard.status, http_success=guard.status is not None and 200 <= guard.status < 300,
                usage=guard.usage, finish_reason=guard.finish_reason)
            # Never restore an unrestricted transport while an owner might still run.
            if cleanup:
                guard.restore()
        if cleanup:
            logging.disable(previous_logging)
        report["credential_restored"] = os.environ.get(credential_name) == previous_key
        cleanup = cleanup and report["credential_restored"]
        # Keep only the report; discard synthetic harness journals and transcripts.
        if root_valid and cleanup:
            try:
                for child in root.iterdir():
                    require(child.resolve().parent == root and not child.is_symlink())
                    if child.name == "transport-state.json":
                        continue
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
            except BaseException:
                cleanup = False
        report["cleanup_confirmed"] = cleanup
        report["passed"] = report["passed"] and cleanup
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return json.dumps(report, ensure_ascii=True)


class PreflightComplete(Exception):
    """Internal control flow: preflight still executes owner cleanup in finally."""
