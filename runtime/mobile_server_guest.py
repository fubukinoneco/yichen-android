"""Explicitly enabled Mobile/Human-owned guest relay; one existing Runner and outbox."""
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3
from threading import Lock, RLock
from uuid import uuid4

from core.beichen_hub.contracts import (
    HubResponseKind, HubRunStatus, InboundEvent, ResponseAttachmentItem, ResponseDeliveryStatus, ResponseStatusItem,
    ResponseTextItem, RunDirective, RunDirectiveKind, response_id_for_emission, utc_now,
)
from core.beichen_hub.errors import (
    HUB_RESPONSE_DELIVERY_LEASE_MISMATCH, HUB_RESPONSE_DELIVERY_NOT_FOUND, HUB_RUN_NOT_FOUND, HubRuntimeError,
)
from core.beichen_hub.processor import RunCancelledError
from core.beichen_hub.prompting import CompositeContextProvider
from mobile_identity import MobileIdentityError
from mobile_server_member import (
    GUEST_ACK, GUEST_PROBE, GUEST_PUBLISH, GUEST_PULL, GUEST_RECEIPT, GUEST_REGISTER, GUEST_SOURCE,
    MobileServerMember, _hex,
)
from mobile_server_guest_content import (
    ADAPTER, GuestError, check, exact, final_content, guest_image_part, inbound_event, incoming_batch, owned_image,
    sequence, source_content,
)
from mobile_server_guest_store import GuestStore
from mobile_workspace.contracts import MobileWorkspaceError, digest
from mobile_workspace.conversation_content import legacy_body, validate_content
from mobile_workspace.profile import framework_name


_TERMINAL = {HubRunStatus.COMPLETED, HubRunStatus.FAILED, HubRunStatus.CANCELLED, HubRunStatus.TIMED_OUT}
_SETTLED = {ResponseDeliveryStatus.DELIVERED, ResponseDeliveryStatus.DEAD_LETTER, ResponseDeliveryStatus.PUBLICATION_UNCERTAIN}
_DENIED = {"remote.capability_forbidden", "remote.authentication_rejected", "server.membership_required",
    "server.client_owner_stale", "server.policy_generation_changed", "identity.authenticated_scope_mismatch",
    "identity.authenticated_scope_unavailable"}
_RENEWED = "server.guest_authentication_renewed"
_SEGMENT_UNITS = 4000  # Server ConversationContentV1::validate_message UTF-16 limit.
_MAX_SEGMENTS = 40


class _AuthenticationRenewed(Exception):
    """The native owner proved a newer same-policy grant before dispatch."""


@dataclass(frozen=True)
class _GuestPublication:
    publication_id: str
    content: dict
    text: str
    fingerprint: str

    @property
    def has_images(self):
        return any(part["kind"] == "attachment" for part in self.content["parts"])


def _wire_units(text):
    return len(text.encode("utf-16-le")) // 2


def _publication_plan(response, original_id, *, delivery_root=None):
    originals, position = [], 0
    images, atomic = {}, {}
    for index, item in enumerate(response.items):
        if isinstance(item, ResponseStatusItem):
            continue
        if isinstance(item, ResponseTextItem):
            check(bool(item.text), "output_unsupported")
            value = item.text
        elif isinstance(item, ResponseAttachmentItem) and delivery_root is not None:
            images[index] = item.attachment
            check(len(images) <= 4, "output_unsupported")
            part_id = "guest-" + digest([original_id, index])[:32]
            projected = guest_image_part(item.attachment, part_id, original_id, delivery_root)
            value = legacy_body({"parts": [projected]})
            atomic[position] = position + len(value)
        else:
            raise GuestError("output_unsupported")
        originals.append((index, position, value))
        position += len(value)
    body = "".join(value for _, _, value in originals)
    units = _wire_units(body)
    if units <= _SEGMENT_UNITS:
        content, text, fingerprint = final_content(response, original_id, delivery_root=delivery_root)
        return (_GuestPublication(original_id, content, text, fingerprint),)

    check(units <= _MAX_SEGMENTS * _SEGMENT_UNITS, "output_unsupported")
    ranges, start, used = [], 0, 0
    index = 0
    while index < len(body):
        char = body[index]
        cp = ord(char)
        check(not (cp < 32 and char not in "\r\n\t" or 127 <= cp <= 159), "output_unsupported")
        next_index = atomic.get(index, index + 1)
        width = _wire_units(body[index:next_index]) if next_index > index + 1 else (2 if cp > 0xFFFF else 1)
        if used + width > _SEGMENT_UNITS:
            ranges.append((start, index))
            start, used = index, 0
        used += width
        index = next_index
    ranges.append((start, len(body)))
    check(2 <= len(ranges) <= _MAX_SEGMENTS, "output_unsupported")
    for index, (start, end) in enumerate(ranges):
        if body[start:end].strip():
            continue
        # Like the desktop splitter: a whitespace-only row cannot be sent.
        # Move one visible scalar across the join without dropping any bytes.
        check(index > 0, "output_unsupported")
        left, _ = ranges[index - 1]
        join = left + len(body[left:start].rstrip()) - 1
        join = next((first for first, final in atomic.items() if first <= join < final), join)
        check(join > left and body[left:join].strip() and _wire_units(body[join:end]) <= _SEGMENT_UNITS,
            "output_unsupported")
        ranges[index - 1], ranges[index] = (left, join), (join, end)

    batch = digest(["android.server.guest.publication-batch.v1", original_id])[:32]
    plan = []
    for ordinal, (start, end) in enumerate(ranges):
        publication = f"ycp1:{batch}:{len(ranges)}:{ordinal}"
        parts = []
        for index, offset, value in originals:
            lo, hi = max(start - offset, 0), min(end - offset, len(value))
            if lo < hi:
                part_id = "guest-" + digest([publication, index])[:32]
                if index in images:
                    check(lo == 0 and hi == len(value), "output_unsupported")
                    parts.append(guest_image_part(images[index], part_id, publication, delivery_root))
                else:
                    parts.append({"kind": "text", "part_id": part_id, "text": value[lo:hi]})
        content = validate_content({"version": 1, "parts": parts}, message=True)
        text = body[start:end]
        check(text == legacy_body(content), "output_unsupported")
        plan.append(_GuestPublication(publication, content, text, digest(["yichen.conversation.content.v1", content])))
    return tuple(plan)


def _batch_entries(plan):
    return tuple((segment.publication_id, segment.fingerprint) for segment in plan)


def _batch_fingerprint(plan):
    return digest(["android.server.guest.publication-manifest.v1", _batch_entries(plan)])


@dataclass(frozen=True)
class GuestAuthority:
    owner: str
    epoch: int
    local_generation: int
    local_session: str
    source_workspace: str
    server_id: str
    workspace_id: str
    member_id: str
    person_id: str
    device_id: str
    auth_generation: int
    capabilities: int
    cycle: str

    @property
    def coordinates(self):
        return self.owner, self.epoch

    @property
    def key(self):
        return digest(["android.server.guest.scope.v1", self.source_workspace,
            self.server_id, self.workspace_id, self.member_id, self.person_id, self.device_id])

    @property
    def grant(self):
        return digest(["android.server.guest.generation.v1", self.key, self.owner, self.epoch,
            self.local_generation, self.local_session, self.auth_generation, self.capabilities, self.cycle])


class _GuestContext:
    def __init__(self, delegate):
        self.delegate = delegate
        self.empty = CompositeContextProvider(max_fragments=0, max_characters=0)

    def retrieve(self, query):
        if (query.source_adapter == ADAPTER
                or query.source_instance_id.startswith(ADAPTER + ":")):
            return self.empty.retrieve(query)
        return self.delegate.retrieve(query)


class GuestRunProcessor:
    """Guard the original Runner before it can resume even a frozen request."""
    def __init__(self, processor, host):
        self.processor, self.host = processor, host

    def process(self, context):
        if context.root_event.source.adapter != ADAPTER:
            return self.processor.process(context)
        prompt = getattr(getattr(self.host, "app", None), "prompt_manager", None)
        guest = getattr(prompt, "mobile_server_guest", None)
        if type(guest) is not MobileServerGuestRuntime or not guest.permits_run(context):
            return RunDirective(kind=RunDirectiveKind.FAIL, failure_code="mobile.server_guest.grant_unavailable")
        def begin_effect():
            if not guest.permits_run(context):
                raise RunCancelledError("guest grant ended")
            return context.begin_effect()

        # Recheck at the existing effect and cancellation boundaries without
        # holding the local auth pin while waiting for a remote provider.
        guarded = replace(context, _begin_effect=begin_effect,
            _is_cancelled=lambda: context.is_cancelled() or not guest.run_active(context, allow_renewing=True))
        try:
            return self.processor._delegate.process(guarded)
        except RunCancelledError:
            if not context.is_cancelled() and not guest.permits_run(context):
                return RunDirective(kind=RunDirectiveKind.FAIL, failure_code="mobile.server_guest.grant_unavailable")
            raise


def _reply(status, *, enabled=False, draining=False, accepted=0, published=0, pending=0):
    return {"status": status, "enabled": enabled, "draining": draining, "accepted_count": accepted,
            "published_count": published, "pending_count": pending}


class MobileServerGuestRuntime:
    def __init__(self, owner, application):
        self.owner, self.app, self.host = owner, application, owner.formal_host
        self.native = MobileServerMember(self.host.identity)
        self.store = GuestStore(self.host)
        self._state, self._operation = RLock(), Lock()
        self._closed, self._active, self._permits, self._leases = False, None, {}, {}
        self._renewing = None
        self._retired = deque(maxlen=8)
        self._revoked_scopes = set()
        self._cycle = uuid4().hex
        prompt = application.prompt_manager
        prompt.context_retriever = _GuestContext(prompt.context_retriever)
        prompt.mobile_server_guest = self

    def close(self):
        with self._state:
            self._closed = True
            self._active = None
            self._renewing = None
            self._permits.clear()
            self._leases.clear()

    def revoke(self, coordinates):
        with self._state:
            if coordinates not in self._retired:
                self._retired.append(coordinates)
            prior = self._active or self._renewing
            if prior is not None and prior.coordinates == coordinates:
                self._revoked_scopes.add(prior.key)
                self._active = None
                self._renewing = None
                self._permits.clear()
                self._leases.clear()

    def _check_local(self, coordinates, authority=None):
        with self._state:
            check(not self._closed and coordinates not in self._retired and self.owner.app is self.app
                  and self.owner.formal_host is self.host and (authority is None or self._active is authority), "revoked")
        identity = self.host.identity
        with identity.authenticated_operation() as local:
            identity.authorize(self.host.scope, action="mobile.runtime.boundary")
            if authority is not None:
                check(local["generation"] == authority.local_generation
                    and local["auth_session_id"] == authority.local_session, "revoked")
            return local

    def _native(self, coordinates, operation, payload, authority=None):
        local = self._check_local(coordinates, authority)
        with self._state:
            check(not self._closed and coordinates not in self._retired
                and (authority is None or self._active is authority), "revoked")
        result = self.native.guest_call(operation, {"owner_handle": coordinates[0], "epoch": coordinates[1], **payload})
        if result["ok"] is not True:
            if authority is not None and result.get("error") == _RENEWED and result.get("effect") == "no_effect":
                try:
                    self._check_local(coordinates, authority)
                except (GuestError, MobileIdentityError):
                    self.revoke(coordinates)
                    raise GuestError("revoked") from None
                raise _AuthenticationRenewed
            denied = result.get("error") in _DENIED
            if denied:
                self.revoke(coordinates)
            unsupported = (payload.get("call", {}).get("action") == GUEST_PROBE
                and result.get("error") in {"remote.unsupported_operation", "remote.capability_operation_unsupported"})
            status = "revoked" if denied else "unsupported" if unsupported else "unavailable"
            raise GuestError(status, unknown=result.get("effect") == "unknown")
        try:
            fresh = self._check_local(coordinates, authority)
            envelope = result["result"]
            remote, workspace = envelope["verified_authentication"], envelope["source_workspace_id"]
            check(envelope["native_generation"] == local["generation"] == fresh["generation"]
                and local["auth_session_id"] == fresh["auth_session_id"] and workspace != remote["workspace_id"], "revoked")
            observed = GuestAuthority(*coordinates, fresh["generation"], fresh["auth_session_id"], workspace,
                *(remote[key] for key in ("server_id", "workspace_id", "member_id", "person_id", "device_id")),
                remote["generation"], remote["granted_capabilities_bits"], self._cycle)
            check(authority is None or observed == authority, "revoked")
        except (GuestError, MobileIdentityError, KeyError):
            self.revoke(coordinates)
            # Dispatch may already have happened, including after an auth fence.
            raise GuestError("revoked", unknown=True) from None
        return observed, envelope

    def _call(self, authority, action, arguments):
        _, envelope = self._native(authority.coordinates, "guest_invoke", {"call": {"action": action,
            "arguments": arguments}}, authority)
        return envelope["result"]["data"]

    def _connect(self, coordinates):
        with self._state:
            prior, renewing = self._active, self._renewing
        if prior is not None and prior.coordinates == coordinates:
            self._check_local(coordinates, prior)
            return prior
        previous = prior or renewing
        if previous is not None and previous.coordinates != coordinates:
            self.revoke(previous.coordinates)
            renewing = None
        try:
            authority, envelope = self._native(coordinates, "guest_invoke",
                {"call": {"action": GUEST_PROBE, "arguments": {}}})
            check(envelope["result"]["data"] == {"capabilities": {"version": 1, "capability": "conversation.guest-media.v1"}},
                  "unavailable")
        except (GuestError, MobileIdentityError) as failure:
            # A failed re-probe may leave receipt recovery available, but no Run
            # continues to wait under an unconfirmed grant.
            with self._state:
                if renewing is not None and self._renewing is renewing:
                    self._permits.clear()
                    self._leases.clear()
            if isinstance(failure, GuestError) and failure.status == "unavailable":
                raise GuestError("probe_failed") from failure
            raise
        if renewing is not None and not (authority.auth_generation > renewing.auth_generation
                and replace(authority, auth_generation=renewing.auth_generation) == renewing):
            self.revoke(coordinates)
            raise GuestError("revoked")
        with self._state:
            check(not self._closed and coordinates not in self._retired and self._renewing is renewing, "revoked")
            candidates = {run_id: event_id for run_id, (prior, event_id) in self._permits.items() if prior is renewing}
            leases = tuple(self._leases.values()) if renewing is not None else ()
        retained = {str(lease.response.run_id): lease for lease in leases
            if self._verified_publication_lease(renewing, lease.response) is lease}
        continued = self.store.retire_old_execution(authority, renewing_from=renewing, continuing_run_ids=candidates,
            continuing_responses={run_id: lease.response.response_id for run_id, lease in retained.items()})
        with self._state:
            check(not self._closed and coordinates not in self._retired and self._renewing is renewing, "revoked")
            self._permits = {run_id: (authority, candidates[run_id]) for run_id in continued}
            self._leases = {lease.response.response_id: lease for run_id, lease in retained.items() if run_id in continued}
            self._active = authority
            self._renewing = None
        return authority

    def _toggle(self, authority, enabling):
        registration = self.store.registration(authority.key)
        with self._state:
            revoked = authority.key in self._revoked_scopes
        if not enabling:
            check(not revoked, "revoked")
            if registration is None:
                return _reply("disabled")
            self.store.stop_receiving(authority)
        elif registration is not None and registration["enabled"] and not revoked:
            # This is an existing successful registration, not consent to
            # repeat an unresolved registration or change the remote identity.
            return self._tick(authority)
        try:
            name = framework_name(self.app.framework_channel) if enabling else registration["display_name"]
            check(isinstance(name, str) and bool(name.strip()), "profile_failed")
        except (ValueError, OSError, KeyError) as error:
            raise GuestError("profile_failed") from error
        pending = self.store.pending_count(authority)
        try:
            data = self._call(authority, GUEST_REGISTER, {"mutation_id": uuid4().hex, "display_name": name,
                "avatar_data_url": None, "enabled": enabling})
        except GuestError as error:
            if error.unknown and error.status != "revoked":
                return _reply("registration_unknown", draining=not enabling and bool(pending), pending=pending)
            if error.status == "unavailable":
                return _reply("registration_failed", draining=not enabling and bool(pending), pending=pending)
            raise
        # After the native call a failed local commit cannot prove the server did nothing.
        try:
            exact(data, {"actor", "watermark"})
            actor = data["actor"]
            exact(actor, {"actor_id", "owner_member_id", "source_workspace_id", "display_name", "avatar_data_url", "enabled"})
            check(_hex(actor["actor_id"], 32) and actor["actor_id"] != authority.member_id
                and actor["owner_member_id"] == authority.member_id and actor["source_workspace_id"] == authority.source_workspace
                and actor["display_name"] == name and actor["enabled"] is enabling and sequence(data["watermark"]))
            self._check_local(authority.coordinates, authority)
            self.store.register(authority, actor["actor_id"], name, enabling, data["watermark"])
        except (GuestError, MobileIdentityError, MobileWorkspaceError, sqlite3.Error, OSError, ValueError):
            with self._state:
                if self._active is not authority or self._closed:
                    return _reply("revoked")
            return _reply("registration_unknown", draining=not enabling and bool(pending), pending=pending)
        with self._state:
            check(self._active is authority, "revoked")
            if enabling:
                self._revoked_scopes.discard(authority.key)
        return _reply("enabled" if enabling else "draining" if pending else "disabled", enabled=enabling,
            draining=not enabling and bool(pending), pending=pending)

    def _receive(self, authority, registration):
        from mobile_media_payload_cache import settle_unadmitted_server_guest_media

        data = self._call(authority, GUEST_PULL, {})
        watermark, deliveries = incoming_batch(data, registration["actor_id"], authority.member_id)
        self.store.watermark(authority, watermark)
        if registration["ack_pending"] is not None and watermark < registration["ack_pending"]:
            # Only reading the authoritative cursor can settle a lost ACK.
            raise GuestError("ack_unknown")
        last, accepted, status = watermark, 0, None
        for delivery in deliveries[:4]:
            message = delivery["message"]
            unadmitted_media = False
            try:
                source = self._call(authority, GUEST_SOURCE, {"conversation_id": message["thread_id"],
                    "message_id": message["message_id"], "workspace_event_sequence": message["workspace_event_sequence"]})
                content = source_content(delivery, source, authority, registration)
                paths = {}
                for part in content["parts"]:
                    if part["kind"] != "attachment":
                        continue
                    unadmitted_media = True
                    _, saved = self._native(authority.coordinates, "guest_media_download", {"message_id": message["message_id"],
                        "part_id": part["part_id"]}, authority)
                    image = part["attachment"]
                    check(saved["media_ref"] == image["media_ref"])
                    paths[part["part_id"]] = owned_image(self.owner.root, image, saved["local_path"], authority=authority)
                event = inbound_event(delivery, content, paths, authority=authority, registration=registration,
                    settings=self.app.framework_channel.settings.load(),
                    max_inline_bytes=self.app.llm_core_runtime.runtime_config.media.max_inline_bytes)
                self._check_local(authority.coordinates, authority)
                self.store.receipt(authority, message, digest([delivery, content]), event)
                unadmitted_media = unadmitted_media and event is None
                last = message["workspace_event_sequence"]
                accepted += 1
            except (GuestError, MobileWorkspaceError, OSError, ValueError) as error:
                if isinstance(error, GuestError) and error.status in {"revoked", "unavailable"}:
                    raise
                status = error.status if isinstance(error, GuestError) else "source_invalid"
                break
            finally:
                if unadmitted_media:
                    settle_unadmitted_server_guest_media(self.owner, self.store, authority, message)
        if last > watermark:
            self.store.ack_intent(authority, last)
            try:
                data = self._call(authority, GUEST_ACK, {"mutation_id": uuid4().hex, "sequence": last})
            except _AuthenticationRenewed:
                self.store.clear_no_effect_ack(authority, last)
                raise
            except GuestError as error:
                if not error.unknown:
                    self.store.clear_no_effect_ack(authority, last)
                raise GuestError("ack_unknown" if error.unknown else error.status) from None
            check(data == {"actor_id": registration["actor_id"], "watermark": last}, "ack_unknown")
            self.store.watermark(authority, last)
        return accepted, status

    def _admit(self, authority, registration):
        rows = self.store.ready(authority, registration["watermark"])
        if not rows:
            return
        self.owner.require_beichen_route()
        repository = self.app.runtime_state.run_repository
        for row in rows:
            self._check_local(authority.coordinates, authority)
            event = InboundEvent.model_validate_json(row["event_json"])
            check(self._event_matches(event, authority, registration, row))
            # Crash or post-registration failure never becomes a second Run.
            original = repository.find_by_deduplication_key(event.deduplication_key)
            if original is not None:
                check(original.root_event == event)
                self.store.finish(authority, row["seq"], "retired")
                continue

            def admitted(result):
                from mobile_media_payload_cache import bind_server_guest_run

                self._check_local(authority.coordinates, authority)
                check(result.accepted is True and not result.duplicate, "unavailable")
                self.store.bind_run(authority, row["seq"], str(result.run_id))
                bind_server_guest_run(self.owner, event, authority, row, result.run_id)
                with self._state:
                    check(self._active is authority and not self._closed, "revoked")
                    self._permits[str(result.run_id)] = (authority, event.event_id)

            self.app.runtime.submit_event_with_acceptance(event, on_accepted=admitted)

    @staticmethod
    def _event_matches(event, authority, registration, row):
        target = event.reply_target
        return (event.source.adapter == ADAPTER and event.source.instance_id == authority.key and target is not None
            and target.adapter == ADAPTER and target.instance_id == authority.key
            and target.address.get("conversation_id") == row["thread_id"]
            and target.reply_to_external_message_id == row["message_id"]
            and event.actor.external_id != registration["actor_id"] and event.direct_user_interaction is True
            and event.source.metadata.get("tool_policy") == "formal_no_tools"
            and event.source.metadata.get(ADAPTER) == {"scope": authority.key, "actor_id": registration["actor_id"],
                "message_id": row["message_id"], "sequence": row["seq"]})

    def run_active(self, context, *, allow_renewing=False):
        event, run_id = context.root_event, str(context.run_state.run_id)
        with self._state:
            permit = self._permits.get(run_id)
            authority = self._active or (self._renewing if allow_renewing else None)
            return (permit is not None and permit[0] is authority and not self._closed
                and self.owner.app is self.app and self.owner.formal_host is self.host
                and permit[1] == event.event_id and context.trigger_event == event)

    def permits_run(self, context):
        if not self.run_active(context):
            return False
        with self._state:
            authority = self._active
        if authority is None:
            return False
        try:
            self._check_local(authority.coordinates, authority)
            return self.run_active(context)
        except (GuestError, MobileIdentityError):
            return False

    def _terminal_item(self, record, response):
        state, root = record.state, record.root_event
        return (state.status == HubRunStatus.COMPLETED and state.completion_reason is None
            and state.current_invocation_id is not None and response.kind == HubResponseKind.FINAL
            and response.run_id == state.run_id and response.inbound_event_id == root.event_id
            and response.reply_target == root.reply_target and response.response_id == response_id_for_emission(
                state.run_id, f"model:{state.current_invocation_id}:final"))

    def _forget_run(self, row):
        with self._state:
            self._permits.pop(row["run_id"], None)

    def _ack_outbox(self, response_id):
        with self._state:
            lease = self._leases.pop(response_id, None)
        if lease is not None:
            try:
                self.app.runtime.ack_response(response_id, consumer_id=lease.consumer_id, lease_id=lease.lease_id)
            except HubRuntimeError:
                # The verified business receipt survives lease expiry. Do not
                # turn a stale outbox lease into renewed permission to send.
                pass

    def _abandon_batch(self, authority, row, response_id, ordinal, *, proved_no_effect, status):
        self._check_local(authority.coordinates, authority)
        state = self.store.abandon_batch(authority, row["seq"], ordinal, proved_no_effect=proved_no_effect)
        self._reject_outbox(response_id, "publication_partial" if ordinal else "publication_denied")
        self._forget_run(row)
        return 0, state if ordinal else status

    def _reject_outbox(self, response_id, reason):
        with self._state:
            lease = self._leases.pop(response_id, None)
        if lease is not None and lease.lease_expires_at > utc_now():
            try:
                self.app.runtime.nack_response(response_id, consumer_id=lease.consumer_id, lease_id=lease.lease_id,
                    retryable=False, error_code="mobile.server_guest." + reason)
            except HubRuntimeError:
                pass

    def _lease_for_publication(self, authority, response):
        with self._state:
            lease = self._leases.get(response.response_id)
            if (self._closed or (self._active or self._renewing) is not authority
                    or self.owner.app is not self.app or self.owner.formal_host is not self.host
                    or self._permits.get(str(response.run_id)) != (authority, response.inbound_event_id)
                    or lease is None or lease.response != response or lease.lease_expires_at <= utc_now()):
                return None
            return lease

    def _verified_publication_lease(self, authority, response):
        lease = self._lease_for_publication(authority, response)
        if lease is None:
            return None
        # Idempotently check the original durable lease ID; the deadline is not renewed.
        try:
            marked = self.app.response_delivery.mark_publication_started(response.response_id,
                consumer_id=lease.consumer_id, lease_id=lease.lease_id)
        except HubRuntimeError as error:
            if error.code not in {HUB_RESPONSE_DELIVERY_NOT_FOUND, HUB_RESPONSE_DELIVERY_LEASE_MISMATCH}:
                raise
            return None
        return lease if marked.response == response and self._lease_for_publication(authority, response) is lease else None

    def _fail_single_publication(self, authority, row, response_id, status):
        self.store.finish(authority, row["seq"], "failed")
        self._reject_outbox(response_id, "publication_denied")
        self._forget_run(row)
        return 0, status

    def _send_single_publication(self, authority, row, response, segment):
        mutation = digest(["android.server.guest.single-mutation.v1", segment.publication_id])[:32]
        try:
            data = self._publish_segment(authority, row, response, segment, mutation)
        except _AuthenticationRenewed:
            # Only the native pre-dispatch renewal can prove this intent unsent.
            self.store.single_publication_ready(authority, row["seq"], response.response_id, segment, ready=True)
            raise
        except GuestError as error:
            if error.unknown:
                return 0, "publication_unknown"
            return self._fail_single_publication(authority, row, response.response_id, error.status)
        self._settle(authority, row, response.response_id, data)
        return 1, None

    def _publish_segment(self, authority, row, response, segment, mutation):
        with self._state:
            check(self._active is authority and not self._closed, "revoked")
        check(self._lease_for_publication(authority, response) is not None, "unavailable")
        arguments = {"mutation_id": mutation, "conversation_id": row["thread_id"],
            "publication_id": segment.publication_id, "text": segment.text, "content": segment.content}
        if segment.has_images:
            kind = response.reply_target.address.get("scope")
            check(kind in ("direct", "group"), "output_unsupported")
            # Only the native owner receives the local Run proof. The server
            # invocation carries the unchanged ordered content and publication.
            arguments["media_run"] = {"run_id": row["run_id"], "kind": kind}
        return self._call(authority, GUEST_PUBLISH, arguments)

    def _advance_batch(self, authority, row, response, plan, *, may_publish):
        response_id = response.response_id
        seq = row["seq"]
        entries = self.store.batch_segments(authority, seq)
        if tuple((entry["ordinal"], entry["publication_id"], entry["content_sha256"]) for entry in entries) != tuple(
                (ordinal, segment.publication_id, segment.fingerprint) for ordinal, segment in enumerate(plan)):
            return 0, "publication_unknown"
        ordinal = next((i for i, entry in enumerate(entries) if entry["state"] != "sent"), len(plan))
        if (ordinal >= len(plan) or entries[ordinal]["state"] not in {"unknown", "ready"}
                or any(entry["state"] != "ready" for entry in entries[ordinal + 1:])):
            return 0, "publication_unknown"

        segment = plan[ordinal]
        target = {"conversation_id": row["thread_id"], "publication_id": segment.publication_id}
        same_grant = row["grant"] == authority.grant
        if entries[ordinal]["state"] == "unknown":
            # No request bytes are replayed, even when the receipt is absent.
            try:
                data = self._call(authority, GUEST_RECEIPT, {**target, "content_sha256": segment.fingerprint})
                exact(data, {"receipt"})
            except GuestError as error:
                return 0, "revoked" if error.status == "revoked" else "publication_unknown"
            if data["receipt"] is None:
                return 0, "publication_unknown"
            result = data["receipt"]
        else:
            if not same_grant or self._verified_publication_lease(authority, response) is None:
                return self._abandon_batch(authority, row, response_id, ordinal,
                    proved_no_effect=False, status="unavailable")
            if not may_publish:
                return 0, None
            # The intent must survive a crash even between this commit and C ABI dispatch.
            self._check_local(authority.coordinates, authority)
            self.store.start_segment(authority, seq, ordinal, segment)
            mutation = digest(["android.server.guest.segment-mutation.v1", segment.publication_id])[:32]
            try:
                result = self._publish_segment(authority, row, response, segment, mutation)
            except _AuthenticationRenewed:
                self.store.segment_ready_after_renewal(authority, seq, ordinal, segment)
                raise
            except GuestError as error:
                if error.status == "revoked":
                    return 0, "revoked"
                if error.unknown:
                    return 0, "publication_unknown"
                return self._abandon_batch(authority, row, response_id, ordinal,
                    proved_no_effect=True, status=error.status)

        self._check_local(authority.coordinates, authority)
        try:
            exact(result, {"message_id"})
            check(_hex(result["message_id"], 32))
            complete = self.store.receive_segment(authority, seq, ordinal, segment, result["message_id"], len(plan))
        except (GuestError, sqlite3.Error, OSError):
            return 0, "publication_unknown"
        if complete:
            self._ack_outbox(response_id)
            self._forget_run(row)
            return 1, None
        if not same_grant:
            return self._abandon_batch(authority, row, response_id, ordinal + 1,
                proved_no_effect=False, status="unavailable")
        return 0, None

    def _outbound(self, authority, registration, *, may_publish):
        runtime, repository = self.app.runtime, self.app.runtime_state.run_repository
        delivery_root = Path(self.owner.root) / "documents" / "deliveries"
        for row in self.store.pending(authority):
            self._check_local(authority.coordinates, authority)
            try:
                record = repository.get(row["run_id"])
            except HubRuntimeError as error:
                if error.code != HUB_RUN_NOT_FOUND:
                    raise
                if row["state"] not in {"publication_unknown", "publication_batch"}:
                    self.store.finish(authority, row["seq"], "retired")
                continue
            check(self._event_matches(record.root_event, authority, registration, row))
            if row["state"] == "publication_batch":
                delivery = runtime.inspect_response(row["response_id"])
                if delivery.response is None or not self._terminal_item(record, delivery.response):
                    return 0, "publication_unknown"
                try:
                    plan = _publication_plan(delivery.response, row["publication_id"], delivery_root=delivery_root)
                    check(len(plan) > 1 and _batch_fingerprint(plan) == row["content_sha256"])
                except (GuestError, MobileWorkspaceError, ValueError):
                    return 0, "publication_unknown"
                return self._advance_batch(authority, row, delivery.response, plan, may_publish=may_publish)
            if row["state"] in {"publication_ready", "publication_unknown"}:
                delivery = runtime.inspect_response(row["response_id"])
                check(delivery.response is not None and self._terminal_item(record, delivery.response))
                content, text, fingerprint = final_content(delivery.response, row["publication_id"], delivery_root=delivery_root)
                check(fingerprint == row["content_sha256"])
                if row["state"] == "publication_ready":
                    if row["grant"] != authority.grant or self._verified_publication_lease(authority, delivery.response) is None:
                        return self._fail_single_publication(authority, row, row["response_id"], "unavailable")
                    if not may_publish:
                        return 0, None
                    segment = _GuestPublication(row["publication_id"], content, text, fingerprint)
                    self.store.single_publication_ready(authority, row["seq"], row["response_id"], segment, ready=False)
                    return self._send_single_publication(authority, row, delivery.response, segment)
                data = self._call(authority, GUEST_RECEIPT, {"conversation_id": row["thread_id"],
                    "publication_id": row["publication_id"], "content_sha256": fingerprint})
                exact(data, {"receipt"})
                if data["receipt"] is None:
                    return 0, "publication_unknown"
                self._settle(authority, row, row["response_id"], data["receipt"])
                return 1, None
            if not may_publish:
                continue
            if record.state.status not in _TERMINAL:
                continue
            responses = runtime.inspect_run_responses(row["run_id"])
            matches = [delivery for delivery in responses
                if delivery.response is not None and self._terminal_item(record, delivery.response)]
            if record.state.status != HubRunStatus.COMPLETED or not matches:
                from mobile_workspace.framework_completion import has_completed_framework_silence
                silent = (not any(delivery.response is not None and delivery.response.kind in {
                    HubResponseKind.FINAL, HubResponseKind.ERROR} for delivery in responses)
                    and has_completed_framework_silence(record, self.app.xingshi_graph.trace_repository))
                self.store.finish(authority, row["seq"], "silent" if silent else "failed")
                self._forget_run(row)
                continue
            check(len(matches) == 1)
            check(matches[0].status not in _SETTLED)
            terminal = matches[0].response
            publication = "android-guest-" + digest([authority.key, registration["actor_id"],
                row["thread_id"], row["message_id"], terminal.response_id])
            try:
                plan = _publication_plan(terminal, publication, delivery_root=delivery_root)
            except (GuestError, MobileWorkspaceError, ValueError):
                plan = ()
            for lease in runtime.claim_responses(adapter=ADAPTER, instance_id=authority.key,
                    run_id=row["run_id"], consumer_id="android-server-guest:" + authority.key, limit=16,
                    lease_seconds=900 if len(plan) > 1 else 120):
                response = lease.response
                if not self._terminal_item(record, response):
                    runtime.nack_response(response.response_id, consumer_id=lease.consumer_id, lease_id=lease.lease_id,
                        retryable=False, error_code="mobile.server_guest.non_public_response")
                    continue
                check(response == terminal)
                if not plan:
                    runtime.nack_response(response.response_id, consumer_id=lease.consumer_id, lease_id=lease.lease_id,
                        retryable=False, error_code="mobile.server_guest.unsupported_response")
                    self.store.finish(authority, row["seq"], "failed")
                    self._forget_run(row)
                    return 0, "output_unsupported"
                # Preserve the original one-row journal and IDs for short replies.
                if len(plan) > 1:
                    self.store.plan_batch(authority, row["seq"], response.response_id, publication,
                        _batch_fingerprint(plan), _batch_entries(plan))
                else:
                    segment = plan[0]
                    self.store.publication(authority, row["seq"], response.response_id, publication, segment.fingerprint)
                with self._state:
                    check(self._active is authority and not self._closed, "revoked")
                    self._leases[response.response_id] = lease
                if len(plan) > 1:
                    return self._advance_batch(authority, row, response, plan, may_publish=True)
                if self._verified_publication_lease(authority, response) is None:
                    return self._fail_single_publication(authority, row, response.response_id, "unavailable")
                return self._send_single_publication(authority, row, response, segment)
        return 0, None

    def _settle(self, authority, row, response_id, result):
        exact(result, {"message_id"})
        check(_hex(result["message_id"], 32))
        self.store.finish(authority, row["seq"], "sent", result["message_id"])
        self._ack_outbox(response_id)
        self._forget_run(row)

    def _tick(self, authority):
        with self._state:
            check(authority.key not in self._revoked_scopes, "revoked")
        registration = self.store.registration(authority.key)
        if registration is None:
            return _reply("disabled")
        enabled = bool(registration["enabled"])
        accepted, status = 0, None
        if enabled:
            try:
                accepted, status = self._receive(authority, registration)
            except GuestError as error:
                if error.status != "ack_unknown":
                    raise
                status = error.status
            registration = self.store.registration(authority.key)
        if self.owner._started:
            self._admit(authority, registration)
        published, output_status = self._outbound(authority, registration, may_publish=self.owner._started)
        status = status or output_status
        pending = self.store.pending_count(authority)
        draining = not enabled and bool(pending)
        return _reply(status or ("draining" if draining else "disabled" if not enabled else "working" if pending else "idle"),
            enabled=enabled, draining=draining, accepted=accepted, published=published, pending=pending)

    def operation(self, action, payload):
        if (action not in ("enable", "disable", "tick", "revoke") or type(payload) is not dict
                or set(payload) != {"owner_handle", "epoch"} or not _hex(payload["owner_handle"], 32)
                or type(payload["epoch"]) is not int or not 0 < payload["epoch"] < 2**64):
            return _reply("unavailable")
        coordinates = payload["owner_handle"], payload["epoch"]
        if action == "revoke":
            self.revoke(coordinates)
            return _reply("revoked")
        if not self._operation.acquire(blocking=False):
            return _reply("busy")
        authority = None
        try:
            authority = self._connect(coordinates)
            return self._tick(authority) if action == "tick" else self._toggle(authority, action == "enable")
        except _AuthenticationRenewed:
            with self._state:
                if self._closed or self._active is not authority or coordinates in self._retired:
                    return _reply("revoked")
                # Keep process-local proof while the next tick verifies the new
                # grant. No effect may use it while the active grant is absent.
                self._renewing, self._active = authority, None
            return _reply("unavailable")
        except GuestError as error:
            if error.status == "unavailable" and authority is not None:
                try:
                    registration = self.store.registration(authority.key)
                    pending = self.store.pending_count(authority)
                    enabled = bool(registration and registration["enabled"])
                    return _reply(error.status, enabled=enabled, draining=not enabled and bool(pending), pending=pending)
                except (MobileIdentityError, sqlite3.Error):
                    pass
            return _reply(error.status)
        except sqlite3.Error:
            return _reply("storage_failed")
        except (HubRuntimeError, MobileIdentityError, MobileWorkspaceError, OSError, ValueError):
            return _reply("unavailable")
        finally:
            self._operation.release()
