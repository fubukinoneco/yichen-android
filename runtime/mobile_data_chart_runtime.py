"""Fixed chart sessions and explicit delivery, using the original tool boundary."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from itertools import islice
import hashlib
import json
import re
import struct
import threading
import time
from uuid import uuid4

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities.execution_evidence import ToolEffectReceipt
from core.beichen_hub.capabilities.provider import CapabilityHandlerResult, ToolExecutionContext
from core.beichen_hub.contracts import AttachmentReference, canonical_json_hash, utc_now
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HUB_RUN_NOT_FOUND, HubRuntimeError
from mobile_data_chart import (MAX_CHARTS, MAX_REQUEST_BYTES, MAX_RESULT_BYTES, PREFIX,
    SCHEMAS, chart_entry, chart_form)
from mobile_data_chart_sessions import ChartError, ChartSessionStore, digest, encode
from mobile_data_chart_guidance import (COMMON_TEXT_FIELDS, NAVIGATE_FIELDS, REGISTRATION_GUIDE, ROLE_FIELDS,
    data_hints, delivery_guidance, form_output, locked_fields, registration_template, repair_payload)
from mobile_document_files import DocumentFiles, DocumentFileError
from mobile_media_payload_cache import scope_for_record
from mobile_data_chart_presentations import PRESENTATION_TYPES, validate_presentation


MAX_PNG_BYTES = 8 * 1024 * 1024
_REGISTRATION_KEYS = frozenset({"id", "branch", "type", "title", "note_id", "note_version", "audience",
    "question", "prototype", "object", "angle", "purpose", "source", "limits", "semantics", "data"})


def _require(condition, code):
    if not condition:
        raise ChartError(code)


def _text(value, name):
    _require(isinstance(value, str) and bool(value.strip()) and len(value) <= 8000, "invalid_" + name)


def _identifier(value):
    _require(isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value) is not None, "invalid_instance")


def _invalid(code, issues):
    error = ChartError(code)
    error.input_issues = issues
    raise error


def _missing_text(value, fields, prefix):
    return [{"path": prefix + key, "rule": "必填非空文字，最多8000字符；不能用未知或虚构材料补齐"}
        for key in fields if not isinstance(value.get(key), str) or not value[key].strip() or len(value[key]) > 8000]


def _schema_issues(errors):
    issues = []
    public_fields = _REGISTRATION_KEYS | {"request", "session", "action", "trigger", "need", "trigger_evidence",
        "expected_gain", "confusion_evidence", "single_insufficient", "reason", "prior_explanation_refs", "selection",
        "pairwise", "ids", "distinction", "registrations", "registration", "chart_refs", "idempotency_key"}
    for error in errors:
        # Error messages may quote supplied values; only publish fixed schema paths/rules.
        path = ".".join("[]" if isinstance(part, int) else part if part in public_fields else "<field>"
            for part in error.absolute_path)
        issues.append({"path": path or "arguments", "rule": "公开参数结构不符：" + str(error.validator) + "；按已披露schema/返回模板填写"})
        if len(issues) == 24:
            break
    return issues


def _bounded(value):
    # Reserve the original model-facing status/output envelope, not just its
    # inner form. Oversized disclosures fail intact; they are never truncated.
    if len(encode({"status": "succeeded", "output": value}).encode("utf-8")) > MAX_RESULT_BYTES - 1024:
        raise ChartError("result_budget_exceeded_select_fewer")
    return value


class MobileDataChartRuntime:
    def __init__(self, owner, *, files=None, store=None):
        self.owner, self.host, self.scope = owner, owner.formal_host, owner.formal_host.scope
        self.store = store if store is not None else ChartSessionStore(owner.root / "data_chart")
        self.files = files if files is not None else DocumentFiles(owner.root / "documents",
            self.host.identity.library_path, payload_cache=owner.media_payload_cache)
        self._active_lock, self._active, self._closed = threading.RLock(), {}, False
        self._validators = {name: Draft202012Validator(schema) for name, schema in SCHEMAS.items()}
        repository = owner.app.runtime_state.run_repository
        def active(run):
            try:
                record = repository.get(run)
            except HubRuntimeError as error:
                if error.code == HUB_RUN_NOT_FOUND:
                    return False
                return True
            return record is not None and record.state.status.value not in {"completed", "failed", "cancelled", "timed_out"}
        self._run_active, self._reconciled = active, False
        self._last_maintenance = None

    def maintenance(self, *, force=False):
        if self._closed or getattr(self.owner.app.runtime_state, "_started", False) is not True:
            return
        now = time.monotonic()
        with self._active_lock:
            if not force and self._last_maintenance is not None and now - self._last_maintenance < 60:
                return
            self.store.clean_inactive(self._run_active)
            self.store.purge_expired()
            self._last_maintenance, self._reconciled = now, True

    def _current(self, name, arguments, context):
        _require(type(context) is ToolExecutionContext and context.current_execution_id is not None
            and not self._closed and not context.is_cancelled() and self.host.scope == self.scope, "caller_inactive")
        app = self.owner.app
        _require(app.runtime.lifecycle_status.value == "running"
            and context.runtime_generation == app.runtime.generation, "runtime_generation_changed")
        with self.host.identity.authenticated_operation() as authenticated:
            _require(authenticated.get("auth_session_id") == self.scope.auth_session_id
                and authenticated.get("generation") == self.scope.auth_generation, "scope_generation_changed")
            self.host.governance.authorize(self.scope, action=PREFIX + name)
            record = self.host.trusted_run(str(context.run_id), read_only=True)
            event, target = record.root_event, record.root_event.reply_target
            _require(record.state.status.value == "running" and event == context.root_event
                and context.event_id == event.event_id and context.source == event.source
                and context.actor == event.actor and context.session == event.session
                and context.reply_target == target and target is not None, "run_binding_invalid")
            native = (event.source.adapter == target.adapter == "native_frontend"
                and event.source.instance_id == target.instance_id == "native-default"
                and target.address.get("session_id") == event.session.session_id)
            workspace = self.owner.workspace_runtime
            supported = getattr(workspace, "meme_output_supported", None)
            projected = (event.source.adapter == target.adapter == "yichen_framework" and callable(supported)
                and workspace.owns_record(record) and supported(record))
            _require(native or projected, "current_conversation_required")
            repository = app.runtime_state.tool_executions
            row = repository._database.read_one("SELECT * FROM tool_executions WHERE execution_id=?",
                (str(context.current_execution_id),))
            _require(row is not None and row["status"] == "reserved", "original_execution_required")
            request = repository._decode_request(row)
            _require(request.capability_id == PREFIX + name and request.llm_name == "beichen_data_chart_" + name
                and request.run_id == context.run_id and request.invocation_id == context.invocation_id
                and request.arguments == arguments and request.arguments_hash == canonical_json_hash(arguments)
                and request.catalog_generation == context.catalog_snapshot.generation
                and request.catalog_hash == context.catalog_snapshot.catalog_hash, "original_execution_mismatch")
        return record

    def _binding(self, record, context):
        return {"identity_key": digest({"workspace": self.scope.workspace_id, "person": self.scope.person_id,
                "source": self.scope.source_scope_id}), "auth_session_id": self.scope.auth_session_id,
            "auth_generation": self.scope.auth_generation, "run_id": str(context.run_id),
            "event_id": str(record.root_event.event_id), "conversation": scope_for_record(record),
            "runtime_generation": context.runtime_generation}

    def execute(self, name, arguments, context):
        try:
            _require(name in self._validators, "request_invalid")
            _require(len(encode(arguments).encode("utf-8")) <= MAX_REQUEST_BYTES, "request_too_large")
            errors = list(islice(self._validators[name].iter_errors(arguments), 24))
            if errors:
                _invalid("request_invalid", _schema_issues(errors))
            record = self._current(name, arguments, context)
            self.maintenance(force=not self._reconciled)
            binding = self._binding(record, context)
            _require(context.begin_effect() is None, "effect_gate_rejected")
            if name == "send":
                result = self._send(binding, arguments, context)
            else:
                request = arguments["request"]
                _identifier(request["session"])
                if request.get("action") == "form":
                    branch = request.get("branch")
                    if branch not in {item["id"] for item in chart_entry()["navigation"]}:
                        _invalid("form_branch_required", [{"path": "request.branch", "rule": "form必填完整类型标识，例如bar.general.v2；合法值见schema.branch.enum"}])
                    _require("registration" not in request and "registrations" not in request, "form_arguments_invalid")
                    result = form_output(chart_entry(), chart_form(branch), branch, request["session"], name)
                elif name == "render":
                    if "registration" not in request:
                        _invalid("registration_required", [{"path": "request.registration", "rule": "render须完整登记；不知道字段时先action=form和branch只读表单，不开始会话"}])
                    result = self._standalone(binding, request, arguments, context)
                elif request["action"] == "submit":
                    result = self._submit(binding, request, arguments, context, name)
                else:
                    result = self.store.mutate(binding, request["session"],
                        lambda state: self._stage(state, request))
            if name != "send" and result.get("stage") == 3:
                result = self._generation_guidance(result)
            self._current(name, arguments, context)
            result = _bounded(result)
            public = {key: value for key, value in result.items() if key != "_response_attachments"}
            return CapabilityHandlerResult(output=result, effect_receipt=ToolEffectReceipt(
                receipt_id="data_chart:" + str(context.current_execution_id), owner_id="android_data_chart",
                effect_identity="data_chart:" + str(context.current_execution_id), committed_at=utc_now(),
                result_ref="data_chart:" + str(context.current_execution_id), result_hash=canonical_json_hash(public)))
        except ChartError as error:
            if error.outcome_unknown:
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "Chart outcome is unconfirmed; inspect the original execution, do not replay or resend.",
                    details={"error_code": error.code}, retryable=False) from error
            guidance = repair_payload(error.code, getattr(error, "input_issues", None), tool=name)
            raise HubRuntimeError(error.code, encode(guidance), details=guidance, retryable=False) from error
        except (TypeError, ValueError, RecursionError) as error:
            raise HubRuntimeError("mobile.data_chart.request_invalid", "Invalid bounded chart request.", retryable=False) from error

    def _stage(self, state, request):
        action = request["action"]
        if action == "navigate":
            _require(state is None, "session_exists_or_expired")
            issues = _missing_text(request, NAVIGATE_FIELDS, "request.")
            if request.get("trigger") not in {"teaching", "explicit_visual_request", "persistent_confusion"}:
                issues.insert(0, {"path": "request.trigger", "rule": "navigate必填teaching、explicit_visual_request或persistent_confusion"})
            if request.get("trigger") == "persistent_confusion":
                refs = request.get("prior_explanation_refs")
                if not (isinstance(refs, list) and 0 < len(refs) <= 32
                        and all(isinstance(value, str) and value.strip() and len(value) <= 8000 for value in refs)):
                    issues.append({"path": "request.prior_explanation_refs", "rule": "persistent_confusion必填1至32条已有解释的真实引用"})
                issues.extend(_missing_text(request, ("confusion_evidence",), "request."))
            if issues:
                first = issues[0]["path"].rsplit(".", 1)[-1]
                _invalid("trigger_invalid" if first == "trigger" else "invalid_" + first, issues)
            entry = chart_entry()
            state = {"version": entry["version"], "stage": 1, "trigger": request["trigger"],
                "need": request["need"], "evidence": request["trigger_evidence"], "expected_gain": request["expected_gain"]}
            result = {"stage": 1, "name": entry["name"], "rules": entry["rules"],
                "columns": ["id", "path", "图", "用途与适用", "不用"],
                "navigation": [[item[key] for key in ("id", "path", "name", "use", "avoid")]
                    for item in entry["navigation"]], "max_charts": MAX_CHARTS,
                "limit_basis": "Android现有单次交付最多4图片；完整导航全部可选。文本/表格优先一张，确实超限才两张；总交付上限不扩大。",
                "selection_guide": {"navigation_id_means": "导航首列id是图类型标识，填selection.branch，不填selection.id；path只供阅读。",
                    "instance_id": "selection.id另取bars/chart_1等当前会话实例名，无点号；submit沿用。",
                    "single_chart_example": {"id": "bars", "branch": "bar.general.v2"},
                    "multi_chart_required": ["每张图object/angle/purpose", "single_insufficient", "每一对实例的pairwise差异"]},
                "next_request": {"action": "select", "session": request["session"], "selection": [{"id": "chart_1", "branch": None}]},
                "template_is_not_data": True,
                "next": "无需图则exit并给reason；否则从完整导航选branch替换模板null，单图不要多填角色字段。多图须解释任务不同。生成不发送。"}
            result["next_tool"] = "beichen_data_chart_design_stage"
        else:
            _require(state is not None and state.get("version") == chart_entry()["version"], "session_expired_or_missing")
            if action == "exit":
                _require(state["stage"] in (1, 2), "exit_after_submission_denied")
                _text(request.get("reason"), "reason")
                state = {"version": state["version"], "stage": "exited"}
                result = {"stage": "exited", "charts": 0, "reason": request["reason"]}
            else:
                _require(action == "select" and state["stage"] == 1, "select_stage_invalid")
                selection = self._selection(request)
                if state["trigger"] != "explicit_visual_request" and any(item["type"] in {"text_custom", "text_reading"} for item in selection):
                    _invalid("text_requires_explicit_request", [{"path": "request.selection", "rule": "文本通常直接回复；文本作图需要真实明确的文字转图/图片总结/长图阅读稿要求，不能从教学或困惑自动转图。"}])
                used = dict.fromkeys(item["branch"] for item in selection)
                result = {"stage": 2, "selection": request["selection"], "registration": chart_entry()["registration"],
                    "forms": [chart_form(branch) for branch in used],
                    "data_hints": {item["branch"]: data_hints(item["type"]) for item in selection},
                    "input_guide": REGISTRATION_GUIDE, "template_is_not_data": True,
                    "locked_fields": [locked_fields(item) for item in selection],
                    "next_request": {"action": "submit", "session": request["session"],
                        "registrations": [registration_template(item, chart_form(item["branch"])) for item in selection]},
                    "next": "按next_request填全真实材料；空串/null/示意节点不能直接提交。已选角色字段已省略并自动继承，不要换说法重复填写。submit直接生成PNG引用，不回显整表、不自动发送。"}
                result["next_tool"] = "beichen_data_chart_design_stage"
                _bounded(result)
                state = {**state, "stage": 2, "selection": selection,
                    "multi": {key: request[key] for key in ("single_insufficient", "pairwise")} if len(selection) > 1 else None}
        return state, _bounded(result)

    def _selection(self, request):
        selection = request.get("selection")
        _require(isinstance(selection, list) and 1 <= len(selection) <= MAX_CHARTS, "select_1_to_4_android_delivery_limit")
        entries = {item["id"]: item for item in chart_entry()["navigation"]}
        selected, ids = [], set()
        for item in selection:
            _identifier(item["id"])
            _require(item["id"] not in ids and item["branch"] in entries, "selection_identity_invalid")
            ids.add(item["id"])
            selected.append({**item, "type": entries[item["branch"]]["type"],
                "semantic_keys": list(chart_form(item["branch"])["semanticFields"])})
        if len(selected) > 1:
            issues = _missing_text(request, ("single_insufficient",), "request.")
            pairs = request.get("pairwise")
            if not (isinstance(pairs, list) and len(pairs) == len(selected) * (len(selected) - 1) // 2):
                issues.append({"path": "request.pairwise", "rule": "多图必须覆盖全部实例对：2图1对、3图3对、4图6对，不遗漏不重复"})
            for index, item in enumerate(selected):
                issues.extend(_missing_text(item, ROLE_FIELDS, "request.selection[" + str(index) + "]."))
            if issues:
                first = issues[0]["path"].rsplit(".", 1)[-1]
                _invalid("pairwise_required" if first == "pairwise" else "invalid_" + first, issues)
            for index, first in enumerate(selected):
                for second in selected[index + 1:]:
                    _require(any(first[key].strip() != second[key].strip() for key in ("object", "angle", "purpose")), "duplicate_explanatory_role")
                    matches = [pair for pair in pairs if len(pair["ids"]) == 2
                        and set(pair["ids"]) == {first["id"], second["id"]}]
                    _require(len(matches) == 1, "pairwise_required")
                    _text(matches[0].get("distinction"), "pair_distinction")
        return selected

    def _registration(self, raw, selected):
        _require(isinstance(raw, dict) and not set(raw) - _REGISTRATION_KEYS, "registration_fields_invalid")
        _require(raw.get("id") == selected["id"], "unselected_instance")
        value = {**raw, "branch": selected["branch"], "type": selected["type"]}
        for key in ("branch", "type"):
            _require(key not in raw or raw[key] == selected[key], "registration_identity_changed")
        for key in ("object", "angle", "purpose"):
            if key in selected:
                _require(key not in raw or raw[key] == selected[key], "selected_role_changed")
                value[key] = selected[key]
        issues = _missing_text(value, COMMON_TEXT_FIELDS, "request.registration.")
        if type(value.get("note_version")) is not int or value["note_version"] <= 0:
            issues.append({"path": "request.registration.note_version", "rule": "必填正整数版本；模板null不是已完成数据"})
        if not isinstance(value.get("data"), dict):
            issues.append({"path": "request.registration.data", "rule": "必填所选表单规定的数据对象，不提供脚本"})
        if not isinstance(value.get("semantics"), dict):
            issues.append({"path": "request.registration.semantics", "rule": "必填对象并回答form.semanticFields的全部问题"})
        else:
            issues.extend(_missing_text(value["semantics"], selected["semantic_keys"], "request.registration.semantics."))
        if issues:
            first = issues[0]["path"].rsplit(".", 1)[-1]
            code = ("note_version_invalid" if first == "note_version" else "registration_data_required" if first in {"data", "semantics"}
                else "invalid_semantics_" + first if ".semantics." in issues[0]["path"] else "invalid_" + first)
            _invalid(code, issues)
        if value["type"] in PRESENTATION_TYPES:
            validate_presentation(value["type"], value["data"])
        elif value["type"] not in {"mindmap", "line", "bar", "pie"}:
            entry = next(item for item in chart_entry()["navigation"] if item["id"] == selected["branch"])
            _require(isinstance(value["data"].get("meta", {}), dict), "data_meta_invalid")
            value["data"] = {"schema_version": entry["nativeSchemaVersion"], "diagram_type": value["type"],
                **value["data"], "meta": {"title": value["title"], "locale": "zh-CN", **value["data"].get("meta", {})}}
        _require(len(encode(value).encode("utf-8")) <= MAX_REQUEST_BYTES, "registration_too_large")
        return value

    def _standalone(self, binding, request, arguments, context):
        raw = request["registration"]
        _require(isinstance(raw, dict), "registration_required")
        _identifier(raw.get("id"))
        choices = [item for item in chart_entry()["navigation"] if (item["id"] == raw.get("branch")
            if "branch" in raw else item["type"] == raw.get("type"))]
        _require(len(choices) == 1, "explicit_chart_type_required")
        selected = {"id": raw["id"], "branch": choices[0]["id"], "type": choices[0]["type"],
            "semantic_keys": list(chart_form(choices[0]["id"])["semanticFields"])}
        self._registration(raw, selected)

        def prepare(state):
            if state is None:
                state = {"version": chart_entry()["version"], "stage": 2, "selection": [selected], "standalone": True}
            _require(state.get("standalone") is True and state.get("selection") == [selected], "session_exists_or_expired")
            return state, None

        self.store.mutate(binding, request["session"], prepare)
        return self._submit(binding, {"session": request["session"], "registrations": [raw]}, arguments, context, "render")

    def _submit(self, binding, request, arguments, context, name):
        attempt = uuid4().hex

        def admit(state):
            _require(state is not None and state.get("version") == chart_entry()["version"], "session_expired_or_missing")
            if state["stage"] in {"rendering", "uncertain"}:
                raise ChartError("interrupted_not_replayed", outcome_unknown=True)
            _require(state["stage"] in (2, "failed", "completed"), "submit_stage_invalid")
            raw = request.get("registrations")
            _require(isinstance(raw, list) and len(raw) == len(state["selection"]), "one_registration_per_selected_chart")
            mapping = {item.get("id"): item for item in raw if isinstance(item, dict)}
            _require(len(mapping) == len(raw), "duplicate_registration")
            registrations = [self._registration(mapping.get(item["id"]), item) for item in state["selection"]]
            fingerprint = digest(registrations)
            if state.get("registration_hash") != fingerprint:
                _require(state["stage"] != "completed", "completed_submission_immutable")
                old = {item["id"]: item for item in state.get("registrations", [])}
                new = {item["id"]: item for item in registrations}
                for receipt in state.get("receipts", []):
                    item_id = receipt["public"]["id"]
                    _require(digest(old[item_id]) == digest(new[item_id]), "completed_figure_immutable")
            if state["stage"] == "completed":
                return state, {**state["result"], "cached": True}
            state = {**state, "stage": "rendering", "attempt": attempt, "registration_hash": fingerprint,
                "registrations": registrations, "receipts": state.get("receipts", [])}
            state.pop("failure", None)
            return state, {"render": True, "registrations": registrations,
                "completed_ids": [item["public"]["id"] for item in state["receipts"]]}

        admitted = self.store.mutate(binding, request["session"], admit)
        if not admitted.get("render"):
            return admitted
        for registration in admitted["registrations"]:
            if registration["id"] in admitted["completed_ids"]:
                continue
            publication_started = False
            published_pages = 0
            try:
                self._current(name, arguments, context)
                pages = self._native(registration, context)
                self._current(name, arguments, context)
                cache = self.owner.media_payload_cache
                _require(cache is not None, "payload_cache_unavailable")
                existing = self.store.mutate(binding, request["session"], lambda state: (state, len(state["receipts"])),
                    expected_attempt=attempt)
                _require(existing + len(pages) <= MAX_CHARTS, "delivery_image_limit")
                receipts = []
                for page_index, (data, content) in enumerate(pages):
                    chart_ref = "chart_" + uuid4().hex
                    publication_started = True
                    record = self._current(name, arguments, context)
                    pagination = {"page": page_index + 1, "page_count": len(pages)} if len(pages) > 1 else {}
                    with self.files.payload_owner(cache, "run:" + binding["run_id"], scope_for_record(record)):
                        attachment = self.files.publish_delivery_bytes(content, sha256=data["sha256"], mime_type="image/png",
                            filename="chart-" + chart_ref[6:] + ".png", kind="file",
                            metadata={"width": data["width"], "height": data["height"],
                                "data_chart": {"chart_ref": chart_ref, "id": registration["id"], "type": registration["type"], **pagination}})
                    published_pages += 1
                    self._current(name, arguments, context)
                    receipts.append({"public": {"id": registration["id"], "type": registration["type"], "chart_ref": chart_ref,
                        **pagination, **{key: data[key] for key in ("mime_type", "width", "height", "size_bytes", "sha256")}},
                        "attachment": attachment.model_dump(mode="json")})

                def complete_one(state):
                    state["receipts"].extend(receipts)
                    return state, None

                self.store.mutate(binding, request["session"], complete_one, expected_attempt=attempt)
            except Exception as error:
                known = (isinstance(error, ChartError) and not error.outcome_unknown
                    or isinstance(error, DocumentFileError) and error.known_no_effect)
                unknown = not known or published_pages > 0 or publication_started and not isinstance(error, DocumentFileError)
                code = error.code if isinstance(error, (ChartError, DocumentFileError)) else "mobile.data_chart.native_or_publication_unconfirmed"

                def failed(state):
                    state["stage"] = "uncertain" if unknown else "failed"
                    state["failure"] = {"id": registration["id"], "code": code, "outcome_unknown": unknown,
                        **({"issues": error.input_issues} if getattr(error, "input_issues", None) else {})}
                    return state, self._result(state)

                result = self.store.mutate(binding, request["session"], failed, expected_attempt=attempt)
                if unknown:
                    raise ChartError("render_or_publication_unknown", outcome_unknown=True) from error
                return result

        def finish(state):
            state["stage"] = "completed"
            state["result"] = self._result(state)
            # Keep only immutable registration hashes after success, not another
            # durable copy of the caller's entire explanatory data.
            state["registrations"] = []
            return state, state["result"]

        return self.store.mutate(binding, request["session"], finish, expected_attempt=attempt)

    @staticmethod
    def _result(state):
        result = {"stage": 3, "status": state["stage"], "images": [item["public"] for item in state["receipts"]],
            "sent": False, "next": "生成不发送。需要时显式send；可先讲解再发图，也可先发图再继续讲解。"}
        if state.get("failure") is not None:
            result["error"] = state["failure"]
            result["next_action"] = "repair_generation_request"
            result["next_tool"] = "beichen_data_chart_" + ("render" if state.get("standalone") else "design_stage")
            result["next"] = "本次生成未完成，未发送。按error修正失败或未完成项（若有issues则一次修正全部），沿原工具原会话重交；不换会话、不重做成功项。"
            result["recovery"] = "只可修正失败或未完成项后沿原工具原会话重交；成功项不可改。不确定时不得重放。"
            if state["failure"].get("outcome_unknown"):
                result["next_action"] = "stop"
                result.pop("next_tool", None)
                result["next"] = "生成或发布结果未知，不重放、不重新发送；核对原执行结果。"
            if "page_limit" in state["failure"]["code"] or "page-limit" in state["failure"]["code"]:
                result["recovery"] = "完整稿在既有可读字号与预算内超过两张；没有截文。保留普通文本交付，询问更多页许可或由研究阶段另行成更短稿，不盲重画。"
                result["next_action"] = "stop"
                result.pop("next_tool", None)
                result["next"] = result["recovery"]
        return _bounded(result)

    def _generation_guidance(self, result):
        if result["status"] != "completed":
            return result
        images = result["images"]
        _require(bool(images), "chart_receipt_invalid")
        cache = self.owner.media_payload_cache
        try:
            states = [] if cache is None else [cache.inspect("deliveries/file-" + image["sha256"] + ".bin")
                for image in images]
        except Exception as error:
            raise ChartError("chart_payload_state_unknown", outcome_unknown=True) from error
        if cache is None or any(not isinstance(state, dict) or state.get("known") is not True
                or type(state.get("available")) is not bool or type(state.get("expired")) is not bool for state in states):
            raise ChartError("chart_payload_state_unknown", outcome_unknown=True)
        if any(state["expired"] for state in states):
            return {**result, "status": "expired", "next_action": "stop", "next": "缓存已过期；本会话不重画，不发送。"}
        if any(not state["available"] for state in states):
            raise ChartError("chart_payload_state_unknown", outcome_unknown=True)
        chart_refs = [image["chart_ref"] for image in images]
        # Re-reading a result must not mint another send identity for the same images.
        return {**result, **delivery_guidance(chart_refs, "chart_send_" + digest(chart_refs))}

    @contextmanager
    def _cancellation(self, port, context):
        token, done = port.newChartCancellation(), threading.Event()
        key = uuid4().hex
        with self._active_lock:
            self._active[key] = (str(context.run_id), token)

        def watch():
            while not done.wait(0.05):
                try:
                    cancelled = self._closed or context.is_cancelled() or self.host.scope != self.scope
                except Exception:
                    cancelled = True
                if cancelled:
                    token.cancel()
                    return

        thread = threading.Thread(target=watch, name="data-chart-cancel", daemon=True)
        thread.start()
        try:
            yield token
        finally:
            done.set()
            thread.join(timeout=1)
            with self._active_lock:
                self._active.pop(key, None)

    def _native(self, registration, context):
        wrapper = self.owner.device_read_port
        port = getattr(wrapper, "documents_port", None) or wrapper
        _require(callable(getattr(port, "chartRenderJson", None))
            and callable(getattr(port, "newChartCancellation", None)), "renderer_unavailable")
        with self._cancellation(port, context) as cancellation:
            raw = port.chartRenderJson(self.scope.auth_session_id, self.scope.auth_generation,
                encode(registration), cancellation)
        if not isinstance(raw, str) or len(raw) > MAX_PNG_BYTES * 4:
            raise ChartError("native_result_invalid", outcome_unknown=True)
        try:
            result = json.loads(raw)
        except (ValueError, TypeError) as error:
            raise ChartError("native_result_invalid", outcome_unknown=True) from error
        if isinstance(result, dict) and result.get("ok") is False:
            failure = result.get("error")
            known = (isinstance(failure, dict) and failure.get("known_no_effect") is True
                and failure.get("outcome_unknown") is False)
            code = str(result.get("error_code", failure.get("code") if isinstance(failure, dict) else "native_failed"))
            if re.fullmatch(r"[a-zA-Z0-9_./-]{1,160}", code) is None:
                code = "native_failed"
            error = ChartError("native_" + code.replace("/", "_"), outcome_unknown=not known)
            if known and isinstance(failure.get("issues"), list):
                error.input_issues = [{"path": item["path"], "rule": item["rule"]} for item in failure["issues"]
                    if isinstance(item, dict) and set(item) == {"path", "rule"}
                    and all(isinstance(item[key], str) and len(item[key]) <= 1000 for key in ("path", "rule"))]
            raise error
        if not isinstance(result, dict) or set(result) != {"ok", "data"} or result["ok"] is not True:
            raise ChartError("native_result_invalid", outcome_unknown=True)
        data = result["data"]
        if isinstance(data, dict) and set(data) == {"pages"}:
            pages = data["pages"]
            if registration["type"] not in PRESENTATION_TYPES or not isinstance(pages, list) or not 1 <= len(pages) <= 2:
                raise ChartError("native_result_invalid", outcome_unknown=True)
        else:
            pages = [data]
        return [self._native_page(page) for page in pages]

    @staticmethod
    def _native_page(data):
        if (not isinstance(data, dict) or set(data) != {"mime_type", "content_base64", "width", "height", "size_bytes", "sha256"}
                or data["mime_type"] != "image/png" or type(data["width"]) is not int or not 1 <= data["width"] <= 3200
                or type(data["height"]) is not int or not 1 <= data["height"] <= 12000
                or data["width"] * data["height"] > 8_000_000 or type(data["size_bytes"]) is not int
                or not 0 < data["size_bytes"] <= MAX_PNG_BYTES or not isinstance(data["content_base64"], str)
                or len(data["content_base64"]) > (MAX_PNG_BYTES + 2) // 3 * 4
                or not isinstance(data["sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", data["sha256"]) is None):
            raise ChartError("native_result_invalid", outcome_unknown=True)
        try:
            content = base64.b64decode(data["content_base64"], validate=True)
        except ValueError as error:
            raise ChartError("native_result_invalid", outcome_unknown=True) from error
        if (len(content) != data["size_bytes"] or hashlib.sha256(content).hexdigest() != data["sha256"]
                or len(content) < 33 or content[:8] != b"\x89PNG\r\n\x1a\n" or content[12:16] != b"IHDR"
                or struct.unpack(">II", content[16:24]) != (data["width"], data["height"])):
            raise ChartError("native_result_invalid", outcome_unknown=True)
        return data, content

    def _send(self, binding, arguments, context):
        def prepare(receipts):
            self._current("send", arguments, context)
            cache = self.owner.media_payload_cache
            _require(cache is not None, "payload_cache_unavailable")
            attachments = []
            for receipt in receipts:
                public = receipt["public"]
                state = cache.inspect("deliveries/file-" + public["sha256"] + ".bin")
                _require(self._managed_available(state), "chart_payload_expired")
                attachment = AttachmentReference.model_validate(receipt["attachment"])
                _require(attachment.metadata.get("sha256") == public["sha256"]
                    and attachment.size_bytes == public["size_bytes"], "chart_receipt_invalid")
                attachments.append(attachment.model_dump(mode="json"))
            self._current("send", arguments, context)
            return _bounded({"accepted": True, "state": "prepared", "chart_refs": arguments["chart_refs"],
                "_response_attachments": attachments})

        return self.store.send(binding, arguments["chart_refs"], arguments["idempotency_key"], prepare)

    @staticmethod
    def _managed_available(state):
        return (isinstance(state, dict) and state.get("known") is True
            and state.get("available") is True and state.get("expired") is False)

    def abandon_run(self, run_id):
        with self._active_lock:
            tokens = [token for run, token in self._active.values() if run == str(run_id)]
        for token in tokens:
            token.cancel()
        self.store.abandon_run(run_id)

    def close(self):
        self._closed = True
        with self._active_lock:
            tokens = [token for _, token in self._active.values()]
        for token in tokens:
            token.cancel()
        self.store.purge_expired()
