"""Android context estimates: structured inline pixels are not Base64 text."""
from __future__ import annotations

import base64
from binascii import Error
from io import BytesIO
import math
from struct import error as StructError

from core.beichen_hub.agent import messages as core
from core.llm_core import MediaSourceType


# Meter only supported inline still images. These are probe bounds, not changes
# to the attachment, transcript, or provider limits.
_MAX_ENCODED_BYTES = 16 * 1024 * 1024
_MAX_PIXELS = 16 * 1024 * 1024
_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG"}


def _image_adjustment(value, mime, *, detail="auto"):
    if (not isinstance(value, str) or not 0 < len(value) <= _MAX_ENCODED_BYTES
            or (mime is not None and mime not in _FORMATS)
            or detail not in ("auto", "low", "high", "xhigh")):
        return 0
    try:
        from PIL import Image
    except ImportError:
        return 0
    try:
        raw = base64.b64decode(value, validate=True)
        formats = tuple(_FORMATS.values()) if mime is None else (_FORMATS[mime],)
        with Image.open(BytesIO(raw), formats=formats) as image:
            width, height = image.size
            if (not 0 < width * height <= _MAX_PIXELS or getattr(image, "is_animated", False)):
                return 0
    except (Error, EOFError, OSError, StructError, SyntaxError, ValueError, Image.DecompressionBombError):
        return 0
    # A cautious geometry-based local reserve, not a provider's tokenizer or
    # bill. Avoid low-detail discounts because adapters may not apply them.
    patch = 8 if detail == "xhigh" else 16
    image_tokens = 512 + math.ceil(width / patch) * math.ceil(height / patch)
    return 3 * image_tokens - len(value)


def message_image_adjustment(message):
    """Difference in token-equivalent bytes, never actual JSON/storage bytes."""
    if message.role != "user":
        return 0
    adjustment = 0
    for part in message.content:
        if part.type != "image" or part.media is None or part.media.media_type != "image":
            continue
        if len(part.media.sources) != 1:
            continue
        source = part.media.sources[0]
        if source.kind == MediaSourceType.BASE64 and source.mime_type in _FORMATS:
            adjustment += _image_adjustment(source.value, source.mime_type)
    return adjustment


def _data_uri_adjustment(value, detail):
    if (not isinstance(value, str) or len(value) > _MAX_ENCODED_BYTES + 32
            or not value.startswith("data:")):
        return 0
    header, separator, encoded = value.partition(",")
    mime, marker, encoding = header[5:].partition(";")
    if not separator or not marker or encoding != "base64" or mime not in _FORMATS:
        return 0
    return _image_adjustment(encoded, mime, detail=detail)


def provider_image_adjustment(messages, api_variant):
    """Count images only in the rendered user slots of supported wire modes."""
    adjustment = 0
    if api_variant is None or not isinstance(messages, list):
        return adjustment
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if api_variant in ("openai_chat_completions", "responses") and isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if (api_variant == "openai_chat_completions" and part.get("type") == "image_url"
                        and isinstance(part.get("image_url"), dict)):
                    image = part["image_url"]
                    adjustment += _data_uri_adjustment(image.get("url"), image.get("detail", "auto"))
                elif api_variant == "responses" and part.get("type") == "input_image" and not part.get("file_id"):
                    adjustment += _data_uri_adjustment(part.get("image_url"), part.get("detail", "auto"))
        elif api_variant == "ollama" and isinstance(content, str) and isinstance(message.get("images"), list):
            # Ollama's native chat shape contains bare Base64, not data URLs.
            adjustment += sum(_image_adjustment(value, None) for value in message["images"])
    return adjustment


def estimate_mobile_messages_tokens(messages):
    if not messages:
        return 0
    size = core.transcript_size_bytes(messages) + sum(map(message_image_adjustment, messages))
    return max(1, math.ceil(size / 3))


def estimate_mobile_request_tokens(messages, tools):
    size = core._request_size_bytes(messages, tools) + sum(map(message_image_adjustment, messages))
    return math.ceil(size / 3) + 256
