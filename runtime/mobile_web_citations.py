"""Read-only citations for the authenticated native Beichen conversation."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import unquote

from markdown_it import MarkdownIt

from core.beichen_hub.capabilities.execution_evidence import ToolExecutionOriginKind
from core.beichen_hub.contracts import EventType, ToolExecutionStatus, canonical_json_hash
from core.beichen_hub.state_store.tool_execution_repository import SQLiteToolExecutionRepository
from core.beichen_hub.xingshi_graph.codec import PayloadCodec
from core.beichen_hub.xingshi_graph.prompt_snapshot_repository import SQLitePromptSnapshotRepository
from mobile_reply_proof import native_conversation_event, native_record_matches, open_reply_evidence, read_projection
from mobile_user_data_retention import retained_xingshi_config


CAPABILITY_ID = "xsy.network.read_webpage"
TOOL_NAME = "xsy_network_read_webpage"
SOURCE_REF = re.compile(r"web-source:[a-f0-9]{64}")
_MARKER = re.compile(r"\[\[cite:(" + SOURCE_REF.pattern + r")\]\]")
_URL = re.compile(r"(?i:https)://([a-zA-Z0-9.-]+)(?::443)?(/[^?#\\]*)?")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PATH = re.compile(r"(?:[A-Za-z0-9/._~!$&'()*+,:;=@-]|%[a-fA-F0-9]{2})*")
_LOGIN = re.compile(
    r"accounts?|auth(?:oriz(?:ation|e))?|idp|log[-_]?in|log[-_]?on|log[-_]?out|oauth2?|saml|sign[-_]?in|sso",
    re.IGNORECASE,
)
_SECRET = re.compile(r"api[-_]?key|(?:access[-_]?)?token|secret|password|signature", re.IGNORECASE)
_BARE_URL = re.compile(r"(?i)(?:https?://|www\.)[^\s<>\[\]`]*$")
_NONPUBLIC_SUFFIXES = (".arpa", ".home", ".internal", ".invalid", ".lan", ".local", ".localhost", ".onion", ".test")
_MAX_BODY_BYTES = 8192
_MAX_TOOL_BYTES = 32 * 1024
_MAX_TOOL_ROWS = 128
_MAX_CITATIONS = 16
_USE_HINT = ("For facts from this successful read, put [[cite:<source_identity_ref>]] after the relevant sentence "
             "in this run's final answer, replacing <source_identity_ref> with the exact returned value. "
             "Do not create a reference for a search summary, a URL alone, or a different run.")


def canonical_public_url(value: object) -> str | None:
    """Exact HTTPS target identity, not an authorization or a DNS check."""
    if type(value) is not str or not 1 <= len(value) <= 2048 or not value.isascii():
        return None
    match = _URL.fullmatch(value)
    if match is None:
        return None
    host = match[1].lower()
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or not labels[-1][0:1].isalpha()
            or host.endswith(_NONPUBLIC_SUFFIXES)
            or any(not _LABEL.fullmatch(label) or _LOGIN.fullmatch(label) for label in labels)):
        return None
    path = match[2] or "/"
    if not _PATH.fullmatch(path):
        return None
    for raw in path.split("/"):
        try:
            segment = unquote(raw, errors="strict")
        except UnicodeError:
            return None
        key = re.split(r"[=;.]", segment, maxsplit=1)[0]
        if (segment in {".", ".."} or _LOGIN.fullmatch(key) or _SECRET.fullmatch(key)
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 or char in "/\\?#%" for char in segment)):
            return None
    url = "https://" + host + path
    return url if len(url) <= 2048 else None


def _body_digest(output: object, url: str) -> str | None:
    if (type(output) is not dict or output.get("success") is not True
            or canonical_public_url(output.get("url")) != url or output.get("final_url") != url
            or type(output.get("http_status")) is not int or output["http_status"] != 200
            or type(output.get("redirects")) is not int or output["redirects"] != 0
            or output.get("cookies_used") is not False or output.get("script_execution") is not False
            or output.get("contents_untrusted") is not True or output.get("route") != "webpage_read_succeeded"):
        return None
    text = output.get("text")
    if (type(text) is not str or not 1 <= len(text) <= _MAX_BODY_BYTES or not text.strip()
            or any((ord(char) < 32 and char not in "\t\r\n") or 127 <= ord(char) <= 159 for char in text)):
        return None
    try:
        encoded = text.encode("utf-8")
    except UnicodeError:
        return None
    return sha256(encoded).hexdigest() if len(encoded) <= _MAX_BODY_BYTES else None


def add_public_read_receipt(output: dict, *, url: str) -> dict:
    """Called only on the existing authorized model read, never on reopen."""
    digest = _body_digest(output, url)
    if digest is None:
        return output
    return {**output, "source_identity_ref": "web-source:" + sha256(url.encode("ascii")).hexdigest(),
            "citation_body_sha256": digest, "citation_usage": _USE_HINT}


def _marker_rule(state, silent):
    if silent:
        return False
    match = _MARKER.match(state.src, state.pos, state.posMax)
    if match is None or _BARE_URL.search(state.src[max(0, state.pos - 2048):state.pos]):
        return False
    state.push("public_citation", "", 0).content = match[1]
    state.pos = match.end()
    return True


_MARKDOWN = MarkdownIt("commonmark")
_MARKDOWN.inline.ruler.after("link", "public_citation", _marker_rule)


def _marked_sources(text: str) -> tuple[str, ...]:
    if "[[cite:" not in text:
        return ()
    ordered, quote_depth = {}, 0
    for block in _MARKDOWN.parse(text):
        if block.type == "blockquote_open":
            quote_depth += 1
        elif block.type == "blockquote_close":
            quote_depth -= 1
        elif not quote_depth and block.type == "inline":
            children = block.children or ()
            if not any(inline.type == "html_inline" for inline in children):
                link_depth = 0
                for inline in children:
                    if inline.type == "link_open":
                        link_depth += 1
                    elif inline.type == "link_close":
                        link_depth -= 1
                    elif not link_depth and inline.type == "public_citation":
                        ordered.setdefault(inline.content, None)
    return tuple(ordered)


def native_read_can_cite(host, record, context, binding) -> bool:
    if (binding.origin_kind != ToolExecutionOriginKind.MODEL
            or getattr(record.root_event, "event_type", None) != EventType.MESSAGE
            or not native_conversation_event(record.root_event, record.root_event.session.session_id)
            or getattr(context, "auxiliary_attention", False)):
        return False
    expected = host.governance.trusted_host_scope(record.root_event.session.session_id)
    return native_record_matches(record, expected, historical=False)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate tool output field")
        result[key] = value
    return result


def _tool_replies(messages, refs):
    pending, replies, seen = {}, {}, set()
    for message in messages:
        if message.role == "assistant":
            pending = {}
            for call in message.tool_calls or ():
                if call.call_id in seen:
                    pending.pop(call.call_id, None)
                    replies.pop(call.call_id, None)
                    continue
                seen.add(call.call_id)
                if call.name == TOOL_NAME and set(call.arguments) in ({"url"}, {"url", "max_chars"}):
                    pending[call.call_id] = call.arguments
            continue
        if message.role != "tool":
            pending = {}
            continue
        call_id = message.tool_call_id
        arguments = pending.pop(call_id, None)
        if arguments is None:
            replies.pop(call_id, None)
            continue
        url = canonical_public_url(arguments["url"])
        if url is None or len(message.content) != 1:
            continue
        ref = "web-source:" + sha256(url.encode("ascii")).hexdigest()
        if ref not in refs:
            continue
        part = message.content[0]
        if part.type != "text" or not part.text or len(part.text.encode("utf-8")) > _MAX_TOOL_BYTES:
            continue
        try:
            payload = json.loads(part.text, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError):
            continue
        if type(payload) is not dict or payload.keys() != {"status", "output"} or payload["status"] != "succeeded":
            continue
        output = payload["output"]
        digest = _body_digest(output, url)
        if (digest is not None and output.get("source_identity_ref") == ref
                and output.get("citation_body_sha256") == digest and output.get("citation_usage") == _USE_HINT):
            replies[call_id] = (arguments, output, ref, url)
    return replies


def _verified_sources(repository, record, response, replies):
    run_id = response.run_id
    rows = repository._database.read_all(
        "SELECT execution_id, tool_call_id, request_codec, request_payload, request_sha256 FROM tool_executions "
        "WHERE run_id=? AND status='completed' AND origin_kind='model' "
        "AND delivery_receipt_payload IS NOT NULL ORDER BY tool_call_id LIMIT ?",
        (run_id, _MAX_TOOL_ROWS + 1),
    )
    if len(rows) > _MAX_TOOL_ROWS:
        return {}
    found, seen = {}, set()
    for row in rows:
        request = repository._decode_request(row)
        call_id = request.provider_call_id
        if call_id not in replies:
            continue
        if call_id in seen:
            found.pop(call_id, None)
            continue
        seen.add(call_id)
        arguments, output, ref, url = replies[call_id]
        if (request.run_id != run_id or request.tool_call_id != row["tool_call_id"]
                or request.execution_id != row["execution_id"] or request.capability_id != CAPABILITY_ID
                or request.llm_name != TOOL_NAME or request.side_effect != "read"
                or request.arguments != arguments or request.arguments_hash != canonical_json_hash(arguments)):
            continue
        execution = repository._database.read_one(
            "SELECT * FROM tool_executions WHERE run_id=? AND tool_call_id=? AND execution_id=?",
            (run_id, request.tool_call_id, request.execution_id),
        )
        binding = repository._decode_binding(execution)
        if (binding is None or binding.origin_kind != ToolExecutionOriginKind.MODEL or binding.run_id != run_id
                or binding.invocation_id != request.invocation_id or binding.source_adapter != record.root_event.source.adapter
                or binding.source_instance_id != record.root_event.source.instance_id):
            continue
        result = repository._decode_result(execution)
        if (result.status != ToolExecutionStatus.SUCCEEDED or result.output != output
                or any(getattr(result, key) != getattr(request, key) for key in (
                    "run_id", "tool_call_id", "provider_call_id", "execution_id", "invocation_id", "item_index",
                    "capability_id", "llm_name", "catalog_generation", "catalog_hash",
                ))):
            continue
        receipt = repository._decode_delivery_receipt(execution)
        if (receipt is None or receipt.execution_id != result.execution_id or receipt.source_run_id != run_id
                or receipt.source_invocation_id != result.invocation_id or receipt.delivered_run_id != run_id
                or receipt.delivered_invocation_id == result.invocation_id
                or not result.finished_at <= receipt.delivered_at <= response.created_at):
            continue
        # The Runner hashes the five delivery identity fields, not the
        # surrounding versioned receipt envelope.
        identity = receipt.model_dump(exclude={"schema_version", "receipt_id", "delivered_at"})
        if receipt.receipt_id == "delivery_" + canonical_json_hash(identity):
            found[call_id] = ref, url
    return dict(found.values())


def _reader_available(application):
    if application is None:
        # The cold mobile install has a built-in reader, not a persisted
        # per-site or user channel grant. Do not start a model to inspect it.
        return True
    tools = application.capability_registry.inspection_snapshot()["tools"]
    return any(item["capability_id"] == CAPABILITY_ID and item["llm_name"] == TOOL_NAME
               and item["enabled"] is True and item["llm_callable"] is True
               and item["side_effect"] == "read" for item in tools)


def proven_web_sources(application, root, database, codec, record, response, invocation_id, text):
    """Add web receipt evidence to an already confirmed final reply."""
    refs = _marked_sources(text)
    if not refs or not _reader_available(application):
        return []
    graph = retained_xingshi_config(root)
    with open_reply_evidence(Path(graph.data_directory) / graph.trace_database, root) as trace:
        snapshots = SQLitePromptSnapshotRepository(trace, PayloadCodec(graph.compression_threshold_bytes), None)
        snapshot = snapshots.get_for_invocation(invocation_id)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=graph.prompt_snapshot_retention_days)).replace(
            hour=0, minute=0, second=0, microsecond=0,
        )
        if (snapshot is None or snapshot.run_id != response.run_id or snapshot.invocation_id != invocation_id
                or snapshot.root_event_id != record.root_event.event_id or snapshot.trigger_event_id != record.trigger_event.event_id
                or snapshot.auxiliary_attention or not cutoff <= snapshot.created_at <= response.created_at):
            return []
        replies = _tool_replies(snapshot.messages, set(refs))
        if not replies:
            return []
    sources = _verified_sources(SQLiteToolExecutionRepository(database, codec), record, response, replies)
    if not sources or not _reader_available(application):
        return []
    return [{"source_ref": ref, "url": sources[ref]} for ref in refs if ref in sources][:_MAX_CITATIONS]


class MobileWebCitations:
    """No new ledger, tool execution, browser access, or model startup."""

    def __init__(self, formal_host, application=None):
        self.host = formal_host
        self.application = application
        self.scope = formal_host.scope

    def list_sources(self, session_id, run_id, response_id, text_sha256):
        if self.host.scope != self.scope:
            return []
        return read_projection(self.host, self.application, session_id, run_id, response_id, text_sha256)["sources"]

    def resolve_source(self, session_id, run_id, response_id, text_sha256, source_ref):
        if self.host.scope != self.scope or type(source_ref) is not str or not SOURCE_REF.fullmatch(source_ref):
            return None
        return read_projection(self.host, self.application, session_id, run_id, response_id, text_sha256, source_ref)["url"]
