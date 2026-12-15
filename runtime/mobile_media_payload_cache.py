"""Private native payload leases; no secondary file inventory or remote authority."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import json
import re
from uuid import uuid4


EXPIRED = "mobile.chat_media.expired"
_TERMINAL = frozenset({"completed", "failed", "cancelled", "timed_out"})


class MobileMediaPayloadCache:
    def __init__(self, identity, *, scope=None):
        self.identity = identity
        self._expected = None if scope is None else (scope.auth_session_id, scope.auth_generation)

    @contextmanager
    def _settlement_guard(self):
        # Match ingress lock order; command() still validates the live scope for every operation.
        lock = self.identity._lock
        if not lock.acquire(blocking=False):
            yield False
            return
        try:
            yield True
        finally:
            lock.release()

    def command(self, action, **payload):
        with self.identity.authenticated_operation() as current:
            if self._expected is not None and self._expected != (current["auth_session_id"], current["generation"]):
                raise RuntimeError("mobile.attachments.scope_changed")
            result = self.identity._workspace_call("media_payload_cache", command={"action": action, **payload})
        if not isinstance(result, dict):
            raise RuntimeError("mobile.payload_cache.invalid")
        return result

    def reserve(self, path, lease, scope, *, sha256=None, size_bytes=None):
        return self.command("reserve", path=path, lease=lease, scope=scope,
            sha256=sha256, size_bytes=size_bytes)

    def commit(self, path, lease, *, sha256=None, size_bytes=None):
        return self.command("commit", path=path, lease=lease, sha256=sha256, size_bytes=size_bytes)

    def bind(self, path, lease, next_lease, scope):
        return self.command("bind", path=path, lease=lease, next_lease=next_lease, scope=scope)

    def inspect(self, path):
        return self.command("inspect", path=path)

    def require_available(self, path):
        if self.inspect(path).get("expired") is True:
            raise RuntimeError(EXPIRED)


def for_identity(identity, *, scope=None):
    return MobileMediaPayloadCache(identity, scope=scope) if callable(getattr(identity, "_workspace_call", None)) else None


def scope_for_record(record):
    target = record.root_event.reply_target
    if target is not None and target.adapter == "yichen_framework":
        address = target.address
        scope = address.get("scope")
        kind = "server" if isinstance(scope, dict) and scope.get("kind") == "server" else "personal"
        return kind + ":" + address["workspace_id"] + ":" + address["conversation_id"]
    return "local:" + record.root_event.session.session_id


def _native_references(event, root):
    """Only the original connector's typed upload references, never user prose."""
    from core.beichen_hub.contracts import AttachmentReference
    from mobile_voice_messages import VOICE_SOURCE, voice_reference

    if event.source.adapter != "native_frontend" or event.source.instance_id != "native-default":
        return []
    standard = event.metadata.get("standard_information", {})
    if not isinstance(standard, dict) or standard.get("connector_id") != "native.interaction.main":
        return []
    references = []
    parts = standard.get("payload_parts", [])
    if not isinstance(parts, list):
        return []
    for part in parts:
        if not isinstance(part, dict):
            continue
        attachment = part.get("attachment")
        metadata = attachment.get("metadata") if isinstance(attachment, dict) else None
        part_metadata = part.get("metadata")
        if isinstance(metadata, dict) and metadata.get("source") == VOICE_SOURCE:
            references.append(voice_reference(AttachmentReference.model_validate(attachment), root))
            continue
        if isinstance(metadata, dict) and metadata.get("source") == "android_framework_sticker":
            locators = attachment.get("locators", [])
            if (not isinstance(locators, list) or len(locators) != 1 or not isinstance(locators[0], dict)
                    or locators[0].get("kind") != "local_path" or not isinstance(locators[0].get("value"), str)):
                continue
            path = Path(locators[0]["value"])
            if path.parent != root / "documents" / "uploads":
                continue
            value = {"path": "uploads/" + path.name, "attachment_id": attachment.get("attachment_id"),
                "sha256": attachment["metadata"].get("sha256"), "size_bytes": attachment.get("size_bytes")}
        elif (part.get("part_type") == "system_hint"
                and isinstance(part_metadata, dict) and part_metadata.get("source") == "native_media_preprocessing"
                and str(part_metadata.get("code", "")).startswith("android.local_document.att_")):
            try:
                value = json.loads(part["content"])
            except (ValueError, KeyError, TypeError):
                continue
            if not isinstance(value, dict) or value.get("storage") != "documents" or value.get("contents_included") is not False:
                continue
        else:
            continue
        relative = value.get("path", "")
        match = re.fullmatch(r"uploads/([0-9a-f]{32})\.[a-z0-9]{1,10}", relative) if isinstance(relative, str) else None
        if (match is None or value.get("attachment_id") != "att_" + match[1]
                or re.fullmatch(r"[0-9a-f]{64}", str(value.get("sha256", ""))) is None
                or type(value.get("size_bytes")) is not int or not 0 <= value["size_bytes"] <= 256 * 1024 * 1024):
            continue
        references.append({"path": relative, "sha256": value["sha256"], "size_bytes": value["size_bytes"], "token": match[1]})
    return references


def submit_native_event(owner, event):
    """Reuse Core's submitter while making the existing handoff recoverable."""
    from core.beichen_hub.contracts import canonical_json_hash
    from mobile_local_file_references import native_local_references, reference_acceptance
    cache, runtime = getattr(owner, "media_payload_cache", None), owner.app.runtime
    local_references = native_local_references(event)
    accepted = reference_acceptance(owner, event, local_references) if local_references else None

    def submit():
        if accepted is not None:
            return runtime.submit_event_with_acceptance(event, on_accepted=accepted)
        return runtime.submit_event(event)

    references = _native_references(event, owner.root) if cache is not None else []
    if not references:
        return submit()
    if len(references) == 1 and references[0]["path"].startswith("artifacts/speech-"):
        # Private recording artifacts are not SAF uploads. Keep their existing
        # prepared lease until the original native event has been admitted.
        voice = references[0]
        with runtime._lock:
            result = submit()
            if result.accepted:
                try:
                    cache.bind(voice["path"], "prepared:" + voice["token"], "run:" + str(result.run_id),
                        "local:" + event.session.session_id)
                except Exception:
                    # Accepted work is not resubmitted. Dead process cleanup
                    # reclaims an interrupted prepared lease.
                    pass
        return result
    operation = uuid4().hex
    lease = "admission:" + operation
    scope = "local:" + event.session.session_id
    fingerprint = canonical_json_hash(event.model_dump(mode="json"))
    coordinated = False
    with runtime._lock:
        try:
            for value in references:
                result = cache.command("coordinate", path=value["path"], lease="handoff:" + value["token"],
                    next_lease=lease, scope=scope, journal="native_submission:" + event.deduplication_key,
                    operation=operation, fingerprint=fingerprint)
                coordinated = coordinated or result.get("coordinated") is True
            if coordinated:
                cache.command("advance", lease=lease, phase="durable")
                cache.command("advance", lease=lease, phase="effect_started")
            result = submit()
        except BaseException:
            if coordinated:
                try:
                    entry = _owner_entry(cache, lease)
                    if entry is not None:
                        _recover_native_admission(owner, entry)
                except Exception:
                    pass
            raise
        if coordinated and result.accepted is True:
            try:
                cache.command("advance", lease=lease, phase="effect_complete")
                for value in references:
                    cache.bind(value["path"], lease, "run:" + str(result.run_id), scope)
            except Exception:
                # The accepted result remains accepted; the original event/hash
                # is durable coordination evidence for the next normal tick.
                pass
        elif coordinated:
            try:
                entry = _owner_entry(cache, lease)
                if entry is not None:
                    _recover_native_admission(owner, entry)
            except Exception:
                pass
        return result


def _owner_entry(cache, lease):
    after = None
    for _ in range(64):
        page = cache.command("owners", after=after, limit=128)
        for entry in page.get("owners", []):
            if entry.get("lease") == lease:
                return entry
        after = page.get("next")
        if after is None:
            return None
    return None


def _recover_native_admission(owner, entry):
    from core.beichen_hub.contracts import canonical_json_hash
    from mobile_cold_start import _record_scope
    coordination = entry.get("coordination") or {}
    journal = coordination.get("journal", "")
    operation = coordination.get("operation", "")
    if (not isinstance(journal, str) or not journal.startswith("native_submission:native.interaction.main:")
            or re.fullmatch(r"[0-9a-f]{32}", str(operation)) is None or entry.get("lease") != "admission:" + operation
            or not str(entry.get("scope", "")).startswith("local:")):
        return False
    key = journal.removeprefix("native_submission:")
    repository = owner.app.runtime_state.run_repository
    try:
        record = repository.find_by_deduplication_key(key)
        if record is None:
            # The caller holds Core's submit lock, which the original submitter
            # also holds across registration. No matching submission is in flight.
            phase = coordination.get("phase")
            if phase == "effect_started":
                owner.media_payload_cache.command("advance", lease=entry["lease"], phase="effect_complete")
            elif phase not in {"preparing", "durable", "effect_complete"}:
                return False
            owner.media_payload_cache.command("abort", lease=entry["lease"], keep_origin=False)
            return True
        _record_scope(owner.formal_host, record)
        candidates = [event for event in (record.root_event, *record.interaction_events) if event.deduplication_key == key]
        if len(candidates) != 1 or canonical_json_hash(candidates[0].model_dump(mode="json")) != coordination.get("fingerprint"):
            return False
        event = candidates[0]
        scope = "local:" + event.session.session_id
        expected = {(ref["path"], ref["sha256"], ref["size_bytes"]) for ref in _native_references(event, owner.root)}
        actual = {(ref["path"], ref["sha256"], ref["size_bytes"]) for ref in entry.get("paths", [])}
        if entry.get("scope") != scope or not actual or not actual.issubset(expected):
            return False
        for phase in ("durable", "effect_started", "effect_complete"):
            owner.media_payload_cache.command("advance", lease=entry["lease"], phase=phase)
        for ref in entry["paths"]:
            owner.media_payload_cache.bind(ref["path"], entry["lease"], "run:" + str(record.state.run_id), scope)
        return True
    except Exception:
        return False


def _recover_inbound_admission(owner, entry):
    workspace = getattr(owner, "workspace_runtime", None)
    if workspace is None:
        return False
    event_id, separator, media_id = entry.get("lease", "").removeprefix("inbound:").rpartition(":")
    if not separator or not event_id or not media_id:
        return False
    store, matched = workspace.store, []
    try:
        with store.database.transaction(write=False) as db:
            rows = db.execute("SELECT run_id FROM mobile_workspace_admissions WHERE event_id=? AND run_id IS NOT NULL LIMIT 9",
                (event_id,)).fetchall()
        if len(rows) > 8:
            return False
        actual = {(ref["path"], ref["sha256"], ref["size_bytes"]) for ref in entry.get("paths", [])}
        if not actual:
            return False
        for row in rows:
            record = owner.app.runtime_state.run_repository.get(row["run_id"])
            source = store.source_for_event(record.root_event, inspect_only=True)
            if (source is None or source.run_id != str(record.state.run_id) or source.incoming.get("event_id") != event_id
                    or entry.get("scope") != "personal:" + source.workspace_id + ":" + source.incoming["conversation"]["id"]):
                continue
            expected = set()
            for part in record.root_event.payload.content:
                attachment = getattr(part, "attachment", None)
                if attachment is None or attachment.metadata.get("source") != "android_workspace_media":
                    continue
                ref = attachment.metadata.get("media_ref", {})
                if ref.get("media_id") != media_id:
                    continue
                relative = "deliveries/remote-" + media_id + "-" + str(ref.get("sha256")) + ".bin"
                if (len(attachment.locators) != 1 or attachment.locators[0].value != str(owner.root / "documents" / relative)
                        or attachment.size_bytes != ref.get("byte_length")):
                    continue
                expected.add((relative, ref.get("sha256"), ref.get("byte_length")))
            if actual.issubset(expected):
                matched.append(str(record.state.run_id))
        if len(matched) != 1:
            return False
        for ref in entry["paths"]:
            owner.media_payload_cache.bind(ref["path"], entry["lease"], "run:" + matched[0], entry["scope"])
        return True
    except Exception:
        return False


def bind_local_run(owner, attachments, run_id, session_id):
    from mobile_local_file_references import AndroidLocalFileReference
    cache = getattr(owner, "media_payload_cache", None)
    if cache is None or not attachments:
        return
    for attachment in attachments:
        if isinstance(attachment, AndroidLocalFileReference):
            continue
        token = str(attachment.attachment_id).removeprefix("att_")
        if re.fullmatch(r"[0-9a-f]{32}", token) is None or len(attachment.locators) != 1:
            continue
        path = Path(attachment.locators[0].value)
        if path.parent != owner.root / "documents" / "uploads" or path.name.split(".", 1)[0] != token:
            continue
        # Admission has already succeeded. A failed bookkeeping write must not
        # turn it into an apparent failed send; the durable handoff stays pinned.
        try:
            cache.bind("uploads/" + path.name, "handoff:" + token, "run:" + str(run_id), "local:" + session_id)
        except Exception:
            pass


def bind_workspace_run(owner, content, incoming, workspace_id, run_id):
    cache = getattr(owner, "media_payload_cache", None)
    if cache is None or content is None:
        return
    for part in content["parts"]:
        if part["kind"] != "attachment":
            continue
        ref = part["attachment"]["media_ref"]
        path = "deliveries/remote-" + ref["media_id"] + "-" + ref["sha256"] + ".bin"
        try:
            cache.bind(path, "inbound:" + incoming.event_id + ":" + ref["media_id"], "run:" + str(run_id),
                "personal:" + workspace_id + ":" + incoming.conversation.id)
        except Exception:
            # Exact admission already exists; retain the source's durable lease
            # rather than report an unaccepted event or issue it a second time.
            pass


def _server_inbound_lease(scope_key, thread_id, message_id):
    return f"server-inbound:{scope_key}:{thread_id}:{message_id}"


def _server_guest_image_references(event, root, workspace_id):
    from core.beichen_hub.contracts import AttachmentLocatorKind
    from mobile_workspace.contracts import fail
    from mobile_workspace.inbound_media import SERVER_GUEST_MEDIA_SOURCE, _relative_path

    refs = set()
    for part in event.payload.content:
        attachment = getattr(part, "attachment", None)
        if attachment is None:
            continue
        metadata = attachment.metadata
        if metadata.get("source") != SERVER_GUEST_MEDIA_SOURCE or metadata.get("server_workspace_id") != workspace_id:
            fail("media_source_invalid")
        ref = metadata["media_ref"]
        relative = _relative_path(ref, server_workspace=workspace_id)
        if (len(attachment.locators) != 1 or attachment.locators[0].kind != AttachmentLocatorKind.LOCAL_PATH
                or attachment.locators[0].temporary or attachment.locators[0].value != str(Path(root) / "documents" / relative)
                or attachment.size_bytes != ref["byte_length"]):
            fail("media_source_invalid")
        refs.add((relative, ref["sha256"], ref["byte_length"]))
    return refs


def bind_server_guest_run(owner, event, authority, row, run_id):
    cache = getattr(owner, "media_payload_cache", None)
    if cache is None:
        return
    thread, message = row["thread_id"], row["message_id"]
    lease = _server_inbound_lease(authority.key, thread, message)
    scope = f"server:{authority.workspace_id}:{thread}"
    for path, _, _ in _server_guest_image_references(event, owner.root, authority.workspace_id):
        try:
            cache.bind(path, lease, "run:" + str(run_id), scope)
        except Exception:
            # The download's independent lease still protects the accepted source.
            # Idle settlement can reconcile the original Run, never resubmit it.
            pass


def settle_unadmitted_server_guest_media(owner, store, authority, message):
    cache = getattr(owner, "media_payload_cache", None)
    if cache is None:
        return
    thread_id, message_id = message["thread_id"], message["message_id"]
    try:
        row = store.inbound_media_receipt(authority.key, thread_id, message_id)
        if row is None or row["state"] == "silent":
            cache.command("settle", lease=_server_inbound_lease(authority.key, thread_id, message_id))
    except Exception:
        pass


def _recover_server_inbound_admission(owner, entry):
    lease, scope = entry.get("lease", ""), entry.get("scope", "")
    key = re.fullmatch(r"server-inbound:([0-9a-f]{64}):([0-9a-f]{32}):([0-9a-f]{32})", lease)
    if key is None:
        return
    scope_key, thread_id, message_id = key.groups()
    workspace = re.fullmatch(r"server:([0-9a-f]{32}):" + thread_id, scope)
    guest = getattr(getattr(owner, "workspace_runtime", None), "server_guest", None)
    if workspace is None or guest is None or not guest._operation.acquire(blocking=False):
        return
    # Do not clear a fresh, native-pinned download while _receive is writing its receipt.
    try:
        row = guest.store.inbound_media_receipt(scope_key, thread_id, message_id)
        with guest._state:
            active = guest._active or guest._renewing
        if (row is not None and row["state"] == "received" and active is not None
                and active.key == scope_key and active.workspace_id == workspace[1] and active.grant == row["grant"]):
            return
        cache = owner.media_payload_cache
        if row is not None and row["run_id"] is not None:
            from core.beichen_hub.errors import HUB_RUN_NOT_FOUND, HubRuntimeError
            from mobile_server_guest_content import ADAPTER
            run_id = row["run_id"]
            try:
                record = owner.app.runtime_state.run_repository.get(run_id)
            except HubRuntimeError as error:
                if error.code == HUB_RUN_NOT_FOUND:
                    cache.command("settle", lease=lease)
                return
            event = record.root_event
            target = event.reply_target
            if (str(record.state.run_id) != run_id or event.source.adapter != ADAPTER
                    or event.source.instance_id != scope_key or target is None or target.adapter != ADAPTER
                    or target.instance_id != scope_key or target.address.get("conversation_id") != thread_id
                    or target.reply_to_external_message_id != message_id):
                return
            actual = {(ref["path"], ref["sha256"], ref["size_bytes"]) for ref in entry.get("paths", [])}
            if actual and actual.issubset(_server_guest_image_references(event, owner.root, workspace[1])):
                for path, _, _ in actual:
                    cache.bind(path, lease, "run:" + run_id, scope)
            return
        cache.command("settle", lease=lease)
    except Exception:
        return
    finally:
        guest._operation.release()


def settle_idle_runs(owner):
    """A terminal callback alone cannot prove that physical consumers exited."""
    cache = getattr(owner, "media_payload_cache", None)
    if cache is None or not owner._started or owner._runtime_cleanup_unknown:
        return
    runtime = owner.app.runtime
    coordinator = runtime._coordinator
    if coordinator is None:
        return
    with ExitStack() as stack:
        if not stack.enter_context(cache._settlement_guard()):
            return
        for lock in (runtime._lock, runtime._response_publish_lock, coordinator._condition):
            if not lock.acquire(blocking=False):
                return
            stack.callback(lock.release)
        if coordinator.active_count or coordinator.queued_count or not _managed_consumers_idle(owner):
            return
        health = owner.app.capability_executor.health()
        demand = owner.call_queue.physical_demand()
        core = owner.app.llm_core_runtime
        if (health.get("active_executions", 0) or health.get("abandoned_running_executions", 0)
                or demand.get("physical_call_count", 0) or demand.get("waiting_call_count", 0)
                or callable(getattr(core, "physical_execution_active_count", None)) and core.physical_execution_active_count()
                or owner.formal_host is not None and owner.formal_host.formal_execution_active_count()
                or owner.speech_commands is not None and any(not future.done() for future in owner.speech_commands._pending.values())):
            return
        from mobile_speech_payloads import native_speech_idle, run_for_speech_lease
        speech_port = getattr(owner, "speech_port", None)
        speech_idle = native_speech_idle(speech_port)
        if speech_port is not None and not speech_idle:
            return
        after = None
        for _ in range(64):
            page = cache.command("owners", after=after, limit=128)
            for entry in page.get("owners", []):
                lease = entry.get("lease", "")
                if lease.startswith("admission:"):
                    _recover_native_admission(owner, entry)
                    continue
                if lease.startswith("inbound:"):
                    _recover_inbound_admission(owner, entry)
                    continue
                if entry.get("state") == "cached":
                    continue
                if lease.startswith("server-inbound:"):
                    _recover_server_inbound_admission(owner, entry)
                    continue
                if lease.startswith(("speech:", "speech-run:")):
                    if not speech_idle:
                        continue
                    run_id = run_for_speech_lease(owner, lease)
                elif lease.startswith("run:"):
                    run_id = lease.removeprefix("run:")
                else:
                    continue
                if not run_id:
                    continue
                try:
                    record = runtime.get_run_record(run_id)
                    responses = runtime.inspect_run_responses(run_id)
                except Exception:
                    continue
                if (record.state.status.value in _TERMINAL
                        and all(response.status.value in {"delivered", "dead_letter"} for response in responses)):
                    cache.command("settle", lease=lease)
            after = page.get("next")
            if after is None:
                break


def _managed_consumers_idle(owner):
    if not owner._configuration_active:
        return False
    for port in owner.app.sequence_runtime.node_dispatcher._owner_ports.values():
        snapshot = getattr(port, "snapshot_binding_status", None)
        if callable(snapshot):
            binding = snapshot()
            if binding["active_dispatch_leases"]:
                return False
            ports = (binding["delegate"], binding["original_delegate"])
        else:
            ports = (port,)
        for physical in ports:
            health = getattr(physical, "health", None)
            if callable(health) and health().get("active_owner_leases", 0):
                return False
    sandbox = getattr(owner.app, "mobile_sequence_sandbox", None)
    if sandbox is not None:
        health = sandbox.health()
        if health["active_native_leases"] or health["active_script_owner_leases"] or health["state"] == "cleanup_unknown":
            return False
    return True
