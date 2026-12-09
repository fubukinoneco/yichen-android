"""Bounded ZIP and Huawei metadata reader for an already-authorized descriptor.

Huawei format interpretation adapted from Huawei Notes Exporter (MIT).
See the APK asset journal/licenses/Huawei-Notes-Exporter.txt.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import stat
import struct
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import PurePosixPath


MAX_PAGES = 500
_SOURCE_LIMIT = 64 * 1024 * 1024
_ARCHIVE_LIMIT = 128 * 1024 * 1024
_MEMBER_LIMIT = 24 * 1024 * 1024
_METADATA_MAX = 256 * 1024
_METADATA_TOTAL = 8 * 1024 * 1024
_MEMBER_COUNT = 4096
_END_RECORD = struct.Struct("<4s4H2LH")
_ZIP_ERRORS = (ValueError, OSError, EOFError, RuntimeError, NotImplementedError,
               zipfile.BadZipFile, struct.error, zlib.error)


class _Invalid(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise _Invalid(reason)


def _bounded_zip(stream):
    size = stream.seek(0, os.SEEK_END)
    _require(22 <= size <= _SOURCE_LIMIT, "bad_archive")
    tail_size = min(size, _END_RECORD.size + 0xffff)
    stream.seek(size - tail_size)
    tail = stream.read(tail_size)
    end = tail.rfind(b"PK\x05\x06")
    _require(end >= 0 and end + _END_RECORD.size <= len(tail), "bad_archive")
    _, disk, central_disk, entries_here, count, length, offset, comment = _END_RECORD.unpack_from(tail, end)
    trailer = tail[end + _END_RECORD.size + comment:]
    _require(end + _END_RECORD.size + comment <= len(tail) and len(trailer) <= 4096
             and disk == central_disk == 0 and entries_here == count
             and 0 < count <= _MEMBER_COUNT and length <= 1024 * 1024
             and offset + length == size - tail_size + end, "bad_archive")
    # zipfile honors a ZIP64 locator even in an otherwise small file. Do not
    # allow it to replace the bounded central-directory length checked above.
    if end >= 20:
        _require(tail[end - 20:end - 16] != b"PK\x06\x07", "bad_archive")
    else:
        stream.seek(size - tail_size + end - 20)
        _require(stream.read(4) != b"PK\x06\x07", "bad_archive")
    archive = zipfile.ZipFile(stream)
    try:
        members = archive.infolist()
        _require(len(members) == count, "bad_archive")
        seen = set()
        total = 0
        for item in members:
            name = item.orig_filename
            path = PurePosixPath(name)
            _require(name and len(name) <= 450 and not path.is_absolute() and ".." not in path.parts
                     and "\\" not in name and "\x00" not in name and name not in seen
                     and not (item.flag_bits & 1) and not stat.S_ISLNK(item.external_attr >> 16)
                     and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                     and item.header_offset < offset, "bad_archive")
            seen.add(name)
            total += item.file_size
            _require(item.file_size <= _MEMBER_LIMIT and total <= _ARCHIVE_LIMIT, "archive_limits_exceeded")
        if trailer:
            # Samsung Notes appends an end record outside the ZIP. The real
            # export has a different pair of 64-bit fields at offsets 72..87;
            # they are not interpreted or used to recognize document pages.
            _require("note.note" in seen and "end_tag.bin" in seen
                     and archive.getinfo("end_tag.bin").file_size == len(trailer), "bad_archive")
            tag = archive.read("end_tag.bin")
            if tag != trailer:
                _require(len(tag) == 148 and tag[:2] == b"\x92\x00"
                         and tag.endswith(b"Document for S-Pen SDK")
                         and tag[:72] == trailer[:72] and tag[88:] == trailer[88:], "bad_archive")
        return archive, seen
    except BaseException:
        archive.close()
        raise


def _json(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def _object_list(value):
    _require(value is None or isinstance(value, list), "huawei_invalid_metadata")
    _require(not value or len(value) <= 256, "huawei_metadata_limits")
    return value or ()


def _number(value, lo, hi):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise _Invalid("huawei_invalid_metadata") from exc
    _require(math.isfinite(result) and lo <= result <= hi, "huawei_invalid_metadata")
    return result


def _integer(value, lo, hi):
    result = _number(value, lo, hi)
    _require(result == int(result), "huawei_invalid_metadata")
    return int(result)


def _member(path):
    _require(isinstance(path, str) and bool(path), "huawei_missing_attachment")
    name = PurePosixPath(path).name
    _require(name not in ("", "..", ".") and "\\" not in name, "huawei_missing_attachment")
    return "files/" + name


class _NoteText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.size = None
        self.color = None
        self.paragraphs = 0

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "note" and not data:
            return
        if tag == "element" and set(data) <= {"type"} and data.get("type", "TEXT") == "TEXT":
            if self.paragraphs:
                self.parts.append("\n")
            self.paragraphs += 1
        elif tag == "br" and not data:
            self.parts.append("\n")
        elif tag == "hw_font" and set(data) == {"size"}:
            size = _number(data["size"], 0.01, 100)
            _require(self.size is None or self.size == size, "huawei_unsupported_text_style")
            self.size = size
        elif tag == "font" and set(data) == {"color"}:
            color = data["color"] or ""
            try:
                _require(color.startswith("#") and len(color) in (7, 9), "huawei_unsupported_text_style")
                value = int(color[1:], 16)
            except ValueError as exc:
                raise _Invalid("huawei_unsupported_text_style") from exc
            if len(color) == 7:
                value |= 0xff000000
            _require(self.color is None or self.color == value, "huawei_unsupported_text_style")
            self.color = value
        else:
            raise _Invalid("huawei_unsupported_text_style")

    def handle_data(self, data):
        self.parts.append(data)

    def handle_decl(self, decl):
        raise _Invalid("huawei_unsupported_text_style")

    def handle_pi(self, data):
        raise _Invalid("huawei_unsupported_text_style")


class _Unreadable:
    def __init__(self, code):
        self.code = code

    def manifest_json(self):
        return _json({"error": self.code})

    def close(self):
        pass


class _JournalArchive:
    def __init__(self, stream, archive, names):
        self.stream = stream
        self.archive = archive
        self.names = names
        self.metadata_left = _METADATA_TOTAL

    def close(self):
        try:
            self.archive.close()
        finally:
            self.stream.close()

    def read_member(self, name, limit):
        info = self.archive.getinfo(name)
        _require(not info.is_dir() and 0 < info.file_size <= min(limit, _MEMBER_LIMIT), "archive_limits_exceeded")
        with self.archive.open(info) as source:
            value = source.read(info.file_size + 1)
        _require(len(value) == info.file_size, "bad_archive")
        return value

    def _read_prefix(self, name, length):
        with self.archive.open(name) as source:
            return source.read(length)

    def _metadata(self, member, key):
        limit = min(self.metadata_left, _METADATA_MAX)
        _require(limit > 0, "huawei_metadata_limits")
        with self.archive.open(member) as source, gzip.GzipFile(fileobj=source) as compressed:
            raw = compressed.read(limit + 1)
        _require(len(raw) <= limit, "huawei_metadata_limits")
        self.metadata_left -= len(raw)
        value = json.loads(raw.decode("utf-8"))
        _require(isinstance(value, dict) and isinstance(value.get(key), dict), "huawei_invalid_metadata")
        return value[key]

    def manifest_json(self):
        try:
            huawei = sorted(n for n in self.names if "/" not in n and n.endswith(".jhinote")
                            and n != "custom_md.jhinote")
            samsung = "note.note" in self.names and any(n.endswith(".page") for n in self.names)
            _require(not (huawei and samsung), "unsupported_format")
            if huawei:
                _require(len(huawei) == 1, "huawei_ambiguous_note")
                return _json(self._huawei_manifest(huawei[0]))
            if samsung:
                return _json({"kind": "samsung"})
            return _json({"error": "unsupported_format"})
        except _Invalid as exc:
            return _json({"error": str(exc)})
        except _ZIP_ERRORS:
            return _json({"error": "bad_archive"})

    def _huawei_manifest(self, note_member):
        note = self._metadata(note_member, "customNoteContent")
        ratio = _number(note.get("pageRatio", 0.706), 0.01, 100)
        _require(not note.get("hasCover"), "huawei_unsupported_cover")
        _require(note.get("noteType", 100) == 100, "huawei_unsupported_note_type")
        pdf, pdf_id = None, None
        for attachment in _object_list(note.get("attachment")):
            _require(isinstance(attachment, dict), "huawei_invalid_metadata")
            if not attachment.get("isDelete") and str(attachment.get("attachType")) == "3":
                _require(pdf is None, "huawei_ambiguous_pdf")
                pdf = _member(attachment.get("filePath"))
                _require(pdf in self.names and self._read_prefix(pdf, 5) == b"%PDF-", "huawei_missing_pdf")
                pdf_id = attachment.get("id")
        if pdf is None:
            candidates = [name for name in self.names if name.startswith("files/") and name.lower().endswith(".pdf")
                          and self._read_prefix(name, 5) == b"%PDF-"]
            _require(len(candidates) <= 1, "huawei_ambiguous_pdf")
            if candidates:
                pdf = candidates[0]
        records, explicit = {}, False
        for member in sorted(n for n in self.names if n.startswith("pages/") and n.endswith(".jhinote")):
            payload = self._metadata(member, "customNotePageContent")
            number = _integer(payload.get("pageNumber"), 1, MAX_PAGES)
            _require(number not in records, "huawei_duplicate_page")
            explicit = explicit or bool(payload.get("bkgAttachmentId"))
            try:
                page = self._huawei_page(note, payload, number, ratio, pdf_id)
            except _Invalid as exc:
                page = {"number": number, "ratio": ratio, "width": 1000, "limitation": str(exc)}
            records[number] = page
        _require(records or pdf, "huawei_missing_page")
        return {"kind": "huawei", "pdf": pdf, "ratio": ratio, "explicit": explicit,
                "pages": [records[number] for number in sorted(records)]}

    def _huawei_page(self, note, payload, number, default_ratio, pdf_id):
        _require(not payload.get("isDelete"), "huawei_missing_page")
        _require(payload.get("pageType", 1) == 1, "huawei_unsupported_page_type")
        ratio = _number(payload.get("pageRatio", default_ratio), 0.01, 100)
        paper = payload.get("background", note.get("background")) or "base1"
        _require(isinstance(paper, str) and len(paper) < 64, "huawei_invalid_metadata")
        color = _integer(payload.get("pageColor", note.get("pageColor", -1)), -(1 << 31), (1 << 32) - 1)
        bg_id = payload.get("bkgAttachmentId")
        pdf_index = None
        if bg_id:
            _require(pdf_id and bg_id == pdf_id, "huawei_unbound_pdf")
            pdf_index = _integer(payload.get("bkgAttachmentIndex"), 0, MAX_PAGES - 1)
        ink, width = None, 1000
        for attachment in _object_list(payload.get("attachment")):
            _require(isinstance(attachment, dict), "huawei_invalid_metadata")
            if attachment.get("isDelete"):
                continue
            name = _member(attachment.get("filePath"))
            if name.endswith(".bin"):
                _require(ink is None and name in self.names, "huawei_missing_ink")
                prefix = self._read_prefix(name, 0x88)
                _require(len(prefix) == 0x88 and prefix.startswith(b"PENCILENGINE")
                         and struct.unpack_from(">I", prefix, 0x10)[0] in (0x10000, 0x10001),
                         "huawei_unsupported_ink")
                width = struct.unpack_from(">I", prefix, 0x80)[0]
                _require(1 <= width <= 100_000, "huawei_unsupported_ink")
                ink = name
            elif str(attachment.get("attachType")) == "0":
                raise _Invalid("huawei_missing_ink")
        elements = []
        for raw in _object_list(payload.get("pageElement")):
            _require(isinstance(raw, dict), "huawei_invalid_metadata")
            if raw.get("isDelete"):
                continue
            x, y = (_number(raw.get(key, 0), -10, 10) for key in ("positionX", "positionY"))
            w, h = (_number(raw.get(key, 0), 0, 10) for key in ("width", "height"))
            scale = _number(raw.get("scale", 1), 0.001, 10)
            angle = _number(raw.get("angle", 0), -100, 100)
            z = _number(raw.get("positionZ", 0), -1e15, 1e15)
            _require(w > 0 and h > 0, "huawei_invalid_metadata")
            e = {"x": x - w * (scale - 1) / 2, "y": y - h * (scale - 1) / 2,
                 "w": w * scale, "h": h * scale, "angle": angle}
            kind = _integer(raw.get("elementType"), 0, 1000)
            if kind == 0:
                parser = _NoteText()
                html = raw.get("html")
                if html:
                    _require(isinstance(html, str), "huawei_unsupported_text_style")
                    parser.feed(html)
                    parser.close()
                text = "".join(parser.parts) or raw.get("contentText", "")
                _require(isinstance(text, str) and len(text) <= 16_000, "huawei_metadata_limits")
                e.update(kind="text", text=text, size=parser.size or 8, color=parser.color or 0xff000000)
            elif kind == 1:
                image = _member(raw.get("filePath"))
                _require(image in self.names, "huawei_missing_picture")
                prefix = self._read_prefix(image, 8)
                _require(prefix.startswith(b"\xff\xd8\xff") or prefix == b"\x89PNG\r\n\x1a\n",
                         "huawei_unsupported_picture")
                e.update(kind="image", member=image)
            else:
                raise _Invalid("huawei_unsupported_layer")
            elements.append((z, e))
        elements.sort(key=lambda e: e[0])
        return {"number": number, "ratio": ratio, "paper": paper, "color": color, "width": width,
                "ink": ink, "pdfIndex": pdf_index, "elements": [e for _, e in elements]}


def open_fd(descriptor):
    # The retained original and this dup have one seek position. Only the
    # current synchronous rendering operation is allowed to consume them.
    stream = os.fdopen(os.dup(descriptor), "rb", buffering=0)
    try:
        archive, names = _bounded_zip(stream)
    except _ZIP_ERRORS as exc:
        stream.close()
        return _Unreadable(str(exc) if isinstance(exc, _Invalid) else "bad_archive")
    return _JournalArchive(stream, archive, names)
