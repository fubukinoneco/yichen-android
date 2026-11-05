"""Android-owned ordered content projection; local sources never enter the wire."""
from __future__ import annotations

from copy import deepcopy
import json
import re

from core.beichen_hub.contracts import (
    AttachmentLocatorKind, AttachmentMediaType, ResponseAttachmentItem,
    ResponseErrorItem, ResponseStatusItem, ResponseTextItem,
)

from .contracts import digest, fail


MIME_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
_HEX = re.compile(r"^[0-9a-f]+$")


def _visible(value, limit):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)):
        fail("media_content_invalid")


def validate_content(content, *, message=False):
    if (not isinstance(content, dict) or set(content) != {"version", "parts"}
            or type(content["version"]) is not int or content["version"] != 1
            or not isinstance(content["parts"], list) or not 1 <= len(content["parts"]) <= 40):
        fail("media_content_invalid")
    seen, images = set(), 0
    for part in content["parts"]:
        if not isinstance(part, dict) or part.get("kind") not in {"text", "attachment"}:
            fail("media_content_invalid")
        name = "text" if part["kind"] == "text" else "attachment"
        if (set(part) != {"kind", "part_id", name} or not isinstance(part["part_id"], str)
                or not 1 <= len(part["part_id"]) <= 128 or not part["part_id"].isascii()
                or any(char in " \t\n\r\v\f" for char in part["part_id"]) or part["part_id"] in seen):
            fail("media_content_invalid")
        seen.add(part["part_id"])
        if name == "text":
            if not isinstance(part["text"], str) or not part["text"]:
                fail("media_content_invalid")
            continue
        images += 1
        attachment = part["attachment"]
        if not isinstance(attachment, dict) or set(attachment) != {"media_ref", "display_name", "metadata"}:
            fail("media_content_invalid")
        _visible(attachment["display_name"], 255)
        ref = attachment["media_ref"]
        names = {"version", "media_id", "sha256", "byte_length", "mime_type", "width", "height", "animated"}
        if not isinstance(ref, dict) or set(ref) != names:
            fail("media_content_invalid")
        for key, length in (("media_id", 32), ("sha256", 64)):
            if not isinstance(ref[key], str) or len(ref[key]) != length or _HEX.fullmatch(ref[key]) is None:
                fail("media_content_invalid")
        if (type(ref["version"]) is not int or ref["version"] != 1
                or type(ref["byte_length"]) is not int or not 0 < ref["byte_length"] <= 32 * 1024 * 1024
                or ref["mime_type"] not in MIME_TYPES or type(ref["animated"]) is not bool
                or ref["animated"] and ref["mime_type"] == "image/jpeg"
                or any(type(ref[key]) is not int or not 0 < ref[key] <= 16_384 for key in ("width", "height"))
                or ref["width"] * ref["height"] > 64 * 1024 * 1024):
            fail("media_content_invalid")
        metadata = attachment["metadata"]
        if not isinstance(metadata, dict) or set(metadata) - {"meme", "sticker"} or {"meme", "sticker"} <= set(metadata):
            fail("media_content_invalid")
        if "sticker" in metadata:
            sticker = metadata["sticker"]
            if not isinstance(sticker, dict) or set(sticker) != {"id", "tags"}:
                fail("media_content_invalid")
            key, tags = sticker["id"], sticker["tags"]
            if (not isinstance(key, str) or not 1 <= len(key) <= 128 or not key.isascii()
                    or any(char in " \t\n\r\v\f" for char in key) or not isinstance(tags, list) or not 1 <= len(tags) <= 64):
                fail("media_content_invalid")
            for tag in tags:
                _visible(tag, 32)
                if tag.strip() != tag:
                    fail("media_content_invalid")
            if len(set(tags)) != len(tags):
                fail("media_content_invalid")
        if "meme" in metadata:
            meme = metadata["meme"]
            if not isinstance(meme, dict) or set(meme) != {"id", "category", "tags", "variant"}:
                fail("media_content_invalid")
            _visible(meme["id"], 128)
            _visible(meme["category"], 32)
            tags = meme["tags"]
            if not isinstance(tags, list) or len(tags) > 64 or meme["variant"] not in {"small", "original"}:
                fail("media_content_invalid")
            for tag in tags:
                _visible(tag, 32)
            if len(set(tags)) != len(tags):
                fail("media_content_invalid")
        if "sticker" in metadata or metadata.get("meme", {}).get("variant") == "small":
            edge, size = (320, 1024 * 1024) if ref["animated"] else (512, 512 * 1024)
            if max(ref["width"], ref["height"]) > edge or ref["byte_length"] > size:
                fail("media_content_invalid")
        if len(json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 16_000:
            fail("media_content_invalid")
    projection = legacy_body(content)
    if (images > 4 or not projection.strip()
            or len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 160_000):
        fail("media_content_invalid")
    if message and (len(projection.encode("utf-8")) > 16_000 or len(projection.encode("utf-16-le")) > 8_000):
        fail("media_content_invalid")
    return deepcopy(content)


def content_bundle(response, publication):
    """Project the original response in order, with deterministic retry identities."""
    parts, sources = [], []
    for index, item in enumerate(response.items):
        part_id = "part_" + digest(["pdi.external.part.v1", publication, index])[:32]
        if isinstance(item, ResponseTextItem):
            parts.append({"kind": "text", "part_id": part_id, "text": item.text})
        elif isinstance(item, ResponseStatusItem):
            continue
        elif isinstance(item, ResponseErrorItem):
            parts.append({"kind": "text", "part_id": part_id, "text": "Conversation failed"})
        elif isinstance(item, ResponseAttachmentItem):
            attachment = item.attachment
            metadata = attachment.metadata
            path = next((locator.value for locator in attachment.locators
                if locator.kind == AttachmentLocatorKind.LOCAL_PATH and not locator.temporary), None)
            if attachment.media_type != AttachmentMediaType.IMAGE or not isinstance(path, str) or not path:
                fail("media_source_invalid")
            ref = {"version": 1, "media_id": digest(["yichen.conversation.media.v1", publication,
                part_id, metadata.get("sha256")])[:32], "sha256": metadata.get("sha256"),
                "byte_length": attachment.size_bytes, "mime_type": attachment.mime_type,
                "width": metadata.get("width"), "height": metadata.get("height"), "animated": metadata.get("animated")}
            public = {"meme": deepcopy(metadata["meme"])} if "meme" in metadata else {}
            parts.append({"kind": "attachment", "part_id": part_id, "attachment": {
                "media_ref": ref, "display_name": attachment.filename or "image", "metadata": public}})
            sources.append({"media_ref": ref, "local_path": path})
        else:
            fail("outbound_payload_unsupported")
    return validate_content({"version": 1, "parts": parts}), sources


def has_media(response):
    return any(isinstance(item, ResponseAttachmentItem) for item in response.items)


def legacy_body(content):
    values = []
    for part in content["parts"]:
        if part["kind"] == "text":
            values.append(part["text"])
        else:
            attachment = part["attachment"]
            meme = attachment["metadata"].get("meme")
            sticker = attachment["metadata"].get("sticker")
            values.append("[\u8868\u60c5\u5305\uff1a" + meme["category"] + "\uff1b" + meme["id"] + "]" if meme else
                "[\u8868\u60c5\u5305\uff1a" + "\uff1b".join(sticker["tags"]) + "]" if sticker else
                "[\u56fe\u7247\uff1a" + attachment["display_name"] + "]")
    return "".join(values)
