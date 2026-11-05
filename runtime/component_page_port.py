"""A frozen authored page's adapter to an already registered StandardTask caller.

The trusted wrapper owns the caller/grant. This module neither starts a runtime
nor borrows the built-in inspiration caller, and close never cancels tasks.
"""
from __future__ import annotations

import hashlib
import json

from component_inspiration_port import _PORTS
from mobile_component_pages import ComponentPageError, _id


def component_task_port_ref(component_id):
    return "port:android-page-" + hashlib.sha256(_id(component_id).encode("utf-8")).hexdigest()


def component_caller_ref(component_id):
    return "component:android-page-" + hashlib.sha256(_id(component_id).encode("utf-8")).hexdigest()


class ComponentPageTaskPort:
    def __init__(self, formal_host, pages, workbench, component_id, publication_ref):
        self.formal_host, self.pages, self.workbench = formal_host, pages, workbench
        self.scope = formal_host.scope
        self.component_id, self.publication_ref = _id(component_id), publication_ref
        self.task_port_ref = component_task_port_ref(component_id)
        self._active = True
        if pages.scope != self.scope or workbench.scope != self.scope:
            raise PermissionError("component.page.scope_mismatch")

    def _check_current(self, _action=None):
        with self.formal_host.identity.authenticated_operation():
            if not self._active or self.formal_host.scope != self.scope or self.pages.scope != self.scope:
                raise PermissionError("component.page.scope_changed")
        if self.workbench.scope != self.scope:
            raise PermissionError("component.page.scope_changed")
        self.workbench.authorize_authored_component(self.component_id)

    def close(self):
        self._active = False

    def invoke(self, operation, payload):
        if operation not in _PORTS:
            raise ComponentPageError("api_not_allowed")
        request_type, response_type, native_operation, allowed = _PORTS[operation]
        allowed = allowed - {"asset_bindings"}
        if not isinstance(payload, dict) or set(payload) - allowed:
            raise ComponentPageError("caller_payload_invalid")
        try:
            value = json.loads(json.dumps(payload, allow_nan=False))
        except (TypeError, ValueError, OverflowError):
            raise ComponentPageError("invalid_json") from None
        self.pages.authorize_page_call(self.component_id, self.publication_ref, operation,
            authorize=self._check_current)
        if operation == "workbench.task.submit":
            value["task_port_ref"] = self.task_port_ref
        elif operation == "workbench.terminal_report.pull":
            if not value.get("execution_ref") or value.get("limit", 1) != 1:
                raise ComponentPageError("exact_terminal_pull_required")
            value["limit"] = 1
        value.update(schema_version="2.0", operation=native_operation)
        try:
            request = request_type.model_validate_json(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError):
            raise ComponentPageError("standard_request_invalid") from None
        self._check_current()
        # Original admission keys include owner/caller/port; never weaken this
        # by routing every authored component through one generic caller.
        response = self.workbench.call_authored_component(self.component_id, request.model_dump(mode="json"))
        self._check_current()
        try:
            result = response_type.model_validate_json(json.dumps(response, allow_nan=False)).model_dump(mode="json")
        except (TypeError, ValueError):
            raise ComponentPageError("standard_response_invalid") from None
        for key in ("caller_idempotency_key", "execution_ref", "report_ref"):
            if key in payload and key in result and payload[key] != result[key]:
                raise ComponentPageError("standard_response_mismatch")
        if operation == "workbench.task.submit" and result["task_port_ref"] != self.task_port_ref:
            raise ComponentPageError("standard_response_mismatch")
        if operation == "workbench.task.get" and result["task"] is not None and (
                result["task"]["execution_ref"] != payload["execution_ref"]
                or result["task"]["task_port_ref"] != self.task_port_ref):
            raise ComponentPageError("standard_response_mismatch")
        if operation == "workbench.terminal_report.ack" and result["disposition"] != payload["disposition"]:
            raise ComponentPageError("standard_response_mismatch")
        if operation == "workbench.terminal_report.pull" and any(
                report["execution_ref"] != payload["execution_ref"]
                or report["task_port_ref"] != self.task_port_ref for report in result["reports"]):
            raise ComponentPageError("standard_response_mismatch")
        return result
