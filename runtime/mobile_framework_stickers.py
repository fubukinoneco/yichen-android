"""The framework's Human sticker library, independent of Beichen and AI tools."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from uuid import uuid4

from mobile_image_store import NativeImageStore, image_library_mutation
from mobile_meme_images import prepare_image


_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/bmp": "bmp"}


class StickerLibraryError(ValueError):
    def __init__(self, code, *, outcome_unknown=False):
        self.code, self.outcome_unknown = code, bool(outcome_unknown)
        super().__init__(code)


class NativeStickerStore(NativeImageStore):
    def __init__(self, port, session, generation):
        super().__init__(port, session, generation, method="frameworkStickerCallJson",
            prefix="sticker.storage.", error_type=StickerLibraryError)


def meaning_tags(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 64:
        raise StickerLibraryError("tags_required")
    result = []
    for value in values:
        if not isinstance(value, str):
            raise StickerLibraryError("tags_invalid")
        value = value.strip()
        if not 1 <= len(value) <= 32 or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
            raise StickerLibraryError("tags_invalid")
        if value not in result:
            result.append(value)
    return result


class FrameworkStickerLibrary:
    def __init__(self, store):
        self.store = store
        self._lock = threading.RLock()
        self._catalog, self._sha256 = None, None

    def _load(self, refresh=False):
        if self._catalog is None or refresh:
            self._catalog = None
            state = self.store.status()
            if state.get("state") not in {"ready", "write_authorization_required"}:
                raise StickerLibraryError(state.get("state", "authorization_required"))
            raw, digest = self.store.read("catalog.json")
            try:
                value = {"schema_version": 1, "revision": 0, "items": []} if raw is None else json.loads(raw)
                if (not isinstance(value, dict) or set(value) != {"schema_version", "revision", "items"}
                        or value["schema_version"] != 1 or type(value["revision"]) is not int
                        or value["revision"] < 0 or not isinstance(value["items"], list)):
                    raise ValueError()
                ids = set()
                for item in value["items"]:
                    if (not isinstance(item, dict) or re.fullmatch(r"st_[0-9a-f]{32}", item["id"]) is None
                            or item["id"] in ids or meaning_tags(item["tags"]) != item["tags"]
                            or not isinstance(item["original"], dict)
                            or item.get("small") is not None and not isinstance(item["small"], dict)):
                        raise ValueError()
                    ids.add(item["id"])
            except (ValueError, KeyError, TypeError) as error:
                raise StickerLibraryError("catalog_invalid") from error
            self._catalog, self._sha256 = value, digest
        return self._catalog

    def _expected(self, revision):
        value = self._load()
        if type(revision) is not int or revision != value["revision"]:
            raise StickerLibraryError("revision_conflict")
        return copy.deepcopy(value)

    def _save(self, value):
        value["revision"] += 1
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        try:
            self.store.write("catalog.json", raw, self._sha256)
        except Exception:
            self._catalog = None
            raise
        self._catalog, self._sha256 = value, hashlib.sha256(raw).hexdigest()
        return value["revision"]

    @staticmethod
    def _record(item):
        return {"id": item["id"], "tags": list(item["tags"]), "small_ready": item.get("small") is not None,
            "small_error": item.get("small_error")}

    @staticmethod
    def _find(value, sticker_id):
        item = next((item for item in value["items"] if item["id"] == sticker_id), None)
        if item is None:
            raise StickerLibraryError("unknown_sticker")
        return item

    def catalog(self, refresh=False):
        with self._lock:
            value = self._load(refresh)
            return {"revision": value["revision"], "total": len(value["items"])}

    def query(self, payload=None):
        request = dict(payload or {})
        if set(request) - {"query", "sticker_id", "limit", "offset"}:
            raise StickerLibraryError("arguments_invalid")
        limit, offset, needle = request.get("limit", 30), request.get("offset", 0), request.get("query", "")
        if (type(limit) is not int or not 1 <= limit <= 60 or type(offset) is not int or offset < 0
                or not isinstance(needle, str) or len(needle) > 256
                or "sticker_id" in request and not isinstance(request["sticker_id"], str)):
            raise StickerLibraryError("arguments_invalid")
        needle = needle.strip().casefold()
        with self._lock:
            value = self._load()
            items = [self._record(item) for item in value["items"]
                if (not request.get("sticker_id") or item["id"] == request["sticker_id"])
                and (not needle or any(needle in tag.casefold() for tag in item["tags"]))]
            return {"revision": value["revision"], "total": len(items), "items": items[offset:offset + limit]}

    @image_library_mutation
    def import_bytes(self, data, *, tags, expected_revision):
        tags = meaning_tags(tags)
        with self._lock:
            value = self._expected(expected_revision)
            prepared = prepare_image(bytes(data))
            known = set(self.store.list())

            def persist(content, metadata):
                digest = hashlib.sha256(content).hexdigest()
                path = "blobs/" + digest + "." + _EXTENSIONS[metadata["mime_type"]]
                if path not in known:
                    self.store.write(path, content, None)
                    known.add(path)
                return {**metadata, "sha256": digest, "path": path}

            original = persist(prepared.original, prepared.original_metadata)
            small = (original if prepared.small == prepared.original else persist(prepared.small, prepared.small_metadata)) if prepared.small is not None else None
            item = {"id": "st_" + uuid4().hex, "tags": tags, "original": original, "small": small,
                "small_error": prepared.small_error}
            value["items"].append(item)
            self._save(value)
            return {"revision": value["revision"], "item": self._record(item)}

    @image_library_mutation
    def manage(self, request):
        if not isinstance(request, dict) or set(request) - {"operation", "id", "tags", "expected_revision", "confirm"}:
            raise StickerLibraryError("arguments_invalid")
        with self._lock:
            value = self._expected(request.get("expected_revision"))
            item = self._find(value, request.get("id"))
            removed = set()
            if request.get("operation") == "item.update":
                item["tags"] = meaning_tags(request.get("tags"))
            elif request.get("operation") == "item.delete":
                if request.get("confirm") is not True:
                    raise StickerLibraryError("confirmation_required")
                removed = {blob["path"] for blob in (item["original"], item.get("small")) if blob}
                value["items"].remove(item)
            else:
                raise StickerLibraryError("operation_not_allowed")
            result = {"revision": self._save(value), "id": item["id"]}
            referenced = {blob["path"] for row in value["items"] for blob in (row["original"], row.get("small")) if blob}
            for path in removed - referenced:
                try:
                    self.store.delete(path)
                except Exception:
                    result["file_cleanup_pending"] = True
            return result

    def image(self, sticker_id, *, original=False):
        with self._lock:
            item = self._find(self._load(), sticker_id)
            blob = item["original"] if original else item.get("small")
            if blob is None:
                raise StickerLibraryError("small_unavailable")
            content, _ = self.store.read(blob["path"])
            if content is None or len(content) != blob["size_bytes"]:
                raise StickerLibraryError("image_unavailable")
            return {**{key: blob[key] for key in ("mime_type", "width", "height", "frames", "sha256")},
                "content": content, "sticker": {"id": item["id"], "tags": list(item["tags"])}}

    def prepare(self, sticker_id, files):
        value = self.image(sticker_id)
        mime = value["mime_type"]
        if mime not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
            raise StickerLibraryError("image_unavailable")
        metadata = {"sticker": value["sticker"], "width": value["width"], "height": value["height"],
            "animated": value["frames"] > 1}
        attachment = files.publish_delivery_bytes(value["content"], sha256=value["sha256"], mime_type=mime,
            filename="sticker-" + value["sha256"][:16] + "." + _EXTENSIONS[mime], metadata=metadata, kind="sticker")
        return {"version": 1, "attachment": {"media_ref": {"version": 1,
            "media_id": attachment.attachment_id.removeprefix("att_"), "sha256": value["sha256"],
            "byte_length": attachment.size_bytes, "mime_type": mime, "width": value["width"],
            "height": value["height"], "animated": metadata["animated"]},
            "display_name": attachment.filename, "metadata": {"sticker": value["sticker"]}}}
