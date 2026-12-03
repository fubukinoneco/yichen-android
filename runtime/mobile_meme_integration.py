"""Android-owned final-response and delivered-memory adaptation for memes."""
from __future__ import annotations

from functools import wraps
from contextlib import nullcontext
import hashlib
import json
import os
import re
import stat

from core.beichen_hub.capabilities.provider import CapabilityHandlerResult
from core.beichen_hub.connectors.framework import FRAMEWORK_ADAPTER
from core.beichen_hub.contracts import (
    AgentPendingTerminalResponse, FrozenPromptContext, PromptModuleId,
    HubResponseKind, ResponseAttachmentItem, ResponseTextItem, response_id_for_emission,
)
from core.beichen_hub.errors import HUB_RESPONSE_DELIVERY_NOT_FOUND, HubRuntimeError
from core.beichen_hub.information_control.adapters import LegacyHubResponseAdapter
from core.beichen_hub.information_control.contracts import (
    CompletenessStatus, InformationCompleteness, TextInformationPart,
)
from core.beichen_hub.response_projector import project_tool_result_attachments
from mobile_document_files import DocumentFiles
from mobile_meme_guidance import EMPTY_MEME_PROMPT


_FINALIZED = "mobile_meme_finalized"
_TOO_MANY_MEMES = "每次正文输出最多1个表情包，本次未发送表情包。"
_MIME_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
MAX_MEME_BYTES = 10 * 1024 * 1024


def _meme_item(item):
    return isinstance(item, ResponseAttachmentItem) and isinstance(item.attachment.metadata.get("meme"), dict)


def meme_snapshot(attachment):
    """Interpret only the outgoing attachment snapshot, never inbound metadata."""
    value = attachment.metadata.get("meme")
    if (attachment.media_type.value != "image" or not isinstance(value, dict)
            or set(value) != {"id", "category", "tags", "variant"}
            or not isinstance(value["id"], str) or re.fullmatch(r"m_[A-Za-z0-9_-]{1,128}", value["id"]) is None
            or not isinstance(value["category"], str) or not 0 < len(value["category"]) <= 80
            or not isinstance(value["tags"], list)
            or any(not isinstance(tag, str) or not 0 < len(tag) <= 80 for tag in value["tags"])
            or value["variant"] not in {"small", "original"}
            or any(ord(char) < 32 for text in [value["category"], *value["tags"]] for char in text)):
        return None
    return value


def meme_memory_text(snapshot):
    tags = "、".join(snapshot["tags"]) or "无"
    return f"发送了表情包（分类：{snapshot['category']}；标签：{tags}；编号：{snapshot['id']}）"


def _selection_failure(error):
    code = str(getattr(error, "code", error)).rsplit(".", 1)[-1]
    if code in {"authorization_required", "selection_required", "write_authorization_required",
            "system_permission_denied", "system_write_permission_denied", "permission_revoked"}:
        return "[当前身份的内部表情库暂不可读取，请检查本机身份与图库状态]"
    if code in {"small_unavailable", "small_version_unavailable"}:
        return "[表情包的小版本暂不可用，未改发原图]"
    if code == "no_match":
        return "[没有找到可用的匹配表情包]"
    return "[表情包暂不可用，未改发其他图片]"


class MobileMemeResponseAdapter(LegacyHubResponseAdapter):
    """The existing DELIVERED -> outbound normalization -> M01 boundary."""

    def __init__(self, *, speech_text=None):
        self._speech_text = speech_text

    def adapt(self, response, *, source_information, output_modality=None):
        normalized = super().adapt(response, source_information=source_information,
            output_modality=output_modality)
        if (normalized.completeness.status == CompletenessStatus.DEGRADED
                and normalized.completeness.reasons == (
                    "adapted_from_legacy_hub_response", "raw_evidence_not_durable")):
            normalized = normalized.model_copy(update={"completeness":
                InformationCompleteness(status=CompletenessStatus.COMPLETE)})
        return normalized

    def _content_part(self, response, index, item):
        if isinstance(item, ResponseAttachmentItem):
            snapshot = meme_snapshot(item.attachment)
            if snapshot is not None:
                return TextInformationPart(part_id=f"{response.response_id}:part:{index}",
                    text=meme_memory_text(snapshot))
            if self._speech_text is not None:
                speech = self._speech_text(response, item.attachment)
                if speech:
                    body = [value.text for value in response.items if isinstance(value, ResponseTextItem)]
                    prior = [self._speech_text(response, value.attachment) for value in response.items[:index]
                        if isinstance(value, ResponseAttachmentItem)]
                    if speech not in {text.strip() for text in body} and speech != "".join(body).strip() and speech not in prior:
                        return TextInformationPart(part_id=f"{response.response_id}:part:{index}", text=speech)
        return LegacyHubResponseAdapter._content_part(response, index, item)


class MobileMemeIntegration:
    def __init__(self, owner, library):
        self.owner, self.library = owner, library
        self.files = DocumentFiles(owner.root / "documents", owner.formal_host.identity.library_path,
            payload_cache=getattr(owner, "media_payload_cache", None))

    def _eligible(self, run_id, root_event=None):
        try:
            record = self.owner.formal_host.trusted_run(str(run_id), read_only=True)
        except Exception:
            return False
        event = record.root_event
        target = event.reply_target
        # Internal/formal/background work must not acquire a new conversation.
        if (root_event is not None and event != root_event) or target is None:
            return False
        if (event.source.adapter == target.adapter == "native_frontend"
            and event.source.instance_id == target.instance_id == "native-default"
                and target.address.get("session_id") == event.session.session_id):
            return True
        workspace = self.owner.workspace_runtime
        supported = getattr(workspace, "meme_output_supported", None)
        return (event.source.adapter == target.adapter == FRAMEWORK_ADAPTER and callable(supported)
            and workspace.owns_record(record) and supported(record))

    def attachment(self, meme_id, variant="small", *, send_key=None, run_id=None):
        value = self.library.get_variant(meme_id, variant)
        content, mime = value["content"], value["mime_type"]
        if mime not in _MIME_EXTENSIONS:
            from mobile_meme_library import MemeLibraryError
            raise MemeLibraryError("unsupported_original_format" if variant == "original" else "meme_image_invalid")
        if not isinstance(content, bytes) or not 0 < len(content) <= MAX_MEME_BYTES:
            raise ValueError("meme_image_invalid")
        metadata = {"meme": value["meme"], "width": value["width"], "height": value["height"],
            "animated": value["frames"] > 1}
        if send_key is not None:
            metadata["mobile_meme_send_key"] = send_key
        cache = getattr(self.owner, "media_payload_cache", None)
        from mobile_media_payload_cache import scope_for_record
        publication = (self.files.payload_owner(cache, "run:" + str(run_id),
            scope_for_record(self.owner.formal_host.trusted_run(str(run_id), read_only=True)))
            if cache is not None and run_id is not None else nullcontext())
        with publication:
            return self.files.publish_delivery_bytes(content, sha256=value["sha256"], mime_type=mime,
                filename="meme-" + value["sha256"][:16] + "." + _MIME_EXTENSIONS[mime], metadata=metadata)

    def normalize(self, pending, run_id):
        if pending.metadata.get(_FINALIZED) is True or not self._eligible(run_id):
            return pending
        from mobile_meme_commands import extract
        items = pending.items or [ResponseTextItem(text=pending.text)]
        projected = []
        try:
            profile = self.library.catalog()["command_profile"]
        except ValueError:
            profile = None
        projections = [(item, extract(item.text, profile=profile, phase="final")
            if isinstance(item, ResponseTextItem) else None) for item in items]
        meme_count = sum(_meme_item(item) for item in items) + sum(
            part["kind"] == "selector" for _, parts in projections if parts is not None for part in parts)
        limit_reported = False
        for item, parts in projections:
            if parts is None:
                if meme_count > 1 and _meme_item(item):
                    if not limit_reported:
                        projected.append(ResponseTextItem(text=_TOO_MANY_MEMES))
                        limit_reported = True
                    continue
                projected.append(item)
                continue
            for part in parts:
                if part["kind"] == "text":
                    if part["text"]:
                        projected.append(ResponseTextItem(text=part["text"]))
                elif part["kind"] == "selector" and meme_count > 1:
                    if not limit_reported:
                        projected.append(ResponseTextItem(text=_TOO_MANY_MEMES))
                        limit_reported = True
                elif part["kind"] == "selector":
                    try:
                        record = self.library.resolve(part["selector"])
                        projected.append(ResponseAttachmentItem(attachment=self.attachment(record["id"], run_id=run_id)))
                    except ValueError as error:
                        projected.append(ResponseTextItem(text=_selection_failure(error)))
                elif part["kind"] == "error":
                    projected.append(ResponseTextItem(text="[表情包指令无效]"))
                else:
                    raise ValueError("meme_parser_contract_changed")
        if not projected:
            projected = items
        return AgentPendingTerminalResponse.model_validate(pending.model_copy(update={
            "text": None, "items": projected, "metadata": {**pending.metadata, _FINALIZED: True}}))

    def send(self, arguments, context):
        """Explicit tool send uses the existing tool-result attachment publish."""
        run_id = str(context.run_id)
        if not self._effect_context(context):
            raise ValueError("current_conversation_required")
        key = arguments["idempotency_key"]
        if not isinstance(key, str) or not 0 < len(key) <= 128:
            raise ValueError("idempotency_key_invalid")
        variant, meme_id = arguments.get("variant", "small"), arguments["meme_id"]
        send_key = hashlib.sha256(json.dumps([run_id, key], separators=(",", ":")).encode()).hexdigest()
        for delivery in self.owner.app.runtime.inspect_run_responses(run_id):
            response = delivery.response
            if response is None:
                continue
            for item in response.items:
                if not isinstance(item, ResponseAttachmentItem) or item.attachment.metadata.get("mobile_meme_send_key") != send_key:
                    continue
                snapshot = meme_snapshot(item.attachment)
                if snapshot is None or snapshot["id"] != meme_id or snapshot["variant"] != variant:
                    raise ValueError("idempotency_conflict")
                return CapabilityHandlerResult(output={"accepted": True, "already_queued": True,
                    "attachment_id": item.attachment.attachment_id, "meme": snapshot})
        attachment = self.attachment(meme_id, variant, send_key=send_key, run_id=run_id)
        return CapabilityHandlerResult(output={"accepted": True, "meme": attachment.metadata["meme"],
            "_response_attachments": [attachment.model_dump(mode="json")]})

    def import_attachment(self, arguments, context):
        """Use the already admitted picker hint, not a tool-supplied file path."""
        if not self._effect_context(context):
            raise ValueError("current_conversation_required")
        provider = self.owner._device_provider
        if provider is None:
            raise ValueError("attachment_unavailable")
        images = provider._task_upload_images(context)
        selected = [item for item in images if item["attachment_id"] == arguments["attachment_id"]]
        if len(selected) != 1:
            raise ValueError("attachment_unavailable")
        source = selected[0]
        if not 0 < source["size_bytes"] <= MAX_MEME_BYTES:
            raise ValueError("image_too_large")
        with self.files.directory(("uploads",)) as directory:
            handle = os.open(source["path"].split("/")[-1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(handle, "rb") as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != source["size_bytes"]:
                    raise ValueError("attachment_changed")
                content = stream.read(MAX_MEME_BYTES + 1)
                if (len(content) != source["size_bytes"]
                        or self.files._fingerprint(before) != self.files._fingerprint(os.fstat(stream.fileno()))
                        or hashlib.sha256(content).hexdigest() != source["sha256"]):
                    raise ValueError("attachment_changed")
        if context.is_cancelled():
            raise ValueError("run_cancelled")
        return self.library.import_bytes(content, name=arguments["name"], category_id=arguments["category_id"],
            tag_ids=arguments.get("tag_ids", []), expected_revision=arguments["expected_revision"], mime_type=source["mime_type"])

    def _effect_context(self, context):
        if not self._eligible(str(context.run_id), context.root_event) or context.is_cancelled():
            return False
        record = self.owner.formal_host.trusted_run(str(context.run_id), read_only=True)
        return context.current_execution_id is not None and record.state.status.value == "running"

    def install(self, runner):
        service = self.owner.app.information_control
        if type(service._outbound_adapter) is LegacyHubResponseAdapter:
            service._outbound_adapter = MobileMemeResponseAdapter()
        elif type(service._outbound_adapter) is not MobileMemeResponseAdapter:
            raise RuntimeError("mobile.memes.outbound_adapter_contract_changed")
        self._install_prompt(runner._prompt_manager)
        original_save, original_publish = runner._save, runner._publish_terminal_response
        original_tool_publish = runner._publish_tool_attachments

        @wraps(original_save)
        def save(lease, session):
            if isinstance(session.pending, AgentPendingTerminalResponse):
                session = session.model_copy(update={"pending": self.normalize(session.pending, session.run_id)})
            return original_save(lease, session)

        @wraps(original_publish)
        def publish(context, pending):
            # The pinned Runner still holds its pre-save local pending value.
            # Publish the exact already-frozen pending payload, including on resume.
            saved = runner._sessions.get(context.run_state.run_id).pending
            if (isinstance(saved, AgentPendingTerminalResponse)
                    and saved.invocation_id == pending.invocation_id and saved.emission_key == pending.emission_key):
                pending = saved
            return original_publish(context, pending)

        @wraps(original_tool_publish)
        def publish_tools(context, invocation_id, results):
            items = project_tool_result_attachments(results)
            if sum(_meme_item(item) for item in items) <= 1:
                return original_tool_publish(context, invocation_id, results)
            signature = hashlib.sha256("\0".join(item.attachment.attachment_id for item in items).encode("utf-8")).hexdigest()[:16]
            key = f"tool:{invocation_id}:attachments:{signature}"
            try:
                frozen = self.owner.app.runtime.inspect_response(response_id_for_emission(context.run_state.run_id, key)).response
            except HubRuntimeError as error:
                if error.code != HUB_RESPONSE_DELIVERY_NOT_FOUND:
                    raise
            else:
                # Re-entry must retain an already frozen legacy/Unknown output.
                if frozen is not None and frozen.items == items:
                    return original_tool_publish(context, invocation_id, results)
            context.publish(HubResponseKind.PROGRESS,
                [*(item for item in items if not _meme_item(item)), ResponseTextItem(text=_TOO_MANY_MEMES)],
                emission_key=key)

        runner._save, runner._publish_terminal_response, runner._publish_tool_attachments = save, publish, publish_tools

    def _install_prompt(self, manager):
        original = manager.freeze

        @wraps(original)
        def freeze(**arguments):
            frozen = original(**arguments)
            if frozen.formal_input_only or not self._eligible(frozen.run_id, arguments["root_event"]):
                return frozen
            try:
                guidance = self.library.prompt()
            except ValueError:
                return frozen
            modules = []
            for module in frozen.modules:
                if module.module_id == PromptModuleId.TOOL_NAVIGATION:
                    content = module.rendered_content + "\n\n" + guidance
                    module = module.model_copy(update={"rendered_content": content,
                        "rendered_block": manager._module_block(module.module_id, content),
                        "content_hash": manager._hash_text(content),
                        "sources": [*module.sources, "runtime:android.memes"]})
                elif module.module_id == PromptModuleId.OUTPUT_PROTOCOL and guidance != EMPTY_MEME_PROMPT:
                    content = module.rendered_content + (
                        "\n\n北辰内置正文表情标记是上述外部工具规则的窄例外：按当前表情词表的独立正文行指令即可，"
                        "由宿主在原位置转成图片，不是伪造JSON工具调用；普通表情表达无需catalog/query/send工具轮次。"
                        "此例外只用于当前会话的库内small表情，不授予其他附件、主动路由或工具执行权限。")
                    module = module.model_copy(update={"rendered_content": content,
                        "rendered_block": manager._module_block(module.module_id, content),
                        "content_hash": manager._hash_text(content),
                        "sources": [*module.sources, "runtime:android.memes.output"]})
                modules.append(module)
            fixed = list(frozen.fixed_messages)
            fixed[0] = fixed[0].model_copy(update={"content": [fixed[0].content[0].model_copy(update={
                "text": "\n\n".join(module.rendered_block for module in modules)}), *fixed[0].content[1:]]})
            return manager._seal_frozen_context(FrozenPromptContext.model_validate(frozen.model_copy(update={
                "modules": modules, "fixed_messages": fixed, "source_fingerprint": None})))

        manager.freeze = freeze
