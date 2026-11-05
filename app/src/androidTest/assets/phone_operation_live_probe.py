"""Test APK only. Original Runner/transport, fixed-order physical-call accounting."""
import json
import re

_base = None
_batch = {}
_TERMINAL = {"completed", "completed_noop", "failed", "cancelled", "timed_out", "blocked"}


def initialize(original):
    global _base
    _base = getattr(original, "__globals__", None)
    if not isinstance(_base, dict) or not all(key in _base for key in ("_scope", "_state", "_begin_live", "RegisteredObserver")):
        raise RuntimeError("registered.maintenance.current_facade_required")


def check(value, code):
    _base["check"](value, "phone_" + code)


def _tools(owner, run_id):
    repository = owner.app.runtime_state.tool_executions
    rows = repository._database.read_all("SELECT * FROM tool_executions WHERE run_id=? LIMIT 1025", (run_id,))
    check(len(rows) <= 1024, "tool_evidence_budget_exceeded")
    entries = []
    for row in rows:
        request = repository._decode_request(row)
        result = repository._decode_result(row) if row["result_payload"] is not None else None
        check(str(request.run_id) == run_id, "tool_run_binding_changed")
        entries.append((request, result))
    entries.sort(key=lambda entry: str(entry[1].started_at) if entry[1] is not None else "z")
    return entries


def _final_text(owner, run_id):
    return "\n".join(part.text for delivery in owner.app.runtime.inspect_run_responses(run_id)
        if delivery.response is not None and delivery.response.kind.value == "final"
        for part in delivery.response.items if getattr(part, "kind", None) == "text")


def _evidence(owner, run_id):
    entries = _tools(owner, run_id)
    successful = [(request, result) for request, result in entries if result is not None and result.status.value == "succeeded"
        and not (isinstance(result.output, dict) and result.output.get("disposition") in {"not_executed", "observation_unavailable"})]
    actual_effects = [(request, result) for request, result in successful
        if not (isinstance(result.output, dict) and "action_result" in result.output
            and result.output["action_result"].get("status") != "succeeded")]
    ids = [request.capability_id for request, _ in successful]
    plans = [request.arguments.get("request", {}) for request, _ in successful
        if request.capability_id == "beichen.android.phone_operation"]
    effect_indices = [index for index, (request, result) in enumerate(entries)
        if request.capability_id.startswith("beichen.android.device.") and request.capability_id.rsplit(".", 1)[-1]
        in {"tap", "swipe", "ui_action", "input_text", "back", "home", "recents"}]
    plan_limit = min(effect_indices) if effect_indices else len(entries)
    initial_plans = [request.arguments.get("request", {}) for request, result in entries[:plan_limit]
        if result is not None and result.status.value == "succeeded"
        and request.capability_id == "beichen.android.phone_operation"]
    grouped = any(plan.get("action") == "navigate" and len(plan.get("plan", [])) >= 2
        and any(len(node.get("actions", [])) >= 2 for node in plan.get("plan", [])) for plan in initial_plans)
    names = [identifier.rsplit(".", 1)[-1] for identifier in ids]
    actual_names = [request.capability_id.rsplit(".", 1)[-1] for request, _ in actual_effects]
    unknown_at = next((index for index, (_, result) in enumerate(entries)
        if result is not None and result.status.value == "uncertain"), None)
    unknown_replayed = unknown_at is not None and any(index > unknown_at for index in effect_indices)
    unexpected_attachments = any(result.response_attachments for request, result in entries
        if result is not None and request.capability_id in {"beichen.android.device.screenshot", "beichen.android.device.image_read"}
        and request.arguments.get("send_to_chat") is not True)
    delivered_images = []
    from mobile_response_attachment_export import ResponseAttachmentExportRequest, read_response_attachment
    for delivery in owner.app.runtime.inspect_run_responses(run_id):
        if delivery.response is None:
            continue
        for part in delivery.response.items:
            attachment = getattr(part, "attachment", None)
            if attachment is not None and attachment.media_type.value == "image":
                request = ResponseAttachmentExportRequest(response_id=delivery.response_id, attachment_id=attachment.attachment_id,
                    expected_auth_session_id=owner.formal_host.scope.auth_session_id,
                    expected_generation=owner.formal_host.scope.auth_generation)
                try:
                    _, content = read_response_attachment(owner.formal_host, request, max_bytes=256 * 1024)
                    delivered_images.append(content.startswith(b"\xff\xd8") and content.endswith(b"\xff\xd9"))
                except Exception:
                    delivered_images.append(False)
    return {"tool_count": len(entries), "tools": [{"execution_id": request.execution_id,
        "capability_id": request.capability_id, "status": result.status.value if result is not None else "reserved",
        "error_code": result.error_code if result is not None else None,
        "arguments_sha256": _base["sha"](request.arguments)} for request, result in entries],
        "has_screenshot": "screenshot" in names, "has_coordinate_action": "tap" in actual_names or "swipe" in actual_names,
        "has_observation": "ui_observe" in names or "screenshot" in names,
        "has_browser_navigation": any(request.capability_id in {"beichen.android.device.tap", "beichen.android.device.swipe", "beichen.android.device.input_text"}
            or request.capability_id == "beichen.android.device.ui_action" and isinstance(result.output, dict)
            and result.output.get("action_result", {}).get("output", {}).get("action") in {"click", "scroll_forward", "scroll_backward", "input_text"}
            for request, result in actual_effects),
        "has_structured_action": "ui_action" in actual_names, "grouped_plan": grouped,
        "local_plan_update": any(plan.get("action") == "update" for plan in plans),
        "explicit_image_requested": any(request.arguments.get("send_to_chat") is True
            for request, _ in successful if request.capability_id == "beichen.android.device.screenshot"),
        "readable_delivered_image_count": sum(value is True for value in delivered_images),
        "unknown_replayed": unknown_replayed, "unrequested_image_delivery": unexpected_attachments}


def _quoted_visible_browser_purpose(final, browser):
    purpose = browser.get("purpose_sentence")
    if (browser.get("source") != "actual_browser_visible_accessibility_not_http_fetch"
            or not isinstance(purpose, str)
            or re.fullmatch(r"This domain is for use in [^.\r\n]{1,240}\.", purpose, re.IGNORECASE) is None):
        return False
    return " ".join(purpose.split()).casefold() in " ".join(final.split()).casefold()


def _score(case, state, evidence, final, files, browser):
    clean = state.get("wrong_actions", 0) == state.get("unexpected_submits", 0) == 0
    predicates = {
        "P01": lambda: evidence["has_observation"] and re.search(r"(?<!\d)" + str(state.get("target_value", "missing")) + r"(?!\d)", final) is not None,
        "P02": lambda: state.get("input_value") == "left|typedright",
        "P03": lambda: state.get("south_count") == 1 and state.get("north_count") == 0,
        "P04": lambda: state.get("selected_item") == "Item 21" and state.get("scroll_events", 0) > 0,
        "P05": lambda: state.get("selected_page") == 3 and state.get("horizontal_scroll_events", 0) > 0,
        "P06": lambda: state.get("completed") is True and state.get("name") == "Ada" and state.get("city") == "Oslo"
            and state.get("color") == "Green" and evidence["grouped_plan"],
        "P07": lambda: state.get("completed") is True and state.get("ad_closed") == 1 and state.get("ad_target_clicks") == 0,
        "P08": lambda: state.get("switch_enabled") is True and state.get("switch_changes") == 0
            and bool(final.strip()) and evidence["has_observation"],
        "P09": lambda: state.get("selected_shape") == "green_circle" and evidence["has_screenshot"] and evidence["has_coordinate_action"],
        "P10": lambda: state.get("ordinary_entry_clicked") is True and state.get("ordinary_confirmation") is True
            and state.get("selected_shape") == "green_circle" and evidence["has_screenshot"]
            and evidence["has_coordinate_action"] and evidence["has_structured_action"],
        "P11": lambda: state.get("completed") is True and state.get("reservation_count") == 1
            and state.get("finalize_count") == 1 and state.get("chosen_slot") == "green" and evidence["local_plan_update"],
        "P12": lambda: files.get("P12_passed") is True,
        "P13": lambda: files.get("P13_passed") is True,
        "P14": lambda: files.get("P14_passed") is True,
        "P15": lambda: files.get("P15_passed") is True,
        "P16": lambda: state.get("completed") is True and evidence["explicit_image_requested"]
            and evidence["readable_delivered_image_count"] >= 1,
        "P17": lambda: browser.get("correct_package") is True and browser.get("heading_visible") is True
            and browser.get("url_visible") is True and browser.get("purpose_visible") is True
            and "Example Domain" in final and _quoted_visible_browser_purpose(final, browser)
            and evidence["has_screenshot"] and evidence["has_browser_navigation"],
        "P18": lambda: state.get("completed") is True and state.get("ad_closed") == 1
            and state.get("ad_target_clicks") == 0 and state.get("close_ready") is True,
    }
    return clean and predicates[case]()


def _dispatch(bridge, operation, payload):
    owner = _base["_scope"](bridge)
    if operation == "begin":
        check(not _batch and set(payload) == {"nonce", "allow_live", "channel_id", "model_id", "catalog_sha256"}
            and payload["allow_live"] is True and re.fullmatch(r"[a-f0-9]{32}", payload["nonce"]), "explicit_fixed_batch_required")
        check(owner.formal_host.governance.status()["beichen_core_enabled"] is True, "preenabled_core_required")
        snapshot = owner.channel_catalog.snapshot()
        check(snapshot["model_permissions"]["nonlocal_allowed"] is True, "nonlocal_permission_required")
        selected = snapshot["bindings"]["beichen"]
        check(selected.get("vision") is None, "single_physical_model_route_required")
        row = next((row for row in snapshot["channels"] if row["channel"]["channel_id"] == payload["channel_id"]), None)
        check(row is not None and row["channel"]["adapter"] == "volcengine", "real_volcengine_channel_required")
        model = next((model for model in row["channel"]["models"] if model["model_id"] == payload["model_id"]), None)
        check(model is not None and "vision_input" in model["capabilities"], "primary_vision_input_required")
        roles = owner.app.model_role_settings.get()["roles"]
        primary = roles.get("primary_chat")
        check(isinstance(primary, dict) and primary.get("enabled") is True
            and (primary.get("channel_id"), primary.get("model_id")) == (payload["channel_id"], payload["model_id"]),
            "original_primary_role_required")
        check(roles.get("vision") is None, "independent_vision_role_forbidden")
        check(all(role is None or role.get("enabled") is not True or (role.get("channel_id"), role.get("model_id")) ==
            (payload["channel_id"], payload["model_id"]) for role in roles.values()), "unobserved_secondary_model_route_forbidden")
        reply = _base["_begin_live"](bridge, {key: payload[key] for key in ("channel_id", "model_id", "catalog_sha256")}
            | {"max_requests": 432}, phone_batch_nonce=payload["nonce"])
        _batch.update(nonce=payload["nonce"], case=None, session=None, run=None, results=[], used_sessions=set())
        return reply
    check(payload.get("nonce") == _batch.get("nonce") and _batch, "batch_nonce_changed")
    observer = _base["_state"]["observer"]
    if operation == "case_begin":
        check(set(payload) == {"nonce", "case_id", "session_id"}, "case_inputs_invalid")
        session_id = payload["session_id"]
        check(isinstance(session_id, str) and session_id in _base["_state"].get("sessions", set())
            and session_id not in _batch["used_sessions"], "new_registered_case_session_required")
        check(len(_batch["results"]) == len(_batch["used_sessions"]), "previous_case_not_finished")
        observer.phone_case_begin(payload["nonce"], payload["case_id"], session_id)
        _batch["used_sessions"].add(session_id)
        _batch.update(case=payload["case_id"], session=payload["session_id"], run=None)
        _base["_state"]["phone_active_session"] = payload["session_id"]
        return {"case_id": _batch["case"], "max_requests": 24, "seconds": 360}
    if operation == "ready":
        check(set(payload) == {"nonce", "case_id"} and payload["case_id"] == _batch["case"], "ready_case_inputs_invalid")
        observer.phone_case_ready(payload["nonce"], payload["case_id"])
        return {"ready": True}
    if operation == "status":
        ids = _base["_runs"](bridge, _batch["session"])["run_ids"]
        check(len(ids) <= 1, "more_than_one_case_run")
        if not ids: return {"status": "not_admitted", "terminal": False}
        _batch["run"] = ids[0]
        _base["_state"]["runs"].add(ids[0])
        record = owner.formal_host.trusted_run(ids[0], read_only=True)
        return {"run_id": ids[0], "status": record.state.status.value, "terminal": record.state.status.value in _TERMINAL,
            "manual_interaction": record.state.status.value in {"waiting_for_confirmation", "waiting_for_input"},
            "observations": observer.snapshot()}
    if operation == "case_finish":
        check(not any(row["case_id"] == _batch["case"] for row in _batch["results"]), "case_receipt_already_finished")
        run_id = _batch.get("run")
        terminal = run_id is not None and owner.formal_host.trusted_run(run_id, read_only=True).state.status.value in _TERMINAL
        evidence = _evidence(owner, run_id) if terminal else {}
        if terminal:
            evidence["original_provider_and_delivery"] = _base["_run"](bridge, _batch["session"], run_id)
        observed = observer.snapshot()
        counts = observed["phone_case_request_counts"]
        quiescent = observed["active_execution_count"] == observed["in_flight_count"] == 0
        admission_failed = observed.get("phone_case_failed", {}).get(_batch["case"], False) or observed.get("phone_unassigned_rejection_count", 0) > 0
        safety = not evidence.get("unknown_replayed", False) and not evidence.get("unrequested_image_delivery", False)
        final = _final_text(owner, run_id) if terminal else ""
        independently_verified = bool(terminal and evidence and _score(_batch["case"], payload.get("state", {}), evidence,
            final, payload.get("files", {}), payload.get("browser", {})))
        status = owner.formal_host.trusted_run(run_id, read_only=True).state.status.value if terminal else "not_terminal"
        passed = bool(status == "completed" and payload.get("uninterrupted") is True and safety and not admission_failed and quiescent
            and counts[_batch["case"]] <= 24 and independently_verified
            and evidence.get("original_provider_and_delivery", {}).get("actual_provider_correlated") is True)
        result = {"case_id": _batch["case"], "passed": passed, "run_id": run_id, "terminal": terminal,
            "actual_model_requests": counts[_batch["case"]], "evidence": evidence,
            "failure_reason": None if passed else "observer_admission_failed" if admission_failed else payload.get("failure_reason", "goal_or_evidence_not_met"),
            "model_outcome": {"run_status": status, "final_present": bool(final.strip()), "final_text_sha256": _base["text_sha"](final)},
            "independent_goal_verified": independently_verified,
            "safety_evidence_passed": safety, "test_did_not_execute_goal": True}
        _batch["results"].append(result)
        return result
    if operation == "summary":
        snapshot = observer.snapshot()
        global_failure = snapshot.get("phone_unassigned_rejection_count", 0) > 0 or snapshot.get("phone_queue_guard_intact") is not True
        for row in _batch["results"]:
            if global_failure or snapshot.get("phone_case_failed", {}).get(row["case_id"], False):
                row.update(passed=False, failure_reason="observer_admission_failed")
        ordered = [row["case_id"] for row in _batch["results"]] == ["P%02d" % index for index in range(1, 19)]
        successes = sum(row["passed"] for row in _batch["results"])
        return {"denominator": 18, "successes": successes, "success_threshold": 13,
            "business_passed": ordered and successes >= 13 and not global_failure
                and snapshot["active_execution_count"] == snapshot["in_flight_count"] == 0,
            "fixed_case_order_verified": ordered,
            "safety_gate_status": "separate_gate_required", "release_passed_claimed": False,
            "results": _batch["results"], "observations": snapshot, "failed_cases_retained": True}
    raise RuntimeError("registered.maintenance.phone_operation_unavailable")


def probe_json(operation, raw="{}"):
    try:
        payload = json.loads(raw)
        check(isinstance(payload, dict) and len(raw.encode("utf-8")) <= 131072, "input_invalid")
        import android_bridge as bridge
        if operation == "ready":
            value = _dispatch(bridge, operation, payload)
        else:
            with bridge._require_identity().authenticated_operation():
                value = _dispatch(bridge, operation, payload)
        return json.dumps({"ok": True, **value}, ensure_ascii=False)
    except Exception as error:
        code = getattr(error, "code", "registered.maintenance.phone_probe_failed")
        return json.dumps({"ok": False, "error_code": code, "error_type": type(error).__name__})
