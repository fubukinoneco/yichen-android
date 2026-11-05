"""SQLite task-tree transactions and persisted archive eligibility facts."""

import hashlib
import sqlite3
from datetime import date

from . import encode, fail


TASK_ARCHIVE_DELAY_MS = 86_400_000
MAX_TASK_TREE_ITEMS = 5000


class TaskStore:
    def _initialize_task_order(self, tx):
        missing, maximum = [], {}
        for row in tx.execute("SELECT o.sort_order,i.data FROM task_sibling_order o JOIN items i ON i.item_id=o.task_id"):
            parent_id = self._decode(row[1])["parent_task_id"]
            maximum[parent_id] = max(maximum.get(parent_id, -1), row[0])
        for row in tx.execute("SELECT i.item_id,i.data FROM items i LEFT JOIN task_sibling_order o ON o.task_id=i.item_id WHERE o.task_id IS NULL"):
            item = self._decode(row[1])
            if item["kind"] == "task":
                missing.append((self._domain.call("projection", item)["sort_value"], row[0], item["parent_task_id"]))
        rows = []
        for _, key, parent_id in sorted(missing):
            order = self._increment(maximum[parent_id]) if parent_id in maximum else 0
            maximum[parent_id] = order
            rows.append((key, order))
        tx.executemany("INSERT INTO task_sibling_order VALUES(?,?)", rows)

    def _append_task_order(self, tx, task_id, parent_id):
        row = tx.execute("SELECT MAX(o.sort_order) FROM task_sibling_order o JOIN items i ON i.item_id=o.task_id WHERE json_extract(i.data,'$.parent_task_id') IS ? AND o.task_id<>?", (parent_id, task_id)).fetchone()
        order = 0 if row[0] is None else self._increment(row[0])
        tx.execute("INSERT INTO task_sibling_order VALUES(?,?) ON CONFLICT(task_id) DO UPDATE SET sort_order=excluded.sort_order", (task_id, order))

    def _create_task_tree(self, tx, request, now):
        parent_id = request["parent_task_id"]
        if parent_id is not None:
            parent = self._load_item(tx, parent_id, missing_ok=True, flags=True)
            if parent is None or parent["kind"] != "task":
                fail("reference_not_found")
            if parent["revision"] != request["expected_parent_revision"]:
                fail("revision_conflict", current_revision=parent["revision"])
            if parent["effectively_archived"]:
                fail("reference_archived")
            if len(self._task_tree_get(tx, {"task_id": parent_id})["items"]) + len(request["nodes"]) > MAX_TASK_TREE_ITEMS:
                fail("invalid_input", "task_tree.maximum_items")
        task_ids = {node["key"]: self._id("pln") for node in request["nodes"]}
        root_key = next(node["key"] for node in request["nodes"] if node["parent_key"] is None)
        rows = []
        for node in request["nodes"]:
            item = {"item_id": task_ids[node["key"]], "kind": "task", "title": node["title"].strip(),
                    "body": node["body"], "notes": node["notes"], "schedule": None,
                    "task_status": "todo", "parent_task_id": parent_id if node["parent_key"] is None else task_ids[node["parent_key"]],
                    "task_date": node["task_date"], "task_has_children": False,
                    "effectively_archived": False, "completed_at_unix_ms": None,
                    "archived_at_unix_ms": None, "created_at_unix_ms": now,
                    "updated_at_unix_ms": now, "revision": 1}
            rows.append((item["item_id"], encode(item)))
        # Native validation has checked every child and the complete graph before any row exists.
        tx.executemany("INSERT INTO items VALUES(?,?)", rows)
        # Canonical preorder preserves the draft's sibling order, not random generated IDs.
        next_order = {}
        orders = []
        for node in request["nodes"]:
            key = task_ids[node["key"]]
            if node["parent_key"] is None:
                self._append_task_order(tx, key, parent_id)
            else:
                parent_key = node["parent_key"]
                order = next_order.get(parent_key, 0)
                orders.append((key, order))
                next_order[parent_key] = order + 1
        tx.executemany("INSERT INTO task_sibling_order VALUES(?,?)", orders)
        self._synchronize_completion_state(tx, now)
        return {"mutation_id": request["mutation_id"], "action": "task_tree_create",
                "root_task_id": task_ids[root_key], "task_ids": task_ids,
                "change_cursor": 0, "committed_at_unix_ms": now}

    def _validate_tree_receipt(self, receipt):
        if set(receipt) != {"mutation_id", "action", "root_task_id", "task_ids", "change_cursor", "committed_at_unix_ms"} or receipt["action"] != "task_tree_create":
            fail("storage_integrity")
        ids = receipt["task_ids"]
        if not isinstance(ids, dict) or not 1 <= len(ids) <= MAX_TASK_TREE_ITEMS:
            fail("storage_integrity")
        for key, value in ids.items():
            if not isinstance(key, str) or not 0 < len(key.encode("utf-8")) <= 128 or "\0" in key or not isinstance(value, str) or not 0 < len(value) <= 128 or "\0" in value:
                fail("storage_integrity")
        if len(set(ids.values())) != len(ids) or receipt["root_task_id"] not in ids.values():
            fail("storage_integrity")

    def _task_tree_get(self, tx, request):
        selected = self._load_item(tx, request["task_id"])
        if selected["kind"] != "task":
            fail("not_found")
        tree = self._tree(tx)
        nodes = {row[0]: self._decode(row[1]) for row in tx.execute("SELECT item_id,data FROM items")}
        root = selected
        while root["parent_task_id"] is not None:
            root = nodes[root["parent_task_id"]]
        children = {}
        orders = {row[0]: row[1] for row in tx.execute("SELECT task_id,sort_order FROM task_sibling_order")}
        for item in nodes.values():
            if item["kind"] == "task":
                children.setdefault(item["parent_task_id"], []).append(item["item_id"])
        items, progress, stack = [], [], [root["item_id"]]
        while stack:
            key = stack.pop()
            if len(items) == MAX_TASK_TREE_ITEMS:
                fail("invalid_input", "task_tree.maximum_items")
            item, value = self._decorate(tx, nodes[key], tree)
            items.append(item)
            progress.append(value)
            stack.extend(sorted(children.get(key, []), key=lambda child: (orders.get(child, 2**63 - 1), child), reverse=True))
        return {"root_task_id": root["item_id"], "items": items,
                "task_progress": progress, "change_cursor": self._cursor(tx)}

    def _delete_branch(self, tx, item):
        children = {}
        for row in tx.execute("SELECT item_id,data FROM items"):
            value = self._decode(row[1])
            children.setdefault(value["parent_task_id"], []).append(row[0])
        stack, ids, seen = [item["item_id"]], [], set()
        while stack:
            key = stack.pop()
            if key in seen:
                fail("storage_integrity")
            seen.add(key)
            ids.append(key)
            stack.extend(children.get(key, []))
        for key in ids:
            series = tx.execute("SELECT series_id FROM recurrence_series WHERE item_id=?", (key,)).fetchone()
            if series is not None:
                tx.execute("DELETE FROM occurrences WHERE series_id=?", (series[0],))
                tx.execute("DELETE FROM recurrence_segments WHERE series_id=?", (series[0],))
                tx.execute("DELETE FROM recurrence_series WHERE series_id=?", (series[0],))
        tx.executemany("DELETE FROM items WHERE item_id=?", ((key,) for key in ids))

    def _synchronize_completion_state(self, tx, now):
        tree = self._tree(tx)
        nodes = {}
        for row in tx.execute("SELECT item_id,data FROM items"):
            item = self._decode(row[1])
            if item["kind"] == "task":
                nodes[row[0]] = item
        children = {key: [] for key in nodes}
        stack = []
        for key, item in nodes.items():
            if item["parent_task_id"] is None:
                stack.append(key)
            else:
                children[item["parent_task_id"]].append(key)
        order = []
        while stack:
            key = stack.pop()
            order.append(key)
            stack.extend(children[key])
        old = {row[0]: (row[1], row[2]) for row in tx.execute("SELECT task_id,fingerprint,completed_since_unix_ms FROM task_completion_state")}
        fingerprints, rows = {}, []
        for key in reversed(order):
            item, projection = nodes[key], tree[key]
            facts = [key, item["parent_task_id"], bool(children[key]), item["task_status"], item["completed_at_unix_ms"],
                     [fingerprints[child] for child in sorted(children[key]) if not tree[child]["archived"]]]
            fingerprint = "archived" if projection["archived"] else hashlib.sha256(encode(facts).encode("utf-8")).hexdigest()
            fingerprints[key] = fingerprint
            completed_since = None
            if not projection["archived"] and projection["total"] > 0 and projection["total"] == projection["completed"]:
                completed_since = old[key][1] if key in old and old[key][0] == fingerprint and old[key][1] is not None else max(now, item["created_at_unix_ms"])
            rows.append((key, fingerprint, completed_since))
        tx.executemany("INSERT INTO task_completion_state VALUES(?,?,?) ON CONFLICT(task_id) DO UPDATE SET fingerprint=excluded.fingerprint,completed_since_unix_ms=excluded.completed_since_unix_ms", rows)

    def _archive_as_of(self, tx):
        row = tx.execute("SELECT as_of_unix_ms FROM archive_maintenance WHERE singleton=1").fetchone()
        return row[0] if row is not None else None

    def _maintain_archives(self, tx, now, local_date):
        if type(now) is not int or not 0 < now <= 2**63 - 1:
            fail("invalid_input", "now_unix_ms")
        try:
            if date.fromisoformat(local_date).isoformat() != local_date:
                raise ValueError()
        except (TypeError, ValueError):
            fail("invalid_input", "local_date")
        missing = tx.execute("SELECT 1 FROM items i LEFT JOIN task_completion_state c ON c.task_id=i.item_id WHERE json_extract(i.data,'$.kind')='task' AND c.task_id IS NULL LIMIT 1").fetchone()
        if missing is not None:
            # Migration cannot establish uninterrupted completion from an old timestamp alone.
            self._synchronize_completion_state(tx, now)
        nodes = {row[0]: self._decode(row[1]) for row in tx.execute("SELECT item_id,data FROM items")}
        clocks = {row[0]: row[1] for row in tx.execute("SELECT task_id,completed_since_unix_ms FROM task_completion_state")}
        tasks, events = [], []
        for key, item in sorted(nodes.items()):
            if item["archived_at_unix_ms"] is not None:
                continue
            if item["kind"] == "task" and clocks.get(key) is not None and clocks[key] <= max(0, now - TASK_ARCHIVE_DELAY_MS):
                parent = item["parent_task_id"]
                while parent is not None and clocks.get(parent) is None:
                    parent = nodes[parent]["parent_task_id"]
                if parent is None and len(tasks) < 500:
                    tasks.append(key)
            elif item["kind"] == "event" and len(events) < 500 and tx.execute("SELECT 1 FROM recurrence_series WHERE item_id=?", (key,)).fetchone() is None:
                if self._domain.call("schedule_expired", {"schedule": item["schedule"], "now": now, "local_date": local_date}):
                    events.append(key)
        for key in tasks + events:
            item = nodes[key]
            item.update(archived_at_unix_ms=max(now, item["updated_at_unix_ms"]),
                        updated_at_unix_ms=max(now, item["updated_at_unix_ms"]),
                        revision=self._increment(item["revision"]), effectively_archived=True)
            tx.execute("UPDATE items SET data=? WHERE item_id=?", (encode(item), key))
        if tasks:
            self._synchronize_completion_state(tx, now)
        old_now = self._archive_as_of(tx)
        new_now = max(now, old_now or 0)
        changed = bool(tasks or events)
        zones = {self._decode(row[0])["time_zone"] for row in tx.execute("SELECT data FROM recurrence_series")}
        for zone in zones:
            changed |= old_now is None or self._domain.call("local_date", {"now": old_now, "time_zone": zone}) != self._domain.call("local_date", {"now": new_now, "time_zone": zone})
        tx.execute("INSERT INTO archive_maintenance VALUES(1,?,?) ON CONFLICT(singleton) DO UPDATE SET as_of_unix_ms=excluded.as_of_unix_ms,local_date=excluded.local_date", (new_now, local_date))
        if changed:
            cursor = self._increment(self._cursor(tx))
            tx.execute("UPDATE scope_state SET change_cursor=? WHERE singleton=1", (cursor,))
            return cursor
        return None

    def maintain_archives(self, scope, now, local_date):
        with self._lock:
            self._check_scope(scope, "planning.write")
            tx = self._connect()
            committing = False
            try:
                tx.execute("BEGIN IMMEDIATE")
                cursor = self._maintain_archives(tx, now, local_date)
                self._check_scope(scope, "planning.write")
                committing = True
                tx.execute("COMMIT")
                if cursor is not None:
                    try:
                        self._changes.publish(cursor)
                    except Exception:
                        pass
                return cursor
            except sqlite3.Error:
                fail("effect_uncertain" if committing else "storage_unavailable")
            except (KeyError, TypeError, ValueError, OverflowError):
                fail("storage_integrity")
            finally:
                if tx.in_transaction:
                    tx.execute("ROLLBACK")
                tx.close()
