"""Read one delivered native Beichen reply without starting its Runner."""
from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import re
import sqlite3

from core.beichen_hub.contracts import (
    ActorKind, EventType, HubResponseKind, HubRunStatus, ResponseAttachmentItem,
    ResponseDeliveryStatus, ResponseTextItem, SessionScope, response_id_for_emission,
)
from core.beichen_hub.errors import HUB_STATE_DATABASE_FAILED
from core.beichen_hub.run_repository import is_native_default_run
from core.beichen_hub.state_store.config import RuntimeStateConfigStore
from core.beichen_hub.state_store.response_outbox import SQLiteResponseOutboxRepository
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from core.beichen_hub.xingshi_graph.codec import PayloadCodec


_DIGEST = re.compile(r"[a-f0-9]{64}")
_RUN = re.compile(r"run_[a-f0-9]{32}")
_RESPONSE = re.compile(r"resp_[a-f0-9]{32}")
_FINAL = re.compile(r"model:(inv_[a-f0-9]{32}):final")
_MAX_TEXT_UNITS = 160 * 1024  # LocalReplyDocument.MAX_LENGTH, in UTF-16 units
_UNAVAILABLE = (sqlite3.Error, OSError, ValueError, LookupError, RuntimeError)


def native_conversation_event(event, session_id):
    source, target = event.source, event.reply_target
    return (
        event.direct_user_interaction is True and event.actor.kind == ActorKind.USER
        and event.session.session_id == session_id and event.session.scope == SessionScope.DIRECT
        and event.session.thread_id is None and source.adapter == "native_frontend"
        and source.instance_id == "native-default" and source.module_id == "native.interaction.main"
        and source.metadata.get("mobile_workspace") is None
        and not any(event.metadata.get(key) for key in ("beichen_agent_task_feedback", "trusted_internal_event"))
        and target is not None and target.adapter == "native_frontend" and target.instance_id == "native-default"
        and target.address.get("session_id") == session_id
    )


def native_record_matches(record, expected, *, historical):
    root, trigger = record.root_event, record.trigger_event
    session_id = expected["desktop_session_id"]
    scope = root.source.metadata.get("beichen_trusted_host_scope")
    if (not isinstance(scope, dict) or not is_native_default_run(record, owner_id=expected["owner_id"])
            or not native_conversation_event(root, session_id) or not native_conversation_event(trigger, session_id)
            or root.event_type != EventType.MESSAGE or trigger.source.metadata.get("beichen_trusted_host_scope") != scope
            or trigger.actor != root.actor or trigger.session != root.session or trigger.reply_target != root.reply_target
            or record.native_response_closed_reason is not None
            or record.state.inbound_event_id != root.event_id):
        return False
    if trigger.event_type == EventType.MESSAGE:
        if trigger != root:
            return False
    elif (trigger.event_type != EventType.INTERACTION_RESPONSE
            or trigger.payload.run_id != record.state.run_id or trigger not in record.interaction_events):
        return False
    # A cold login re-proves the stable local owner and device, not an old
    # live execution grant. New operations still require the live generation.
    generation = scope["desktop_worker_generation"] if historical else expected["desktop_worker_generation"]
    return scope == {**expected, "desktop_worker_generation": generation}


class _ReplyReadDatabase:
    def __init__(self, connection):
        self.connection = connection

    def read_one(self, statement, parameters=()):
        return self.connection.execute(statement, parameters).fetchone()

    def read_all(self, statement, parameters=()):
        return self.connection.execute(statement, parameters).fetchall()


@contextmanager
def open_reply_evidence(path, root):
    path = path.resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("reply evidence outside the current workspace")
    named = str(path)
    if named.startswith("\\\\?\\"):
        named = named[4:]
    with closing(sqlite3.connect(Path(named).as_uri() + "?mode=ro", uri=True, timeout=0.25)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        yield _ReplyReadDatabase(connection)


def _confirm_reply(database, codec, expected, run_id, response_id, text_sha256):
    record = SQLiteRunRepository(database, codec).get(run_id)
    if (record.state.run_id != run_id or record.state.status != HubRunStatus.COMPLETED
            or record.state.completion_reason is not None
            or not native_record_matches(record, expected, historical=True)):
        return None
    # The outbox's indexed emission metadata and repository ACK are distinct.
    row = database.read_one("SELECT emission_key FROM response_outbox WHERE run_id=? AND response_id=?",
                            (run_id, response_id))
    emission = _FINAL.fullmatch(row["emission_key"]) if row is not None else None
    if (emission is None or record.state.current_invocation_id != emission[1]
            or response_id_for_emission(run_id, emission[0]) != response_id):
        return None
    delivery = SQLiteResponseOutboxRepository(database, codec).inspect(response_id)
    response, trigger = delivery.response, record.trigger_event
    if (response is None or delivery.status != ResponseDeliveryStatus.DELIVERED or delivery.sent_at is None
            or response.kind != HubResponseKind.FINAL or response.response_id != response_id or response.run_id != run_id
            or response.inbound_event_id != trigger.event_id or response.reply_target != trigger.reply_target
            or delivery.sent_at < response.created_at):
        return None
    for item in response.items:
        if isinstance(item, ResponseTextItem) and len(item.text) <= _MAX_TEXT_UNITS and item.text.strip():
            encoded = item.text.encode("utf-8")
            if len(item.text.encode("utf-16-le")) <= 2 * _MAX_TEXT_UNITS and sha256(encoded).hexdigest() == text_sha256:
                return record, response, emission[1], item.text
    return None


def _attachment_ids(response):
    descriptions = {}
    for item in response.items:
        if isinstance(item, ResponseAttachmentItem):
            attachment = item.attachment
            ref = attachment.attachment_id
            if descriptions.setdefault(ref, attachment) != attachment:
                descriptions[ref] = None
    return [ref for ref, attachment in descriptions.items() if attachment is not None]


def read_projection(host, application, session_id, run_id, response_id, text_sha256, source_ref=None):
    """Match one exact final text item; source and attachment hints grant no access."""
    empty = {"confirmed": False, "sources": [], "url": None, "attachment_ids": []}
    if (host is None or type(session_id) is not str or not 1 <= len(session_id) <= 128
            or not all(type(value) is str and pattern.fullmatch(value) for pattern, value in (
                (_RUN, run_id), (_RESPONSE, response_id), (_DIGEST, text_sha256)))):
        return empty
    identity, scope = host.identity, host.scope
    try:
        with identity.authenticated_operation():
            current = host.app

            def authorized():
                if (host._closed or host.identity is not identity or host.scope != scope or host.app is not current
                        or application is not None and application is not current):
                    return False
                identity.authorize(scope, action="mobile.runtime.boundary")
                return True

            if not authorized():
                return empty
            expected = host.governance.trusted_host_scope(session_id)
            root = host.database.path.parent.resolve()
            config = RuntimeStateConfigStore().load()
            state_path = root / config.data_directory / config.database
            codec = PayloadCodec(config.compression_threshold_bytes, corrupted_code=HUB_STATE_DATABASE_FAILED,
                                 corrupted_message="Stored conversation evidence is unavailable.")
            with open_reply_evidence(state_path, root) as database:
                known = _confirm_reply(database, codec, expected, run_id, response_id, text_sha256)
                if known is None:
                    return empty
                record, response, invocation_id, text = known
                sources = []
                if "[[cite:" in text:
                    try:
                        from mobile_web_citations import proven_web_sources
                        sources = proven_web_sources(current, root, database, codec, record, response, invocation_id, text)
                    except (*_UNAVAILABLE, ImportError):
                        # Missing optional web evidence cannot hide genuine
                        # final text or grant interactive permission.
                        pass
                attachment_ids = _attachment_ids(response)
            if not authorized():
                return empty
            url = (next((row["url"] for row in sources if row["source_ref"] == source_ref), None)
                   if type(source_ref) is str else None)
            return {"confirmed": True, "sources": sources, "url": url, "attachment_ids": attachment_ids}
    except _UNAVAILABLE:
        return empty
