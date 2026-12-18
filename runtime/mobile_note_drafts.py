"""Android port of the desktop note draft schema and serializers.

Only passive draft bytes are produced here. Neither serialization nor validation
has a filesystem path, source material, format preference, or publication authority.
"""

from collections.abc import Mapping
from datetime import datetime, timezone
from io import BytesIO
import json
import re
from uuid import uuid4
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from jsonschema import Draft202012Validator, validators


DRAFT_MIMES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "ycnote": "application/vnd.yichen.notebook+json",
}
MAX_DRAFT_BYTES = 60 * 1024
MAX_BINARY_DRAFT_BYTES = 4 * 1024 * 1024
DOCX_TITLE_CHARS = 200
DOCX_TEXT_CHARS = 20_000
DOCX_TEXT_BYTES = 64 * 1024
DOCX_MAX_PARAGRAPHS = 1024
DOCX_MAX_BYTES = 256 * 1024
PAGE_ID_PATTERN = "^[0-9a-f]{32}$"


def _object(required=(), **properties):
    return {"type": "object", "required": list(required), "properties": properties, "additionalProperties": False}


def _string(max_length, *, min_length=1):
    return {"type": "string", "minLength": min_length, "maxLength": max_length}


def _array(items, maximum):
    return {"type": "array", "items": items, "minItems": 1, "maxItems": maximum}


_COLOR = {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"}
_BOOLEAN = {"type": "boolean"}
_RUN = _object(("text",), text=_string(4096),
    style={"enum": ["body", "structure", "enumerator", "topic", "exact", "definition", "example", "confusable", "judgment"]},
    color=_COLOR, bold=_BOOLEAN, italic=_BOOLEAN, underline=_BOOLEAN, script={"enum": ["superscript", "subscript"]})
_RUNS = _array(_RUN, 16)
_CELL = _object(("runs",), runs={**_RUNS, "minItems": 0},
    colspan={"type": "integer", "minimum": 1, "maximum": 8}, rowspan={"type": "integer", "minimum": 1, "maximum": 50})
_BLOCK = {"oneOf": [
    _object(("kind", "runs"), kind={"const": "paragraph"}, runs=_RUNS,
            indent={"type": "integer", "minimum": 0, "maximum": 4},
            label={"enum": ["definition", "example", "confusable", "judgment", "takeaway"]}),
    _object(("kind", "level", "runs"), kind={"const": "heading"}, runs=_RUNS,
            level={"type": "integer", "minimum": 1, "maximum": 4}),
    _object(("kind", "rows"), kind={"const": "table"}, rows=_array({**_array(_CELL, 8), "minItems": 0}, 50),
            header_rows={"type": "integer", "minimum": 0, "maximum": 4},
            column_weights=_array({"type": "integer", "minimum": 1, "maximum": 12}, 8)),
    _object(("kind", "items"), kind={"const": "list"}, items=_array(_object(("marker", "runs"),
            marker=_string(32), runs=_RUNS, indent={"type": "integer", "minimum": 0, "maximum": 4}), 100)),
]}
_REVIEW_ITEM = _object(("kind", "location", "text"),
    kind={"enum": ["unclear", "conflict", "possible_error", "suggestion"]}, location=_string(200), text=_string(2048))
_DRAFT_FIELDS = {"blocks": _array(_BLOCK, 100), "review_items": _array(_REVIEW_ITEM, 50)}
_DRAFT_KINDS = [{"required": [name]} for name in _DRAFT_FIELDS]


EXPORT_SCHEMA = {
    **_object(("title",), title=_string(200), **_DRAFT_FIELDS),
    "oneOf": _DRAFT_KINDS,
}
RETAIN_PAGE_SCHEMA = {
    **_object(("page_id",), page_id={"type": "string", "pattern": PAGE_ID_PATTERN}, **_DRAFT_FIELDS),
    "anyOf": _DRAFT_KINDS,
}
EXPORT_TOOL_SCHEMA = {
    **_object(("title",), title=_string(200), **_DRAFT_FIELDS, retain=RETAIN_PAGE_SCHEMA,
        retained_edition={"enum": ["final_notes", "review_checklist"]}),
    "oneOf": [
        {**branch, "not": {"anyOf": [{"required": ["retain"]}, {"required": ["retained_edition"]}]}}
        for branch in _DRAFT_KINDS
    ] + [{"required": ["retained_edition"], "not": {"anyOf": _DRAFT_KINDS}}],
}


_BODY = "#222222"
_BLUE = "#205493"
_TEAL = "#0E5755"
_GREEN = "#296338"
_RED = "#AD2925"
_YELLOW = "#FFEB70"
_STYLES = {
    "body": {}, "structure": {"bold": True}, "enumerator": {"color": _BLUE},
    "topic": {"color": _BLUE, "bold": True}, "exact": {"underline": True},
    "definition": {"color": _TEAL}, "example": {"color": _GREEN},
    "confusable": {"color": _RED}, "judgment": {"color": _RED, "bold": True},
    "unresolved": {"highlight": _YELLOW},
}
_STYLE_FIELDS = ("color", "bold", "italic", "underline", "highlight")
_LABELS = {"definition": "定义", "example": "例证", "confusable": "易混", "judgment": "判定", "takeaway": "要点"}
_REVIEW_LABELS = {"unclear": "待确认", "conflict": "矛盾", "possible_error": "疑错", "suggestion": "建议"}
_LEVELS = ("first", "second", "third", "fourth")
_SAFE_TEXT = re.compile(r"[\x09\x0a\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]+\Z")
_NoteArguments = validators.extend(Draft202012Validator, type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
    "integer", lambda _, value: type(value) is int))


class NoteToolError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def validate_draft(arguments):
    if not _NoteArguments(EXPORT_SCHEMA).is_valid(arguments):
        raise NoteToolError("note_arguments_invalid")
    _validate_draft_size(arguments)
    _validate_text(arguments["title"])
    if not arguments["title"].strip():
        raise NoteToolError("note_draft_text_invalid")
    _validate_draft_content(arguments)


def validate_retained_items(kind, items):
    if not _NoteArguments(_DRAFT_FIELDS[kind]).is_valid(items):
        raise NoteToolError("note_arguments_invalid")
    arguments = {kind: items}
    _validate_draft_size(arguments)
    _validate_draft_content(arguments)


def _validate_draft_size(arguments):
    try:
        if len(json.dumps(arguments, ensure_ascii=False).encode("utf-8")) > MAX_DRAFT_BYTES:
            raise NoteToolError("note_draft_limit")
    except UnicodeError as error:
        raise NoteToolError("note_draft_text_invalid") from error


def _validate_draft_content(arguments):
    for item in arguments.get("review_items", ()):
        _validate_text(item["location"])
        _validate_text(item["text"])
    for block in arguments.get("blocks", ()):
        if block["kind"] == "table":
            grid = _table_grid(block)
            width = len(grid[0])
            if "column_weights" in block and len(block["column_weights"]) != width:
                raise NoteToolError("note_table_shape_invalid")
            runs = (run for row in block["rows"] for cell in row for run in cell["runs"])
        elif block["kind"] == "list":
            for item in block["items"]:
                _validate_text(item["marker"])
                if not item["marker"].strip() or any(ch in item["marker"] for ch in "\n\t"):
                    raise NoteToolError("note_list_marker_invalid")
            runs = (run for item in block["items"] for run in item["runs"])
        else:
            runs = iter(block["runs"])
        for item in runs:
            _validate_text(item["text"])


def _validate_text(value):
    if _SAFE_TEXT.fullmatch(value) is None:
        raise NoteToolError("note_draft_text_invalid")


def _format(run, *, heading=False, header=False):
    return {"color": _BLUE if heading else _BODY, **({"bold": True} if heading or header else {}),
            **_STYLES[run.get("style", "body")],
            **{key: run[key] for key in _STYLE_FIELDS if key in run}}


def _labeled_runs(block):
    label = block.get("label")
    if label is None:
        return block["runs"]
    return [{"text": _LABELS[label] + "：", "style": label if label in _STYLES else "structure", "bold": True},
            *block["runs"]]


def _table_grid(block):
    rows = block["rows"]
    width = sum(cell.get("colspan", 1) for cell in rows[0])
    header = block.get("header_rows", 1)
    if not 1 <= width <= 8 or header > len(rows):
        raise NoteToolError("note_table_shape_invalid")
    grid = [[None] * width for _ in rows]
    for row_index, row in enumerate(rows):
        col = 0
        for cell in row:
            while col < width and grid[row_index][col] is not None:
                col += 1
            across, down = cell.get("colspan", 1), cell.get("rowspan", 1)
            if col + across > width or row_index + down > len(rows):
                raise NoteToolError("note_table_shape_invalid")
            if row_index < header < row_index + down:
                raise NoteToolError("note_table_header_span_invalid")
            for i in range(row_index, row_index + down):
                for j in range(col, col + across):
                    if grid[i][j] is not None:
                        raise NoteToolError("note_table_shape_invalid")
                    grid[i][j] = (row_index, col, cell)
            col += across
        if any(item is None for item in grid[row_index]):
            raise NoteToolError("note_table_shape_invalid")
    return grid


def _column_weights(block, width):
    return block.get("column_weights", [1] * width)


def _list_runs(item):
    return [{"text": item["marker"] + " ", "style": "structure"}, *item["runs"]]


def build_draft(arguments, fmt):
    validate_draft(arguments)
    if fmt not in DRAFT_MIMES:
        raise NoteToolError("note_format_invalid")
    title = {"text": arguments["title"], "style": "structure"}
    review = "review_items" in arguments
    if review:
        blocks = [{"kind": "paragraph", "runs": [
            {"text": _REVIEW_LABELS[item["kind"]] + "：", "style": "structure",
             **({"highlight": _YELLOW} if item["kind"] != "suggestion" else {})},
            {"text": item["location"] + " · ", "style": "structure"}, {"text": item["text"]},
        ]} for item in arguments["review_items"]]
    else:
        blocks = arguments["blocks"]

    if fmt == "ycnote":
        data = json.dumps(_native_note(title, blocks), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    else:
        data = _docx_bytes(title, blocks)
    if not 0 < len(data) <= MAX_BINARY_DRAFT_BYTES:
        raise NoteToolError("note_draft_limit")
    return data


def build_text_docx(title, text):
    """Render a standalone title and literal paragraphs; no note source or storage authority."""
    if (not isinstance(title, str) or not isinstance(text, str) or not title.strip()
            or len(title) > DOCX_TITLE_CHARS or any(character in title for character in "\r\n\t")):
        raise NoteToolError("docx_text_invalid")
    if len(text) > DOCX_TEXT_CHARS:
        raise NoteToolError("docx_text_limit")
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    if not body.strip() or _SAFE_TEXT.fullmatch(title) is None or _SAFE_TEXT.fullmatch(body) is None:
        raise NoteToolError("docx_text_invalid")
    paragraphs = body.split("\n")
    if len(text.encode("utf-8")) > DOCX_TEXT_BYTES or len(paragraphs) > DOCX_MAX_PARAGRAPHS:
        raise NoteToolError("docx_text_limit")
    data = _docx_bytes({"text": title, "style": "structure"}, [
        {"kind": "paragraph", "runs": [{"text": paragraph}] if paragraph else []} for paragraph in paragraphs])
    if not 0 < len(data) <= DOCX_MAX_BYTES:
        raise NoteToolError("docx_text_limit")
    return data


def _docx_bytes(title, blocks):
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        _write_docx(archive, title, blocks)
    return buffer.getvalue()


def draft_filename(title, fmt, *, review):
    safe = re.sub(r'[\\/\x00-\x1f<>:"|?*]', "_", title).strip(" .")
    suffix = (" - 审阅单" if review else " - 整理稿") + "." + fmt
    # Leave room for a collision suffix in the existing 120 UTF-8 byte document segment.
    stem = safe.encode("utf-16-le")[:176].decode("utf-16-le", errors="ignore").rstrip(" .") or "日志"
    byte_limit = 120 - len((" (99)" + suffix).encode("utf-8"))
    stem = stem.encode("utf-8")[:byte_limit].decode("utf-8", errors="ignore").rstrip(" .") or "日志"
    return stem + suffix


def _native_note(title, blocks):
    def native_runs(runs, **role):
        return [{"value": run["text"], "rowMargin": 1.35,
                 **({"type": run["script"]} if "script" in run else {}),
                 **{key: value for key, value in _format(run, **role).items() if value is not None}}
                for run in runs]

    def heading(runs, level):
        return {"type": "title", "level": _LEVELS[level - 1], "value": "",
                "valueList": native_runs(runs, heading=True)}

    main = [heading([title], 1), {"value": "\n"}]
    for block in blocks:
        if block["kind"] == "heading":
            main.append(heading(block["runs"], block["level"]))
        elif block["kind"] == "paragraph":
            indent = block.get("indent", 0)
            if indent:
                main.append({"value": "\u3000" * indent, "color": _BODY})
            main.extend(native_runs(_labeled_runs(block)))
        elif block["kind"] == "list":
            for index, item in enumerate(block["items"]):
                if index:
                    main.append({"value": "\n"})
                if indent := item.get("indent", 0):
                    main.append({"value": "\u3000" * indent, "color": _BODY})
                main.extend(native_runs(_list_runs(item)))
        else:
            rows = block["rows"]
            header = block.get("header_rows", 1)
            weights = _column_weights(block, len(_table_grid(block)[0]))
            main.append({"type": "table", "value": "",
                         "colgroup": [{"width": 560 * weight / sum(weights)} for weight in weights],
                         "trList": [{"height": 28, **({"pagingRepeat": True} if index < header else {}), "tdList": [
                             {"colspan": cell.get("colspan", 1), "rowspan": cell.get("rowspan", 1),
                              "value": native_runs(cell["runs"], header=index < header) or [{"value": ""}],
                              **({"backgroundColor": "#EDF0F3"} if index < header else {})} for cell in row]}
                             for index, row in enumerate(rows)]})
        main.append({"value": "\n"})
    return {"format": "yichen-notebook", "version": 1, "documentVersion": 1, "document": {
        "id": f"note_{uuid4()}", "title": title["text"], "revision": 0,
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "page": {"paper": "A4", "landscape": False, "margins": [22, 22, 22, 22]},
        "content": {"header": [], "main": main, "footer": []}, "leaves": [],
    }}


def _write_docx(archive, title, blocks):
    def w(parent, tag, **attributes):
        return ET.SubElement(parent, q("w", tag), {q("w", key): str(value) for key, value in attributes.items()})

    def paragraph(parent, runs, *, level=None, indent=0, title_line=False, header=False):
        p = w(parent, "p")
        pp = w(p, "pPr")
        if level is not None or title_line:
            w(pp, "keepNext")
        w(pp, "spacing", before=140 if level else 0, after=120 if level or title_line else 90,
          line=324, lineRule="auto")
        if indent:
            w(pp, "ind", left=360 * indent)
        if level is not None:
            w(pp, "outlineLvl", val=level - 1)
        for run in runs:
            r = w(p, "r")
            props = w(r, "rPr")
            style = _format(run, heading=level is not None or title_line, header=header)
            if style.get("bold"):
                w(props, "b")
            if style.get("italic"):
                w(props, "i")
            w(props, "color", val=style["color"][1:].upper())
            w(props, "sz", val=36 if title_line else 30 - 2 * level if level else 22)
            if style.get("underline"):
                w(props, "u", val="single")
            if style.get("highlight"):
                w(props, "shd", val="clear", fill=style["highlight"][1:].upper())
            if "script" in run:
                w(props, "vertAlign", val=run["script"])
            for piece in re.split(r"([\n\t])", run["text"]):
                if piece in ("\n", "\t"):
                    w(r, "br" if piece == "\n" else "tab")
                elif piece:
                    text = w(r, "t")
                    text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    text.text = piece

    document = ET.Element(q("w", "document"))
    body = w(document, "body")
    paragraph(body, [title], title_line=True)
    for block in blocks:
        if block["kind"] == "list":
            for item in block["items"]:
                paragraph(body, _list_runs(item), indent=item.get("indent", 0))
            continue
        if block["kind"] != "table":
            paragraph(body, _labeled_runs(block), level=block.get("level"), indent=block.get("indent", 0))
            continue
        table = w(body, "tbl")
        props = w(table, "tblPr")
        w(props, "tblW", type="pct", w=5000)
        borders = w(props, "tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            w(borders, edge, val="single", sz=4, color="B5BDC8")
        grid = w(table, "tblGrid")
        placements = _table_grid(block)
        header = block.get("header_rows", 1)
        weights = _column_weights(block, len(placements[0]))
        widths = [round(9412 * weight / sum(weights)) for weight in weights]
        for width in widths:
            w(grid, "gridCol", w=width)
        for index, row in enumerate(placements):
            tr = w(table, "tr")
            if index < header:
                w(w(tr, "trPr"), "tblHeader")
            for col, (start, left, cell) in enumerate(row):
                if left != col:
                    continue
                across, down = cell.get("colspan", 1), cell.get("rowspan", 1)
                tc = w(tr, "tc")
                tcp = w(tc, "tcPr")
                w(tcp, "tcW", type="dxa", w=sum(widths[col:col + across]))
                if across > 1:
                    w(tcp, "gridSpan", val=across)
                if down > 1:
                    w(tcp, "vMerge", val="restart" if index == start else "continue")
                if index < header:
                    w(tcp, "shd", val="clear", fill="EDF0F3")
                paragraph(tc, cell["runs"] if index == start else (), header=index < header)
    section = w(body, "sectPr")
    w(section, "pgSz", w=11906, h=16838)
    w(section, "pgMar", top=1247, right=1247, bottom=1247, left=1247, header=0, footer=0, gutter=0)
    write_package(archive, document, ET.Element(q("pkg", "Relationships")))


NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
    "pkg": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}
for prefix, namespace in NS.items():
    ET.register_namespace(prefix, namespace)

REL_OFFICE_DOCUMENT = NS["r"] + "/officeDocument"


def q(prefix: str, local: str) -> str:
    return f"{{{NS[prefix]}}}{local}"


def element(parent: ET.Element, tag: str, attrs: Mapping[str, str] | None = None) -> ET.Element:
    def qualified(name: str) -> str:
        return q(*name.split(":", 1)) if ":" in name else name

    return ET.SubElement(parent, qualified(tag), {qualified(k): v for k, v in (attrs or {}).items()})


def write_package(
    archive: ZipFile,
    document: ET.Element,
    relationships: ET.Element,
    *,
    media_types: Mapping[str, str] | None = None,
) -> None:
    types = ET.Element(q("ct", "Types"))
    defaults = {
        "rels": "application/vnd.openxmlformats-package.relationships+xml",
        "xml": "application/xml",
        **(media_types or {}),
    }
    for ext, mime in defaults.items():
        element(types, "ct:Default", {"Extension": ext, "ContentType": mime})
    element(types, "ct:Override", {
        "PartName": "/word/document.xml",
        "ContentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    })
    package_relationships = ET.Element(q("pkg", "Relationships"))
    element(package_relationships, "pkg:Relationship", {
        "Id": "rIdDocument", "Type": REL_OFFICE_DOCUMENT, "Target": "word/document.xml",
    })
    for name, root in (
        ("[Content_Types].xml", types),
        ("_rels/.rels", package_relationships),
        ("word/document.xml", document),
        ("word/_rels/document.xml.rels", relationships),
    ):
        archive.writestr(name, ET.tostring(root, encoding="utf-8", xml_declaration=True))
