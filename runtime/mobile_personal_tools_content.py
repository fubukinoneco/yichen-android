"""Translate public content to the existing planning owner; never expose its rows."""
from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path


def iso_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("请提供明确的公历日期 YYYY-MM-DD。")
    return parsed


def read_profile(root, identity):
    directory = Path(root) / "native_preferences" / "personal_profile"
    head = directory / "head.json"
    for path in (directory.parent, directory, head):
        if path.is_symlink():
            raise ValueError("个人资料路径不可用。")
    if any((directory / name).exists() for name in ("head.json.new", "head.json.bak")):
        raise ValueError("个人资料正在保存或状态未确认，请稍后读取。")
    values = {}
    if head.exists():
        with head.open("rb") as source:
            raw = source.read(1_500_001)
        if len(raw) > 1_500_000:
            raise ValueError("个人资料超出读取限制。")
        record = json.loads(raw)
        if (not isinstance(record, dict) or set(record) != {"schema_version", "revision", "values"}
                or type(record["schema_version"]) is not int or record["schema_version"] != 1
                or type(record["revision"]) is not int
                or record["revision"] < 1 or not isinstance(record["values"], dict)):
            raise ValueError("个人资料格式不可用。")
        values = record["values"]
        if (set(values) != {"nickname", "birthday", "introduction", "avatar"}
                or not isinstance(values["nickname"], str) or len(values["nickname"]) > 80
                or not isinstance(values["introduction"], str) or len(values["introduction"]) > 2000
                or values["avatar"] is not None and (not isinstance(values["avatar"], str)
                    or len(values["avatar"]) > 1_400_000
                    or not values["avatar"].startswith("data:image/png;base64,"))):
            raise ValueError("个人资料格式不可用。")
        if values["birthday"] is not None:
            iso_date(values["birthday"])
        if head.is_symlink() or any((directory / name).exists()
                for name in ("head.json.new", "head.json.bak")):
            raise ValueError("个人资料正在保存，请重新读取。")
    return {"昵称": values.get("nickname") or identity.get("display_name") or "",
            "账号": identity.get("account_name") or "", "生日": values.get("birthday"),
            "介绍": values.get("introduction", ""), "已设置头像": bool(values.get("avatar"))}


def _invoke(service, scope, operation, payload):
    return service.invoke(scope, "planning." + operation, payload)


def _range(arguments):
    start, end = iso_date(arguments["start_date"]), iso_date(arguments["end_date"])
    if not start <= end or (end - start).days >= 366:
        raise ValueError("请选择不超过一年的明确日期范围。")
    return {"start_date": start.isoformat(), "end_date": (end + timedelta(days=1)).isoformat(),
            "time_zone": arguments["time_zone"]}


def schedule_content(value):
    if value is None:
        return "未设日期"
    if value["kind"] == "all_day":
        last = (iso_date(value["end_date"]) - timedelta(days=1)).isoformat()
        return value["start_date"] if value["start_date"] == last else value["start_date"] + " 至 " + last
    from datetime import datetime
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(value["time_zone"])
    return " 至 ".join(datetime.fromtimestamp(value[key] / 1000, zone).isoformat(timespec="minutes")
                        for key in ("start_unix_ms", "end_unix_ms"))


def item_content(item, parent_titles=()):
    value = {"标题": item["title"], "内容": item.get("body", ""), "备注": item.get("notes", "")}
    if item["kind"] == "task":
        value.update({"日期": item.get("task_date"), "状态": {
            "todo": "待办", "in_progress": "进行中", "completed": "已完成"}.get(item.get("task_status"), ""),
            "上级任务": list(parent_titles)})
    else:
        value["日期"] = schedule_content(item["schedule"])
    if item.get("effectively_archived"):
        value["状态"] = "已结束" if item["kind"] == "event" else "已完成并归档"
    return value


def budget_summary_content(result):
    entries = []
    for row in result["budget_overview"]["totals"]:
        configured = any(character in "123456789" for character in row["monthly_amount"])
        value = {"内容": "预算分配汇总", "币种": row["currency"], "每月默认预算": row["monthly_amount"],
                 "本期总预算": row["period_budget"] if configured else "未设置总预算",
                 "本期已分配": row["allocated"], "分配结余": row["remaining"] if configured else None,
                 "本期实际支出": row["actual_expense"]}
        if row["remaining_percent"] is not None:
            value.update({"已分配百分比": row["allocated_percent"], "结余百分比": row["remaining_percent"]})
        entries.append(value)
    return entries


def read_planning(service, scope, arguments, cursor=None):
    section, limit = arguments["section"], arguments.get("limit", 5)
    history = "all" if arguments.get("history", True) else "active"
    invoke = lambda operation, payload: _invoke(service, scope, operation, payload)
    before = service.change_snapshot(scope)["change_cursor"]
    entries, next_cursor = [], None
    if section in {"calendar", "tasks"}:
        request = {"page": {"cursor": cursor, "limit": limit},
                   "filters": {"kinds": ["task"] if section == "tasks" else ["event", "task"],
                               "archive": history}}
        if section == "calendar":
            request["range"] = _range(arguments)
            repeated = invoke("recurrence.list", {"range": request["range"], "limit": 200, "archive": history})
            source_ids = {series["item_id"] for series in repeated["series"]}
        result = invoke("calendar.list" if section == "calendar" else "items.list", request)
        parents = {}
        for summary in result["items"]:
            if section == "calendar" and summary["item_id"] in source_ids:
                continue
            item = invoke("item.get", {"item_id": summary["item_id"]})["item"]
            path, parent = [], item.get("parent_task_id")
            seen = set()
            while parent is not None:
                if parent in seen:
                    raise ValueError("任务层级不可用。")
                if len(seen) >= 32 or parent not in parents and len(parents) >= 128:
                    path.append("更上级层级已省略")
                    break
                seen.add(parent)
                if parent not in parents:
                    parents[parent] = invoke("item.get", {"item_id": parent})["item"]
                path.append(parents[parent]["title"])
                parent = parents[parent].get("parent_task_id")
            entries.append(item_content(item, reversed(path)))
        next_cursor = result["next_cursor"]
        if section == "calendar" and cursor is None:
            series_items = {row["series_id"]: row["item_id"] for row in repeated["series"]}
            details = {}
            for occurrence in repeated["occurrences"]:
                source = series_items[occurrence["series_id"]]
                if source not in details:
                    details[source] = invoke("item.get", {"item_id": source})["item"]
                entries.append({"标题": occurrence["title"], "日期": schedule_content(occurrence["schedule"]),
                                "备注": details[source].get("notes", ""),
                                "状态": "已结束" if occurrence["status"] == "archived" else "已跳过"
                                if occurrence["status"] == "skipped" else "已安排"})
            if repeated["has_more"]:
                entries.append({"提示": "重复日程超过本次200条上限，请缩小日期范围继续读取；本结果不是完整历史。"})
    elif section in {"records", "budgets"}:
        payload = {"page": {"cursor": cursor, "limit": limit}, "range": _range(arguments), "archive": history}
        if section == "budgets":
            projected = invoke("finance.projection", {"filter": {"range": payload["range"], "archive": history},
                "records_page": {"limit": 1}, "budgets_page": payload["page"]})
            result = projected["budgets"]
            if cursor is None:
                entries.extend(budget_summary_content(projected))
        else:
            result = invoke("finance.records.list", payload)
        key = "records" if section == "records" else "budgets"
        for row in result[key]:
            if section == "records":
                entries.append({"日期": row["date"], "类型": "收入" if row["direction"] == "income" else "支出",
                    "标题": row["title"], "金额": row["money"]["amount"], "币种": row["money"]["currency"],
                    "分类": row.get("category"), "备注": row.get("notes", "")})
            else:
                status, row = row, row["budget"]
                entries.append({"标题": row["title"], "开始日期": row["period_start_date"],
                    "结束日期": (iso_date(row["period_end_date"]) - timedelta(days=1)).isoformat(),
                    "条目原额度": row["limit"]["amount"], "币种": row["limit"]["currency"], "分类": row.get("category"),
                    "本期分配": status["allocated_in_range"], "占总预算百分比": status["allocation_percent"],
                    "条目全期实际支出": status["expense"]})
        next_cursor = result["next_cursor"]
    else:
        result = invoke("finance.projection", {"filter": {"range": _range(arguments), "archive": history},
                        "records_page": {"limit": 1}, "budgets_page": {"limit": 1}})
        entries = [{"币种": row["currency"], "收入": row["income"], "支出": row["expense"], "盈余": row["net"]}
                   for row in result["totals"]]
        entries.extend(budget_summary_content(result))
    if service.change_snapshot(scope)["change_cursor"] != before:
        raise ValueError("内容刚刚发生变化，请重新查询。")
    text = json.dumps(entries, ensure_ascii=False, separators=(",", ":")) if entries else "本页暂无内容。"
    if len(text.encode("utf-8")) > 1_048_576:
        raise ValueError("本次内容过长，请减少limit或缩小日期范围。")
    return text, next_cursor, before


def build_mutation(service, scope, name, arguments, mutation_id):
    if name == "finance.create":
        iso_date(arguments["date"])
        if not arguments["title"].strip():
            raise ValueError("收支必须有明确的内容标题，请先问清用户。")
        payload = {"mutation_id": mutation_id, "date": arguments["date"], "direction": arguments["type"],
                   "title": arguments["title"], "amount": arguments["amount"], "currency": arguments["currency"],
                   "time_zone": "Etc/UTC", "notes": arguments.get("notes", ""),
                   "category": arguments.get("category"), "manual_conversion": None}
        operation = "finance.record.create"
    elif arguments["kind"] == "task":
        if set(arguments) - {"kind", "nodes"} or not arguments.get("nodes"):
            raise ValueError("任务请提供nodes，日期/内容写在对应节点中。")
        nodes = []
        for index, value in enumerate(arguments["nodes"]):
            parent = value["parent"]
            if (index == 0 and parent is not None or index > 0
                    and (type(parent) is not int or not 0 <= parent < index)):
                raise ValueError("任务须一个根，子任务的parent只能选择前面已有父节点的序号。")
            if value.get("date") is not None:
                iso_date(value["date"])
            nodes.append({"key": str(index), "parent_key": None if parent is None else str(parent),
                          "title": value["title"], "body": value.get("body", ""),
                          "notes": value.get("notes", ""), "task_date": value.get("date")})
        payload = {"mutation_id": mutation_id, "parent_task_id": None,
                   "expected_parent_revision": None, "nodes": nodes}
        operation = "task.tree.create"
    else:
        if "nodes" in arguments or not arguments.get("title") or not arguments.get("date"):
            raise ValueError("日程必须有明确日期和标题，不接受任务节点。")
        first = iso_date(arguments["date"])
        last = iso_date(arguments.get("end_date", arguments["date"]))
        if last < first:
            raise ValueError("日程结束日期不能早于开始日期。")
        has_time = any(key in arguments for key in ("start_time", "end_time", "time_zone"))
        if has_time:
            if not all(key in arguments for key in ("start_time", "end_time", "time_zone")):
                raise ValueError("定时日程须问清开始时间、结束时间和时区。")
            times = []
            for day, key in ((first, "start_time"), (last, "end_time")):
                resolved = _invoke(service, scope, "local_time.resolve", {
                    "local_date_time": day.isoformat() + "T" + arguments[key] + ":00", "time_zone": arguments["time_zone"]})
                if resolved["status"] != "unique":
                    raise ValueError("所选本地时间不存在或有夏令时歧义，请问清其他明确时间。")
                times.append(resolved["candidate"]["unix_ms"])
            schedule = {"kind": "timed", "start_unix_ms": times[0], "end_unix_ms": times[1],
                        "time_zone": arguments["time_zone"]}
        else:
            schedule = {"kind": "all_day", "start_date": first.isoformat(), "end_date": (last + timedelta(days=1)).isoformat()}
        payload = {"mutation_id": mutation_id, "title": arguments["title"],
                   "notes": arguments.get("notes", ""), "schedule": schedule}
        operation = "event.create"
    normalized = service._domain.validate("planning." + operation, payload)
    return operation, normalized
