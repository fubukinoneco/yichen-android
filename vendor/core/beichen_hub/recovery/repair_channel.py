from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import threading
import time
import unicodedata
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import ValidationError

from core.llm_core.config_store import ConfigStore, ConfigStoreError
from core.llm_core.contracts import (
    ChannelConfig,
    ChannelsConfig,
    EventType,
    LLMRequest,
    OFFICIAL_OPENAI_BASE_URL,
    Operation,
)
from core.llm_core.runtime import LLMCoreRuntime

from ..sidecar_protocol import SidecarRequest, SidecarResponder


REPAIR_CHANNEL_CONTROL_CONTRACT = "beichen.repair-channel-control.v1"
REPAIR_CHANNEL_CONTROL_OPERATION = "system.repair_channel_control"

_CONTROL_FRAME_LIMIT = 16 * 1024
_MESSAGE_LIMIT = 64 * 1024
_GUIDANCE_DEADLINE_SECONDS = 150.0
_AUTOMATIC_GUIDANCE_DEADLINE_SECONDS = 30.0
_GUIDANCE_TEXT_LIMIT = 64 * 1024
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SAFE_CODE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")
_SUPPORTED_CHAT_ADAPTERS = frozenset(
    {"deepseek", "glm", "ollama", "openai", "qwen", "volcengine"}
)


class RepairChannelError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class RepairChannelService:
    """Isolated, text-only LLM channel for a verified repair generation."""

    def __init__(
        self,
        *,
        repair_root: Path,
        resource_root: Path,
        incident_id: str,
    ) -> None:
        if _SAFE_ID.fullmatch(incident_id) is None:
            raise ValueError("incident_id is invalid")
        self._repair_root = repair_root
        self._resource_root = resource_root
        self._incident_id = incident_id
        self._source_config_dir = resource_root / "core" / "llm_core" / "config"
        self._config_dir = repair_root / "repair-runtime" / "llm_core"
        self._state_lock = threading.RLock()
        self._operation_lock = threading.Lock()
        self._automatic_lock = threading.Lock()
        self._automatic_cancel = threading.Event()
        self._automatic_thread: threading.Thread | None = None
        self._started = False
        self._runtime: LLMCoreRuntime | None = None
        self._initialization_code: str | None = None

    def start(self) -> None:
        with self._operation_lock:
            with self._state_lock:
                if self._started:
                    return
                self._started = True
            try:
                runtime = self._construct_runtime(reset_invalid=True)
            except BaseException:
                with self._state_lock:
                    self._initialization_code = (
                        "beichen.repair_channel_initialize_failed"
                    )
                return
            with self._state_lock:
                self._runtime = runtime
                self._initialization_code = None
            self._schedule_automatic_guidance()

    def stop(self) -> None:
        self._automatic_cancel.set()
        with self._operation_lock:
            with self._state_lock:
                self._started = False
                runtime = self._runtime
                self._runtime = None
            if runtime is not None:
                try:
                    runtime.stop()
                except BaseException:
                    pass

    def control(self, payload: Mapping[str, object]) -> dict[str, object]:
        with self._operation_lock:
            command = self._parse_control(payload)
            if command == "catalog":
                return self._catalog()
            self._save_channel(payload["channel"])
            self._schedule_automatic_guidance()
            result = self._catalog()
            result["saved"] = True
            return result

    def handle(
        self,
        request: SidecarRequest,
        responder: SidecarResponder,
        cancelled: threading.Event,
    ) -> None:
        if request.operation != "conversation.send":
            responder.fail("beichen.repair_mode_restricted", retryable=False)
            return
        # A human repair conversation always takes precedence over the optional
        # one-shot incident note.
        self._automatic_cancel.set()
        with self._operation_lock:
            try:
                self._send_guidance(request, responder, cancelled)
            except RepairChannelError as exc:
                responder.fail(exc.code, retryable=exc.retryable)
            except BaseException:
                responder.fail(
                    "beichen.repair_guidance_unavailable",
                    retryable=True,
                )

    def _construct_runtime(self, *, reset_invalid: bool) -> LLMCoreRuntime:
        self._require_owned_repair_container()
        if not self._config_dir.exists():
            self._replace_with_clean_config()
        else:
            try:
                self._require_owned_repair_root()
            except RepairChannelError:
                if not reset_invalid:
                    raise
                self._replace_with_clean_config()
        try:
            return self._start_runtime_attempt()
        except BaseException as first_error:
            if not reset_invalid:
                raise
            try:
                self._replace_with_clean_config()
                return self._start_runtime_attempt()
            except BaseException as retry_error:
                raise retry_error from first_error

    def _start_runtime_attempt(self) -> LLMCoreRuntime:
        runtime: LLMCoreRuntime | None = None
        try:
            runtime = LLMCoreRuntime(self._config_dir)
            runtime.start()
            return runtime
        except BaseException:
            if runtime is not None:
                with suppress(BaseException):
                    runtime.stop()
            raise

    def _replace_with_clean_config(self) -> None:
        self._require_owned_repair_container()
        if (
            not self._source_config_dir.is_dir()
            or self._source_config_dir.is_symlink()
        ):
            raise RepairChannelError("beichen.repair_channel_resources_invalid")
        parent = self._config_dir.parent
        if parent.exists() and (not parent.is_dir() or parent.is_symlink()):
            raise RepairChannelError("beichen.repair_channel_root_invalid")
        parent.mkdir(parents=True, exist_ok=True)
        if parent.is_symlink():
            raise RepairChannelError("beichen.repair_channel_root_invalid")
        temporary = parent / f".{self._config_dir.name}.{uuid4().hex}.tmp"
        try:
            shutil.copytree(self._source_config_dir, temporary)
            self._write_json_atomically(
                temporary / "debug.json",
                {
                    "schema_version": "1.0",
                    "level": "ERROR",
                    "console": False,
                    "jsonl_path": None,
                    "include_prompt_content": False,
                },
            )
            runtime_path = temporary / "runtime.json"
            runtime_payload = json.loads(runtime_path.read_text(encoding="utf-8"))
            if not isinstance(runtime_payload, dict):
                raise RepairChannelError("beichen.repair_channel_resources_invalid")
            runtime_payload["worker_threads"] = 1
            runtime_payload["input_queue_size"] = 4
            runtime_payload["output_queue_size"] = 0
            self._bind_runtime_paths_to_repair_root(runtime_payload)
            self._write_json_atomically(runtime_path, runtime_payload)
            channels_path = temporary / "channels.json"
            channels_payload = json.loads(channels_path.read_text(encoding="utf-8"))
            channels = (
                channels_payload.get("channels")
                if isinstance(channels_payload, dict)
                else None
            )
            if not isinstance(channels, list) or not all(
                isinstance(channel, dict) for channel in channels
            ):
                raise RepairChannelError("beichen.repair_channel_resources_invalid")
            for channel in channels:
                channel["enabled"] = False
                channel["api_key"] = ""
                channel["credential_ref"] = ""
                channel["headers"] = {}
            self._write_json_atomically(channels_path, channels_payload)
            # Validation occurs before the previous isolated config is discarded.
            ConfigStore(temporary).load_all()
            if self._config_dir.exists():
                if self._config_dir.is_symlink():
                    raise RepairChannelError("beichen.repair_channel_root_invalid")
                if self._config_dir.is_dir():
                    shutil.rmtree(self._config_dir)
                elif self._config_dir.is_file():
                    self._config_dir.unlink()
                else:
                    raise RepairChannelError("beichen.repair_channel_root_invalid")
            os.replace(temporary, self._config_dir)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)

    def _require_owned_repair_root(self) -> None:
        self._require_owned_repair_container()
        expected_config = (
            self._repair_root.resolve() / "repair-runtime" / "llm_core"
        )
        if self._config_dir.exists() and (
            not self._config_dir.is_dir()
            or self._config_dir.is_symlink()
            or self._config_dir.resolve() != expected_config
        ):
            raise RepairChannelError("beichen.repair_channel_root_invalid")
        for name in ("channels.json", "debug.json", "runtime.json"):
            path = self._config_dir / name
            if path.exists() and (
                path.is_symlink()
                or not path.is_file()
                or path.resolve().parent != expected_config
            ):
                raise RepairChannelError("beichen.repair_channel_root_invalid")
        runtime_path = self._config_dir / "runtime.json"
        if runtime_path.is_file():
            try:
                runtime_payload = json.loads(runtime_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError) as exc:
                raise RepairChannelError(
                    "beichen.repair_channel_resources_invalid"
                ) from exc
            self._require_runtime_paths_in_repair_root(runtime_payload)

    def _bind_runtime_paths_to_repair_root(
        self,
        runtime_payload: dict[str, object],
    ) -> None:
        media = runtime_payload.get("media")
        if not isinstance(media, dict):
            raise RepairChannelError("beichen.repair_channel_resources_invalid")
        snapshot, uploads, artifacts = self._expected_runtime_paths()
        runtime_payload["recovery_snapshot_path"] = str(snapshot)
        media["allowed_local_roots"] = [str(uploads), str(artifacts)]
        media["artifact_dir"] = str(artifacts)

    def _require_runtime_paths_in_repair_root(
        self,
        runtime_payload: object,
    ) -> None:
        if not isinstance(runtime_payload, dict):
            raise RepairChannelError("beichen.repair_channel_resources_invalid")
        media = runtime_payload.get("media")
        if not isinstance(media, dict):
            raise RepairChannelError("beichen.repair_channel_resources_invalid")
        snapshot, uploads, artifacts = self._expected_runtime_paths()
        allowed_roots = media.get("allowed_local_roots")
        configured_paths = (
            (runtime_payload.get("recovery_snapshot_path"), snapshot),
            (media.get("artifact_dir"), artifacts),
        )
        if not isinstance(allowed_roots, list) or len(allowed_roots) != 2:
            raise RepairChannelError("beichen.repair_channel_root_invalid")
        configured_paths += tuple(zip(allowed_roots, (uploads, artifacts)))
        for raw_path, expected in configured_paths:
            if not isinstance(raw_path, str):
                raise RepairChannelError("beichen.repair_channel_root_invalid")
            configured_path = Path(raw_path)
            if not configured_path.is_absolute():
                raise RepairChannelError("beichen.repair_channel_root_invalid")
            try:
                resolved_path = configured_path.resolve(strict=False)
            except (OSError, RuntimeError, ValueError) as exc:
                raise RepairChannelError(
                    "beichen.repair_channel_root_invalid"
                ) from exc
            if resolved_path != expected:
                raise RepairChannelError("beichen.repair_channel_root_invalid")

    def _expected_runtime_paths(self) -> tuple[Path, Path, Path]:
        root = self._repair_root.resolve()
        return (
            root / "runtime_state" / "repair_llm_recovery.json",
            root / "uploads",
            root / "artifacts",
        )

    def _require_owned_repair_container(self) -> None:
        if (
            not self._repair_root.is_absolute()
            or not self._repair_root.is_dir()
            or self._repair_root.is_symlink()
        ):
            raise RepairChannelError("beichen.repair_channel_root_invalid")
        resolved_root = self._repair_root.resolve()
        resolved_parent = self._config_dir.parent.resolve(strict=False)
        expected_parent = resolved_root / "repair-runtime"
        expected_config = expected_parent / "llm_core"
        if resolved_parent != expected_parent:
            raise RepairChannelError("beichen.repair_channel_root_invalid")
        if self._config_dir.exists() and (
            self._config_dir.is_symlink()
            or not self._config_dir.is_dir()
            or self._config_dir.resolve() != expected_config
        ):
            raise RepairChannelError("beichen.repair_channel_root_invalid")

    def _parse_control(self, payload: Mapping[str, object]) -> str:
        try:
            encoded = json.dumps(
                payload,
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise RepairChannelError("beichen.repair_channel_request_invalid") from exc
        if len(encoded) > _CONTROL_FRAME_LIMIT:
            raise RepairChannelError("beichen.repair_channel_request_invalid")
        if payload.get("contract") != REPAIR_CHANNEL_CONTROL_CONTRACT:
            raise RepairChannelError("beichen.repair_channel_request_invalid")
        command = payload.get("command")
        if command == "catalog" and set(payload) == {"contract", "command"}:
            return command
        if command == "save" and set(payload) == {
            "contract",
            "command",
            "channel",
        }:
            return command
        raise RepairChannelError("beichen.repair_channel_request_invalid")

    def _save_channel(self, raw_channel: object) -> None:
        channel_input = self._validate_channel_input(raw_channel)
        self._require_owned_repair_root()
        runtime = self._require_runtime(allow_reinitialize=True)
        source_config = self._load_source_config()
        templates = {
            channel.channel_id: channel for channel in self._chat_templates(source_config)
        }
        template = templates.get(channel_input["template_id"])
        if template is None:
            raise RepairChannelError("beichen.repair_channel_template_invalid")
        config_store = runtime.config_store
        try:
            previous = config_store.load_channels()
        except (OSError, ValueError, ConfigStoreError):
            try:
                runtime.stop()
                runtime = self._construct_runtime(reset_invalid=True)
                config_store = runtime.config_store
                previous = config_store.load_channels()
            except BaseException as exc:
                with self._state_lock:
                    self._runtime = None
                    self._initialization_code = (
                        "beichen.repair_channel_initialize_failed"
                    )
                raise RepairChannelError(
                    "beichen.repair_channel_initialize_failed",
                    retryable=True,
                ) from exc
            with self._state_lock:
                self._runtime = runtime
                self._initialization_code = None
        previous_channel = next(
            (
                channel
                for channel in previous.channels
                if channel.channel_id == template.channel_id
            ),
            None,
        )
        api_key = channel_input["api_key"]
        if not api_key and previous_channel is not None:
            api_key = previous_channel.api_key
        if template.auth_kind == "bearer" and not api_key:
            raise RepairChannelError("beichen.repair_channel_api_key_required")
        if template.auth_kind == "none" and api_key:
            raise RepairChannelError("beichen.repair_channel_credentials_forbidden")

        base_url = channel_input["base_url"] or template.base_url
        selected_options = {
            key: value
            for key, value in template.options.items()
            if key != "configuration_state"
        }
        if (
            template.adapter == "openai"
            and base_url.rstrip("/").lower() != OFFICIAL_OPENAI_BASE_URL
        ):
            selected_options.pop("api_variant", None)
        selected_payload = template.model_dump(mode="json")
        selected_payload.update(
            {
                "enabled": True,
                "base_url": base_url,
                "api_key": api_key,
                "credential_ref": "",
                "max_concurrent": 1,
                "headers": {},
                "models": [
                    {
                        "model_id": channel_input["model_id"],
                        "provider_model": channel_input["provider_model"],
                        "operations": ["chat"],
                        "capabilities": [],
                        "default_parameters": {},
                    }
                ],
                "options": selected_options,
            }
        )
        try:
            selected = ChannelConfig.model_validate(selected_payload)
            channels = [
                selected
                if channel.channel_id == selected.channel_id
                else channel.model_copy(update={"enabled": False})
                for channel in source_config.channels
            ]
            updated = ChannelsConfig.model_validate(
                source_config.model_copy(update={"channels": channels}).model_dump(
                    mode="json"
                )
            )
        except ValidationError as exc:
            raise RepairChannelError("beichen.repair_channel_config_invalid") from exc

        try:
            config_store.replace_channels(updated)
            runtime.full_restart()
        except BaseException as exc:
            try:
                config_store.replace_channels(previous)
                runtime.full_restart()
            except BaseException:
                try:
                    runtime.stop()
                except BaseException:
                    pass
                with self._state_lock:
                    self._runtime = None
                    self._initialization_code = (
                        "beichen.repair_channel_rollback_failed"
                    )
            raise RepairChannelError(
                "beichen.repair_channel_save_failed",
                retryable=True,
            ) from exc
        with self._state_lock:
            self._initialization_code = None

    def _validate_channel_input(self, raw_channel: object) -> dict[str, str]:
        if not isinstance(raw_channel, dict) or set(raw_channel) != {
            "template_id",
            "base_url",
            "api_key",
            "model_id",
            "provider_model",
        }:
            raise RepairChannelError("beichen.repair_channel_request_invalid")
        values: dict[str, str] = {}
        limits = {
            "template_id": 128,
            "base_url": 2048,
            "api_key": 8192,
            "model_id": 128,
            "provider_model": 256,
        }
        for key, limit in limits.items():
            value = raw_channel.get(key)
            if not isinstance(value, str) or len(value.encode("utf-8")) > limit:
                raise RepairChannelError("beichen.repair_channel_request_invalid")
            values[key] = value
        if (
            _SAFE_ID.fullmatch(values["template_id"]) is None
            or _SAFE_ID.fullmatch(values["model_id"]) is None
            or not values["provider_model"].strip()
            or _contains_control(values["base_url"])
            or _contains_control(values["api_key"])
            or _contains_control(values["provider_model"])
        ):
            raise RepairChannelError("beichen.repair_channel_request_invalid")
        if values["base_url"]:
            try:
                parsed_base_url = urlsplit(values["base_url"])
                base_url_invalid = (
                    parsed_base_url.scheme not in {"http", "https"}
                    or parsed_base_url.hostname is None
                    or parsed_base_url.username is not None
                    or parsed_base_url.password is not None
                    or bool(parsed_base_url.query)
                    or bool(parsed_base_url.fragment)
                )
            except ValueError as exc:
                raise RepairChannelError(
                    "beichen.repair_channel_request_invalid"
                ) from exc
            if base_url_invalid:
                raise RepairChannelError("beichen.repair_channel_request_invalid")
        return values

    def _catalog(self) -> dict[str, object]:
        templates: list[dict[str, object]] = []
        try:
            source_config = self._load_source_config()
            templates = [
                {
                    "template_id": channel.channel_id,
                    "provider_id": channel.provider_id,
                    "adapter": channel.adapter,
                    "default_base_url": channel.base_url,
                    "auth_kind": channel.auth_kind,
                }
                for channel in self._chat_templates(source_config)
            ]
        except RepairChannelError:
            pass
        try:
            runtime = self._require_runtime(allow_reinitialize=False)
            selected = self._selected_route(runtime.channels_config)
        except RepairChannelError as exc:
            selected = None
            diagnostic_code = exc.code
        else:
            diagnostic_code = None
        return {
            "contract": REPAIR_CHANNEL_CONTROL_CONTRACT,
            "status": "ready" if diagnostic_code is None else "unavailable",
            "conversation_available": selected is not None,
            "diagnostic_code": diagnostic_code,
            "selected_route": selected,
            "templates": templates,
            "automatic_guidance": self._guidance_receipt_for_catalog(),
        }

    def _require_runtime(self, *, allow_reinitialize: bool) -> LLMCoreRuntime:
        with self._state_lock:
            if not self._started:
                raise RepairChannelError(
                    "beichen.repair_channel_unavailable",
                    retryable=True,
                )
            runtime = self._runtime
            initialization_code = self._initialization_code
        if runtime is not None:
            return runtime
        if allow_reinitialize:
            try:
                runtime = self._construct_runtime(reset_invalid=True)
            except BaseException as exc:
                raise RepairChannelError(
                    "beichen.repair_channel_initialize_failed",
                    retryable=True,
                ) from exc
            with self._state_lock:
                if not self._started:
                    runtime.stop()
                    raise RepairChannelError(
                        "beichen.repair_channel_unavailable",
                        retryable=True,
                    )
                self._runtime = runtime
                self._initialization_code = None
            return runtime
        raise RepairChannelError(
            initialization_code or "beichen.repair_channel_unavailable",
            retryable=True,
        )

    def _load_source_config(self) -> ChannelsConfig:
        try:
            raw = json.loads(
                (self._source_config_dir / "channels.json").read_text(
                    encoding="utf-8"
                )
            )
            channels = raw.get("channels") if isinstance(raw, dict) else None
            if not isinstance(channels, list) or not all(
                isinstance(channel, dict) for channel in channels
            ):
                raise ValueError("packaged channels are invalid")
            for channel in channels:
                channel["enabled"] = False
                channel["api_key"] = ""
                channel["credential_ref"] = ""
                channel["headers"] = {}
            return ChannelsConfig.model_validate(raw)
        except (OSError, ValueError, ValidationError, ConfigStoreError) as exc:
            raise RepairChannelError(
                "beichen.repair_channel_resources_invalid"
            ) from exc

    @staticmethod
    def _chat_templates(config: ChannelsConfig) -> list[ChannelConfig]:
        return sorted(
            (
                channel
                for channel in config.channels
                if channel.channel_role == "chat"
                and channel.adapter in _SUPPORTED_CHAT_ADAPTERS
                and not channel.credential_ref
            ),
            key=lambda channel: channel.channel_id,
        )

    @staticmethod
    def _selected_route(config: ChannelsConfig) -> dict[str, object] | None:
        selected = [
            channel
            for channel in config.channels
            if channel.enabled
            and channel.channel_role == "chat"
            and channel.adapter in _SUPPORTED_CHAT_ADAPTERS
            and any(Operation.CHAT in model.operations for model in channel.models)
        ]
        if len(selected) != 1 or len(selected[0].models) != 1:
            return None
        channel = selected[0]
        model = channel.models[0]
        return {
            "template_id": channel.channel_id,
            "channel_id": channel.channel_id,
            "provider_id": channel.provider_id,
            "adapter": channel.adapter,
            "base_url": channel.base_url,
            "auth_kind": channel.auth_kind,
            "api_key_present": bool(channel.api_key),
            "model_id": model.model_id,
            "provider_model": model.provider_model,
        }

    def _send_guidance(
        self,
        request: SidecarRequest,
        responder: SidecarResponder,
        cancelled: threading.Event,
    ) -> None:
        payload = self._validate_conversation(request.payload)
        runtime = self._require_runtime(allow_reinitialize=False)
        selected = self._selected_route(runtime.channels_config)
        if selected is None:
            raise RepairChannelError("beichen.repair_channel_not_configured")
        if cancelled.is_set():
            raise RepairChannelError("sidecar.request_cancelled")
        if not responder.event(
            "status",
            {
                "kind": "status",
                "status": "progress",
                "phase": "thinking",
                "text": "正在根据安全修复事件生成文字指导",
            },
        ):
            return
        trace_id = request.trace.get("trace_id")
        if not isinstance(trace_id, str) or _SAFE_ID.fullmatch(trace_id) is None:
            trace_id = None
        text = self._run_guidance_request(
            runtime=runtime,
            selected=selected,
            request_id=request.request_id,
            trace_id=trace_id,
            user_text=payload["text"],
            cancelled=cancelled,
            deadline_seconds=_GUIDANCE_DEADLINE_SECONDS,
        )
        if not responder.event("delta", {"kind": "text", "text": text}):
            return
        responder.complete(
            {
                "status": "completed",
                "run_id": f"repair-{request.request_id}",
            }
        )

    def _run_guidance_request(
        self,
        *,
        runtime: LLMCoreRuntime,
        selected: Mapping[str, object],
        request_id: str,
        trace_id: str | None,
        user_text: str,
        cancelled: threading.Event,
        deadline_seconds: float,
    ) -> str:
        llm_request = LLMRequest.model_validate(
            {
                "request_id": request_id,
                "trace_id": trace_id,
                "route": {
                    "channel_id": selected["channel_id"],
                    "model_id": selected["model_id"],
                },
                "operation": "chat",
                "stream": False,
                "input": {
                    "messages": [
                        {
                            "role": "system",
                            "content": [
                                {"type": "text", "text": self._system_prompt()}
                            ],
                        },
                        {
                            "role": "user",
                            "content": [{"type": "text", "text": user_text}],
                        },
                    ]
                },
                "parameters": {
                    "temperature": 0.2,
                    "max_tokens": 2048,
                },
                "tools": [],
                "metadata": {"source": "beichen_repair_shell"},
            }
        )
        task_id = runtime.submit(llm_request)
        deadline = time.monotonic() + deadline_seconds
        while time.monotonic() < deadline:
            if cancelled.is_set():
                self._restart_after_cancel(runtime)
                raise RepairChannelError("sidecar.request_cancelled")
            try:
                event = runtime.get_event(timeout=0.2)
            except queue.Empty:
                continue
            if event.task_id != task_id:
                continue
            if event.event_type == EventType.TASK_FAILED:
                retryable = bool(event.error and event.error.retryable)
                raise RepairChannelError(
                    "beichen.repair_guidance_provider_failed",
                    retryable=retryable,
                )
            if event.event_type != EventType.TASK_COMPLETED:
                continue
            text = event.data.get("text")
            if (
                not isinstance(text, str)
                or not text.strip()
                or len(text.encode("utf-8")) > _GUIDANCE_TEXT_LIMIT
            ):
                raise RepairChannelError("beichen.repair_guidance_empty")
            return text
        self._restart_after_cancel(runtime)
        raise RepairChannelError(
            "beichen.repair_guidance_timed_out",
            retryable=True,
        )

    def _schedule_automatic_guidance(self) -> None:
        try:
            runtime = self._require_runtime(allow_reinitialize=False)
            selected = self._selected_route(runtime.channels_config)
            if selected is None:
                return
            binding = self._guidance_binding(selected)
            receipt = self._read_guidance_receipt()
            if (
                receipt is not None
                and receipt.get("binding_id") == binding["binding_id"]
                and receipt.get("status") == "completed"
            ):
                return
        except RepairChannelError:
            return
        with self._automatic_lock:
            if self._automatic_thread is not None and self._automatic_thread.is_alive():
                return
            attempts = 1
            if receipt is not None and receipt.get("binding_id") == binding["binding_id"]:
                raw_attempts = receipt.get("attempts")
                if isinstance(raw_attempts, int) and raw_attempts >= 1:
                    attempts = raw_attempts + 1
            pending = {
                **binding,
                "schema_version": 1,
                "status": "pending",
                "attempts": attempts,
                "updated_at": self._utc_now(),
            }
            try:
                self._write_guidance_receipt(pending)
            except (OSError, RepairChannelError):
                return
            self._automatic_cancel = threading.Event()
            thread = threading.Thread(
                target=self._automatic_guidance_worker,
                args=(pending,),
                name="beichen-repair-incident-guidance",
                daemon=True,
            )
            self._automatic_thread = thread
            thread.start()

    def _automatic_guidance_worker(self, pending: Mapping[str, object]) -> None:
        with self._operation_lock:
            if self._automatic_cancel.is_set():
                self._write_guidance_receipt(
                    {
                        **pending,
                        "status": "failed",
                        "diagnostic_code": "sidecar.request_cancelled",
                        "retryable": True,
                    }
                )
                return
            try:
                runtime = self._require_runtime(allow_reinitialize=False)
                selected = self._selected_route(runtime.channels_config)
                binding = {
                    key: pending[key]
                    for key in ("binding_id", "incident_id", "route_revision")
                }
                if selected is None or self._guidance_binding(selected) != binding:
                    raise RepairChannelError("beichen.repair_channel_not_configured")
                text = self._run_guidance_request(
                    runtime=runtime,
                    selected=selected,
                    request_id=f"repair-auto-{str(binding['binding_id'])[:32]}",
                    trace_id=None,
                    user_text=(
                        "请仅根据已验证的事故摘要，生成一次简短的初始排查指导。"
                        "不要执行修复，不要索取密钥，并明确哪些步骤仍需人工确认。"
                    ),
                    cancelled=self._automatic_cancel,
                    deadline_seconds=_AUTOMATIC_GUIDANCE_DEADLINE_SECONDS,
                )
                completed = {
                    **pending,
                    "status": "completed",
                    "guidance": text,
                    "diagnostic_code": None,
                    "updated_at": self._utc_now(),
                }
                self._write_guidance_receipt(completed)
            except RepairChannelError as exc:
                self._write_guidance_receipt(
                    {
                        **pending,
                        "status": "failed",
                        "diagnostic_code": exc.code,
                        "retryable": (
                            exc.retryable or exc.code == "sidecar.request_cancelled"
                        ),
                        "updated_at": self._utc_now(),
                    }
                )
            except BaseException:
                self._write_guidance_receipt(
                    {
                        **pending,
                        "status": "failed",
                        "diagnostic_code": "beichen.repair_guidance_unavailable",
                        "retryable": True,
                        "updated_at": self._utc_now(),
                    }
                )

    def _guidance_binding(self, selected: Mapping[str, object]) -> dict[str, object]:
        context = self._incident_context()
        channels_path = self._config_dir / "channels.json"
        try:
            stat = channels_path.stat()
        except OSError as exc:
            raise RepairChannelError("beichen.repair_channel_unavailable") from exc
        route = {
            key: selected[key]
            for key in (
                "template_id",
                "channel_id",
                "provider_id",
                "adapter",
                "base_url",
                "model_id",
                "provider_model",
            )
        }
        revision_source = {
            "route": route,
            "config_mtime_ns": stat.st_mtime_ns,
            "config_size": stat.st_size,
        }
        route_revision = hashlib.sha256(
            json.dumps(revision_source, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        binding_id = hashlib.sha256(
            json.dumps(
                {"incident": context, "route_revision": route_revision},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        return {
            "binding_id": binding_id,
            "incident_id": self._incident_id,
            "route_revision": route_revision,
        }

    def _guidance_receipt_for_catalog(self) -> dict[str, object] | None:
        receipt = self._read_guidance_receipt()
        if receipt is None:
            return None
        allowed = {
            "binding_id",
            "incident_id",
            "route_revision",
            "status",
            "attempts",
            "updated_at",
            "guidance",
            "diagnostic_code",
            "retryable",
        }
        return {key: value for key, value in receipt.items() if key in allowed}

    def _read_guidance_receipt(self) -> dict[str, object] | None:
        path = self._repair_root / "incident-guidance-receipt.json"
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
                return None
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return None
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            return None
        if raw.get("incident_id") != self._incident_id:
            return None
        if raw.get("status") not in {"pending", "completed", "failed"}:
            return None
        if any(
            not isinstance(raw.get(key), str)
            or re.fullmatch(r"[0-9a-f]{64}", raw[key]) is None
            for key in ("binding_id", "route_revision")
        ):
            return None
        attempts = raw.get("attempts")
        updated_at = raw.get("updated_at")
        if (
            not isinstance(attempts, int)
            or isinstance(attempts, bool)
            or attempts < 1
            or not isinstance(updated_at, str)
            or len(updated_at) > 64
        ):
            return None
        guidance = raw.get("guidance")
        if guidance is not None and (
            not isinstance(guidance, str)
            or len(guidance.encode("utf-8")) > _GUIDANCE_TEXT_LIMIT
        ):
            return None
        diagnostic_code = raw.get("diagnostic_code")
        if diagnostic_code is not None and (
            not isinstance(diagnostic_code, str)
            or _SAFE_CODE.fullmatch(diagnostic_code) is None
        ):
            return None
        retryable = raw.get("retryable")
        if retryable is not None and not isinstance(retryable, bool):
            return None
        return raw

    def _write_guidance_receipt(self, payload: Mapping[str, object]) -> None:
        self._require_owned_repair_container()
        self._write_json_atomically(
            self._repair_root / "incident-guidance-receipt.json",
            payload,
        )

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _validate_conversation(payload: Mapping[str, object]) -> dict[str, str]:
        required = {
            "text",
            "session_id",
            "actor_id",
            "actor_name",
            "workspace_id",
            "activity_context",
        }
        allowed = required | {
            "attachments",
            "speech_input",
            "speech_output",
            "speech_voice_id",
        }
        if not required.issubset(payload) or not set(payload).issubset(allowed):
            raise RepairChannelError("beichen.conversation_payload_invalid")
        text = payload.get("text")
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text.encode("utf-8")) > _MESSAGE_LIMIT
        ):
            raise RepairChannelError("beichen.message_invalid")
        for key in ("session_id", "actor_id", "workspace_id"):
            value = payload.get(key)
            if not isinstance(value, str) or _SAFE_ID.fullmatch(value) is None:
                raise RepairChannelError("beichen.conversation_identity_invalid")
        actor_name = payload.get("actor_name")
        if (
            not isinstance(actor_name, str)
            or not actor_name.strip()
            or len(actor_name) > 128
            or any(
                ord(character) < 32 or ord(character) == 127
                for character in actor_name
            )
        ):
            raise RepairChannelError("beichen.conversation_identity_invalid")
        if not isinstance(payload.get("activity_context"), dict):
            raise RepairChannelError("beichen.activity_context_invalid")
        if payload.get("attachments", []) != []:
            raise RepairChannelError("beichen.repair_attachments_forbidden")
        speech_input = payload.get("speech_input", False)
        speech_output = payload.get("speech_output", False)
        speech_voice_id = payload.get("speech_voice_id")
        if not isinstance(speech_input, bool) or not isinstance(speech_output, bool):
            raise RepairChannelError("beichen.speech_flags_invalid")
        if speech_voice_id is not None and (
            not isinstance(speech_voice_id, str)
            or not speech_voice_id.strip()
            or len(speech_voice_id) > 128
        ):
            raise RepairChannelError("beichen.speech_voice_invalid")
        if speech_input:
            raise RepairChannelError("beichen.repair_speech_forbidden")
        return {"text": text}

    def _system_prompt(self) -> str:
        context = self._incident_context()
        facts = [
            f"事件编号: {context['incident_id']}",
            f"稳定错误码: {context['diagnostic_code']}",
        ]
        if context.get("component"):
            facts.append(f"故障组件: {context['component']}")
        if context.get("logical_path"):
            facts.append(f"逻辑路径: {context['logical_path']}")
        return (
            "你正在北辰中枢的隔离安全修复壳中提供文字指导。\n"
            "你没有文件读取、工具调用或修改原数据的能力；不得声称已经执行修复。\n"
            "基于下列已验证且不含密钥的事件字段分析原因，给出谨慎、可回退、逐步的排查建议。\n"
            "不要索取、复述或输出 API 密钥。任何未来的数据修改都必须先说明对象、风险和回退办法，并等待用户明确审批。\n"
            + "\n".join(facts)
        )

    def _incident_context(self) -> dict[str, str | None]:
        fallback: dict[str, str | None] = {
            "incident_id": self._incident_id,
            "diagnostic_code": "beichen.repair_mode_active",
            "component": None,
            "logical_path": None,
        }
        path = self._repair_root / "incident-context.json"
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
                return fallback
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return fallback
        if not isinstance(raw, dict) or raw.get("incident_id") != self._incident_id:
            return fallback
        diagnostic_code = raw.get("diagnostic_code")
        if not isinstance(diagnostic_code, str) or _SAFE_CODE.fullmatch(diagnostic_code) is None:
            diagnostic_code = fallback["diagnostic_code"]
        component = raw.get("component")
        if not isinstance(component, str) or _SAFE_ID.fullmatch(component) is None:
            component = None
        logical_path = raw.get("logical_path")
        if not self._safe_logical_path(logical_path):
            logical_path = None
        return {
            "incident_id": self._incident_id,
            "diagnostic_code": diagnostic_code,
            "component": component,
            "logical_path": logical_path,
        }

    @staticmethod
    def _safe_logical_path(value: object) -> bool:
        return (
            isinstance(value, str)
            and 0 < len(value.encode("utf-8")) <= 1024
            and not value.startswith(("/", "\\"))
            and ":" not in value
            and not any(part == ".." for part in value.replace("\\", "/").split("/"))
            and not any(
                ord(character) < 32 or ord(character) == 127
                for character in value
            )
        )

    def _restart_after_cancel(self, runtime: LLMCoreRuntime) -> None:
        try:
            runtime.full_restart()
        except BaseException:
            with self._state_lock:
                if self._runtime is runtime:
                    self._runtime = None
                    self._initialization_code = (
                        "beichen.repair_channel_restart_failed"
                    )

    @staticmethod
    def _write_json_atomically(path: Path, payload: Mapping[str, object]) -> None:
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=True, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _contains_control(value: str) -> bool:
    return any(unicodedata.category(character) == "Cc" for character in value)
