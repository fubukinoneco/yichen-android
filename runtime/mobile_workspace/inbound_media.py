"""Private, exact-source media admission through the original inbound pipeline."""
from __future__ import annotations

from base64 import b64decode
from copy import deepcopy
import hashlib
from pathlib import Path
import re
import stat

from core.beichen_hub.contracts import (
    AttachmentLocator, AttachmentLocatorKind, AttachmentMediaType, AttachmentReference,
    PayloadPart, PayloadPartType,
)

from .contracts import canonical, digest, fail, fields, identifier
from .conversation_content import legacy_body, validate_content


WORKSPACE_MEDIA_SOURCE = "android_workspace_media"
SERVER_GUEST_MEDIA_SOURCE = "android_server_guest_media"


def index_hydrated_sources(payload, handles):
    values = payload.get("hydrated_sources", [])
    if type(values) is not list or len(values) > len(handles):
        fail("media_source_invalid")
    indexed = {}
    for value in values:
        fields(value, {"source_handle", "source", "content", "media_sources"},
            {"source_handle", "source", "content", "media_sources"})
        handle = identifier(value["source_handle"])
        if handle not in handles or handle in indexed:
            fail("media_source_invalid")
        indexed[handle] = value
    return indexed


def issued_content(captured, hydrated):
    """The private envelope must describe the already sealed issued source."""
    if hydrated is None:
        return None
    if canonical(hydrated["source"]) != canonical(captured.issued.model_dump(mode="json")):
        fail("media_source_invalid")
    content = validate_content(hydrated["content"], message=True)
    if legacy_body(content) != captured.issued.event.text:
        fail("media_source_invalid")
    expected = [{"part_id": part["part_id"], "media_ref": part["attachment"]["media_ref"]}
        for part in content["parts"] if part["kind"] == "attachment"]
    # Paths are deliberately absent. Native has already downloaded and checked
    # the message-owned transfer receipt; only its fixed local sink is usable.
    if (type(hydrated["media_sources"]) is not list
            or canonical(hydrated["media_sources"]) != canonical(expected)):
        fail("media_source_invalid")
    return content


def _relative_path(ref, *, server_workspace=None):
    if any(not isinstance(ref.get(key), str) or re.fullmatch(r"[0-9a-f]{%d}" % length, ref[key]) is None
            for key, length in (("media_id", 32), ("sha256", 64))):
        fail("media_source_invalid")
    prefix = "remote-"
    if server_workspace is not None:
        if not isinstance(server_workspace, str) or re.fullmatch(r"[0-9a-f]{32}", server_workspace) is None:
            fail("media_source_invalid")
        prefix = "server-" + server_workspace + "-"
    return "deliveries/" + prefix + ref["media_id"] + "-" + ref["sha256"] + ".bin"


def _owned_path(root, ref, *, server_workspace=None):
    root = Path(root).resolve()
    documents, folder = root / "documents", root / "documents" / "deliveries"
    path = documents / _relative_path(ref, server_workspace=server_workspace)
    if documents.is_symlink() or folder.is_symlink() or path.is_symlink() or path.resolve().parent != folder:
        fail("media_source_invalid")
    try:
        details = path.stat()
    except OSError:
        fail("media_source_invalid")
    if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1 or details.st_size != ref["byte_length"]:
        fail("media_source_invalid")
    return path


def verified_image_path(root, ref, *, server_workspace=None, native_path=None):
    path = _owned_path(root, ref, server_workspace=server_workspace)
    if server_workspace is not None and native_path != str(path):
        # A native Windows host can spell the same private root with an extended-length prefix.
        if not isinstance(native_path, str):
            fail("media_source_invalid")
        candidate = Path(native_path)
        if (not candidate.is_absolute() or candidate.name != path.name
                or candidate.parent.name != path.parent.name or candidate.parent.parent.name != path.parent.parent.name
                or any(item.is_symlink() for item in (candidate, candidate.parent, candidate.parent.parent))
                or candidate.resolve() != path):
            fail("media_source_invalid")
    try:
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        fail("media_source_invalid")
    if actual != ref["sha256"]:
        fail("media_source_invalid")
    return path


def ordered_payload_parts(content, captured, *, root, max_inline_bytes):
    if content is None:
        return None
    parts = []
    for part in content["parts"]:
        if part["kind"] == "text":
            parts.append(PayloadPart(part_id=part["part_id"], part_type=PayloadPartType.TEXT, content=part["text"]))
            continue
        item, ref = part["attachment"], part["attachment"]["media_ref"]
        if ref["byte_length"] > max_inline_bytes:
            fail("media_inline_limit")
        path = verified_image_path(root, ref)
        attachment = AttachmentReference(
            attachment_id="att_" + digest([captured.issued.delivery.model_dump(mode="json"), part["part_id"]])[:32],
            media_type=AttachmentMediaType.IMAGE, mime_type=ref["mime_type"], filename=item["display_name"],
            size_bytes=ref["byte_length"],
            locators=[AttachmentLocator(kind=AttachmentLocatorKind.LOCAL_PATH, value=str(path), temporary=False)],
            metadata={"source": WORKSPACE_MEDIA_SOURCE, "media_ref": deepcopy(ref), **deepcopy(item["metadata"])},
        )
        parts.append(PayloadPart(part_id=part["part_id"], part_type=PayloadPartType.IMAGE,
            attachment=attachment, mime_type=attachment.mime_type, size_bytes=attachment.size_bytes))
    return parts


def _reference_path(attachment, root, max_inline_bytes):
    if not isinstance(attachment, AttachmentReference):
        fail("media_source_invalid")
    metadata = attachment.metadata
    source = metadata.get("source")
    server = source == SERVER_GUEST_MEDIA_SOURCE
    server_workspace = metadata.get("server_workspace_id") if server else None
    allowed = {"source", "media_ref", "meme", "sticker"} | ({"server_workspace_id"} if server else set())
    if (attachment.media_type != AttachmentMediaType.IMAGE
            or set(metadata) - allowed or source not in (WORKSPACE_MEDIA_SOURCE, SERVER_GUEST_MEDIA_SOURCE)
            or "media_ref" not in metadata or (server and not isinstance(server_workspace, str))
            or len(attachment.locators) != 1 or attachment.locators[0].kind != AttachmentLocatorKind.LOCAL_PATH
            or attachment.locators[0].temporary):
        fail("media_source_invalid")
    content = validate_content({"version": 1, "parts": [{"kind": "attachment", "part_id": "image", "attachment": {
        "media_ref": metadata["media_ref"], "display_name": attachment.filename,
        "metadata": {key: deepcopy(metadata[key]) for key in ("meme", "sticker") if key in metadata},
    }}]})
    ref = content["parts"][0]["attachment"]["media_ref"]
    if attachment.mime_type != ref["mime_type"] or attachment.size_bytes != ref["byte_length"]:
        fail("media_source_invalid")
    if ref["byte_length"] > max_inline_bytes:
        fail("media_inline_limit")
    path = _owned_path(root, ref, server_workspace=server_workspace)
    if attachment.locators[0].value != str(path):
        fail("media_source_invalid")
    return path


class _WorkspaceMediaMaterializer:
    def __init__(self, delegate, root, settings):
        self.delegate, self.root, self.settings = delegate, Path(root).resolve(), settings
        self._inline = None

    def materialize(self, attachment):
        source = attachment.metadata.get("source")
        if source not in (WORKSPACE_MEDIA_SOURCE, SERVER_GUEST_MEDIA_SOURCE):
            return self.delegate.materialize(attachment)
        _reference_path(attachment, self.root, self.settings.max_inline_bytes)
        if self._inline is None:
            from core.llm_core.artifacts import ArtifactManager
            self._inline = ArtifactManager(self.settings, base_dir=self.root)
        from core.llm_core.contracts import ArtifactPolicy
        asset = self._inline.materialize(self.delegate.materialize(attachment), ArtifactPolicy.INLINE)
        # A queued Run must use the signed bytes, not a file replaced since ACK.
        ref = attachment.metadata["media_ref"]
        inline = asset.sources[0]
        data = b64decode(inline.value, validate=True)
        if len(data) != ref["byte_length"] or hashlib.sha256(data).hexdigest() != ref["sha256"]:
            fail("media_source_invalid")
        return asset.model_copy(update={"sources": [inline]})


def install_workspace_media_materializer(application, root):
    adapter, runtime = application.prompt_manager.content_adapter, application.llm_core_runtime
    original = adapter._materializer
    if isinstance(original, _WorkspaceMediaMaterializer):
        if original.root != Path(root).resolve():
            fail("scope_changed")
        return
    settings = runtime.runtime_config.media.model_copy(update={
        "allowed_local_roots": [str(Path(root).resolve() / "documents" / "deliveries")],
        "artifact_dir": str(runtime.artifacts.artifact_dir),
    })
    adapter._materializer = _WorkspaceMediaMaterializer(original, root, settings)
