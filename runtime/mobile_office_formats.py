"""Passive, bounded document bodies. No arbitrary byte stream or filesystem access."""
from __future__ import annotations

import json

from jsonschema import Draft202012Validator


OFFICE_MIMES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odt": "application/vnd.oasis.opendocument.text",
}
_NON_TEXT = tuple("." + suffix for suffix in (
    "pdf doc docx docm dot dotx dotm wps wpt rtf xls xlsx xlsm xlsb xlt xltx xltm et ett "
    "ppt pptx pptm pot potx potm pps ppsx ppsm dps dpt odt ott ods ots odp otp").split())


def requires_document_writer(path):
    return isinstance(path, str) and path.rsplit("/", 1)[-1].rstrip(" .").casefold().endswith(_NON_TEXT)


def _string(limit, minimum=1):
    return {"type": "string", "minLength": minimum, "maxLength": limit}


def _array(limit, items):
    return {"type": "array", "minItems": 1, "maxItems": limit, "items": items}


def _object(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


_CELL = {"type": ["string", "number", "boolean", "null"], "maxLength": 8192}
_PROSE = _object(title=_string(120), text=_string(20000))
_BODIES = {
    "pdf": _PROSE, "odt": _PROSE,
    "xlsx": _object(sheets=_array(16, _object(name=_string(31), rows=_array(2000, _array(128, _CELL))))),
    "pptx": _object(slides=_array(60, _object(title=_string(80), text=_string(1200, 0)))),
}
# One stable tool instead of changing the top-level tools list for each format.
# Enforce the exclusive body per suffix again at the native boundary.
OFFICE_FIELDS = {key: schema for body in _BODIES.values() for key, schema in body["properties"].items()}
_VALIDATORS = {fmt: Draft202012Validator(schema) for fmt, schema in _BODIES.items()}


def office_payload(filename, arguments):
    from mobile_document_files import DocumentFileError

    suffix = filename.rpartition(".")[2].casefold()
    if suffix not in _VALIDATORS or "." not in filename:
        raise DocumentFileError("office_format_required", known_no_effect=True)
    body = {key: value for key, value in arguments.items() if key != "path"}
    if not _VALIDATORS[suffix].is_valid(body):
        raise DocumentFileError("office_body_invalid", known_no_effect=True)
    if suffix == "xlsx" and sum(len(row) for sheet in body["sheets"] for row in sheet["rows"]) > 20000:
        raise DocumentFileError("export_too_large", known_no_effect=True)
    try:
        size = len(json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError, OverflowError):
        raise DocumentFileError("office_body_invalid", known_no_effect=True) from None
    if size > 256 * 1024:
        raise DocumentFileError("export_too_large", known_no_effect=True)
    return {"format": suffix, "content": body}
