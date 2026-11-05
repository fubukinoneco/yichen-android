"""Identity-scoped SQLite storage port of the current desktop planning service.

Rust validates the derived planning contracts; this module adapts transactions,
projections and receipts to Android's identity-local SQLite storage.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import date, timedelta

from planning_domain import NativeDomain, PlanningError, encode, fail
from planning_domain.finance_store import FinanceStore
from planning_domain.recurrence_store import RecurrenceStore
from planning_domain.schema import initialize_schema
from planning_domain.task_store import TaskStore
from mobile_planning_changes import MobilePlanningChanges


PLANNING_COMMANDS = tuple("planning." + name for name in (
    "inspect", "calendar.list", "items.list", "item.get", "operation.get",
    "event.create", "event.update", "task.create", "task.update", "task.complete",
    "task.tree.get", "task.tree.create", "task.tree.operation.get", "item.delete",
    "archive", "restore", "local_time.resolve", "recurrence.set", "recurrence.state",
    "recurrence.list", "recurrence.preview", "occurrence.change", "schedule.operation.get",
    "finance.settings.get", "finance.settings.update", "finance.record.create",
    "finance.record.update", "finance.records.list", "finance.get", "finance.archive",
    "finance.restore", "finance.budget.create", "finance.budget.update", "finance.budgets.list",
    "finance.budget.defaults.get", "finance.budget.defaults.save", "finance.budget.defaults.operation.get",
    "finance.categories", "finance.category.save", "finance.category.operation.get", "finance.projection", "finance.statistics", "finance.operation.get",
))
_ITEM_ACTIONS = {
    "planning.event.create": "event_create", "planning.event.update": "event_update",
    "planning.task.create": "task_create", "planning.task.update": "task_update",
    "planning.task.complete": "task_complete", "planning.archive": "item_archive",
    "planning.restore": "item_restore", "planning.item.delete": "item_delete",
}
_SCHEDULE_WRITES = {"planning.recurrence.set", "planning.recurrence.state", "planning.occurrence.change"}
_FINANCE_WRITES = {"planning.finance." + name for name in (
    "settings.update", "record.create", "record.update", "archive", "restore",
    "budget.create", "budget.update",
)}
_MAX = 2 ** 63 - 1


class MobilePlanningService(FinanceStore, RecurrenceStore, TaskStore):
    def __init__(self, path, scope, authorize, *, native_library_path=None, clock=None):
        scope.validate()
        self._scope = scope
        self._authorize = authorize
        self._clock = clock or (lambda: time.time_ns() // 1_000_000)
        self._lock = threading.RLock()
        self._closed = False
        self._changes = MobilePlanningChanges(scope)
        self._domain = NativeDomain(native_library_path)
        self.path = Path(path).absolute()
        self._check_scope(scope, "planning.write")
        # The parent is the authenticated formal root, never a caller-selected path.
        for parent in [self.path, *self.path.parents]:
            if parent.is_symlink():
                fail("storage_integrity")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        status = os.fstat(descriptor)
        self._file_identity = (status.st_dev, status.st_ino)
        os.close(descriptor)
        self._initialize()

    def _check_scope(self, scope, action):
        if self._closed:
            fail("closed")
        scope.validate()
        if scope != self._scope:
            fail("scope_mismatch")
        self._authorize(scope, action=action)

    def close(self):
        with self._lock:
            self._closed = True
            self._changes.close()

    def latest_change(self, scope):
        """Internal metadata projection; the host holds its native identity guard."""
        with self._lock:
            if self._closed:
                fail("closed")
            scope.validate()
            if scope != self._scope:
                fail("scope_mismatch")
            return self._changes.latest()

    def change_snapshot(self, scope):
        """One authorized read at a foreground boundary, not a polling service."""
        with self._lock:
            self._check_scope(scope, "planning.read")
            tx = self._connect()
            try:
                tx.execute("PRAGMA query_only=ON")
                tx.execute("BEGIN")
                cursor = self._cursor(tx)
                self._check_scope(scope, "planning.read")
                tx.execute("COMMIT")
                self._changes.publish(cursor)
                return {"scope_key": f"{scope.auth_session_id}:{scope.auth_generation}",
                        "change_cursor": cursor}
            except sqlite3.Error:
                fail("storage_unavailable")
            finally:
                if tx.in_transaction:
                    tx.execute("ROLLBACK")
                tx.close()

    def _connect(self):
        try:
            status = self.path.lstat()
            if self.path.is_symlink() or (status.st_dev, status.st_ino) != self._file_identity:
                fail("storage_integrity")
            connection = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
            status = self.path.lstat()
            if self.path.is_symlink() or (status.st_dev, status.st_ino) != self._file_identity:
                connection.close()
                fail("storage_integrity")
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=FULL")
            return connection
        except (OSError, sqlite3.Error):
            fail("storage_unavailable")

    def _initialize(self):
        with closing(self._connect()) as tx:
            try:
                tx.execute("BEGIN IMMEDIATE")
                tx.execute("PRAGMA defer_foreign_keys=ON")
                tx.execute("CREATE TABLE IF NOT EXISTS planning_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                owner = encode([self._scope.workspace_id, self._scope.person_id, self._scope.source_scope_id])
                old = tx.execute("SELECT value FROM planning_meta WHERE key='owner'").fetchone()
                if old is not None and old[0] != owner:
                    fail("scope_mismatch")
                tx.execute("INSERT OR IGNORE INTO planning_meta VALUES ('owner',?)", (owner,))
                initialize_schema(tx)
                self._initialize_task_order(tx)
                self._check_scope(self._scope, "planning.write")
                tx.execute("COMMIT")
            except Exception:
                if tx.in_transaction:
                    tx.execute("ROLLBACK")
                raise

    def invoke(self, scope, operation, payload):
        if operation not in PLANNING_COMMANDS:
            fail("invalid_input", "operation")
        writing = operation in _ITEM_ACTIONS or operation in _SCHEDULE_WRITES or operation in _FINANCE_WRITES or operation in ("planning.task.tree.create", "planning.finance.category.save", "planning.finance.budget.defaults.save")
        action = "planning.write" if writing else "planning.read"
        with self._lock:
            self._check_scope(scope, action)
            request = self._domain.validate(operation, payload)
            tx = self._connect()
            committing = False
            try:
                if not writing:
                    tx.execute("PRAGMA query_only=ON")
                tx.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
                if writing:
                    now = self._clock()
                    if type(now) is not int or not 0 < now <= _MAX:
                        fail("invalid_input", "now_unix_ms")
                    result = self._mutate(tx, operation, request, now)
                else:
                    result = self._read(tx, operation, request)
                self._check_scope(scope, action)
                committing = writing
                tx.execute("COMMIT")
                if writing:
                    # The receipt is already validated and committed. A failed
                    # presentation notification must not turn success into a retry.
                    try:
                        self._changes.publish(result["receipt"]["change_cursor"])
                    except Exception:
                        pass
                return result
            except sqlite3.Error:
                fail("effect_uncertain" if committing else "storage_unavailable")
            except (KeyError, TypeError, ValueError, OverflowError):
                fail("storage_integrity")
            finally:
                if tx.in_transaction:
                    tx.execute("ROLLBACK")
                tx.close()

    @staticmethod
    def _decode(value):
        try:
            result = json.loads(value)
        except (ValueError, TypeError):
            fail("storage_integrity")
        if not isinstance(result, dict):
            fail("storage_integrity")
        return result

    @staticmethod
    def _increment(value):
        if type(value) is not int or not 0 <= value < _MAX:
            fail("storage_integrity")
        return value + 1

    @staticmethod
    def _id(prefix):
        return prefix + "_" + uuid.uuid4().hex

    def _cursor(self, tx):
        row = tx.execute("SELECT change_cursor FROM scope_state WHERE singleton=1").fetchone()
        if row is None or type(row[0]) is not int or not 0 <= row[0] <= _MAX:
            fail("storage_integrity")
        return row[0]

    def _mutate(self, tx, operation, request, now):
        group = ("item" if operation in _ITEM_ACTIONS else "schedule" if operation in _SCHEDULE_WRITES
                 else "tree" if operation == "planning.task.tree.create"
                 else "finance_budget_defaults" if operation == "planning.finance.budget.defaults.save"
                 else "finance_category" if operation == "planning.finance.category.save" else "finance")
        digest = hashlib.sha256(encode([operation, request]).encode("utf-8")).hexdigest()
        row = tx.execute("SELECT request_hash,operation_group,receipt FROM operations WHERE mutation_id=?", (request["mutation_id"],)).fetchone()
        if row is not None:
            compatible_hash = digest
            if group == "item" and operation in ("planning.task.create", "planning.task.update") and request.get("body") == "":
                legacy_request = {key: value for key, value in request.items() if key != "body"}
                compatible_hash = hashlib.sha256(encode([operation, legacy_request]).encode("utf-8")).hexdigest()
            if row[0] not in (digest, compatible_hash) or row[1] != group:
                fail("mutation_conflict")
            return {"receipt": self._receipt(row[2], group, request["mutation_id"]), "replayed": True}
        if group == "item":
            current = None
            if "precondition" in request:
                current = self._load_item(tx, request["precondition"]["target_id"], missing_ok=True, flags=True)
            item = self._domain.call("item_mutation", {"command": operation, "request": request, "now": now, "current": current})
            if operation == "planning.item.delete":
                self._delete_branch(tx, item)
            else:
                self._write_item(tx, item, current)
            self._synchronize_completion_state(tx, now)
            if operation != "planning.item.delete":
                item, _ = self._decorate(tx, item)
            receipt = {"mutation_id": request["mutation_id"], "action": _ITEM_ACTIONS[operation],
                       "item": item, "change_cursor": 0, "committed_at_unix_ms": max(now, item["updated_at_unix_ms"])}
        elif group == "tree":
            receipt = self._create_task_tree(tx, request, now)
        elif group == "schedule":
            receipt = self._schedule_mutate(tx, operation, request, now)
        elif group == "finance_category":
            receipt = self._finance_category_save(tx, request, now)
        elif group == "finance_budget_defaults":
            receipt = self._finance_budget_defaults_save(tx, request, now)
        else:
            receipt = self._finance_mutate(tx, operation, request, now)
        next_cursor = self._increment(self._cursor(tx))
        receipt["change_cursor"] = next_cursor
        # Validate the complete receipt before publishing any part of the transaction.
        self._receipt(encode(receipt), group, request["mutation_id"])
        tx.execute("UPDATE scope_state SET change_cursor=? WHERE singleton=1", (next_cursor,))
        tx.execute("INSERT INTO operations VALUES(?,?,?,?)", (request["mutation_id"], digest, group, encode(receipt)))
        return {"receipt": receipt, "replayed": False}

    def _receipt(self, raw, group, mutation_id):
        receipt = self._decode(raw)
        if receipt.get("mutation_id") != mutation_id or type(receipt.get("change_cursor")) is not int or not 0 < receipt["change_cursor"] <= _MAX:
            fail("storage_integrity")
        if not 0 < receipt.get("committed_at_unix_ms", 0) <= _MAX:
            fail("storage_integrity")
        if group == "item":
            self._domain.call("projection", receipt["item"])
            if receipt["action"] not in _ITEM_ACTIONS.values() or (receipt["committed_at_unix_ms"] < receipt["item"]["updated_at_unix_ms"] if receipt["action"] == "item_delete" else receipt["committed_at_unix_ms"] != receipt["item"]["updated_at_unix_ms"]):
                fail("storage_integrity")
        elif group == "schedule":
            self._validate_schedule_receipt(receipt)
        elif group == "tree":
            self._validate_tree_receipt(receipt)
        elif group == "finance_category":
            self._validate_category_receipt(receipt)
        elif group == "finance_budget_defaults":
            self._validate_budget_defaults_receipt(receipt)
        else:
            self._validate_finance_receipt(receipt)
        return receipt

    def _operation_get(self, tx, request, group):
        row = tx.execute("SELECT operation_group,receipt FROM operations WHERE mutation_id=?", (request["mutation_id"],)).fetchone()
        return {"receipt": self._receipt(row[1], group, request["mutation_id"]) if row is not None and row[0] == group else None}

    def _load_item(self, tx, item_id, *, missing_ok=False, flags=False):
        row = tx.execute("SELECT data FROM items WHERE item_id=?", (item_id,)).fetchone()
        if row is None:
            if missing_ok:
                return None
            fail("not_found")
        item = self._decode(row[0])
        if item.get("item_id") != item_id:
            fail("storage_integrity")
        self._domain.call("projection", item)
        if flags and item["kind"] == "task":
            tree = self._tree(tx)[item_id]
            item["task_has_children"] = tree["has_children"]
            item["effectively_archived"] = tree["archived"]
        return item

    def _tree(self, tx):
        nodes = {}
        completion = {row[0]: row[1] for row in tx.execute("SELECT task_id,completed_since_unix_ms FROM task_completion_state")}
        for row in tx.execute("SELECT item_id,data FROM items"):
            item = self._decode(row[1])
            if item.get("item_id") != row[0]:
                fail("storage_integrity")
            self._domain.call("projection", item)
            if item["kind"] == "task":
                nodes[row[0]] = item
        children = {key: [] for key in nodes}
        roots = []
        for key, item in nodes.items():
            parent = item["parent_task_id"]
            if parent is None:
                roots.append(key)
            elif parent in children:
                children[parent].append(key)
            else:
                fail("storage_integrity")
        # Iterative pre/post-order supports the original arbitrary-depth tree.
        order, projected, stack = [], {}, [(key, False) for key in roots]
        while stack:
            key, inherited = stack.pop()
            if key in projected:
                fail("storage_integrity")
            archived = inherited or nodes[key]["archived_at_unix_ms"] is not None
            projected[key] = {"has_children": bool(children[key]), "archived": archived}
            order.append(key)
            stack.extend((child, archived) for child in children[key])
        if len(projected) != len(nodes):
            fail("storage_integrity")
        for key in reversed(order):
            item, projection = nodes[key], projected[key]
            if projection["archived"]:
                total = completed = 0
                last = None
            elif children[key]:
                total = sum(projected[c]["total"] for c in children[key])
                completed = sum(projected[c]["completed"] for c in children[key])
                last = max((projected[c]["last"] or 0 for c in children[key]), default=0) or None
            else:
                total, completed = 1, int(item["task_status"] == "completed")
                last = item["completed_at_unix_ms"]
            if total > _MAX or completed > total:
                fail("storage_integrity")
            if children[key]:
                status = "completed" if total and completed == total else "in_progress" if completed else "todo"
                completed_at = max(item["created_at_unix_ms"], last or 0) if status == "completed" else None
            else:
                status, completed_at = item["task_status"], item["completed_at_unix_ms"]
            if status == "completed" and completion.get(key) is not None:
                completed_at = completion[key]
            projection.update(total=total, completed=completed, last=last, status=status, completed_at=completed_at)
        return projected

    def _decorate(self, tx, item, tree=None):
        item = copy.deepcopy(item)
        if item["kind"] != "task":
            return item, None
        projection = (tree if tree is not None else self._tree(tx))[item["item_id"]]
        item.update(task_has_children=projection["has_children"], effectively_archived=projection["archived"],
                    task_status=projection["status"], completed_at_unix_ms=projection["completed_at"])
        return item, {"task_id": item["item_id"], "total_leaf_tasks": projection["total"], "completed_leaf_tasks": projection["completed"]}

    def _write_item(self, tx, item, current=None):
        self._domain.call("projection", item)
        if item["kind"] == "task":
            if current is not None:
                flags = self._tree(tx)[current["item_id"]]
                if flags["has_children"] and (item["task_status"] != current["task_status"] or item["completed_at_unix_ms"] != current["completed_at_unix_ms"]):
                    fail("state_conflict")
                restoring = current["archived_at_unix_ms"] is not None and item["archived_at_unix_ms"] is None
                if flags["archived"] and not restoring:
                    fail("item_archived")
            parent_id = item["parent_task_id"]
            if parent_id is not None:
                if parent_id == item["item_id"]:
                    fail("invalid_input", "parent_task_id")
                parent = self._load_item(tx, parent_id, missing_ok=True)
                if parent is None or parent["kind"] != "task":
                    fail("reference_not_found")
                visited = {item["item_id"]}
                archived = False
                while parent is not None:
                    if parent["item_id"] in visited:
                        fail("invalid_input", "parent_task_id")
                    visited.add(parent["item_id"])
                    archived |= parent["archived_at_unix_ms"] is not None
                    parent = self._load_item(tx, parent["parent_task_id"]) if parent["parent_task_id"] else None
                if archived:
                    fail("reference_archived")
        self._synchronize_recurrence(tx, current, item)
        # Persist raw leaf facts only; derived tree status is never written back.
        stored = copy.deepcopy(item)
        stored["task_has_children"] = False
        stored["effectively_archived"] = stored["archived_at_unix_ms"] is not None
        if current is None:
            tx.execute("INSERT INTO items VALUES(?,?)", (item["item_id"], encode(stored)))
        else:
            row = tx.execute("SELECT data FROM items WHERE item_id=?", (item["item_id"],)).fetchone()
            if row is None or self._decode(row[0])["revision"] != current["revision"]:
                fail("storage_integrity")
            tx.execute("UPDATE items SET data=? WHERE item_id=?", (encode(stored), item["item_id"]))
        if item["kind"] == "task" and (current is None or current["parent_task_id"] != item["parent_task_id"]):
            self._append_task_order(tx, item["item_id"], item["parent_task_id"])

    @staticmethod
    def _summary(item):
        return {"notes_preview" if key == "notes" else "body_preview" if key == "body" else key: value
                for key, value in item.items() if key != "created_at_unix_ms"}

    def _read_cursor(self, raw, cursor, query_hash, fields):
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            fail("invalid_input", "page.cursor")
        if not isinstance(value, dict) or set(value) != {"version", "change_cursor", "query_hash", *fields} or type(value.get("version")) is not int or value.get("version") != 1 or value.get("query_hash") != query_hash or type(value.get("change_cursor")) is not int or not 0 <= value["change_cursor"] <= _MAX:
            fail("invalid_input", "page.cursor")
        if value["change_cursor"] != cursor:
            fail("cursor_expired")
        identifier = value[fields[-1]]
        if not isinstance(identifier, str) or not 0 < len(identifier) <= 128:
            fail("invalid_input", "page.cursor")
        if fields[0] == "sort_value" and (type(value[fields[0]]) is not int or not -2**63 <= value[fields[0]] <= _MAX):
            fail("invalid_input", "page.cursor")
        if fields[0] == "date":
            try:
                parsed = date.fromisoformat(value["date"])
                if parsed.isoformat() != value["date"]:
                    raise ValueError()
            except (ValueError, TypeError):
                fail("invalid_input", "page.cursor")
        return value

    def _list_items(self, tx, request, range_value=None):
        cursor = self._cursor(tx)
        page, filters = request["page"], request["filters"]
        hierarchy_order = range_value is None and (filters["roots_only"] or filters["parent_task_id"] is not None)
        query = [self._scope.workspace_id, range_value, filters]
        if hierarchy_order:
            query.append("android.task_sibling_order.v1")
        query_hash = list(hashlib.sha256(encode(query).encode("utf-8")).digest())
        after = self._read_cursor(page.get("cursor"), cursor, query_hash, ("sort_value", "item_id"))
        resolved = self._domain.call("resolve_range", range_value) if range_value else None
        tree, candidates = self._tree(tx), []
        sibling_order = {row[0]: row[1] for row in tx.execute("SELECT task_id,sort_order FROM task_sibling_order")} if hierarchy_order else {}
        for row in tx.execute("SELECT item_id,data FROM items"):
            item = self._load_item(tx, row[0])
            item, progress = self._decorate(tx, item, tree)
            if filters["kinds"] and item["kind"] not in filters["kinds"]:
                continue
            if filters["task_statuses"] and item["kind"] == "task" and item["task_status"] not in filters["task_statuses"]:
                continue
            if filters["archive"] != "all" and item["effectively_archived"] != (filters["archive"] == "archived"):
                continue
            if filters["parent_task_id"] is not None and item["parent_task_id"] != filters["parent_task_id"]:
                continue
            if filters["roots_only"] and (item["kind"] != "task" or item["parent_task_id"] is not None):
                continue
            if filters["undated_only"] and (item["kind"] != "task" or item["task_date"] is not None):
                continue
            p = self._domain.call("projection", item)
            if range_value:
                all_day = p["start_date"] is not None and p["start_date"] < range_value["end_date"] and p["end_date"] > range_value["start_date"]
                timed = p["start_ms"] is not None and p["start_ms"] < resolved["end_ms"] and p["end_ms"] > resolved["start_ms"]
                task_date = item["task_date"] is not None and range_value["start_date"] <= item["task_date"] < range_value["end_date"]
                if not (all_day or timed or task_date):
                    continue
            key = (sibling_order.get(item["item_id"], p["sort_value"]), item["item_id"])
            if after and key <= (after["sort_value"], after["item_id"]):
                continue
            candidates.append((key, item, progress))
        candidates.sort(key=lambda value: value[0])
        more = len(candidates) > page["limit"]
        candidates = candidates[:page["limit"]]
        next_cursor = None
        if more:
            key = candidates[-1][0]
            next_cursor = encode({"version": 1, "change_cursor": cursor, "query_hash": query_hash, "sort_value": key[0], "item_id": key[1]})
        return {"items": [self._summary(item) for _, item, _ in candidates], "task_progress": [p for _, _, p in candidates if p is not None], "next_cursor": next_cursor, "change_cursor": cursor}

    def _read(self, tx, operation, request):
        if operation == "planning.local_time.resolve":
            return self._domain.call("local_time", request)
        if operation == "planning.recurrence.preview":
            return self._domain.call("preview", request)
        if operation == "planning.item.get":
            item, progress = self._decorate(tx, self._load_item(tx, request["item_id"]))
            return {"item": item, "task_progress": progress, "change_cursor": self._cursor(tx)}
        if operation == "planning.task.tree.get":
            return self._task_tree_get(tx, request)
        if operation in ("planning.calendar.list", "planning.items.list"):
            return self._list_items(tx, request, request.get("range"))
        if operation == "planning.inspect":
            defaults = self._domain.validate("planning.items.list", {"page": {"cursor": None, "limit": request["limit"]}})
            calendar = self._list_items(tx, defaults, request["range"])
            defaults["filters"].update(kinds=["task"], roots_only=True)
            tasks = self._list_items(tx, defaults)
            return {"range": request["range"], "calendar": calendar, "tasks": tasks, "change_cursor": self._cursor(tx)}
        if operation.endswith("operation.get"):
            group = ("finance_budget_defaults" if ".finance.budget.defaults." in operation
                     else "finance_category" if ".finance.category." in operation else "finance" if ".finance." in operation
                     else "schedule" if ".schedule." in operation else "tree" if ".task.tree." in operation else "item")
            result = self._operation_get(tx, request, group)
            if group == "tree":
                result["change_cursor"] = self._cursor(tx)
            return result
        if operation == "planning.recurrence.list":
            return self._recurrence_list(tx, request)
        if operation.startswith("planning.finance."):
            return self._finance_read(tx, operation, request)
        fail("invalid_input", "operation")

    def sidebar_snapshot(self, scope, today, time_zone, days=6):
        if type(days) is not int or not 1 <= days <= 31:
            fail("invalid_input", "days")
        try:
            start = date.fromisoformat(today)
            if start.isoformat() != today:
                raise ValueError()
            end = (start + timedelta(days=days)).isoformat()
            month_start = start.replace(day=1)
            month_end = (month_start.replace(year=start.year + 1, month=1)
                         if start.month == 12 else month_start.replace(month=start.month + 1))
        except (ValueError, TypeError, OverflowError):
            fail("invalid_input", "today")
        range_value = {"start_date": today, "end_date": end, "time_zone": time_zone}
        # The same authenticated service and one repeatable transaction back both views.
        with self._lock:
            self._check_scope(scope, "planning.read")
            calendar_request = self._domain.validate("planning.calendar.list", {
                "range": range_value, "page": {"cursor": None, "limit": 100}, "filters": {"kinds": ["event"]}})
            tasks_request = self._domain.validate("planning.items.list", {
                "page": {"cursor": None, "limit": 20}, "filters": {"kinds": ["task"], "roots_only": True}})
            recurrence_request = self._domain.validate("planning.recurrence.list", {"range": range_value, "limit": 100})
            projection_request = self._domain.validate("planning.finance.projection", {
                "filter": {"range": {"start_date": month_start.isoformat(), "end_date": month_end.isoformat(), "time_zone": time_zone}, "archive": "active"},
                "records_page": {"cursor": None, "limit": 6}, "budgets_page": {"cursor": None, "limit": 6}})
            tx = self._connect()
            try:
                tx.execute("PRAGMA query_only=ON")
                tx.execute("BEGIN")
                calendar = self._read(tx, "planning.calendar.list", calendar_request)
                tasks = self._read(tx, "planning.items.list", tasks_request)
                recurrences = self._read(tx, "planning.recurrence.list", recurrence_request)
                # Original full-period aggregation and each budget's own period
                # are independent; neither a record page nor other budgets cap them.
                projection = self._finance_read(tx, "planning.finance.projection", projection_request)
                result = {"range": calendar_request["range"], "calendar": calendar, "tasks": tasks,
                    "recurrences": recurrences, "finance": {"projection": projection},
                    "change_cursor": self._cursor(tx), "truncation": {
                        "calendar": {"limit": 100, "has_more": calendar["next_cursor"] is not None},
                        "tasks": {"limit": 20, "has_more": tasks["next_cursor"] is not None},
                        "recurrences": {"limit": 100, "has_more": recurrences["has_more"]},
                        "budgets": {"limit": 6, "has_more": projection["budgets"]["next_cursor"] is not None}}}
                self._check_scope(scope, "planning.read")
                tx.execute("COMMIT")
                return result
            except sqlite3.Error:
                fail("storage_unavailable")
            except (KeyError, TypeError, ValueError, OverflowError):
                fail("storage_integrity")
            finally:
                if tx.in_transaction:
                    tx.execute("ROLLBACK")
                tx.close()
