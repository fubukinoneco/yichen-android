"""Test APK only: passively correlate original microphone/STT/Run/M01/TTS.

Never submit input, consume capture tickets, acknowledge deliveries, or fabricate
speech results. Physical recording/playback evidence belongs to the Kotlin driver.
"""
import hashlib
import json
import threading
from pathlib import Path


class VoiceProbeError(RuntimeError):
    pass


def _check(value, code):
    if not value:
        raise VoiceProbeError(code)


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_voice_source(event, transcript, snapshot):
    """The actual inbound event is the source, never a text/time lookup."""
    _check(event.metadata.get("standard_information", {}).get("input_modality") == "voice",
           "voice_root_modality_missing")
    content = event.payload.content
    _check(len(content) == 1 and content[0].kind == "text" and content[0].text == transcript,
           "voice_root_not_original_transcript")
    _check(snapshot.get("direction") == "inbound", "voice_snapshot_not_inbound")
    facts = [item for item in snapshot.get("extensions", [])
             if item.get("namespace") == "beichen.interaction" and item.get("type_name") == "modality"]
    _check(len(facts) == 1 and facts[0].get("visibility") == "fact_only" and
           facts[0].get("value") == {"note": "\u8bed\u97f3\u8f93\u5165", "input_modality": "voice",
                                    "output_modalities": []}, "voice_m01_fact_missing_or_duplicate")


class RegisteredVoiceProbe:
    def __init__(self, bridge, registered):
        self.bridge, self.registered = bridge, registered
        self.state = registered["_state"]
        self._lock = threading.RLock()
        self._owner = None
        self._owners = []
        self._originals = []
        self._case = None
        self._mode = "ptt"
        self._original_wake_preferences = None
        self._transcriptions = []
        self._syntheses = []
        self._proofs = {}
        self._restored = False
        host = self.registered["_scope"](self.bridge)
        self._identity, self._scope, self._root = host.identity, host.scope, host.database.path.parent.resolve()
        self._original_settings = self.settings()
        self._original_catalog = self._catalog_configuration()

    def _catalog_configuration(self):
        self.registered["_scope"](self.bridge)
        catalog = self.bridge._channel_catalog
        _check(catalog is not None, "voice_original_catalog_missing")
        snapshot = catalog.snapshot()
        return {"revision": snapshot["catalog_revision"], "bindings": snapshot["bindings"],
            "model_permissions": snapshot["model_permissions"], "channels": {
                row["channel"]["channel_id"]: {"definition": row["channel"],
                    "generation": None if row["credential"] is None else row["credential"]["generation"],
                    "credential_policy": None if row["credential"] is None else {
                        key: row["credential"][key] for key in ("credential_ref", "storage", "remembered")}}
                for row in snapshot["channels"]}}

    def _catalog_restored(self):
        from core.yichen_llm_workbench.v2.credential_store import CredentialNotConfigured
        current, original = self._catalog_configuration(), self._original_catalog
        _check(current["revision"] >= original["revision"] and current["bindings"] == original["bindings"]
               and current["model_permissions"] == original["model_permissions"]
               and set(current["channels"]) == set(original["channels"]), "voice_original_catalog_not_preserved")
        primary = original["bindings"]["beichen"]["primary_chat"]
        selected = None if primary is None else primary["channel_id"]
        old_generations_rejected = 0
        for identifier, before in original["channels"].items():
            after = current["channels"][identifier]
            _check(after["definition"] == before["definition"] and
                   after["credential_policy"] == before["credential_policy"], "voice_original_catalog_not_preserved")
            if identifier != selected or before["generation"] is None:
                _check(after["generation"] == before["generation"], "voice_unrelated_credential_generation_changed")
            else:
                _check(type(after["generation"]) is int and after["generation"] >= before["generation"],
                       "voice_credential_generation_rewound")
                if after["generation"] > before["generation"]:
                    try:
                        self.bridge._channel_catalog.credentials.authorize_channel(identifier,
                            expected_generation=before["generation"])
                    except CredentialNotConfigured:
                        old_generations_rejected += 1
                    else:
                        raise VoiceProbeError("voice_stale_credential_generation_admitted")
        return old_generations_rejected

    def settings(self):
        from mobile_speech import request_speech_settings
        host = self.registered["_scope"](self.bridge)
        catalog = self.bridge._channel_catalog
        _check(catalog is not None, "voice_original_catalog_missing")
        snapshot = catalog.snapshot()
        bindings = snapshot["bindings"]["beichen"]
        return {"model_permissions": dict(snapshot["model_permissions"]),
                "stt": bindings.get("stt"), "tts": bindings.get("tts"),
                "preferences": request_speech_settings(host.database.path.parent, host, "status", {})["preferences"]}

    def remember(self):
        return {"verified": True, "original_settings": self._original_settings}

    def _wake_status(self):
        from mobile_voice_wake import request_voice_wake_settings
        host = self.registered["_scope"](self.bridge)
        return request_voice_wake_settings(host.database.path.parent, host, "wake.status", {}, owner=self.bridge._owner)

    def _wake_preferences(self):
        return self._wake_status()["preferences"]

    def begin(self):
        from mobile_owner import MobileBeichenOwner
        from mobile_speech import BUILTIN_SPEECH_CHANNEL_ID, BUILTIN_SPEECH_MODELS
        _check(not self._originals and not self._owners, "voice_observer_already_bound")
        settings = self.settings()
        _check(settings["model_permissions"]["local_allowed"] is True and
               settings["model_permissions"]["nonlocal_allowed"] ==
               self._original_settings["model_permissions"]["nonlocal_allowed"], "voice_model_permissions_invalid")
        for role in ("stt", "tts"):
            _check(settings[role] == {"channel_id": BUILTIN_SPEECH_CHANNEL_ID,
                                     "model_id": BUILTIN_SPEECH_MODELS[role]}, "voice_builtin_role_unbound")
        def observe_start(original):
            def observe(owner, *args, **kwargs):
                self._attach_owner(owner)
                return original(owner, *args, **kwargs)
            return observe
        self._replace(MobileBeichenOwner, "start", observe_start)
        owner = self.bridge._owner
        if owner is not None:
            self._attach_owner(owner)
        return {"verified": True, "original_owner_observer_installed": owner is not None,
                "natural_owner_start_observer_installed": True, "replacement_speech_port": False}

    def _replace(self, target, name, wrapper):
        original = getattr(target, name)
        wrapped = wrapper(original)
        setattr(target, name, wrapped)
        self._originals.append((target, name, original, wrapped))

    def _check_owner_scope(self, owner):
        host = self.registered["_scope"](self.bridge)
        _check(owner.formal_host is host and host.identity is self._identity and host.scope == self._scope and
               owner.root.resolve() == self._root, "voice_original_owner_scope_changed")

    def _current_owner(self, owner):
        self._check_owner_scope(owner)
        _check(owner is self._owner and owner is self.bridge._require_owner(), "voice_original_owner_changed")

    def _attach_owner(self, owner):
        self._check_owner_scope(owner)
        with self._lock:
            if not self._owners:
                _check(owner.local_only is True and self._case in {None, "cancel", "manual", "wake"},
                       "voice_local_owner_not_first")
            else:
                previous = self._owner
                first_case = "wake" if self._mode == "wake" else "manual"
                _check(len(self._owners) == 1 and previous.local_only is True and owner.local_only is False and
                       self._case == first_case and (self._mode == "wake" or "cancel" in self._proofs) and
                       len(self._transcriptions) == 1 and self._transcriptions[0][0] == first_case and
                       not previous._started and not previous._configuration_active and
                       not previous._close_failed and not previous._runtime_cleanup_unknown,
                       "voice_unexpected_owner_start")
            _check(owner.app.llm_core_runtime.shared_call_queue is owner.call_queue,
                   "voice_original_queue_not_shared")
            self._owner = owner
            self._owners.append(owner)
        commands, speech = owner.speech_commands, owner.app.speech

        def transcribe_file(original):
            def observe(source, *args, **kwargs):
                self._current_owner(owner)
                with self._lock:
                    case = self._case
                _check(case in {"manual", "auto", "wake"}, "unexpected_microphone_transcription")
                _check(Path(source).resolve().parent == (owner.root / "uploads/microphone").resolve() and
                       kwargs.get("trusted_inside_data_root") is True, "voice_stt_not_original_microphone_file")
                return original(source, *args, **kwargs)
            return observe

        def transcribe_ticket(original):
            def observe(ticket):
                self._current_owner(owner)
                result = original(ticket)
                self._current_owner(owner)
                _check(result.get("capture_ticket") == ticket and result.get("input_kind") == "microphone" and
                       result.get("submitted") is False and isinstance(result.get("text"), str) and
                       result["text"].strip(), "voice_original_stt_result_invalid")
                with self._lock:
                    self._transcriptions.append((self._case, ticket, result["text"]))
                return result
            return observe

        def synthesize(original):
            def observe(text, preferences, audio):
                self._current_owner(owner)
                result = original(text, preferences, audio)
                self._current_owner(owner)
                with self._lock:
                    self._syntheses.append((self._case, _hash(text), dict(preferences), result))
                return result
            return observe

        self._replace(speech, "transcribe_file", transcribe_file)
        self._replace(commands, "_transcribe_microphone", transcribe_ticket)
        self._replace(commands, "_prepare_audio_delivery", synthesize)

    def arm(self, raw):
        value = json.loads(raw)
        _check(set(value) == {"case", "session_id"} and value["case"] in {"cancel", "manual", "auto", "wake"},
               "voice_case_invalid")
        self.registered["_scope"](self.bridge)
        _check(self._originals and self._owner is self.bridge._owner and self._case is None and
               value["case"] not in self._proofs and value["session_id"] in self.state["sessions"],
               "voice_case_order_or_session_invalid")
        if value["case"] == "wake":
            _check(not self._proofs and not self._transcriptions and not self._syntheses and
                   len(self._owners) <= 1, "voice_wake_case_not_single_scope")
        else:
            _check(self._mode == "ptt", "voice_case_mode_changed")
        if value["case"] == "auto":
            _check(len(self._owners) == 2 and not self._owner.local_only and "manual" in self._proofs,
                   "voice_auto_owner_not_original_normal")
        expected = value["case"] in {"auto", "wake"}
        preferences = self.settings()["preferences"]
        _check(preferences == {"tts_enabled": True, "auto_play_replies": expected,
                               "include_text_with_voice": True}, "voice_original_preferences_not_applied")
        if value["case"] == "wake":
            wake_status = self._wake_status()
            original_wake = wake_status["preferences"]
            _check(original_wake["enabled"] is False, "voice_preexisting_wake_preference_enabled")
            _check(isinstance(wake_status.get("effective_word"), str) and wake_status["effective_word"].strip(),
                   "voice_wake_effective_word_missing")
            self._original_wake_preferences = original_wake
            self._mode = "wake"
        self._case = value["case"]
        self._session = value["session_id"]
        result = {"verified": True}
        if self._mode == "wake":
            result["original_wake_preferences"] = dict(self._original_wake_preferences)
            result["effective_wake_word"] = wake_status["effective_word"]
        return result

    def observe_cancel(self, session):
        _check(self._case == "cancel" and session == self._session, "voice_cancel_order_invalid")
        _check(len(self._owners) == 1 and self._owner.local_only is True, "voice_cancel_not_local_owner")
        self._current_owner(self._owner)
        runs = self.registered["_dispatch"](self.bridge, "runs", session, "")["run_ids"]
        with self._lock:
            _check(not runs and not self._transcriptions and not self._syntheses,
                   "voice_cancel_started_stt_run_or_tts")
        self._proofs["cancel"] = {"verified": True, "new_runs": 0, "stt_calls": 0, "tts_calls": 0}
        self._case = None
        return self._proofs["cancel"]

    def observe(self, session, run_id):
        case = self._case
        _check(case in {"manual", "auto", "wake"} and session == self._session, "voice_observation_order_invalid")
        self.registered["_scope"](self.bridge)
        owner = self.bridge._require_owner()
        self._current_owner(owner)
        _check(len(self._owners) == 2 and not owner.local_only, "voice_run_not_original_normal_owner")
        summary = self.registered["_run"](self.bridge, session, run_id)
        _check(summary["run_status"] == "completed" and summary["final_acked"] and
               summary["final_preview_matches"] and summary["final_count"] == summary["ui_receipt_count"] == 1,
               "voice_original_run_or_ui_ack_incomplete")
        event = owner.app.runtime_state.run_repository.get(run_id).root_event
        with self._lock:
            transcripts = [item for item in self._transcriptions if item[0] == case]
            syntheses = [item for item in self._syntheses if item[0] == case]
        _check(len(transcripts) == 1, "voice_stt_not_single_ticket")
        transcript = transcripts[0][2]
        host = owner.formal_host
        with self.registered["_readonly"](host.database.path) as db:
            rows = db.execute("SELECT canonical_memory_id,source_event_id,origin_m01_information_id,"
                              "origin_m01_final_hash,final_standard_information_json "
                              "FROM formal_memory_records WHERE workspace_id=? AND source_run_id=? LIMIT 65",
                              (host.scope.workspace_id, run_id)).fetchall()
            _check(len(rows) <= 64, "voice_source_memory_bound_exceeded")
            inbound = [(row, json.loads(row["final_standard_information_json"])) for row in rows
                       if json.loads(row["final_standard_information_json"]).get("direction") == "inbound"]
            if not inbound:
                return {"verified": False, "m01_pending": True}
            _check(len(inbound) == 1, "voice_inbound_memory_duplicate")
            row, snapshot = inbound[0]
            admission = owner.app.runtime_state.information_control.query(event_id=event.event_id)
            final_information = None if admission is None else admission.final_information
            _check(final_information is not None and admission.run_id == run_id and
                   row["origin_m01_information_id"] == final_information.information_id and
                   row["origin_m01_final_hash"] == final_information.final_hash and
                   row["source_event_id"] == final_information.source_proof.external_message_id and
                   snapshot.get("runtime", {}).get("run_id") == run_id, "voice_m01_source_not_exact_run_event")
            validate_voice_source(event, transcript, snapshot)
            verified = host.memory._read_verified(db, host.scope.workspace_id, row["canonical_memory_id"])
            _check(verified["record_id"] == row["canonical_memory_id"], "voice_memory_verification_missing")
        final = next(item for item in owner.app.runtime.inspect_run_responses(run_id)
                     if item.response is not None and item.response.kind.value == "final")
        text = "".join(item.text for item in final.response.items if getattr(item, "kind", None) == "text")
        prepared = final.prepared_delivery or {}
        matches = [item for item in syntheses if item[1] == _hash(text) and
                   item[2]["auto_play_replies"] is (case in {"auto", "wake"}) and item[3] == prepared]
        _check(len(matches) == 1 and prepared.get("attachments") and not prepared.get("speech_error"),
               "voice_original_tts_not_final_delivery")
        paths = [locator.get("value") for attachment in prepared["attachments"]
                 for locator in attachment.get("locators", []) if locator.get("kind") == "local_path" and
                 isinstance(locator.get("value"), str) and locator["value"].strip()]
        _check(paths, "voice_original_final_audio_path_missing")
        proof = {"verified": True, "case": case, "run_id": run_id, "session_id": session,
                 "input_modality": "voice", "original_stt_ticket_count": 1, "inbound_m01_count": 1,
                 "formal_memory_id": row["canonical_memory_id"], "text_ui_ack_verified": True,
                 "tts_original_prepared_delivery_verified": True,
                 "transcript_sha256": _hash(transcript), "transcript_length": len(transcript)}
        self._proofs[case] = proof
        self._case = None
        # Private test-memory correlation only; Kotlin removes this before archiving.
        return {**proof, "_final_audio_local_path": paths[0]}

    def detach(self):
        for target, name, original, wrapped in reversed(self._originals):
            _check(getattr(target, name) is wrapped, "voice_passive_observer_binding_changed")
            setattr(target, name, original)
        self._originals.clear()
        return {"verified": True, "passive_observers_removed": True}

    def restored(self):
        _check(not self._originals and self.settings() == self._original_settings,
               "voice_original_settings_not_restored")
        if self._mode == "wake":
            _check(self._original_wake_preferences is not None and
                   self._wake_preferences() == self._original_wake_preferences,
                   "voice_original_wake_preferences_not_restored")
        old_generations_rejected = self._catalog_restored()
        self._restored = True
        result = {"verified": True, "original_settings_restored": True, "catalog_preserved": True,
                  "catalog_revision_monotonic": True, "old_credential_generations_rejected": old_generations_rejected}
        if self._mode == "wake":
            result["original_wake_preferences_restored"] = True
        return result

    def cleaned_owner(self):
        from core.beichen_hub.contracts import HubLifecycleStatus
        from core.beichen_hub.llm_gateway import LLMGatewayStatus
        self.finish()
        host = self.registered["_scope"](self.bridge)
        owner = self._owners[1]
        _check(not self._originals and host.identity is self._identity and
               host.scope == self._scope and owner.formal_host.identity is self._identity and
               owner.formal_host.scope == self._scope and owner.root.resolve() == self._root and
               not owner._close_failed and not owner._runtime_cleanup_unknown, "voice_catalog_cas_cleanup_not_proven")
        self._catalog_restored()
        _check(self.settings() == self._original_settings, "voice_original_settings_not_restored")
        if self._mode == "wake":
            _check(self._wake_preferences() == self._original_wake_preferences,
                   "voice_original_wake_preferences_not_restored")
        runtime, core = owner.app.runtime, owner.app.llm_core_runtime
        if self.bridge._owner is None:
            _check(not owner._started and not owner._application_started and not owner._configuration_active and
                   runtime.lifecycle_status is HubLifecycleStatus.STOPPED and
                   owner.app.llm_gateway.status is LLMGatewayStatus.STOPPED and core._running is False,
                   "voice_catalog_cas_cleanup_not_proven")
            return owner

        # Catalog restoration may publish in place; observing cleanup never stops that owner.
        _check(self.bridge._owner is owner and owner.formal_host is host and not owner.local_only and
               owner.channel_catalog is self.bridge._channel_catalog and owner._started and
               owner._application_started and owner._configuration_active and
               runtime.lifecycle_status is HubLifecycleStatus.RUNNING and
               owner.app.llm_gateway.status is LLMGatewayStatus.RUNNING and core._running is True and
               not core._mobile_publication_cleanup_unknown, "voice_catalog_cas_cleanup_not_proven")
        publication = owner.catalog_publication_status()
        projection = owner.channel_projection
        expected = owner.channel_catalog.runtime_projection(allow_unconfigured=True)
        _check(publication["configuration_owner"] == "beichen" and not publication["publication_pending"] and
               publication["publication_error"] is None and projection is not None and
               publication["published_catalog_revision"] == projection.catalog_revision == expected.catalog_revision and
               projection.bindings == expected.bindings and projection.beichen_binding == expected.beichen_binding and
               projection.core_channels == expected.core_channels and core.channels_config == expected.core_channels and
               projection.credential_bindings == expected.credential_bindings,
               "voice_catalog_publication_not_applied")
        applied = owner.channel_catalog.frozen_runtime_snapshot(projection)
        _check(applied["bindings"] == self._original_catalog["bindings"] and
               applied["model_permissions"] == self._original_catalog["model_permissions"],
               "voice_catalog_publication_not_applied")
        coordinator = runtime._coordinator
        _check(coordinator is not None and owner._managed_mutation_allowed() and
               host.formal_execution_active_count() == 0, "voice_owner_not_quiescent")
        with coordinator._condition:
            _check(not coordinator.active_count and not coordinator.queued_count, "voice_owner_not_quiescent")
        demand = owner.call_queue.physical_demand()
        health = owner.app.capability_executor.health()
        signals = owner.automatic_tasks.snapshot()
        gateway = owner.app.llm_gateway.health()
        _check(not demand["physical_call_count"] and not demand["waiting_call_count"] and
               not demand["admission_closed"] and not health["active_executions"] and
               not health["abandoned_running_executions"] and not owner.app.scheduler.original_execution_count() and
               not signals["pending"] and not signals["executing"] and
               (owner.formal_automatic is None or not owner.formal_automatic.active_count()) and
               gateway["pending_invocations"] == gateway["abandoned_invocations"] == 0,
               "voice_owner_not_quiescent")
        with core._physical_tasks_lock, core._worker_lock:
            _check(not core._physical_tasks and not core._task_ownership and not core._active_workers and
                   core._input_queue.empty() and not core.queue_manager.snapshot(), "voice_owner_not_quiescent")
        speech = owner.speech_commands
        _check(speech is not None, "voice_owner_not_quiescent")
        with speech._lock:
            _check(not speech._closed and not speech._transcribing and not speech._pending,
                   "voice_owner_not_quiescent")
        return owner

    def finish(self):
        expected_cases = {"wake"} if self._mode == "wake" else {"cancel", "manual", "auto"}
        _check(set(self._proofs) == expected_cases and self._case is None and self._restored,
               "voice_batch_incomplete")
        run_cases = ("wake",) if self._mode == "wake" else ("manual", "auto")
        _check(len({self._proofs[name]["run_id"] for name in run_cases}) == len(run_cases),
               "voice_runs_not_distinct")
        _check(len(self._owners) == 2 and self._owners[0].local_only is True and self._owners[1].local_only is False,
               "voice_owner_transition_incomplete")
        if self._mode == "wake":
            _check(self.state.get("runs") == {self._proofs["wake"]["run_id"]} and
                   len(self._transcriptions) == 1, "voice_wake_not_single_run")
        scope = ("original_kws_microphone_stt_run_m01_tts_with_kotlin_physical_evidence"
                 if self._mode == "wake" else "original_mic_stt_run_m01_tts_with_kotlin_physical_evidence")
        proof = {"verified": True, "scope": scope,
                "cases": self._proofs, "original_settings_restored": True,
                "observed_owner_sequence": ["local", "normal"],
                "capture_or_playback_proven_by_python": False, "test_conversations_and_m01_retained": True}
        if self._mode == "wake":
            proof["mode"] = "wake"
            proof["original_wake_preferences_restored"] = True
        return proof


def create_registered_voice_probe(bridge, registered):
    return RegisteredVoiceProbe(bridge, registered)
