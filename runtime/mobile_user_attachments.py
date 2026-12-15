"""Native file hints and explicitly registered framework sticker inputs."""
from pathlib import Path
import json
import re

from core.beichen_hub.contracts import AttachmentReference
from mobile_local_file_references import AndroidLocalFileReference, local_reference_hint


STICKER_SOURCE = "android_framework_sticker"
MAX_STICKER_BYTES = 1024 * 1024
_STICKER_MIMES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


def _sticker_descriptor(value):
    from mobile_framework_stickers import meaning_tags
    if (not isinstance(value, dict) or set(value) != {"id", "tags"}
            or not isinstance(value["id"], str) or re.fullmatch(r"st_[0-9a-f]{32}", value["id"]) is None):
        raise ValueError("mobile.attachments.native_result_invalid")
    try:
        tags = meaning_tags(value["tags"])
    except ValueError:
        raise ValueError("mobile.attachments.native_result_invalid") from None
    if tags != value["tags"]:
        raise ValueError("mobile.attachments.native_result_invalid")
    return {"id": value["id"], "tags": tags}


def _validated_sticker(attachment, root):
    if (not isinstance(attachment, AttachmentReference) or attachment.media_type.value != "image"
            or attachment.mime_type not in _STICKER_MIMES
            or type(attachment.size_bytes) is not int or not 0 < attachment.size_bytes <= MAX_STICKER_BYTES
            or set(attachment.metadata) != {"source", "sha256", "sticker"}
            or attachment.metadata.get("source") != STICKER_SOURCE
            or not isinstance(attachment.metadata.get("sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", attachment.metadata["sha256"]) is None
            or len(attachment.locators) != 1 or attachment.locators[0].kind.value != "local_path"
            or attachment.locators[0].temporary):
        raise ValueError("mobile.attachments.native_result_invalid")
    file = Path(attachment.locators[0].value)
    owned_folder = Path(root).resolve() / "documents" / "uploads"
    folder = owned_folder.resolve()
    token = attachment.attachment_id.removeprefix("att_")
    if (re.fullmatch(r"[0-9a-f]{32}", token) is None
            or attachment.attachment_id != "att_" + token or folder != owned_folder
            or file.name != token + "." + _STICKER_MIMES[attachment.mime_type]
            or file.is_symlink() or file.resolve().parent != folder or not file.is_file()
            or file.stat().st_size != attachment.size_bytes):
        raise ValueError("mobile.attachments.native_result_invalid")
    return _sticker_descriptor(attachment.metadata["sticker"])


def consume_user_attachments(port, tokens_json, session_id, identity_snapshot, root):
    if port is None or not callable(getattr(port, "consumeAttachmentsJson", None)):
        raise ValueError("mobile.attachments.native_port_unavailable")
    if not isinstance(tokens_json, str) or len(tokens_json) > 1024:
        raise ValueError("mobile.attachments.request_invalid")
    tokens = json.loads(tokens_json)
    if not isinstance(tokens, list) or not 1 <= len(tokens) <= 8 or any(
        not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None for token in tokens
    ) or len(set(tokens)) != len(tokens):
        raise ValueError("mobile.attachments.token_invalid")
    value = json.loads(str(port.consumeAttachmentsJson(tokens_json, session_id,
        identity_snapshot["auth_session_id"], identity_snapshot["generation"])))
    if not isinstance(value, dict) or value.get("ok") is not True:
        raise ValueError(value.get("error_code", "mobile.attachments.native_result_invalid") if isinstance(value, dict)
            else "mobile.attachments.native_result_invalid")
    items = value.get("attachments")
    if not isinstance(items, list) or len(items) != len(tokens):
        raise ValueError("mobile.attachments.native_result_invalid")
    folder = Path(root).resolve() / "documents" / "uploads"
    references = []
    for token, item in zip(tokens, items):
        if isinstance(item, dict) and item.get("kind") == "android_local_reference":
            reference = AndroidLocalFileReference.from_native(item)
        else:
            reference = AttachmentReference.model_validate(item)
        if reference.attachment_id != "att_" + token:
            raise ValueError("mobile.attachments.native_result_invalid")
        references.append(reference)
    copied = [item for item in references if isinstance(item, AttachmentReference)]
    if sum(item.size_bytes or 0 for item in copied) > 1024 * 1024 * 1024:
        raise ValueError("mobile.attachments.file_limit")
    for item in copied:
        if len(item.locators) != 1 or item.locators[0].kind.value != "local_path" or item.locators[0].temporary:
            raise ValueError("mobile.attachments.native_result_invalid")
        file = Path(item.locators[0].value)
        if (folder.resolve() != folder or file.is_symlink() or file.resolve().parent != folder
                or file.name.split(".")[0] != item.attachment_id.removeprefix("att_")
                or not file.is_file() or item.size_bytes is None or not (
            0 <= item.size_bytes <= 256 * 1024 * 1024
        ) or file.stat().st_size != item.size_bytes):
            raise ValueError("mobile.attachments.native_result_invalid")
        if item.metadata.get("source") == STICKER_SOURCE:
            _validated_sticker(item, root)
        elif (item.metadata.get("source") != "android_system_document"
                or set(item.metadata) != {"source", "sha256"} or not isinstance(item.metadata.get("sha256"), str)
                or re.fullmatch(r"[0-9a-f]{64}", item.metadata["sha256"]) is None):
            raise ValueError("mobile.attachments.native_result_invalid")
    return references


def local_attachment_input(attachments, root):
    """Keep upload hints; approved current bytes resolve only at prompt time."""
    if not attachments:
        return None, None
    if not isinstance(attachments, list) or not 1 <= len(attachments) <= 8:
        raise ValueError("mobile.attachments.native_result_invalid")
    stickers, ordinary, hints = [], [], []
    for attachment in attachments:
        if isinstance(attachment, AndroidLocalFileReference):
            ordinary.append(attachment)
            continue
        if not isinstance(attachment, AttachmentReference):
            raise ValueError("mobile.attachments.native_result_invalid")
        if attachment.metadata.get("source") == STICKER_SOURCE or "sticker" in attachment.metadata:
            descriptor = _validated_sticker(attachment, root)
            stickers.append(attachment)
            prefix = "框架表情包标签（" + descriptor["id"] + "）："
            chunk = []
            for tag in descriptor["tags"]:
                candidate = prefix + json.dumps([*chunk, tag], ensure_ascii=False, separators=(",", ":"))
                if len(candidate.encode("utf-8")) > 512:
                    hints.append(("android.framework_sticker." + attachment.attachment_id + ".tags." + str(len(hints)),
                        prefix + json.dumps(chunk, ensure_ascii=False, separators=(",", ":"))))
                    chunk = []
                chunk.append(tag)
            if chunk:
                hints.append(("android.framework_sticker." + attachment.attachment_id + ".tags." + str(len(hints)),
                    prefix + json.dumps(chunk, ensure_ascii=False, separators=(",", ":"))))
        else:
            ordinary.append(attachment)
    return stickers or None, [*(local_attachment_hints(ordinary, root) or []), *hints] or None


class _FrameworkStickerMaterializer:
    def __init__(self, delegate, root):
        self.delegate, self.root = delegate, Path(root).resolve()
        self._inline = None

    def materialize(self, attachment):
        if attachment.metadata.get("source") != STICKER_SOURCE:
            return self.delegate.materialize(attachment)
        _validated_sticker(attachment, self.root)
        if self._inline is None:
            from core.llm_core.artifacts import ArtifactManager
            from core.llm_core.contracts import MediaSettings
            self._inline = ArtifactManager(MediaSettings(allowed_local_roots=[str(self.root / "documents" / "uploads")],
                max_inline_bytes=MAX_STICKER_BYTES, artifact_dir=str(self.root / "artifacts")), base_dir=self.root)
        from core.llm_core.contracts import ArtifactPolicy
        return self._inline.materialize(self.delegate.materialize(attachment), ArtifactPolicy.INLINE)


def install_framework_sticker_materializer(content_adapter, root):
    original = content_adapter._materializer
    if isinstance(original, _FrameworkStickerMaterializer):
        if original.root != Path(root).resolve():
            raise ValueError("mobile.attachments.materializer_scope_changed")
        return
    content_adapter._materializer = _FrameworkStickerMaterializer(original, root)


def local_attachment_hints(attachments, root):
    """Use the original native SYSTEM_HINT part in the same inbound message."""
    if not attachments:
        return None
    if not isinstance(attachments, list) or not 1 <= len(attachments) <= 8:
        raise ValueError("mobile.attachments.native_result_invalid")
    folder = (Path(root) / "documents" / "uploads").resolve()
    hints = []
    for item in attachments:
        if isinstance(item, AndroidLocalFileReference):
            hints.append(local_reference_hint(item))
            continue
        if not isinstance(item, AttachmentReference) or len(item.locators) != 1 or (
            item.locators[0].kind.value != "local_path" or item.locators[0].temporary
        ):
            raise ValueError("mobile.attachments.native_result_invalid")
        file = Path(item.locators[0].value)
        if file.is_symlink() or file.resolve().parent != folder or re.fullmatch(
            r"[0-9a-f]{32}\.[a-z0-9]{1,10}", file.name
        ) is None or item.attachment_id != "att_" + file.name.split(".")[0]:
            raise ValueError("mobile.attachments.native_result_invalid")
        description = {"attachment_id": item.attachment_id, "storage": "documents",
            "path": "uploads/" + file.name, "filename": item.filename or "document",
            "mime_type": item.mime_type, "media_type": item.media_type.value,
            "size_bytes": item.size_bytes, "sha256": item.metadata.get("sha256"),
            "contents_included": False}
        # The original connector caps each hint at 512 UTF-8 bytes. Keep exact
        # handles/paths/sizes; only provider display-name/MIME previews may shrink.
        for key, limit in [("filename", 96), ("mime_type", 64)]:
            value = (description[key] or "").encode("utf-8", errors="replace")
            description[key] = value[:limit].decode("utf-8", errors="ignore")
            if len(value) > limit:
                description[key + "_truncated"] = True
        message = json.dumps(description, ensure_ascii=False, separators=(",", ":"))
        while len(message.encode("utf-8")) > 512:
            key = max(("filename", "mime_type"), key=lambda field: len(description[field].encode("utf-8")))
            if not description[key]:
                raise ValueError("mobile.attachments.native_result_invalid")
            description[key] = description[key][:-1]
            description[key + "_truncated"] = True
            message = json.dumps(description, ensure_ascii=False, separators=(",", ":"))
        hints.append(("android.local_document." + item.attachment_id, message))
    return hints
