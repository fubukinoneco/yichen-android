"""Beichen's identity-private meme catalog and immutable images behind the native owner."""
from __future__ import annotations

import copy
import hashlib
import json
import random
import threading
from uuid import uuid4

from mobile_meme_commands import DEFAULT_PROFILE, compile_profile, normalize, validate_name
from mobile_meme_images import prepare_image
from mobile_image_store import NativeImageStore, image_library_mutation


_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/bmp": "bmp"}


class MemeLibraryError(ValueError):
    def __init__(self, code, *, outcome_unknown=False):
        self.code, self.outcome_unknown = code, bool(outcome_unknown)
        super().__init__(code)


class NativeMemeStore(NativeImageStore):
    """The identity-bound native owner handles private IO and retained migration receipts."""

    def __init__(self, port, session, generation):
        super().__init__(port, session, generation, method="memeCallJson", prefix="meme.storage.",
            error_type=MemeLibraryError)


def _empty():
    return {"schema_version": 1, "revision": 0, "categories": [], "tags": [], "items": [],
        "command_profile": dict(DEFAULT_PROFILE)}


def _image_name(name):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80 or any(ord(char) < 32 for char in name):
        raise MemeLibraryError("invalid_name")
    return name.strip()


class MobileMemeLibrary:
    def __init__(self, native_store):
        self.store = native_store
        self._lock = threading.RLock()
        self._catalog = None
        self._sha256 = None
        self._prompt_revision = None
        self._prompt_text = ""

    def _load(self, refresh=False):
        if self._catalog is None or refresh:
            self._catalog = None
            state = self.store.status()
            if state.get("state") not in {"ready", "write_authorization_required"}:
                raise MemeLibraryError(state.get("state", "authorization_required"))
            raw, digest = self.store.read("catalog.json")
            try:
                value = _empty() if raw is None else json.loads(raw)
            except (ValueError, UnicodeError) as error:
                raise MemeLibraryError("catalog_invalid") from error
            if (not isinstance(value, dict) or value.get("schema_version") != 1
                    or type(value.get("revision")) is not int
                    or any(not isinstance(value.get(key), list) for key in ("categories", "tags", "items"))):
                raise MemeLibraryError("catalog_invalid")
            try:
                compile_profile(value["command_profile"])
                for key in ("categories", "tags"):
                    for term in value[key]:
                        if not isinstance(term["id"], str) or not isinstance(term["name"], str) or type(term["enabled"]) is not bool:
                            raise MemeLibraryError("catalog_invalid")
                for item in value["items"]:
                    if (not isinstance(item["id"], str) or not isinstance(item["name"], str)
                            or type(item["enabled"]) is not bool or type(item["deleted"]) is not bool
                            or not isinstance(item["tag_ids"], list) or not isinstance(item["original"], dict)
                            or item.get("small") is not None and not isinstance(item["small"], dict)):
                        raise MemeLibraryError("catalog_invalid")
                    self._record(value, item)
            except (KeyError, TypeError, ValueError) as error:
                raise MemeLibraryError("catalog_invalid") from error
            self._catalog, self._sha256 = value, digest
            self._prompt_revision = None
        return self._catalog

    def _expected(self, revision):
        value = self._load()
        if type(revision) is not int or revision != value["revision"]:
            raise MemeLibraryError("revision_conflict")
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

    def catalog(self, refresh=False):
        with self._lock:
            value = self._load(refresh)
            return copy.deepcopy({key: value[key] for key in ("revision", "categories", "tags", "command_profile")})

    @staticmethod
    def _find(value, key, item_id):
        item = next((item for item in value[key] if item["id"] == item_id), None)
        if item is None:
            raise MemeLibraryError("unknown_" + {"items": "meme", "categories": "category", "tags": "tag"}[key])
        return item

    def _record(self, value, item):
        category = self._find(value, "categories", item["category_id"])
        tags = [self._find(value, "tags", key)["name"] for key in item["tag_ids"]]
        return {"id": item["id"], "name": item["name"], "category_id": item["category_id"],
            "category": category["name"], "tag_ids": list(item["tag_ids"]), "tags": tags,
            "enabled": item["enabled"], "deleted": item["deleted"],
            "small_ready": item.get("small") is not None, "small_error": item.get("small_error")}

    def query(self, payload=None):
        request = dict(payload or {})
        if set(request) - {"query", "meme_id", "category_id", "tag_ids", "include_deleted", "limit", "offset"}:
            raise MemeLibraryError("arguments_invalid")
        limit, offset = request.get("limit", 12), request.get("offset", 0)
        if type(limit) is not int or not 1 <= limit <= 30 or type(offset) is not int or offset < 0:
            raise MemeLibraryError("arguments_invalid")
        with self._lock:
            value = self._load()
            tags = request.get("tag_ids", [])
            if not isinstance(tags, list) or any(not isinstance(key, str) for key in tags):
                raise MemeLibraryError("arguments_invalid")
            for key in tags:
                self._find(value, "tags", key)
            if request.get("category_id"):
                self._find(value, "categories", request["category_id"])
            needle = normalize(request.get("query", ""))
            records = []
            for item in value["items"]:
                if item["deleted"] and not request.get("include_deleted", False):
                    continue
                if request.get("meme_id") and item["id"] != request["meme_id"]:
                    continue
                if request.get("category_id") and item["category_id"] != request["category_id"]:
                    continue
                if not set(tags).issubset(item["tag_ids"]):
                    continue
                record = self._record(value, item)
                if needle and needle not in normalize(" ".join([record["id"], record["name"], record["category"], *record["tags"]])):
                    continue
                records.append(record)
            return {"revision": value["revision"], "items": records[offset:offset + limit], "total": len(records)}

    @staticmethod
    def _name(value, key, name, excluding=None):
        name = validate_name(name, value["command_profile"])
        if any(item["id"] != excluding and normalize(item["name"]) == normalize(name) for item in value[key]):
            raise MemeLibraryError("name_exists")
        return name

    def _references(self, value, category_id, tag_ids):
        self._find(value, "categories", category_id)
        if not isinstance(tag_ids, list) or len(tag_ids) > 64 or any(not isinstance(key, str) for key in tag_ids):
            raise MemeLibraryError("arguments_invalid")
        for key in tag_ids:
            self._find(value, "tags", key)
        return list(dict.fromkeys(tag_ids))

    @image_library_mutation
    def manage(self, payload):
        if not isinstance(payload, dict) or set(payload) - {"operation", "expected_revision", "id", "ids", "name", "category_id", "tag_ids", "enabled", "target_id", "confirm", "profile"}:
            raise MemeLibraryError("arguments_invalid")
        operation = payload.get("operation", "")
        with self._lock:
            value = self._expected(payload.get("expected_revision"))
            removed, result = [], {}
            if operation == "command.update":
                value["command_profile"] = compile_profile(payload.get("profile"), names=[item["name"] for key in ("categories", "tags") for item in value[key]])
            elif operation.startswith(("category.", "tag.")):
                family, action = operation.split(".", 1)
                key = "categories" if family == "category" else "tags"
                if action == "create":
                    if type(payload.get("enabled", True)) is not bool:
                        raise MemeLibraryError("arguments_invalid")
                    item = {"id": ("c_" if family == "category" else "t_") + uuid4().hex,
                        "name": self._name(value, key, payload.get("name")), "enabled": payload.get("enabled", True)}
                    value[key].append(item)
                    result["id"] = item["id"]
                elif action == "merge" and family == "tag":
                    target = self._find(value, key, payload.get("target_id"))
                    source = self._find(value, key, payload.get("id"))
                    ids = [source["id"]]
                    if target["id"] == source["id"]:
                        raise MemeLibraryError("arguments_invalid")
                    for item in value["items"]:
                        item["tag_ids"] = list(dict.fromkeys(target["id"] if tag in ids else tag for tag in item["tag_ids"]))
                    value[key] = [item for item in value[key] if item["id"] not in ids or item["id"] == target["id"]]
                    result["id"] = source["id"]
                else:
                    item = self._find(value, key, payload.get("id"))
                    if action == "update":
                        if "name" in payload:
                            item["name"] = self._name(value, key, payload["name"], item["id"])
                        if "enabled" in payload:
                            if type(payload["enabled"]) is not bool:
                                raise MemeLibraryError("arguments_invalid")
                            item["enabled"] = payload["enabled"]
                    elif action == "delete":
                        affected = [record for record in value["items"] if (record["category_id"] == item["id"] if family == "category" else item["id"] in record["tag_ids"])]
                        if affected:
                            raise MemeLibraryError(family + "_in_use")
                        value[key].remove(item)
                    else:
                        raise MemeLibraryError("operation_not_allowed")
                    result["id"] = item["id"]
            elif operation.startswith("item."):
                ids = payload.get("ids", [payload.get("id")])
                if not isinstance(ids, list) or not ids:
                    raise MemeLibraryError("arguments_invalid")
                for item_id in dict.fromkeys(ids):
                    item = self._find(value, "items", item_id)
                    if operation == "item.update":
                        if "name" in payload:
                            item["name"] = _image_name(payload["name"])
                        category, tags = payload.get("category_id", item["category_id"]), payload.get("tag_ids", item["tag_ids"])
                        item["tag_ids"] = self._references(value, category, tags)
                        item["category_id"] = category
                        if "enabled" in payload:
                            if type(payload["enabled"]) is not bool:
                                raise MemeLibraryError("arguments_invalid")
                            item["enabled"] = payload["enabled"]
                    elif operation in {"item.trash", "item.restore"}:
                        item["deleted"] = operation == "item.trash"
                    elif operation == "item.delete":
                        if payload.get("confirm") is not True or not item["deleted"]:
                            raise MemeLibraryError("confirmation_required")
                        removed.extend(blob["path"] for blob in (item["original"], item.get("small")) if blob)
                        value["items"].remove(item)
                    else:
                        raise MemeLibraryError("operation_not_allowed")
                result["ids"] = ids
            else:
                raise MemeLibraryError("operation_not_allowed")
            result.update(revision=self._save(value), operation=operation)
            referenced = {blob["path"] for item in value["items"] for blob in (item["original"], item.get("small")) if blob}
            for path in set(removed) - referenced:
                try:
                    self.store.delete(path)
                except Exception:
                    result["file_cleanup_pending"] = True
            return result

    @image_library_mutation
    def import_bytes(self, data, *, name, category_id, tag_ids, expected_revision, mime_type=None):
        with self._lock:
            value = self._expected(expected_revision)
            name = _image_name(name)
            tags = self._references(value, category_id, tag_ids)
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
            item = {"id": "m_" + uuid4().hex, "name": name, "category_id": category_id, "tag_ids": tags,
                "enabled": True, "deleted": False, "original": original, "small": small, "small_error": prepared.small_error}
            value["items"].append(item)
            self._save(value)
            return {"revision": value["revision"], "item": self._record(value, item)}

    def resolve(self, selector):
        if not isinstance(selector, dict) or set(selector) != {"mode", "values"}:
            raise MemeLibraryError("invalid_directive")
        mode, names = selector.get("mode"), selector.get("values")
        if (not isinstance(mode, str) or mode not in {"category", "tags", "id"} or not isinstance(names, list) or not names
                or len(names) > 64 or any(not isinstance(name, str) or not normalize(name) for name in names)
                or mode != "tags" and len(names) != 1):
            raise MemeLibraryError("invalid_directive")
        wanted = {normalize(name) for name in names}
        with self._lock:
            value = self._load()
            records = []
            for item in value["items"]:
                category = self._find(value, "categories", item["category_id"])
                item_tags = [self._find(value, "tags", key) for key in item["tag_ids"]]
                if item["deleted"] or not item["enabled"] or not category["enabled"] or item.get("small") is None:
                    continue
                record = self._record(value, item)
                if (mode == "id" and normalize(item["id"]) in wanted
                        or mode == "category" and normalize(category["name"]) in wanted
                        or mode == "tags" and wanted.issubset({normalize(tag["name"]) for tag in item_tags if tag["enabled"]})):
                    records.append(record)
            if not records:
                raise MemeLibraryError("no_match")
            return random.choice(records)

    def get_variant(self, meme_id, variant="small", *, for_preview=False):
        if variant not in {"small", "original"}:
            raise MemeLibraryError("variant_invalid")
        with self._lock:
            value = self._load()
            item = self._find(value, "items", meme_id)
            category = self._find(value, "categories", item["category_id"])
            if not for_preview and (item["deleted"] or not item["enabled"] or not category["enabled"]):
                raise MemeLibraryError("meme_unavailable")
            blob = item.get(variant)
            if blob is None:
                raise MemeLibraryError("small_unavailable")
            content, _ = self.store.read(blob["path"])
            if content is None or len(content) != blob["size_bytes"]:
                raise MemeLibraryError("image_unavailable")
            record = self._record(value, item)
            return {**{key: blob[key] for key in ("mime_type", "width", "height", "frames", "sha256")},
                "content": content, "name": item["name"], "meme": {"id": item["id"],
                    "category": record["category"], "tags": record["tags"], "variant": variant}}

    def prompt(self):
        with self._lock:
            value = self._load()
            if self._prompt_revision != value["revision"]:
                from mobile_meme_guidance import meme_prompt
                self._prompt_revision, self._prompt_text = value["revision"], meme_prompt(value)
            return self._prompt_text
