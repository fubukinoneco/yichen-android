"""Bounded local document-to-text readers. No macros, links or embedded code run."""
from html.parser import HTMLParser
import io
import codecs
from pathlib import PurePosixPath
import re
import zipfile
import xml.etree.ElementTree as ET

from mobile_document_files import DocumentFileError

MAX_PART_BYTES = 8 * 1024 * 1024
MAX_EXTRACTED_CHARS = 8 * 1024 * 1024
TEXT_ENCODINGS = {"auto", "utf-8", "utf-8-sig", "utf-16", "gb18030", "gbk"}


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
        from pypdf import PdfReader
        try:
            reader = PdfReader(stream)
            if reader.is_encrypted: raise DocumentFileError("document_password_required")
            total = len(reader.pages)
            if page > total: raise DocumentFileError("page_invalid")
            selected = reader.pages[page - 1]
            # Protect extraction of one pathological page, not a large source file.
            contents = selected.get_contents()
            if contents is not None and len(contents.get_data()) > 8 * 1024 * 1024:
                raise DocumentFileError("pdf_page_too_complex")
            text = selected.extract_text() or ""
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


def _office_page(stream, suffix, offset, max_chars, cancelled):
    from defusedxml.ElementTree import iterparse
    from defusedxml.common import DefusedXmlException
    try:
        with zipfile.ZipFile(stream) as archive:
            infos = archive.infolist()
            names = {i.filename for i in infos}
            if len(names) != len(infos) or len(names) > 50000:
                raise DocumentFileError("document_invalid")
            def elements(name, local_tag):
                local_tags = (local_tag,) if isinstance(local_tag, str) else local_tag
                info = archive.getinfo(name)
                if info.flag_bits & 1 or info.file_size > 256 * 1024 * 1024:
                    raise DocumentFileError("document_xml_too_complex")
                with archive.open(info) as source:
                    stack = []
                    for index, (event, element) in enumerate(iterparse(source, events=("start", "end"), forbid_dtd=True)):
                        if index % 1024 == 0 and cancelled(): raise DocumentFileError("cancelled")
                        if event == "start":
                            stack.append(element)
                            continue
                        if element.tag.rsplit("}", 1)[-1] in local_tags:
                            yield element
                            if len(stack) > 1: stack[-2].remove(element)
                            element.clear()
                        stack.pop()
            def pieces():
                if suffix == ".docx":
                    sources = ["word/document.xml"] + sorted(n for n in names if re.fullmatch(r"word/(header\d+|footer\d+|footnotes|endnotes)\.xml", n))
                    for name in sources:
                        for paragraph in elements(name, "p"):
                            yield "".join(n.text or "" if n.tag.endswith("}t") else "\t" if n.tag.endswith("}tab") else "\n" if n.tag.endswith(("}br", "}cr")) else "" for n in paragraph.iter()) + "\n"
                elif suffix == ".pptx":
                    sources = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.search(r"slide(\d+)", n).group(1)))
                    if not sources: raise DocumentFileError("document_invalid")
                    for name in sources:
                        yield f"[{PurePosixPath(name).stem}]\n"
                        for paragraph in elements(name, "p"):
                            yield "".join(n.text or "" for n in paragraph.iter() if n.tag.endswith("}t")) + "\n"
                elif suffix == ".xlsx":
                    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                    shared, chars = [], 0
                    if "xl/sharedStrings.xml" in names:
                        for item in elements("xl/sharedStrings.xml", "si"):
                            value = "".join(n.text or "" for n in item.iter(ns + "t"))
                            chars += len(value)
                            if chars > 8 * 1024 * 1024 or len(shared) >= 200000:
                                raise DocumentFileError("xlsx_shared_strings_too_complex")
                            shared.append(value)
                    sources = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.search(r"sheet(\d+)", n).group(1)))
                    if not sources: raise DocumentFileError("document_invalid")
                    for name in sources:
                        yield f"[{PurePosixPath(name).stem}]\n"
                        for row in elements(name, "row"):
                            values = []
                            for cell in row.iter(ns + "c"):
                                value = cell.findtext(ns + "v", "")
                                if cell.get("t") == "s": value = _xlsx_shared_string(shared, value)
                                elif cell.get("t") == "inlineStr": value = "".join(n.text or "" for n in cell.iter(ns + "t"))
                                values.append(f"{cell.get('r', '')}={value}")
                            yield "\t".join(values) + "\n"
                else:
                    for paragraph in elements("content.xml", ("p", "h")):
                        yield "".join(paragraph.itertext()) + "\n"
            result, position, count = [], 0, 0
            for value in pieces():
                end = position + len(value)
                if end > offset:
                    selected = value[max(0, offset - position):offset + max_chars + 1 - position]
                    result.append(selected); count += len(selected)
                    if count > max_chars: break
                position = end
            if offset > position and not result: raise DocumentFileError("offset_invalid")
            text = "".join(result)
            return {"text": text[:max_chars], "format": suffix[1:] + "-text",
                "offset": offset, "offset_unit": "extracted_characters",
                "next_offset": offset + max_chars if len(text) > max_chars else None,
                "contents_untrusted": True}
    except DocumentFileError: raise
    except DefusedXmlException: raise DocumentFileError("document_xml_unsafe") from None
    except (KeyError, ValueError, IndexError, OSError, zipfile.BadZipFile, ET.ParseError, RuntimeError):
        raise DocumentFileError("document_invalid") from None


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
    def checkpoint():
        if cancelled(): raise DocumentFileError("cancelled")
    checkpoint()
    suffix = suffix.lower()
    if suffix in {".doc", ".wps"}:
        stream = io.BytesIO(data)
        actual = _word_format(stream, suffix, encoding)
        if actual == "ole-word": return _legacy_word(stream, suffix, cancelled), "doc-text"
        suffix = actual
    if suffix in {".xls", ".ppt", ".rtf"}:
        raise _unsupported_legacy(suffix)
    if suffix == ".pdf":
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted: raise DocumentFileError("document_password_required")
            if len(reader.pages) > 200: raise DocumentFileError("document_budget_exceeded")
            parts, count = [], 0
            for number, page in enumerate(reader.pages, 1):
                checkpoint()
                content = page.get_contents()
                if content is not None and len(content.get_data()) > 2 * 1024 * 1024:
                    raise DocumentFileError("document_budget_exceeded")
                value = page.extract_text() or ""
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
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 512 or len({item.filename for item in entries}) != len(entries):
                raise DocumentFileError("document_budget_exceeded")
            names = {item.filename for item in entries}
            used = 0
            def xml(name):
                nonlocal used
                checkpoint()
                info = archive.getinfo(name)
                used += info.file_size
                if info.flag_bits & 1 or info.file_size > MAX_PART_BYTES or used > 32 * 1024 * 1024:
                    raise DocumentFileError("document_budget_exceeded")
                with archive.open(info) as stream:
                    value = stream.read(MAX_PART_BYTES + 1)
                if len(value) > MAX_PART_BYTES: raise DocumentFileError("document_budget_exceeded")
                # Reject declarations even in UTF-16; never resolve document entities.
                scan = value.replace(b"\x00", b"").upper()
                if b"<!DOCTYPE" in scan or b"<!ENTITY" in scan:
                    raise DocumentFileError("document_xml_unsafe")
                return ET.fromstring(value)
            parts = []
            if suffix == ".docx":
                sources = ["word/document.xml"] + sorted(name for name in names
                    if re.fullmatch(r"word/(header\d+|footer\d+|footnotes|endnotes)\.xml", name))
                for name in sources:
                    for paragraph in xml(name).iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
                        parts.append("".join(node.text or "" if node.tag.endswith("}t") else
                            "\t" if node.tag.endswith("}tab") else "\n" if node.tag.endswith(("}br", "}cr")) else ""
                            for node in paragraph.iter()))
            elif suffix == ".pptx":
                sources = sorted((name for name in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
                    key=lambda name: int(re.search(r"slide(\d+)", name).group(1)))
                if not sources: raise DocumentFileError("document_invalid")
                for name in sources:
                    parts.append(f"[{PurePosixPath(name).stem}]")
                    parts.extend("".join(node.text or "" for node in p.iter() if node.tag.endswith("}t"))
                        for p in xml(name).iter("{http://schemas.openxmlformats.org/drawingml/2006/main}p"))
            elif suffix == ".xlsx":
                namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                shared = ["".join(n.text or "" for n in item.iter(namespace + "t"))
                    for item in xml("xl/sharedStrings.xml").iter(namespace + "si")] if "xl/sharedStrings.xml" in names else []
                sources = sorted((name for name in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)),
                    key=lambda name: int(re.search(r"sheet(\d+)", name).group(1)))
                if not sources: raise DocumentFileError("document_invalid")
                for name in sources:
                    parts.append(f"[{PurePosixPath(name).stem}]")
                    for row in xml(name).iter(namespace + "row"):
                        cells = []
                        for cell in row.iter(namespace + "c"):
                            value = cell.findtext(namespace + "v", "")
                            if cell.get("t") == "s": value = _xlsx_shared_string(shared, value)
                            elif cell.get("t") == "inlineStr": value = "".join(n.text or "" for n in cell.iter(namespace + "t"))
                            cells.append(f"{cell.get('r', '')}={value}")
                        parts.append("\t".join(cells))
            else:
                namespace = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
                parts.extend("".join(p.itertext()) for p in xml("content.xml").iter()
                    if p.tag in {namespace + "p", namespace + "h"})
            result = "\n".join(parts)
            if len(result) > MAX_EXTRACTED_CHARS: raise DocumentFileError("document_budget_exceeded")
            return result, suffix[1:] + "-text"
    except DocumentFileError:
        raise
    except (KeyError, ValueError, IndexError, OSError, zipfile.BadZipFile, ET.ParseError, RuntimeError):
        raise DocumentFileError("document_invalid") from None
