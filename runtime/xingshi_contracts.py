"""Original formal-memory contracts at the Android host boundary.

This module does not authenticate an identity. The native identity host must
validate each scope through XingshiAccessPort, including its current generation.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

MAX_I64 = (1 << 63) - 1
MAX_U64 = (1 << 64) - 1
MAX_TEXT_BYTES = 262_144
MAX_PAGE_ENTRIES = 50
MIN_OUTPUT_BYTES = 262_144
MAX_OUTPUT_BYTES = 1_048_576
MIN_LEASE_MS = 30_000
MAX_LEASE_MS = 6 * 60 * 60 * 1000
FORMAL_MEMORY_SOURCE = "m01_experience_journal"
INGEST_RENDERER_VERSION = "xingshi.formal_memory.render.v1"
PROJECTION_VERSION = "xingshi.formal_memory.projection.v1"


class XingshiError(RuntimeError):
    code = "xingshi.formal.failed"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.code)


class XingshiInvalidRequest(XingshiError):
    code = "xingshi.formal.invalid_request"


class XingshiSourceConflict(XingshiError):
    code = "xingshi.formal_memory_source_conflict"


class XingshiIntegrityError(XingshiError):
    code = "xingshi.formal_memory_source_integrity_failed"


class XingshiAccessDenied(XingshiError):
    code = "xingshi.formal.authenticated_scope_unavailable"


class XingshiLeaseConflict(XingshiError):
    code = "xingshi.organizer.write_lease_contended"


class XingshiNotFound(XingshiError):
    code = "xingshi.formal.not_found"


class XingshiCanonicalUnavailable(XingshiError):
    code = "xingshi.formal.exact_canonical_serializer_unavailable"


def checked_int(value: Any, *, minimum: int = 0, maximum: int = MAX_I64) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise XingshiInvalidRequest()
    return value


def checked_text(value: Any, *, max_bytes: int = 160) -> str:
    if not isinstance(value, str) or not value.strip():
        raise XingshiInvalidRequest()
    try:
        if len(value.encode("utf-8")) > max_bytes:
            raise XingshiInvalidRequest()
    except UnicodeError as exc:
        raise XingshiInvalidRequest() from exc
    return value


def checked_hash(value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise XingshiInvalidRequest()
    return value


@dataclass(frozen=True)
class AuthenticatedXingshiScope:
    workspace_id: str
    person_id: str  # The .yid profile.owner_person_id, NOT social PID/principal.
    source_scope_id: str  # Stable host-owned M01 source identity, not a channel.
    auth_session_id: str
    auth_generation: int

    def validate(self) -> None:
        for value in (self.workspace_id, self.person_id, self.source_scope_id,
                      self.auth_session_id):
            checked_text(value)
        checked_int(self.auth_generation, minimum=1)


class XingshiAccessPort(Protocol):
    def authorize(self, scope: AuthenticatedXingshiScope, *, action: str) -> None:
        """Validate the still-unlocked native identity/session; raise on denial."""
        ...


class CanonicalJsonPort(Protocol):
    def serialize(self, value: Any) -> bytes:
        """Exact Rust canonical.rs canonical_value_bytes, or raise."""
        ...


class ExactIntegerCanonicalJson:
    """Exact serde-compatible JSON subset; floats require the native port.

    Python float formatting is not silently substituted for Rust's Ryu output.
    JSON booleans are checked before integers; strings remain UTF-8, not ASCII
    escapes. Object key order is the original recursive lexicographic order.
    """

    def serialize(self, value: Any) -> bytes:
        def validate(item: Any, depth: int = 0) -> None:
            if depth > 128:
                raise XingshiInvalidRequest("xingshi.formal.json_depth_invalid")
            if item is None or type(item) is bool:
                return
            if type(item) is int:
                if not -(1 << 63) <= item <= MAX_U64:
                    raise XingshiInvalidRequest()
                return
            if type(item) is float:
                raise XingshiCanonicalUnavailable()
            if isinstance(item, str):
                try:
                    item.encode("utf-8")
                except UnicodeError as exc:
                    raise XingshiInvalidRequest() from exc
                return
            if isinstance(item, list):
                for child in item:
                    validate(child, depth + 1)
                return
            if isinstance(item, dict) and all(isinstance(key, str) for key in item):
                for key, child in item.items():
                    validate(key, depth + 1)
                    validate(child, depth + 1)
                return
            raise XingshiInvalidRequest()

        validate(value)
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")


def canonical_bytes(value: Any, port: CanonicalJsonPort) -> bytes:
    result = port.serialize(value)
    if not isinstance(result, bytes):
        raise XingshiCanonicalUnavailable()
    return result


def canonical_hash(value: Any, port: CanonicalJsonPort) -> str:
    return hashlib.sha256(canonical_bytes(value, port)).hexdigest()


def hash_without_field(value: dict[str, Any], field: str,
                       port: CanonicalJsonPort) -> str:
    return canonical_hash({key: item for key, item in value.items() if key != field}, port)


@dataclass(frozen=True)
class M01Entry:
    origin_m01_seq: int
    information_id: str
    final_hash: str
    journal_content_hash: str
    inline_snapshot: dict[str, Any]
    source_evidence: dict[str, Any] | None = None

    def validate(self) -> None:
        checked_int(self.origin_m01_seq, minimum=1)
        checked_text(self.information_id, max_bytes=512)
        checked_hash(self.final_hash)
        checked_hash(self.journal_content_hash)
        snapshot = self.inline_snapshot
        if not isinstance(snapshot, dict) or (
            snapshot.get("schema_name") != "beichen.final_standard_information"
            or snapshot.get("schema_version") != "1.0"
            or snapshot.get("information_id") != self.information_id
            or snapshot.get("final_hash") != self.final_hash
            or not isinstance(snapshot.get("content"), list)
            or not isinstance(snapshot.get("path"), dict)
        ):
            raise XingshiInvalidRequest()


@dataclass(frozen=True)
class M01Page:
    source_cursor: int
    next_source_cursor: int
    source_high_watermark: int
    entries: tuple[M01Entry, ...]
    has_more: bool

    def validate(self) -> None:
        checked_int(self.source_cursor)
        checked_int(self.next_source_cursor, minimum=self.source_cursor)
        checked_int(self.source_high_watermark, minimum=self.next_source_cursor)
        if type(self.has_more) is not bool or not isinstance(self.entries, tuple):
            raise XingshiInvalidRequest()
        if len(self.entries) > MAX_PAGE_ENTRIES or (self.has_more and not self.entries):
            raise XingshiInvalidRequest()
        expected = self.source_cursor
        for entry in self.entries:
            if not isinstance(entry, M01Entry):
                raise XingshiInvalidRequest()
            entry.validate()
            expected += 1
            if entry.origin_m01_seq != expected:
                raise XingshiSourceConflict("xingshi.formal_memory_source_gap")
        if self.next_source_cursor != expected:
            raise XingshiSourceConflict("xingshi.formal_memory_source_gap")

    @classmethod
    def from_experience_page(cls, page: dict[str, Any], *, expected_cursor: int, snapshot_resolver=None) -> M01Page:
        """Consume the ORIGINAL ExperiencePage JSON; never skip damaged items."""
        checked_int(expected_cursor)
        if not isinstance(page, dict) or page.get("schema_version") != "1.0":
            raise XingshiInvalidRequest("xingshi.formal_memory_source_response_invalid")
        items = page.get("items")
        if not isinstance(items, list) or len(items) > MAX_PAGE_ENTRIES:
            raise XingshiInvalidRequest()
        entries: list[M01Entry] = []
        for item in items:
            if not isinstance(item, dict):
                raise XingshiInvalidRequest()
            envelope = item.get("envelope")
            content = envelope.get("content") if isinstance(envelope, dict) else None
            snapshot = content.get("inline_snapshot") if isinstance(content, dict) else None
            evidence = None
            if snapshot is None and snapshot_resolver is not None:
                snapshot, evidence = snapshot_resolver(item)
            if not isinstance(snapshot, dict):
                raise XingshiInvalidRequest("xingshi.formal_memory_damaged_source")
            entries.append(M01Entry(item.get("sequence"), snapshot.get("information_id"),
                                    snapshot.get("final_hash"), item.get("content_hash"),
                                    snapshot, evidence))
        result = cls(page.get("cursor"), page.get("next_cursor"),
                     page.get("high_watermark"), tuple(entries), page.get("has_more"))
        result.validate()
        if result.source_cursor != expected_cursor:
            raise XingshiSourceConflict("xingshi.formal_memory_source_cursor_mismatch")
        return result

    @classmethod
    def from_source_response(cls, response: dict[str, Any], *, expected_cursor: int) -> M01Page:
        if (not isinstance(response, dict) or response.get("schema_version") != 1
                or response.get("source") != FORMAL_MEMORY_SOURCE):
            raise XingshiInvalidRequest()
        return cls.from_experience_page(response.get("page"), expected_cursor=expected_cursor)


@dataclass(frozen=True)
class M01IngestResult:
    inserted_count: int
    formal_memory_inserted_count: int
    duplicate_count: int
    canonical_memory_ids: tuple[str, ...]
    highest_contiguous_origin_m01_seq: int
    source_high_watermark: int


@dataclass(frozen=True)
class TrustedContextScope:
    auth_scope: AuthenticatedXingshiScope
    path: Any  # The ORIGINAL information_control.contracts.ChannelPath instance.

    def path_dict(self) -> dict[str, str]:
        from core.beichen_hub.information_control.contracts import ChannelPath

        if not isinstance(self.path, ChannelPath):
            raise XingshiAccessDenied("xingshi.formal.trusted_origin_path_unavailable")
        values = self.path.model_dump(mode="json")
        for name in ("ingress_domain", "stable_endpoint", "activity_scope"):
            checked_text(values.get(name), max_bytes=1024)
        return {name: values[name] for name in
                ("ingress_domain", "stable_endpoint", "activity_scope")}
