"""Explicit, fixed-input channel diagnostics, never Hub conversations or Tasks.

The Core connectivity request builder and both owners' real physical adapters
are reused. Diagnostics have their own short budget, share the catalog FIFO,
discard outputs, and cannot accept prompts, tools, URLs or credentials.
"""
from __future__ import annotations

import base64
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from uuid import uuid4

from mobile_channel_catalog import MobileChannelError, _core_definition
from mobile_speech import BUILTIN_SPEECH_CHANNEL_ID, builtin_speech_channel


PROBE_SECONDS = 20
PROBE_OUTPUT_TOKENS = 16
_PIXEL_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aF1sAAAAASUVORK5CYII="
_ROLE_OPERATIONS = {"chat": "chat", "vision": "chat", "embedding": "embedding",
                    "rerank": "rerank", "speech_to_text": "speech_to_text",
                    "text_to_speech": "text_to_speech", "stt": "speech_to_text", "tts": "text_to_speech"}


def _route(catalog, payload):
    if (not isinstance(payload, dict) or set(payload) != {"channel_id", "model_id", "expected_revision"}
            or any(not isinstance(payload[key], str) or not re.fullmatch(r"[!-~]{1,128}", payload[key])
                   for key in ("channel_id", "model_id"))):
        raise MobileChannelError("mobile.channels.probe_arguments_invalid")
    with catalog._authorized(), catalog.database.transaction(write=False) as db:
        state = catalog._state(db)
        catalog._revision(state, payload["expected_revision"])
        if payload["channel_id"] == BUILTIN_SPEECH_CHANNEL_ID:
            if catalog.owner != "beichen":
                raise MobileChannelError("mobile.channels.owner_mismatch")
            channel = builtin_speech_channel()
            generation = 0
        else:
            row = catalog._rows(db).get(payload["channel_id"])
            if row is None:
                raise MobileChannelError("mobile.channels.channel_not_found")
            draft, generation = row
            reason = catalog._availability(draft, generation, state)
            if reason is not None:
                raise MobileChannelError("mobile.channels." + reason)
            # Secret material exists only in this short-lived in-memory copy.
            definition = _core_definition(draft) if catalog.owner == "beichen" else draft.model_dump(mode="json")
            definition["api_key"] = catalog._secrets[draft.channel_id][1].get_secret_value() if draft.auth_kind == "bearer" else ""
            from core.llm_core.contracts import ChannelConfig as CoreChannel
            from core.yichen_llm_workbench.contracts import ChannelConfig as WorkbenchChannel
            channel = (CoreChannel if catalog.owner == "beichen" else WorkbenchChannel).model_validate(definition)
        model = next((item for item in channel.models if item.model_id == payload["model_id"]), None)
        if model is None:
            raise MobileChannelError("mobile.channels.model_not_found")
        operation = _ROLE_OPERATIONS.get(channel.channel_role)
        if channel.channel_id == BUILTIN_SPEECH_CHANNEL_ID:
            operation = next(iter(model.operations)).value
        if channel.channel_role == "vision" and "image_understanding" in model.operations:
            operation = "image_understanding"
        if operation not in model.operations:
            raise MobileChannelError("mobile.channels.probe_operation_unsupported")
        if catalog.owner == "workbench" and (operation not in {"chat", "embedding", "rerank"}
                or channel.channel_role == "vision"):
            # The frozen Workbench JobRequest requires host-issued media
            # bindings, and its physical provider has no STT/TTS execution.
            raise MobileChannelError("mobile.channels.probe_operation_unavailable")
        return channel, model, generation, operation


def _authorize(catalog, payload, generation):
    with catalog._authorized(), catalog.database.transaction(write=False) as db:
        state = catalog._state(db)
        catalog._revision(state, payload["expected_revision"])
        if payload["channel_id"] == BUILTIN_SPEECH_CHANNEL_ID:
            if catalog.owner != "beichen":
                raise MobileChannelError("mobile.channels.owner_mismatch")
        else:
            row = catalog._rows(db).get(payload["channel_id"])
            if row is None or row[1] != generation or catalog._availability(row[0], row[1], state):
                raise MobileChannelError("mobile.channels.probe_configuration_changed")
    return True


def _minimal_core_request(channel, model, operation):
    from core.llm_core.connectivity_test import ConnectivityTester
    from core.llm_core.contracts import ContentPart, MediaAsset, MediaSource, MediaSourceType, Operation

    request = ConnectivityTester._minimal_request(channel.channel_id, model.model_id, Operation(operation))
    if operation in {"chat", "image_understanding"}:
        request.parameters.max_tokens = PROBE_OUTPUT_TOKENS
        if channel.channel_role == "vision":
            request.input.messages[0].content.append(ContentPart(type="image", media=MediaAsset(
                media_type="image", filename="pixel.png", sources=[MediaSource(kind=MediaSourceType.BASE64,
                    value=_PIXEL_PNG, mime_type="image/png")])))
    if operation == "text_to_speech":
        request.input.text = "OK."
    return request


def _check_output(operation, output):
    data = output.get("data", {}) if isinstance(output, dict) else output.data
    artifacts = output.get("artifacts", []) if isinstance(output, dict) else output.artifacts
    if not isinstance(data, dict):
        raise MobileChannelError("mobile.channels.probe_response_invalid")
    provider = data.get("provider") if isinstance(data, dict) else None
    valid = isinstance(data, dict) and not data.get("error") and data.get("status") not in {
        "failed", "cancelled", "incomplete", "queued", "in_progress"}
    if isinstance(provider, dict) and provider.get("error"):
        valid = False
    if operation in {"chat", "image_understanding"}:
        valid = valid and any(isinstance(data.get(key), str) and data[key].strip() for key in ("text", "reasoning"))
    elif operation == "embedding":
        vectors = data.get("embeddings")
        valid = valid and isinstance(vectors, list) and len(vectors) == 1 and isinstance(vectors[0], list) and bool(vectors[0])
        if valid:
            valid = all(type(value) in (int, float) and math.isfinite(value) for value in vectors[0])
    elif operation == "rerank":
        rows = data.get("results")
        valid = valid and isinstance(rows, list) and bool(rows) and all(isinstance(row, dict) for row in rows)
    elif operation == "speech_to_text":
        # Silence may legitimately yield no words, but not a missing transcript.
        valid = valid and isinstance(data.get("text"), str)
    elif operation == "text_to_speech":
        valid = valid and bool(artifacts)
    if not valid:
        raise MobileChannelError("mobile.channels.probe_response_invalid")


def _core_probe(catalog, channel, model, operation, authorize, directory, speech_port):
    from core.llm_core.artifacts import ArtifactManager
    from core.llm_core.contracts import ChannelsConfig, RuntimeConfig
    from core.llm_core.llm_manager import LLMManager
    from core.llm_core.remote_call.http_transport import provider_request_timeout
    from mobile_channels import install_channel_queue
    from mobile_deepseek import install_mobile_deepseek_adapters
    from mobile_minimax import install_mobile_compatible_reasoning
    from mobile_openai_adapter import install_mobile_openai_adapters
    from mobile_ollama import install_mobile_ollama_adapters
    from mobile_speech import install_mobile_speech_adapters

    settings = RuntimeConfig(retry={"timeout_seconds": PROBE_SECONDS, "max_retries": 0,
        "max_reconnects": 0, "total_timeout_seconds": PROBE_SECONDS},
        media={"artifact_dir": str(directory / "artifacts"), "allowed_local_roots": [str(directory)]})
    artifacts = ArtifactManager(settings.media, base_dir=directory)
    manager = LLMManager(ChannelsConfig(channels=[channel]), settings, artifacts)
    runtime = SimpleNamespace(manager=manager, runtime_config=settings, artifacts=artifacts)
    try:
        checks = {channel.channel_id: authorize}
        install_mobile_speech_adapters(runtime, port=speech_port,
            shared_call_queue=catalog.call_queue, credential_checks=checks)
        install_mobile_deepseek_adapters(runtime)
        install_mobile_compatible_reasoning(runtime)
        install_mobile_openai_adapters(runtime)
        install_mobile_ollama_adapters(runtime)
        install_channel_queue(runtime, catalog.call_queue, credential_checks=checks)
        request = _minimal_core_request(channel, model, operation)
        if channel.channel_id == BUILTIN_SPEECH_CHANNEL_ID:
            from core.llm_core.contracts import MediaSource, MediaSourceType
            if operation == "speech_to_text":
                # The native inference port accepts an authorized local WAV,
                # not the remote connectivity helper's inline transport form.
                target = directory / "silence.wav"
                target.write_bytes(base64.b64decode(request.input.media.sources[0].value))
                request.input.media.sources = [MediaSource(kind=MediaSourceType.LOCAL_PATH,
                    value=str(target), mime_type="audio/wav")]
            else:
                request.parameters.audio_format = "wav"
        with provider_request_timeout(PROBE_SECONDS):
            _check_output(operation, manager.execute(request))
    finally:
        manager.close()


def _workbench_probe(catalog, channel, model, operation, authorize):
    from core.yichen_llm_workbench.contracts import JobRequest, Operation, RuntimeConfig
    from core.yichen_llm_workbench.providers import ProviderClient
    from mobile_deepseek import thinking_mode
    from mobile_openai_workbench import OpenAIWorkbenchWireMixin
    from workbench_provider import QueuedWorkbenchProvider

    class SettingsProbeProvider(OpenAIWorkbenchWireMixin, ProviderClient):
        def _parameters(self, selected_model, request):
            parameters = super()._parameters(selected_model, request)
            if operation != "chat":
                return parameters
            # Normal Tasks retain their own output policy. This diagnostic is
            # deliberately not a Task and only ever asks for a tiny response.
            key = ("num_predict" if channel.adapter == "ollama" and channel.options.get("api_variant", "native") == "native"
                   else "max_output_tokens" if channel.adapter == "openai" and channel.options.get("api_variant") == "responses"
                   else "max_tokens")
            parameters[key] = PROBE_OUTPUT_TOKENS
            if channel.adapter == "deepseek" and thinking_mode(channel) is not None:
                parameters["thinking"] = {"type": thinking_mode(channel)}
            return parameters

    settings = RuntimeConfig(request_timeout_seconds=PROBE_SECONDS, generation_read_timeout_seconds=PROBE_SECONDS,
        max_retries=0)
    provider = QueuedWorkbenchProvider(SettingsProbeProvider(channel, settings), queue=catalog.call_queue,
        channel=channel, runtime=settings, dispatch_authority_check=lambda _request: authorize())
    try:
        value = ({"messages": [{"role": "user", "content": "Reply with OK."}]} if operation == "chat" else
            {"texts": ["test"]} if operation == "embedding" else {"query": "test", "documents": ["test", "other"]})
        request = JobRequest(job_id="channel-test-" + uuid4().hex, step_id="connectivity",
            channel_id=channel.channel_id, model_id=model.model_id, operation=Operation(operation), input=value)
        _check_output(operation, provider.execute(request, model))
    finally:
        provider.close()


def test_model(catalog, payload, *, speech_port=None):
    """One explicit caller action; safe facts only, no automatic probe or retry."""
    channel, model, generation, operation = _route(catalog, payload)
    authorize = lambda: _authorize(catalog, payload, generation)
    result = {"owner": catalog.owner, "channel_id": channel.channel_id, "model_id": model.model_id,
        "catalog_revision": payload["expected_revision"], "operation": operation,
        "success": False, "error_code": None, "http_status": None}
    started = time.monotonic()
    try:
        if catalog.owner == "workbench":
            _workbench_probe(catalog, channel, model, operation, authorize)
        else:
            # No payloads or credentials enter the regular runtime/config tree.
            with TemporaryDirectory(prefix="channel-test-", dir=catalog.database.path.parent) as temporary:
                _core_probe(catalog, channel, model, operation, authorize, Path(temporary), speech_port)
        authorize()
        result["success"] = True
    except Exception as error:
        from core.llm_core.remote_call.base import ProviderError
        code = error.error.code if isinstance(error, ProviderError) else getattr(error, "code", None)
        result["error_code"] = code if isinstance(code, str) and re.fullmatch(
            r"(?:[A-Z][A-Z0-9_]*-[0-9]{3}|(?:llm|mobile)\.[a-z0-9_.-]{1,160})", code) else "mobile.channels.probe_failed"
        status = getattr(error, "status_code", None)
        if type(status) is int and 100 <= status <= 599:
            result["http_status"] = status
    result["duration_ms"] = round((time.monotonic() - started) * 1000)
    return result
