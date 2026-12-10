"""Foreground Android recordings on the existing native chat and Core transport."""
from contextlib import contextmanager
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
from uuid import uuid4

from core.beichen_hub.contracts import AttachmentReference
from core.llm_core.contracts import ContentPart, ErrorInfo, MediaSourceType, Operation
from core.llm_core.remote_call.base import ProviderError


VOICE_SOURCE = "android_native_voice_message"
UNSUPPORTED = "mobile.speech.voice_message_route_unsupported"
UNAVAILABLE = "mobile.speech.voice_message_unavailable"
ROUTE_CHANGED = "mobile.speech.voice_message_route_changed"
_VOICE_MARKER = "android_native_voice_message_v1"
_RECORDING = re.compile(r"microphone-[0-9a-f]{32}\.wav")
_TOKEN = re.compile(r"[0-9a-f]{32}")
_SHA = re.compile(r"[0-9a-f]{64}")
_HEADER = struct.Struct("<4sI4s4sIHHIIHH4sI")
_MAX_BYTES = _HEADER.size + 60 * 16_000 * 2
_HISTORY = "[Previous voice message; audio not resent]"


def _error(code):
    return ProviderError(ErrorInfo(code=code, module="MSG", message=code))


def _read_wav(path):
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError(UNAVAILABLE)
        with path.open("rb") as file:
            wav = file.read(_MAX_BYTES + 1)
    except OSError:
        raise ValueError(UNAVAILABLE) from None
    size = len(wav) - _HEADER.size
    if (not 0 < size <= _MAX_BYTES - _HEADER.size or size % 2
            or _HEADER.unpack_from(wav) != (b"RIFF", len(wav) - 8, b"WAVE", b"fmt ",
                16, 1, 1, 16_000, 32_000, 2, 16, b"data", size)):
        raise ValueError("mobile.speech.audio_invalid")
    return wav


def voice_reference(attachment, root):
    """Only the typed, host-created reference can own a capture lease."""
    token = attachment.attachment_id.removeprefix("att_")
    metadata = attachment.metadata
    relative = "artifacts/speech-" + token + ".wav"
    if (not _TOKEN.fullmatch(token) or attachment.attachment_id != "att_" + token
            or attachment.media_type.value != "audio" or attachment.mime_type != "audio/wav"
            or type(attachment.size_bytes) is not int or not _HEADER.size < attachment.size_bytes <= _MAX_BYTES
            or set(metadata) != {"source", "sha256", "route"} or metadata["source"] != VOICE_SOURCE
            or not isinstance(metadata["sha256"], str) or not _SHA.fullmatch(metadata["sha256"])
            or not isinstance(metadata["route"], str) or not _SHA.fullmatch(metadata["route"])
            or len(attachment.locators) != 1 or attachment.locators[0].kind.value != "local_path"
            or attachment.locators[0].temporary or attachment.locators[0].value != str(root / relative)):
        raise ValueError(UNAVAILABLE)
    return {"path": relative, "token": token, "sha256": metadata["sha256"], "size_bytes": attachment.size_bytes}


class _VoiceMaterializer:
    def __init__(self, delegate, root):
        self.delegate, self.root = delegate, root

    def materialize(self, attachment):
        media = self.delegate.materialize(attachment)
        if attachment.metadata.get("source") != VOICE_SOURCE:
            return media
        reference = voice_reference(attachment, self.root)
        return media.model_copy(update={"metadata": {**media.metadata, _VOICE_MARKER: {
            **reference, "route": attachment.metadata["route"],
        }}})


def _route_key(adapter, model_id):
    model = next((item for item in adapter.channel.models if item.model_id == model_id), None)
    if model is None or Operation.CHAT not in model.operations:
        raise ValueError(UNSUPPORTED)
    return hashlib.sha256(json.dumps([adapter.channel.channel_id, adapter.channel.provider_id,
        adapter.channel.adapter, adapter.channel.base_url, adapter.api_variant, model_id,
        model.provider_model], separators=(",", ":")).encode()).hexdigest()


class NativeVoiceMessages:
    def __init__(self, owner):
        self.owner = owner
        content = owner.app.prompt_manager.content_adapter
        content._materializer = _VoiceMaterializer(content._materializer, owner.root)
        owner.app.llm_core_runtime._mobile_voice_messages = self

    @contextmanager
    def capture(self, ticket, session_id):
        owner = self.owner
        port, cache = owner.speech_port, owner.media_payload_cache
        if not isinstance(ticket, str) or not _TOKEN.fullmatch(ticket):
            raise ValueError("mobile.speech.capture_ticket_invalid")
        if port is None or cache is None or owner.speech_commands is None:
            raise ValueError("mobile.speech.native_port_unavailable")
        try:
            owner.require_beichen_route()
            owner.speech_commands._authorize()
            manager = owner.app.llm_core_runtime.manager
            binding = owner.app.personality_model.snapshot().binding
            adapter = voice_wire_adapter(manager._adapters.get(binding.channel_id)) if binding is not None else None
            if not _supports_voice(adapter):
                raise ValueError(UNSUPPORTED)
            route = _route_key(adapter, binding.model_id)
            result = json.loads(str(port.consumeVoiceMessageCaptureJson(ticket)))
            data = result.get("data") if isinstance(result, dict) and result.get("ok") is True else None
            if not isinstance(data, dict) or data.get("input_kind") != "microphone" or not isinstance(data.get("audio_path"), str):
                raise ValueError("mobile.speech.capture_ticket_invalid")
            path = Path(data["audio_path"])
            if (path.parent != owner.root / "uploads" / "microphone" or not _RECORDING.fullmatch(path.name)
                    or path.parent.resolve() != path.parent):
                raise ValueError("mobile.speech.capture_path_invalid")
            wav = _read_wav(path)
            token, digest = uuid4().hex, hashlib.sha256(wav).hexdigest()
            name = "speech-" + token + ".wav"
            relative, lease = "artifacts/" + name, "prepared:" + token
            cache.reserve(relative, lease, "local:" + session_id)
            try:
                from mobile_speech_payloads import _new_audio_file
                with _new_audio_file(owner.root / "artifacts", name) as file:
                    file.write(wav)
                    file.flush()
                    os.fsync(file.fileno())
                cache.commit(relative, lease, sha256=digest, size_bytes=len(wav))
                owner.speech_commands._authorize()
                if not port.isMicrophoneCaptureCurrent(ticket):
                    raise ValueError("mobile.speech.microphone_cancelled")
                yield AttachmentReference.model_validate({"attachment_id": "att_" + token, "media_type": "audio",
                    "filename": "voice.wav", "mime_type": "audio/wav", "size_bytes": len(wav),
                    "locators": [{"kind": "local_path", "value": str(owner.root / relative)}],
                    "metadata": {"source": VOICE_SOURCE, "sha256": digest, "route": route}})
            except BaseException:
                try:
                    (owner.root / relative).unlink(missing_ok=True)
                    cache.command("release", lease=lease)
                except Exception:
                    pass
                raise
        finally:
            port.releaseMicrophoneCapture(ticket)

    def admitted(self, run_id):
        from core.beichen_hub.run_repository import is_native_default_run
        from mobile_cold_start import _record_scope

        owner = self.owner
        if not owner._configuration_active:
            raise _error(UNAVAILABLE)
        record = owner.app.runtime.get_run_record(run_id)
        if not is_native_default_run(record):
            return {}
        with owner.formal_host.identity.authenticated_operation():
            owner.speech_commands._authorize()
            _record_scope(owner.formal_host, record)
        approved = {}
        for event in (record.root_event, *record.interaction_events):
            if event.source.adapter != "native_frontend" or event.source.instance_id != "native-default":
                continue
            for part in getattr(event.payload, "content", ()):
                attachment = getattr(part, "attachment", None)
                if attachment is not None and attachment.metadata.get("source") == VOICE_SOURCE:
                    reference = voice_reference(attachment, owner.root)
                    approved[attachment.attachment_id] = (reference, attachment)
        return approved


def _mark(part):
    return part.media.metadata.get(_VOICE_MARKER) if part.type == "audio" and part.media is not None else None


def _project(runtime, manager, request, *, validation):
    messages = request.input.messages or []
    if request.operation != Operation.CHAT or not any(_mark(part) is not None
            for message in messages for part in message.content):
        return request
    owner = getattr(runtime, "_mobile_voice_messages", None)
    run_id = request.metadata.get("beichen_run_id")
    approved = owner.admitted(run_id) if owner is not None and run_id and run_id == request.trace_id else {}
    adapter = voice_wire_adapter(manager._adapters.get(request.route.channel_id))
    projected = []
    for message in messages:
        content = []
        for part in message.content:
            marker = _mark(part)
            if marker is None:
                content.append(part)
                continue
            reference = approved.get(part.media.asset_id) if message.role == "user" else None
            if reference is None:
                content.append(ContentPart(type="text", text=_HISTORY))
                continue
            details, attachment = reference
            if (marker != {**details, "route": attachment.metadata["route"]} or len(part.media.sources) != 1
                    or part.media.sources[0].kind != MediaSourceType.LOCAL_PATH
                    or part.media.sources[0].value != attachment.locators[0].value
                    or part.media.sources[0].mime_type != "audio/wav"):
                raise _error(UNAVAILABLE)
            if not _supports_voice(adapter):
                raise _error(UNSUPPORTED)
            if marker["route"] != _route_key(adapter, request.route.model_id):
                raise _error(ROUTE_CHANGED)
            if validation:
                # Only this authenticated part bypasses the generic model label gate.
                # The original request still has its real audio part at dispatch.
                try:
                    manager.artifacts.choose_source(part.media, {MediaSourceType.LOCAL_PATH})
                except RuntimeError:
                    raise _error(UNAVAILABLE) from None
                content.append(ContentPart(type="text", text="[Native voice message]"))
            else:
                content.append(part)
        projected.append(message.model_copy(update={"content": content}))
    return request.model_copy(update={"input": request.input.model_copy(update={"messages": projected})})


def project_voice_preview(runtime, manager, request):
    projected = _project(runtime, manager, request, validation=False)
    has_voice = any(_mark(part) is not None for message in projected.input.messages or [] for part in message.content)
    return projected, has_voice


def provider_voice_adjustment(messages):
    """Audio consumes media tokens, not text tokens for its transport encoding."""
    adjustment = 0
    for message in messages:
        if message.get("role") != "user" or not isinstance(message.get("content"), list):
            continue
        for part in message["content"]:
            if not isinstance(part, dict) or part.get("type") != "input_audio":
                continue
            audio = part.get("input_audio")
            if isinstance(audio, dict) and audio.get("format") == "wav":
                encoded = audio.get("data")
            else:
                url = part.get("audio_url")
                encoded = url.removeprefix("data:audio/wav;base64,") if isinstance(url, str) and url.startswith(
                    "data:audio/wav;base64,") else None
            if not isinstance(encoded, str) or len(encoded) % 4 or not 0 < len(encoded) <= 4 * math.ceil(_MAX_BYTES / 3):
                continue
            wav_size = len(encoded) // 4 * 3 - encoded[-2:].count("=")
            duration = max(0, wav_size - _HEADER.size) / 32_000
            # Conservative local reserve, not the provider's actual tokenizer.
            adjustment += 3 * (256 + math.ceil(25 * duration)) - len(encoded)
    return adjustment


class NativeVoiceChatWire:
    def execute(self, request, progress=None, resume_state=None):
        try:
            return super().execute(request, progress, resume_state)
        except ProviderError as error:
            if error.status_code is None or not any(_mark(part) is not None for message in request.input.messages or []
                    for part in message.content):
                raise
            # A remote error body may echo the submitted audio. Retain retry and
            # HTTP status semantics without persisting any provider-supplied text.
            safe = error.error.model_copy(update={"message": "The chat provider rejected the voice request.",
                "details": {"http_status": error.status_code}})
            raise ProviderError(safe, status_code=error.status_code, retry_after=error.retry_after) from None

    def _chat_completions_content(self, parts):
        if not any(_mark(part) is not None for part in parts):
            return super()._chat_completions_content(parts)
        result = []
        for part in parts:
            if _mark(part) is not None:
                result.append({"type": "input_audio", "input_audio": {"data": _encoded_wav(self, part), "format": "wav"}})
            elif part.type == "text":
                result.append({"type": "text", "text": part.text})
            else:
                result.extend(super()._chat_completions_content([part]))
        return result


def _encoded_wav(adapter, part):
    marker = _mark(part)
    if getattr(adapter, "_mobile_voice_preview", False):
        size = marker["size_bytes"]
        padding = (3 - size % 3) % 3
        return "A" * (4 * math.ceil(size / 3) - padding) + "=" * padding
    try:
        source = adapter.artifacts.choose_source(part.media, {MediaSourceType.LOCAL_PATH})
        wav = _read_wav(Path(source.value))
    except (ValueError, RuntimeError):
        raise _error(UNAVAILABLE) from None
    if len(wav) != marker["size_bytes"] or hashlib.sha256(wav).hexdigest() != marker["sha256"]:
        raise _error(UNAVAILABLE)
    return base64.b64encode(wav).decode("ascii")


def _supports_voice(adapter):
    return isinstance(adapter, NativeVoiceChatWire) and (adapter.api_variant == "openai_chat_completions"
        or adapter.channel.adapter == "volcengine" and adapter.api_variant == "responses")


def voice_wire_adapter(adapter):
    from mobile_channels import _QueuedWebSocketSpeechAdapter
    return adapter.delegate if isinstance(adapter, _QueuedWebSocketSpeechAdapter) else adapter


def install_native_voice_runtime(runtime):
    from core.llm_core.remote_call.providers.volcengine.adapter import VolcengineAdapter

    class AndroidArkVoiceAdapter(NativeVoiceChatWire, VolcengineAdapter):
        def _response_part(self, part):
            if _mark(part) is None:
                return super()._response_part(part)
            return {"type": "input_audio", "audio_url": "data:audio/wav;base64," + _encoded_wav(self, part)}

    manager = runtime.manager
    for identifier, adapter in tuple(manager._adapters.items()):
        if type(adapter) is VolcengineAdapter and adapter.api_variant in {"responses", "openai_chat_completions"}:
            replacement = object.__new__(AndroidArkVoiceAdapter)
            replacement.__dict__.update(adapter.__dict__)
            manager._adapters[identifier] = replacement

    validate, execute, stream = manager.validate, manager.execute, manager.stream
    manager.validate = lambda request: validate(_project(runtime, manager, request, validation=True))
    manager.execute = lambda request, *args, **kwargs: execute(
        _project(runtime, manager, request, validation=False), *args, **kwargs)
    manager.stream = lambda request: stream(_project(runtime, manager, request, validation=False))
