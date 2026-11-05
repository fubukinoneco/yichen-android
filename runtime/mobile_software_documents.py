"""Core-only business-file projection on the existing ordinary-document tools.

This is not a raw application-root filesystem. Transactional module stores,
credentials, databases and workbench state retain their original owners.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
import re
import threading

from core.beichen_hub.governance.contracts import CORE_ADMIN_GROUP_ID, HardPermission
from mobile_core_file_access import platform_file_grant
from mobile_document_files import DocumentFiles, DocumentFileError, relative_parts


_PREFIX = "software:"
_TOKEN = re.compile(r"^[0-9a-f]{32}$")
_VOLUMES = {"documents": "documents"}
_MANAGED_DOCUMENTS = {"uploads", "deliveries"}
_DATABASE = re.compile(r"\.(?:db|sqlite|sqlite3)(?:-(?:wal|shm|journal))?$", re.I)


@dataclass(frozen=True)
class SoftwareDeleteCandidate:
    path: str
    candidate: object
    sha256: str
    size_bytes: int


class SoftwareDocuments:
    def __init__(self, host, native, publisher):
        self.host, self.native, self.publisher = host, native, publisher
        self._context = threading.local()

    @contextmanager
    def authorized_context(self, context):
        previous = getattr(self._context, "value", None)
        self._context.value = context
        try:
            yield
        finally:
            self._context.value = previous

    def _authority(self):
        host, context = self.host, getattr(self._context, "value", None)
        if context is None or context.is_cancelled():
            raise DocumentFileError("software_core_required", known_no_effect=True)
        try:
            grant = platform_file_grant(host.identity, self.native)
        except Exception:
            raise DocumentFileError("software_platform_permission_required", known_no_effect=True) from None
        if (host.scope.auth_session_id != grant["auth_session_id"]
                or host.scope.auth_generation != grant["generation"]):
            raise DocumentFileError("software_scope_changed", known_no_effect=True)
        record = host.trusted_run(str(context.run_id), read_only=True)
        root = record.root_event
        snapshot = host.identity.status()
        if (record.state.status.value != "running" or root != context.root_event
                or host.app is None or context.runtime_generation != host.app.runtime.generation
                or root.source.adapter != "native_frontend" or root.actor.kind.value != "user"
                or root.actor.external_id != snapshot.get("native_principal_id")
                or root.source.metadata.get("beichen_trusted_host_scope")
                != host.governance.trusted_host_scope(root.session.session_id)):
            raise DocumentFileError("software_local_authority_required", known_no_effect=True)
        host.governance.authorize(host.scope, action="mobile.documents.software_files")
        state = host.governance.status()
        decision = host.governance.authorize_beichen(HardPermission.WORKSPACE_WRITE)
        if (state.get("beichen_core_enabled") is not True or decision.get("allowed") is not True
                or decision.get("principal_id") != "beichen"
                or decision.get("permission_group_id") != CORE_ADMIN_GROUP_ID
                or decision.get("permission") != HardPermission.WORKSPACE_WRITE.value
                or decision.get("governance_revision") != state["governance_revision"]
                or host.effect_authorizer.authorize_beichen_tool(HardPermission.WORKSPACE_WRITE) is not True):
            raise DocumentFileError("software_core_required", known_no_effect=True)
        if grant["runtime_root"] != self.publisher.root.parent:
            raise DocumentFileError("software_scope_changed", known_no_effect=True)
        encoded = json.dumps([str(grant["runtime_root"]), grant["auth_session_id"],
            grant["generation"], state["governance_revision"]], separators=(",", ":")).encode()
        return grant["runtime_root"], hashlib.sha256(encoded).hexdigest()[:32]

    @staticmethod
    def handles(path):
        return isinstance(path, str) and path.startswith(_PREFIX)

    @staticmethod
    def reference(token, path=""):
        value = _PREFIX + token + ("/" + path if path else "")
        if len(value.encode("utf-8")) > 512:
            raise DocumentFileError("path_invalid", known_no_effect=True)
        return value

    def root_reference(self):
        try:
            _, token = self._authority()
            return self.reference(token)
        except Exception:
            return None

    def _target(self, path, *, write=False):
        root, token = self._authority()
        if not self.handles(path):
            raise DocumentFileError("path_invalid", known_no_effect=True)
        supplied, _, relative = path[len(_PREFIX):].partition("/")
        if not _TOKEN.fullmatch(supplied) or supplied != token:
            raise DocumentFileError("software_scope_changed", known_no_effect=True)
        parts = relative_parts(relative, root_allowed=True)
        if not parts:
            return root, token, (), None
        if parts[0] not in _VOLUMES:
            raise DocumentFileError("software_module_owner_required", known_no_effect=True)
        if (any(_DATABASE.search(part) for part in parts)
                or parts[0] == "documents" and len(parts) > 1 and parts[1] in _MANAGED_DOCUMENTS):
            raise DocumentFileError("software_module_owner_required", known_no_effect=True)
        if write and len(parts) < 2:
            raise DocumentFileError("software_volume_protected", known_no_effect=True)
        return root, token, parts, DocumentFiles(root / _VOLUMES[parts[0]], self.publisher.library_path)

    def _cancel(self, token, cancelled):
        def check():
            try:
                return (cancelled is not None and cancelled()) or self._authority()[1] != token
            except Exception:
                return True
        return check

    def invoke(self, operation, arguments, *, cancelled=None):
        writing = operation in {"create_text", "create_directory", "archive_extract"}
        root, token, parts, files = self._target(arguments["path"], write=writing)
        cancel = self._cancel(token, cancelled)
        if operation == "list" and not parts:
            if set(arguments) - {"path", "after_name", "limit"}:
                raise DocumentFileError("arguments_invalid", known_no_effect=True)
            limit, after = arguments.get("limit", 20), arguments.get("after_name")
            if type(limit) is not int or not 1 <= limit <= 50 or (after is not None and len(relative_parts(after)) != 1):
                raise DocumentFileError("arguments_invalid", known_no_effect=True)
            names = [name for name in sorted(_VOLUMES) if after is None or name > after]
            page = names[:limit]
            return {"path": self.reference(token), "entries": [
                {"name": name, "kind": "directory", "size_bytes": None,
                 "path": self.reference(token, name)} for name in page],
                "next_after_name": page[-1] if len(names) > limit else None,
                "managed_by_original_modules": ["identity_and_credentials", "active_databases",
                    "workbench", "image_libraries", "media_payload_cache", "module_settings_and_journals"]}
        if not parts or operation == "archive_extract":
            # Extraction keeps the existing workspace publication/confirmation contract.
            raise DocumentFileError("software_operation_unavailable", known_no_effect=True)
        relative = "/".join(parts[1:])
        inputs = {**arguments, "path": relative}
        if operation == "deliver_file":
            if not relative:
                raise DocumentFileError("path_invalid", known_no_effect=True)
            publication_entered = False
            try:
                with files.directory(parts[1:-1]) as descriptor:
                    handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=descriptor)
                    with os.fdopen(handle, "rb") as source:
                        before = files._fingerprint(os.fstat(source.fileno()))
                        publication_entered = True
                        return self.publisher.deliver_stream(inputs, parts[1:], source, cancelled=cancel,
                            unchanged=lambda: not cancel() and before == files._fingerprint(os.fstat(source.fileno())))
            except OSError:
                raise DocumentFileError("read_unavailable", known_no_effect=not publication_entered) from None
        result = files.invoke(operation, inputs, cancelled=cancel)
        if "path" in result:
            result["path"] = self.reference(token, "/".join(parts))
        if operation == "list":
            result["entries"] = [dict(item, path=self.reference(token, "/".join((*parts, item["name"]))))
                for item in result["entries"] if not _DATABASE.search(item["name"])
                and not (parts == ("documents",) and item["name"] in _MANAGED_DOCUMENTS)]
        return result

    def prepare_delete(self, path, *, cancelled=None):
        _, token, parts, files = self._target(path, write=True)
        candidate = files.prepare_delete("/".join(parts[1:]), cancelled=self._cancel(token, cancelled))
        return SoftwareDeleteCandidate(path, candidate, candidate.sha256, candidate.size_bytes)

    def delete_file(self, candidate, *, cancelled=None):
        _, token, _, files = self._target(candidate.path, write=True)
        return {**files.delete_file(candidate.candidate, cancelled=self._cancel(token, cancelled)), "path": candidate.path}
