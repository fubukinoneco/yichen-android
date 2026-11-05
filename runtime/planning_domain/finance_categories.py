"""Identity-local category metadata; ledger category text remains untouched."""

import colorsys
import hashlib

from . import encode, fail


_PALETTE = (
    "#679B91", "#819AC5", "#C48C9A", "#A396C4", "#B7A166", "#78A3B6",
    "#A3AA72", "#C19775", "#91A5A0", "#BB94B4", "#85A778", "#AD9B80",
)
_MAX_CATEGORIES = 10_000


def _valid_title(title):
    return (isinstance(title, str) and bool(title.strip()) and len(title.encode("utf-8")) <= 128
            and not any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in title))


def _valid_color(color):
    return (isinstance(color, str) and len(color) == 7 and color[0] == "#"
            and all(char in "0123456789ABCDEF" for char in color[1:]))


def _auto_color(title, used):
    seed = int.from_bytes(hashlib.sha256(title.encode("utf-8")).digest()[:4], "big")
    for offset in range(len(_PALETTE)):
        color = _PALETTE[(seed + offset) % len(_PALETTE)]
        if color not in used:
            return color
    # The palette can grow without reassigning the colors already persisted.
    for offset in range(_MAX_CATEGORIES + 1):
        hue = ((seed + offset * 137) % 36000) / 36000
        lightness = 0.54 + ((seed + offset) % 13) / 100
        rgb = colorsys.hls_to_rgb(hue, lightness, 0.32)
        color = "#" + "".join(f"{round(channel * 255):02X}" for channel in rgb)
        if color not in used:
            return color
    fail("storage_integrity")


def initialize_categories(tx):
    """Called only by the atomic schema upgrade, including previously free text."""
    used = {row[0] for row in tx.execute("SELECT color FROM finance_categories")}
    rows = tx.execute("""SELECT category FROM (
        SELECT json_extract(data,'$.category') AS category FROM finance_records
        UNION SELECT json_extract(data,'$.category') FROM finance_budgets
    ) WHERE category IS NOT NULL ORDER BY category""")
    for row in rows:
        title = row[0]
        if not _valid_title(title):
            fail("storage_integrity")
        if tx.execute("SELECT 1 FROM finance_categories WHERE title=?", (title,)).fetchone() is None:
            color = _auto_color(title, used)
            tx.execute("INSERT INTO finance_categories VALUES(?,?,1)", (title, color))
            used.add(color)


class FinanceCategories:
    @staticmethod
    def _category_value(row):
        title, color, revision = row
        if not _valid_title(title) or not _valid_color(color) or type(revision) is not int or not 0 < revision <= 2**63 - 1:
            fail("storage_integrity")
        return {"title": title, "color": color, "revision": revision}

    def _ensure_finance_category(self, tx, title):
        if title is None:
            return
        row = tx.execute("SELECT title,color,revision FROM finance_categories WHERE title=?", (title,)).fetchone()
        if row is not None:
            self._category_value(row)
            return
        if not _valid_title(title):
            fail("storage_integrity")
        used = {row[0] for row in tx.execute("SELECT color FROM finance_categories")}
        if tx.execute("SELECT count(*) FROM finance_categories").fetchone()[0] >= _MAX_CATEGORIES:
            fail("invalid_input", "category.maximum_items")
        tx.execute("INSERT INTO finance_categories VALUES(?,?,1)", (title, _auto_color(title, used)))

    def _category_metadata(self, tx, titles):
        titles = sorted(set(title for title in titles if title is not None))
        if len(titles) > _MAX_CATEGORIES:
            fail("invalid_input", "projection.maximum_categories")
        values = {}
        for offset in range(0, len(titles), 256):
            batch = titles[offset:offset + 256]
            placeholders = ",".join("?" for _ in batch)
            for row in tx.execute(f"SELECT title,color,revision FROM finance_categories WHERE title IN ({placeholders})", batch):
                value = self._category_value(row)
                values[value["title"]] = value
        if len(values) != len(titles):
            fail("storage_integrity")
        return [values[title] for title in titles]

    def _finance_categories(self, tx, request):
        cursor = self._cursor(tx)
        query_hash = list(hashlib.sha256(encode(["finance.categories", self._scope.workspace_id, request["search"], request["limit"]]).encode("utf-8")).digest())
        after = self._read_cursor(request.get("cursor"), cursor, query_hash, ("title",))
        tx.create_function("finance_lower", 1, lambda value: value.lower() if isinstance(value, str) else None, deterministic=True)
        rows = tx.execute("""SELECT title,color,revision FROM finance_categories
            WHERE (? IS NULL OR instr(finance_lower(title),finance_lower(?))>0)
            AND (? IS NULL OR title>?) ORDER BY title LIMIT ?""",
            (request["search"], request["search"], after["title"] if after else None, after["title"] if after else None, request["limit"] + 1)).fetchall()
        categories = [self._category_value(row) for row in rows[:request["limit"]]]
        more = len(rows) > request["limit"]
        next_cursor = encode({"version": 1, "change_cursor": cursor, "query_hash": query_hash, "title": categories[-1]["title"]}) if more else None
        return {"categories": [value["title"] for value in categories], "category_metadata": categories,
                "has_more": more, "next_cursor": next_cursor, "change_cursor": cursor}

    def _finance_category_save(self, tx, request, now):
        title = request["title"]
        row = tx.execute("SELECT title,color,revision FROM finance_categories WHERE title=?", (title,)).fetchone()
        current = self._category_value(row) if row is not None else None
        revision = current["revision"] if current else 0
        if revision != request["expected_revision"]:
            fail("revision_conflict", current_revision=revision)
        if current is None and tx.execute("SELECT count(*) FROM finance_categories").fetchone()[0] >= _MAX_CATEGORIES:
            fail("invalid_input", "category.maximum_items")
        used = {row[0] for row in tx.execute("SELECT color FROM finance_categories WHERE title<>?", (title,))}
        category = {"title": title, "color": request["color"] or _auto_color(title, used),
                    "revision": self._increment(revision)}
        self._category_value((category["title"], category["color"], category["revision"]))
        tx.execute("INSERT INTO finance_categories VALUES(?,?,?) ON CONFLICT(title) DO UPDATE SET color=excluded.color,revision=excluded.revision",
                   (title, category["color"], category["revision"]))
        return {"mutation_id": request["mutation_id"], "action": "category_save", "category": category,
                "change_cursor": 0, "committed_at_unix_ms": now}

    def _validate_category_receipt(self, receipt):
        if set(receipt) != {"mutation_id", "action", "category", "change_cursor", "committed_at_unix_ms"} or receipt["action"] != "category_save":
            fail("storage_integrity")
        category = receipt["category"]
        if not isinstance(category, dict) or set(category) != {"title", "color", "revision"}:
            fail("storage_integrity")
        self._category_value((category["title"], category["color"], category["revision"]))
