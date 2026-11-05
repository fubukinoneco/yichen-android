"""Human Save As from the original outbox and immutable private delivery file.

This is local authenticated reading, not a model/runtime admission. No locator,
destination URI or file bytes are returned to a model or accepted from payloads.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.beichen_hub.contracts import AttachmentId, ResponseAttachmentItem, ResponseId
from core.beichen_hub.errors import HUB_STATE_DATABASE_FAILED
from core.beichen_hub.state_store.config import RuntimeStateConfigStore
from core.beichen_hub.state_store.response_outbox import SQLiteResponseOutboxRepository
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from core.beichen_hub.xingshi_graph.codec import PayloadCodec
from mobile_cold_start import _ReadonlyRunDatabase, _record_scope
from mobile_document_files import DocumentFiles
from mobile_identity import AndroidKeystoreSecretStore


MAX_BYTES = 16 * 1024 * 1024
CHUNK_BYTES = 64 * 1024
_ACTION = "mobile.response_attachment.export"
_PREFIX = "mobile.response_attachment."
_CODES = frozenset({
    "arguments_invalid", "scope_changed", "response_unavailable", "attachment_unavailable",
    "attachment_unsupported", "storage_scope_mismatch", "source_missing", "source_size_invalid",
    "source_integrity_failed", "source_changed", "source_unavailable", "platform_unavailable",
    "destination_io_failed", "destination_not_empty_or_unknown", "sink_unavailable", "sink_consumed",
    "chunk_invalid", "copy_incomplete", "destination_unavailable", "destination_invalid",
})


class ResponseAttachmentExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    response_id: ResponseId
    attachment_id: AttachmentId
    expected_auth_session_id: str = Field(min_length=1, max_length=256)
    expected_generation: int = Field(ge=1)


class AttachmentExportError(RuntimeError):
    def __init__(self, code):
        self.code = code if code in _CODES else "source_unavailable"
        super().__init__(_PREFIX + self.code)


def failure_receipt(code, *, partial=False):
    """Fixed receipt for the bridge's pre-export identity failure as well."""
    code = code if code in _CODES else "source_unavailable"
    partial = bool(partial)
    return {"ok": False, "_host_error": {"code": _PREFIX + code,
        "retryable": False, "outcome_unknown": partial}, "partial": partial}


def _checkpoint(host, identity, scope, request, sink=None):
    try:
        with identity.authenticated_operation() as current:
            if (host.identity is not identity or host.scope != scope or host._closed
                    or scope.auth_session_id != request.expected_auth_session_id
                    or scope.auth_generation != request.expected_generation
                    or current.get("auth_session_id") != request.expected_auth_session_id
                    or current.get("generation") != request.expected_generation):
                raise AttachmentExportError("scope_changed")
            identity.authorize(scope, action=_ACTION)
    except Exception:
        raise AttachmentExportError("scope_changed") from None
    # Do not hold the identity lock while calling an external document provider.
    if sink is not None and _sink_call(sink, "isCurrent") is not True:
        raise AttachmentExportError("scope_changed")


def _sink_call(sink, method, *arguments):
    try:
        return getattr(sink, method)(*arguments)
    except Exception as error:
        message = str(error)
        for code in _CODES:
            if _PREFIX + code in message:
                raise AttachmentExportError(code) from None
        raise AttachmentExportError("destination_io_failed") from None


def _snapshot_stem(attachment):
    source = attachment.metadata.get("source")
    if source == "android_ordinary_document":
        return attachment.attachment_id
    digest = attachment.metadata.get("sha256")
    if (source in {"android_meme_delivery", "android_file_delivery", "android_system_image_delivery"} and isinstance(digest, str)
            and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
            and attachment.media_type.value == "image"
            and attachment.mime_type in {"image/png", "image/jpeg", "image/gif", "image/webp"}
            and all(not locator.temporary for locator in attachment.locators)):
        if source == "android_file_delivery" and attachment.mime_type != "image/png":
            raise AttachmentExportError("attachment_unsupported")
        if source == "android_system_image_delivery" and (
                attachment.mime_type != "image/jpeg" or type(attachment.size_bytes) is not int
                or not 0 < attachment.size_bytes <= 256 * 1024):
            raise AttachmentExportError("attachment_unsupported")
        return ("meme-" if source == "android_meme_delivery" else "file-") + digest
    raise AttachmentExportError("attachment_unsupported")


def _attachment_from_outbox(host, root, request, *, with_reference=False):
    try:
        config = RuntimeStateConfigStore().load()
        directory = Path(config.data_directory)
        directory = directory if directory.is_absolute() else root / directory
        config = config.model_copy(update={"data_directory": str(directory.resolve())})
        database_path = RuntimeStateConfigStore.database_path(config).resolve()
        if not database_path.is_relative_to(root):
            raise AttachmentExportError("storage_scope_mismatch")
        # A readonly URI neither creates a missing database nor initializes schemas.
        uri_path = str(database_path)
        if uri_path.startswith("\\\\?\\"):
            uri_path = uri_path[4:]
        with closing(sqlite3.connect(Path(uri_path).as_uri() + "?mode=ro", uri=True, timeout=0.25)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            database = _ReadonlyRunDatabase(connection)
            codec = PayloadCodec(config.compression_threshold_bytes, corrupted_code=HUB_STATE_DATABASE_FAILED,
                corrupted_message="Stored response is unavailable.")
            response = SQLiteResponseOutboxRepository(database, codec).inspect(request.response_id).response
            if response.response_id != request.response_id:
                raise AttachmentExportError("response_unavailable")
            record = SQLiteRunRepository(database, codec).get(response.run_id)
            try:
                _record_scope(host, record)
            except Exception:
                raise AttachmentExportError("scope_changed") from None
            selected = [item.attachment for item in response.items
                if isinstance(item, ResponseAttachmentItem) and item.attachment.attachment_id == request.attachment_id]
            if not selected or any(item != selected[0] for item in selected[1:]):
                raise AttachmentExportError("attachment_unavailable")
            attachment = selected[0]
    except AttachmentExportError:
        raise
    except Exception:
        raise AttachmentExportError("response_unavailable") from None
    size, digest = attachment.size_bytes, attachment.metadata.get("sha256")
    expected = root / "documents" / "deliveries" / (_snapshot_stem(attachment) + ".bin")
    if (len(attachment.locators) != 1 or attachment.locators[0].kind.value != "local_path"
            or attachment.locators[0].value != str(expected)
            or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
        raise AttachmentExportError("attachment_unsupported")
    if type(size) is not int or not 0 <= size <= MAX_BYTES:
        raise AttachmentExportError("source_size_invalid")
    return (size, digest, attachment) if with_reference else (size, digest)


def read_response_attachment(formal_host, request, *, max_bytes):
    """Read the same original owned snapshot for bounded local media preview."""
    identity, scope = formal_host.identity, formal_host.scope
    _checkpoint(formal_host, identity, scope, request)
    root = formal_host.database.path.parent.resolve()
    size, expected_digest, attachment = _attachment_from_outbox(formal_host, root, request, with_reference=True)
    _require_cached_source(identity, attachment, scope)
    if type(max_bytes) is not int or not 0 < size <= max_bytes:
        raise AttachmentExportError("source_size_invalid")
    with _snapshot_stream(root, _snapshot_stem(attachment)) as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != size:
            raise AttachmentExportError("source_size_invalid")
        content = source.read(size + 1)
        after = os.fstat(source.fileno())
        if len(content) != size or DocumentFiles._fingerprint(before) != DocumentFiles._fingerprint(after):
            raise AttachmentExportError("source_changed")
        if hashlib.sha256(content).hexdigest() != expected_digest:
            raise AttachmentExportError("source_integrity_failed")
    _checkpoint(formal_host, identity, scope, request)
    return attachment, content


def response_attachment_available(formal_host, request):
    identity, scope = formal_host.identity, formal_host.scope
    _checkpoint(formal_host, identity, scope, request)
    root = formal_host.database.path.parent.resolve()
    _, _, attachment = _attachment_from_outbox(formal_host, root, request, with_reference=True)
    from mobile_media_payload_cache import for_identity
    cache = for_identity(identity, scope=scope)
    available = cache is None or cache.inspect("deliveries/" + _snapshot_stem(attachment) + ".bin").get("expired") is not True
    _checkpoint(formal_host, identity, scope, request)
    return available


def _require_cached_source(identity, attachment, scope):
    from mobile_media_payload_cache import for_identity
    cache = for_identity(identity, scope=scope)
    if cache is not None:
        cache.require_available("deliveries/" + _snapshot_stem(attachment) + ".bin")


@contextmanager
def _snapshot_stream(root, snapshot_stem):
    """Read-only variant of the original pinned DocumentFiles dir-fd authority."""
    if not DocumentFiles.supported() or os.open not in os.supports_dir_fd:
        raise AttachmentExportError("platform_unavailable")
    descriptor = handle = None
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        descriptor = os.open(root, flags)
        for part in ("documents", "deliveries"):
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        handle = os.open(snapshot_stem + ".bin",
            os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
        stream = os.fdopen(handle, "rb")
        handle = None
        with stream:
            yield stream
    except AttachmentExportError:
        raise
    except FileNotFoundError:
        raise AttachmentExportError("source_missing") from None
    except OSError:
        raise AttachmentExportError("source_unavailable") from None
    finally:
        if handle is not None:
            os.close(handle)
        if descriptor is not None:
            os.close(descriptor)


def export_response_attachment(formal_host, payload_json, sink):
    """Resolve one original attachment; copy in bounded chunks to a native sink."""
    sink_entered = write_entered = finish_entered = False
    try:
        if not isinstance(payload_json, str) or len(payload_json) > 4096:
            raise AttachmentExportError("arguments_invalid")
        try:
            request = ResponseAttachmentExportRequest.model_validate_json(payload_json)
        except ValidationError:
            raise AttachmentExportError("arguments_invalid") from None
        identity, scope = formal_host.identity, formal_host.scope
        _checkpoint(formal_host, identity, scope, request)
        root = formal_host.database.path.parent.resolve()
        size, expected_digest, attachment = _attachment_from_outbox(formal_host, root, request, with_reference=True)
        _require_cached_source(identity, attachment, scope)
        with _snapshot_stream(root, _snapshot_stem(attachment)) as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != size:
                raise AttachmentExportError("source_size_invalid")
            _checkpoint(formal_host, identity, scope, request, sink)
            sink_entered = True
            _sink_call(sink, "begin", size)
            written, digest = 0, hashlib.sha256()
            while True:
                chunk = source.read(CHUNK_BYTES)
                if not chunk:
                    break
                if written + len(chunk) > size:
                    raise AttachmentExportError("source_changed")
                digest.update(chunk)
                material = AndroidKeystoreSecretStore._java_bytes(chunk)
                _checkpoint(formal_host, identity, scope, request, sink)
                write_entered = True
                if int(_sink_call(sink, "writeChunk", material)) != len(chunk):
                    raise AttachmentExportError("copy_incomplete")
                written += len(chunk)
            after = os.fstat(source.fileno())
            if (written != size or DocumentFiles._fingerprint(before) != DocumentFiles._fingerprint(after)
                    or not stat.S_ISREG(after.st_mode) or after.st_nlink != 1):
                raise AttachmentExportError("source_changed")
            if digest.hexdigest() != expected_digest:
                raise AttachmentExportError("source_integrity_failed")
            _checkpoint(formal_host, identity, scope, request, sink)
            finish_entered = True
            if int(_sink_call(sink, "finish")) != written:
                raise AttachmentExportError("copy_incomplete")
            _checkpoint(formal_host, identity, scope, request, sink)
            return {"ok": True, "response_id": request.response_id,
                "attachment_id": request.attachment_id, "size_bytes": written}
    except AttachmentExportError as error:
        return failure_receipt(error.code, partial=write_entered or finish_entered)
    except Exception:
        return failure_receipt("source_unavailable", partial=write_entered or finish_entered)
    finally:
        if sink_entered:
            try:
                sink.abort()
            except Exception:
                pass
