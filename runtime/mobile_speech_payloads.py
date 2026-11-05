"""Android speech caller adaptation on the ordinary attachment-cache lifecycle."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from core.beichen_hub.contracts import ToolExecutionRequest, ToolExecutionResult, canonical_json_hash
from core.llm_core import ArtifactPolicy, MediaSource, MediaSourceType

from mobile_media_payload_cache import scope_for_record


MAX_AUDIO_BYTES = 64 * 1024 * 1024
MAX_SYNTHESIS_RECEIPT_BYTES = 256 * 1024
_CONTEXT = ContextVar("android_speech_payload", default=None)
_AUDIO_SUFFIXES = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3", "audio/mp3": "mp3",
    "audio/ogg": "ogg", "audio/opus": "opus", "audio/mp4": "m4a", "audio/x-m4a": "m4a",
    "audio/aac": "aac", "audio/flac": "flac", "audio/x-flac": "flac"}
_AUDIO_NAME = re.compile(r"speech-[0-9a-f]{32}\.(?:wav|mp3|ogg|opus|m4a|aac|flac)")


def _text(value):
    return value.strip() if isinstance(value, str) else ""


class MobileSpeechPayloads:
    def __init__(self, owner):
        self.owner = owner

    @contextmanager
    def preparing(self, *, text, run_id, response_id=None, execution_id=None, requires_text=True):
        record = self.owner.app.runtime.get_run_record(str(run_id))
        value = {"run_id": str(run_id), "scope": scope_for_record(record), "text": _text(text),
            "lease": ("speech:" + str(response_id) if response_id is not None else "speech-run:" + str(run_id))
                if requires_text else "run:" + str(run_id)}
        if response_id is not None:
            value["response_id"] = str(response_id)
        if execution_id is not None:
            value["execution_id"] = str(execution_id)
        ticket = _CONTEXT.set((self, value))
        try:
            yield
        finally:
            _CONTEXT.reset(ticket)

    def current(self):
        value = _CONTEXT.get()
        return value[1] if value is not None and value[0] is self else None

    def checkpoint(self):
        owner = self.owner
        if not owner._configuration_active or owner._runtime_cleanup_unknown:
            raise RuntimeError("mobile.speech.payload_scope_changed")
        owner.formal_host.governance.authorize(owner.formal_host.scope, action="beichen.speech")

    def install(self):
        service = self.owner.app.speech
        original_invoke, original_synthesize = service._invoke, service.synthesize

        def invoke(request, *, role, cancellation_check):
            if role == "tts":
                metadata = dict(request.metadata)
                current = self.current()
                if current is not None:
                    metadata["android_speech_payload"] = dict(current)
                request = request.model_copy(update={"parameters": request.parameters.model_copy(update={
                    "artifact_policy": ArtifactPolicy.REFERENCE}), "metadata": metadata})
            return original_invoke(request, role=role, cancellation_check=cancellation_check)

        def synthesize(*arguments, **keywords):
            current = self.current()
            if current is None:
                raise RuntimeError("mobile.speech.payload_context_required")
            media = original_synthesize(*arguments, **keywords)
            return self.materialize(media, current)

        service._invoke, service.synthesize = invoke, synthesize
        core = self.owner.app.llm_core_runtime
        core._mobile_speech_payload_cache = self.owner.media_payload_cache
        from mobile_speech import MobileLocalSpeechAdapter
        for adapter in core.manager._adapters.values():
            if isinstance(adapter, MobileLocalSpeechAdapter):
                adapter.payload_cache = self.owner.media_payload_cache

    def materialize(self, media, current=None):
        current = current or self.current()
        if current is None:
            raise RuntimeError("mobile.speech.payload_context_required")
        artifacts, cache = self.owner.app.llm_core_runtime.artifacts, self.owner.media_payload_cache
        self.checkpoint()
        source = artifacts.choose_source(media, {MediaSourceType.LOCAL_PATH, MediaSourceType.BASE64, MediaSourceType.URL})
        folder = artifacts.artifact_dir.resolve()
        expected = self.owner.root / "artifacts"
        if folder != expected.resolve() or expected.is_symlink():
            raise RuntimeError("mobile.speech.payload_scope_changed")
        if source.kind == MediaSourceType.LOCAL_PATH:
            path = artifacts.validate_local_path(source.value)
            if path.stat().st_size > MAX_AUDIO_BYTES:
                raise RuntimeError("beichen.attachment_too_large")
            if path.parent == folder:
                # A prior file is not silently adopted just because its name fits.
                if _AUDIO_NAME.fullmatch(path.name) is None:
                    return media.model_copy(update={"sources": [source]})
                state = cache.inspect("artifacts/" + path.name)
                if state.get("expired") is True:
                    raise RuntimeError("mobile.chat_media.expired")
                if state.get("known") is not True:
                    return media.model_copy(update={"sources": [source]})
                digest, size = _measure(path)
                cache.reserve("artifacts/" + path.name, current["lease"], current["scope"], sha256=digest, size_bytes=size)
                cache.commit("artifacts/" + path.name, current["lease"])
                return media.model_copy(update={"sources": [source], "metadata": {**media.metadata,
                    "android_speech_cache_lease": current["lease"], "sha256": digest}})
        mime = (source.mime_type or "").split(";", 1)[0].lower()
        suffix = _AUDIO_SUFFIXES.get(mime)
        if suffix is None:
            raise RuntimeError("mobile.speech.audio_format_unsupported")
        name = "speech-" + uuid4().hex + "." + suffix
        relative, target = "artifacts/" + name, folder / name
        cache.reserve(relative, current["lease"], current["scope"])
        if source.kind == MediaSourceType.LOCAL_PATH:
            source_path = artifacts.validate_local_path(source.value)
            with source_path.open("rb") as incoming, _new_audio_file(folder, name) as outgoing:
                digest, size = _copy(incoming, outgoing, self.checkpoint)
        else:
            content, mime, _ = artifacts.read_bytes(media)
            self.checkpoint()
            if not 0 < len(content) <= MAX_AUDIO_BYTES:
                raise RuntimeError("beichen.attachment_too_large")
            with _new_audio_file(folder, name) as outgoing:
                outgoing.write(content); outgoing.flush(); os.fsync(outgoing.fileno())
            digest, size = hashlib.sha256(content).hexdigest(), len(content)
        # Failed preparation retains its writing lease until the same original
        # Run and physical-consumer guard can prove that it is no longer used.
        self.checkpoint()
        expected_digest = media.metadata.get("sha256")
        if expected_digest is not None and expected_digest != digest:
            raise RuntimeError("mobile.speech.source_integrity_failed")
        cache.commit(relative, current["lease"], sha256=digest, size_bytes=size)
        local = MediaSource(kind=MediaSourceType.LOCAL_PATH, value=str(target), mime_type=mime, temporary=False)
        return media.model_copy(update={"sources": [local], "metadata": {**media.metadata,
            "android_speech_cache_lease": current["lease"], "sha256": digest}})


@contextmanager
def _new_audio_file(folder, name):
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise RuntimeError("mobile.speech.payload_platform_unavailable")
    folder.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=descriptor)
        with os.fdopen(handle, "wb") as stream:
            yield stream
    finally:
        os.close(descriptor)


def _copy(incoming, outgoing, checkpoint=lambda: None):
    digest, size = hashlib.sha256(), 0
    while chunk := incoming.read(65536):
        checkpoint()
        size += len(chunk)
        if size > MAX_AUDIO_BYTES:
            raise RuntimeError("beichen.attachment_too_large")
        digest.update(chunk); outgoing.write(chunk)
    if size == 0:
        raise RuntimeError("mobile.speech.audio_invalid")
    outgoing.flush(); os.fsync(outgoing.fileno())
    return digest.hexdigest(), size


def _measure(path):
    size = path.stat().st_size
    if not 0 < size <= MAX_AUDIO_BYTES:
        raise RuntimeError("beichen.attachment_too_large")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return digest, size


def reserve_native_output(cache, request, target):
    if cache is None:
        return None
    current = request.metadata.get("android_speech_payload")
    if not isinstance(current, dict):
        # Non-Beichen LLM Core callers retain their original Task authority.
        return None
    relative = "artifacts/" + target.name
    cache.reserve(relative, current["lease"], current["scope"])
    return relative, current["lease"]


def commit_native_output(cache, binding, target):
    if binding is not None:
        digest, size = _measure(target)
        cache.commit(binding[0], binding[1], sha256=digest, size_bytes=size)
        return {"android_speech_cache_lease": binding[1], "sha256": digest}
    return {}


def native_speech_idle(port, *, current=None):
    if port is None:
        return False
    try:
        if current is not None:
            current()
        value = json.loads(str(port.healthJson()))
        data = value.get("data") if value.get("ok") is True else None
        return (isinstance(data, dict) and data.get("inference_running") is False
            and data.get("tts_user_worker_busy") is False)
    except Exception:
        return False


class _SpeechHandler:
    def __init__(self, owner, original):
        self.owner, self.original = owner, original

    def execute(self, arguments, context):
        text = str(arguments["text"]).strip()
        with self.owner.speech_payloads.preparing(text=text, run_id=context.run_id,
                execution_id=context.current_execution_id):
            result = self.original.execute(arguments, context)
        snapshot = {"text": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "run_id": str(context.run_id), "execution_id": str(context.current_execution_id)}
        return {**result, "_response_attachments": [{**value, "metadata": {**value.get("metadata", {}),
            "android_speech_text": snapshot}} for value in result.get("_response_attachments", [])]}


class MobileSpeechCapabilityProvider:
    provider_id = "beichen.speech"

    def __init__(self, owner):
        from core.beichen_hub.capabilities.speech import SpeechCapabilityProvider
        self.owner, self.original = owner, SpeechCapabilityProvider(owner.app.speech)

    def load(self):
        return tuple(replace(registration, handler=_SpeechHandler(self.owner, registration.handler))
            for registration in self.original.load())


def trusted_synthesized_text(owner, response, attachment):
    snapshot = attachment.metadata.get("android_speech_text")
    if (not isinstance(snapshot, dict) or set(snapshot) != {"text", "sha256", "run_id", "execution_id"}
            or snapshot.get("run_id") != str(response.run_id) or not 0 < len(_text(snapshot.get("text"))) <= 4000
            or snapshot["text"] != _text(snapshot["text"])
            or hashlib.sha256(snapshot["text"].encode("utf-8")).hexdigest() != snapshot.get("sha256")):
        return None
    try:
        repository = owner.app.runtime_state.tool_executions
        row = repository._database.read_one("""SELECT status, request_codec, request_payload, request_sha256,
            request_bytes, result_codec, result_payload, result_sha256, result_bytes FROM tool_executions
            WHERE execution_id=? AND request_bytes BETWEEN 1 AND ? AND result_bytes BETWEEN 1 AND ?
            AND length(request_payload)<=? AND length(result_payload)<=?""",
            (snapshot["execution_id"], *([MAX_SYNTHESIS_RECEIPT_BYTES] * 4)))
        if row is None or row["status"] != "completed":
            return None
        from mobile_response_outbox_integrity import VerifiedPayloadCodec
        codec = VerifiedPayloadCodec()
        def decode(prefix, contract):
            return contract.model_validate(codec.decode(codec=row[prefix + "_codec"],
                payload=bytes(row[prefix + "_payload"]), sha256=row[prefix + "_sha256"],
                uncompressed_bytes=row[prefix + "_bytes"]))
        request, result = decode("request", ToolExecutionRequest), decode("result", ToolExecutionResult)
        if (str(request.run_id) != str(response.run_id) or request.capability_id != "beichen.speech.synthesize"
                or request.llm_name != "beichen_speech_synthesize" or canonical_json_hash(request.arguments) != request.arguments_hash
                or str(request.execution_id) != snapshot["execution_id"] or _text(request.arguments.get("text")) != snapshot["text"]
                or result.status.value != "succeeded" or result.execution_id != request.execution_id
                or result.run_id != request.run_id or result.capability_id != request.capability_id
                or result.invocation_id != request.invocation_id or result.tool_call_id != request.tool_call_id
                or not any(value == attachment for value in result.response_attachments)):
            return None
        return snapshot["text"]
    except Exception:
        return None


def run_for_speech_lease(owner, lease):
    """Resolve original ownership; the shared attachment collector owns cleanup."""
    try:
        if lease.startswith("speech-run:"):
            return lease.removeprefix("speech-run:")
        if lease.startswith("speech:"):
            delivery = owner.app.runtime.inspect_response(lease.removeprefix("speech:"))
            if delivery.response is not None:
                return str(delivery.response.run_id)
    except Exception:
        pass
    return None
