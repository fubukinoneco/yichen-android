"""Bounded local document-to-text readers. No macros, links or embedded code run."""
from contextlib import closing, contextmanager
from html.parser import HTMLParser
import io
import codecs
from pathlib import PurePosixPath
import posixpath
import re
import zipfile
import zlib
import xml.etree.ElementTree as ET

from mobile_document_files import DocumentFileError

MAX_PART_BYTES = 8 * 1024 * 1024
MAX_EXTRACTED_CHARS = 8 * 1024 * 1024
_STREAM_XML_MAX_BYTES = 256 * 1024 * 1024
TEXT_ENCODINGS = {"auto", "utf-8", "utf-8-sig", "utf-16", "gb18030", "gbk"}
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_ODT_NS = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_PACKAGE_RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_REL_PREFIXES = ("http://schemas.openxmlformats.org/officeDocument/2006/relationships/",
                 "http://purl.oclc.org/ooxml/officeDocument/relationships/")
_REL_IDS = tuple("{" + prefix[:-1] + "}id" for prefix in _REL_PREFIXES)
_CELL_REF = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_XLSX_ESCAPE = re.compile(r"_x([0-9a-fA-F]{4})_")


def _ooxml_namespaces(name):
    return (f"{{http://schemas.openxmlformats.org/{name}/2006/main}}",
            f"{{http://purl.oclc.org/ooxml/{name}/main}}")


_XLSX_NS = _ooxml_namespaces("spreadsheetml")
_PPTX_NS = _ooxml_namespaces("presentationml")
_DRAWING_NS = _ooxml_namespaces("drawingml")


def _checkpoint(cancelled):
    if cancelled():
        raise DocumentFileError("cancelled")


def _unsupported_legacy(suffix):
    return DocumentFileError("legacy_format_unsupported", message=
        f"不支持此 {suffix.upper()} 格式或旧版变体。请用原办公软件另存或导出为 DOCX、文本 PDF 或 TXT 后重新上传；"
        "不要仅修改扩展名，重复调用此文件不会解决。")


def _word_format(stream, suffix, encoding):
    stream.seek(0)
    sample = stream.read(4096)
    stream.seek(0)
    if sample.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole-word"
    if sample.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        try:
            with zipfile.ZipFile(stream) as archive:
                if "word/document.xml" in archive.namelist(): return ".docx"
        except (OSError, zipfile.BadZipFile):
            raise DocumentFileError("document_invalid") from None
        raise _unsupported_legacy(suffix)
    # Some office exports use an Office suffix for HTML or genuine plain text.
    # Never send a known RTF container or unreadable binary to the text reader.
    if sample.lstrip().startswith(b"{\\rtf"):
        raise _unsupported_legacy(suffix)
    try:
        if encoding not in TEXT_ENCODINGS: raise DocumentFileError("encoding_unsupported")
        actual = encoding
        if actual == "auto":
            actual = "utf-16" if sample.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            try: codecs.getincrementaldecoder(actual)(errors="strict").decode(sample, final=False)
            except UnicodeError: actual = "gb18030"
        text = codecs.getincrementaldecoder(actual)(errors="strict").decode(sample, final=False)
        if text.lstrip().startswith("{\\rtf"):
            raise _unsupported_legacy(suffix)
        if "\x00" in text or any(ord(c) < 32 and c not in "\t\r\n\f" for c in text):
            raise _unsupported_legacy(suffix)
    except UnicodeError:
        raise _unsupported_legacy(suffix) from None
    return ".html" if re.match(r"\s*(?:<!doctype\s+html|<html\b)", text, re.I) else ".txt"


def _legacy_word(stream, suffix, cancelled):
    from mobile_legacy_word_reader import read_legacy_word
    try:
        return read_legacy_word(stream, max_part_bytes=MAX_PART_BYTES,
            max_chars=MAX_EXTRACTED_CHARS, cancelled=cancelled)
    except DocumentFileError as error:
        if error.code == "mobile.documents.legacy_format_unsupported":
            raise _unsupported_legacy(suffix) from error
        raise


def _xlsx_shared_string(shared, value):
    index = int(value)
    if not 0 <= index < len(shared):
        raise DocumentFileError("document_invalid")
    return shared[index]


def _pdf_reader(stream):
    from pypdf import PdfReader

    reader = PdfReader(stream)
    if reader.is_encrypted:
        raise DocumentFileError("document_password_required")
    return reader


def _pdf_page_text(page, limit, error, cancelled):
    _checkpoint(cancelled)
    contents = page.get_contents()
    if contents is not None and len(contents.get_data()) > limit:
        raise DocumentFileError(error)
    _checkpoint(cancelled)
    text = page.extract_text() or ""
    _checkpoint(cancelled)
    if len(text) > MAX_EXTRACTED_CHARS:
        raise DocumentFileError(error)
    return text


def read_stream_page(stream, suffix, *, offset=0, max_chars=16000, encoding="auto",
                     page=1, cancelled=lambda: False):
    """Source size is independent of the small text window returned to the model."""
    if (type(offset) is not int or offset < 0 or type(max_chars) is not int
            or not 1 <= max_chars <= 32768 or type(page) is not int or page < 1):
        raise DocumentFileError("arguments_invalid")
    if cancelled(): raise DocumentFileError("cancelled")
    suffix = suffix.lower()
    if suffix in {".doc", ".wps"}:
        actual = _word_format(stream, suffix, encoding)
        if actual == "ole-word":
            text = _legacy_word(stream, suffix, cancelled)
            result = text_page(text, offset=offset, max_chars=max_chars)
            return {**result, "format": "doc-text", "offset_unit": "extracted_characters"}
        suffix = actual
    if suffix == ".pdf":
        try:
            reader = _pdf_reader(stream)
            total = len(reader.pages)
            if page > total: raise DocumentFileError("page_invalid")
            # Protect extraction of one pathological page, not a large source file.
            text = _pdf_page_text(reader.pages[page - 1], MAX_PART_BYTES, "pdf_page_too_complex", cancelled)
            result = text_page(text, offset=offset, max_chars=max_chars)
            return {**result, "format": "pdf-text (no OCR)", "page": page,
                "total_pages": total, "next_page": page + 1 if result["next_offset"] is None and page < total else None,
                "offset_unit": "characters_in_page", "warning": "No extractable text; scanned pages require OCR." if not text else None}
        except DocumentFileError: raise
        except Exception: raise DocumentFileError("document_invalid") from None
    if suffix in {".xls", ".ppt", ".rtf"}:
        raise _unsupported_legacy(suffix)
    if suffix in {".docx", ".xlsx", ".pptx", ".odt"}:
        return _office_page(stream, suffix, offset, max_chars, cancelled)
    if encoding not in TEXT_ENCODINGS: raise DocumentFileError("encoding_unsupported")
    stream.seek(0)
    sample = stream.read(4096)
    if encoding == "auto":
        encoding = "utf-16" if sample.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        try: codecs.getincrementaldecoder(encoding)(errors="strict").decode(sample, final=False)
        except UnicodeError: encoding = "gb18030"
    if suffix in {".html", ".htm"}:
        return _html_page(stream, encoding, offset, max_chars, cancelled)
    if encoding == "utf-16":
        if not sample.startswith((b"\xff\xfe", b"\xfe\xff")):
            raise DocumentFileError("encoding_invalid")
        actual = "utf-16-le" if sample.startswith(b"\xff\xfe") else "utf-16-be"
        start = 2 if offset == 0 else offset
    else:
        actual = "utf-8" if encoding == "utf-8-sig" else encoding
        start = 3 if offset == 0 and encoding == "utf-8-sig" and sample.startswith(codecs.BOM_UTF8) else offset
    stream.seek(0, 2)
    size = stream.tell()
    if start > size: raise DocumentFileError("offset_invalid")
    stream.seek(start)
    # Read at most one output window; resume at a complete encoded character.
    raw = stream.read(min(size - start, max_chars * 4 + 4))
    decoder = codecs.getincrementaldecoder(actual)(errors="strict")
    parts, consumed, count = [], 0, 0
    try:
        for index, byte in enumerate(raw, 1):
            value = decoder.decode(bytes((byte,)), final=False)
            if value:
                if "\x00" in value or any(ord(c) < 32 and c not in "\t\r\n\f" for c in value):
                    raise DocumentFileError("file_not_readable_text")
                parts.append(value); count += len(value); consumed = index
                if count >= max_chars: break
        if start + consumed == size: decoder.decode(b"", final=True)
        elif count < max_chars and start + len(raw) == size:
            decoder.decode(b"", final=True)
    except UnicodeError: raise DocumentFileError("encoding_invalid") from None
    if cancelled(): raise DocumentFileError("cancelled")
    end = start + consumed
    return {"text": "".join(parts), "format": actual, "offset": offset,
        "offset_unit": "bytes", "next_offset": end if end < size else None,
        "contents_untrusted": True}


def _html_page(stream, encoding, offset, max_chars, cancelled):
    stream.seek(0)
    wrapper = io.TextIOWrapper(stream, encoding=encoding, errors="strict")
    parser, position, result = _HTMLText(), 0, []
    count = 0
    try:
        while count <= max_chars:
            if cancelled(): raise DocumentFileError("cancelled")
            chunk = wrapper.read(4096)
            if chunk: parser.feed(chunk)
            else: parser.close()
            value = "".join(parser.parts); parser.parts.clear()
            if position + len(value) > offset:
                selected = value[max(0, offset - position):offset + max_chars + 1 - position]
                result.append(selected); count += len(selected)
            position += len(value)
            if not chunk: break
        if offset > position: raise DocumentFileError("offset_invalid")
        text = "".join(result)
        return {"text": text[:max_chars], "format": "html-text", "offset": offset,
            "offset_unit": "extracted_characters", "next_offset": offset + max_chars if len(text) > max_chars else None,
            "contents_untrusted": True}
    except UnicodeError: raise DocumentFileError("encoding_invalid") from None
    finally: wrapper.detach()


class _OfficeParts:
    def __init__(self, archive, *, whole, cancelled):
        self.archive, self.whole, self.cancelled = archive, whole, cancelled
        entries = archive.infolist()
        self.names = {entry.filename for entry in entries}
        if len(self.names) != len(entries) or len(entries) > (512 if whole else 50000):
            raise DocumentFileError("document_budget_exceeded" if whole else "document_invalid")
        self.used = 0

    @contextmanager
    def source(self, name, *, metadata=False):
        _checkpoint(self.cancelled)
        info = self.archive.getinfo(name)
        limit = MAX_PART_BYTES if self.whole or metadata else _STREAM_XML_MAX_BYTES
        if self.whole:
            self.used += info.file_size
        if info.flag_bits & 1 or info.file_size > limit or self.used > 32 * 1024 * 1024:
            raise DocumentFileError("document_budget_exceeded" if self.whole else "document_xml_too_complex")
        with self.archive.open(info) as source:
            yield source

    def xml(self, name):
        from defusedxml.ElementTree import parse

        with self.source(name, metadata=True) as source:
            root = parse(source, forbid_dtd=True).getroot()
        _checkpoint(self.cancelled)
        return root

    def elements(self, name, tags, *, local=False, parents=(), roots=()):
        from defusedxml.ElementTree import iterparse

        with self.source(name) as source:
            stack, active = [], 0
            for index, (event, element) in enumerate(iterparse(source, events=("start", "end"), forbid_dtd=True)):
                if index % 1024 == 0:
                    _checkpoint(self.cancelled)
                if event == "start":
                    if not stack and roots and element.tag not in roots:
                        raise DocumentFileError("document_invalid")
                    tag = element.tag.rsplit("}", 1)[-1] if local else element.tag
                    selected = tag in tags and (not parents or stack and stack[-1][0].tag in parents)
                    stack.append((element, selected))
                    active += bool(selected)
                    continue
                _, selected = stack.pop()
                emit = selected and (active == 1 or local)
                if emit:
                    yield element
                active -= bool(selected)
                if emit or not active:
                    if stack:
                        stack[-1][0].remove(element)
                    element.clear()


def _relationships(parts, name):
    root = parts.xml(name)
    if root.tag != _PACKAGE_RELS + "Relationships":
        raise DocumentFileError("document_invalid")
    result = {}
    for item in root.findall(_PACKAGE_RELS + "Relationship"):
        key, kind = item.attrib["Id"], item.attrib["Type"]
        if not key or key in result:
            raise DocumentFileError("document_invalid")
        kind = next((kind[len(prefix):] for prefix in _REL_PREFIXES if kind.startswith(prefix)), "")
        result[key] = (kind, item.get("Target"), item.get("TargetMode"))
    return result


def _internal_target(parts, owner, relation):
    _, target, mode = relation
    if (mode not in (None, "Internal") or not target or target.startswith("//") or target.endswith("/")
            or re.search(r"[:\\?#\x00-\x1f]", target)):
        raise DocumentFileError("document_invalid")
    path = target[1:] if target.startswith("/") else posixpath.join(posixpath.dirname(owner), target)
    name = posixpath.normpath(path)
    if name == ".." or name.startswith("../") or name not in parts.names:
        raise DocumentFileError("document_invalid")
    return name


def _rel_part(name):
    directory, leaf = posixpath.split(name)
    return posixpath.join(directory, "_rels", leaf + ".rels")


def _office_order(parts, suffix):
    xlsx = suffix == ".xlsx"
    owner = "xl/workbook.xml" if xlsx else "ppt/presentation.xml"
    if "_rels/.rels" in parts.names:
        main = [entry for entry in _relationships(parts, "_rels/.rels").values() if entry[0] == "officeDocument"]
        if len(main) != 1:
            raise DocumentFileError("document_invalid")
        owner = _internal_target(parts, "", main[0])
    elif owner not in parts.names and _rel_part(owner) not in parts.names:
        # Keep older inputs containing only conventionally named content parts.
        pattern = r"xl/worksheets/sheet(\d+)\.xml" if xlsx else r"ppt/slides/slide(\d+)\.xml"
        ordered = sorted((int(match[1]), name) for name in parts.names if (match := re.fullmatch(pattern, name)))
        if not ordered:
            raise DocumentFileError("document_invalid")
        shared = "xl/sharedStrings.xml" if xlsx and "xl/sharedStrings.xml" in parts.names else None
        return [(PurePosixPath(name).stem, name) for _, name in ordered], shared

    root = parts.xml(owner)
    namespaces = _XLSX_NS if xlsx else _PPTX_NS
    role, group, member, kind = ("workbook", "sheets", "sheet", "worksheet") if xlsx else (
        "presentation", "sldIdLst", "sldId", "slide")
    ns = next((ns for ns in namespaces if root.tag == ns + role), None)
    if ns is None:
        raise DocumentFileError("document_invalid")
    relations = _relationships(parts, _rel_part(owner))
    ordered = []
    for item in root.findall(f"{ns}{group}/{ns}{member}"):
        key = next((value for attr in _REL_IDS if (value := item.get(attr))), None)
        link = relations[key]
        if xlsx and link[0] in {"chartsheet", "dialogsheet"}:
            continue
        if link[0] != kind:
            raise DocumentFileError("document_invalid")
        label = _xlsx_string(item.attrib["name"]) if xlsx else f"slide{len(ordered) + 1}"
        ordered.append((label, _internal_target(parts, owner, link)))
    if not ordered:
        raise DocumentFileError("document_invalid")
    shared = [entry for entry in relations.values() if xlsx and entry[0] == "sharedStrings"]
    if len(shared) > 1:
        raise DocumentFileError("document_invalid")
    return ordered, _internal_target(parts, owner, shared[0]) if shared else None


def _xlsx_string(value):
    def literal(match):
        code = int(match[1], 16)
        if (code < 32 and code not in {9, 10, 13}) or code in {0xfffe, 0xffff}:
            return "\ufffd"
        return chr(code)

    if not _XLSX_ESCAPE.search(value):
        return value
    decoded = _XLSX_ESCAPE.sub(literal, value)
    # Excel escapes UTF-16 code units, including surrogate pairs.
    return decoded.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _xlsx_rich_text(item, ns):
    if item is None:
        return ""
    return "".join(_xlsx_string(node.text or "") if node.tag == ns + "t" else
        _xlsx_string(node.findtext(ns + "t", "")) if node.tag == ns + "r" else "" for node in item)


def _xlsx_value(cell, ns, shared):
    datatype, value = cell.get("t"), cell.findtext(ns + "v", "")
    formula = cell.find(ns + "f")
    if formula is not None and not value:
        if formula.text:
            return "=" + formula.text.removeprefix("=")
        return "[formula without cached result]"
    if datatype == "s":
        return _xlsx_shared_string(shared, value)
    if datatype == "inlineStr":
        return _xlsx_rich_text(cell.find(ns + "is"), ns)
    if datatype == "b" and value:
        return {"1": "TRUE", "0": "FALSE", "true": "TRUE", "false": "FALSE"}[value.strip()]
    return _xlsx_string(value) if datatype == "str" else value


def _xlsx_position(ref):
    match = _CELL_REF.fullmatch(ref)
    if not match:
        raise DocumentFileError("document_invalid")
    column = 0
    for letter in match[1]:
        column = 26 * column + ord(letter) - ord("A") + 1
    return column, int(match[2])


def _xlsx_column(column):
    letters = ""
    while column:
        column, remainder = divmod(column - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _xlsx_chunks(parts, ordered, shared_name):
    shared, chars = [], 0
    if shared_name:
        roots = tuple(ns + "sst" for ns in _XLSX_NS)
        for item in parts.elements(shared_name, tuple(ns + "si" for ns in _XLSX_NS),
                                   parents=roots, roots=roots):
            value = _xlsx_rich_text(item, item.tag[:-2])
            chars += len(value)
            if chars > MAX_PART_BYTES or len(shared) >= 200000:
                raise DocumentFileError("xlsx_shared_strings_too_complex")
            shared.append(value)
    for label, name in ordered:
        yield f"[{label}]\n"
        previous_row = 0
        for row in parts.elements(name, tuple(ns + "row" for ns in _XLSX_NS),
                                  parents=tuple(ns + "sheetData" for ns in _XLSX_NS),
                                  roots=tuple(ns + "worksheet" for ns in _XLSX_NS)):
            ns = row.tag[:-3]
            if "r" in row.attrib:
                number = int(row.attrib["r"])
            else:
                first = next((cell.get("r") for cell in row.iterfind(ns + "c") if "r" in cell.attrib), None)
                number = _xlsx_position(first)[1] if first is not None else previous_row + 1
            if not 1 <= number <= 1048576:
                raise DocumentFileError("document_invalid")
            previous_row, column = number, 0
            for index, cell in enumerate(row.iterfind(ns + "c")):
                ref = cell.get("r")
                if ref is None:
                    column += 1
                    ref = f"{_xlsx_column(column)}{number}"
                else:
                    column, actual_row = _xlsx_position(ref)
                    if actual_row != number:
                        raise DocumentFileError("document_invalid")
                if column > 16384:
                    raise DocumentFileError("document_invalid")
                # Do not copy a large shared string into every cell of the row.
                value = _xlsx_value(cell, ns, shared)
                if index:
                    yield "\t"
                yield f"{ref}="
                yield value
            yield "\n"


def _odt_inline(paragraph, cancelled):
    stack = [(iter(paragraph), "")]
    yield paragraph.text or ""
    while stack:
        _checkpoint(cancelled)
        children, tail = stack[-1]
        node = next(children, None)
        if node is None:
            stack.pop()
            yield tail
        elif node.tag == _ODT_NS + "s":
            count = int(node.get(_ODT_NS + "c", "1"))
            if count < 1:
                raise DocumentFileError("document_invalid")
            if count > MAX_EXTRACTED_CHARS:
                raise DocumentFileError("document_xml_too_complex")
            yield " " * count
            yield node.tail or ""
        elif node.tag in {_ODT_NS + "tab", _ODT_NS + "line-break"}:
            yield "\t" if node.tag == _ODT_NS + "tab" else "\n"
            yield node.tail or ""
        else:
            yield node.text or ""
            stack.append((iter(node), node.tail or ""))


def _office_chunks(stream, suffix, *, whole, cancelled):
    from defusedxml.common import DefusedXmlException

    try:
        with zipfile.ZipFile(stream) as archive:
            parts = _OfficeParts(archive, whole=whole, cancelled=cancelled)
            if suffix == ".docx":
                sources = ["word/document.xml"] + sorted(name for name in parts.names
                    if re.fullmatch(r"word/(header\d+|footer\d+|footnotes|endnotes)\.xml", name))
                for name in sources:
                    paragraphs = (parts.xml(name).iter(_WORD_NS + "p") if whole else
                                  parts.elements(name, {"p"}, local=True))
                    for paragraph in paragraphs:
                        yield "".join(node.text or "" if node.tag.endswith("}t") else
                            "\t" if node.tag.endswith("}tab") else "\n" if node.tag.endswith(("}br", "}cr")) else ""
                            for node in paragraph.iter())
                        yield "\n"
            elif suffix == ".odt":
                for paragraph in parts.elements("content.xml", {_ODT_NS + "p", _ODT_NS + "h"}):
                    yield from _odt_inline(paragraph, cancelled)
                    yield "\n"
            else:
                ordered, shared = _office_order(parts, suffix)
                if suffix == ".xlsx":
                    yield from _xlsx_chunks(parts, ordered, shared)
                else:
                    for label, name in ordered:
                        yield f"[{label}]\n"
                        for paragraph in parts.elements(name, tuple(ns + "p" for ns in _DRAWING_NS)):
                            ns = paragraph.tag[:-1]
                            yield "".join(node.text or "" if node.tag == ns + "t" else
                                "\n" if node.tag == ns + "br" else "" for node in paragraph.iter())
                            yield "\n"
    except DocumentFileError:
        raise
    except DefusedXmlException:
        raise DocumentFileError("document_xml_unsafe") from None
    except (KeyError, ValueError, IndexError, OSError, EOFError, zipfile.BadZipFile, zlib.error, ET.ParseError, RuntimeError):
        raise DocumentFileError("document_invalid") from None


def _office_page(stream, suffix, offset, max_chars, cancelled):
    result, position, count = [], 0, 0
    with closing(_office_chunks(stream, suffix, whole=False, cancelled=cancelled)) as chunks:
        for value in chunks:
            end = position + len(value)
            if value and end > offset:
                selected = value[max(0, offset - position):offset + max_chars + 1 - position]
                result.append(selected)
                count += len(selected)
                if count > max_chars:
                    break
            position = end
    _checkpoint(cancelled)
    if offset > position and not result:
        raise DocumentFileError("offset_invalid")
    text = "".join(result)
    return {"text": text[:max_chars], "format": suffix[1:] + "-text",
        "offset": offset, "offset_unit": "extracted_characters",
        "next_offset": offset + max_chars if len(text) > max_chars else None,
        "contents_untrusted": True}


def decode_text(data, encoding="auto"):
    if encoding not in TEXT_ENCODINGS:
        raise DocumentFileError("encoding_unsupported")
    try:
        if encoding == "auto":
            encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            try:
                text = data.decode(encoding)
            except UnicodeError:
                encoding = "gb18030"
                text = data.decode(encoding)
        else:
            text = data.decode(encoding)
    except UnicodeError:
        raise DocumentFileError("encoding_invalid") from None
    if "\x00" in text or any(ord(c) < 32 and c not in "\t\r\n\f" for c in text):
        raise DocumentFileError("file_not_readable_text")
    return text, encoding


def text_page(text, *, offset=0, max_chars=16000):
    if type(offset) is not int or offset < 0 or type(max_chars) is not int or not 1 <= max_chars <= 32768:
        raise DocumentFileError("arguments_invalid")
    if offset > len(text):
        raise DocumentFileError("offset_invalid")
    end = min(len(text), offset + max_chars)
    return {"text": text[offset:end], "offset": offset,
        "next_offset": end if end < len(text) else None, "total_chars": len(text),
        "contents_untrusted": True}


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0
    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}: self.hidden += 1
        if not self.hidden and tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3"}: self.parts.append("\n")
    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden: self.hidden -= 1
    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def extract_document(data, suffix, *, encoding="auto", cancelled=lambda: False):
    _checkpoint(cancelled)
    suffix = suffix.lower()
    if suffix in {".doc", ".wps"}:
        stream = io.BytesIO(data)
        actual = _word_format(stream, suffix, encoding)
        if actual == "ole-word": return _legacy_word(stream, suffix, cancelled), "doc-text"
        suffix = actual
    if suffix in {".xls", ".ppt", ".rtf"}:
        raise _unsupported_legacy(suffix)
    if suffix == ".pdf":
        try:
            reader = _pdf_reader(io.BytesIO(data))
            if len(reader.pages) > 200: raise DocumentFileError("document_budget_exceeded")
            parts, count = [], 0
            for number, page in enumerate(reader.pages, 1):
                value = _pdf_page_text(page, 2 * 1024 * 1024, "document_budget_exceeded", cancelled)
                count += len(value)
                if count > MAX_EXTRACTED_CHARS: raise DocumentFileError("document_budget_exceeded")
                parts.append(f"[Page {number}]\n{value}")
            return "\n".join(parts), "pdf-text (no OCR)"
        except DocumentFileError:
            raise
        except Exception:
            raise DocumentFileError("document_invalid") from None
    if suffix not in {".docx", ".xlsx", ".pptx", ".odt"}:
        text, actual_encoding = decode_text(data, encoding)
        if suffix in {".html", ".htm"}:
            parser = _HTMLText(); parser.feed(text); parser.close()
            text = "".join(parser.parts)
        return text, actual_encoding
    count = 0
    with io.StringIO() as output, closing(_office_chunks(io.BytesIO(data), suffix,
            whole=True, cancelled=cancelled)) as chunks:
        for value in chunks:
            count += len(value)
            if count > MAX_EXTRACTED_CHARS + 1:
                raise DocumentFileError("document_budget_exceeded")
            output.write(value)
        _checkpoint(cancelled)
        return output.getvalue().removesuffix("\n"), suffix[1:] + "-text"
