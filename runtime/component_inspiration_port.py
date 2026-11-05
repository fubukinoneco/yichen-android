"""Android host boundary for the unchanged Inspiration TypeScript controller.

There is deliberately no generation controller or Beichen delivery consumer here.
Only the original five StandardTaskPort operations are exposed. Image handles are
issued by a native-only catalog and resolved by the original input materializer.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.contracts import AssetKind
from core.yichen_llm_workbench.v2.provider_media import (
    ProviderInputResolveReceipt, ProviderInputResolveRequest,
)
from core.yichen_llm_workbench.v2.standard_port_contracts import (
    StandardTaskCancelRequest, StandardTaskCancelResponse,
    StandardTaskGetRequest, StandardTaskGetResponse,
    StandardTaskSubmitRequest, StandardTaskSubmitResponse,
    StandardTaskTerminalReportAckRequest, StandardTaskTerminalReportAckResponse,
    StandardTaskTerminalReportPullRequest, StandardTaskTerminalReportPullResponse,
)


MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_PREVIEW_BYTES = 128 * 1024
MAX_SELECTION_IMAGES = 8
TASK_PORT_REF = "port:component-inspiration"


def _json_copy(value):
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("inspiration.invalid_json") from None


def _authorize(formal_host, scope):
    with formal_host.identity.authenticated_operation():
        if formal_host.scope != scope:
            raise PermissionError("inspiration.scope_changed")
        formal_host.governance.authorize(scope, action="inspiration.component")


def _file_identity(info):
    # Python 3.13 NTFS stat reports creation time as ctime, while fstat reports
    # change time. Birthtime is consistent across both; POSIX retains ctime.
    identity_time = info.st_birthtime_ns if os.name == "nt" else info.st_ctime_ns
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, identity_time)


def _image_mime(header):
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("inspiration.unsupported_image")


@dataclass(frozen=True)
class _RegisteredImage:
    binding: dict
    path: Path
    identity: tuple


class InspirationImageCatalog:
    """Trusted native registration, not an operation available to JavaScript.

    Native code must finish streaming a picker item into this private root before
    registering it, and must not mutate that file afterwards. Preview bytes never
    enter this catalog or a task input. No source file is written or deleted here.
    """

    def __init__(self, formal_host, asset_root, *, clock=None):
        self.formal_host = formal_host
        self.scope = formal_host.scope
        self.root = Path(asset_root).absolute()
        if self.root.is_symlink() or not self.root.is_dir():
            raise ValueError("inspiration.asset_root_invalid")
        root_info = self.root.stat()
        self._root_identity = (root_info.st_dev, root_info.st_ino)
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._images = {}
        self._by_ref = {}
        self._lock = threading.RLock()
        self._closed = False

    def _check_current(self):
        _authorize(self.formal_host, self.scope)
        if self._closed:
            raise PermissionError("inspiration.asset_catalog_closed")

    def _read_identity(self, path):
        path = Path(path).absolute()
        try:
            relative = path.relative_to(self.root)
        except ValueError:
            raise PermissionError("inspiration.asset_path_outside_root") from None
        if not relative.parts or any(part in (".", "..") for part in relative.parts):
            raise PermissionError("inspiration.asset_path_invalid")
        root_info = self.root.lstat()
        if (not stat.S_ISDIR(root_info.st_mode)
                or (root_info.st_dev, root_info.st_ino) != self._root_identity):
            raise PermissionError("inspiration.asset_root_changed")
        cursor = self.root
        for part in relative.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise PermissionError("inspiration.asset_symlink_rejected")
        before = path.lstat()
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or not 1 <= before.st_size <= MAX_IMAGE_BYTES):
            raise ValueError("inspiration.asset_size_or_type_invalid")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(descriptor, "rb") as source:
            if _file_identity(os.fstat(source.fileno())) != _file_identity(before):
                raise PermissionError("inspiration.asset_changed")
            digest, size, header = hashlib.sha256(), 0, b""
            while chunk := source.read(64 * 1024):
                if not header:
                    header = chunk[:12]
                size += len(chunk)
                if size > MAX_IMAGE_BYTES or size > before.st_size:
                    raise ValueError("inspiration.asset_size_or_type_invalid")
                digest.update(chunk)
            after = os.fstat(source.fileno())
        if (_file_identity(before) != _file_identity(after)
                or _file_identity(before) != _file_identity(path.lstat())
                or size != before.st_size):
            raise PermissionError("inspiration.asset_changed")
        return path, _file_identity(before), size, digest.hexdigest(), _image_mime(header)

    def register_image(self, path, *, display_name, mime_type, expires_at_unix_ms):
        self._check_current()
        if (not isinstance(display_name, str) or not display_name.strip()
                or len(display_name) > 255
                or any(ord(character) < 32 or ord(character) == 127 for character in display_name)):
            raise ValueError("inspiration.image_name_invalid")
        if (type(expires_at_unix_ms) is not int
                or not self._clock() < expires_at_unix_ms <= 9_007_199_254_740_991):
            raise ValueError("inspiration.asset_expiry_invalid")
        path, identity, size, digest, actual_mime = self._read_identity(path)
        if mime_type != actual_mime:
            raise ValueError("inspiration.image_mime_mismatch")
        binding = {"asset_id": "image_" + uuid.uuid4().hex, "handle": {
            "handle_id": "image_" + uuid.uuid4().hex, "kind": "image",
            "mime_type": actual_mime, "display_name": display_name,
            "size_bytes": size, "sha256": digest,
            "expires_at_unix_ms": expires_at_unix_ms,
        }}
        self._check_current()
        with self._lock:
            if self._closed:
                raise PermissionError("inspiration.asset_catalog_closed")
            image = _RegisteredImage(binding, path, identity)
            self._images[binding["asset_id"]] = image
            self._by_ref["asset:" + binding["handle"]["handle_id"]] = image
        return _json_copy(binding)

    def _verify_image(self, image):
        handle = image.binding["handle"]
        if self._clock() >= handle["expires_at_unix_ms"]:
            raise PermissionError("inspiration.asset_expired")
        _, identity, size, digest, mime_type = self._read_identity(image.path)
        if (identity != image.identity or size != handle["size_bytes"]
                or digest != handle["sha256"] or mime_type != handle["mime_type"]):
            raise PermissionError("inspiration.asset_changed")
        self._check_current()

    def workbench_bindings(self, bindings):
        self._check_current()
        if not isinstance(bindings, list):
            raise ValueError("inspiration.asset_bindings_invalid")
        result, seen = [], set()
        for binding in bindings:
            if not isinstance(binding, dict) or not isinstance(binding.get("asset_id"), str):
                raise ValueError("inspiration.asset_binding_invalid")
            with self._lock:
                image = self._images.get(binding["asset_id"])
            if image is None or binding != image.binding or binding["asset_id"] in seen:
                raise PermissionError("inspiration.asset_binding_not_registered")
            self._verify_image(image)
            seen.add(binding["asset_id"])
            handle = image.binding["handle"]
            result.append({"asset_ref": "asset:" + handle["handle_id"],
                           "sha256": handle["sha256"], "media_type": handle["mime_type"],
                           "size_bytes": handle["size_bytes"]})
        return result

    def resolve(self, request):
        self._check_current()
        if not isinstance(request, ProviderInputResolveRequest):
            raise ValueError("inspiration.asset_resolve_request_invalid")
        with self._lock:
            image = self._by_ref.get(request.public_ref)
        if image is None:
            raise PermissionError("inspiration.asset_binding_not_registered")
        handle = image.binding["handle"]
        if (request.expected_kind != AssetKind.IMAGE
                or request.expected_media_type != handle["mime_type"]
                or request.expected_size_bytes != handle["size_bytes"]
                or request.expected_sha256 != handle["sha256"]
                or request.expected_display_name not in (None, handle["display_name"])):
            raise PermissionError("inspiration.asset_resolve_mismatch")
        self._verify_image(image)
        return ProviderInputResolveReceipt(
            public_ref=request.public_ref, kind=AssetKind.IMAGE,
            media_type=handle["mime_type"], size_bytes=handle["size_bytes"],
            sha256=handle["sha256"], display_name=handle["display_name"],
            source_path=str(image.path),
        )

    def close(self):
        with self._lock:
            self._closed = True
            self._images.clear()
            self._by_ref.clear()


_PORTS = {
    "workbench.task.submit": (StandardTaskSubmitRequest, StandardTaskSubmitResponse,
        "llm.task.submit", {"caller_idempotency_key", "external_task_ref", "goal",
                            "acceptance_contract", "context", "asset_bindings", "business_input"}),
    "workbench.task.get": (StandardTaskGetRequest, StandardTaskGetResponse,
        "llm.task.get", {"execution_ref"}),
    "workbench.task.cancel": (StandardTaskCancelRequest, StandardTaskCancelResponse,
        "llm.task.cancel", {"caller_idempotency_key", "execution_ref", "reason"}),
    "workbench.terminal_report.pull": (StandardTaskTerminalReportPullRequest, StandardTaskTerminalReportPullResponse,
        "llm.task.terminal-report.pull", {"execution_ref", "limit"}),
    "workbench.terminal_report.ack": (StandardTaskTerminalReportAckRequest, StandardTaskTerminalReportAckResponse,
        "llm.task.terminal-report.ack", {"caller_idempotency_key", "report_ref", "disposition", "reason"}),
}


class ComponentInspirationPort:
    def __init__(self, formal_host, workbench, *, image_catalog=None):
        self.formal_host, self.workbench = formal_host, workbench
        self.scope = formal_host.scope
        if workbench is not None and workbench.scope != self.scope:
            raise PermissionError("inspiration.workbench_scope_mismatch")
        if image_catalog is not None and image_catalog.scope != self.scope:
            raise PermissionError("inspiration.asset_scope_mismatch")
        self.image_catalog = image_catalog
        self._active = True
        self.database = formal_host.database
        self.instance_id = "inspiration:" + hashlib.sha256(
            (self.scope.person_id + "\0" + self.scope.workspace_id).encode("utf-8")).hexdigest()
        with formal_host.identity.authenticated_operation():
            _authorize(formal_host, self.scope)
            self.database.initialize_schema("component_inspiration_metadata", 1, (
                """CREATE TABLE component_inspiration_metadata (
                    person_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
                    instance_id TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL CHECK(revision>0),
                    status_json TEXT, last_diagnostic TEXT,
                    PRIMARY KEY(person_id,workspace_id))""",
            ))
            with self.database.transaction() as db:
                db.execute("INSERT OR IGNORE INTO component_inspiration_metadata(person_id,workspace_id,instance_id,revision) VALUES (?,?,?,1)",
                           (self.scope.person_id, self.scope.workspace_id, self.instance_id))

    def _check_current(self):
        _authorize(self.formal_host, self.scope)
        if not self._active:
            raise PermissionError("inspiration.component_closed")

    def _entry(self, record):
        if record is None or record["instance_id"] != self.instance_id:
            raise PermissionError("inspiration.instance_scope_mismatch")
        return {"instance": {"instance_id": self.instance_id, "revision": record["revision"]},
                "status": json.loads(record["status_json"]) if record["status_json"] else None}

    def _metadata(self, operation, payload):
        allowed = {"instance.status.get": set(),
                   "instance.status.publish": {"expected_revision", "draft"},
                   "instance.diagnostic.report": {"code"}}
        if not isinstance(payload, dict) or set(payload) != allowed[operation]:
            raise ValueError("inspiration.caller_payload_invalid")
        value = _json_copy(payload)
        if operation == "instance.status.publish":
            if type(value["expected_revision"]) is not int or not 1 <= value["expected_revision"] < 9_007_199_254_740_991:
                raise ValueError("inspiration.status_revision_invalid")
            draft = _status_draft(value["draft"], self.instance_id)
        elif operation == "instance.diagnostic.report" and value["code"] != "yichen.inspiration_generator.status_publish_failed":
            raise ValueError("inspiration.diagnostic_not_allowed")
        # Identity remains pinned only for the local metadata transaction. No
        # workbench/provider lock or paid call can run inside this section.
        with self.formal_host.identity.authenticated_operation():
            self._check_current()
            with self.database.transaction(write=operation != "instance.status.get") as db:
                record = db.execute("SELECT * FROM component_inspiration_metadata WHERE person_id=? AND workspace_id=?",
                                    (self.scope.person_id, self.scope.workspace_id)).fetchone()
                self._entry(record)
                if operation == "instance.status.get":
                    return self._entry(record)
                if operation == "instance.diagnostic.report":
                    db.execute("UPDATE component_inspiration_metadata SET last_diagnostic=? WHERE person_id=? AND workspace_id=?",
                               (value["code"], self.scope.person_id, self.scope.workspace_id))
                    return {}
                if record["revision"] != value["expected_revision"]:
                    raise ValueError("component.instance_status_revision_conflict")
                revision = record["revision"] + 1
                status = {"contract_version": 1, "instance_id": self.instance_id, "revision": revision, **draft}
                db.execute("UPDATE component_inspiration_metadata SET revision=?,status_json=? WHERE person_id=? AND workspace_id=? AND revision=?",
                           (revision, json.dumps(status, ensure_ascii=False, separators=(",", ":")),
                            self.scope.person_id, self.scope.workspace_id, record["revision"]))
                return {"instance": {"instance_id": self.instance_id, "revision": revision}, "status": status}

    def close(self):
        self._active = False
        if self.image_catalog is not None:
            self.image_catalog.close()

    def invoke(self, operation, payload):
        operation = {"scene.status.get": "instance.status.get",
            "scene.status.publish": "instance.status.publish",
            "scene.diagnostic.report": "instance.diagnostic.report"}.get(operation, operation)
        if operation in ("instance.status.get", "instance.status.publish", "instance.diagnostic.report"):
            return self._metadata(operation, payload)
        if operation not in _PORTS:
            raise ValueError("inspiration.operation_not_allowed")
        request_type, response_type, native_operation, allowed = _PORTS[operation]
        if not isinstance(payload, dict) or set(payload) - allowed:
            raise ValueError("inspiration.caller_payload_invalid")
        value = _json_copy(payload)
        self._check_current()
        if self.workbench is None:
            raise RuntimeError("workbench.not_connected")
        self.workbench.authorize_component()
        if operation == "workbench.task.submit":
            images = value.pop("asset_bindings", [])
            if images:
                if self.image_catalog is None:
                    raise PermissionError("inspiration.asset_resolver_unavailable")
                value["asset_bindings"] = self.image_catalog.workbench_bindings(images)
            elif not isinstance(images, list):
                raise ValueError("inspiration.asset_bindings_invalid")
            value["task_port_ref"] = TASK_PORT_REF
        elif operation == "workbench.terminal_report.pull":
            # The original controller always pulls one exact task, never the old
            # mobile component's unclaimed queue or Beichen's delivery outbox.
            if not value.get("execution_ref") or value.get("limit", 1) != 1:
                raise ValueError("inspiration.exact_terminal_pull_required")
            value["limit"] = 1
        value.update(schema_version="2.0", operation=native_operation)
        try:
            request = request_type.model_validate_json(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError):
            raise ValueError("inspiration.standard_request_invalid") from None
        self._check_current()
        # No identity lock is held while the original host/provider takes locks.
        response = self.workbench.call_component(request.model_dump(mode="json"))
        self._check_current()
        self.workbench.authorize_component()
        try:
            result = response_type.model_validate_json(json.dumps(response, allow_nan=False)).model_dump(mode="json")
        except (TypeError, ValueError):
            raise ValueError("inspiration.standard_response_invalid") from None
        for key in ("caller_idempotency_key", "execution_ref", "report_ref"):
            if key in payload and key in result and payload[key] != result[key]:
                raise ValueError("inspiration.standard_response_mismatch")
        if operation == "workbench.task.submit" and result["task_port_ref"] != TASK_PORT_REF:
            raise ValueError("inspiration.standard_response_mismatch")
        if operation == "workbench.task.get" and result["task"] is not None and (
                result["task"]["execution_ref"] != payload["execution_ref"]
                or result["task"]["task_port_ref"] != TASK_PORT_REF):
            raise ValueError("inspiration.standard_response_mismatch")
        if operation == "workbench.terminal_report.ack" and result["disposition"] != payload["disposition"]:
            raise ValueError("inspiration.standard_response_mismatch")
        if operation == "workbench.terminal_report.pull" and any(
                report["execution_ref"] != payload["execution_ref"]
                or report["task_port_ref"] != TASK_PORT_REF for report in result["reports"]):
            raise ValueError("inspiration.standard_response_mismatch")
        return result


_SAFE_TYPES = {
    "accepted_rounds": "integer", "active_round_id": "string", "active_surface_id": "string",
    "delivery_ack_committed": "boolean", "delivery_ack_completed_at": "string",
    "delivery_ack_retry_count": "integer", "delivery_ack_started_at": "string",
    "delivery_execution_ref": "string", "delivery_poll_count": "integer",
    "delivery_pull_completed_at": "string", "delivery_pull_retry_count": "integer",
    "delivery_pull_started_at": "string", "delivery_result_state_committed": "boolean",
    "delivery_result_state_committed_at": "string", "delivery_result_state_emitted": "boolean",
    "delivery_result_state_emitted_at": "string", "delivery_terminal_first_observed_at": "string",
    "delivery_validation_outcome": "string", "has_unsaved_changes": "boolean",
    "phase": "string", "rejected_rows": "integer", "stop_requested": "boolean",
    "target_rounds": "integer", "valid_rows": "integer",
}


def _safe_status_text(value, maximum_bytes):
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value.encode("utf-8")) > maximum_bytes
            or any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in value)):
        raise ValueError("inspiration.status_text_invalid")
    lower = value.lower()
    if (lower.startswith(("/", "~/", "\\\\"))
            or any(marker in lower for marker in (":\\", ":/", "../", "..\\", "file://", "password=",
                "secret=", "token=", "api_key=", "apikey=", "-----begin private key-----"))):
        raise ValueError("inspiration.status_sensitive_text_rejected")


def _status_draft(draft, instance_id):
    # Rust instance_runtime.rs constraints plus this component's declared safe
    # fields. Content/template/result documents are not a metadata extension.
    if not isinstance(draft, dict) or set(draft) != {
            "title", "summary", "dirty", "current_object_ref", "selection_ref", "safe_fields", "available_commands"}:
        raise ValueError("inspiration.status_draft_invalid")
    for key, cap in (("title", 256), ("summary", 1024)):
        if draft[key] is not None:
            _safe_status_text(draft[key], cap)
    if type(draft["dirty"]) is not bool or draft["selection_ref"] is not None or draft["available_commands"] != []:
        raise ValueError("inspiration.status_draft_invalid")
    reference = draft["current_object_ref"]
    if reference is not None and reference != {
            "object_type": "inspiration.session", "object_id": instance_id, "committed_revision": None}:
        raise ValueError("inspiration.status_object_scope_mismatch")
    fields = draft["safe_fields"]
    if not isinstance(fields, list) or len(fields) > 32:
        raise ValueError("inspiration.status_fields_invalid")
    seen = set()
    prefix = "yichen.inspiration_generator."
    for field in fields:
        if (not isinstance(field, dict) or set(field) != {"key", "value"}
                or not isinstance(field["key"], str) or not field["key"].startswith(prefix)):
            raise ValueError("inspiration.status_fields_invalid")
        key, value = field["key"][len(prefix):], field["value"]
        if key not in _SAFE_TYPES or key in seen or not isinstance(value, dict) or set(value) != {"type", "value"}:
            raise ValueError("inspiration.status_fields_invalid")
        kind = _SAFE_TYPES[key]
        if value["type"] != kind:
            raise ValueError("inspiration.status_fields_invalid")
        raw = value["value"]
        if kind == "string":
            _safe_status_text(raw, 256)
        elif kind == "boolean" and type(raw) is not bool:
            raise ValueError("inspiration.status_fields_invalid")
        elif kind == "integer" and (type(raw) is not int or not 0 <= raw <= 9_007_199_254_740_991):
            raise ValueError("inspiration.status_fields_invalid")
        seen.add(key)
    return draft
