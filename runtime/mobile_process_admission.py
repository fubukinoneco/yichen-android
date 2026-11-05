"""Private native-process admission, never a model, component or UI command."""
from __future__ import annotations

import json
from pathlib import Path


class NativeProcessAdmission:
    def __init__(self, native_port, identity, scope, root):
        if native_port is None or isinstance(native_port, bool):
            raise RuntimeError("mobile.cold_start.native_admission_required")
        self._native = native_port
        self._identity = identity
        self._root = Path(root).resolve()
        self._phase = "pending"
        self._summary = None
        self._binding = self._current_binding(identity, scope, self._root)
        self._token = str(native_port.claim(self._binding))
        if not self._token or len(self._token) > 256:
            raise RuntimeError("mobile.cold_start.native_admission_invalid")

    def _current_binding(self, identity, scope, root):
        if identity is not self._identity or Path(root).resolve() != self._root:
            raise RuntimeError("mobile.cold_start.installation_mismatch")
        with identity.authenticated_operation() as snapshot:
            identity.authorize(scope, action="mobile.cold_start.admission")
            directory = Path(snapshot["identity_directory"]).resolve()
            if (directory / "mobile_runtime").resolve() != self._root:
                raise RuntimeError("mobile.cold_start.root_mismatch")
            payload = {field: snapshot[field] for field in (
                "formal_person_id", "workspace_database_key", "native_principal_id", "device_id")}
            payload.update(identity_directory=str(directory), root=str(self._root))
            return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    def authorize(self, identity, scope, root):
        if self._phase != "pending":
            raise RuntimeError("mobile.cold_start.admission_not_pending")
        binding = self._current_binding(identity, scope, root)
        if binding != self._binding:
            raise RuntimeError("mobile.cold_start.installation_mismatch")
        self._native.checkPending(self._token, binding)

    def complete(self, summary):
        if self._phase != "pending" or not isinstance(summary, dict):
            raise RuntimeError("mobile.cold_start.completion_invalid")
        self._native.complete(self._token, self._binding)
        self._summary = dict(summary)
        self._phase = "ready"

    def fail(self, code):
        self._phase = "failed"
        self._native.fail(self._token)

    def require_ready(self, formal_host):
        if self._phase != "ready":
            raise RuntimeError("mobile.cold_start.admission_not_ready")
        binding = self._current_binding(formal_host.identity, formal_host.scope,
                                        formal_host.database.path.parent)
        if binding != self._binding:
            raise RuntimeError("mobile.cold_start.installation_mismatch")
        self._native.checkReady(self._token, binding)
