"""Strict Android-owned PDI envelopes; authority is never part of wire JSON."""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mobile_identity import MobileIdentityError


class MobileWorkspaceError(MobileIdentityError):
    pass


def fail(code):
    raise MobileWorkspaceError("workspace." + code)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def fields(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or not set(required) <= set(value):
        fail("request_invalid")


def identifier(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 512 or any(ord(char) < 32 for char in value):
        fail("request_invalid")
    return value


class _Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class WorkspaceActor(_Envelope):
    kind: Literal["user", "bot"]
    account_id: str = Field(min_length=1, max_length=512)
    display_name: str = Field(min_length=1, max_length=256)

    @field_validator("account_id", "display_name")
    @classmethod
    def safe_text(cls, value):
        return identifier(value)


class WorkspaceConversation(_Envelope):
    id: str = Field(min_length=1, max_length=256)
    kind: Literal["direct", "group"]

    @field_validator("id")
    @classmethod
    def safe_id(cls, value):
        return identifier(value)


class WorkspaceEvent(_Envelope):
    event_id: str = Field(min_length=1, max_length=256)
    actor: WorkspaceActor
    conversation: WorkspaceConversation
    text: str = Field(min_length=1, max_length=4000)
    timestamp_ms: int = Field(gt=0, lt=253402300800000)

    @field_validator("event_id")
    @classmethod
    def safe_id(cls, value):
        return identifier(value)

    @field_validator("text")
    @classmethod
    def bounded_text(cls, value):
        if not value.strip() or len(value.encode("utf-8")) > 16000:
            fail("event_invalid")
        return value
