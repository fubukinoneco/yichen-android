"""Test-APK-only, offline planning fixture using the real UI bridge/service.

The caller must first complete normal UI authentication. This never creates an
identity, reads passwords, changes governance, polls/ACKs runs or deletes data.
Only uniquely labelled test entities created here are subsequently changed.
"""

import json
import re
from datetime import date, timedelta


def run_json(bridge, token, today, time_zone):
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        raise RuntimeError("planning.device_fixture.invalid_token")
    start = date.fromisoformat(today)
    if start.isoformat() != today:
        raise RuntimeError("planning.device_fixture.invalid_date")
    tomorrow = (start + timedelta(days=1)).isoformat()
    after = (start + timedelta(days=5)).isoformat()
    label = "测试计划 " + token
    prefix = "android-planning-" + token + "-"
    commands, assertions, ids = set(), [], {}
    calls = 0

    def check(condition, name):
        if not condition:
            raise RuntimeError("planning.device_fixture." + name)
        assertions.append(name)

    def invoke(command, payload=None):
        nonlocal calls
        calls += 1
        if calls > 70:
            raise RuntimeError("planning.device_fixture.call_budget")
        operation = "planning." + command
        value = json.loads(bridge.component_invoke("planning", operation, json.dumps(payload or {}, ensure_ascii=False)))
        if "_host_error" in value:
            raise RuntimeError("planning.device_fixture." + command + "." + value["_host_error"]["code"])
        commands.add(operation)
        return value

    def pre(value, kind="item"):
        return {"target_type": "planning." + ("finance." if kind != "item" else "") + kind,
                "target_id": value[kind + "_id"], "expected_revision": value["revision"]}

    def mutation(command, suffix, payload):
        result = invoke(command, {"mutation_id": prefix + suffix, **payload})
        check(result["replayed"] is False, suffix + "_new_receipt")
        check(result["receipt"]["mutation_id"] == prefix + suffix, suffix + "_receipt_matches")
        return result["receipt"]

    page = {"limit": 100}
    range_value = {"start_date": today, "end_date": after, "time_zone": time_zone}
    schedule = {"kind": "all_day", "start_date": today, "end_date": tomorrow}
    event = mutation("event.create", "event", {"title": label + " 日程", "notes": "test fixture", "schedule": schedule})["item"]
    ids["event_id"] = event["item_id"]
    event = mutation("event.update", "event-edit", {"precondition": pre(event), "title": label + " 日程已更新", "notes": "test fixture", "schedule": schedule})["item"]
    root_request = {"title": label + " 根任务", "notes": "test fixture", "parent_task_id": None, "task_date": today}
    root = mutation("task.create", "root", root_request)["item"]
    ids["root_task_id"] = root["item_id"]
    root = mutation("task.update", "root-edit", {**root_request, "precondition": pre(root), "title": label + " 根任务已更新"})["item"]
    child = mutation("task.create", "leaf", {"title": label + " 叶任务", "notes": "test fixture", "parent_task_id": root["item_id"], "task_date": today})["item"]
    ids["leaf_task_id"] = child["item_id"]
    child = mutation("task.complete", "leaf-done", {"precondition": pre(child), "completed": True})["item"]
    projection = invoke("item.get", {"item_id": root["item_id"]})
    check(projection["task_progress"] == {"task_id": root["item_id"], "total_leaf_tasks": 1, "completed_leaf_tasks": 1}, "root_leaf_weighting")
    check(projection["item"]["task_status"] == "completed", "root_status_derived")
    archived = mutation("archive", "leaf-archive", {"precondition": pre(child)})["item"]
    child = mutation("restore", "leaf-restore", {"precondition": pre(archived)})["item"]
    replay = invoke("task.create", {"mutation_id": prefix + "root", **root_request})
    check(replay["replayed"] is True and replay["receipt"]["item"]["item_id"] == root["item_id"], "one_mutation_one_effect")
    check(invoke("operation.get", {"mutation_id": prefix + "leaf-done"})["receipt"]["item"]["item_id"] == child["item_id"], "item_receipt_recovery")
    inspect = invoke("inspect", {"range": range_value, "limit": 20})
    calendar = invoke("calendar.list", {"range": range_value, "page": page})
    check(any(item["item_id"] == event["item_id"] for item in calendar["items"]), "calendar_real_event")
    children = invoke("items.list", {"page": page, "filters": {"parent_task_id": root["item_id"]}})
    check([item["item_id"] for item in children["items"]] == [child["item_id"]], "exact_test_children_only")
    local = invoke("local_time.resolve", {"local_date_time": today + "T12:00", "time_zone": time_zone})
    check(local["status"] in {"unique", "ambiguous"}, "native_local_time")
    repeat = {"kind": "interval", "frequency": "daily", "interval": 1, "weekdays": [], "month_days": [], "count": 5, "until_date": None}
    series = mutation("recurrence.set", "series", {"item_id": event["item_id"], "expected_series_revision": None, "rule": repeat, "anchor_schedule": schedule, "time_zone": time_zone})["result"]["series"]
    ids["series_id"] = series["series_id"]
    occurrences = invoke("recurrence.list", {"range": range_value, "limit": 100, "item_id": event["item_id"]})
    check(len(occurrences["occurrences"]) == 5 and not occurrences["has_more"], "original_rrule_five_dates")
    occurrence = occurrences["occurrences"][-1]
    changed = mutation("occurrence.change", "skip", {"series_id": series["series_id"], "occurrence_id": occurrence["occurrence_id"], "expected_revision": occurrence["revision"], "action": "skip", "original_schedule": occurrence["original_schedule"], "schedule": None})["result"]["occurrence"]
    check(changed["status"] == "skipped", "single_occurrence_exception")
    preview = invoke("recurrence.preview", {"rule": repeat, "anchor_schedule": schedule, "time_zone": time_zone, "range": range_value, "limit": 100})
    check(len(preview["schedules"]) == 5, "preview_original_domain")
    series = mutation("recurrence.state", "pause", {"series_id": series["series_id"], "expected_revision": series["revision"], "state": "paused"})["result"]["series"]
    check(series["state"] == "paused", "series_pause")
    check(invoke("schedule.operation.get", {"mutation_id": prefix + "skip"})["receipt"]["result"]["occurrence"]["occurrence_id"] == occurrence["occurrence_id"], "schedule_receipt_recovery")
    settings = invoke("finance.settings.get")["settings"]
    # Exercise settings CAS without changing the user's selected currency.
    mutation("finance.settings.update", "settings-same", {"expected_revision": settings["revision"], "default_currency": settings["default_currency"]})
    record = mutation("finance.record.create", "record", {"amount": "1.2300", "currency": "CNY", "date": today, "time_zone": time_zone, "direction": "expense", "title": label + " 账目", "notes": "test fixture", "category": label, "manual_conversion": None})["record"]
    ids["record_id"] = record["record_id"]
    check(record["money"] == {"currency": "CNY", "amount": "1.23"}, "native_money_exact_precision")
    record = mutation("finance.record.update", "record-edit", {"precondition": pre(record, "record"), "money": record["money"], "manual_conversion": None, "date": today, "direction": "expense", "title": label + " 账目已更新", "notes": "test fixture", "category": label})["record"]
    records = invoke("finance.records.list", {"range": range_value, "page": page, "category": label})
    check([value["record_id"] for value in records["records"]] == [record["record_id"]], "exact_test_records_only")
    check(invoke("finance.get", {"kind": "record", "entity_id": record["record_id"]})["entity"]["value"]["revision"] == record["revision"], "finance_full_get")
    record = mutation("finance.archive", "record-archive", {"kind": "record", "precondition": pre(record, "record")})["record"]
    record = mutation("finance.restore", "record-restore", {"kind": "record", "precondition": pre(record, "record")})["record"]
    budget_request = {"title": label + " 预算", "period_start_date": today, "period_end_date": after, "limit": {"currency": "CNY", "amount": "1"}, "category": label}
    budget = mutation("finance.budget.create", "budget", budget_request)["budget"]
    ids["budget_id"] = budget["budget_id"]
    budget = mutation("finance.budget.update", "budget-edit", {**budget_request, "precondition": pre(budget, "budget"), "limit": {"currency": "CNY", "amount": "2"}})["budget"]
    budgets = invoke("finance.budgets.list", {"range": range_value, "page": page})
    selected = next(value for value in budgets["budgets"] if value["budget"]["budget_id"] == budget["budget_id"])
    check(selected["expense"] == "1.23" and selected["remaining"] == "0.77", "budget_exact_same_ledger")
    purchase_request = {"title": label + " 采购", "notes": "test fixture", "expected": {"currency": "CNY", "amount": "10"}, "manual_conversion": None, "planned_date": today, "category": label, "task": {"kind": "create_dedicated"}}
    receipt = mutation("finance.purchase.create", "purchase", purchase_request)
    purchase, owned_task = receipt["purchase"], receipt["task_effect"]["task"]
    ids.update(purchase_id=purchase["purchase_id"], purchase_task_id=owned_task["item_id"])
    update = {key: value for key, value in purchase_request.items() if key != "task"}
    purchase = mutation("finance.purchase.update", "purchase-edit", {**update, "precondition": pre(purchase, "purchase"), "title": label + " 采购已更新"})["purchase"]
    settled = mutation("finance.purchase.settle", "settle", {"precondition": pre(purchase, "purchase"), "actual": {"currency": "CNY", "amount": "8.10"}, "manual_conversion": None, "date": today, "time_zone": time_zone, "notes": "test fixture"})
    ids["settled_record_id"] = settled["record"]["record_id"]
    check(settled["task_effect"]["kind"] == "completed", "dedicated_leaf_settled_atomically")
    purchases = invoke("finance.purchases.list", {"page": page})
    check(any(value["purchase_id"] == purchase["purchase_id"] and value["settled_record_id"] == settled["record"]["record_id"] for value in purchases["purchases"]), "purchase_actual_binding")
    stats = invoke("finance.statistics", {"range": range_value, "category": label})
    check(stats["totals"] == [{"currency": "CNY", "income": "0.00", "expense": "9.33", "net": "-9.33"}], "original_currency_totals")
    check(invoke("finance.operation.get", {"mutation_id": prefix + "settle"})["receipt"]["record"]["record_id"] == settled["record"]["record_id"], "finance_receipt_recovery")
    sidebar = json.loads(bridge.planning_sidebar(today, time_zone))
    check(sidebar["change_cursor"] >= inspect["change_cursor"], "same_service_sidebar_cursor")
    check(any(value["item_id"] == event["item_id"] for value in sidebar["calendar"]["items"]), "same_service_sidebar_event")
    check(any(value["item_id"] == root["item_id"] for value in sidebar["tasks"]["items"]), "same_service_sidebar_root")
    check(len(commands) == 36, "all_36_protocol_commands")
    return json.dumps({"passed": True, "no_identity_creation_or_network": True, "existing_business_entities_preserved": True,
        "settings_currency_preserved": True, "settings_same_value_cas_revision_advanced": True,
        "commands": sorted(commands), "assertions": assertions,
        "calls": calls, "test_ids": ids, "test_token": token, "test_rows_retained": True}, ensure_ascii=False)
