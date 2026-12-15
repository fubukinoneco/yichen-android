"""Convert one native-authenticated Server guest turn, never a PDI event."""
from pathlib import Path

from core.beichen_hub.connectors.framework import FrameworkConnector
from core.beichen_hub.command_router import PromptCommandParser
from core.beichen_hub.contracts import (
    AttachmentLocator, AttachmentLocatorKind, AttachmentMediaType, AttachmentReference, MemoryPolicy,
    PayloadPart, PayloadPartType, ReplyPolicy, ResponseAttachmentItem, ResponseStatusItem, ResponseTextItem,
    StandardActorKind,
)
from mobile_server_member import _hex
from mobile_workspace.contracts import digest
from mobile_workspace.conversation_content import legacy_body, validate_content
from mobile_workspace.framework_trigger import FrameworkTriggerInput, authored_framework_text, framework_information
from mobile_workspace.inbound_media import SERVER_GUEST_MEDIA_SOURCE, verified_image_path


ADAPTER = "mobile_server_guest"
_COMMANDS = PromptCommandParser()
_MESSAGE_FIELDS = {"message_id", "thread_id", "author_member_id", "author_display_name", "author_role_id",
    "author_role_label", "author_role_kind", "reply_to_message_id", "body_text", "thread_sequence",
    "workspace_event_sequence", "created_at_unix_ms"}


class GuestError(RuntimeError):
    def __init__(self, status, *, unknown=False):
        super().__init__(status)
        self.status, self.unknown = status, unknown


def check(condition, status="source_invalid"):
    if not condition:
        raise GuestError(status)


def exact(value, names):
    check(type(value) is dict and set(value) == set(names))


def sequence(value):
    return type(value) is int and 0 <= value < 2**63


def incoming_batch(data, actor_id, member_id):
    exact(data, {"actor_id", "watermark", "deliveries"})
    check(data["actor_id"] == actor_id and sequence(data["watermark"]))
    deliveries = data["deliveries"]
    check(type(deliveries) is list and len(deliveries) <= 32)
    previous, seen = data["watermark"], set()
    for delivery in deliveries:
        exact(delivery, {"message", "group", "local_owner", "author_kind"})
        message = delivery["message"]
        exact(message, _MESSAGE_FIELDS)
        check(type(delivery["group"]) is bool and type(delivery["local_owner"]) is bool
              and delivery["author_kind"] in ("user", "bot")
              and all(_hex(message[key], 32) for key in ("message_id", "thread_id", "author_member_id"))
              and message["author_member_id"] != actor_id and message["message_id"] not in seen
              and delivery["local_owner"] == (message["author_member_id"] == member_id)
              and type(message["author_display_name"]) is str and 0 < len(message["author_display_name"]) <= 128
              and (message["reply_to_message_id"] is None or _hex(message["reply_to_message_id"], 32))
              and type(message["body_text"]) is str and len(message["body_text"].encode("utf-8")) <= 16000
              and sequence(message["workspace_event_sequence"]) and message["workspace_event_sequence"] > previous
              and sequence(message["thread_sequence"]) and message["thread_sequence"] > 0
              and sequence(message["created_at_unix_ms"]) and 0 < message["created_at_unix_ms"] < 253402300800000)
        previous = message["workspace_event_sequence"]
        seen.add(message["message_id"])
    return data["watermark"], deliveries


def source_content(delivery, data, authority, registration):
    exact(data, {"version", "request", "content"})
    message = delivery["message"]
    request = {"version": 1, "source_workspace_id": authority.source_workspace, "actor_id": registration["actor_id"],
        "conversation_id": message["thread_id"], "message_id": message["message_id"],
        "workspace_event_sequence": message["workspace_event_sequence"]}
    check(type(data["version"]) is int and data["version"] == 1 and data["request"] == request)
    content = validate_content(data["content"], message=True)
    check(legacy_body(content) == message["body_text"])
    return content


def owned_image(root, item, native_path, *, authority):
    check(_hex(authority.workspace_id, 32))
    return verified_image_path(root, item["media_ref"], server_workspace=authority.workspace_id, native_path=native_path)


def inbound_event(delivery, content, paths, *, authority, registration, settings, max_inline_bytes):
    message = delivery["message"]
    scope, actor_id = authority.key, registration["actor_id"]
    kind = "group" if delivery["group"] else "direct"
    texts = authored_framework_text(content)
    bot = delivery["author_kind"] == "bot"
    # A registered actor may not address itself or acquire a bot direct route.
    if message["author_member_id"] == actor_id or (bot and not delivery["group"]):
        return None
    if delivery["group"] and not texts.strip():
        return None
    if (len(content["parts"]) == 1 and content["parts"][0]["kind"] == "text"
            and _COMMANDS.parse(texts) is not None):
        return None
    # Trigger matching applies to authored text, not file names or legacy
    # image placeholder text. The actual payload below retains original order.
    trigger = FrameworkTriggerInput(scope, "server", message["author_member_id"], message["author_display_name"],
        message["thread_id"], kind, message["message_id"], texts or message["body_text"], message["created_at_unix_ms"])
    connector = FrameworkConnector()
    information = framework_information(connector, trigger, display_name=registration["display_name"], settings=settings)
    if information.reply_policy != ReplyPolicy.SHOULD_REPLY:
        return None
    parts = []
    dedup = digest(["android.server.guest.event.v1", scope, actor_id, message["message_id"]])
    for part in content["parts"]:
        part_id = part["part_id"]
        if part["kind"] == "text":
            parts.append(PayloadPart(part_id=part_id, part_type=PayloadPartType.TEXT, content=part["text"]))
            continue
        image = part["attachment"]
        ref = image["media_ref"]
        check(part_id in paths and ref["byte_length"] <= max_inline_bytes)
        attachment = AttachmentReference(attachment_id="att_" + digest([dedup, part_id])[:32],
            media_type=AttachmentMediaType.IMAGE, filename=image["display_name"], mime_type=ref["mime_type"],
            size_bytes=ref["byte_length"], locators=[AttachmentLocator(kind=AttachmentLocatorKind.LOCAL_PATH,
                value=str(paths[part_id]), temporary=False)],
            metadata={"source": SERVER_GUEST_MEDIA_SOURCE, "server_workspace_id": authority.workspace_id,
                "media_ref": ref, **image["metadata"]})
        parts.append(PayloadPart(part_id=part_id, part_type=PayloadPartType.IMAGE, attachment=attachment,
            mime_type=attachment.mime_type, size_bytes=attachment.size_bytes))
    session = f"server-guest:{scope}:{kind}:{message['thread_id']}"
    source = information.source.model_copy(update={"platform": ADAPTER, "channel": "server", "device_id": None,
        "external_event_id": message["message_id"], "metadata": {"instance_id": scope}})
    address = {"conversation_id": message["thread_id"], "session_id": session, "scope": kind}
    information = information.model_copy(update={"source": source, "information_id": "sinfo_" + dedup,
        "actor": information.actor.model_copy(update={"kind": StandardActorKind.BOT}) if bot else information.actor,
        "target": information.target.model_copy(update={"address": address}),
        "routing_policy": information.routing_policy.model_copy(update={"session_id": session}),
        "payload_parts": parts, "memory_policy": MemoryPolicy.IGNORE,
        "metadata": {"runtime_adapter": ADAPTER, "runtime_instance_id": scope}})
    event = connector.bridge.to_inbound_event(information)
    return event.model_copy(update={"event_id": "evt_" + dedup[:32], "deduplication_key": "android-server-guest:" + dedup,
        "source": event.source.model_copy(update={"metadata": {**event.source.metadata, "tool_policy": "formal_no_tools",
            ADAPTER: {"scope": scope, "actor_id": actor_id, "message_id": message["message_id"],
                      "sequence": message["workspace_event_sequence"]}}})})


def guest_image_part(attachment, part_id, publication, delivery_root):
    """Project a generated PNG descriptor only; this never reads or releases bytes."""
    sha = attachment.metadata.get("sha256")
    name = attachment.filename
    check(attachment.metadata.get("source") == "android_file_delivery"
        and attachment.media_type == AttachmentMediaType.IMAGE and attachment.mime_type == "image/png"
        and attachment.metadata.get("animated", False) is False
        and _hex(sha, 64) and type(attachment.size_bytes) is int and 0 < attachment.size_bytes <= 8 * 1024 * 1024
        and isinstance(name, str) and 0 < len(name) <= 255 and bool(name.strip())
        and not any(char in name for char in "/\\:")
        and len(attachment.locators) == 1, "output_unsupported")
    locator = attachment.locators[0]
    check(locator.kind == AttachmentLocatorKind.LOCAL_PATH and not locator.temporary
        and Path(locator.value) == delivery_root / ("file-" + sha + ".bin"), "output_unsupported")
    ref = {"version": 1, "media_id": digest(["android.server.guest.media.v1", publication, part_id, sha])[:32],
        "sha256": sha, "byte_length": attachment.size_bytes, "mime_type": "image/png",
        "width": attachment.metadata.get("width"), "height": attachment.metadata.get("height"), "animated": False}
    return {"kind": "attachment", "part_id": part_id, "attachment": {
        "media_ref": ref, "display_name": name, "metadata": {}}}


def final_content(response, publication, *, delivery_root=None):
    parts = []
    for index, item in enumerate(response.items):
        if isinstance(item, ResponseStatusItem):
            continue
        part_id = "guest-" + digest([publication, index])[:32]
        if isinstance(item, ResponseTextItem):
            parts.append({"kind": "text", "part_id": part_id, "text": item.text})
        elif isinstance(item, ResponseAttachmentItem) and delivery_root is not None:
            parts.append(guest_image_part(item.attachment, part_id, publication, delivery_root))
        else:
            check(False, "output_unsupported")
    content = validate_content({"version": 1, "parts": parts}, message=True)
    return content, legacy_body(content), digest(["yichen.conversation.content.v1", content])
