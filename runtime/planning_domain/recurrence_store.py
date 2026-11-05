"""SQLite translation of recurrence segments and exceptions, not an RRULE engine."""

import copy
from datetime import date

from . import encode, fail


class RecurrenceStore:
    def _definition(self, series):
        return {key: series[key] for key in ("rule", "anchor_schedule", "time_zone")}

    def _validate_series(self, series):
        self._domain.call("definition", self._definition(series))
        if series["state"] not in ("active", "paused", "stopped") or not 0 < series["revision"] <= 2**63-1 or not 0 < series["created_at_unix_ms"] <= series["updated_at_unix_ms"] <= 2**63-1:
            fail("storage_integrity")

    def _load_series(self, tx, series_id):
        row = tx.execute("SELECT item_id,data FROM recurrence_series WHERE series_id=?", (series_id,)).fetchone()
        if row is None:
            fail("not_found")
        series = self._decode(row[1])
        self._validate_series(series)
        if series["series_id"] != series_id or series["item_id"] != row[0]:
            fail("storage_integrity")
        return series

    def _store_series(self, tx, series):
        self._validate_series(series)
        tx.execute("INSERT INTO recurrence_series VALUES(?,?,?) ON CONFLICT(series_id) DO UPDATE SET data=excluded.data", (series["series_id"], series["item_id"], encode(series)))

    def _close_segment(self, tx, series_id, effective):
        tx.execute("UPDATE recurrence_segments SET effective_until_ms=MAX(effective_from_ms,?) WHERE series_id=? AND effective_until_ms IS NULL", (effective, series_id))

    def _store_segment(self, tx, series, definition, effective):
        self._domain.call("definition", definition)
        tx.execute("INSERT INTO recurrence_segments VALUES(?,?,?,?,?)", (series["series_id"], series["revision"], effective, None, encode(definition)))

    def _validate_schedule_receipt(self, receipt):
        if receipt["operation"] not in ("planning.recurrence.set", "planning.recurrence.state", "planning.occurrence.change"):
            fail("storage_integrity")
        result = receipt["result"]
        if result["kind"] == "series":
            self._validate_series(result["series"])
        elif result["kind"] == "occurrence":
            self._validate_occurrence(result["occurrence"])
        else:
            fail("storage_integrity")

    def _validate_occurrence(self, occurrence):
        if occurrence["kind"] != "event" or occurrence["status"] not in ("pending", "skipped", "archived", "deleted") or not 0 <= occurrence["revision"] <= 2**63-1:
            fail("storage_integrity")
        expected = self._domain.call("occurrence_id", {"series_id": occurrence["series_id"], "schedule": occurrence["original_schedule"]})
        if expected != occurrence["occurrence_id"]:
            fail("storage_integrity")
        for schedule in (occurrence["schedule"], occurrence["original_schedule"]):
            self._domain.call("bounds", {"schedule": schedule, "time_zone": "UTC"})

    def _schedule_mutate(self, tx, operation, request, now):
        if operation == "planning.recurrence.set":
            definition = {key: request[key] for key in ("rule", "anchor_schedule", "time_zone")}
            self._domain.call("definition", definition)
            bounds = self._domain.call("bounds", {"schedule": definition["anchor_schedule"], "time_zone": definition["time_zone"]})
            self._domain.call("expand", {"definition": definition, "lower": bounds["start_ms"], "upper": min(2**63-1, bounds["end_ms"] + 86_400_000), "limit": 1})
            item = self._load_item(tx, request["item_id"])
            if item["kind"] != "event":
                fail("item_kind_mismatch")
            if item["archived_at_unix_ms"] is not None:
                fail("item_archived")
            row = tx.execute("SELECT series_id FROM recurrence_series WHERE item_id=?", (request["item_id"],)).fetchone()
            old = self._load_series(tx, row[0]) if row else None
            expected = request["expected_series_revision"]
            if old is not None and expected != old["revision"]:
                fail("revision_conflict", current_revision=old["revision"])
            if old is None and expected is not None:
                fail("not_found")
            effective = bounds["start_ms"]
            if old:
                effective = max(now, old["updated_at_unix_ms"])
                self._close_segment(tx, old["series_id"], effective)
            series = {**definition, "series_id": old["series_id"] if old else self._id("pseries"),
                      "item_id": item["item_id"], "state": "active",
                      "revision": self._increment(old["revision"]) if old else 1,
                      "created_at_unix_ms": old["created_at_unix_ms"] if old else now,
                      "updated_at_unix_ms": max(now, old["updated_at_unix_ms"]) if old else now}
            self._store_series(tx, series)
            self._store_segment(tx, series, definition, effective)
            result = {"kind": "series", "series": series}
        elif operation == "planning.recurrence.state":
            series = self._load_series(tx, request["series_id"])
            if series["revision"] != request["expected_revision"]:
                fail("revision_conflict", current_revision=series["revision"])
            if series["state"] == request["state"] or series["state"] == "stopped":
                fail("state_conflict")
            item = self._load_item(tx, series["item_id"])
            if item["kind"] != "event":
                fail("item_kind_mismatch")
            if request["state"] == "active" and item["archived_at_unix_ms"] is not None:
                fail("item_archived")
            effective = max(now, series["updated_at_unix_ms"])
            self._close_segment(tx, series["series_id"], effective)
            series.update(revision=self._increment(series["revision"]), state=request["state"], updated_at_unix_ms=effective)
            self._store_series(tx, series)
            if series["state"] == "active":
                self._store_segment(tx, series, self._definition(series), effective)
            result = {"kind": "series", "series": series}
        else:
            series = self._load_series(tx, request["series_id"])
            item = self._load_item(tx, series["item_id"])
            if item["kind"] != "event":
                fail("item_kind_mismatch")
            if item["archived_at_unix_ms"] is not None and request["action"] != "delete":
                fail("item_archived")
            occurrence_id = self._domain.call("occurrence_id", {"series_id": series["series_id"], "schedule": request["original_schedule"]})
            if occurrence_id != request["occurrence_id"]:
                fail("invalid_input", "occurrence_id")
            row = tx.execute("SELECT data FROM occurrences WHERE occurrence_id=?", (occurrence_id,)).fetchone()
            if row:
                occurrence = self._decode(row[0])
                self._validate_occurrence(occurrence)
            else:
                bounds = self._domain.call("bounds", {"schedule": request["original_schedule"], "time_zone": series["time_zone"]})
                _, values, _ = self._occurrences_in_range(tx, bounds["start_ms"], bounds["end_ms"], 1000, item["item_id"], True, "all")
                occurrence = next((value for value in values if value["occurrence_id"] == occurrence_id and value["original_schedule"] == request["original_schedule"]), None)
                if occurrence is None:
                    fail("not_found")
            if occurrence["series_id"] != series["series_id"] or occurrence["original_schedule"] != request["original_schedule"]:
                fail("invalid_input", "original_schedule")
            if occurrence["revision"] != request["expected_revision"]:
                fail("revision_conflict", current_revision=occurrence["revision"])
            occurrence = self._domain.call("occurrence_archive", {"occurrence": occurrence, "time_zone": series["time_zone"], "as_of": self._archive_as_of(tx)})
            if request["action"] == "reopen":
                if occurrence["status"] != "skipped":
                    fail("state_conflict")
                occurrence["status"] = "pending"
            elif request["action"] == "archive":
                fail("state_conflict", "automatic_archive_only")
            elif request["action"] == "delete":
                if occurrence["status"] == "deleted":
                    fail("state_conflict")
                occurrence["status"] = "deleted"
            else:
                if occurrence["status"] != "pending":
                    fail("state_conflict")
                if request["action"] == "skip":
                    occurrence["status"] = "skipped"
                else:
                    occurrence["schedule"] = request["schedule"]
            occurrence["revision"] = self._increment(occurrence["revision"])
            original = self._domain.call("bounds", {"schedule": occurrence["original_schedule"], "time_zone": series["time_zone"]})
            actual = self._domain.call("bounds", {"schedule": occurrence["schedule"], "time_zone": series["time_zone"]})
            self._validate_occurrence(occurrence)
            tx.execute("INSERT INTO occurrences VALUES(?,?,?,?,?,?) ON CONFLICT(occurrence_id) DO UPDATE SET actual_start_ms=excluded.actual_start_ms,actual_end_ms=excluded.actual_end_ms,data=excluded.data", (occurrence_id, series["series_id"], original["start_ms"], actual["start_ms"], actual["end_ms"], encode(occurrence)))
            result = {"kind": "occurrence", "occurrence": occurrence}
        return {"mutation_id": request["mutation_id"], "operation": operation, "result": result,
                "change_cursor": 0, "committed_at_unix_ms": now}

    def _synchronize_recurrence(self, tx, current, item):
        if current is None or item["kind"] != "event" or (current["schedule"] == item["schedule"] and current["archived_at_unix_ms"] == item["archived_at_unix_ms"]):
            return
        row = tx.execute("SELECT series_id FROM recurrence_series WHERE item_id=?", (item["item_id"],)).fetchone()
        if row is None:
            return
        series = self._load_series(tx, row[0])
        scheduling = current["schedule"] != item["schedule"]
        archiving = current["archived_at_unix_ms"] is None and item["archived_at_unix_ms"] is not None
        if not scheduling and not archiving:
            return
        effective = max(item["updated_at_unix_ms"], series["updated_at_unix_ms"])
        if scheduling:
            if item["schedule"] is None:
                fail("state_conflict")
            series["anchor_schedule"] = copy.deepcopy(item["schedule"])
            if series["anchor_schedule"]["kind"] == "timed":
                series["time_zone"] = series["anchor_schedule"]["time_zone"]
        definition = self._definition(series)
        self._domain.call("definition", definition)
        self._close_segment(tx, series["series_id"], effective)
        if archiving and series["state"] == "active":
            series["state"] = "paused"
        series.update(revision=self._increment(series["revision"]), updated_at_unix_ms=effective)
        self._store_series(tx, series)
        if series["state"] == "active":
            self._store_segment(tx, series, definition, effective)

    def _occurrences_in_range(self, tx, lower, upper, limit, item_id=None, include_archived=False, archive_filter="active"):
        as_of = self._archive_as_of(tx)
        ids = [row[0] for row in tx.execute("SELECT series_id FROM recurrence_series WHERE (? IS NULL OR item_id=?) ORDER BY series_id", (item_id, item_id))]
        series, items = [], {}
        for series_id in ids:
            current = self._load_series(tx, series_id)
            item = self._load_item(tx, current["item_id"])
            if not include_archived and item["archived_at_unix_ms"] is not None:
                continue
            series.append(current)
            items[series_id] = item
        has_more = len(series) > 1000
        series = series[:1000]
        selected_ids = {current["series_id"] for current in series}
        override_count = sum(1 for row in tx.execute("SELECT series_id FROM occurrences") if row[0] in selected_ids)
        expansion_limit = limit + min(override_count, 10_000) + 1
        values = {}
        for current in series:
            rows = tx.execute("SELECT effective_from_ms,effective_until_ms,data FROM recurrence_segments WHERE series_id=? AND effective_from_ms<? AND (effective_until_ms IS NULL OR effective_until_ms>?) ORDER BY segment_id", (current["series_id"], upper, lower))
            for row in rows:
                definition = self._decode(row[2])
                segment_lower, segment_upper = max(lower, row[0]), min(upper, row[1] if row[1] is not None else upper)
                if as_of is not None:
                    cutoff = self._domain.call("local_midnight", {"now": as_of, "time_zone": definition["time_zone"]})
                    if archive_filter == "active":
                        segment_lower = max(segment_lower, cutoff)
                    elif archive_filter == "archived":
                        segment_upper = min(segment_upper, cutoff)
                if segment_lower >= segment_upper:
                    continue
                expanded = self._domain.call("expand", {"definition": definition, "lower": segment_lower, "upper": segment_upper, "limit": expansion_limit})
                has_more |= expanded["has_more"]
                for schedule in expanded["schedules"]:
                    bounds = self._domain.call("bounds", {"schedule": schedule, "time_zone": definition["time_zone"]})
                    start = bounds["start_ms"]
                    if start < row[0] or (row[1] is not None and start >= row[1]):
                        continue
                    occurrence_id = self._domain.call("occurrence_id", {"series_id": current["series_id"], "schedule": schedule})
                    occurrence = {"occurrence_id": occurrence_id, "series_id": current["series_id"], "item_id": current["item_id"],
                        "title": items[current["series_id"]]["title"], "kind": items[current["series_id"]]["kind"],
                        "original_schedule": schedule, "schedule": copy.deepcopy(schedule), "status": "pending", "revision": 0}
                    values[(start, occurrence_id)] = self._domain.call("occurrence_archive", {"occurrence": occurrence, "time_zone": definition["time_zone"], "as_of": as_of})
                    if len(values) > expansion_limit:
                        del values[max(values)]
                        has_more = True
        generated = {key[1] for key in values}
        by_id = {current["series_id"]: current for current in series}
        window_overrides, generated_overrides = [], []
        for row in tx.execute("SELECT occurrence_id,series_id,original_start_ms,actual_start_ms,actual_end_ms,data FROM occurrences ORDER BY actual_start_ms,occurrence_id"):
            if row[1] not in selected_ids:
                continue
            occurrence = self._decode(row[5])
            self._validate_occurrence(occurrence)
            current = by_id[row[1]]
            until = tx.execute("SELECT MAX(effective_until_ms) FROM recurrence_segments WHERE series_id=?", (row[1],)).fetchone()[0]
            visible = occurrence["status"] != "pending" or current["state"] == "active" or (until is not None and row[2] < until and row[3] < until)
            overlap = row[3] < upper and row[4] > lower
            if visible and overlap:
                window_overrides.append((row, occurrence, visible, overlap))
            if row[0] in generated:
                generated_overrides.append((row, occurrence, visible, overlap))
        has_more |= len(window_overrides) >= expansion_limit
        overrides = window_overrides[:expansion_limit] + generated_overrides
        # Generated-id exceptions also apply when their new schedule moved out of range.
        for row, occurrence, visible, overlap in overrides:
            for key in [key for key in values if key[1] == row[0]]:
                del values[key]
            if visible and overlap and occurrence["status"] != "deleted":
                occurrence["title"] = items[row[1]]["title"]
                values[(row[3], row[0])] = self._domain.call("occurrence_archive", {"occurrence": occurrence, "time_zone": by_id[row[1]]["time_zone"], "as_of": as_of})
        keys = [key for key in sorted(values) if values[key]["status"] != "deleted" and (archive_filter == "all" or (values[key]["status"] == "archived") == (archive_filter == "archived"))]
        has_more |= len(keys) > limit
        return series, [values[key] for key in keys[:limit]], has_more

    def _recurrence_list(self, tx, request):
        if (date.fromisoformat(request["range"]["end_date"]) - date.fromisoformat(request["range"]["start_date"])).days > 366:
            fail("invalid_input", "range.maximum_days")
        bounds = self._domain.call("resolve_range", request["range"])
        series, values, has_more = self._occurrences_in_range(tx, bounds["start_ms"], bounds["end_ms"], request["limit"], request["item_id"], request["archive"] != "active", request["archive"])
        return {"series": series, "occurrences": values, "has_more": has_more, "change_cursor": self._cursor(tx)}
