"""Passive, test-only audit of the registered original inspiration controller.

The real controller remains the only submit/pull/ACK consumer. This auditor
reads three exact current roots at most; it never creates or resumes work.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
import re
import threading
import time


PORT = "port:component-inspiration"
ROW_IDS = ("tidal_port", "red_sand_route", "cloud_ridge", "rainforest_ephemeris", "steam_city", "polar_border")
FIELD_IDS = ("character_name", "age_stage", "identity_profession", "cultural_imprint", "core_desire",
    "inner_conflict", "appearance", "clothing_belongings", "personality_habits", "ability_weakness",
    "key_relationships", "dialogue_style", "story_entry")
PHASES = frozenset({"setup", "generating", "stopping", "results", "combine", "completed", "completed_with_failures", "stopped"})
MAX_SNAPSHOT_BYTES = 256 * 1024
MAX_CURRENT_SESSIONS = 512
MAX_JOURNAL_EVENTS = 2048
MAX_JOURNAL_BYTES = 8 * 1024 * 1024
DEFAULT_REASON = "\u7528\u6237\u5426\u51b3\u6b64\u6761"
_IDENTITY_FIELDS = ("identity_directory", "formal_person_id", "workspace_database_key", "native_principal_id",
    "auth_session_id", "generation", "device_id")


class InspirationProbeError(RuntimeError):
    pass


def _check(value, code):
    if not value:
        raise InspirationProbeError("registered_inspiration." + code)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _check(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def _parse(raw, *, limit=MAX_SNAPSHOT_BYTES):
    _check(isinstance(raw, str), "json_not_text")
    _check(len(raw.encode("utf-8")) <= limit, "json_budget_exceeded")
    def constant(_value):
        raise InspirationProbeError("registered_inspiration.nonfinite_json")
    try:
        result = json.loads(raw, object_pairs_hook=_unique, parse_constant=constant)
    except InspirationProbeError:
        raise
    except (ValueError, TypeError):
        raise InspirationProbeError("registered_inspiration.invalid_json") from None
    _check(isinstance(result, dict), "json_root_not_object")
    return result


def _json(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _identifier(value):
    _check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,191}", value), "identifier_invalid")
    return value


def _utf16_length(value):
    return len(value.encode("utf-16-le")) // 2


def _js_trim(value):
    # ECMAScript WhiteSpace + LineTerminator, not Python's additional C0 spaces.
    return value.strip("\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff")


def _plain(document):
    _check(isinstance(document, dict) and set(document) == {"parts"}
        and isinstance(document["parts"], list) and len(document["parts"]) <= 32, "rich_document_invalid")
    _check(all(isinstance(part, dict) and set(part) == {"kind", "text"}
        and part["kind"] == "text" and isinstance(part["text"], str) for part in document["parts"]),
        "scenario_has_asset_or_unknown_part")
    return "".join(part["text"] for part in document["parts"])


def _template(value):
    _check(isinstance(value, dict) and value.get("schema_version") == "1", "template_invalid")
    _identifier(value["template_id"])
    _check(type(value["template_revision"]) is int and value["template_revision"] >= 1, "template_revision_invalid")
    _check(isinstance(value["name"], str) and 1 <= len(value["name"]) <= 240, "template_name_invalid")
    _check(isinstance(value["task_instruction"], str) and len(value["task_instruction"]) >= 60, "template_instruction_reduced")
    axis, fields = value["row_axis"], value["fields"]
    _check(axis["axis_id"] == "culture_archetype" and tuple(row["row_entry_id"] for row in axis["entries"]) == ROW_IDS,
        "default_six_rows_changed")
    _check(tuple(field["field_id"] for field in fields) == FIELD_IDS, "default_thirteen_fields_changed")
    _check(all(type(row["order"]) is int and row["order"] == index and isinstance(row["label"], str)
        and row["label"] and isinstance(row["description"], str) and row["description"]
        for index, row in enumerate(axis["entries"])), "default_row_details_invalid")
    _check(all(type(field["order"]) is int and field["order"] == index and field["required"] is True
        and type(field["max_length"]) is int and field["max_length"] == (80 if index < 2 else 240)
        and isinstance(field["label"], str) and field["label"] and _plain(field["explanation"])
        for index, field in enumerate(fields)), "default_field_details_invalid")
    labels = [field["label"] for field in fields]
    _check(len(set(labels)) == 13 and axis["label"] not in labels, "template_labels_not_unique")
    pattern = value["combination_pattern"]
    _check(isinstance(pattern, str) and 1 <= len(pattern) <= 8192, "combination_pattern_invalid")
    tokens = re.findall(r"\{([^{}]+)\}", pattern)
    remainder = re.sub(r"\{[^{}]+\}", "", pattern)
    _check("{" not in remainder and "}" not in remainder and set(tokens) == {*labels, axis["label"]},
        "scenario_combination_not_simple_full_template")
    return value


def _combined(template, row_id, values):
    entry = next(row for row in template["row_axis"]["entries"] if row["row_entry_id"] == row_id)
    replacements = {field["label"]: values[field["field_id"]] for field in template["fields"]}
    replacements[template["row_axis"]["label"]] = entry["label"]
    # One pass preserves literal placeholder-like text within generated values.
    return re.sub(r"\{([^{}]+)\}", lambda match: replacements[match[1]], template["combination_pattern"])


def _normalized_values(values, template):
    _check(isinstance(values, dict) and set(values) == set(FIELD_IDS), "rich_field_set_invalid")
    normalized = {}
    for field in template["fields"]:
        key, text = field["field_id"], values[field["field_id"]]
        _check(isinstance(text, str), "rich_value_not_text")
        trimmed = _js_trim(text)
        _check(trimmed and trimmed.lower() != "null", "rich_value_empty_or_null")
        if trimmed == "\u6682\u65e0":
            _check(field["required"] is False and text == "\u6682\u65e0", "rich_missing_required_value")
            normalized[key] = ""
            continue
        _check(_utf16_length(text) <= field["max_length"], "rich_value_length_invalid")
        _check(not any(ord(char) <= 8 or ord(char) in (11, 12, 127) or 14 <= ord(char) <= 31 for char in text),
            "rich_value_control_character")
        normalized[key] = trimmed
    return normalized


def _rich_result(raw, metadata, template):
    _check(isinstance(raw, str) and _utf16_length(raw) <= 16384, "rich_result_character_budget_exceeded")
    value = _parse(raw, limit=65536)
    batch = metadata["kind"] == "batch"
    keys = ({"schema_version", "generation_session_id", "round_id", "round_index", "rows"} if batch else
        {"schema_version", "generation_session_id", "round_id", "row_entry_id", "candidate_revision", "values"})
    _check(set(value) == keys and value["schema_version"] == "1"
        and value["generation_session_id"] == metadata["session_id"] and value["round_id"] == metadata["round_id"],
        "rich_result_identity_or_root_invalid")
    if batch:
        _check(type(value["round_index"]) is int and value["round_index"] == metadata["round_index"], "rich_round_index_invalid")
        rows, expected = value["rows"], set(ROW_IDS)
    else:
        _check(type(value["candidate_revision"]) is int and value["candidate_revision"] == metadata["candidate_revision"],
            "rich_candidate_revision_invalid")
        rows, expected = [{"row_entry_id": value["row_entry_id"], "values": value["values"]}], {metadata["row_id"]}
    _check(isinstance(rows, list) and len(rows) == len(expected)
        and all(isinstance(row, dict) and set(row) == {"row_entry_id", "values"} for row in rows)
        and {row["row_entry_id"] for row in rows} == expected, "rich_row_set_invalid")
    return {row["row_entry_id"]: _normalized_values(row["values"], template) for row in rows}


def _response_schema(template, metadata):
    values = {"type": "object", "additionalProperties": False, "properties": {}, "required": list(FIELD_IDS)}
    for field in template["fields"]:
        values["properties"][field["field_id"]] = {"type": "string", "minLength": 1,
            "maxLength": field["max_length"], "description":
            "\u5fc5\u586b\uff1b\u586b\u5199\u5b9e\u9645\u5185\u5bb9\uff0c\u6700\u957f " + str(field["max_length"])
            + " \u5b57\u7b26\uff0c\u4e0d\u5f97\u5199\u201c\u6682\u65e0\u201d\u3002"}
    props = {"schema_version": {"type": "string", "enum": ["1"]},
        "generation_session_id": {"type": "string", "enum": [metadata["session_id"]]},
        "round_id": {"type": "string", "enum": [metadata["round_id"]]}}
    if metadata["kind"] == "batch":
        props["round_index"] = {"type": "integer", "enum": [metadata["round_index"]]}
        props["rows"] = {"type": "array", "minItems": 6, "maxItems": 6,
            "items": {"type": "object", "additionalProperties": False,
                "properties": {"row_entry_id": {"type": "string", "enum": list(ROW_IDS)}, "values": values},
                "required": ["row_entry_id", "values"]}}
    else:
        props["row_entry_id"] = {"type": "string", "enum": [metadata["row_id"]]}
        props["candidate_revision"] = {"type": "integer", "enum": [metadata["candidate_revision"]]}
        props["values"] = values
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


class RegisteredInspirationProbe:
    """Read-only evidence, pinned to one already running registered owner."""

    def __init__(self, bridge, guard):
        self.bridge, self.guard = bridge, guard
        self._lock = threading.RLock()
        self._failure = None
        self._begun = False
        self._binding = self._owner = self._kernel = self._component = self._catalog = None
        self._catalog_snapshot = self._projection = self._epoch = None
        self._session_id = self._template = self._baseline = self._regeneration = None
        self._known_refs, self._verified = {}, {}
        self._count = self._calls_before = self._blocked = 0

    def _entry(self):
        from mobile_channel_catalog import MobileChannelCatalog, MobileRuntimeProjection
        from core.yichen_llm_workbench.v2.task_runtime_kernel import CurrentTaskProductionKernel
        from live_channel_smoke import SingleRequestGuard
        bridge = self.bridge
        _check(isinstance(self.guard, SingleRequestGuard) and hasattr(self.guard, "calls"), "approved_guard_missing")
        owner = bridge._require_owner()
        identity = bridge._require_identity()
        with identity.authenticated_operation() as snapshot:
            _check(snapshot.get("authenticated") is True and not snapshot.get("backup_confirmation_required"),
                "identity_not_native_ready")
            binding = tuple(snapshot[name] for name in _IDENTITY_FIELDS)
            identity.authorize(owner.formal_host.scope, action="mobile.runtime.boundary")
        component, port, host = bridge._component_workbench, bridge._component_port, bridge._component_host
        _check(component is not None and port is not None and host is not None
            and component.scope == owner.formal_host.scope == host.scope
            and port.scope == host.scope and port.workbench is component and port.formal_host is host
            and host.identity is identity and bridge._formal_host is owner.formal_host,
            "component_same_scope_binding_missing")
        _check(bridge._component_binding == (binding[4], binding[5], binding[0]), "component_auth_binding_changed")
        owner.workbench.authorize_component()
        _check(owner.workbench._active is True and owner.workbench.host.phase == "running", "workbench_not_running")
        kernel = owner.workbench.host._kernel
        _check(type(kernel) is CurrentTaskProductionKernel, "original_current_kernel_missing")
        catalog, projection = owner.channel_catalog, owner.channel_projection
        _check(type(catalog) is MobileChannelCatalog and catalog is bridge._channel_catalog
            and type(projection) is MobileRuntimeProjection and projection.credentials is catalog.credentials
            and owner.workbench.credentials is projection.credentials and owner._uses_environment_key is False,
            "formal_shared_catalog_or_credentials_invalid")
        visible = catalog.snapshot()
        _check(len(visible["channels"]) == 1 and projection.catalog_revision == visible["catalog_revision"]
            and visible["bindings"] == projection.bindings
            and projection.beichen_binding == projection.bindings["workbench"]["parent"]
            and visible["bindings"]["beichen"]["primary_chat"] == projection.beichen_binding
            and owner.workbench.model_ref == projection.workbench_model_ref,
            "formal_shared_binding_invalid")
        credential = visible["channels"][0]["credential"]
        _check(credential["credential_present"] is True and credential["storage"] == "session"
            and credential["remembered"] is False and visible["channels"][0]["available"] is True,
            "session_only_credential_unavailable")
        _check(owner.app.llm_core_runtime.shared_call_queue is owner.call_queue
            and owner.workbench.host._arguments["provider_runtime_host"]._shared_call_queue is owner.call_queue,
            "physical_queue_not_shared")
        with self.guard.lock:
            _check(self.guard.no_live is False and type(self.guard.count) is int and self.guard.count >= self._count
                and type(self.guard.blocked) is int and self.guard.blocked == self._blocked, "transport_guard_not_healthy")
            calls = self.guard.calls[self._calls_before:]
            _check(all(call["status"] == 200 and call["finish_reason"] in {"stop", "tool_calls"} for call in calls),
                "transport_response_incomplete")
            self._count = self.guard.count
        _check(component.admission_unknown is False, "component_admission_unknown")
        if self._binding is not None:
            _check(binding == self._binding and owner is self._owner and kernel is self._kernel
                and component is self._component and catalog is self._catalog and projection is self._projection
                and kernel.coordinator.registry.owner_epoch == self._epoch and visible == self._catalog_snapshot,
                "registered_binding_or_owner_epoch_changed")
        return binding, owner, kernel, component, catalog, projection, visible

    def _run(self, operation):
        with self._lock:
            if self._failure is not None:
                return _json({"ok": False, "completed": False, "error_code": self._failure})
            try:
                with self.bridge._lock:
                    result = operation()
                return _json({"ok": True, "read_only": True, **result})
            except InspirationProbeError as error:
                self._failure = str(error)
            except Exception as error:
                # No exception messages, payload, credentials or private result text.
                self._failure = "registered_inspiration.internal_" + type(error).__name__
            return _json({"ok": False, "completed": False, "error_code": self._failure})

    def begin(self, snapshot_json):
        def operation():
            _check(not self._begun, "begin_already_called")
            snapshot = _parse(snapshot_json)
            session = snapshot.get("session")
            _check(session is None or isinstance(session, dict), "initial_session_invalid")
            with self.guard.lock:
                self._count, self._blocked, self._calls_before = self.guard.count, self.guard.blocked, len(self.guard.calls)
            binding, owner, kernel, component, catalog, projection, visible = self._entry()
            sessions = kernel.coordinator.sessions()
            _check(len(sessions) <= MAX_CURRENT_SESSIONS and not component.pending and not component.reports,
                "initial_component_work_not_settled")
            self._old_roots = {item.spec.execution_id for item in sessions}
            self._old_session_id = None if session is None else _identifier(session["generation_session_id"])
            self._binding, self._owner, self._kernel, self._component = binding, owner, kernel, component
            self._catalog, self._projection, self._catalog_snapshot = catalog, projection, deepcopy(visible)
            self._epoch = kernel.coordinator.registry.owner_epoch
            self._started_ms = time.time_ns() // 1_000_000
            self._begun = True
            self._entry()
            return {"completed": True, "begun": True, "same_registered_owner": True,
                "formal_shared_catalog": True, "session_only_credentials": True, "single_channel_queue": True}
        return self._run(operation)

    def expect_regeneration(self, round_id, row_id, reason=DEFAULT_REASON):
        def operation():
            _check(self._begun and self._baseline is not None and self._regeneration is None, "regeneration_without_verified_batch")
            self._entry()
            _identifier(round_id)
            _check(row_id in ROW_IDS and isinstance(reason, str) and 1 <= _utf16_length(reason) <= 160, "regeneration_target_invalid")
            rows = {(row["round_id"], row["row_entry_id"]): row for round_ in self._baseline["rounds"] for row in round_["rows"]}
            _check((round_id, row_id) in rows, "regeneration_target_not_in_baseline")
            self._regeneration = {"round_id": round_id, "row_id": row_id, "reason": reason,
                "candidate_revision": rows[(round_id, row_id)]["candidate_revision"] + 1}
            return {"completed": True, "regeneration_expected": True, "expected_execution_count": 3}
        return self._run(operation)

    def _metadata(self, snapshot):
        session = snapshot.get("session")
        if session is None or session.get("generation_session_id") == self._old_session_id:
            return None, {}
        _check(isinstance(session, dict) and session["schema_version"] == "1", "session_invalid")
        session_id = _identifier(session["generation_session_id"])
        if self._session_id is None:
            created = datetime.fromisoformat(session["created_at"].replace("Z", "+00:00"))
            _check(created.tzinfo is not None and int(created.timestamp() * 1000) >= self._started_ms - 1000,
                "session_predates_begin")
            _template(session["template"])
            _check(session["template"] == snapshot["template"], "controller_session_template_mismatch")
            self._session_id, self._template = session_id, deepcopy(session["template"])
            self._extra_prompt = deepcopy(session["extra_prompt"])
            _plain(self._extra_prompt)
        _check(session_id == self._session_id and session["template"] == self._template
            and snapshot["template"] == self._template and session["extra_prompt"] == self._extra_prompt,
            "session_or_template_changed")
        _check(type(session["target_rounds"]) is int and session["target_rounds"] == 2
            and session["phase"] in PHASES and session["stop_requested"] is False
            and session["cache_limit_reached"] is False, "two_round_session_contract_invalid")
        _check(isinstance(session["rounds"], list) and len(session["rounds"]) <= 2, "round_count_invalid")
        refs, round_ids = {}, set()
        for index, round_ in enumerate(session["rounds"], 1):
            round_id = _identifier(round_["round_id"])
            _check(round_id not in round_ids and type(round_["round_index"]) is int and round_["round_index"] == index,
                "round_identity_or_order_invalid")
            round_ids.add(round_id)
            _check(not round_["attempt_history"] and not round_["rejected_rows"] and len(round_["attempts"]) <= 2,
                "unexpected_round_retry_or_rejection")
            for attempt_index, attempt in enumerate(round_["attempts"], 1):
                _check(attempt["kind"] == "generation" and attempt["attempt_index"] == attempt_index
                    and attempt["source_revision"] == self._template["template_revision"], "attempt_contract_invalid")
                object_id = attempt["business_object_id"]
                metadata = {"session_id": session_id, "round_id": round_id, "round_index": index,
                    "external_task_ref": _identifier(attempt["external_task_ref"]), "kind": "batch", "row_id": None,
                    "candidate_revision": None}
                if object_id != "round:" + round_id:
                    expected = self._regeneration
                    _check(expected is not None and round_id == expected["round_id"]
                        and object_id == "row:" + round_id + ":" + expected["row_id"] + ":" + str(expected["candidate_revision"]),
                        "unexpected_single_row_attempt")
                    metadata.update(kind="single_row", row_id=expected["row_id"], candidate_revision=expected["candidate_revision"])
                else:
                    _check(attempt_index == 1, "duplicate_batch_attempt")
                _check(attempt["status"] in {"submitted", "pending", "succeeded"}, "controller_attempt_failed")
                ref = attempt.get("execution_ref")
                if ref is None:
                    _check(attempt["status"] == "submitted", "attempt_execution_ref_missing")
                    continue
                _check(isinstance(ref, str) and re.fullmatch(r"task:[0-9a-f]{64}", ref) and ref not in refs,
                    "execution_ref_invalid_or_duplicate")
                _check(ref not in self._known_refs or self._known_refs[ref] == metadata, "execution_ref_rebound")
                refs[ref] = metadata
            _check(len(round_["rows"]) <= 6 and len({row["row_entry_id"] for row in round_["rows"]}) == len(round_["rows"])
                and all(row["row_entry_id"] in ROW_IDS and row["round_id"] == round_id
                    and row["round_index"] == index for row in round_["rows"]), "projected_row_identity_invalid")
        _check(len(refs) <= (3 if self._regeneration else 2), "execution_count_exceeded")
        _check(snapshot.get("active_execution_ref") is None or snapshot["active_execution_ref"] in refs, "active_execution_unbound")
        self._known_refs.update(refs)
        return session, refs

    def _journal(self, session, ref, metadata, report, acknowledgment):
        from core.yichen_llm_workbench.v2.contracts import canonical_sha256
        from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskSubmitRequest
        admitted, terminal, acknowledgments, model_count = [], [], [], 0
        offset, size, count = 0, 0, 0
        for _page in range(17):
            page = self._kernel.coordinator.journal.read(session.spec.root_execution_id, offset=offset, limit=128,
                scan_limit=128, scan_byte_limit=MAX_JOURNAL_BYTES)
            _check(not page.diagnostics, "journal_diagnostic")
            for event in page.events:
                location = event.location
                _check(location.execution_id == session.spec.execution_id
                    and location.root_execution_id == session.spec.root_execution_id
                    and location.parent_execution_id is None, "journal_root_or_parent_mismatch")
                count += 1
                size += location.length
                _check(count <= MAX_JOURNAL_EVENTS and size <= MAX_JOURNAL_BYTES, "journal_budget_exceeded")
                if location.kind == "task_admitted":
                    admitted.append(event.payload)
                elif location.kind == "task_terminal":
                    terminal.append(event.payload)
                elif location.kind == "terminal_report_ack":
                    acknowledgments.append(event.payload)
                elif location.kind == "model_request":
                    model_count += 1
            if page.next_offset is None:
                break
            _check(type(page.next_offset) is int and page.next_offset > offset, "journal_cursor_invalid")
            offset = page.next_offset
        else:
            raise InspirationProbeError("registered_inspiration.journal_page_budget_exceeded")
        _check(len(admitted) == len(terminal) == len(acknowledgments) == 1 and model_count >= 1, "journal_lifecycle_incomplete")
        request = StandardTaskSubmitRequest.model_validate_json(_json(admitted[0]["request"]))
        _check(canonical_sha256(request) == session.submission_sha256
            and admitted[0]["origin"] == self._owner.workbench._origins[self._owner.workbench.COMPONENT].model_dump(mode="json"),
            "admitted_request_or_origin_mismatch")
        self._request(request, metadata)
        final, ack_event = terminal[0], acknowledgments[0]
        _check(canonical_sha256(final) == report.final_record_sha256 == session.terminal_business_sha256
            and final["disposition"] == "completed" and final["summary"] == report.result_summary
            and final["open_responsibilities"] == 0
            and all(final[key] is True for key in ("acceptance_coverage_verified", "required_evidence_committed", "structured_self_review_committed")),
            "terminal_business_record_mismatch")
        _check(ack_event["report_ref"] == report.report_ref and ack_event["disposition"] == "accepted"
            and ack_event["request_sha256"] == canonical_sha256(acknowledgment[0])
            and ack_event["acknowledged_at_unix_ms"] == acknowledgment[1], "ack_business_record_mismatch")
        return _rich_result(report.result_summary, metadata, self._template)

    def _request(self, request, metadata):
        _check(request.task_port_ref == PORT and request.external_task_ref == request.caller_idempotency_key == metadata["external_task_ref"]
            and not request.task_files and not request.asset_bindings, "submitted_port_ref_or_assets_invalid")
        context = request.context
        _check(set(context) == {"instructions", "task_input", "prompt_parts"}
            and isinstance(context["instructions"], str) and len(context["instructions"]) >= 500,
            "submitted_original_protocol_missing")
        extra_parts = [{"type": "text", "text": part["text"]} for part in self._extra_prompt["parts"] if part["text"]]
        _check(context["prompt_parts"] == extra_parts, "submitted_extra_prompt_changed")
        template, task = self._template, context["task_input"]
        entries = template["row_axis"]["entries"]
        if metadata["kind"] == "single_row":
            entries = [row for row in entries if row["row_entry_id"] == metadata["row_id"]]
        expected = {"template_name": template["name"], "template_revision": template["template_revision"],
            "task_instruction": template["task_instruction"],
            "row_axis": {"axis_id": template["row_axis"]["axis_id"], "label": template["row_axis"]["label"],
                "entries": [{key: row[key] for key in ("row_entry_id", "label", "description")} for row in entries]},
            "fields": [{"field_id": field["field_id"], "label": field["label"], "explanation": _plain(field["explanation"]),
                "required": field["required"], "max_length": field["max_length"], "missing_value": "\u4e0d\u5141\u8bb8\u7f3a\u5931"}
                for field in template["fields"]], "combination_pattern": template["combination_pattern"],
            "generation_session_id": metadata["session_id"], "round_id": metadata["round_id"],
            "round_index": metadata["round_index"], "response_schema": _response_schema(template, metadata)}
        _check(task == expected, "submitted_full_template_or_response_schema_changed")
        business = {"generation_session_id": metadata["session_id"], "round_id": metadata["round_id"],
            "template_revision": template["template_revision"], "has_images": False}
        if metadata["kind"] == "batch":
            business.update(row_count=6, field_count=13)
        else:
            business.update(row_entry_id=metadata["row_id"], candidate_revision=metadata["candidate_revision"],
                rejection_reason=self._regeneration["reason"])
        _check(request.business_input == business and len(request.acceptance_contract.criteria) == 3
            and len(request.acceptance_contract.forbidden_outcomes) == 2, "submitted_business_or_acceptance_changed")

    def _tasks(self, refs):
        from core.yichen_llm_workbench.v2.contracts import canonical_sha256
        from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskTerminalReportAckRequest
        from core.yichen_llm_workbench.v2.terminal_reports import TerminalReport
        sessions = self._kernel.coordinator.sessions()
        _check(len(sessions) <= MAX_CURRENT_SESSIONS, "current_session_inventory_budget_exceeded")
        by_ref = {self._kernel.task_port_service.execution_ref(item): item for item in sessions}
        waiting, results = None, {}
        for ref, metadata in refs.items():
            session = by_ref.get(ref)
            _check(session is not None and session.spec.execution_id not in self._old_roots
                and session.spec.root_execution_id == session.spec.execution_id and session.spec.parent_execution_id is None
                and session.spec.caller.origin == self._owner.workbench._origins[self._owner.workbench.COMPONENT]
                and session.spec.request.task_port_ref == PORT and session.spec.request.external_task_ref == metadata["external_task_ref"]
                and int(session.created_at.timestamp() * 1000) >= self._started_ms - 1000, "execution_not_current_test_root")
            with session.changed:
                owner_snapshot = session.owner.snapshot()
                _check(self._kernel.coordinator.registry.get(session.spec.execution_id) is session.owner
                    and owner_snapshot.version.owner_epoch == self._epoch, "task_owner_epoch_mismatch")
                _check(owner_snapshot.unknown_attempt_count == 0, "task_physical_outcome_unknown")
                if session.lifecycle.value != "terminal":
                    waiting = "task_terminal_pending"
                    continue
                _check(session.terminal_disposition.value == "completed" and not session.errors and session.release_error is None,
                    "workbench_terminal_failed")
                if not session.done.is_set() or owner_snapshot.status.value != "retired":
                    waiting = "physical_retirement_pending"
                    continue
                _check(owner_snapshot.open_attempt_count == owner_snapshot.pending_child_count == 0 and not session.children,
                    "retired_task_has_open_responsibility")
                if session.report is None:
                    waiting = "original_controller_report_pull_pending"
                    continue
                _check(type(session.report) is TerminalReport, "original_typed_report_missing")
                report = TerminalReport.model_validate_json(session.report.model_dump_json())
                _check(report.execution_ref == ref and report.external_task_ref == metadata["external_task_ref"]
                    and report.task_port_ref == PORT and report.result_summary == session.summary
                    and report.terminal_disposition.value == "completed" and report.error_count == 0
                    and report.final_record_sha256 == session.terminal_business_sha256
                    and report.report_ref == "terminal-report:" + canonical_sha256([ref, session.terminal_business_sha256])
                    and report.finalized_at_unix_ms == int(session.finalized_at.timestamp() * 1000)
                    and all(getattr(report, key) is True for key in ("acceptance_coverage_verified", "required_evidence_committed", "structured_self_review_committed")),
                    "terminal_report_invalid")
                acknowledgment = session.acknowledgements.get(report.report_ref)
                if acknowledgment is None:
                    waiting = "original_controller_exact_ack_pending"
                    continue
                _check(set(session.acknowledgements) == {report.report_ref}
                    and isinstance(acknowledgment, tuple) and len(acknowledgment) == 2
                    and type(acknowledgment[0]) is StandardTaskTerminalReportAckRequest
                    and acknowledgment[0].report_ref == report.report_ref and acknowledgment[0].disposition.value == "accepted"
                    and acknowledgment[0].reason is None
                    and acknowledgment[0].caller_idempotency_key == "ack:" + report.report_ref[-64:]
                    and type(acknowledgment[1]) is int and acknowledgment[1] >= report.finalized_at_unix_ms,
                    "terminal_exact_ack_invalid")
                _check(ref not in self._component.pending and report.report_ref not in self._component.reports,
                    "component_exact_ack_not_adopted")
                stamp = (report.report_sha256, acknowledgment[0].model_dump_json(), acknowledgment[1], session.submission_sha256)
                if ref not in self._verified:
                    self._verified[ref] = (stamp, self._journal(session, ref, metadata, report, acknowledgment))
                _check(self._verified[ref][0] == stamp, "verified_terminal_evidence_changed")
                results[ref] = self._verified[ref][1]
        return results, waiting, sessions

    def _adoption(self, session, refs, results):
        _check(len(session["rounds"]) == 2, "final_round_count_invalid")
        baseline_rows = {} if self._baseline is None else {(row["round_id"], row["row_entry_id"]): row
            for round_ in self._baseline["rounds"] for row in round_["rows"]}
        for round_ in session["rounds"]:
            _check(round_["status"] == "accepted" and len(round_["rows"]) == 6
                and tuple(row["row_entry_id"] for row in round_["rows"]) == ROW_IDS
                and all(attempt["status"] == "succeeded" for attempt in round_["attempts"]), "controller_final_round_not_adopted")
            batch_refs = [ref for ref, meta in refs.items() if meta["round_id"] == round_["round_id"] and meta["kind"] == "batch"]
            _check(len(batch_refs) == 1 and batch_refs[0] in results, "batch_exact_result_missing")
            revisions = {}
            for row in round_["rows"]:
                identity = (round_["round_id"], row["row_entry_id"])
                regenerated = self._regeneration is not None and identity == (self._regeneration["round_id"], self._regeneration["row_id"])
                if regenerated:
                    single = [ref for ref, meta in refs.items() if meta["kind"] == "single_row"]
                    _check(len(single) == 1 and single[0] in results, "single_row_exact_result_missing")
                    expected_values, revision = results[single[0]][row["row_entry_id"]], self._regeneration["candidate_revision"]
                    original = baseline_rows[identity]
                    history = [*original.get("rejected_history", []), {"candidate_revision": original["candidate_revision"],
                        "values": original["values"], "combined_text": original["combined_text"], "reason": self._regeneration["reason"]}]
                    _check(row.get("rejected_history", []) == history, "rejected_candidate_history_not_preserved")
                else:
                    expected_values, revision = results[batch_refs[0]][row["row_entry_id"]], 1
                    _check(not row.get("rejected_history", []), "unexpected_rejected_candidate_history")
                    if self._regeneration is not None:
                        _check(row == baseline_rows[identity], "regeneration_changed_another_row")
                _check(type(row["candidate_revision"]) is int and row["candidate_revision"] == revision
                    and row["status"] == "valid" and row["values"] == expected_values
                    and row["combined_text"] == _combined(self._template, row["row_entry_id"], expected_values),
                    "controller_values_revision_or_combination_not_adopted")
                revisions[row["row_entry_id"]] = revision
            _check(round_["candidate_revisions"] == revisions, "controller_candidate_revision_map_invalid")

    def observe(self, snapshot_json, checkpoint="progress"):
        def operation():
            _check(self._begun and checkpoint in {"progress", "batch", "regenerated", "combined"}, "observation_checkpoint_invalid")
            self._entry()
            snapshot = _parse(snapshot_json)
            session, refs = self._metadata(snapshot)
            if session is None:
                return {"completed": False, "waiting_code": "new_controller_session_pending", "execution_count": 0}
            _check(checkpoint != "batch" or self._regeneration is None, "batch_checkpoint_after_regeneration")
            _check(checkpoint != "regenerated" or self._regeneration is not None, "regenerated_checkpoint_without_expectation")
            results, waiting, sessions = self._tasks(refs)
            expected_count = 3 if self._regeneration else 2
            projection_settled = (len(refs) == expected_count and len(results) == expected_count and len(session["rounds"]) == 2
                and snapshot.get("active_execution_ref") is None and session["phase"] in {"completed", "results", "combine"}
                and all(round_["status"] == "accepted" and len(round_["rows"]) == 6
                    and all(row["status"] == "valid" for row in round_["rows"]) for round_ in session["rounds"]))
            if not projection_settled:
                self._entry()
                return {"completed": False, "waiting_code": waiting or "controller_adoption_pending",
                    "execution_count": len(refs), "terminal_exact_ack_count": len(results), "phase": session["phase"]}
            new_roots = {self._kernel.task_port_service.execution_ref(item) for item in sessions if item.spec.execution_id not in self._old_roots}
            _check(new_roots == set(refs) and not self._component.pending and not self._component.reports,
                "unexpected_new_root_or_component_work")
            with self._owner.call_queue._condition:
                _check(not self._owner.call_queue._channels, "physical_queue_not_quiet")
            self._adoption(session, refs, results)
            if self._baseline is None:
                _check(self._regeneration is None, "missing_initial_baseline")
                self._baseline = deepcopy(session)
            if checkpoint == "combined" and session["phase"] != "combine":
                return {"completed": False, "waiting_code": "original_controller_combine_pending", "execution_count": len(refs)}
            self._entry()
            return {"completed": True, "checkpoint": checkpoint, "execution_count": len(refs),
                "terminal_exact_ack_count": len(results), "template_row_count": 6, "template_field_count": 13,
                "round_count": 2, "valid_rows": 12, "combined_rows": 12, "rich_schema_closed": True,
                "all_controller_values_adopted": True, "all_terminal_business_records_verified": True,
                "single_row_regeneration_verified": self._regeneration is not None,
                "other_rows_unchanged": self._regeneration is not None,
                "rejected_history_preserved": self._regeneration is not None,
                "current_original_owner_epoch": True, "model_queue_channels": 0,
                "request_count": self._count, "quality_evaluation_required": True,
                "actual_txt_file_readback_required": True}
        return self._run(operation)


def create_registered_inspiration_probe(bridge, guard):
    """Two positional, trusted objects from the same registered runpy context."""
    return RegisteredInspirationProbe(bridge, guard)
