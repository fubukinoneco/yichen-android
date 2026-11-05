"""Android speech stays behind Beichen's original speech roles and gateway.

The native port is an inference/input/output port, not a second agent or a
system-cloud fallback. A captured microphone ticket is the only conversation
STT input; an ordinary audio attachment remains an ordinary file task.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import shutil
import threading
import time
from uuid import uuid4

from channel_call_queue import (
    ChannelCallCancelled, ChannelCallTimeout, ChannelQueueClosed, ChannelQueueFull,
)
from core.beichen_hub.contracts import (
    AttachmentLocator, AttachmentMediaType, AttachmentReference, OutputDeliveryModality, ResponseTextItem,
    new_attachment_id,
)
from core.beichen_hub.speech import SpeechServiceError
from core.beichen_hub.prompting.content_adapter import DefaultAttachmentMaterializer
from core.llm_core import ArtifactPolicy, MediaAsset, MediaSource, MediaSourceType, Operation
from core.llm_core.contracts import ChannelConfig, ErrorInfo
from core.llm_core.remote_call.base import ProviderAdapter, ProviderError, ProviderResult
from core.llm_core.remote_call.http_transport import _REQUEST_BUDGET


BUILTIN_SPEECH_CHANNEL_ID = "android_builtin_speech"
BUILTIN_SPEECH_MODELS = {"stt": "sensevoice_zh_int8", "tts": "vits_aishell3_zh_int8"}
_PREF_DEFAULTS = {"tts_enabled": False, "auto_play_replies": False,
                  "include_text_with_voice": True}


def builtin_speech_channel() -> ChannelConfig:
    return ChannelConfig(channel_id=BUILTIN_SPEECH_CHANNEL_ID, provider_id="local_speech",
        adapter="local_speech", channel_role="stt", enabled=True, auth_kind="none", max_concurrent=1,
        models=[{"model_id": BUILTIN_SPEECH_MODELS["stt"], "provider_model": "sensevoice_zh_int8",
                 "operations": ["speech_to_text"], "capabilities": ["audio_input"]},
                {"model_id": BUILTIN_SPEECH_MODELS["tts"], "provider_model": "vits_aishell3_zh_int8",
                 "operations": ["text_to_speech"], "capabilities": [],
                 "default_parameters": {"voice": "native-selected", "audio_format": "wav"}}],
        options={"android_bundled_speech": True, "num_threads": 1, "voice": "native-selected"})


def builtin_speech_projection(local_allowed: bool) -> dict:
    channel = builtin_speech_channel().model_dump(mode="json")
    channel["channel_role"] = "speech_to_text"
    channel["system_managed"] = True
    channel["native_web_search_enabled"] = False
    return {"channel": channel, "credential": None, "available": local_allowed,
            "unavailable_reason": None if local_allowed else "local_permission_required",
            "display_name": "Android bundled STT / TTS", "mobile_builtin": True}


class MobileSpeechError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _load_speech_preferences(path):
    if not path.exists():
        return dict(_PREF_DEFAULTS)
    try:
        if path.stat().st_size > 2048:
            raise ValueError
        value = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(value, dict) or set(value) != set(_PREF_DEFAULTS)
                or any(type(item) is not bool for item in value.values())):
            raise ValueError
        return value
    except Exception as error:
        raise MobileSpeechError("mobile.speech.preferences_invalid") from error


def _save_speech_preferences(path, value, authorize):
    if (not isinstance(value, dict) or set(value) != set(_PREF_DEFAULTS)
            or any(type(item) is not bool for item in value.values())):
        raise MobileSpeechError("mobile.speech.preference_invalid")
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        authorize()
        temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
        authorize()
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return dict(value)


def builtin_speech_status(port) -> dict:
    """Inspect packaged assets/JNI, not model authorization or inference readiness."""
    unavailable = {"runtime_available": False, "models": {}, "reason": "native_port_unavailable"}
    if port is None:
        return unavailable
    try:
        response = json.loads(str(port.healthJson()))
        data = response.get("data") if response.get("ok") is True else None
        if not isinstance(data, dict) or type(data.get("runtime_available")) is not bool:
            return unavailable
        models = data.get("models")
        if not isinstance(models, dict) or any(
                not isinstance(models.get(identifier), dict) or
                type(models[identifier].get("installed")) is not bool
                for identifier in BUILTIN_SPEECH_MODELS.values()):
            return unavailable
        return {"runtime_available": data["runtime_available"],
                "models": {identifier: {"installed": models[identifier]["installed"],
                           "available": models[identifier].get("available") is True}
                           for identifier in BUILTIN_SPEECH_MODELS.values()}}
    except Exception:
        return unavailable


def request_speech_settings(root: Path, formal_host, operation: str, payload: dict, *, speech_port=None) -> dict:
    """Authenticated preferences only; no inference owner is created or used."""
    if not isinstance(payload, dict):
        raise MobileSpeechError("mobile.speech.request_invalid")
    if formal_host is None:
        raise MobileSpeechError("mobile.speech.owner_unavailable")
    with formal_host.identity.authenticated_operation():
        def authorize():
            formal_host.governance.authorize(formal_host.scope, action="beichen.speech")

        authorize()
        resolved = Path(root).resolve()
        if resolved != formal_host.database.path.resolve().parent:
            raise MobileSpeechError("mobile.speech.settings_root_invalid")
        path = resolved / "speech_preferences.json"
        if operation == "status" and not payload:
            preferences = _load_speech_preferences(path)
            authorize()
        elif operation == "set_preferences" and set(payload) == set(_PREF_DEFAULTS):
            preferences = _save_speech_preferences(path, payload, authorize)
        else:
            raise MobileSpeechError("mobile.speech.action_invalid")
        builtin = builtin_speech_status(speech_port)
        authorize()
        return {"preferences": preferences, "builtin_models": builtin,
                "roles": {"status": "not_running", "reason": "model_owner_not_running"},
                "pending_synthesis": 0, "model_owner_running": False,
                "input_mode": "foreground_microphone_ticket", "ordinary_audio_files": "file_tasks",
                "voice_wake": "native_user_start_required", "automatic_fallback": False}


class MobileLocalSpeechAdapter(ProviderAdapter):
    """The original local speech operation contract, implemented through JNI."""
    provider_id = "local_speech"

    def __init__(self, channel, runtime, artifacts, *, port, shared_call_queue, authority_check=None, payload_cache=None):
        super().__init__(channel, runtime, artifacts)
        if channel != builtin_speech_channel():
            raise ValueError("mobile.speech.builtin_definition_invalid")
        self.port = port
        self.shared_call_queue = shared_call_queue
        self.authority_check = authority_check
        self.payload_cache = payload_cache
        self._closed = threading.Event()
        self._active = set()
        self._lock = threading.Lock()

    @staticmethod
    def _error(code, *, retryable=False):
        return ProviderError(ErrorInfo(code=code, module="LOCAL_SPEECH", message=code,
                                       retryable=retryable))

    def _authorize(self):
        if self._closed.is_set() or self.port is None:
            raise self._error("mobile.speech.native_port_unavailable")
        if self.authority_check is None:
            raise self._error("mobile.speech.local_authority_unavailable")
        try:
            self.authority_check()
        except Exception as error:
            raise self._error("mobile.speech.local_permission_required") from error

    def execute(self, request, progress=None, resume_state=None):
        del progress, resume_state
        self._authorize()
        if request.route.channel_id != BUILTIN_SPEECH_CHANNEL_ID:
            raise self._error("mobile.speech.route_invalid")
        if (request.operation == Operation.SPEECH_TO_TEXT
                and request.route.model_id == BUILTIN_SPEECH_MODELS["stt"]):
            if request.input.media is None:
                raise self._error("speech.audio_invalid")
            source = self.artifacts.choose_source(request.input.media, {MediaSourceType.LOCAL_PATH})
            payload = {"audio_path": source.value}
            target = None
        elif (request.operation == Operation.TEXT_TO_SPEECH
                and request.route.model_id == BUILTIN_SPEECH_MODELS["tts"]):
            text = request.input.text or ""
            if not text.strip() or len(text.strip()) > 4000 or request.parameters.audio_format != "wav":
                raise self._error("speech.synthesis_input_invalid")
            target = self.artifacts.artifact_dir / ("speech-" + uuid4().hex + ".wav")
            if target.exists():
                raise self._error("mobile.speech.output_already_exists")
            voice = request.parameters.voice or self.channel.options["voice"]
            payload = {"text": text.strip(), "voice": voice, "audio_path": str(target)}
        else:
            raise self._error("mobile.speech.operation_unsupported")
        budget = _REQUEST_BUDGET.get()
        deadline = None if budget is None else budget.deadline
        cancelled = lambda: self._closed.is_set() or (
            budget is not None and budget.cancellation_check is not None and budget.cancellation_check())
        call_id = uuid4().hex
        lease = None
        stop = threading.Event()
        monitor = None
        completed = False
        payload_binding = None
        try:
            ticket = self.shared_call_queue.enqueue(self.channel.channel_id, deadline=deadline)
            lease = self.shared_call_queue.acquire(ticket, cancellation_check=cancelled)
            self._authorize()
            if cancelled():
                raise self._error("speech.inference_cancelled")
            if deadline is not None and time.monotonic() >= deadline:
                raise self._error("speech.inference_timed_out", retryable=True)
            payload["identity_session"] = str(self.port.sessionToken())
            with self._lock:
                self._active.add(call_id)

            def watch():
                while not stop.wait(0.1):
                    if cancelled() or (deadline is not None and time.monotonic() >= deadline):
                        try:
                            self.port.cancel(call_id)
                        except Exception:
                            pass
                        return

            monitor = threading.Thread(target=watch, name="mobile-speech-cancellation", daemon=True)
            monitor.start()
            if target is not None:
                from mobile_speech_payloads import reserve_native_output
                payload_binding = reserve_native_output(self.payload_cache, request, target)
            response = json.loads(str(self.port.invokeJson(call_id, request.operation.value,
                json.dumps(payload, ensure_ascii=False, allow_nan=False))))
            self._authorize()
            if cancelled():
                raise self._error("speech.inference_cancelled")
            if deadline is not None and time.monotonic() >= deadline:
                raise self._error("speech.inference_timed_out", retryable=True)
            if not isinstance(response, dict) or response.get("ok") is not True:
                code = response.get("error_code") if isinstance(response, dict) else None
                raise self._error(code if isinstance(code, str) and len(code) < 160 else
                                  "mobile.speech.native_response_invalid")
            data = response.get("data")
            if not isinstance(data, dict):
                raise self._error("mobile.speech.native_response_invalid")
            if target is None:
                if not isinstance(data.get("text"), str):
                    raise self._error("speech.transcription_invalid")
                completed = True
                return ProviderResult(data={"text": data["text"].strip(), "language": "zh-CN",
                                            "model": BUILTIN_SPEECH_MODELS["stt"]})
            if data.get("audio_path") != str(target) or not target.is_file() or target.stat().st_size <= 44:
                raise self._error("speech.synthesis_output_invalid")
            self.artifacts.validate_local_path(str(target))
            from mobile_speech_payloads import commit_native_output
            payload_metadata = commit_native_output(self.payload_cache, payload_binding, target)
            if "voice_model_id" in data or "speaker_id" in data:
                native_model = data.get("voice_model_id")
                if (not isinstance(native_model, str) or not native_model or len(native_model) > 80
                        or type(data.get("speaker_id")) is not int or not 0 <= data["speaker_id"] < 1024
                        or not isinstance(data.get("model"), str) or not data["model"] or len(data["model"]) > 80):
                    raise self._error("mobile.speech.native_response_invalid")
            media = MediaAsset(media_type="audio", filename=target.name,
                sources=[MediaSource(kind=MediaSourceType.LOCAL_PATH, value=str(target),
                                     mime_type="audio/wav", temporary=False)],
                metadata={"provider": "android_sherpa_onnx", "model": data.get("model", BUILTIN_SPEECH_MODELS["tts"]),
                          "voice_model_id": data.get("voice_model_id"), "speaker_id": data.get("speaker_id"), **payload_metadata})
            completed = True
            return ProviderResult(artifacts=[media])
        except ChannelCallCancelled as error:
            raise self._error("speech.inference_cancelled") from error
        except ChannelCallTimeout as error:
            raise self._error("speech.inference_timed_out", retryable=True) from error
        except (ChannelQueueClosed, ChannelQueueFull) as error:
            raise self._error("mobile.speech.channel_queue_unavailable", retryable=True) from error
        except ProviderError:
            raise
        except Exception as error:
            raise self._error("mobile.speech.inference_failed") from error
        finally:
            stop.set()
            if monitor is not None:
                monitor.join(timeout=0.5)
            with self._lock:
                self._active.discard(call_id)
            # JNI decoding is not safely interruptible. Do not release the
            # shared physical-call slot until the native operation has returned.
            if lease is not None:
                lease.release()
            if target is not None and not completed:
                from mobile_speech_payloads import native_speech_idle
                if native_speech_idle(self.port, current=self._authorize):
                    target.unlink(missing_ok=True)

    def health(self):
        try:
            self._authorize()
            response = json.loads(str(self.port.healthJson()))
            if response.get("ok") is not True or not isinstance(response.get("data"), dict):
                raise ValueError
            native = response["data"]
            return {"provider_id": self.provider_id, "channel_id": self.channel.channel_id,
                    "status": native.get("status", "unavailable"), "runtime": "sherpa-onnx-jni",
                    "num_threads": 1, "models": native.get("models", {}),
                    "inference_running": native.get("inference_running", False),
                    "execution_state": native.get("execution_state", "unknown"),
                    "loaded_model": native.get("loaded_model")}
        except Exception:
            return {"provider_id": self.provider_id, "channel_id": self.channel.channel_id,
                    "status": "unavailable", "models": {model: {"available": False}
                                                          for model in BUILTIN_SPEECH_MODELS.values()}}

    def reconnect(self):
        self.close()
        self._closed.clear()

    def close(self):
        self._closed.set()
        with self._lock:
            active = tuple(self._active)
        for call_id in active:
            try:
                self.port.cancel(call_id)
            except Exception:
                pass


def install_mobile_speech_adapters(runtime, *, port, shared_call_queue, credential_checks=None):
    for identifier, adapter in tuple(runtime.manager._adapters.items()):
        if identifier != BUILTIN_SPEECH_CHANNEL_ID:
            continue
        if isinstance(adapter, MobileLocalSpeechAdapter):
            if adapter.shared_call_queue is not shared_call_queue or adapter.port is not port:
                raise ValueError("mobile.speech.owner_mismatch")
            continue
        channel = runtime.manager._channels[identifier]
        replacement = MobileLocalSpeechAdapter(channel, runtime.runtime_config, runtime.artifacts,
            port=port, shared_call_queue=shared_call_queue,
            authority_check=None if credential_checks is None else credential_checks.get(identifier),
            payload_cache=getattr(runtime, "_mobile_speech_payload_cache", None))
        adapter.close()
        runtime.manager._adapters[identifier] = replacement


class MobileSpeechCommands:
    def __init__(self, owner):
        self.owner = owner
        self._lock = threading.RLock()
        self._pending = {}
        self._transcribing = 0
        self._configuration_settled = getattr(owner, "_request_catalog_publication", lambda: None)
        self._ready = {}
        self._presented = set()
        self._output_modalities = {}
        self._executor = None
        self._closed = False
        self._prefs_path = owner.root / "speech_preferences.json"
        self._prefs = self._load_preferences()

    def _load_preferences(self):
        return _load_speech_preferences(self._prefs_path)

    def _authorize(self):
        owner = self.owner
        if (self._closed or not owner._started or not owner._configuration_active
                or owner.formal_host is None):
            raise MobileSpeechError("mobile.speech.owner_unavailable")
        owner.formal_host.governance.authorize(owner.formal_host.scope, action="beichen.speech")

    def request(self, action, payload):
        if not isinstance(payload, dict):
            raise MobileSpeechError("mobile.speech.request_invalid")
        with self.owner.formal_host.identity.authenticated_operation():
            self._authorize()
            if action == "status" and not payload:
                return self.status()
            if action == "set_preferences" and set(payload) == set(_PREF_DEFAULTS):
                with self._lock:
                    self._prefs = _save_speech_preferences(self._prefs_path, payload, self._authorize)
                return self.status()
            if action != "transcribe_microphone" or set(payload) != {"capture_ticket"}:
                raise MobileSpeechError("mobile.speech.action_invalid")
            ticket = payload["capture_ticket"]
            if not isinstance(ticket, str) or len(ticket) != 32 or any(ch not in "0123456789abcdef" for ch in ticket):
                raise MobileSpeechError("mobile.speech.capture_ticket_invalid")
        return self._transcribe_microphone(ticket)

    def _transcribe_microphone(self, ticket):
        port = self.owner.speech_port
        if port is None or not all(callable(getattr(port, method, None)) for method in (
                "consumeMicrophoneCaptureJson", "isMicrophoneCaptureCurrent", "releaseMicrophoneCapture")):
            raise MobileSpeechError("mobile.speech.native_port_unavailable")
        source = None
        with self._lock:
            if getattr(self.owner, "_configuration_pending", False):
                raise MobileSpeechError("mobile.channels.catalog_publication_pending")
            self._transcribing += 1
        try:
            with self.owner.formal_host.identity.authenticated_operation():
                self._authorize()
                response = json.loads(str(port.consumeMicrophoneCaptureJson(ticket)))
                data = response.get("data") if isinstance(response, dict) else None
                if (not isinstance(response, dict) or response.get("ok") is not True
                        or not isinstance(data, dict) or data.get("input_kind") != "microphone"
                        or not isinstance(data.get("audio_path"), str)):
                    raise MobileSpeechError("mobile.speech.capture_ticket_invalid")
                if not self._capture_current(port, ticket):
                    raise MobileSpeechError("mobile.speech.microphone_cancelled")
                candidate = Path(data["audio_path"]).resolve(strict=True)
                inbox = (self.owner.root / "uploads" / "microphone").resolve()
                if candidate.parent != inbox or candidate.suffix != ".wav" or not candidate.is_file():
                    raise MobileSpeechError("mobile.speech.capture_path_invalid")
                source = candidate
            text = self.owner.app.speech.transcribe_file(source, trusted_inside_data_root=True,
                cancellation_check=lambda: not self._capture_current(port, ticket))
            with self.owner.formal_host.identity.authenticated_operation():
                self._authorize()
                if not self._capture_current(port, ticket):
                    raise MobileSpeechError("mobile.speech.microphone_cancelled")
            return {"text": text, "input_kind": "microphone", "submitted": False,
                    "capture_ticket": ticket}
        finally:
            try:
                port.releaseMicrophoneCapture(ticket)
            finally:
                try:
                    if source is not None:
                        source.unlink(missing_ok=True)
                finally:
                    with self._lock:
                        self._transcribing -= 1
                    self._configuration_settled()

    def _capture_current(self, port, ticket):
        if self._closed or not self.owner._configuration_active:
            return False
        try:
            return bool(port.isMicrophoneCaptureCurrent(ticket))
        except Exception:
            return False

    def status(self):
        with self._lock:
            preferences = dict(self._prefs)
            pending = len(self._pending)
        return {"preferences": preferences, "roles": self.owner.app.speech.health(),
                "builtin_models": builtin_speech_status(self.owner.speech_port),
                "pending_synthesis": pending, "model_owner_running": bool(self.owner._started),
                "input_mode": "foreground_microphone_ticket",
                "ordinary_audio_files": "file_tasks", "voice_wake": "native_user_start_required",
                "automatic_fallback": False}

    def prepare_delivery(self, delivery):
        """Return one display DTO, or None while the original lease awaits TTS."""
        self._authorize()
        response = delivery.response
        identifier = str(response.response_id)
        text = "".join(item.text for item in response.items if isinstance(item, ResponseTextItem))
        original_audio = [item.attachment for item in response.items
            if getattr(getattr(item, "attachment", None), "media_type", None) == AttachmentMediaType.AUDIO]
        with self._lock:
            preferences = dict(self._prefs)
            current_auto_play = preferences["auto_play_replies"]
            prepared = delivery.prepared_delivery or self._ready.get(identifier)
            if prepared is None and (original_audio or preferences["tts_enabled"] and text.strip()):
                work = self._pending.get(identifier)
                if work is None:
                    if self._executor is None:
                        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="beichen-mobile-speech")
                    work = self._executor.submit(self._prepare_scoped_delivery, text, dict(preferences), original_audio,
                        identifier, getattr(response, "run_id", None), response)
                    self._pending[identifier] = work
                    work.add_done_callback(lambda completed: self._configuration_settled())
                if not work.done():
                    return None
                prepared = work.result()
                self._pending.pop(identifier, None)
                self._ready[identifier] = prepared
            if prepared is not None and delivery.prepared_delivery is None:
                self.owner.app.runtime.save_response_preparation(response.response_id,
                    consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
                    prepared_delivery=prepared)
            payload = delivery.model_dump(mode="json")
            if prepared is not None:
                payload["prepared_delivery"] = deepcopy(prepared)
                preferences = prepared.get("mobile_speech_preferences", preferences)
            attachments = [] if prepared is None else prepared.get("attachments", [])
            audio_ready = bool(attachments)
            # A prepared delivery from a prior process is not a fresh playback.
            fresh = identifier not in self._presented and delivery.prepared_delivery is None
            self._presented.add(identifier)
            payload["speech"] = {"status": "ready" if audio_ready else "failed" if prepared and prepared.get("speech_error") else "disabled",
                "attachments": deepcopy(attachments), "speech_error": None if prepared is None else prepared.get("speech_error"),
                "auto_play": bool(audio_ready and fresh and preferences["auto_play_replies"] and current_auto_play),
                "show_text": bool(not audio_ready or preferences["include_text_with_voice"]),
                "output_modality": "text_and_voice" if audio_ready and preferences["include_text_with_voice"] else
                                   "voice" if audio_ready else "text"}
            self._output_modalities[identifier] = OutputDeliveryModality(payload["speech"]["output_modality"])
            return {**payload, "response_id": identifier}

    def _prepare_scoped_delivery(self, text, preferences, original_audio, response_id, run_id, response):
        payloads = getattr(self.owner, "speech_payloads", None)
        if payloads is None:
            return self._prepare_audio_delivery(text, preferences, original_audio)
        from mobile_speech_payloads import trusted_synthesized_text
        requires_text = not original_audio or any(trusted_synthesized_text(self.owner, response, value) for value in original_audio)
        with payloads.preparing(text=text, run_id=run_id, response_id=response_id, requires_text=requires_text):
            return self._prepare_audio_delivery(text, preferences, original_audio)

    def _prepare_audio_delivery(self, text, preferences, original_audio):
        try:
            self._authorize()
            if original_audio:
                attachments = [self._materialize_audio(attachment) for attachment in original_audio]
                self._authorize()
                return {"attachments": attachments, "speech_error": None,
                        "mobile_speech_preferences": preferences}
            media = self.owner.app.speech.synthesize(text,
                cancellation_check=lambda: self._closed or not self.owner._configuration_active)
            self._authorize()
            binding = self.owner.app.model_role_settings.binding("tts")
            checks = None if self.owner.channel_projection is None else self.owner.channel_projection.credential_checks
            if binding is not None and checks is not None:
                checks[binding["channel_id"]]()
            artifacts = self.owner.app.llm_core_runtime.artifacts
            media = artifacts.materialize(media, ArtifactPolicy.DOWNLOAD)
            local = artifacts.choose_source(media, {MediaSourceType.LOCAL_PATH})
            attachment = attachment_from_media(media.model_copy(update={"sources": [local]}))
            return {"attachments": [attachment.model_dump(mode="json")], "speech_error": None,
                    "mobile_speech_preferences": preferences}
        except Exception as error:
            return {"attachments": [], "speech_error": error.code if isinstance(error, SpeechServiceError) else
                    "speech.playback_preparation_failed" if original_audio else "speech.synthesis_failed",
                    "mobile_speech_preferences": preferences}

    def _materialize_audio(self, attachment):
        # The PC response attachment materializer uses this same source adapter
        # and download policy. Keep the attachment identity, not a new message.
        artifacts = self.owner.app.llm_core_runtime.artifacts
        media = DefaultAttachmentMaterializer().materialize(attachment)
        media = media.model_copy(update={"sources": [source for source in media.sources if source.kind in {
            MediaSourceType.LOCAL_PATH, MediaSourceType.BASE64, MediaSourceType.URL}]})
        payloads = getattr(self.owner, "speech_payloads", None)
        if payloads is not None:
            media = payloads.materialize(media)
            source = artifacts.choose_source(media, {MediaSourceType.LOCAL_PATH})
            path = artifacts.validate_local_path(source.value)
            return attachment.model_copy(update={"size_bytes": path.stat().st_size,
                "locators": [AttachmentLocator(kind="local_path", value=str(path), temporary=False,
                    metadata={"source_attachment_id": str(attachment.attachment_id)})]}).model_dump(mode="json")
        media = artifacts.materialize(media, ArtifactPolicy.DOWNLOAD)
        source = artifacts.choose_source(media, {MediaSourceType.LOCAL_PATH})
        path = artifacts.validate_local_path(source.value)
        if path.stat().st_size > 64 * 1024 * 1024:
            raise MobileSpeechError("beichen.attachment_too_large")
        if path.parent.resolve() != artifacts.artifact_dir.resolve():
            target = artifacts.artifact_dir / ("speech-" + uuid4().hex + path.suffix)
            try:
                with path.open("rb") as incoming, target.open("xb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing, length=256 * 1024)
                self._authorize()
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            path = target
        return attachment.model_copy(update={"size_bytes": path.stat().st_size,
            "locators": [AttachmentLocator(kind="local_path", value=str(path), temporary=False,
                          metadata={"source_attachment_id": str(attachment.attachment_id)})]}).model_dump(mode="json")

    def output_modality(self, response_id):
        with self._lock:
            return self._output_modalities.get(str(response_id))

    def settled(self, response_id):
        with self._lock:
            self._ready.pop(str(response_id), None)
            self._presented.discard(str(response_id))
            self._output_modalities.pop(str(response_id), None)

    def pending_count(self):
        with self._lock:
            return len(self._pending)

    def close(self):
        with self._lock:
            self._closed = True
            for future in self._pending.values():
                future.cancel()
            if self._executor is not None:
                self._executor.shutdown(wait=False, cancel_futures=True)


def attachment_from_media(media: MediaAsset) -> AttachmentReference:
    if media.media_type != "audio":
        raise MobileSpeechError("speech.synthesis_output_invalid")
    locators = []
    size_bytes = None
    mime = None
    for source in media.sources:
        kind = {MediaSourceType.LOCAL_PATH: "local_path", MediaSourceType.BASE64: "base64",
                MediaSourceType.URL: "url", MediaSourceType.PROVIDER_FILE: "provider"}.get(source.kind)
        if kind is None:
            continue
        locator = {"kind": kind, "value": source.value, "temporary": source.temporary}
        if kind == "provider":
            locator["provider"] = source.provider
        if kind == "local_path":
            size_bytes = Path(source.value).stat().st_size
        mime = mime or source.mime_type
        locators.append(locator)
    if not locators:
        raise MobileSpeechError("speech.synthesis_output_unavailable")
    return AttachmentReference(attachment_id=new_attachment_id(), media_type="audio",
        filename=media.filename, mime_type=mime or "audio/wav", size_bytes=size_bytes,
        locators=locators, metadata=media.metadata)


def order_speech_page(page, claims, prepare):
    """Hold a response and all later evidence at its existing trace boundary."""
    items, deliveries = [], []
    previous = page["after"]
    for entry in page["items"]:
        identifier = entry.get("response_id")
        if identifier is not None:
            delivery = claims.get(identifier)
            if delivery is None:
                raise MobileSpeechError("mobile.speech.activity_claim_missing")
            projected = prepare(delivery)
            if projected is None:
                # Missing anchors have no trace position to consume. All prior
                # traced evidence is already drained, but following claims stay
                # blocked until this receipt can be presented in order.
                cursor = page["cursor"] if entry.get("anchor_missing") else previous
                return {**page, "items": items, "cursor": cursor, "more": True}, deliveries
            if projected.get("response_id") != identifier:
                raise MobileSpeechError("mobile.speech.activity_response_mismatch")
            deliveries.append(projected)
        items.append(entry)
        if "position" in entry:
            previous = entry["position"]
    return {**page, "items": items}, deliveries
