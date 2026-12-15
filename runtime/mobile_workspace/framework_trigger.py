"""Shared Android trigger policy for an authenticated Yichen conversation."""
from dataclasses import dataclass, replace

import regex

from core.beichen_hub.connectors.framework import FRAMEWORK_REGEX_TIMEOUT
from core.beichen_hub.contracts import ReplyPolicy
from core.beichen_hub.contracts.connector import ReplyDecision, ReplyDecisionReason


@dataclass(frozen=True)
class FrameworkTriggerInput:
    # PDI and Server Guest conversation IDs are not always account IDs.
    workspace_id: str
    transport: str
    account_id: str
    account_name: str
    conversation_id: str
    conversation_kind: str
    message_id: str
    text: str
    timestamp_ms: int


def authored_framework_text(content):
    return "".join(part["text"] if part["kind"] == "text" else "\n" for part in content["parts"])


def framework_mentions_display_name(text, display_name):
    # Match the desktop Framework connector, excluding addresses and longer handles.
    return bool(display_name and regex.search(
        r"(?<![\w@./+\\-])@" + regex.escape(display_name) + r"(?![\w@]|[./+-]+\w)",
        text,
    ))


def framework_information(connector, message, *, display_name, settings, trigger_text=None):
    if message.conversation_kind == "direct":
        return connector.information(message, display_name=display_name, settings=settings)

    text = message.text if trigger_text is None else trigger_text
    reason, diagnostic = ReplyDecisionReason.NO_TRIGGER, None
    if framework_mentions_display_name(text, display_name):
        reason = ReplyDecisionReason.GROUP_MENTION
    elif text.strip():
        for pattern in settings.group_regex_triggers:
            try:
                if regex.search(pattern, text, timeout=0.02):
                    reason = ReplyDecisionReason.GROUP_REGEX
                    break
            except TimeoutError:
                diagnostic = FRAMEWORK_REGEX_TIMEOUT
                break
    should_reply = reason != ReplyDecisionReason.NO_TRIGGER

    # The pinned connector still has the old trigger policy. Reuse its envelope
    # with a neutral input, then install the decision without changing the payload.
    neutral = settings.model_copy(update={"group_require_trigger": True, "group_regex_triggers": []})
    information = connector.information(replace(message, text=" "), display_name=display_name, settings=neutral)
    part = information.payload_parts[0].model_copy(update={"content": message.text})
    return information.model_copy(update={
        "payload_parts": [part],
        "direct_user_interaction": should_reply,
        "reply_policy": ReplyPolicy.SHOULD_REPLY if should_reply else ReplyPolicy.NO_REPLY,
        "reply_decision": ReplyDecision(should_reply=should_reply, reason=reason),
        "metadata": {**information.metadata, **({"diagnostic_code": diagnostic} if diagnostic else {})},
    })
