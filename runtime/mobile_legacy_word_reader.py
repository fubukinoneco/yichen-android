"""Main-story text from Word 97-2003 OLE files, including compatible WPS files.

OLE storage is handled by olefile. Text locations follow MS-DOC 2.4.1,
2.5.15 and 2.9.73; no formatting, macros or embedded objects are evaluated.
"""
import struct

import olefile

from mobile_document_files import DocumentFileError


_COMPRESSED = dict(zip(
    (0x82, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A, 0x8B, 0x8C,
     0x91, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9A, 0x9B, 0x9C, 0x9F),
    map(ord, "\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039\u0152"
        "\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\u0161\u203a\u0153\u0178")))
_BREAKS = {"\r": "\n", "\x07": "\t", "\x0b": "\n", "\x0c": "\n", "\x1e": "-"}


def _u16(data, offset):
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def _body_text(text, cancelled):
    result, fields, hidden = [], [], 0
    for index, char in enumerate(text):
        if index % 4096 == 0 and cancelled():
            raise DocumentFileError("cancelled")
        # Keep saved field results, not field instructions or external links.
        if char == "\x13":
            if len(fields) >= 64: raise DocumentFileError("document_invalid")
            fields.append(False); hidden += 1
        elif char == "\x14" and fields and not fields[-1]:
            fields[-1] = True; hidden -= 1
        elif char == "\x15" and fields:
            if not fields.pop(): hidden -= 1
        elif not hidden:
            char = _BREAKS.get(char, char)
            if char in "\t\n" or ord(char) >= 32:
                result.append(char)
    if fields: raise DocumentFileError("document_invalid")
    return "".join(result)


def read_legacy_word(stream, *, max_part_bytes, max_chars, cancelled):
    if cancelled(): raise DocumentFileError("cancelled")
    stream.seek(0)
    try:
        with olefile.OleFileIO(stream) as archive:
            if archive.exists("EncryptedPackage"):
                raise DocumentFileError("document_password_required")
            if not archive.exists("WordDocument"):
                raise DocumentFileError("legacy_format_unsupported")
            if archive.get_size("WordDocument") > max_part_bytes:
                raise DocumentFileError("document_budget_exceeded")
            word = archive.openstream("WordDocument").read()
            if len(word) < 32: raise DocumentFileError("document_invalid")
            if _u16(word, 0) != 0xA5EC or _u16(word, 2) not in {0xC1, 0xD9, 0x101, 0x10C, 0x112}:
                raise DocumentFileError("legacy_format_unsupported")
            flags = _u16(word, 10)
            if flags & 0x100: raise DocumentFileError("document_password_required")
            # These fixed-sized FIB sections precede the common FibRgFcLcb97.
            if len(word) < 0x1AA or _u16(word, 32) != 14 or _u16(word, 62) != 22:
                raise DocumentFileError("document_invalid")
            count = _u16(word, 0x98)
            fib_end = 0x9A + count * 8
            if count < 34 or fib_end + 2 > len(word):
                raise DocumentFileError("document_invalid")
            fib_end += 2 + _u16(word, fib_end) * 2
            main_chars = _u32(word, 0x4C)
            if main_chars > max_chars: raise DocumentFileError("document_budget_exceeded")
            table_name = "1Table" if flags & 0x200 else "0Table"
            if not archive.exists(table_name): raise DocumentFileError("document_invalid")
            if archive.get_size(table_name) > max_part_bytes:
                raise DocumentFileError("document_budget_exceeded")
            table = archive.openstream(table_name).read()
        if cancelled(): raise DocumentFileError("cancelled")
        start, length = _u32(word, 0x1A2), _u32(word, 0x1A6)
        if length < 5 or start + length > len(table): raise DocumentFileError("document_invalid")
        clx, position = table[start:start + length], 0
        while position < len(clx) and clx[position] == 1:
            position += 3 + _u16(clx, position + 1)
        if position + 5 > len(clx) or clx[position] != 2:
            raise DocumentFileError("document_invalid")
        size = _u32(clx, position + 1)
        if size < 4 or (size - 4) % 12 or position + 5 + size != len(clx):
            raise DocumentFileError("document_invalid")
        plc = clx[position + 5:]
        pieces = (size - 4) // 12
        cps = [_u32(plc, i * 4) for i in range(pieces + 1)]
        if cps[0] != 0 or cps[-1] < main_chars or any(a > b for a, b in zip(cps, cps[1:])):
            raise DocumentFileError("document_invalid")
        parts = []
        for index in range(pieces):
            if index % 64 == 0 and cancelled(): raise DocumentFileError("cancelled")
            if cps[index] >= main_chars: break
            units = min(cps[index + 1], main_chars) - cps[index]
            if not units: continue
            encoded = _u32(plc, 4 * (pieces + 1) + 8 * index + 2)
            compressed, offset = bool(encoded & 0x40000000), encoded & 0x3FFFFFFF
            if compressed:
                if offset % 2: raise DocumentFileError("document_invalid")
                offset //= 2
            size = units if compressed else units * 2
            if offset < fib_end or offset + size > len(word): raise DocumentFileError("document_invalid")
            raw = word[offset:offset + size]
            parts.append(raw.decode("latin-1").translate(_COMPRESSED).encode("utf-16-le") if compressed else raw)
        # Decode after joining so a surrogate pair may cross a piece boundary.
        return _body_text(b"".join(parts).decode("utf-16-le"), cancelled)
    except DocumentFileError:
        raise
    except (OSError, ValueError, IndexError, struct.error, UnicodeError):
        raise DocumentFileError("document_invalid") from None
