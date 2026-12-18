"""The existing document tools over one explicitly selected SAF module directory.

Unqualified historical references remain private. New publications return a
binding-qualified reference, so changing the selected folder cannot retarget it.
Only archive extraction stages temporary files; normal document pages use the
read-only descriptor supplied by Android's ContentResolver directly.
"""
import base64
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import json
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time

from mobile_document_files import DocumentFiles, DocumentFileError, MAX_TEXT_BYTES, relative_parts
from mobile_note_drafts import DRAFT_MIMES, NoteToolError, build_text_docx
from mobile_office_formats import OFFICE_MIMES, office_payload, requires_document_writer


_PREFIX = "workfolder:"
_BINDING = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_AUTHORIZATION = {"authorization_required", "write_authorization_required", "system_permission_denied",
                  "system_write_permission_denied", "storage_unavailable"}
_EDIT_OPERATIONS = {"read_text_for_update", "update_text", "append_text"}
_DOCUMENT_WRITERS = {"create_docx", "create_office"}
_MUTATING = _DOCUMENT_WRITERS | {"create_text", "create_directory", "publish_directory", "delete", "update_text", "append_text"}
_REVISION = re.compile(r"^[0-9a-f]{64}$")
SAVED_NOTE_SOURCE = "android_saved_note_v1"


@dataclass(frozen=True)
class WorkspaceDeleteCandidate:
    path: str
    snapshot_json: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class SavedWorkspaceDocument:
    path: str
    document_fingerprint: str
    sha256: str

    def attachment_origin(self, execution_id):
        binding, _ = WorkspaceDocumentFiles._split(self.path)
        return {"binding_id": binding, "document_fingerprint": self.document_fingerprint,
            "delivery_execution_id": str(execution_id)}

    @classmethod
    def from_readback(cls, result):
        name = result["filename"]
        fingerprint, digest = result.get("document_fingerprint"), result.get("sha256")
        if not all(isinstance(value, str) and _REVISION.fullmatch(value) for value in (fingerprint, digest)):
            return None
        try:
            if len(relative_parts(name)) == 1:
                return cls(WorkspaceDocumentFiles._reference(result.get("binding_id"), name), fingerprint, digest)
        except DocumentFileError:
            pass
        return None


class WorkspaceDocumentFiles:
    def __init__(self, root, library_path, native_port, session, generation):
        self.legacy = DocumentFiles(root, library_path)
        self.native, self.session, self.generation = native_port, session, generation
        self.software = None

    def bind_software(self, host):
        from mobile_software_documents import SoftwareDocuments
        self.software = SoftwareDocuments(host, self.native, self.legacy)

    def authorized_context(self, context):
        return self.software.authorized_context(context) if self.software is not None else nullcontext()

    def payload_owner(self, cache, lease, scope):
        return self.legacy.payload_owner(cache, lease, scope)

    def supported(self):
        return self.legacy.supported()

    @property
    def root(self):
        return self.legacy.root

    @property
    def library_path(self):
        return self.legacy.library_path

    def _call(self, operation, arguments, *, cancelled=None):
        method = getattr(self.native, "documentCallJson", None)
        if not callable(method):
            raise DocumentFileError("storage_unavailable", known_no_effect=True, message=
                "请到易辰框架权限授权北辰工作文件夹；普通新文件不会回退到私有目录。")
        signal, finished, native_thread = None, None, None
        cancellation_sent = False

        def stopped():
            try:
                return cancelled is not None and bool(cancelled())
            except Exception:
                return True

        if cancelled is not None:
            if stopped():
                raise DocumentFileError("cancelled", known_no_effect=True)
            factory = getattr(self.native, "newDocumentCancellation", None)
            if not callable(factory):
                raise DocumentFileError("cancellation_unavailable", known_no_effect=True)
            signal, finished = factory(), threading.Event()
            if not callable(getattr(signal, "cancel", None)):
                raise DocumentFileError("cancellation_unavailable", known_no_effect=True)

        try:
            inputs = (self.session, self.generation, operation,
                json.dumps(arguments, ensure_ascii=False, separators=(",", ":")))
            if signal is None:
                raw = str(method(*inputs))
            else:
                outcome = {}

                def invoke_native():
                    try:
                        outcome["value"] = method(*inputs, signal)
                    except BaseException as error:
                        outcome["error"] = error
                    finally:
                        finished.set()

                native_thread = threading.Thread(target=invoke_native, daemon=True, name="android-document-io")
                native_thread.start()
                # The original callback may reenter the caller's identity RLock.
                while not finished.wait(0.05):
                    if stopped():
                        cancellation_sent = True
                        signal.cancel()
                        if not finished.wait(.1):
                            raise DocumentFileError("cancelled", known_no_effect=operation not in _MUTATING)
                        break
                if "error" in outcome:
                    raise outcome["error"]
                raw = str(outcome["value"])
            if len(raw.encode("utf-8")) > 128 * 1024:
                raise ValueError("result limit")
            value = json.loads(raw)
        except DocumentFileError:
            raise
        except Exception:
            raise DocumentFileError("native_unavailable", known_no_effect=operation in
                {"status", "describe", "list", "prepare_delete", "read_text_for_update"}) from None
        finally:
            if native_thread is not None and native_thread.ident is not None:
                if not finished.is_set() and not cancellation_sent:
                    try:
                        signal.cancel()
                    except Exception:
                        pass
                native_thread.join(timeout=.1)
        if not isinstance(value, dict):
            raise DocumentFileError("native_result_invalid")
        if value.get("ok") is not True:
            code = str(value.get("error_code", "mobile.documents.storage_unavailable")).removeprefix("mobile.documents.")
            details = None
            if operation in _EDIT_OPERATIONS or operation in _DOCUMENT_WRITERS:
                if (operation in _DOCUMENT_WRITERS and value.get("ok") is not False
                        or type(value.get("outcome_unknown")) is not bool or not isinstance(value.get("error_code"), str)
                        or re.fullmatch(r"mobile\.documents\.[a-z_]{1,80}", value["error_code"]) is None):
                    raise DocumentFileError("native_result_invalid", known_no_effect=operation == "read_text_for_update")
            if operation in _EDIT_OPERATIONS:
                details = {"atomic_against_external_apps": False}
                recovery = value.get("recovery_paths", [])
                try:
                    details["recovery_paths"] = self._edit_recovery_paths(arguments["binding_id"], arguments["path"], recovery)
                except DocumentFileError:
                    raise DocumentFileError("native_result_invalid", known_no_effect=operation == "read_text_for_update") from None
                if value.get("outcome_unknown") is True:
                    details["do_not_retry"] = True
            raise DocumentFileError(code, known_no_effect=value.get("outcome_unknown") is not True,
                message="请到易辰框架权限为北辰工作文件夹选择目录或补充原目录读写授权。" if code in _AUTHORIZATION else
                    "文本版本已变化；请重新读取当前原文与revision，再决定修改。" if code == "revision_conflict" else
                    "存在待检查的文本恢复件；先沿原文档读取/列表核查，不要重复保存或自动删除恢复件。" if code == "text_recovery_required" else None,
                details=details)
        if not isinstance(value.get("data"), dict):
            raise DocumentFileError("native_result_invalid")
        if stopped():
            raise DocumentFileError("cancelled", known_no_effect=operation not in _MUTATING)
        return value["data"]

    @classmethod
    def _edit_recovery_paths(cls, binding, path, values):
        if not isinstance(values, list) or len(values) > 16 or any(not isinstance(item, str) for item in values):
            raise DocumentFileError("native_result_invalid")
        parent = relative_parts(path)[:-1]
        prefix = "yichen-edit-" + hashlib.sha256(relative_parts(path)[-1].encode("utf-8")).hexdigest()[:24] + "-"
        result = []
        for item in values:
            parts = relative_parts(item)
            if (parts[:-1] != parent or not parts[-1].startswith(prefix)
                    or not re.fullmatch(r"yichen-edit-[0-9a-f]{24}-[0-9a-f]{32}\.(?:pending|recovery)\.txt", parts[-1])):
                raise DocumentFileError("native_result_invalid")
            result.append(cls._reference(binding, item))
        return result

    def _edit_text(self, operation, arguments, *, cancelled):
        try:
            qualified = self._split(arguments["path"])
            if qualified is None or not qualified[1]:
                raise DocumentFileError("workfolder_reference_required", known_no_effect=True)
            binding, relative = qualified
            if operation == "read_text_for_update":
                if set(arguments) - {"path", "offset", "max_chars", "expected_revision"}:
                    raise DocumentFileError("arguments_invalid")
                offset, maximum = arguments.get("offset", 0), arguments.get("max_chars", 16000)
                if type(offset) is not int or offset < 0 or type(maximum) is not int or not 1 <= maximum <= 32768:
                    raise DocumentFileError("arguments_invalid")
                revision = arguments.get("expected_revision")
                if (offset > 0 and revision is None or revision is not None and
                        (not isinstance(revision, str) or _REVISION.fullmatch(revision) is None)):
                    raise DocumentFileError("arguments_invalid")
                inputs = {"binding_id": binding, "path": relative, "offset": offset, "max_chars": maximum, "expected_revision": revision}
            else:
                if set(arguments) != {"path", "text", "expected_revision"}:
                    raise DocumentFileError("arguments_invalid")
                text, revision = arguments["text"], arguments["expected_revision"]
                if (not isinstance(text, str) or "\x00" in text or len(text.encode("utf-8")) > MAX_TEXT_BYTES
                        or not isinstance(revision, str) or _REVISION.fullmatch(revision) is None):
                    raise DocumentFileError("arguments_invalid")
                inputs = {**arguments, "binding_id": binding, "path": relative}
        except (DocumentFileError, UnicodeError) as error:
            if isinstance(error, DocumentFileError):
                error.known_no_effect = True
                raise
            raise DocumentFileError("arguments_invalid", known_no_effect=True) from None
        result = self._call(operation, inputs, cancelled=cancelled)
        common = {"path", "state", "revision", "size_bytes", "source_encoding", "recovery_paths", "atomic_against_external_apps"}
        expected = common | ({"read_source", "format", "offset", "offset_unit", "text", "next_offset"}
            if operation == "read_text_for_update" else {"updated"})
        if (set(result) != expected or result["path"] != relative or not isinstance(result["revision"], str)
                or _REVISION.fullmatch(result["revision"]) is None or type(result["size_bytes"]) is not int
                or not 0 <= result["size_bytes"] <= MAX_TEXT_BYTES or result["source_encoding"] not in ("utf-8", "utf-8-sig")
                or result["atomic_against_external_apps"] is not False):
            raise DocumentFileError("native_result_invalid", known_no_effect=operation == "read_text_for_update")
        if operation == "read_text_for_update":
            if (result["state"] not in ("ready", "recovery_required") or result["read_source"] not in ("current", "recovery")
                    or result["format"] != "utf-8" or result["offset_unit"] != "extracted_characters"
                    or type(result["offset"]) is not int or result["offset"] != offset
                    or not isinstance(result["text"], str) or len(result["text"]) > maximum
                    or result["next_offset"] is not None and (type(result["next_offset"]) is not int
                        or result["next_offset"] <= offset or result["next_offset"] != offset + len(result["text"])
                        or result["next_offset"] > MAX_TEXT_BYTES)):
                raise DocumentFileError("native_result_invalid", known_no_effect=True)
            if revision is not None and result["revision"] != revision:
                raise DocumentFileError("revision_conflict", known_no_effect=True)
        elif result["state"] not in ("saved", "unchanged", "saved_cleanup_required") or type(result["updated"]) is not bool:
            raise DocumentFileError("native_result_invalid")
        recovery = self._edit_recovery_paths(binding, relative, result["recovery_paths"])
        if operation != "read_text_for_update" and (
                (result["state"] == "unchanged") != (result["updated"] is False)
                or (result["state"] == "saved_cleanup_required") != bool(recovery)):
            raise DocumentFileError("native_result_invalid")
        if operation == "read_text_for_update" and (result["state"] == "recovery_required") != bool(recovery):
            raise DocumentFileError("native_result_invalid", known_no_effect=True)
        return {**result, "path": self._reference(binding, relative), "recovery_paths": recovery}

    @staticmethod
    def _split(path):
        if not isinstance(path, str):
            raise DocumentFileError("path_invalid", known_no_effect=True)
        if not path.startswith(_PREFIX):
            return None
        binding, separator, relative = path[len(_PREFIX):].partition("/")
        if not _BINDING.fullmatch(binding):
            raise DocumentFileError("path_invalid", known_no_effect=True)
        relative_parts(relative, root_allowed=True)
        return binding, relative if separator else ""

    @staticmethod
    def _reference(binding, path=""):
        if not isinstance(binding, str) or not _BINDING.fullmatch(binding):
            raise DocumentFileError("binding_invalid", known_no_effect=True)
        value = _PREFIX + binding + ("/" + path if path else "")
        if len(value.encode("utf-8")) > 512:
            raise DocumentFileError("path_invalid", known_no_effect=True)
        return value

    def _destination(self, path, *, cancelled=None):
        qualified = self._split(path)
        if qualified is not None:
            binding, relative = qualified
        else:
            relative_parts(path)
            state = self._call("status", {}, cancelled=cancelled)
            if state.get("state") != "ready":
                raise DocumentFileError(state.get("state", "authorization_required"), known_no_effect=True,
                    message="请到易辰框架权限为北辰工作文件夹补充读写授权；不会改写旧私有目录。")
            binding, relative = state["binding_id"], path
        relative_parts(relative)
        self._reference(binding, relative)
        return binding, relative

    def _create_document(self, operation, arguments, *, cancelled):
        docx = operation == "create_docx"
        if docx and set(arguments) != {"path", "title", "text"}:
            raise DocumentFileError("arguments_invalid", known_no_effect=True)
        path = arguments["path"]
        try:
            qualified = self._split(path)
            parts = relative_parts(qualified[1] if qualified is not None else path)
        except DocumentFileError:
            raise DocumentFileError("path_invalid", known_no_effect=True) from None
        filename = parts[-1]
        if docx and not filename.casefold().endswith(".docx"):
            raise DocumentFileError("docx_format_required", known_no_effect=True)
        if filename.strip() != filename or any(character in filename for character in '*?"<>|'):
            raise DocumentFileError("path_invalid", known_no_effect=True)
        payload = {} if docx else office_payload(filename, arguments)
        binding, target = self._destination(path, cancelled=cancelled)
        reference = self._reference(binding, target)
        if docx:
            try:
                content = build_text_docx(arguments["title"], arguments["text"])
            except NoteToolError as error:
                raise DocumentFileError(error.code, known_no_effect=True) from None
            payload = {"docx_base64": base64.b64encode(content).decode("ascii")}
        result = self._call(operation, {"binding_id": binding, "path": target, **payload}, cancelled=cancelled)
        if (set(result) != {"binding_id", "path", "created", "readback_verified", "size_bytes", "sha256"}
                or result["binding_id"] != binding or result["path"] != target or result["created"] is not True
                or result["readback_verified"] is not True or type(result["size_bytes"]) is not int
                or not 0 < result["size_bytes"] <= 4 * 1024 * 1024
                or not isinstance(result["sha256"], str) or not _REVISION.fullmatch(result["sha256"])
                or docx and (result["size_bytes"] != len(content) or result["sha256"] != hashlib.sha256(content).hexdigest())):
            raise DocumentFileError("native_result_invalid")
        fmt, digest = ("docx" if docx else payload["format"]), result["sha256"]
        return {"created": True, "readback_verified": True, "path": reference, "filename": filename,
            "format": fmt, "mime_type": DRAFT_MIMES["docx"] if docx else OFFICE_MIMES[fmt],
            "size_bytes": result["size_bytes"], "sha256": digest,
            "delivery": {"tool": "android_documents_deliver_file",
                "arguments": {"path": reference, "expected_sha256": digest}}}

    @staticmethod
    def _match_saved_document(frozen, saved_document, *, expected_size=None):
        uri = frozen.get("uri")
        if (not isinstance(uri, str)
                or hashlib.sha256(uri.encode("utf-8")).hexdigest() != saved_document.document_fingerprint
                or (expected_size is not None and
                    (type(frozen.get("size_bytes")) is not int or frozen["size_bytes"] != expected_size))):
            raise DocumentFileError("delivery_source_changed", known_no_effect=True,
                details={"delivery_check": "saved_document_changed"},
                message="已校验保存的文件现已变更，未发送附件。请用户核对保存位置，不要改找同名文件。")

    def check_saved_note(self, document, expected_size, *, cancelled):
        binding, path = self._split(document.path)
        frozen = self._call("describe", {"binding_id": binding, "path": path}, cancelled=cancelled)
        self._match_saved_document(frozen, document, expected_size=expected_size)

    def read_saved_note(self, document, expected_size, *, cancelled):
        from mobile_note_drafts import MAX_BINARY_DRAFT_BYTES
        if type(expected_size) is not int or not 0 < expected_size <= MAX_BINARY_DRAFT_BYTES:
            raise DocumentFileError("delivery_source_changed", known_no_effect=True)
        binding, path = self._split(document.path)
        with self._source(binding, path, cancelled, cancellable_open=True, for_delivery=True,
                saved_document=document, expected_size=expected_size) as (stream, unchanged):
            if os.fstat(stream.fileno()).st_size != expected_size:
                raise DocumentFileError("delivery_source_changed", known_no_effect=True)
            content = stream.read(expected_size + 1)
            if (len(content) != expected_size or hashlib.sha256(content).hexdigest() != document.sha256
                    or not unchanged()):
                raise DocumentFileError("delivery_source_changed", known_no_effect=True)
            return content

    @contextmanager
    def _source(self, binding, path, cancelled, *, cancellable_open=False, for_delivery=False,
            saved_document=None, expected_size=None):
        cancel = cancelled if cancelled is not None else lambda: False
        describe_arguments = {"binding_id": binding, "path": path}
        frozen = self._call("describe", describe_arguments, cancelled=cancelled)
        if saved_document is not None:
            self._match_saved_document(frozen, saved_document, expected_size=expected_size)
        descriptor = None
        opener = None
        try:
            if cancel():
                raise DocumentFileError("cancelled", known_no_effect=True)
            open_arguments = (self.session, self.generation, binding, path, frozen["uri"])
            if cancellable_open:
                signal = self.native.newDocumentCancellation()
                finished = threading.Event()
                deadline = time.monotonic() + 20
                failure = None
                handoff = threading.Lock()
                abandoned = False

                def open_source():
                    nonlocal descriptor, failure
                    try:
                        opened = self.native.openWorkspaceDocument(*open_arguments, signal)
                        with handoff:
                            if not abandoned:
                                descriptor = opened
                                return
                        opened.close()
                    except BaseException as error:
                        failure = error
                    finally:
                        finished.set()

                opener = threading.Thread(target=open_source, daemon=True, name="android-document-source-open")
                opener.start()
                # Poll authority on the caller, which can already hold the identity RLock.
                while not finished.wait(.05):
                    if time.monotonic() >= deadline or cancel():
                        signal.cancel()
                        raise DocumentFileError("cancelled", known_no_effect=True)
                if signal.isCanceled() or cancel() or time.monotonic() >= deadline:
                    raise DocumentFileError("cancelled", known_no_effect=True)
                if failure is not None:
                    raise failure
            else:
                descriptor = self.native.openWorkspaceDocument(*open_arguments)
            handle = os.dup(int(descriptor.getFd()))
        except DocumentFileError:
            raise
        except Exception:
            raise DocumentFileError("read_unavailable", known_no_effect=True) from None
        finally:
            if opener is not None and opener.ident is not None:
                if not finished.is_set() and not signal.isCanceled():
                    signal.cancel()
                with handoff:
                    abandoned = True
                opener.join(timeout=.1)
            if descriptor is not None:
                descriptor.close()
        with os.fdopen(handle, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not stream.seekable():
                raise DocumentFileError("provider_seek_unsupported", known_no_effect=True)
            # A provider may return a shared descriptor with a nonzero offset.
            stream.seek(0)

            def unchanged():
                if cancel() or self.legacy._fingerprint(before) != self.legacy._fingerprint(os.fstat(stream.fileno())):
                    return False
                try:
                    current = self._call("describe", describe_arguments, cancelled=cancelled)
                except DocumentFileError as error:
                    if for_delivery and error.code in {"mobile.documents.binding_changed", "mobile.documents.file_not_found",
                            "mobile.documents.document_source_changed"}:
                        return False
                    raise
                if for_delivery:
                    # SAF can refresh last_modified without changing the source file.
                    return all(current.get(key) == frozen.get(key) for key in (
                        "binding_id", "path", "uri", "parent_uri", "name", "size_bytes"))
                return current == frozen

            yield stream, unchanged
            # A delivery already checked the source before publishing its private copy.
            if not for_delivery and not unchanged():
                raise DocumentFileError("document_source_changed", known_no_effect=True)

    def invoke(self, operation, arguments, *, cancelled=None, saved_document=None):
        cancel = cancelled if cancelled is not None else lambda: False
        if not isinstance(arguments, dict) or "path" not in arguments:
            raise DocumentFileError("arguments_invalid", known_no_effect=True)
        path = arguments["path"]
        if saved_document is not None and (operation != "deliver_file" or path != saved_document.path
                or self._split(path) is None):
            raise DocumentFileError("arguments_invalid", known_no_effect=True)
        if operation in _DOCUMENT_WRITERS:
            return self._create_document(operation, arguments, cancelled=cancelled)
        if operation == "create_text" and requires_document_writer(path):
            raise DocumentFileError("text_format_unsupported", known_no_effect=True)
        expected_sha256 = arguments.get("expected_sha256")
        if "expected_sha256" in arguments and (operation != "deliver_file" or saved_document is not None
                or self._split(path) is None or not isinstance(expected_sha256, str)
                or _REVISION.fullmatch(expected_sha256) is None or set(arguments) != {"path", "expected_sha256"}):
            raise DocumentFileError("arguments_invalid", known_no_effect=True)
        if operation in _EDIT_OPERATIONS:
            if cancel():
                raise DocumentFileError("cancelled", known_no_effect=True)
            return self._edit_text(operation, arguments, cancelled=cancelled)
        if self.software is not None and self.software.handles(path):
            return self.software.invoke(operation, arguments, cancelled=cancelled)
        qualified = self._split(path)
        if cancel():
            raise DocumentFileError("cancelled", known_no_effect=True)
        if operation == "archive_extract":
            binding, target = self._destination(arguments["target_directory"], cancelled=cancelled)
            files = _WorkspaceArchiveFiles(self, binding, target, cancelled=cancelled)
            result = files.invoke(operation, {**arguments, "target_directory": target}, cancelled=cancel)
            return {**result, "target_directory": self._reference(binding, target)}
        if operation in {"create_text", "create_directory"}:
            expected = {"path", "text"} if operation == "create_text" else {"path"}
            if set(arguments) != expected:
                raise DocumentFileError("arguments_invalid", known_no_effect=True)
            binding, target = self._destination(path, cancelled=cancelled)
            result = self._call(operation, {**arguments, "binding_id": binding, "path": target}, cancelled=cancelled)
            return {**result, "path": self._reference(binding, target)}
        if operation == "list" and path == "":
            # Explicitly requested legacy visibility, not automatic copying or grant guessing.
            legacy = self.legacy.invoke("list", arguments, cancelled=cancel)
            if self.software is not None:
                reference = self.software.root_reference()
                if reference is not None:
                    legacy["software_business_root"] = reference
            try:
                state = self._call("status", {}, cancelled=cancelled)
            except DocumentFileError as error:
                state = {"state": error.code.removeprefix("mobile.documents.")}
            if state.get("state") not in {"ready", "write_authorization_required"}:
                return {**legacy, "workfolder_state": state.get("state", "authorization_required"),
                    "workfolder_message": "请到框架权限授权北辰工作文件夹；这里只列出保留的旧私有文件。"}
            qualified = state["binding_id"], ""
        else:
            legacy = None
        if qualified is None:
            return self.legacy.invoke(operation, arguments, cancelled=cancel)
        binding, relative = qualified
        reference = self._reference(binding, relative)
        if operation == "list":
            if set(arguments) - {"path", "after_name", "limit"}:
                raise DocumentFileError("arguments_invalid", known_no_effect=True)
            result = self._call("list", {"binding_id": binding, "path": relative,
                "after_name": arguments.get("after_name"), "limit": arguments.get("limit", 20)}, cancelled=cancelled)
            for item in result["entries"]:
                item["path"] = self._reference(binding, "/".join(filter(None, (relative, item["name"]))))
            return {**result, "path": reference, **({"legacy_private": legacy} if legacy is not None else {})}
        if operation not in {"read_text", "read_text_page", "read_document", "deliver_file"}:
            raise DocumentFileError("archive_source_invalid", known_no_effect=True)
        allowed = ({"path", "media_type", "filename", "expected_sha256"} if operation == "deliver_file" else
            {"path"} if operation == "read_text" else {"path", "offset", "max_chars", "encoding", "page"})
        if set(arguments) - allowed:
            raise DocumentFileError("arguments_invalid", known_no_effect=True)
        completed = False
        try:
            for_delivery = operation == "deliver_file"
            with self._source(binding, relative, cancelled, cancellable_open=for_delivery,
                    for_delivery=for_delivery, saved_document=saved_document) as (stream, unchanged):
                if for_delivery:
                    result = self.legacy.deliver_stream(arguments, relative_parts(relative), stream,
                        cancelled=cancel, unchanged=unchanged,
                        expected_sha256=saved_document.sha256 if saved_document is not None else expected_sha256)
                    completed = True
                    return result
                if operation == "read_text":
                    data = stream.read(MAX_TEXT_BYTES + 1)
                    if len(data) > MAX_TEXT_BYTES:
                        raise DocumentFileError("text_too_large", known_no_effect=True)
                    return {"path": reference, "text": data.decode("utf-8"), "size_bytes": len(data)}
                from mobile_document_readers import read_stream_page
                result = read_stream_page(stream, Path(relative).suffix if operation == "read_document" else ".txt",
                    offset=arguments.get("offset", 0), max_chars=arguments.get("max_chars", 16000),
                    page=arguments.get("page", 1), encoding=arguments.get("encoding", "auto"), cancelled=cancel)
                return {"path": reference, "size_bytes": os.fstat(stream.fileno()).st_size, **result}
        except DocumentFileError as error:
            if completed:
                error.known_no_effect = False
            raise
        except (OSError, UnicodeError):
            raise DocumentFileError("read_unavailable", known_no_effect=not completed) from None

    def prepare_delete(self, path, *, cancelled=None):
        cancel = cancelled if cancelled is not None else lambda: False
        if self.software is not None and self.software.handles(path):
            return self.software.prepare_delete(path, cancelled=cancelled)
        qualified = self._split(path)
        if qualified is None:
            return self.legacy.prepare_delete(path, cancelled=cancel)
        if cancel():
            raise DocumentFileError("cancelled", known_no_effect=True)
        binding, relative = qualified
        frozen = self._call("prepare_delete", {"binding_id": binding, "path": relative}, cancelled=cancelled)
        return WorkspaceDeleteCandidate(path, json.dumps(frozen, sort_keys=True, separators=(",", ":")),
            frozen["sha256"], frozen["size_bytes"])

    def delete_file(self, candidate, *, cancelled=None):
        cancel = cancelled if cancelled is not None else lambda: False
        if self.software is not None:
            from mobile_software_documents import SoftwareDeleteCandidate
            if isinstance(candidate, SoftwareDeleteCandidate):
                return self.software.delete_file(candidate, cancelled=cancelled)
        if not isinstance(candidate, WorkspaceDeleteCandidate):
            return self.legacy.delete_file(candidate, cancelled=cancel)
        if cancel():
            raise DocumentFileError("cancelled", known_no_effect=True)
        binding, relative = self._split(candidate.path)
        result = self._call("delete", {"binding_id": binding, "path": relative,
            "candidate": json.loads(candidate.snapshot_json)}, cancelled=cancelled)
        return {**result, "path": candidate.path}


class _WorkspaceArchiveFiles(DocumentFiles):
    def __init__(self, owner, binding, target, *, cancelled=None):
        super().__init__(owner.legacy.root, owner.legacy.library_path)
        self.owner, self.binding, self.target = owner, binding, target
        self.cancelled = cancelled

    def _extract_archive(self, archive, entries, nodes, total, target, unchanged, cancelled):
        for _, parts, _ in entries:
            try:
                combined = "/".join((*self.target.split("/"), *parts))
                relative_parts(combined)
                self.owner._reference(self.binding, combined)
            except DocumentFileError:
                raise DocumentFileError("archive_path_invalid", known_no_effect=True,
                    details={"archive_stage": "destination_path", "archive_reason": "combined_path_rejected"}) from None
        staging = self.root.parent / "workspace_document_staging"
        staging.mkdir(mode=0o700, exist_ok=True)
        if staging.is_symlink() or staging.resolve() != staging.absolute():
            raise DocumentFileError("staging_invalid", known_no_effect=True)
        with tempfile.TemporaryDirectory(prefix="extract-", dir=staging) as temporary:
            local = DocumentFiles(temporary, self.library_path)
            result = local._extract_archive(archive, entries, nodes, total, ("result",), unchanged, cancelled)
            self._checkpoint(cancelled)
            if not unchanged():
                raise DocumentFileError("archive_source_changed", known_no_effect=True)
            self.owner._call("publish_directory", {"binding_id": self.binding, "path": self.target,
                "source_directory": str(Path(temporary) / "result")}, cancelled=self.cancelled)
            return {**result, "target_directory": self.target}
