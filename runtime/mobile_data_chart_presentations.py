"""Data-only text/table contracts; authored text and source locators stay separate."""
from __future__ import annotations

import math
import re

from mobile_data_chart_sessions import ChartError, encode


PRESENTATION_TYPES = frozenset({"text_custom", "text_reading", "table"})
TEXT_ROLES = frozenset({"title", "heading", "subheading", "body", "bullet", "emphasis", "note"})


def presentation_issues(kind, data):
    issues = []

    def issue(path, rule):
        issues.append({"path": "request.registration.data." + path, "rule": rule})

    def obj(value, keys, path):
        if not isinstance(value, dict):
            issue(path, "Expected an object; do not supply HTML, scripts or images.")
            return {}
        if set(value) - set(keys):
            issue(path, "Unknown fields are not accepted; follow the disclosed form.")
        return value

    def array(value, path, minimum=0, maximum=512):
        if not isinstance(value, list) or not minimum <= len(value) <= maximum:
            issue(path, f"Expected {minimum}..{maximum} entries.")
            return []
        return value

    def text(value, path, maximum=32000):
        if not isinstance(value, str) or not value.strip() or len(value) > maximum:
            issue(path, f"Expected unchanged nonempty text, at most {maximum} characters.")
            return False
        return True

    def identifier(value, path):
        if not isinstance(value, str) or re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value) is None:
            issue(path, "Use a unique lowercase identifier, at most 64 characters.")
            return False
        return True

    def number(value, path, low, high, integer=False):
        valid = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
        if not valid or integer and type(value) is not int:
            issue(path, f"Expected a finite {'integer' if integer else 'number'} in {low}..{high}.")
            return False
        return True

    if kind == "table":
        data = obj(data, ("width", "columns", "rows", "notes"), "")
        number(data.get("width", 960), "width", 480, 3200, True)
        columns = array(data.get("columns"), "columns", 1, 16)
        ids = []
        for index, raw in enumerate(columns):
            path = f"columns[{index}]"
            column = obj(raw, ("id", "label", "width", "align", "unit"), path)
            identifier(column.get("id"), path + ".id")
            text(column.get("label"), path + ".label", 800)
            if column.get("id") in ids:
                issue(path + ".id", "Column identifiers must be unique.")
            ids.append(column.get("id"))
            if "width" in column:
                number(column["width"], path + ".width", 0.1, 100)
            if column.get("align", "left") not in {"left", "center", "right"}:
                issue(path + ".align", "Use left, center or right.")
            if "unit" in column:
                text(column["unit"], path + ".unit", 200)
        row_ids = set()
        for index, raw in enumerate(array(data.get("rows"), "rows", 1, 1000)):
            path = f"rows[{index}]"
            row = obj(raw, ("id", "cells"), path)
            row_id = row.get("id")
            if identifier(row_id, path + ".id"):
                if row_id in row_ids:
                    issue(path + ".id", "Row identifiers must be unique.")
                row_ids.add(row_id)
            cells = array(row.get("cells"), path + ".cells", len(columns), len(columns))
            for cell_index, cell in enumerate(cells):
                if not (cell is None or isinstance(cell, str) and len(cell) <= 32000
                        or type(cell) in (int, float) and math.isfinite(cell)
                        and not (type(cell) is int and abs(cell) > 9_007_199_254_740_991)):
                    issue(path + f".cells[{cell_index}]", "Cell must be an exact string, finite safe number or null; use strings for large exact numbers. Null stays blank, never zero.")
        for index, note in enumerate(array(data.get("notes", []), "notes", 0, 64)):
            text(note, f"notes[{index}]")
        return issues

    common = ("document", "canvas", "blocks") if kind == "text_custom" else (
        "document", "locator_kind", "title_ref", "overview_refs", "sections", "conclusion_refs", "footer_refs")
    data = obj(data, common, "")
    document = obj(data.get("document"), ("paragraphs",), "document")
    paragraphs = array(document.get("paragraphs"), "document.paragraphs", 1)
    ids, by_id = [], {}
    for index, raw in enumerate(paragraphs):
        path = f"document.paragraphs[{index}]"
        paragraph = obj(raw, ("id", "text", "locator"), path)
        ref = paragraph.get("id")
        if identifier(ref, path + ".id"):
            if ref in by_id:
                issue(path + ".id", "Original paragraph identifiers must be unique.")
            ids.append(ref)
            by_id[ref] = paragraph
        text(paragraph.get("text"), path + ".text")
        if "locator" in paragraph:
            locator = obj(paragraph["locator"], ("kind", "start", "end", "source_ref"), path + ".locator")
            locator_kind = locator.get("kind")
            if locator_kind not in {"time", "paragraph"}:
                issue(path + ".locator.kind", "Use time for evidenced seconds, paragraph for verified original paragraph indices.")
            low = 1 if locator_kind == "paragraph" else 0
            first = number(locator.get("start"), path + ".locator.start", low, 1_000_000_000, locator_kind == "paragraph")
            last = number(locator.get("end"), path + ".locator.end", low, 1_000_000_000, locator_kind == "paragraph")
            if first and last and locator["end"] < locator["start"]:
                issue(path + ".locator.end", "Source range cannot end before it starts.")
            text(locator.get("source_ref"), path + ".locator.source_ref", 800)
            if kind == "text_reading" and locator_kind != data.get("locator_kind"):
                issue(path + ".locator.kind", "Locator kind must match this reading report; never fabricate times for articles.")

    used = []

    def reference(ref, path):
        if not isinstance(ref, str) or ref not in by_id:
            issue(path, "Reference an existing original paragraph; do not submit replacement text.")
        else:
            used.append(ref)

    def references(refs, path):
        for index, ref in enumerate(array(refs, path)):
            reference(ref, f"{path}[{index}]")

    if kind == "text_custom":
        canvas = obj(data.get("canvas"), ("width", "height"), "canvas")
        width_ok = number(canvas.get("width"), "canvas.width", 480, 3200, True)
        height_ok = number(canvas.get("height"), "canvas.height", 1, 12000, True)
        if width_ok and height_ok and canvas["width"] * canvas["height"] > 8_000_000:
            issue("canvas", "The custom canvas exceeds the existing 8,000,000-pixel budget; no automatic shrinking.")
        boxes, block_ids = [], set()
        for index, raw in enumerate(array(data.get("blocks"), "blocks", 1)):
            path = f"blocks[{index}]"
            block = obj(raw, ("id", "order", "refs", "x", "y", "width", "height", "role", "font_size", "align"), path)
            block_id = block.get("id")
            if identifier(block_id, path + ".id"):
                if block_id in block_ids:
                    issue(path + ".id", "Block identifiers must be unique.")
                block_ids.add(block_id)
            if type(block.get("order")) is not int or block["order"] != index + 1:
                issue(path + ".order", "Submit the whole layout once in reading order, numbered 1..block count.")
            refs = array(block.get("refs"), path + ".refs", 1)
            references(refs, path + ".refs")
            if block.get("role") not in TEXT_ROLES:
                issue(path + ".role", "Use title, heading, subheading, body, bullet, emphasis or note.")
            if "font_size" in block:
                number(block["font_size"], path + ".font_size", 18, 72)
            if block.get("align", "left") not in {"left", "center", "right"}:
                issue(path + ".align", "Use left, center or right.")
            valid = [number(block.get(key), path + "." + key, 0 if key in {"x", "y"} else 1, 12000)
                for key in ("x", "y", "width", "height")]
            if all(valid):
                if width_ok and block["x"] + block["width"] > canvas["width"] or height_ok and block["y"] + block["height"] > canvas["height"]:
                    issue(path, "Text block exceeds the canvas bounds.")
                for other in boxes:
                    if (block["x"] < other["x"] + other["width"] and other["x"] < block["x"] + block["width"]
                            and block["y"] < other["y"] + other["height"] and other["y"] < block["y"] + block["height"]):
                        issue(path, "Text block overlaps an earlier block; allocate non-overlapping full-layout rectangles.")
                        break
                boxes.append(block)
    else:
        if data.get("locator_kind") not in {"time", "paragraph"}:
            issue("locator_kind", "Use time for real media timestamps or paragraph for original article paragraph positions.")
        if "title_ref" in data:
            reference(data["title_ref"], "title_ref")
        references(data.get("overview_refs", []), "overview_refs")
        section_ids, previous_position = set(), None
        for index, raw in enumerate(array(data.get("sections"), "sections", 1, 128)):
            path = f"sections[{index}]"
            section = obj(raw, ("id", "title_ref", "paragraphs", "locator_ref"), path)
            section_id = section.get("id")
            if identifier(section_id, path + ".id"):
                if section_id in section_ids:
                    issue(path + ".id", "Section identifiers must be unique.")
                section_ids.add(section_id)
            section_refs = []
            if "title_ref" in section:
                reference(section["title_ref"], path + ".title_ref")
                section_refs.append(section["title_ref"])
            items = array(section.get("paragraphs"), path + ".paragraphs", 1)
            for item_index, raw_item in enumerate(items):
                item_path = path + f".paragraphs[{item_index}]"
                item = obj(raw_item, ("ref", "role"), item_path)
                reference(item.get("ref"), item_path + ".ref")
                section_refs.append(item.get("ref"))
                if item.get("role", "body") not in TEXT_ROLES - {"title", "heading"}:
                    issue(item_path + ".role", "Use body, bullet, emphasis, subheading or note.")
                if item.get("role") == "subheading" and item_index == len(items) - 1:
                    issue(item_path + ".role", "A subheading needs its following original paragraph; do not leave headings orphaned or invent body text.")
            if "locator_ref" in section:
                ref = section["locator_ref"]
                locator = by_id.get(ref, {}).get("locator") if isinstance(ref, str) else None
                if ref not in section_refs or not isinstance(locator, dict):
                    issue(path + ".locator_ref", "Use an evidenced source locator on a paragraph in this section; do not synthesize one.")
                elif type(locator.get("start")) in (int, float):
                    position = locator["start"]
                    if previous_position is not None and position < previous_position:
                        issue(path + ".locator_ref", "Displayed source positions must not run backwards.")
                    previous_position = position
        references(data.get("conclusion_refs", []), "conclusion_refs")
        references(data.get("footer_refs", []), "footer_refs")
    if used != ids:
        issue("document", "Every original paragraph must appear exactly once in original reading order: no omission, duplication, replacement or reordering.")
    return issues


def validate_presentation(kind, data):
    issues = presentation_issues(kind, data)
    if issues:
        over_budget = len(encode(issues).encode("utf-8")) > 16 * 1024
        error = ChartError("presentation_issue_budget" if over_budget else "presentation_invalid")
        error.input_issues = ([{"path": "request.registration.data", "rule":
            f"The complete diagnostic list ({len(issues)} issues) exceeds the existing disclosure budget; no partial list or content was returned. Correct the complete draft using the disclosed form."}]
            if over_budget else issues)
        raise error
