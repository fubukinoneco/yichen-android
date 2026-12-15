"""Native-admitted workspace ingress and original response-outbox consumer."""
from __future__ import annotations

from datetime import datetime, timezone
from copy import deepcopy
from contextlib import contextmanager
import json
import threading
import time

from pydantic import ValidationError
from mobile_identity import MobileIdentityError

from core.beichen_hub.connectors.framework import FRAMEWORK_CONNECTOR_ID, FrameworkConnector
from core.beichen_hub.contracts import HubRunStatus, ResponseDeliveryStatus, StandardOutputAction, StandardTarget, StandardTargetKind
from core.beichen_hub.contracts.runtime import ModelFailureDiagnostic
from core.beichen_hub.errors import HubRuntimeError, HUB_RESPONSE_DELIVERY_LEASE_MISMATCH, HUB_RUN_NOT_FOUND

from .contracts import MobileWorkspaceError, WorkspaceEvent, canonical, digest, fail, fields, identifier
from .identity_port import authorize_session, authorize_issued_source, release_issued_sources, require_issued_source
from .origin_contracts import PDI_CLIENT_VERSION_V2, PDI_CLIENT_VERSION_V3, framework_message_from_issued
from .projection import WorkspaceIdentityProjectionPort
from .standard_adapter import WorkspaceInformationAdapter, inbound_event
from .store import WorkspaceStore
from .framework_settings import install_framework_settings, receive_authorization, receive_settings, require_receiving_enabled
from .framework_trigger import authored_framework_text
from .conversation_content import content_bundle, has_media, validate_content, legacy_body


_TERMINAL = frozenset({"completed", "failed", "cancelled", "timed_out"})
_SETTLED = frozenset({"delivered", "dead_letter", "publication_uncertain"})


class MobileWorkspaceRuntime:
    def __init__(self, owner):
        self.owner, self.host = owner, owner.formal_host
        self.store = WorkspaceStore(self.host)
        self._lock = threading.RLock()
        self._claims = {}
        self._terminal_diagnostic_cache = None
        self._closed = False

    def bind(self, application):
        install_framework_settings(application)
        from .feedback import WorkspaceFeedbackOwner
        self.feedback = WorkspaceFeedbackOwner(self, application)
        service = application.information_control
        WorkspaceInformationAdapter.bind(application, store=self.store, feedback=self.feedback)
        service._identity_port = WorkspaceIdentityProjectionPort(service._identity_port, self.store, feedback=self.feedback)
        self.host._workspace_store = self.store
        self.host._workspace_feedback = self.feedback
        from mobile_server_guest import MobileServerGuestRuntime
        self.server_guest = MobileServerGuestRuntime(self.owner, application)

    def server_guest_operation(self, operation, payload):
        if operation != "revoke":
            self._require_owner()
        return self.server_guest.operation(operation, payload)

    def _require_owner(self, *, execution=False):
        if (self._closed or self.owner.formal_host is not self.host
                or not self.owner._configuration_active or self.owner._close_failed
                or self.owner._runtime_cleanup_unknown):
            fail("execution_owner_unavailable")
        self.host.identity.authorize(self.host.scope, action="workspace.runtime")
        if execution:
            if not self.owner._started:
                fail("execution_not_prepared")
            self.owner.require_beichen_route()

    def owns_record(self, record):
        from mobile_server_guest_content import ADAPTER as SERVER_GUEST_ADAPTER
        if record.root_event.source.adapter == SERVER_GUEST_ADAPTER:
            return True
        if self.feedback.is_workspace_feedback(record.root_event):
            return True
        return self.store.owns_record(record)

    def meme_output_supported(self, record):
        if not self.store.owns_record(record):
            return False
        source = self.store.source_for_run(str(record.state.run_id))
        return bool(source is not None and source.origin_route_version == "pdi.desktop.v2"
            and source.public_output_version == 2 and source.issued is not None)

    def conversation_media(self, payload):
        names = {"session_handle", "response_id", "lease_id", "transport_epoch", "remote_address", "command"}
        fields(payload, names, names)
        command = payload["command"]
        if not isinstance(command, dict):
            fail("request_invalid")
        with self._lock, self.host.identity.authenticated_operation():
            self._require_owner()
            session = self._session(payload)
            response_id = identifier(payload["response_id"])
            lease = self._claims.get(response_id)
            row = self.store.claim(response_id)
            if (lease is None or lease.lease_id != payload["lease_id"]
                    or row["authority_json"] != canonical(self.store.authority(session))):
                fail("response_lease_scope_invalid")
            source = self.store.source_for_run(str(lease.response.run_id), recipient=session)
            if source is None or row["source_key"] != source.binding["source_key"]:
                fail("response_lease_scope_invalid")
            prepared = self._prepared(source, lease.response,
                self.owner.app.runtime.inspect_response(response_id).prepared_delivery)
            if not prepared.get("dispatch_fence_v1") or "dispatch_lease_id" in json.loads(row["delivery_json"]):
                fail("publication_outcome_unknown")
            if "media_sources" not in prepared:
                fail("media_source_invalid")
            if command.get("kind") == "capture":
                fields(command, {"kind", "media_index"}, {"kind", "media_index"})
                index = command["media_index"]
                sources = prepared["media_sources"]
                if type(index) is not int or not 0 <= index < len(sources):
                    fail("media_source_invalid")
                item = sources[index]
                command = {"kind": "capture", "binding": {"direction": "upload", "binding": {
                    "version": 1, "scope": source.issued.delivery.scope.model_dump(mode="json"),
                    "conversation_id": source.incoming["conversation"]["id"],
                    "publication": {"kind": "ai_reply", "publication_id": prepared["publication_id"],
                        "delivery": source.issued.delivery.model_dump(mode="json")}, "media_ref": item["media_ref"]}},
                    "local_path": item["local_path"]}
            elif command.get("kind") not in {"prepare", "decode", "binary"}:
                fail("request_invalid")
        # Native repeats identity, original session and exact task fences; no
        # Python auth/database lock spans H2 or source-byte reads.
        from .identity_port import conversation_media_call
        return conversation_media_call(self.host.identity, payload, command)

    def pending_workbench_feedback_reproofs(self, payload):
        fields(payload, {"session_handle", "limit"}, {"session_handle"})
        limit = payload.get("limit", 32)
        if type(limit) is not int or not 1 <= limit <= 32:
            fail("request_invalid")
        with self.host.identity.authenticated_operation():
            self._require_owner()
            return self.feedback.pending(self._session(payload), limit=limit)

    def prepare_workbench_feedback(self, payload):
        names = {"session_handle", "source_handle", "task_id", "owner_run_id", "feedback_run_id"}
        fields(payload, names, names)
        # The original pump takes this lock before native auth. Do not invert
        # that order or wait while the native owner is pinned.
        pump_lock = self.feedback.gateway._pump_lock
        if not pump_lock.acquire(blocking=False):
            fail("feedback_busy")
        try:
            with self.host.identity.authenticated_operation():
                self._require_owner()
                session = self._session(payload)
                handle = identifier(payload["source_handle"])
                try:
                    task_id, owner_id = identifier(payload["task_id"]), identifier(payload["owner_run_id"])
                    run_id = None if payload["feedback_run_id"] is None else identifier(payload["feedback_run_id"])
                    captured = authorize_issued_source(self.host.identity, session, handle)
                    return self.feedback.prepare(session, captured, task_id=task_id,
                        owner_run_id=owner_id, feedback_run_id=run_id)
                finally:
                    release_issued_sources(self.host.identity, session, [handle])
        finally:
            pump_lock.release()

    def _session(self, payload):
        session = authorize_session(self.host.identity, identifier(payload["session_handle"]))
        authority = self.store.authority(session)
        if (authority["local_person_id"] != self.host.scope.person_id
                or authority["auth_generation"] != self.host.scope.auth_generation
                or authority["auth_session_id"] != self.host.scope.auth_session_id):
            fail("scope_changed")
        return session

    def receive_events(self, payload):
        fields(payload, {"session_handle", "events", "source_handles", "hydrated_sources"}, {"session_handle"})
        accepted, rejected, pending = [], [], False
        with self._lock, self.host.identity.authenticated_operation():
            self._require_owner(execution=True)
            session = self._session(payload)
            if session.client_version == PDI_CLIENT_VERSION_V3:
                return self._receive_v3(payload, session)
            fields(payload, {"session_handle", "events"}, {"session_handle", "events"})
            if not isinstance(payload["events"], list) or len(payload["events"]) > 40:
                fail("request_invalid")
            require_receiving_enabled(self.host)
            self.store.require_admission(session)
            valid, seen, conflicts = [], {}, set()
            for raw in payload["events"]:
                event_id = raw.get("event_id") if isinstance(raw, dict) else None
                try:
                    incoming = WorkspaceEvent.model_validate(raw)
                except (ValidationError, MobileWorkspaceError, UnicodeError):
                    rejected.append({"event_id": event_id if isinstance(event_id, str) else None,
                        "code": "workspace.event_invalid", "retryable": False})
                    continue
                encoded = canonical(incoming.model_dump(mode="json"))
                if incoming.event_id in seen:
                    if seen[incoming.event_id] != encoded:
                        conflicts.add(incoming.event_id)
                    continue
                seen[incoming.event_id] = encoded
                valid.append(incoming)
            for incoming in valid:
                if incoming.event_id in conflicts:
                    rejected.append({"event_id": incoming.event_id, "code": "workspace.event_conflict", "retryable": False})
                    continue
                try:
                    self._session(payload)
                    self.store.require_admission(session)
                    binding = self.store.prepare(session, incoming)
                    existing = self.store.existing(binding, session)
                    if existing is not None:
                        accepted.append(incoming.event_id)
                        # This is a durable receipt read, not an execution resume.
                        # Only a same-generation live run belongs in current polling.
                        if existing.authority == self.store.authority(session):
                            self.owner.runs.add(existing.run_id)
                            status = self.owner.app.runtime_state.run_repository.get(existing.run_id).state.status.value
                            pending = pending or status not in _TERMINAL
                        continue
                    session_id = "framework:" + session.source_workspace_id + ":" + incoming.conversation.kind + ":" + incoming.conversation.id
                    event = inbound_event(incoming, session, framework=self.owner.app.framework_channel,
                        binding=binding, trusted_host_scope=self.host.governance.trusted_host_scope(session_id))
                    event = self.store.bind_event(binding, event)

                    def accepted_hook(result):
                        self._session(payload)
                        self.store.require_admission(session)
                        if result.accepted is not True:
                            fail("admission_not_accepted")
                        self.store.accepted(binding, str(result.run_id))

                    result = self.owner.app.runtime.submit_event_with_acceptance(event, on_accepted=accepted_hook)
                    if result.accepted is not True:
                        fail("admission_not_accepted")
                    accepted.append(incoming.event_id)
                    self.owner.runs.add(str(result.run_id))
                    pending = pending or result.current_status.value not in _TERMINAL
                except HubRuntimeError as error:
                    rejected.append({"event_id": incoming.event_id, "code": error.code, "retryable": error.retryable})
                except MobileWorkspaceError as error:
                    rejected.append({"event_id": incoming.event_id, "code": error.code,
                        "retryable": error.code == "workspace.admission_capacity_exhausted"})
            if accepted:
                self.owner._publish_automatic_activity()
        return {"accepted_event_ids": accepted, "accepted_count": len(accepted),
            "execution_pending": pending, "rejected": rejected}

    def _receive_v3(self, payload, session):
        fields(payload, {"session_handle", "source_handles", "hydrated_sources"}, {"session_handle", "source_handles"})
        handles = payload["source_handles"]
        if type(handles) is not list or len(handles) > 40 or any(type(item) is not str for item in handles):
            fail("request_invalid")
        handles = list(dict.fromkeys(identifier(item) for item in handles))
        accepted, rejected, pending = [], [], False
        try:
            from .inbound_media import index_hydrated_sources, issued_content, ordered_payload_parts
            hydrated = index_hydrated_sources(payload, handles)
            valid, seen, conflicts = [], {}, set()
            for handle in handles:
                try:
                    captured = authorize_issued_source(self.host.identity, session, handle)
                    issued = captured.issued
                    key = (self.store.source_key(self.store.authority(session, captured)), issued.event.event_id)
                    content = issued_content(captured, hydrated.get(handle))
                    encoded = canonical({"source": issued.model_dump(mode="json"), "content": content})
                    if key in seen:
                        if seen[key] != encoded:
                            conflicts.add(key)
                        continue
                    seen[key] = encoded
                    valid.append((key, captured, content))
                except (MobileIdentityError, MobileWorkspaceError) as error:
                    rejected.append({"event_id": None, "code": error.code, "retryable": False})
            for key, captured, content in valid:
                incoming = captured.issued.event
                try:
                    require_receiving_enabled(self.host)
                    if key in conflicts:
                        fail("event_conflict")
                    if self._session(payload) is not session:
                        fail("scope_changed")
                    require_issued_source(self.host.identity, session, captured)
                    if incoming.actor.kind == "bot" and (incoming.conversation.kind == "direct"
                            or incoming.origin.source_ref == captured.issued.delivery.target_source_ref):
                        fail("bot_route_unsupported")
                    binding = self.store.prepare(session, incoming, issued_authority=captured)
                    if captured.verified_native_creator:
                        self.store.authorize_native_creator_admission(binding, session, captured)
                    existing = self.store.existing(binding, session)
                    if existing is not None:
                        from mobile_media_payload_cache import bind_workspace_run
                        bind_workspace_run(self.owner, content, incoming,
                            framework_message_from_issued(captured.issued, host_source_ref=captured.host_source_ref).workspace_id,
                            existing.run_id)
                        if (existing.authority["auth_generation"] == session.auth_generation
                                and existing.authority["auth_session_id"] == session.auth_session_id):
                            self.owner.runs.add(existing.run_id)
                            status = self.owner.app.runtime_state.run_repository.get(existing.run_id).state.status.value
                            pending = pending or status not in _TERMINAL
                    else:
                        parts = ordered_payload_parts(content, captured, root=self.owner.root,
                            max_inline_bytes=self.owner.app.llm_core_runtime.runtime_config.media.max_inline_bytes)
                        message = framework_message_from_issued(captured.issued, host_source_ref=captured.host_source_ref)
                        session_id = "framework:" + message.workspace_id + ":" + incoming.conversation.kind + ":" + incoming.conversation.id
                        event = inbound_event(incoming, session, framework=self.owner.app.framework_channel,
                            binding=binding, trusted_host_scope=self.host.governance.trusted_host_scope(session_id),
                            framework_message=message, payload_parts=parts,
                            trigger_text=authored_framework_text(content) if content is not None else None)
                        event = self.store.bind_event(binding, event)
                        if captured.verified_native_creator:
                            self.store.authorize_native_creator_admission(binding, session, captured, event=event)

                        def accepted_hook(result):
                            require_receiving_enabled(self.host)
                            if self._session(payload) is not session:
                                fail("scope_changed")
                            require_issued_source(self.host.identity, session, captured)
                            if result.accepted is not True:
                                fail("admission_not_accepted")
                            if captured.verified_native_creator:
                                self.store.authorize_native_creator_admission(binding, session, captured,
                                    event=event, run_id=str(result.run_id))
                            self.store.accepted(binding, str(result.run_id))
                            from mobile_media_payload_cache import bind_workspace_run
                            bind_workspace_run(self.owner, content, incoming, message.workspace_id, result.run_id)

                        result = self.owner.app.runtime.submit_event_with_acceptance(event, on_accepted=accepted_hook)
                        if result.accepted is not True:
                            fail("admission_not_accepted")
                        self.owner.runs.add(str(result.run_id))
                        pending = pending or result.current_status.value not in _TERMINAL
                    accepted.append(captured.issued.delivery.model_dump(mode="json"))
                except HubRuntimeError as error:
                    rejected.append({"event_id": incoming.event_id, "code": error.code, "retryable": error.retryable})
                except (MobileWorkspaceError, MobileIdentityError) as error:
                    rejected.append({"event_id": incoming.event_id, "code": error.code,
                        "retryable": error.code == "workspace.admission_capacity_exhausted"})
            if accepted:
                self.owner._publish_automatic_activity()
            return {"accepted_deliveries": accepted, "accepted_event_ids": [item["event_id"] for item in accepted],
                "accepted_count": len(accepted), "execution_pending": pending, "rejected": rejected}
        finally:
            release_issued_sources(self.host.identity, session, handles)

    @staticmethod
    def _publication_id(source, response):
        if source.origin_route_version is not None:
            return "pdi-ai-" + digest([source.origin_route_version, source.authority["local_workspace_key"],
                source.binding["source_key"], str(response.response_id)])
        return "pdi-ai-" + digest([source.authority["local_workspace_key"],
            source.binding["source_key"], str(response.response_id)])

    def _output(self, source, response):
        publication = self._publication_id(source, response)
        if has_media(response):
            if source.origin_route_version != "pdi.desktop.v2" or source.public_output_version != 2:
                fail("media_publication_unsupported")
            content, _ = content_bundle(response, publication)
            output = {"version": 1, "content": content}
            if len(canonical(output).encode("utf-8")) > 160_000:
                fail("media_content_invalid")
            return publication, output, digest(output)
        action = FrameworkConnector().bridge.response_to_output_action(response)
        if action.payload_refs or any(part.part_type.value not in {"text", "system_hint"} for part in action.payload_parts):
            fail("outbound_payload_unsupported")
        output = action.model_dump(mode="json")
        if source.public_output_version == 2:
            if output["connector_id"] not in {"yichen_framework", FRAMEWORK_CONNECTOR_ID}:
                fail("outbound_connector_unsupported")
            output["connector_id"] = FRAMEWORK_CONNECTOR_ID
        elif source.public_output_version != 1:
            fail("publication_version_unsupported")
        # The wire case is a public correlation ID, not the local execution run.
        # Preserve factory-shaped IDs while making retries independent of the
        # converter's randomly generated action/part IDs.
        output["case_id"] = "run_" + digest(["pdi.external.case.v1", publication])[:32]
        output["action_id"] = "sout_" + digest(["pdi.external.action.v1", publication])[:32]
        output["metadata"] = {"response_kind": response.kind.value, "sequence": response.sequence}
        output["target"]["metadata"] = {}
        address = output["target"]["address"]
        output["target"]["address"] = {name: address[name] for name in (
            "workspace_id", "transport", "conversation_id", "account_id", "session_id", "scope",
            "actor_id", "actor_display_name") if name in address}
        for index, part in enumerate(output["payload_parts"]):
            part["part_id"] = "part_" + digest(["pdi.external.part.v1", publication, index])[:32]
            # Original error details are local diagnostics, not public content.
            part["metadata"] = {name: part["metadata"][name] for name in ("status", "code", "retryable")
                if name in part["metadata"]}
        output = StandardOutputAction.model_validate(output).model_dump(mode="json")
        return publication, output, digest(output)

    def _prepared(self, source, response, prepared):
        expected = self._preparation_fields(source, response)
        names = set(expected) | {"output", "output_sha256"}
        if isinstance(prepared, dict) and "dispatch_fence_v1" in prepared:
            if prepared["dispatch_fence_v1"] is not True:
                fail("publication_preparation_invalid")
            names.add("dispatch_fence_v1")
        media = isinstance(prepared, dict) and isinstance(prepared.get("output"), dict) \
            and set(prepared["output"]) == {"version", "content"}
        if media:
            names.add("media_sources")
        if (not isinstance(prepared, dict) or set(prepared) != names
                or type(prepared.get("public_output_version")) is not int
                or any(prepared[name] != value for name, value in expected.items())):
            fail("publication_preparation_invalid")
        if media:
            if (source.origin_route_version != "pdi.desktop.v2" or source.public_output_version != 2
                    or type(prepared["output"]["version"]) is not int or prepared["output"]["version"] != 1):
                fail("publication_preparation_invalid")
            validate_content(prepared["output"]["content"])
            content, sources = content_bundle(response, expected["publication_id"])
            if (prepared["output"] != {"version": 1, "content": content}
                    or prepared["media_sources"] != sources
                    or digest(prepared["output"]) != prepared["output_sha256"]
                    or len(canonical(prepared["output"]).encode("utf-8")) > 160_000):
                fail("publication_preparation_invalid")
            return deepcopy(prepared)
        try:
            output = StandardOutputAction.model_validate(prepared["output"]).model_dump(mode="json")
        except (ValidationError, TypeError, ValueError):
            fail("publication_preparation_invalid")
        address = output["target"]["address"]
        if (output != prepared["output"] or digest(output) != prepared["output_sha256"]
                or address.get("workspace_id") != source.workspace_id
                or address.get("conversation_id") != expected["conversation_id"]
                or address.get("account_id") != source.incoming["actor"]["account_id"]
                or (source.public_output_version == 2 and output["connector_id"] != FRAMEWORK_CONNECTOR_ID)):
            fail("publication_preparation_invalid")
        if source.origin_route_version is not None:
            self._validate_origin_output(source, response, output, expected["publication_id"])
        return deepcopy(prepared)

    def _preparation_fields(self, source, response):
        expected = {"schema": "android.workspace.public_output.v1",
            "public_output_version": source.public_output_version,
            "source_key": source.binding["source_key"], "response_id": str(response.response_id),
            "event_id": source.incoming["event_id"], "conversation_id": source.incoming["conversation"]["id"],
            "publication_id": self._publication_id(source, response)}
        if source.origin_route_version is not None:
            expected.update(schema="android.workspace.public_output.v2", origin_route_version=source.origin_route_version,
                framework_route=source.framework_route.model_dump(mode="json"), directory_revision=source.issued.directory_revision)
        return expected

    @staticmethod
    def _validate_origin_output(source, response, output, publication):
        frame = source.framework_message
        session_id = "framework:" + frame.workspace_id + ":" + frame.conversation_kind + ":" + frame.conversation_id
        address = output["target"]["address"]
        expected_address = {"workspace_id": frame.workspace_id, "transport": frame.origin.kind,
            "conversation_id": frame.conversation_id, "account_id": frame.account_id,
            "session_id": session_id, "scope": frame.conversation_kind,
            "actor_id": frame.account_id, "actor_display_name": frame.account_name}
        expected_target = StandardTarget(kind=StandardTargetKind.GROUP_SESSION if frame.conversation_kind == "group"
            else StandardTargetKind.DIRECT_SESSION, target_id=session_id, address=expected_address).model_dump(mode="json")
        if (address != expected_address or output["target"] != expected_target
                or output["connector_id"] != FRAMEWORK_CONNECTOR_ID or output["payload_refs"]
                or output["case_id"] != "run_" + digest(["pdi.external.case.v1", publication])[:32]
                or output["action_id"] != "sout_" + digest(["pdi.external.action.v1", publication])[:32]
                or output["send_policy"] != {} or output["memory_policy"] != "write" or output["tags"] != []
                or output["metadata"] != {"response_kind": response.kind.value, "sequence": response.sequence}):
            fail("publication_preparation_invalid")
        for index, part in enumerate(output["payload_parts"]):
            if (part["part_id"] != "part_" + digest(["pdi.external.part.v1", publication, index])[:32]
                    or part["part_type"] not in {"text", "system_hint"}
                    or any(part[name] is not None for name in ("asset_ref", "attachment", "mime_type",
                        "duration_seconds", "size_bytes", "alt_text", "transcript"))
                    or set(part["metadata"]) - {"status", "code", "retryable"}):
                fail("publication_preparation_invalid")

    def _preparation(self, source, delivery):
        response = delivery.response
        current = self.owner.app.runtime.inspect_response(str(response.response_id))
        if current.prepared_delivery is not None:
            return self._prepared(source, response, current.prepared_delivery)
        publication, output, output_hash = self._output(source, response)
        existing = self.store.claim(str(response.response_id), required=False)
        if existing is not None and (existing["source_key"] != source.binding["source_key"]
                or existing["publication_id"] != publication or existing["output_sha256"] != output_hash):
            fail("publication_conflict")
        prepared = {**self._preparation_fields(source, response), "output": output, "output_sha256": output_hash}
        # Old frozen preparations (and earlier claims) never tracked dispatch.
        # Only a fresh output can be known to have no prior publication attempt.
        if existing is None:
            prepared["dispatch_fence_v1"] = True
        if set(output) == {"version", "content"}:
            _, prepared["media_sources"] = content_bundle(response, publication)
        self._prepared(source, response, prepared)
        # The original outbox, not its temporary lease cache, owns frozen publication bytes.
        saved = self.owner.app.runtime.save_response_preparation(response.response_id,
            consumer_id=delivery.consumer_id, lease_id=delivery.lease_id, prepared_delivery=prepared)
        return self._prepared(source, response, saved.prepared_delivery)

    def _projection(self, source, delivery, authority):
        response = delivery.response
        prepared = self._preparation(source, delivery)
        publication, output = prepared["publication_id"], prepared["output"]
        output_hash, dispatch_started = self.store.save_claim(source, delivery, output, publication, authority)
        return {"response_id": str(response.response_id), "lease_id": delivery.lease_id,
            "publication_id": publication, "event_id": source.incoming["event_id"],
            "conversation_id": source.incoming["conversation"]["id"], "output": output, "output_sha256": output_hash,
            "receipt_only": dispatch_started or not prepared.get("dispatch_fence_v1"),
            **({"origin_route_version": source.origin_route_version,
                "delivery": source.issued.delivery.model_dump(mode="json")} if source.origin_route_version is not None else {}),
            **({"media_sources": deepcopy(prepared["media_sources"])} if "media_sources" in prepared else {}),
            **({"legacy_unsupported": True} if source.public_output_version == 1
                and output["connector_id"] != FRAMEWORK_CONNECTOR_ID else {})}

    def claim_outbound(self, payload):
        fields(payload, {"session_handle", "limit"}, {"session_handle"})
        limit = payload.get("limit", 16)
        if type(limit) is not int or not 1 <= limit <= 16:
            fail("request_invalid")
        items, blocked = [], []
        with self._lock, self.host.identity.authenticated_operation():
            self._require_owner()
            session = self._session(payload)
            authority = self.store.authority(session)
            source_key = self.store.source_key(authority)
            consumer = "android-workspace:" + digest([source_key, authority["auth_generation"], authority["auth_session_id"]])
            now = datetime.now(timezone.utc)
            for response_id, delivery in tuple(self._claims.items()):
                if delivery.lease_expires_at <= now:
                    self._claims.pop(response_id, None)
                    continue
                row = self.store.claim(response_id)
                if row["authority_json"] == canonical(authority) and len(items) < limit:
                    source = self.store.source_for_run(str(delivery.response.run_id), recipient=session)
                    if source is None or row["source_key"] != source.binding["source_key"]:
                        fail("response_lease_scope_invalid")
                    items.append(self._projection(source, delivery, authority))
            pruned = False
            for run_id in self.store.pending_runs(session):
                if len(items) >= limit:
                    break
                try:
                    record = self.owner.app.runtime_state.run_repository.get(run_id)
                except HubRuntimeError as error:
                    if error.code != HUB_RUN_NOT_FOUND:
                        raise
                    if not pruned:
                        self.store.prune_deleted_runs()
                        pruned = True
                    continue
                source = self.store.source_for_run(run_id, recipient=session)
                deliveries = self.owner.app.runtime.claim_responses(adapter="yichen_framework",
                    instance_id=source.workspace_id, consumer_id=consumer,
                    run_id=run_id, limit=limit - len(items), lease_seconds=120)
                for delivery in deliveries:
                    target = delivery.response.reply_target
                    if (source is None or target.adapter != "yichen_framework"
                            or target.instance_id != source.workspace_id
                            or target.address.get("conversation_id") != source.incoming["conversation"]["id"]
                            or target.address.get("account_id") != source.incoming["actor"]["account_id"]):
                        self.owner.app.runtime.nack_response(delivery.response.response_id,
                            consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
                            retryable=False, error_code="workspace.outbound_scope_invalid")
                        fail("outbound_scope_invalid")
                    if (delivery.response.inbound_event_id != record.root_event.event_id
                            or target != record.root_event.reply_target):
                        self.owner.app.runtime.nack_response(delivery.response.response_id,
                            consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
                            retryable=False, error_code="workspace.outbound_scope_invalid")
                        fail("outbound_scope_invalid")
                    try:
                        projected = self._projection(source, delivery, authority)
                    except MobileWorkspaceError as error:
                        retryable = error.code == "workspace.response_claim_capacity_exhausted"
                        self.owner.app.runtime.nack_response(delivery.response.response_id,
                            consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
                            retryable=retryable, error_code=error.code,
                            retry_delay_seconds=5 if retryable else 0)
                        blocked.append({"response_id": str(delivery.response.response_id), "code": error.code})
                        continue
                    self._claims[str(delivery.response.response_id)] = delivery
                    items.append(projected)
                if record.state.status.value in _TERMINAL and all(item.status.value in _SETTLED
                        for item in self.owner.app.runtime.inspect_run_responses(run_id)):
                    self.store.complete(run_id)
            health = self._owner_diagnostics()
            diagnostics = self._terminal_diagnostics(session, health)
        return {"deliveries": items, "blocked": blocked, "owner_health": health,
            "terminal_diagnostics": diagnostics}

    def _terminal_diagnostics(self, session, health):
        # Local-only, bounded observations. Never export response items or free-form metadata.
        if not health.get("available"):
            self._terminal_diagnostic_cache = None
            return {"available": False, "error_code": "workspace.terminal_diagnostics_unavailable"}
        key = digest([self.store.authority(session), health["run_counts"], health["outbox_counts"]])
        cached = self._terminal_diagnostic_cache
        now = time.monotonic()
        if cached is not None and cached[0] == key and 0 <= now - cached[1] < 30:
            return deepcopy(cached[2])
        try:
            entries = []
            for delivery in self.owner.app.runtime_state.response_outbox.list_terminal(limit=16):
                response = delivery.response
                if response is None or response.reply_target.adapter != "yichen_framework" \
                        or (session.client_version != PDI_CLIENT_VERSION_V3 and response.reply_target.instance_id != session.source_workspace_id):
                    continue
                try:
                    source = self.store.source_for_run(str(response.run_id), recipient=session)
                except MobileWorkspaceError as error:
                    if error.code == "workspace.delivery_source_changed":
                        continue
                    raise
                if source is None:
                    continue
                root = self.owner.app.runtime_state.run_repository.get(str(response.run_id)).root_event
                if (response.inbound_event_id != root.event_id or response.reply_target != root.reply_target):
                    raise ValueError("Original response route mismatch")
                entry = {"run_id": str(response.run_id), "response_id": str(response.response_id),
                    "event_id": source.incoming["event_id"], "conversation_id": source.incoming["conversation"]["id"],
                    "source_device_id": session.source_device_id, "source_workspace_id": session.source_workspace_id,
                    "status": delivery.status.value, "model_failure_diagnostic_available": False,
                    "failure_detail_source": "unavailable", "last_checked_at_unix_ms": self.host.now()}
                raw = response.metadata.get("model_failure_diagnostic")
                if raw is not None:
                    try:
                        diagnostic = ModelFailureDiagnostic.model_validate(raw, strict=True).model_dump(mode="json")
                    except (ValidationError, TypeError, ValueError):
                        entry["error_code"] = "workspace.model_failure_diagnostic_invalid"
                    else:
                        entry.update(diagnostic)
                        entry["model_failure_diagnostic_available"] = True
                        entry["failure_detail_source"] = "llm_terminal_event_v1"
                entries.append(entry)
            result = {"available": True, "status": "bounded_terminal_snapshot",
                "last_checked_at_unix_ms": self.host.now(),
                "scan_limit": 16, "entries": entries}
        except Exception:
            result = {"available": False, "error_code": "workspace.terminal_diagnostics_unavailable"}
        self._terminal_diagnostic_cache = (key, now, deepcopy(result))
        return result

    def _owner_diagnostics(self):
        try:
            runs = self.owner.app.runtime_state.run_repository.status_counts()
            outbox = self.owner.app.runtime_state.response_outbox.health()
            run_names = {status.value for status in HubRunStatus}
            if set(runs) - run_names or outbox.get("status") != "healthy":
                raise ValueError("Original owner summary unavailable")
            run_counts = {name: runs.get(name, 0) for name in run_names}
            outbox_counts = {status.value: outbox[status.value] for status in ResponseDeliveryStatus}
            if any(type(count) is not int or count < 0 for count in (*run_counts.values(), *outbox_counts.values())):
                raise ValueError("Original owner count invalid")
            activity = getattr(self.owner, "_automatic_activity_count", None)
            result = {"available": True, "owner_state": "running" if self.owner._started else "closed",
                "observed_at_unix_ms": self.host.now(), "run_counts": run_counts, "outbox_counts": outbox_counts,
                "execution_activity_available": callable(activity)}
            if callable(activity):
                count = activity()
                if type(count) is not int or count < 0:
                    raise ValueError("Original execution activity unavailable")
                result["execution_activity_count"] = count
            return result
        except Exception:
            # Diagnostics never admit work or convert an unavailable observation into zero.
            return {"available": False, "error_code": "workspace.owner_diagnostics_unavailable"}

    def _bound_outbound_claim(self, session, row, current, lease_id):
        lease = json.loads(row["delivery_json"])
        if (row["authority_json"] != canonical(self.store.authority(session))
                or lease["lease_id"] != lease_id or current.response is None
                or str(current.response.run_id) != lease["run_id"]):
            fail("response_lease_scope_invalid")
        source = self.store.source_for_run(lease["run_id"], recipient=session)
        if (source is None or row["event_id"] != source.incoming["event_id"]
                or row["source_key"] != source.binding["source_key"]):
            fail("response_lease_scope_invalid")
        return source, lease

    def begin_outbound_publication(self, payload):
        names = {"session_handle", "response_id", "lease_id", "publication_receipt", "output_sha256"}
        fields(payload, names, names)
        response_id, lease_id = identifier(payload["response_id"]), identifier(payload["lease_id"])
        with self._lock, self.host.identity.authenticated_operation():
            self._require_owner()
            session = self._session(payload)
            row = self.store.claim(response_id)
            current = self.owner.app.runtime.inspect_response(response_id)
            source, lease = self._bound_outbound_claim(session, row, current, lease_id)
            cached = self._claims.get(response_id)
            if (cached is None or cached.lease_id != lease_id or current.status.value != "leased"
                    or cached.lease_expires_at <= datetime.now(timezone.utc)):
                fail("response_lease_scope_invalid")
            prepared = self._prepared(source, current.response, current.prepared_delivery)
            expected = {"status": "not_found", "publication_id": row["publication_id"]}
            if source.origin_route_version is not None:
                expected["delivery"] = source.issued.delivery.model_dump(mode="json")
            if (payload["publication_receipt"] != expected or prepared["publication_id"] != row["publication_id"]
                    or prepared["output_sha256"] != row["output_sha256"]
                    or payload["output_sha256"] != row["output_sha256"]):
                fail("publication_receipt_invalid")
            if (not prepared.get("dispatch_fence_v1")
                    or (source.public_output_version == 1 and prepared["output"]["connector_id"] != FRAMEWORK_CONNECTOR_ID)):
                return {"dispatch_started": False}
            return {"dispatch_started": self.store.begin_claim_dispatch(row, lease)}

    def settle_outbound(self, payload):
        fields(payload, {"session_handle", "response_id", "lease_id", "accepted", "publication_receipt", "error_code"},
            {"session_handle", "response_id", "lease_id", "accepted"})
        if type(payload["accepted"]) is not bool:
            fail("request_invalid")
        response_id, lease_id = identifier(payload["response_id"]), identifier(payload["lease_id"])
        with self._lock, self.host.identity.authenticated_operation():
            self._require_owner()
            session = self._session(payload)
            row = self.store.claim(response_id, required=False)
            current = self.owner.app.runtime.inspect_response(response_id)
            if row is None:
                if not payload["accepted"] or current.status.value != "delivered" or current.response is None:
                    fail("response_lease_unknown")
                source = self.store.source_for_run(str(current.response.run_id), recipient=session)
                if source is None:
                    fail("response_lease_scope_invalid")
                if current.prepared_delivery is not None:
                    prepared = self._prepared(source, current.response, current.prepared_delivery)
                    publication, output_hash = prepared["publication_id"], prepared["output_sha256"]
                elif source.public_output_version == 1:
                    # Historical delivered responses predate durable preparation; only the pinned legacy transform applies.
                    publication, _, output_hash = self._output(source, current.response)
                else:
                    fail("publication_preparation_invalid")
                expected = {"publication_id": publication, "source_workspace_id": session.source_workspace_id,
                    "source_device_id": session.source_device_id, "event_id": source.incoming["event_id"],
                    "conversation_id": source.incoming["conversation"]["id"], "output_sha256": output_hash}
                lease = None
            else:
                source, lease = self._bound_outbound_claim(session, row, current, lease_id)
                expected = {"publication_id": row["publication_id"], "source_workspace_id": session.source_workspace_id,
                    "source_device_id": session.source_device_id, "event_id": row["event_id"],
                    "conversation_id": source.incoming["conversation"]["id"], "output_sha256": row["output_sha256"]}
            if source.origin_route_version is not None:
                expected["delivery"] = source.issued.delivery.model_dump(mode="json")
            settlement = current
            if payload["accepted"]:
                if "error_code" in payload:
                    fail("request_invalid")
                receipt = payload.get("publication_receipt")
                names = {"publication_id", "receipt_id", "source_workspace_id", "source_device_id",
                    "event_id", "conversation_id", "output_sha256"}
                if source.origin_route_version is not None:
                    names.add("delivery")
                fields(receipt, names | {"status"}, names)
                if receipt.get("status", "published") != "published":
                    fail("publication_receipt_invalid")
                identifier(receipt["receipt_id"])
                if any(receipt[name] != value for name, value in expected.items()):
                    fail("publication_receipt_invalid")
                if current.status.value != "delivered":
                    settlement = self.owner.app.runtime.ack_response(response_id, consumer_id=lease["consumer_id"], lease_id=lease_id)
            else:
                legacy = payload.get("error_code") == "workspace.legacy_publication_unsupported"
                if legacy:
                    prepared = self._prepared(source, current.response, current.prepared_delivery)
                    receipt = payload.get("publication_receipt")
                    fields(receipt, {"status", "publication_id"}, {"status", "publication_id"})
                    if (source.public_output_version != 1
                            or prepared["output"]["connector_id"] == FRAMEWORK_CONNECTOR_ID
                            or prepared["output_sha256"] != expected["output_sha256"]
                            or receipt["status"] != "not_found"
                            or receipt["publication_id"] != expected["publication_id"]):
                        fail("publication_outcome_unknown")
                else:
                    dispatch = lease.get("dispatch_lease_id")
                    code = payload.get("error_code")
                    proved_no_effect = (code == "workspace.transport_not_published" if dispatch is None else
                        code == "workspace.transport_dispatch_no_effect" and dispatch == lease_id)
                    if ("publication_receipt" in payload or
                            not self._prepared(source, current.response, current.prepared_delivery).get("dispatch_fence_v1")
                            or not proved_no_effect):
                        fail("publication_outcome_unknown")
                settlement = self.owner.app.runtime.nack_response(response_id, consumer_id=lease["consumer_id"], lease_id=lease_id,
                    retryable=not legacy, error_code=payload["error_code"], retry_delay_seconds=0 if legacy else 5)
            self.store.release_claim(response_id)
            self._claims.pop(response_id, None)
            self.owner._publish_automatic_activity()
            settle_media = getattr(self.owner, "_settle_media_payloads", None)
            if callable(settle_media):
                settle_media()
        return {"settled": True, "accepted": payload["accepted"], "response_id": response_id,
            "run_id": str(current.response.run_id), "publication_id": expected["publication_id"],
            "output_sha256": expected["output_sha256"], "status": settlement.status.value, "error_code": settlement.error_code}

    def close(self):
        with self._lock:
            self._closed = True
            self.server_guest.close()
            self.feedback.close()
            for delivery in tuple(self._claims.values()):
                try:
                    self.owner.app.runtime.nack_response(delivery.response.response_id,
                        consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
                        retryable=True, error_code="workspace.consumer_closed", retry_delay_seconds=0)
                except HubRuntimeError as error:
                    if error.code != HUB_RESPONSE_DELIVERY_LEASE_MISMATCH:
                        raise
                self.store.release_claim(str(delivery.response.response_id), keep_dispatch=True)
            self._claims.clear()


@contextmanager
def _activation_owner(owner, host):
    runtime = getattr(owner, "workspace_runtime", None) if owner is not None else None
    if owner is not None and (getattr(owner, "formal_host", None) is not host or runtime is None or runtime.host is not host):
        fail("execution_owner_unavailable")
    acquired = runtime is not None and runtime._lock.acquire(blocking=False)
    if runtime is not None and not acquired:
        fail("activation_busy")
    try:
        yield runtime.store if runtime is not None else WorkspaceStore(host)
    finally:
        if acquired:
            runtime._lock.release()


def operation(host, owner, operation, payload):
    if operation == "conversation_file_human":
        names = {"session_handle", "transport_epoch", "remote_address", "command", "request"}
        fields(payload, names, names)
        request, command = payload["request"], payload["command"]
        names = {"version", "request", "files"}
        fields(request, names, names)
        if type(request["version"]) is not int or request["version"] != 1:
            fail("file_source_invalid")
        original = request["request"]
        names = {"conversation_id", "mutation_id", "body", "author"}
        fields(original, names | {"reply_to_message_id"}, names)
        if "reply_to_message_id" in original and (type(original["reply_to_message_id"]) is not str
                or len(original["reply_to_message_id"]) != 32
                or any(ch not in "0123456789abcdef" for ch in original["reply_to_message_id"])):
            fail("file_source_invalid")
        files = request["files"]
        if (not isinstance(files, list) or not 1 <= len(files) <= 4 or not isinstance(original["body"], str)
                or not isinstance(command, dict)):
            fail("file_source_invalid")
        mutation = original["mutation_id"]
        if type(mutation) is not str or len(mutation) != 32 or any(ch not in "0123456789abcdef" for ch in mutation):
            fail("file_source_invalid")
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.human.media")
            session = authorize_session(host.identity, identifier(payload["session_handle"]))
            if session.client_version != PDI_CLIENT_VERSION_V3:
                fail("file_publication_unsupported")
        if command.get("kind") == "capture":
            fields(command, {"kind", "media_index"}, {"kind", "media_index"})
            index = command["media_index"]
            if type(index) is not int or not 0 <= index < len(files):
                fail("file_source_invalid")
            attachment = files[index]
            fields(attachment, {"file_ref", "display_name"}, {"file_ref", "display_name"})
            command = {"kind": "capture", "binding": {"direction": "file_upload", "binding": {
                "version": 1, "scope": {"kind": "personal", "workspace_id": session.source_workspace_id},
                "conversation_id": identifier(original["conversation_id"]), "publication": {"kind": "human", "mutation_id": mutation},
                "file_ref": attachment["file_ref"]}}, "local_path": None}
        elif command.get("kind") not in {"prepare", "decode", "binary"}:
            fail("request_invalid")
        from .identity_port import conversation_media_call
        return conversation_media_call(host.identity, payload, command)
    if operation == "conversation_media_human":
        names = {"session_handle", "transport_epoch", "remote_address", "command", "request"}
        fields(payload, names, names)
        request, command = payload["request"], payload["command"]
        fields(request, {"version", "request", "content"}, {"version", "request", "content"})
        if type(request["version"]) is not int or request["version"] != 1:
            fail("media_source_invalid")
        content = validate_content(request["content"], message=True)
        attachments = [part["attachment"] for part in content["parts"] if part["kind"] == "attachment"]
        selected_images = bool(attachments) and all(not item["metadata"] for item in attachments)
        old_sticker = (len(content["parts"]) == 1 and len(attachments) == 1
                       and set(attachments[0]["metadata"]) == {"sticker"})
        if (not (selected_images or old_sticker)
                or len({item["media_ref"]["media_id"] for item in attachments}) != len(attachments)):
            fail("media_source_invalid")
        original = request["request"]
        names = {"mutation_id", "conversation_id", "body", "author"}
        fields(original, names | {"reply_to_message_id"}, names)
        if "reply_to_message_id" in original and (type(original["reply_to_message_id"]) is not str
                or len(original["reply_to_message_id"]) != 32
                or any(ch not in "0123456789abcdef" for ch in original["reply_to_message_id"])):
            fail("media_source_invalid")
        mutation = original["mutation_id"]
        if (type(mutation) is not str or len(mutation) != 32 or any(ch not in "0123456789abcdef" for ch in mutation)
                or original["body"] != legacy_body(content) or not isinstance(command, dict)):
            fail("media_source_invalid")
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.human.media")
            session = authorize_session(host.identity, identifier(payload["session_handle"]))
            if session.client_version != PDI_CLIENT_VERSION_V3:
                fail("media_publication_unsupported")
        if command.get("kind") == "capture":
            fields(command, {"kind", "media_index"}, {"kind", "media_index"})
            index = command["media_index"]
            if type(index) is not int or not 0 <= index < len(attachments):
                fail("media_source_invalid")
            command = {"kind": "capture", "binding": {"direction": "upload", "binding": {
                "version": 1, "scope": {"kind": "personal", "workspace_id": session.source_workspace_id},
                "conversation_id": identifier(original["conversation_id"]), "publication": {"kind": "human", "mutation_id": mutation},
                "media_ref": attachments[index]["media_ref"]}}, "local_path": None}
            if selected_images:
                command["selected_image_fingerprint"] = digest(request)
        elif command.get("kind") not in {"prepare", "decode", "binary"}:
            fail("request_invalid")
        from .identity_port import conversation_media_call
        return conversation_media_call(host.identity, payload, command)
    if operation == "conversation_media_download":
        fields(payload, {"session_handle", "transport_epoch", "remote_address", "command"},
            {"session_handle", "transport_epoch", "remote_address", "command"})
        command = payload["command"]
        if not isinstance(command, dict) or command.get("kind") not in {"capture", "prepare", "decode", "binary", "download_commit"}:
            fail("request_invalid")
        if command["kind"] == "capture":
            fields(command, {"kind", "binding", "retain_for_run"}, {"kind", "binding"})
            if not isinstance(command["binding"], dict) or command["binding"].get("direction") not in {"download", "file_download"}:
                fail("request_invalid")
            # UI reads settle on commit. Only hydrated inbound media may need the run lease.
            retain = command.get("retain_for_run", False)
            if type(retain) is not bool or (retain and command["binding"]["direction"] != "download"):
                fail("request_invalid")
            command = {**command, "local_path": None}
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.history.media")
            authorize_session(host.identity, identifier(payload["session_handle"]))
        from .identity_port import conversation_media_call
        return conversation_media_call(host.identity, payload, command)
    if operation in {"activation_pause", "activation_prepare_v3", "resume_v2_admission"}:
        from .identity_port import (capture_activation_pause, capture_activation_permit, has_successful_v3_source,
            publish_activation_permit, require_activation_phase, retire_activation)
        if operation == "activation_pause":
            fields(payload, {"session_handle"}, {"session_handle"})
        elif operation == "resume_v2_admission":
            fields(payload, {"session_handle", "expected_revision"}, {"session_handle", "expected_revision"})
            if type(payload["expected_revision"]) is not int or payload["expected_revision"] < 0:
                fail("request_invalid")
        else:
            fields(payload, {"session_handle", "activation_handle", "stop_response"},
                {"session_handle", "activation_handle", "stop_response"})
            fields(payload["stop_response"], {"accepting"}, {"accepting"})
            if payload["stop_response"]["accepting"] is not False:
                fail("activation_stop_unconfirmed")
        # Pause/resume take the original runtime lock before native auth, exactly
        # like admission. Prepare takes those locks inside the full scan fence.
        if operation != "activation_prepare_v3":
            with _activation_owner(owner, host) as store, host.identity.authenticated_operation():
                host.identity.authorize(host.scope, action="workspace.activation")
                host.governance.status()
                session = authorize_session(host.identity, identifier(payload["session_handle"]))
                if session.client_version != PDI_CLIENT_VERSION_V2:
                    fail("incompatible")
                if operation == "activation_pause":
                    key = store.pause_admission(session)
                    return capture_activation_pause(host.identity, session, key, store)
                from .framework_settings import settings_store
                settings = settings_store(host)
                with settings._lock:
                    saved = settings.load()
                    if saved.join_connected_servers is not True or saved.revision != payload["expected_revision"]:
                        fail("receive_settings_conflict")
                    retire_activation(host.identity)
                    store.resume_admission(session)
                return {"resumed": True}
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.activation")
            if owner is not None and getattr(owner, "formal_host", None) is not host:
                fail("execution_owner_unavailable")
            store = getattr(getattr(owner, "workspace_runtime", None), "store", None) or WorkspaceStore(host)
            session = authorize_session(host.identity, identifier(payload["session_handle"]))
            handle = identifier(payload["activation_handle"])
            require_activation_phase(host.identity, session, handle, store)
            accepted = store.accepted_selector_evidence(session)
            if accepted is not None or has_successful_v3_source(host.identity, session, store):
                permit = capture_activation_permit(host.identity, session, handle, store, accepted_source=accepted)
            else:
                from .legacy_inventory import legacy_inventory_snapshot
                try:
                    with legacy_inventory_snapshot(store, session, owner) as report:
                        if not report["local_clear"] or report["blocked"]:
                            from .activation_diagnostics import ActivationBlockedError
                            raise ActivationBlockedError(report)
                        permit = capture_activation_permit(host.identity, session, handle, store)
                except MobileIdentityError:
                    raise
                except Exception as error:
                    raise MobileIdentityError("workspace.activation_inventory_unavailable") from error
            return publish_activation_permit(host.identity, permit)
    if operation == "legacy_source_inventory":
        fields(payload, {"session_handle"}, {"session_handle"})
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.legacy.inventory")
            session = authorize_session(host.identity, identifier(payload["session_handle"]))
            if session.client_version != PDI_CLIENT_VERSION_V2:
                fail("incompatible")
            if owner is not None and getattr(owner, "formal_host", None) is not host:
                fail("execution_owner_unavailable")
            store = getattr(getattr(owner, "workspace_runtime", None), "store", None) or WorkspaceStore(host)
            if store.host is not host:
                fail("execution_owner_unavailable")
            from .legacy_inventory import inventory_v2
            return inventory_v2(store, session, owner=owner)
    if operation in {"pending_source_reproofs", "reprove_accepted_source"}:
        if operation == "pending_source_reproofs":
            fields(payload, {"session_handle", "limit"}, {"session_handle"})
            limit = payload.get("limit", 40)
            if type(limit) is not int or not 1 <= limit <= 40:
                fail("request_invalid")
        else:
            fields(payload, {"session_handle", "source_handle", "run_id"}, {"session_handle", "source_handle", "run_id"})
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.accepted_reproof")
            session = authorize_session(host.identity, identifier(payload["session_handle"]))
            if owner is not None and getattr(owner, "formal_host", None) is not host:
                fail("execution_owner_unavailable")
            store = getattr(getattr(owner, "workspace_runtime", None), "store", None) or WorkspaceStore(host)
            if store.host is not host:
                fail("execution_owner_unavailable")
            if operation == "pending_source_reproofs":
                return {"items": store.pending_source_reproofs(session, limit)}
            handle = identifier(payload["source_handle"])
            try:
                captured = authorize_issued_source(host.identity, session, handle)
                run_id = identifier(payload["run_id"])
                store.reprove_accepted_source(session, captured, run_id)
                workspace = getattr(owner, "workspace_runtime", None)
                if workspace is not None and workspace.store is store and owner._started:
                    owner.app.runtime.rebind_workspace_accepted(run_id)
                return {"reproved": True, "run_id": run_id}
            finally:
                release_issued_sources(host.identity, session, [handle])
    if operation in {"pending_acknowledgements", "settle_acknowledgements"}:
        if operation == "pending_acknowledgements":
            fields(payload, {"session_handle", "limit"}, {"session_handle"})
            limit = payload.get("limit", 40)
            if type(limit) is not int or not 1 <= limit <= 40:
                fail("request_invalid")
        else:
            fields(payload, {"session_handle", "deliveries", "event_ids"}, {"session_handle"})
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.acknowledgements")
            session = authorize_session(host.identity, identifier(payload["session_handle"]))
            store = getattr(getattr(owner, "workspace_runtime", None), "store", None) or WorkspaceStore(host)
            if store.host is not host:
                fail("execution_owner_unavailable")
            if session.client_version == PDI_CLIENT_VERSION_V2:
                from .legacy_inventory import pending_v2_acknowledgements, settle_v2_acknowledgements
                if operation == "pending_acknowledgements":
                    return {"event_ids": pending_v2_acknowledgements(store, session, limit)}
                fields(payload, {"session_handle", "event_ids"}, {"session_handle", "event_ids"})
                return {"acknowledged_event_ids": settle_v2_acknowledgements(store, session, payload["event_ids"])}
            if session.client_version != PDI_CLIENT_VERSION_V3:
                fail("incompatible")
            if operation == "pending_acknowledgements":
                return {"deliveries": store.pending_acknowledgements(session, limit)}
            fields(payload, {"session_handle", "deliveries"}, {"session_handle", "deliveries"})
            try:
                acknowledged = store.settle_acknowledgements(session, payload["deliveries"])
            except (ValidationError, TypeError, ValueError):
                fail("ack_reference_invalid")
            return {"acknowledged_deliveries": acknowledged}
    if operation in {"receive_settings", "receive_settings_update"}:
        return receive_settings(host, payload, update=operation == "receive_settings_update")
    if operation == "receive_authorization":
        with host.identity.authenticated_operation():
            result = receive_authorization(host, payload)
            session = authorize_session(host.identity, payload["session_handle"])
            if session.client_version == PDI_CLIENT_VERSION_V2:
                store = getattr(getattr(owner, "workspace_runtime", None), "store", None) or WorkspaceStore(host)
                if store.admission_paused(session):
                    result = {**result, "join_connected_servers": False}
            return result
    if operation == "bind_peer":
        fields(payload, {"session_handle"}, {"session_handle"})
        with host.identity.authenticated_operation():
            session = authorize_session(host.identity, identifier(payload["session_handle"]))
            if session.client_version == PDI_CLIENT_VERSION_V3:
                host.identity.authorize(host.scope, action="workspace.peer.readiness")
                host.governance.status()
                return {"ready": True, "binding_kind": "native_session_readonly"}
            business = host.ensure_business()
            return host.governance.register_workspace_peer(session, business=business, scope=host.cognition_scope)
    if operation == "local_profile":
        fields(payload, set())
        from .profile import local_profile
        with host.identity.authenticated_operation():
            host.identity.authorize(host.scope, action="workspace.profile.read")
            return local_profile(host, owner)
    if operation == "claim_outbound" and owner is None:
        fields(payload, {"session_handle", "limit"}, {"session_handle"})
        if type(payload.get("limit", 16)) is not int or not 1 <= payload.get("limit", 16) <= 16:
            fail("request_invalid")
        with host.identity.authenticated_operation():
            authorize_session(host.identity, identifier(payload["session_handle"]))
            host.identity.authorize(host.scope, action="workspace.outbound.read")
            return {"deliveries": [], "blocked": []}
    runtime = getattr(owner, "workspace_runtime", None)
    if runtime is None or runtime.host is not host or owner.formal_host is not host:
        fail("execution_owner_unavailable")
    if operation not in {"receive_events", "claim_outbound", "begin_outbound_publication", "settle_outbound", "conversation_media",
            "pending_workbench_feedback_reproofs", "prepare_workbench_feedback"}:
        fail("operation_unsupported")
    return getattr(runtime, operation)(payload)
