from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import regex
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..contracts import (
    ConnectorManifest, ConnectorSource, ConnectorTrustLevel, ConnectorType,
    InformationType, MemoryPolicy, PayloadPart, PayloadPartType,
    ReplyPolicy, RoutingPolicy, StandardActor,
    StandardActorKind, StandardInformation, StandardTarget, StandardTargetKind,
)
from ..contracts.connector import ReplyDecision, ReplyDecisionReason
from .bridge import ConnectorRuntimeBridge


FRAMEWORK_CONNECTOR_ID = "yichen.framework.main"
FRAMEWORK_ADAPTER = "yichen_framework"
FRAMEWORK_REGEX_TIMEOUT = "framework.group_regex_timeout"


class FrameworkMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    workspace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    transport: Literal["server", "personal"]
    account_id: str = Field(pattern=r"^(?:[0-9a-f]{32}|[0-9a-f]{64})$")
    account_name: str = Field(min_length=1, max_length=256)
    conversation_id: str = Field(pattern=r"^(?:[0-9a-f]{32}|[0-9a-f]{64})$")
    conversation_kind: Literal["group", "direct"]
    message_id: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=4000)
    timestamp_ms: int = Field(gt=0, lt=253402300800000)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.transport == "personal":
            if (len(self.account_id) != 64 or self.conversation_kind != "direct"
                    or self.conversation_id != self.account_id):
                raise ValueError("framework.personal_scope_invalid")
        elif len(self.account_id) != 32 or len(self.conversation_id) != 32:
            raise ValueError("framework.server_scope_invalid")
        if not self.text.strip() or len(self.text.encode("utf-8")) > 16000:
            raise ValueError("framework.message_text_invalid")
        return self


class FrameworkSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(default=0, ge=0)
    group_require_trigger: bool = True
    group_regex_triggers: list[str] = Field(default_factory=list, max_length=16)

    @field_validator("group_regex_triggers")
    @classmethod
    def validate_patterns(cls, values):
        for value in values:
            if not value or len(value) > 256:
                raise ValueError("framework.group_regex_invalid")
            try:
                regex.compile(value)
            except regex.error as error:
                raise ValueError("framework.group_regex_invalid") from error
        return values


class FrameworkSettingsStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()

    def load(self) -> FrameworkSettings:
        with self._lock:
            if not self.path.exists():
                return FrameworkSettings()
            return FrameworkSettings.model_validate_json(self.path.read_text("utf-8"))

    def update(self, payload: dict) -> dict:
        with self._lock:
            if not isinstance(payload, dict) or set(payload) != {"expected_revision", "group_require_trigger", "group_regex_triggers"}:
                raise ValueError("framework.settings_request_invalid")
            current = self.load()
            if type(payload["expected_revision"]) is not int or payload["expected_revision"] != current.revision:
                raise ValueError("framework.settings_conflict")
            settings = FrameworkSettings.model_validate({
                "revision": current.revision + 1,
                "group_require_trigger": payload["group_require_trigger"],
                "group_regex_triggers": payload["group_regex_triggers"],
            })
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump(settings.model_dump(), stream, ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return settings.model_dump()


class FrameworkConnector:
    connector_id = FRAMEWORK_CONNECTOR_ID

    def __init__(self) -> None:
        self.bridge = ConnectorRuntimeBridge()

    def manifest(self) -> ConnectorManifest:
        return ConnectorManifest(
            connector_id=self.connector_id, connector_name="Yichen Framework",
            connector_type=ConnectorType.CHAT_PLATFORM, connector_version="0.1.0",
            supported_platform=FRAMEWORK_ADAPTER,
            supported_modalities=[PayloadPartType.TEXT],
            trust_level=ConnectorTrustLevel.HIGH, official_reference=[],
            default_reply_policy=ReplyPolicy.NO_REPLY,
            default_memory_policy=MemoryPolicy.WRITE,
        )

    def information(self, message: FrameworkMessage, *, display_name: str,
                    settings: FrameworkSettings) -> StandardInformation:
        reason = ReplyDecisionReason.NO_TRIGGER
        diagnostic = None
        if message.conversation_kind == "direct":
            reason = ReplyDecisionReason.PRIVATE_ALWAYS
        elif not settings.group_require_trigger:
            reason = ReplyDecisionReason.GROUP_ALWAYS
        elif regex.search(r"@" + regex.escape(display_name) + r"(?![\w])", message.text):
            reason = ReplyDecisionReason.GROUP_MENTION
        else:
            for pattern in settings.group_regex_triggers:
                try:
                    if regex.search(pattern, message.text, timeout=0.02):
                        reason = ReplyDecisionReason.GROUP_REGEX
                        break
                except TimeoutError:
                    diagnostic = FRAMEWORK_REGEX_TIMEOUT
                    break
        should_reply = reason != ReplyDecisionReason.NO_TRIGGER
        session_id = f"framework:{message.workspace_id}:{message.conversation_kind}:{message.conversation_id}"
        return StandardInformation(
            information_type=InformationType.MESSAGE,
            connector_id=self.connector_id,
            timestamp=datetime.fromtimestamp(message.timestamp_ms / 1000, timezone.utc),
            source=ConnectorSource(
                platform=FRAMEWORK_ADAPTER, channel=message.transport,
                external_event_id=f"{message.workspace_id}:{message.account_id}:{message.message_id}",
                metadata={"instance_id": message.workspace_id, "workspace_id": message.workspace_id},
            ),
            actor=StandardActor(kind=StandardActorKind.USER,
                                external_id=message.account_id, display_name=message.account_name),
            target=StandardTarget(
                kind=(StandardTargetKind.GROUP_SESSION if message.conversation_kind == "group"
                      else StandardTargetKind.DIRECT_SESSION),
                target_id=message.conversation_id,
                address={"workspace_id": message.workspace_id, "transport": message.transport,
                         "conversation_id": message.conversation_id, "account_id": message.account_id,
                         "session_id": session_id, "scope": message.conversation_kind},
            ),
            payload_parts=[PayloadPart(part_type=PayloadPartType.TEXT, content=message.text)],
            direct_user_interaction=should_reply,
            reply_policy=ReplyPolicy.SHOULD_REPLY if should_reply else ReplyPolicy.NO_REPLY,
            reply_decision=ReplyDecision(should_reply=should_reply, reason=reason),
            memory_policy=MemoryPolicy.WRITE,
            routing_policy=RoutingPolicy(session_id=session_id),
            metadata={"runtime_adapter": FRAMEWORK_ADAPTER,
                      "runtime_instance_id": message.workspace_id,
                      **({"diagnostic_code": diagnostic} if diagnostic else {})},
        )
