"""Android-owned extension of the original framework settings owner."""
from __future__ import annotations

import json
import os
import tempfile
import threading

from core.beichen_hub.connectors.framework import FrameworkSettings, FrameworkSettingsStore

from .contracts import fail, fields
from .identity_port import authorize_session


_LOCK = threading.RLock()


class MobileFrameworkSettings(FrameworkSettings):
    join_connected_servers: bool = False


class MobileFrameworkSettingsStore(FrameworkSettingsStore):
    def __init__(self, path):
        super().__init__(path)
        self._lock = _LOCK

    def load(self):
        with self._lock:
            if not self.path.exists():
                return MobileFrameworkSettings()
            return MobileFrameworkSettings.model_validate_json(self.path.read_text("utf-8"))

    def update(self, payload):
        original = {"expected_revision", "group_require_trigger", "group_regex_triggers"}
        if not isinstance(payload, dict) or set(payload) not in (original, original | {"join_connected_servers"}):
            raise ValueError("framework.settings_request_invalid")
        with self._lock:
            current = self.load()
            if type(payload["expected_revision"]) is not int or payload["expected_revision"] != current.revision:
                raise ValueError("framework.settings_conflict")
            settings = MobileFrameworkSettings.model_validate({
                "revision": current.revision + 1,
                "group_require_trigger": payload["group_require_trigger"],
                "group_regex_triggers": payload["group_regex_triggers"],
                "join_connected_servers": payload.get("join_connected_servers", current.join_connected_servers),
            })
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump(settings.model_dump(), stream, ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return settings.model_dump()


def settings_store(host):
    return MobileFrameworkSettingsStore(host.database.path.parent / "runtime_state" / "beichen_hub" / "framework_settings.json")


def install_framework_settings(application):
    original = application.framework_channel.settings
    if not isinstance(original, MobileFrameworkSettingsStore):
        application.framework_channel.settings = MobileFrameworkSettingsStore(original.path)


def receive_settings(host, payload, *, update=False):
    fields(payload, {"expected_revision", "join_connected_servers"} if update else set(),
        {"expected_revision", "join_connected_servers"} if update else set())
    with host.identity.authenticated_operation():
        host.identity.authorize(host.scope, action="workspace.receive_settings.update" if update else "workspace.receive_settings.read")
        store = settings_store(host)
        with store._lock:
            current = store.load()
            if not update:
                return current.model_dump()
            if type(payload["join_connected_servers"]) is not bool or type(payload["expected_revision"]) is not int:
                fail("request_invalid")
            if payload["expected_revision"] != current.revision:
                fail("receive_settings_conflict")
            return store.update({"expected_revision": current.revision,
                "group_require_trigger": current.group_require_trigger,
                "group_regex_triggers": current.group_regex_triggers,
                "join_connected_servers": payload["join_connected_servers"]})


def receive_authorization(host, payload):
    fields(payload, {"session_handle"}, {"session_handle"})
    with host.identity.authenticated_operation():
        authorize_session(host.identity, payload["session_handle"])
        return receive_settings(host, {})


def require_receiving_enabled(host):
    if receive_settings(host, {})["join_connected_servers"] is not True:
        fail("receive_disabled")
