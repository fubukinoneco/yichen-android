from __future__ import annotations

import hashlib
import json
import zlib
from dataclasses import dataclass
from typing import Any

from ..errors import HUB_XINGSHI_TRACE_CORRUPTED, HubRuntimeError


@dataclass(frozen=True, slots=True)
class EncodedPayload:
    codec: str
    payload: bytes
    sha256: str
    uncompressed_bytes: int


class PayloadCodec:
    def __init__(
        self,
        compression_threshold_bytes: int = 4096,
        *,
        corrupted_code: str = HUB_XINGSHI_TRACE_CORRUPTED,
        corrupted_message: str = "Stored Xingshi Graph data is corrupted.",
    ) -> None:
        if compression_threshold_bytes < 0:
            raise ValueError("compression threshold cannot be negative")
        self._threshold = compression_threshold_bytes
        self._corrupted_code = corrupted_code
        self._corrupted_message = corrupted_message

    def encode(self, value: Any) -> EncodedPayload:
        raw = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        if len(raw) >= self._threshold and self._threshold > 0:
            return EncodedPayload(
                codec="json+zlib",
                payload=zlib.compress(raw),
                sha256=digest,
                uncompressed_bytes=len(raw),
            )
        return EncodedPayload(
            codec="json",
            payload=raw,
            sha256=digest,
            uncompressed_bytes=len(raw),
        )

    def decode(
        self,
        *,
        codec: str,
        payload: bytes,
        sha256: str,
    ) -> Any:
        try:
            if codec == "json":
                raw = payload
            elif codec == "json+zlib":
                raw = zlib.decompress(payload)
            else:
                raise ValueError(f"unsupported payload codec: {codec}")
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError, json.JSONDecodeError, zlib.error) as exc:
            raise HubRuntimeError(
                self._corrupted_code,
                self._corrupted_message,
            ) from exc
