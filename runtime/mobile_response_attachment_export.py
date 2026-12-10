"""Local attachment actions authorized by the original outbox.

This is local authenticated reading, not a model/runtime admission. No locator,
destination URI or file bytes are returned to a model or accepted from payloads.
"""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import sqlite3
import stat

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.beichen_hub.contracts import AttachmentId, AttachmentReference, ResponseAttachmentItem, ResponseId
from core.beichen_hub.errors import HUB_STATE_DATABASE_FAILED
from core.beichen_hub.state_store.config import RuntimeStateConfigStore
from core.beichen_hub.state_store.response_outbox import SQLiteResponseOutboxRepository
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from core.beichen_hub.state_store.tool_execution_repository import SQLiteToolExecutionRepository
from core.beichen_hub.xingshi_graph.codec import PayloadCodec
from mobile_cold_start import _ReadonlyRunDatabase, _record_scope
from mobile_document_files import DocumentFileError, DocumentFiles, relative_parts
from mobile_identity import AndroidKeystoreSecretStore
from mobile_note_drafts import DRAFT_MIMES, MAX_BINARY_DRAFT_BYTES
from mobile_workspace_documents import SAVED_NOTE_SOURCE, SavedWorkspaceDocument, WorkspaceDocumentFiles


MAX_BYTES = 16 * 1024 * 1024
CHUNK_BYTES = 64 * 1024
_ACTION = "mobile.response_attachment.export"
_PREFIX = "mobile.response_attachment."
_LEGACY_NOTE_MIME = "application/octet-stream"
_CODES = frozenset({
    "arguments_invalid", "scope_changed", "response_unavailable", "attachment_unavailable",
    "attachment_unsupported", "storage_scope_mismatch", "source_missing", "source_size_invalid",
    "source_integrity_failed", "source_changed", "source_unavailable", "platform_unavailable",
    "destination_io_failed", "destination_not_empty_or_unknown", "sink_unavailable", "sink_consumed",
    "chunk_invalid", "copy_incomplete", "destination_unavailable", "destination_invalid",
    "saved_note_binding_changed", "saved_note_permission_lost", "saved_note_source_changed",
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


@dataclass(frozen=True)
class _ResolvedAttachment:
    attachment: AttachmentReference
    size: int
    digest: str
    saved_note: SavedWorkspaceDocument | None


def _delivery_describes_attachment(result, attachment, *, automatic=False):
    output, attachments = result.output, result.response_attachments
    if not isinstance(output, dict):
        return False
    if automatic:
        pair = output.get("delivery_pair")
        editions = ("final_notes", "review_checklist")
        if (output.get("state") != "saved" or output.get("readback_verified") is not True
                or output.get("format") != "docx" or output.get("edition") not in editions
                or not isinstance(pair, dict) or pair.get("status") != "prepared"):
            return False
        files = pair.get("files")
        if not isinstance(files, list) or len(files) != 2:
            return False
        own = files[editions.index(output["edition"])]
        if not isinstance(own, dict) or any(own.get(key) != output.get(key) for key in ("filename", "sha256", "size_bytes")):
            return False
    elif output.get("status") == "queued_for_delivery":
        files = output.get("files", [output])
    else:
        return False
    if automatic or "files" in output:
        if (not isinstance(files, list) or len(files) != 2 or len(attachments) != 2
                or len({item.attachment_id for item in attachments}) != 2 or attachment not in attachments):
            return False
    elif attachments != [attachment]:
        return False
    for file, item in zip(files, attachments, strict=True):
        origin = item.metadata.get(SAVED_NOTE_SOURCE)
        if (not isinstance(file, dict) or file.get("sha256") != item.metadata.get("sha256")
                or file.get("filename") != item.filename or type(file.get("size_bytes")) is not int
                or file["size_bytes"] != item.size_bytes or not isinstance(origin, dict)
                or origin.get("delivery_execution_id") != result.execution_id):
            return False
    return True


def _saved_note_from_delivery(database, codec, delivery, record, attachment):
    origin = attachment.metadata.get(SAVED_NOTE_SOURCE)
    if (not isinstance(origin, dict)
            or set(origin) != {"binding_id", "document_fingerprint", "delivery_execution_id"}
            or delivery.status.value != "delivered" or delivery.sent_at is None
            or attachment.metadata.get("source") != "android_ordinary_document"
            or attachment.media_type.value != "file" or attachment.mime_type not in {DRAFT_MIMES["docx"], _LEGACY_NOTE_MIME}
            or type(attachment.size_bytes) is not int or not 0 < attachment.size_bytes <= MAX_BINARY_DRAFT_BYTES
            or not isinstance(attachment.filename, str) or not attachment.filename.endswith(".docx")):
        return None
    from mobile_journal_notes import source_is_native_chat
    from mobile_journal_skill import EXPORT_ID
    event = record.root_event
    if (not source_is_native_chat(event) or delivery.response.reply_target != event.reply_target
            or delivery.response.inbound_event_id != event.event_id):
        return None
    fingerprint, execution = origin["document_fingerprint"], origin["delivery_execution_id"]
    if (not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None
            or not isinstance(execution, str) or re.fullmatch(r"exec_[0-9a-f]{32}", execution) is None):
        return None
    try:
        if len(relative_parts(attachment.filename)) != 1:
            return None
        path = WorkspaceDocumentFiles._reference(origin["binding_id"], attachment.filename)
        # The marker alone is not authority. Match the successful original
        # delivery tool or auto-pair export, under this outbox Run.
        run_id = record.state.run_id
        row = database.read_one(
            "SELECT tool_call_id FROM tool_executions WHERE execution_id=? AND run_id=? AND status='completed'",
            (execution, run_id))
        if row is None:
            return None
        result = SQLiteToolExecutionRepository(database, codec).lookup_by_identity(run_id, row["tool_call_id"])
    except (RuntimeError, ValueError, sqlite3.Error):
        return None
    if (result is None or result.execution_id != execution or result.run_id != run_id
            or result.capability_id not in {"beichen.android.documents.deliver_file", EXPORT_ID}
            or result.status.value != "succeeded"
            or not _delivery_describes_attachment(result, attachment, automatic=result.capability_id == EXPORT_ID)):
        return None
    return SavedWorkspaceDocument(path, fingerprint, attachment.metadata["sha256"])


def _attachment_from_outbox(host, root, request, *, allow_saved_note=False):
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
            delivery = SQLiteResponseOutboxRepository(database, codec).inspect(request.response_id)
            response = delivery.response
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
            size, digest = attachment.size_bytes, attachment.metadata.get("sha256")
            expected = root / "documents" / "deliveries" / (_snapshot_stem(attachment) + ".bin")
            if (len(attachment.locators) != 1 or attachment.locators[0].kind.value != "local_path"
                    or attachment.locators[0].value != str(expected)
                    or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
                raise AttachmentExportError("attachment_unsupported")
            if type(size) is not int or not 0 <= size <= MAX_BYTES:
                raise AttachmentExportError("source_size_invalid")
            source = _saved_note_from_delivery(database, codec, delivery, record, attachment) if allow_saved_note else None
            return _ResolvedAttachment(attachment, size, digest, source)
    except AttachmentExportError:
        raise
    except Exception:
        raise AttachmentExportError("response_unavailable") from None


def read_response_attachment(formal_host, request, *, max_bytes):
    """Read the immutable snapshot for bounded local media preview."""
    identity, scope = formal_host.identity, formal_host.scope
    def checkpoint():
        _checkpoint(formal_host, identity, scope, request)

    checkpoint()
    root = formal_host.database.path.parent.resolve()
    resolved = _attachment_from_outbox(formal_host, root, request)
    size = resolved.size
    if type(max_bytes) is not int or not 0 < size <= max_bytes:
        raise AttachmentExportError("source_size_invalid")
    with _attachment_stream(formal_host, root, request, resolved, None, checkpoint) as (source, before):
        content = source.read(size + 1)
        if len(content) != size or not _same_snapshot(source, before):
            raise AttachmentExportError("source_changed")
        if hashlib.sha256(content).hexdigest() != resolved.digest:
            raise AttachmentExportError("source_integrity_failed")
    checkpoint()
    return resolved.attachment, content


def response_attachment_availability(formal_host, request, *, documents_port=None):
    identity, scope = formal_host.identity, formal_host.scope
    def checkpoint():
        _checkpoint(formal_host, identity, scope, request)

    checkpoint()
    root = formal_host.database.path.parent.resolve()
    resolved = _attachment_from_outbox(formal_host, root, request, allow_saved_note=documents_port is not None)
    if resolved.saved_note is not None and resolved.attachment.mime_type == _LEGACY_NOTE_MIME:
        # An old generic card gets a DOCX MIME only for the verified original.
        with _attachment_stream(formal_host, root, request, resolved, documents_port, checkpoint) as (source, before):
            if before is not None and (hashlib.sha256(source.read(resolved.size + 1)).hexdigest() != resolved.digest
                    or not _same_snapshot(source, before)):
                raise AttachmentExportError("source_integrity_failed")
        checkpoint()
        return {"available": True, "verified_mime_type": DRAFT_MIMES["docx"]}
    from mobile_media_payload_cache import for_identity
    cache = for_identity(identity, scope=scope)
    status = cache.inspect("deliveries/" + _snapshot_stem(resolved.attachment) + ".bin") if cache is not None else {}
    available = status.get("expired") is not True
    if resolved.saved_note is not None and (not available or status.get("available") is False):
        # No copy or hash here. The actual open/save still rechecks the original bytes.
        _saved_note_payload(formal_host, root, request, resolved, documents_port, checkpoint, read=False)
        available = True
    checkpoint()
    return {"available": available}


def response_attachment_available(formal_host, request, *, documents_port=None):
    return response_attachment_availability(formal_host, request, documents_port=documents_port)["available"]


def _require_cached_source(identity, attachment, scope):
    from mobile_media_payload_cache import for_identity
    cache = for_identity(identity, scope=scope)
    if cache is not None:
        cache.require_available("deliveries/" + _snapshot_stem(attachment) + ".bin")


def _saved_note_payload(host, root, request, resolved, native, checkpoint, *, read):
    workspace = WorkspaceDocumentFiles(root / "documents", host.identity.library_path, native,
        request.expected_auth_session_id, request.expected_generation)

    def cancelled():
        checkpoint()
        return False

    try:
        operation = workspace.read_saved_note if read else workspace.check_saved_note
        return operation(resolved.saved_note, resolved.size, cancelled=cancelled)
    except DocumentFileError as error:
        # Distinguish a real authorization change without propagating provider messages or identifiers.
        checkpoint()
        code = error.code.removeprefix("mobile.documents.")
        if code == "binding_changed":
            raise AttachmentExportError("saved_note_binding_changed") from None
        if code in {"authorization_required", "system_permission_denied", "system_permission_changed"}:
            raise AttachmentExportError("saved_note_permission_lost") from None
        if code in {"delivery_source_changed", "document_source_changed", "file_not_found", "resource_outside_tree",
                "file_not_readable_text", "name_conflict"}:
            raise AttachmentExportError("saved_note_source_changed") from None
        if code == "scope_changed":
            raise AttachmentExportError("scope_changed") from None
        raise AttachmentExportError("source_unavailable") from None


def _same_snapshot(source, before):
    if before is None:
        return True  # In-memory bytes were verified against the authoritative delivery digest.
    after = os.fstat(source.fileno())
    return (stat.S_ISREG(after.st_mode) and after.st_nlink == 1
        and DocumentFiles._fingerprint(before) == DocumentFiles._fingerprint(after))


@contextmanager
def _attachment_stream(host, root, request, resolved, documents_port, checkpoint):
    from mobile_media_payload_cache import EXPIRED
    with ExitStack() as stack:
        try:
            _require_cached_source(host.identity, resolved.attachment, host.scope)
            source = stack.enter_context(_snapshot_stream(root, _snapshot_stem(resolved.attachment)))
        except RuntimeError as error:
            missing = (isinstance(error, AttachmentExportError) and error.code == "source_missing") or str(error) == EXPIRED
            if not missing or resolved.saved_note is None:
                raise
            content = _saved_note_payload(host, root, request, resolved, documents_port, checkpoint, read=True)
            with BytesIO(content) as verified:
                yield verified, None
            return
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != resolved.size:
            raise AttachmentExportError("source_size_invalid")
        yield source, before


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


def export_response_attachment(formal_host, payload_json, sink, *, documents_port=None):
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
        resolved = _attachment_from_outbox(formal_host, root, request, allow_saved_note=documents_port is not None)
        size = resolved.size

        def checkpoint():
            _checkpoint(formal_host, identity, scope, request, sink)

        with _attachment_stream(formal_host, root, request, resolved, documents_port, checkpoint) as (source, before):
            checkpoint()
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
            if written != size or not _same_snapshot(source, before):
                raise AttachmentExportError("source_changed")
            if digest.hexdigest() != resolved.digest:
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
