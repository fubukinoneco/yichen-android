"""Bounded local media preview from the original authenticated response outbox only."""
from __future__ import annotations

import base64
import mimetypes

from mobile_response_attachment_export import MAX_BYTES, AttachmentExportError, read_response_attachment


def preview_response_attachment(formal_host, request):
    attachment, content = read_response_attachment(formal_host, request, max_bytes=MAX_BYTES)
    mime = attachment.mime_type
    media = getattr(attachment.media_type, "value", attachment.media_type)
    normalized = mime.split(";", 1)[0].strip().lower() if isinstance(mime, str) else ""
    if normalized in {"", "application/octet-stream", "binary/octet-stream"}:
        # A hint only: the native decoder must still verify actual bytes and bounds.
        normalized = mimetypes.guess_type(attachment.filename or "")[0] or normalized
    kind = normalized.split("/", 1)[0] if "/" in normalized else None
    # deliver_file intentionally defaults to "file" even when its filename has image/audio MIME.
    if kind not in {"image", "audio"} or media not in {"file", kind}:
        raise AttachmentExportError("attachment_unsupported")
    return {"mime_type": mime or "application/octet-stream", "content_base64": base64.b64encode(content).decode("ascii")}
