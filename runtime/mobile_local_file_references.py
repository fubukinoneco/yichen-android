"""Native-issued file references, separate from copied uploads and model attachments."""
from dataclasses import dataclass
import json
import re


KIND = "android_local_reference"
_CODE = "android.local_reference."
_FIELDS = {"kind", "attachment_id", "resource_ref", "filename", "mime_type", "media_type",
    "size_bytes", "contents_included"}
_HINT_FIELDS = (_FIELDS - {"kind"}) | {"storage"}
_PREVIEWS = {"filename_truncated", "mime_type_truncated"}
_INVALID = "mobile.attachments.native_result_invalid"
_BINDING_INVALID = "mobile.attachments.reference_binding_invalid"
NOTE_ARCHIVE_FORMATS = frozenset({"sdocx", "hinote"})


def _reference_fields(attachment_id, resource_ref, media_type, size_bytes):
    return (isinstance(attachment_id, str) and re.fullmatch(r"att_[0-9a-f]{32}", attachment_id) is not None
        and resource_ref == "android-resource-" + attachment_id[4:]
        and isinstance(media_type, str) and media_type in {"file", "image", "audio", "video"}
        and (size_bytes is None or type(size_bytes) is int and 0 <= size_bytes <= 2**63 - 1))


@dataclass(frozen=True, slots=True)
class AndroidLocalFileReference:
    attachment_id: str
    resource_ref: str
    filename: str
    mime_type: str
    media_type: str
    size_bytes: int | None

    def __post_init__(self):
        if (not _reference_fields(self.attachment_id, self.resource_ref, self.media_type, self.size_bytes)
                or not isinstance(self.filename, str) or not 1 <= len(self.filename) <= 160
                or any(ord(char) < 32 or ord(char) == 127 or 0xd800 <= ord(char) <= 0xdfff
                    or char in "/\\" for char in self.filename)
                or not isinstance(self.mime_type, str) or len(self.mime_type) > 255
                or re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", self.mime_type) is None):
            raise ValueError(_INVALID)

    @classmethod
    def from_native(cls, value):
        if (not isinstance(value, dict) or set(value) != _FIELDS
                or value["kind"] != KIND or value["contents_included"] is not False):
            raise ValueError(_INVALID)
        return cls(**{key: value[key] for key in _FIELDS - {"kind", "contents_included"}})


def local_reference_hint(reference):
    if not isinstance(reference, AndroidLocalFileReference):
        raise ValueError(_INVALID)
    description = {"attachment_id": reference.attachment_id, "storage": KIND,
        "resource_ref": reference.resource_ref, "filename": reference.filename,
        "mime_type": reference.mime_type, "media_type": reference.media_type,
        "size_bytes": reference.size_bytes, "contents_included": False}
    _, dot, extension = reference.filename.lower().rpartition(".")
    if dot and extension in NOTE_ARCHIVE_FORMATS:
        description["note_format"] = extension
    for key, limit in (("filename", 96), ("mime_type", 64)):
        value = description[key].encode("utf-8")
        description[key] = value[:limit].decode("utf-8", errors="ignore")
        if len(value) > limit:
            description[key + "_truncated"] = True
    message = json.dumps(description, ensure_ascii=False, separators=(",", ":"))
    while len(message.encode("utf-8")) > 512:
        key = max(("filename", "mime_type"), key=lambda field: len(description[field].encode("utf-8")))
        if not description[key]:
            raise ValueError(_INVALID)
        description[key] = description[key][:-1]
        description[key + "_truncated"] = True
        message = json.dumps(description, ensure_ascii=False, separators=(",", ":"))
    return _CODE + reference.attachment_id, message


def native_local_reference_hints(event):
    """Read only connector-owned preprocessing parts, never attachment-looking user prose."""
    if event.source.adapter != "native_frontend" or event.source.instance_id != "native-default":
        return ()
    standard = event.metadata.get("standard_information", {})
    if not isinstance(standard, dict) or standard.get("connector_id") != "native.interaction.main":
        return ()
    parts = standard.get("payload_parts", [])
    if not isinstance(parts, list):
        return ()
    references = []
    for part in parts:
        metadata = part.get("metadata") if isinstance(part, dict) else None
        if (not isinstance(metadata, dict) or metadata.get("source") != "native_media_preprocessing"
                or part.get("part_type") != "system_hint" or not isinstance(metadata.get("code"), str)
                or not metadata["code"].startswith(_CODE)):
            continue
        content = part.get("content")
        if not isinstance(content, str) or len(content.encode("utf-8")) > 512:
            raise ValueError(_INVALID)
        try:
            value = json.loads(content)
        except ValueError:
            raise ValueError(_INVALID) from None
        if (not isinstance(value, dict) or not _HINT_FIELDS <= set(value)
                or set(value) - _HINT_FIELDS - _PREVIEWS - {"note_format"}
                or value["storage"] != KIND or value["contents_included"] is not False
                or metadata["code"] != _CODE + str(value["attachment_id"])
                or not _reference_fields(value["attachment_id"], value["resource_ref"], value["media_type"], value["size_bytes"])
                or any(not isinstance(value[key], str) for key in ("filename", "mime_type"))
                or any(value[key] is not True for key in _PREVIEWS & set(value))
                or "note_format" in value and (not isinstance(value["note_format"], str)
                    or value["note_format"] not in NOTE_ARCHIVE_FORMATS
                    or not value.get("filename_truncated")
                        and not value["filename"].lower().endswith("." + value["note_format"]))):
            raise ValueError(_INVALID)
        references.append(value)
    if len(references) > 8 or len({value["resource_ref"] for value in references}) != len(references):
        raise ValueError(_INVALID)
    return tuple(references)


def native_local_references(event):
    return tuple(value["resource_ref"] for value in native_local_reference_hints(event))


def reference_acceptance(owner, event, references):
    """Bind the real registered Run synchronously before Core can enqueue it."""
    host = getattr(owner, "formal_host", None)
    scope = getattr(host, "scope", None)
    port = getattr(getattr(owner, "device_read_port", None), "documents_port", None)
    bind = getattr(port, "bindLocalFileReferencesJson", None)
    session = getattr(scope, "auth_session_id", None)
    generation = getattr(scope, "auth_generation", None)
    conversation = event.session.session_id
    if (not callable(bind) or not isinstance(session, str) or not session or type(generation) is not int or generation <= 0
            or not isinstance(conversation, str) or not 1 <= len(conversation) <= 128):
        raise ValueError(_BINDING_INVALID)
    payload = json.dumps(references, separators=(",", ":"))

    def accepted(result):
        if (result.accepted is not True or not result.run_id or host.scope != scope
                or not 1 <= len(str(result.run_id)) <= 256):
            raise ValueError(_BINDING_INVALID)
        try:
            raw = str(bind(session, generation, str(result.run_id), conversation, payload))
            response = json.loads(raw) if len(raw.encode("utf-8")) <= 2048 else None
        except Exception:
            raise ValueError(_BINDING_INVALID) from None
        if not isinstance(response, dict) or response.get("ok") is not True:
            code = response.get("error_code") if isinstance(response, dict) else None
            raise ValueError(code if isinstance(code, str) and re.fullmatch(r"mobile\.attachments\.[a-z_]{1,80}", code)
                else _BINDING_INVALID)

    return accepted
