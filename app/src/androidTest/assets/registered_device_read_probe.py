"""Passive test-only evidence for registered, task-bound Android reads.

The original Runner remains the sole executor and response consumer. Sensitive
T0, file text and image locators are compared in memory, never returned.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import threading

from core.beichen_hub.capabilities.execution_evidence import (
    ToolEvidenceTier, ToolExecutionCallerBinding, ToolExecutionOriginKind,
    ToolResultDeliveryReceipt,
)
from core.beichen_hub.contracts import (
    CapabilityInvocationGrant, InteractionDecision, InteractionResponsePayload,
    ResponseConfirmationRequestItem, ResponseTextItem, ToolExecutionRequest, ToolExecutionStatus,
    canonical_json_hash,
)
from mobile_device_read_tools import (
    IDS, IMAGE_ONCE_MARKER, MAX_IMAGE_BYTES, MAX_TEXT_BYTES, AndroidDeviceReadPort, MobileDeviceReadProvider,
)


MAX_EXPECTATION_BYTES = 144 * 1024
MAX_TOOL_ROWS = 64
MAX_TRACE_ROWS = 512
IDENTITY_FIELDS = ("identity_directory", "formal_person_id", "workspace_database_key", "native_principal_id",
    "auth_session_id", "generation", "device_id")
OPERATIONS = frozenset({"images_list", "image_read", "directories_list",
    "directory_browse", "document_read_text"})
IMAGE_OPERATIONS = frozenset({"images_list", "image_read"})
RESOURCE = re.compile(r"^android-resource-[0-9a-f]{32}$")
CURSOR = re.compile(r"^android-page-[0-9a-f]{32}$")
TERMINAL = frozenset({"completed", "failed", "cancelled", "timed_out"})
REVOKED_CODES = frozenset({"mobile.device_read.system_permission_denied", "mobile.device_read.system_permission_changed",
    "mobile.device_read.resource_outside_tree", "mobile.device_read.restricted_data_denied"})
CROSS_RUN_CODE = "mobile.device_read.resource_binding_invalid"
FIXTURE_KEYS = frozenset({"image_name", "directory_name", "child_directory_name", "document_name", "document_text",
    "child_document_name", "child_document_text"})
BOUND_FIELDS = ("execution_id", "run_id", "invocation_id", "tool_call_id", "provider_call_id", "item_index",
    "capability_id", "llm_name", "catalog_generation", "catalog_hash")


class DeviceReadProbeError(RuntimeError):
    """Only fixed test codes may leave this auditor."""


def _check(value, code):
    if not value:
        raise DeviceReadProbeError("registered_device_read." + code)


def _json(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _identifier(value, prefix):
    _check(isinstance(value, str) and re.fullmatch(prefix + r"_[0-9a-f]{32}", value), "identifier_invalid")
    return value


def _pairs(values):
    result = {}
    for key, value in values:
        _check(key not in result, "duplicate_expectation_key")
        result[key] = value
    return result


def _expectations(raw):
    _check(isinstance(raw, str) and len(raw.encode("utf-8")) <= MAX_EXPECTATION_BYTES, "expectation_budget_exceeded")
    def constant(_value):
        raise DeviceReadProbeError("registered_device_read.nonfinite_expectation")
    try:
        value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=constant)
    except DeviceReadProbeError:
        raise
    except (ValueError, TypeError):
        raise DeviceReadProbeError("registered_device_read.expectation_invalid") from None
    _check(isinstance(value, dict) and set(value) <= {"required_operations", "fixtures", "fixture_only", "vision", "expected_denial",
        "cross_run_origin"}, "expectation_invalid")
    required = value.get("required_operations", sorted(OPERATIONS))
    _check(isinstance(required, list) and 1 <= len(required) <= 5 and all(isinstance(item, str) and item in OPERATIONS
        for item in required) and len(set(required)) == len(required), "required_operations_invalid")
    fixtures = value.get("fixtures", {})
    _check(isinstance(fixtures, dict) and set(fixtures) <= FIXTURE_KEYS, "fixture_expectation_invalid")
    for key, expected in fixtures.items():
        limit = MAX_TEXT_BYTES if key.endswith("text") else 512
        _check(isinstance(expected, str) and 0 < len(expected.encode("utf-8")) <= limit, "fixture_expectation_invalid")
        if not key.endswith("text"):
            _check(not any(ord(char) < 32 for char in expected), "fixture_expectation_invalid")
    for stem in ("document", "child_document"):
        _check((stem + "_name" in fixtures) == (stem + "_text" in fixtures), "document_fixture_incomplete")
    fixture_only = value.get("fixture_only", False)
    _check(type(fixture_only) is bool, "fixture_only_invalid")
    image_only = fixture_only and frozenset(required) == IMAGE_OPERATIONS and set(fixtures) == {"image_name"}
    _check(not fixture_only or set(fixtures) == FIXTURE_KEYS or image_only, "fixture_only_expectations_incomplete")
    vision, denial = value.get("vision", "none"), value.get("expected_denial", "")
    _check(vision in {"none", "primary", "auxiliary"} and denial in {"", "cross_run", "revoked"}, "expectation_invalid")
    origin = value.get("cross_run_origin")
    if denial == "cross_run":
        _check(isinstance(origin, dict) and set(origin) == {"session_id", "run_id", "tool_call_id"}, "cross_run_origin_invalid")
        _identifier(origin["run_id"], "run")
        _identifier(origin["tool_call_id"], "call")
        _check(isinstance(origin["session_id"], str) and 1 <= len(origin["session_id"]) <= 256, "cross_run_origin_invalid")
    else:
        _check(origin is None, "unexpected_cross_run_origin")
    _check(not denial or (vision == "none" and not fixtures and not fixture_only), "denial_expectation_mixed_with_success")
    return {"required": frozenset(required), "fixtures": fixtures, "fixture_only": fixture_only, "image_only": image_only,
        "vision": vision, "denial": denial, "origin": origin}


def _registered_binding(value):
    if type(value) is tuple and len(value) == len(IDENTITY_FIELDS):
        return dict(zip(IDENTITY_FIELDS, value, strict=True))
    if type(value) is dict and set(value) == set(IDENTITY_FIELDS):
        return dict(value)
    raise DeviceReadProbeError("registered_device_read.registered_state_missing")


class RegisteredDeviceReadProbe:
    """Reads exact registered test Runs; cannot issue a read or grant access."""

    def __init__(self, bridge, registered_state):
        self.bridge, self.state = bridge, registered_state
        self._lock = threading.RLock()
        _check(isinstance(registered_state, dict), "registered_state_missing")
        self._binding = _registered_binding(registered_state.get("binding"))
        self._owner = None
        self._host, self._catalog = bridge._formal_host, bridge._channel_catalog
        self._port = bridge._device_read_port
        _, visible = self._entry(setup=True)
        self._catalog_revision = visible["catalog_revision"]

    def _entry(self, *, setup=False):
        from mobile_channel_catalog import MobileChannelCatalog, MobileRuntimeProjection
        identity = self.bridge._require_identity()
        _check(self._host is not None and self.bridge._formal_host is self._host
            and self._host.identity is identity, "owner_binding_changed")
        _check(Path(self.state["root"]).resolve() == self._host.database.path.parent.resolve(), "registered_root_changed")
        with identity.authenticated_operation() as snapshot:
            _check(snapshot.get("authenticated") is True and snapshot.get("backup_confirmation_required") is not True
                and {name: snapshot[name] for name in IDENTITY_FIELDS} == self._binding
                and _registered_binding(self.state["binding"]) == self._binding, "identity_scope_changed")
            identity.authorize(self._host.scope, action="mobile.runtime.boundary")
            self._host.governance.authorize(self._host.scope, action="mobile.device_read")
        _check(type(self._catalog) is MobileChannelCatalog and self.bridge._channel_catalog is self._catalog
            and self._catalog.scope == self._host.scope and self._catalog.owner == "beichen",
            "formal_catalog_binding_changed")
        visible = self._catalog.snapshot()
        if hasattr(self, "_catalog_revision"):
            _check(visible["catalog_revision"] == self._catalog_revision, "formal_catalog_revision_changed")
        _check(type(self._port) is AndroidDeviceReadPort and self.bridge._device_read_port is self._port,
            "original_device_provider_missing")
        _check(isinstance(self.state.get("runs"), set) and isinstance(self.state.get("sessions"), set)
            and isinstance(self.state.get("old_runs"), set), "registered_test_inventory_missing")
        if self.bridge._owner is None:
            _check(setup and self._owner is None and self._host.app is None, "original_execution_owner_unavailable")
            return None, visible
        owner = self.bridge._require_owner()
        _check((self._owner is None or owner is self._owner) and owner.formal_host is self._host
            and self._host.app is owner.app and Path(owner.root).resolve() == Path(self.state["root"]).resolve()
            and owner.local_only is False, "owner_binding_changed")
        projection = owner.channel_projection
        _check(owner.channel_catalog is self._catalog and type(projection) is MobileRuntimeProjection
            and projection.credentials is self._catalog.credentials, "formal_catalog_binding_changed")
        _check(visible["catalog_revision"] == projection.catalog_revision
            and visible["bindings"] == {"beichen": projection.bindings["beichen"]}
            and visible["bindings"]["beichen"]["primary_chat"] == projection.beichen_binding,
            "formal_catalog_projection_changed")
        providers = [item for item in owner.app.capability_registry._providers if isinstance(item, MobileDeviceReadProvider)]
        _check(len(providers) == 1 and providers[0].host is self._host and providers[0].scope == self._host.scope
            and providers[0].port is owner.device_read_port and providers[0].port is self._port,
            "original_device_provider_missing")
        return owner, visible

    def _test_run(self, session_id, run_id):
        _identifier(run_id, "run")
        _check(session_id in self.state["sessions"] and run_id in self.state["runs"] and run_id not in self.state["old_runs"],
            "run_not_registered_test_owned")
        record = self._host.trusted_run(run_id, read_only=True)
        event = record.root_event
        _check(record.state.run_id == run_id and event.session.session_id == session_id
            and event.source.adapter == "native_frontend" and event.actor.kind.value == "user"
            and event.actor.external_id == self._binding["native_principal_id"]
            and event.source.metadata.get("beichen_trusted_host_scope") == self._host.governance.trusted_host_scope(session_id)
            and event.metadata.get("beichen_agent_task_feedback") is not True, "test_run_native_scope_mismatch")
        return record

    def _tool(self, record, call_id, snapshots):
        repository = self._owner.app.runtime_state.tool_executions
        result = repository.lookup_by_identity(record.state.run_id, call_id)
        _check(result is not None, "tool_result_unavailable")
        if result.capability_id not in IDS:
            return None
        projection = repository.project_evidence(str(result.execution_id), ToolEvidenceTier.T0)
        _check(projection.complete is True and projection.offset == 0 and projection.next_offset is None
            and projection.execution_id == result.execution_id and projection.tier == ToolEvidenceTier.T0
            and isinstance(projection.content, dict), "original_t0_incomplete")
        t0 = projection.content
        request = ToolExecutionRequest.model_validate(t0["request"])
        _check(request.run_id == record.state.run_id and request.side_effect.value == "read"
            and all(getattr(request, field) == getattr(result, field) for field in BOUND_FIELDS)
            and all(t0["result"].get(field) == getattr(result, field) for field in BOUND_FIELDS)
            and t0["result"].get("status") == result.status.value
            and t0.get("late_result") is None and t0.get("effect", {}).get("stage") == "result_recorded"
            and request.arguments_hash == canonical_json_hash(request.arguments), "tool_request_result_binding_invalid")
        binding = ToolExecutionCallerBinding.model_validate(t0["caller_binding"])
        event = record.root_event
        _check(binding.origin_kind == ToolExecutionOriginKind.MODEL and binding.run_id == request.run_id
            and binding.invocation_id == request.invocation_id and binding.source_adapter == event.source.adapter
            and binding.source_instance_id == event.source.instance_id, "original_caller_binding_invalid")
        snapshots.setdefault(request.invocation_id, self._owner.app.xingshi_graph.prompt_snapshots.get_for_invocation(request.invocation_id))
        snapshot = snapshots[request.invocation_id]
        _check(snapshot is not None and snapshot.run_id == request.run_id and snapshot.invocation_id == request.invocation_id
            and snapshot.root_event_id == event.event_id and snapshot.capability_catalog.generation == request.catalog_generation
            and snapshot.capability_catalog.catalog_hash == request.catalog_hash, "frozen_catalog_binding_invalid")
        definitions = [item for item in snapshot.capability_catalog.capabilities if item.capability_id == request.capability_id]
        _check(len(definitions) == 1, "frozen_device_definition_missing")
        definition = definitions[0]
        _check(definition.llm_name == request.llm_name == "android_device_" + IDS[request.capability_id]
            and definition.side_effect.value == "read" and definition.canonical_action_ref == "restricted_data.access"
            and definition.enabled is True and definition.foundational is False
            and request.capability_id in snapshot.capability_catalog.provider_capability_ids,
            "frozen_device_definition_invalid")
        if result.status == ToolExecutionStatus.SKIPPED:
            _check(result.error_code == "HUB-CAPABILITY-EXECUTION-SKIPPED" and result.output is None
                and not result.response_attachments and t0.get("provider_delivery") is None,
                "skipped_device_execution_invalid")
            # A stopped original batch consumes no grant and reads no data for
            # this item. It is not one of the successful fixture reads.
            return None
        authorization = "model_grant"
        if t0["invocation_grant"] is not None:
            grant = CapabilityInvocationGrant.model_validate(t0["invocation_grant"])
            _check(grant.run_id == request.run_id and grant.invocation_id == request.invocation_id
                and grant.capability_id == request.capability_id and grant.llm_name == request.llm_name
                and grant.catalog_generation == request.catalog_generation and grant.catalog_hash == request.catalog_hash
                and grant.definition_hash == definition.definition_hash and grant.work_mode_id == snapshot.work_mode_id
                and grant.control_mode == snapshot.control_mode and grant.used_count > 0
                and grant.logical_work_thread_id == binding.logical_thread_id
                and grant.logical_work_thread_generation == binding.logical_thread_generation
                and snapshot.model_binding is not None and grant.provider_id == snapshot.model_binding.channel_id
                and grant.model_id == snapshot.model_binding.model_id, "original_d3_grant_invalid")
        elif result.status == ToolExecutionStatus.CONFIRMATION_REQUIRED:
            pending = record.state.pending_interaction
            _check(record.state.status.value == "waiting_for_confirmation" and pending is not None
                and pending.kind.value == "confirmation" and pending.requested_by_invocation_id == request.invocation_id
                and pending.metadata.get("tool_call_id") == request.tool_call_id
                and pending.metadata.get("capability_id") == request.capability_id
                and pending.metadata.get("arguments_hash") == request.arguments_hash
                and result.error_code == "mobile.device_read.core_confirmation_required"
                and result.output is None and not result.response_attachments, "original_human_pending_invalid")
            authorization = "human_pending"
        else:
            # Prepared batch tails use the original one-shot human continuation,
            # not a new model grant. Successful execution witnesses the unchanged
            # Runner/provider guard, policy and confirmation consumption path.
            _check(result.status == ToolExecutionStatus.SUCCEEDED and self._human_confirmed(record, request),
                "original_d3_grant_or_human_confirmation_missing")
            authorization = "human_confirmed"
        delivery = None
        if t0.get("provider_delivery") is not None:
            delivery = ToolResultDeliveryReceipt.model_validate(t0["provider_delivery"])
            _check(delivery.execution_id == request.execution_id and delivery.source_run_id == request.run_id
                and delivery.source_invocation_id == request.invocation_id and delivery.delivered_run_id == request.run_id,
                "tool_provider_delivery_binding_invalid")
        return {"operation": IDS[request.capability_id], "request": request, "result": result, "delivery": delivery,
            "authorization": authorization}

    def _human_confirmed(self, record, request):
        root = record.root_event
        waits = {item.interaction_id for row in self._owner.app.runtime.inspect_run_responses(request.run_id)
            for item in row.response.items if isinstance(item, ResponseConfirmationRequestItem)
            and item.metadata.get("tool_call_id") == request.tool_call_id
            and item.metadata.get("capability_id") == request.capability_id
            and item.metadata.get("arguments_hash") == request.arguments_hash
            and item.metadata.get("session_id") == root.session.session_id}
        accepted = [event for event in record.interaction_events
            if isinstance(event.payload, InteractionResponsePayload) and event.payload.run_id == request.run_id
            and event.payload.interaction_id in waits and event.payload.interaction_kind.value == "confirmation"
            and event.payload.decision == InteractionDecision.ACCEPTED and event.direct_user_interaction is True
            and event.session.session_id == root.session.session_id and event.actor == root.actor
            and event.source.adapter == root.source.adapter == "native_frontend"
            and event.source.metadata.get("beichen_trusted_host_scope") == root.source.metadata.get("beichen_trusted_host_scope")]
        return len(waits) == 1 and len(accepted) == 1

    def _tools(self, record, snapshots):
        repository = self._owner.app.runtime_state.tool_executions
        rows = repository._database.read_all(
            "SELECT tool_call_id, result_payload IS NOT NULL AS has_result FROM tool_executions WHERE run_id=? LIMIT ?",
            (str(record.state.run_id), MAX_TOOL_ROWS + 1))
        _check(len(rows) <= MAX_TOOL_ROWS, "test_run_tool_budget_exceeded")
        tools, pending = [], 0
        for row in rows:
            if not row["has_result"]:
                pending += 1
                continue
            item = self._tool(record, str(row["tool_call_id"]), snapshots)
            if item is not None:
                tools.append(item)
        return sorted(tools, key=lambda item: (item["result"].started_at, item["request"].item_index)), pending

    @staticmethod
    def _page(item):
        output = item["result"].output
        expected = {"entries", "next_cursor", "truncated"}
        if item["operation"] == "images_list":
            expected.add("system_scope")
        _check(isinstance(output, dict) and set(output) == expected and isinstance(output["entries"], list)
            and len(output["entries"]) <= 50 and type(output["truncated"]) is bool
            and (output["next_cursor"] is None or isinstance(output["next_cursor"], str) and CURSOR.fullmatch(output["next_cursor"])),
            "device_page_shape_invalid")
        if item["operation"] == "images_list":
            _check(output["system_scope"] in {"all_images", "selected_images"}, "device_media_scope_invalid")
        for entry in output["entries"]:
            _check(isinstance(entry, dict) and set(entry) == {"resource_ref", "display_name", "kind", "mime_type", "size_bytes"}
                and isinstance(entry["resource_ref"], str) and RESOURCE.fullmatch(entry["resource_ref"])
                and entry["kind"] in {"directory", "file", "image"} and isinstance(entry["display_name"], str)
                and 0 < len(entry["display_name"].encode("utf-8")) <= 512 and isinstance(entry["mime_type"], str)
                and (entry["size_bytes"] is None or type(entry["size_bytes"]) is int and entry["size_bytes"] >= 0),
                "device_entry_shape_invalid")
        return output

    @staticmethod
    def _read(item):
        result, request = item["result"], item["request"]
        output = result.output
        common = {"resource_ref", "display_name", "mime_type", "size_bytes", "sha256"}
        keys = common | ({"text"} if item["operation"] == "document_read_text" else {"width", "height", "representation"})
        _check(isinstance(output, dict) and set(output) == keys
            and output["resource_ref"] == request.arguments["resource_ref"] and RESOURCE.fullmatch(output["resource_ref"])
            and isinstance(output["display_name"], str) and isinstance(output["mime_type"], str)
            and type(output["size_bytes"]) is int and output["size_bytes"] >= 0
            and isinstance(output["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", output["sha256"]), "device_read_shape_invalid")
        if item["operation"] == "document_read_text":
            _check(isinstance(output["text"], str) and len(output["text"].encode("utf-8")) == output["size_bytes"] <= MAX_TEXT_BYTES
                and not result.response_attachments, "document_read_shape_invalid")
        else:
            _check(output["mime_type"] == "image/jpeg" and output["representation"] == "thumbnail"
                and 0 < output["size_bytes"] <= MAX_IMAGE_BYTES and type(output["width"]) is int and 1 <= output["width"] <= 640
                and type(output["height"]) is int and 1 <= output["height"] <= 640 and len(result.response_attachments) == 1,
                "image_read_shape_invalid")
            attachment = result.response_attachments[0]
            _check(attachment.media_type.value == "image" and attachment.filename == output["display_name"]
                and attachment.mime_type == output["mime_type"] and attachment.size_bytes == output["size_bytes"]
                and len(attachment.locators) == 1 and attachment.locators[0].kind.value == "base64"
                and attachment.locators[0].temporary is True and attachment.metadata == {
                    "source": "android_system_read", "resource_ref": output["resource_ref"], "representation": "thumbnail",
                    "sha256": output["sha256"], "untrusted_content": True}, "native_image_attachment_binding_invalid")
        return output

    def _positive(self, tools, expected):
        resources, cursors = {}, {}
        fixture_directories = {}
        checks = {key: False for key in ("image", "directory", "document", "child_document")}
        image_items, seen, links = [], set(), 0
        for item in tools:
            operation, request, result = item["operation"], item["request"], item["result"]
            _check(result.status == ToolExecutionStatus.SUCCEEDED, "device_tool_failed_in_success_run")
            if expected["image_only"]:
                _check(operation in IMAGE_OPERATIONS and operation not in seen, "image_only_operation_scope_invalid")
            seen.add(operation)
            if operation in {"directory_browse", "image_read", "document_read_text"}:
                ref = request.arguments.get("resource_ref")
                _check(isinstance(ref, str) and ref in resources, "resource_not_issued_in_same_run")
                origin, entry = resources[ref]
                kind = "directory" if operation == "directory_browse" else "image" if operation == "image_read" else "file"
                _check(entry["kind"] == kind and origin["result"].finished_at <= result.started_at,
                    "resource_issue_order_or_kind_invalid")
                if operation == "document_read_text":
                    _check(origin["operation"] == "directory_browse", "document_not_issued_by_directory_browse")
                if expected["fixture_only"]:
                    if operation == "directory_browse":
                        _check(ref in fixture_directories, "fixture_only_directory_scope_invalid")
                    elif operation == "image_read":
                        _check(entry["display_name"] == expected["fixtures"]["image_name"], "fixture_only_image_scope_invalid")
                    else:
                        parent = fixture_directories.get(origin["request"].arguments.get("resource_ref"))
                        allowed_name = (expected["fixtures"]["document_name"] if parent == "root" else
                            expected["fixtures"]["child_document_name"] if parent == "child" else None)
                        _check(allowed_name is not None and entry["display_name"] == allowed_name,
                            "fixture_only_document_scope_invalid")
                links += 1
            if operation in {"images_list", "directories_list", "directory_browse"}:
                page = self._page(item)
                if expected["fixture_only"] and operation == "images_list":
                    _check(request.arguments.get("name_contains") == expected["fixtures"]["image_name"] and
                        all(entry["display_name"] == expected["fixtures"]["image_name"] for entry in page["entries"]),
                        "fixture_only_image_filter_invalid")
                    if expected["image_only"]:
                        _check(request.arguments.get("source", "granted_media") == "granted_media"
                            and request.arguments.get("cursor") is None and request.arguments.get("limit") == 2
                            and len(page["entries"]) == 1 and not page["truncated"] and page["next_cursor"] is None,
                            "image_only_list_scope_invalid")
                _check(not result.response_attachments, "list_unexpected_attachment")
                cursor = request.arguments.get("cursor")
                if cursor is not None:
                    _check(cursor in cursors, "page_not_issued_in_same_run")
                    prior = cursors[cursor]
                    _check(prior["operation"] == operation and prior["result"].finished_at <= result.started_at
                        and {key: val for key, val in prior["request"].arguments.items() if key != "cursor"}
                        == {key: val for key, val in request.arguments.items() if key != "cursor"}, "page_query_binding_invalid")
                for entry in page["entries"]:
                    _check(entry["resource_ref"] not in resources, "opaque_resource_reissued")
                    resources[entry["resource_ref"]] = item, entry
                    if expected["fixture_only"] and entry["kind"] == "directory":
                        if operation == "directories_list" and entry["display_name"] == expected["fixtures"]["directory_name"]:
                            fixture_directories[entry["resource_ref"]] = "root"
                        elif (operation == "directory_browse" and fixture_directories.get(request.arguments.get("resource_ref")) == "root"
                            and entry["display_name"] == expected["fixtures"]["child_directory_name"]):
                            fixture_directories[entry["resource_ref"]] = "child"
                if page["next_cursor"] is not None:
                    _check(page["next_cursor"] not in cursors, "opaque_page_reissued")
                    cursors[page["next_cursor"]] = item
                if operation == "directories_list" and "directory_name" in expected["fixtures"]:
                    checks["directory"] |= any(entry["kind"] == "directory" and entry["display_name"] == expected["fixtures"]["directory_name"]
                        for entry in page["entries"])
            else:
                output = self._read(item)
                _check(output["display_name"] == resources[output["resource_ref"]][1]["display_name"], "resource_display_name_changed")
                if operation == "image_read":
                    image_items.append(item)
                    if "image_name" in expected["fixtures"]:
                        checks["image"] |= output["display_name"] == expected["fixtures"]["image_name"]
                else:
                    for stem in ("document", "child_document"):
                        if stem + "_name" in expected["fixtures"]:
                            checks[stem] |= (output["display_name"] == expected["fixtures"][stem + "_name"]
                                and output["text"] == expected["fixtures"][stem + "_text"])
        requested = {key: (key + "_name") in expected["fixtures"] for key in checks}
        return {"seen": seen, "image_items": image_items, "links": links, "checks": checks, "requested": requested,
            "fixtures_complete": all(checks[key] for key in checks if requested[key]),
            "resources": resources, "fixture_directories": fixture_directories}

    def pending_read_confirmation(self, session_id, run_id, expectations_json):
        """Observe a fixture-bound original wait; never approve or resume it."""
        with self._lock:
            try:
                expected = _expectations(expectations_json)
                _check(expected["fixture_only"] and (expected["required"] == OPERATIONS or expected["image_only"])
                    and not expected["denial"],
                    "confirmation_fixture_scope_required")
                identity = self.bridge._require_identity()
                with identity.authenticated_operation():
                    owner, _ = self._entry()
                    record = self._test_run(session_id, run_id)
                    if self._owner is None:
                        self._owner = owner
                    _check(self._host.governance.status()["beichen_core_enabled"] is False, "confirmation_core_must_be_disabled")
                    status = record.state.status.value
                    _check(status != "waiting_for_input", "confirmation_input_not_authorized")
                    summary = {"ok": True, "ready": False, "run_id": run_id, "run_status": status,
                        "fixture_scope_verified": False, "error_code": ""}
                    if status != "waiting_for_confirmation":
                        return _json(summary)
                    pending = record.state.pending_interaction
                    _check(pending is not None and pending.kind.value == "confirmation", "confirmation_original_wait_invalid")
                    operation = IDS.get(pending.metadata.get("capability_id"))
                    _check(operation in expected["required"], "confirmation_operation_not_authorized")
                    tools, _ = self._tools(record, {})
                    matches = [item for item in tools if item["request"].tool_call_id == pending.metadata.get("tool_call_id")]
                    _check(len(matches) == 1, "confirmation_original_request_missing")
                    item = matches[0]
                    request, result = item["request"], item["result"]
                    _check(result.status == ToolExecutionStatus.CONFIRMATION_REQUIRED
                        and result.error_code == "mobile.device_read.core_confirmation_required"
                        and request.capability_id == pending.metadata.get("capability_id")
                        and request.arguments_hash == pending.metadata.get("arguments_hash")
                        and request.invocation_id == pending.requested_by_invocation_id
                        and pending.metadata.get("session_id") == session_id,
                        "confirmation_original_request_invalid")
                    previous = [value for value in tools if value is not item]
                    _check(all(value["result"].status == ToolExecutionStatus.SUCCEEDED for value in previous),
                        "confirmation_prior_read_incomplete")
                    proof = self._positive(previous, expected)
                    for value in previous:
                        if value["operation"] in {"images_list", "directories_list", "directory_browse"}:
                            page = self._page(value)
                            _check(not page["truncated"] and page["next_cursor"] is None, "confirmation_prior_page_incomplete")
                    arguments, fixtures = request.arguments, expected["fixtures"]
                    if expected["image_only"]:
                        _check(operation not in proof["seen"], "image_only_operation_scope_invalid")
                    if operation in {"images_list", "directories_list"}:
                        _check(arguments.get("cursor") is None and type(arguments.get("limit")) is int
                            and 1 <= arguments["limit"] <= (2 if operation == "images_list" else 50),
                            "confirmation_list_scope_invalid")
                        if operation == "images_list":
                            _check(arguments.get("name_contains") == fixtures["image_name"]
                                and arguments.get("source", "granted_media") == "granted_media",
                                "confirmation_image_filter_invalid")
                            if expected["image_only"]:
                                _check(arguments["limit"] == 2, "image_only_list_scope_invalid")
                    else:
                        reference = arguments.get("resource_ref")
                        _check(isinstance(reference, str) and reference in proof["resources"], "confirmation_resource_not_issued")
                        origin, entry = proof["resources"][reference]
                        _check(origin["result"].finished_at <= result.started_at, "confirmation_resource_order_invalid")
                        if operation == "directory_browse":
                            _check(entry["kind"] == "directory" and reference in proof["fixture_directories"]
                                and arguments.get("cursor") is None and type(arguments.get("limit")) is int
                                and 1 <= arguments["limit"] <= 10, "confirmation_directory_scope_invalid")
                        elif operation == "image_read":
                            _check(entry["kind"] == "image" and entry["display_name"] == fixtures["image_name"],
                                "confirmation_image_scope_invalid")
                        else:
                            parent = proof["fixture_directories"].get(origin["request"].arguments.get("resource_ref"))
                            name = fixtures["document_name"] if parent == "root" else fixtures["child_document_name"] if parent == "child" else None
                            _check(origin["operation"] == "directory_browse" and entry["kind"] == "file"
                                and name is not None and entry["display_name"] == name, "confirmation_document_scope_invalid")
                    self._entry()
                    _check(owner.app.runtime_state.run_repository.get(run_id).state.revision == record.state.revision,
                        "run_changed_during_readback")
                    summary.update(ready=True, interaction_id=str(pending.interaction_id), operation=operation, fixture_scope_verified=True)
                    return _json(summary)
            except DeviceReadProbeError as error:
                return _json({"ok": False, "ready": False, "error_code": str(error)})
            except Exception:
                return _json({"ok": False, "ready": False, "error_code": "registered_device_read.original_readback_unavailable"})

    def _denial(self, record, tools, expected, snapshots):
        origin_refs = set()
        if expected["denial"] == "cross_run":
            origin = expected["origin"]
            _check(origin["run_id"] != record.state.run_id, "cross_run_origin_same_run")
            old = self._test_run(origin["session_id"], origin["run_id"])
            _check(old.state.status.value == "completed", "cross_run_origin_not_completed")
            source = self._tool(old, origin["tool_call_id"], snapshots)
            _check(source is not None and source["result"].status == ToolExecutionStatus.SUCCEEDED, "cross_run_source_unproven")
            if source["operation"] in {"images_list", "directories_list", "directory_browse"}:
                origin_refs = {entry["resource_ref"] for entry in self._page(source)["entries"]}
            else:
                origin_refs = {self._read(source)["resource_ref"]}
        matched, codes = set(), set()
        for item in tools:
            if item["operation"] not in expected["required"]:
                continue
            result, request = item["result"], item["request"]
            _check(result.status in {ToolExecutionStatus.FAILED, ToolExecutionStatus.DENIED}
                and result.output is None and not result.response_attachments, "denied_read_returned_data_or_succeeded")
            if expected["denial"] == "cross_run":
                _check(result.error_code == CROSS_RUN_CODE and request.arguments.get("resource_ref") in origin_refs,
                    "cross_run_rejection_unproven")
            else:
                _check(result.error_code in REVOKED_CODES, "revocation_cause_unproven")
            matched.add(item["operation"])
            codes.add(result.error_code)
        return matched, sorted(codes)

    def _vision(self, record, items, route_kind, snapshots, visible):
        proof = {"primary_image_input_verified": False, "auxiliary_route_completed": False,
            "auxiliary_caption_projected": False, "auxiliary_image_input_verified": False}
        if route_kind == "none":
            return proof, ""
        traces = self._owner.app.xingshi_graph.trace_repository.latest_for_run(str(record.state.run_id), limit=MAX_TRACE_ROWS + 1)
        _check(len(traces) <= MAX_TRACE_ROWS, "test_run_trace_budget_exceeded")
        bindings = visible["bindings"]["beichen"]
        for item in items:
            delivery = item["delivery"]
            if delivery is None:
                continue
            invocation_id = delivery.delivered_invocation_id
            snapshots.setdefault(invocation_id, self._owner.app.xingshi_graph.prompt_snapshots.get_for_invocation(invocation_id))
            snapshot = snapshots[invocation_id]
            _check(snapshot is not None and snapshot.run_id == record.state.run_id and snapshot.root_event_id == record.root_event.event_id,
                "image_delivery_prompt_binding_invalid")
            route = bindings["primary_chat"]
            requests = [trace for trace in traces if trace.run_id == record.state.run_id and trace.invocation_id == invocation_id
                and trace.category.value == "llm_request" and trace.name == "llm.request.submitting"
                and trace.source_component == "beichen.llm_gateway" and isinstance(trace.payload, dict)
                and trace.payload.get("request_id") == delivery.provider_request_id and trace.payload.get("operation") == "chat"
                and trace.payload.get("route") == route]
            completed = [trace for trace in traces if trace.run_id == record.state.run_id and trace.invocation_id == invocation_id
                and trace.category.value == "llm_event" and trace.name == "llm.task.completed"
                and trace.source_component == "beichen.llm_gateway" and isinstance(trace.payload, dict)
                and trace.payload.get("request_id") == delivery.provider_request_id and trace.payload.get("operation") == "chat"
                and trace.payload.get("route") == route and trace.payload.get("error") is None]
            if len(requests) != 1 or len(completed) != 1:
                continue
            _check(snapshot.model_binding is not None and snapshot.model_binding.channel_id == route["channel_id"]
                and snapshot.model_binding.model_id == route["model_id"], "image_primary_model_binding_changed")
            attachment = item["result"].response_attachments[0]
            media = [part.media for message in snapshot.messages for part in message.content
                if part.type == "image" and part.media is not None and part.media.asset_id == attachment.attachment_id]
            if route_kind == "primary":
                proof["primary_image_input_verified"] |= (len(media) == 1 and media[0].media_type == "image"
                    and media[0].filename == attachment.filename and media[0].metadata.get(IMAGE_ONCE_MARKER) is True
                    and len(media[0].sources) == 1 and media[0].sources[0].kind.value == "base64"
                    and media[0].sources[0].value == attachment.locators[0].value
                    and media[0].sources[0].mime_type == attachment.mime_type and media[0].sources[0].temporary is True)
            else:
                vision_route = bindings.get("vision")
                if vision_route is None:
                    continue
                auxiliary = [trace for trace in traces if trace.invocation_id == invocation_id and trace.category.value == "llm_request"
                    and trace.name == "llm.request.submitting" and trace.source_component == "beichen.llm_gateway"
                    and isinstance(trace.payload, dict) and trace.payload.get("operation") == "image_understanding"
                    and trace.payload.get("route") == vision_route]
                for request in auxiliary:
                    proof["auxiliary_route_completed"] |= any(trace.invocation_id == invocation_id and trace.name == "llm.task.completed"
                        and trace.category.value == "llm_event" and trace.source_component == "beichen.llm_gateway"
                        and isinstance(trace.payload, dict) and trace.payload.get("request_id") == request.payload.get("request_id")
                        and trace.payload.get("operation") == "image_understanding" and trace.payload.get("route") == vision_route
                        and trace.payload.get("error") is None for trace in traces)
                from core.beichen_hub.prompting.vision_caption import CAPTION_LOCAL_FAILED_MARKER, CAPTION_REMOTE_FAILED_MARKER
                proof["auxiliary_caption_projected"] |= not media and any(part.type == "text" and isinstance(part.text, str)
                    and "<image_caption>" in part.text and "</image_caption>" in part.text
                    and CAPTION_LOCAL_FAILED_MARKER not in part.text and CAPTION_REMOTE_FAILED_MARKER not in part.text
                    for message in snapshot.messages for part in message.content)
        # Auxiliary trace metadata omits its actual input. Caption-like text or a
        # successful request is not proof that this attachment reached that call.
        if route_kind == "auxiliary":
            return proof, "registered_device_read.auxiliary_image_input_unproven"
        return proof, "" if proof["primary_image_input_verified"] else "registered_device_read.primary_image_input_unproven"

    def inspect(self, session_id, run_id, expectations_json="{}"):
        """JSON summary only. Normal in-flight work is waiting, not failure."""
        with self._lock:
            try:
                expected = _expectations(expectations_json)
                identity = self.bridge._require_identity()
                with identity.authenticated_operation():
                    owner, visible = self._entry()
                    record = self._test_run(session_id, run_id)
                    # Native send creates the execution owner lazily. Bind only
                    # after proving the first exact registered, non-old Run.
                    if self._owner is None:
                        self._owner = owner
                    snapshots = {}
                    tools, pending = self._tools(record, snapshots)
                    status = record.state.status.value
                    summary = {"ok": True, "completed": False, "waiting": status not in TERMINAL or pending > 0,
                        "error_code": "", "gap_code": "", "run_id": run_id, "run_status": status,
                        "device_execution_ids": [_identifier(str(item["result"].execution_id), "exec") for item in tools],
                        "device_tool_count": len(tools), "pending_tool_count": pending,
                        "identity_scope_verified": True, "original_catalog_caller_grants_verified": bool(tools),
                        "model_understanding_evaluated": False, "mutating_or_consuming_calls": 0,
                        "fixture_only_content_reads_verified": False}
                    if expected["denial"]:
                        seen, codes = self._denial(record, tools, expected, snapshots)
                        summary.update(denial_requested=True, precise_denial_verified=expected["required"] <= seen,
                            rejection_codes=codes, same_run_resource_links=0)
                        complete = expected["required"] <= seen
                    else:
                        result = self._positive(tools, expected)
                        proof, gap = self._vision(record, result["image_items"], expected["vision"], snapshots, visible)
                        summary.update(denial_requested=False, precise_denial_verified=False, rejection_codes=[],
                            same_run_resource_links=result["links"], fixture_checks=result["checks"],
                            fixture_checks_requested=result["requested"], **proof)
                        summary["fixture_only_content_reads_verified"] = bool(expected["fixture_only"])
                        summary["gap_code"] = gap
                        complete = expected["required"] <= result["seen"] and result["fixtures_complete"] and not gap
                        if complete and status == "completed" and expected["image_only"] and expected["vision"] == "primary":
                            summary.update(self._primary_reply(record))
                    summary["required_operation_count"] = len(expected["required"])
                    summary["observed_required_operation_count"] = len(expected["required"] & (seen if expected["denial"] else result["seen"]))
                    self._entry()
                    _check(owner.app.runtime_state.run_repository.get(run_id).state.revision == record.state.revision,
                        "run_changed_during_readback")
                    if not summary["waiting"]:
                        if not expected["denial"]:
                            _check(status == "completed", "positive_run_not_completed")
                        if not complete and not summary["gap_code"]:
                            _check(expected["required"] <= (seen if expected["denial"] else result["seen"]), "required_tool_not_observed")
                            _check(expected["denial"] or result["fixtures_complete"], "fixture_content_or_name_mismatch")
                        summary["completed"] = bool(complete)
                    return _json(summary)
            except DeviceReadProbeError as error:
                return _json({"ok": False, "completed": False, "waiting": False, "error_code": str(error),
                    "gap_code": "", "mutating_or_consuming_calls": 0})
            except Exception:
                # Exceptions from original codecs, validation or native authority
                # can embed payloads. Never stringify them in logs or summaries.
                return _json({"ok": False, "completed": False, "waiting": False,
                    "error_code": "registered_device_read.original_readback_unavailable", "gap_code": "",
                    "mutating_or_consuming_calls": 0})

    def _primary_reply(self, record):
        """Only this image-only fixture may expose a bounded original reply for human inspection."""
        finals = [item for item in self._owner.app.runtime.inspect_run_responses(str(record.state.run_id))
            if item.response is not None and item.response.kind.value == "final"]
        _check(len(finals) == 1 and finals[0].status.value == "delivered", "primary_reply_delivery_unproven")
        response = finals[0].response
        _check(response.run_id == record.state.run_id
            and response.reply_target.address.get("session_id") == record.root_event.session.session_id,
            "primary_reply_delivery_unproven")
        texts = [part.text for part in response.items if isinstance(part, ResponseTextItem) and part.text.strip()]
        _check(bool(texts), "primary_reply_text_unproven")
        text = "\n".join(texts)
        return {"primary_reply_text_observed": True, "primary_reply_excerpt": text[:512],
            "primary_reply_excerpt_truncated": len(text) > 512}


def create_registered_device_read_probe(bridge, registered_state):
    return RegisteredDeviceReadProbe(bridge, registered_state)


def create_registered_device_read_probe_checked(bridge, registered_state):
    """Keep setup failures observable without exporting private exception text."""
    try:
        return {"ok": True, "probe": create_registered_device_read_probe(bridge, registered_state),
            "error_code": "", "error_type": "", "runtime_binding_deferred": True}
    except DeviceReadProbeError as error:
        code = error.args[0] if error.args else ""
        if not isinstance(code, str) or not re.fullmatch(r"registered_device_read\.[a-z_]{1,100}", code):
            code = "registered_device_read.original_setup_unavailable"
        return {"ok": False, "probe": None, "error_code": code, "error_type": "DeviceReadProbeError"}
    except Exception as error:
        kind = type(error).__name__
        if not re.fullmatch(r"[A-Za-z_]{1,80}", kind):
            kind = "OriginalSetupError"
        return {"ok": False, "probe": None, "error_code": "registered_device_read.original_setup_unavailable",
            "error_type": kind}
