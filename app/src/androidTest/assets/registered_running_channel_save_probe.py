"""Test APK only: observe two original UI saves around one existing real Run.

This observer never applies configuration, submits input, publishes routes or
ACKs a response. The Kotlin driver edits one trailing slash and restores it.
"""
from copy import deepcopy
import json
import re


class RunningChannelSaveError(RuntimeError):
    def __init__(self, suffix):
        self.code = "running_channel_save." + suffix
        super().__init__(self.code)


def _check(value, code):
    if not value:
        raise RunningChannelSaveError(code)


def active_window(run, request_count, phase):
    status = run["run_status"]
    active = status == "running" and request_count > 0
    terminal = status in {"completed", "failed", "cancelled", "timed_out"}
    reason = ("ready" if active else "run_terminal" if terminal else
              "physical_request_not_entered" if status == "running" else "run_not_running")
    return {"active_observed": active, "run_terminal": terminal, "phase": phase,
            "run_status": status, "request_count": request_count, "reason": reason}


class RegisteredRunningChannelSaveProbe:
    def __init__(self, bridge, registered, session, run_id):
        self.bridge, self.registered = bridge, registered
        self.session, self.run_id = session, run_id
        state = registered["_state"]
        _check(session in state["sessions"] and run_id in state["runs"], "run_not_registered")
        self.host = registered["_scope"](bridge)
        self.owner = bridge._require_owner()
        self.app, self.catalog = self.owner.app, self.owner.channel_catalog
        self.guard = state["guard"]
        self.workbench_owner = getattr(bridge, "_workbench_owner", None)
        self.workbench_path = self.host.database.path.parent / "workbench-channels" / "catalog.sqlite3"
        self.workbench_inventory = registered["_catalog_inventory"](self.workbench_path, self.host.scope)
        _check(self.owner.formal_host is self.host and self.catalog is bridge._channel_catalog
               and self.catalog.owner == "beichen" and self.guard is not None,
               "owner_not_original")
        self.original = self.catalog.snapshot()
        self.projection = self.owner.channel_projection
        self.identifier = state["channel"]["channel_id"]
        rows = [row for row in self.original["channels"]
                if row["channel"]["channel_id"] == self.identifier]
        _check(len(rows) == 1 and rows[0]["channel"] == state["channel"], "configuration_not_original")
        definition, credential = rows[0]["channel"], rows[0]["credential"]
        _check(credential is not None and credential["credential_present"] is True
               and credential["storage"] == "session" and credential["remembered"] is False
               and credential["restore_error"] is None, "credential_not_session_only")
        _check(definition["adapter"] == definition["provider_id"] == "volcengine"
               and definition["channel_role"] == "chat" and definition["auth_kind"] == "bearer"
               and definition["enabled"] is True and definition["max_concurrent"] == 1
               and definition["native_web_search_enabled"] is False, "ui_save_would_change_business_fields")
        self.credential_generation = credential["generation"]
        self.endpoint = definition["base_url"]
        _check(isinstance(self.endpoint, str) and self.endpoint and not self.endpoint.endswith("//"),
               "endpoint_not_single_slash_candidate")
        self.alternate = self.endpoint[:-1] if self.endpoint.endswith("/") else self.endpoint + "/"
        _check(self.alternate != self.endpoint and self.alternate.rstrip("/") == self.endpoint.rstrip("/"),
               "endpoint_target_changed")
        self.revision = self.original["catalog_revision"]
        publication = self.owner.catalog_publication_status()
        _check(publication["configuration_owner"] == "beichen"
               and publication["publication_pending"] is False and publication["publication_error"] is None
               and publication["published_catalog_revision"] == self.revision
               and self.projection.catalog_revision == self.revision and self._core_matches(self.projection),
               "preexisting_publication")
        self.old_receipts = set(self._receipts())
        self.pending_observed = False
        self.saved_observed = False
        self.applied_observed = False
        self._current()

    def _current(self):
        _check(self.registered["_scope"](self.bridge) is self.host
               and self.bridge._owner is self.owner and self.bridge._require_owner() is self.owner
               and self.owner.app is self.app
               and self.owner.formal_host is self.host and self.owner.channel_catalog is self.catalog
               and self.bridge._channel_catalog is self.catalog
               and self.registered["_state"]["guard"] is self.guard, "scope_or_owner_changed")
        _check(getattr(self.bridge, "_workbench_owner", None) is self.workbench_owner,
               "workbench_owner_changed")
        _check(self.registered["_catalog_inventory"](self.workbench_path, self.host.scope)
               == self.workbench_inventory, "workbench_catalog_changed")
        return self.registered["_workbench_fixture_state"](self.bridge, self.host)

    def _run(self):
        return self.registered["_run"](self.bridge, self.session, self.run_id)

    def _active(self, run):
        return run["run_status"] == "running" and self.guard.count > 0

    def _receipts(self):
        with self.catalog.database.transaction(write=False) as db:
            rows = db.execute("SELECT caller_key,response_json,secret_action FROM mobile_channel_receipts").fetchall()
        _check(len(rows) <= 256, "receipt_bound_exceeded")
        return {row["caller_key"]: row for row in rows}

    def _saved(self, offset):
        snapshot = self.catalog.snapshot()
        expected = deepcopy(self.original)
        expected["catalog_revision"] = self.revision + offset
        if offset == 1:
            for row in expected["channels"]:
                if row["channel"]["channel_id"] == self.identifier:
                    row["channel"]["base_url"] = self.alternate
        receipts = self._receipts()
        added = [row for key, row in receipts.items() if key not in self.old_receipts]
        if snapshot == self.original and not added and offset == 1:
            return False
        if offset == 2 and snapshot["catalog_revision"] == self.revision + 1 and len(added) == 1:
            _check(self.saved_observed, "restore_before_save")
            waiting = deepcopy(expected)
            waiting["catalog_revision"] -= 1
            for row in waiting["channels"]:
                if row["channel"]["channel_id"] == self.identifier:
                    row["channel"]["base_url"] = self.alternate
            _check(snapshot == waiting, "unexpected_catalog_mutation")
            return False
        _check(snapshot == expected and len(added) == offset, "unexpected_catalog_mutation")
        found = set()
        for row in added:
            _check(re.fullmatch(r"android-ui-[a-f0-9-]{36}", row["caller_key"]) is not None
                   and row["secret_action"] == 0, "not_original_session_only_ui_save")
            receipt = json.loads(row["response_json"])
            _check(receipt["channel_id"] == self.identifier
                   and receipt["credential_generation"] == self.credential_generation
                   and receipt["changed"] is True and receipt["replayed"] is False,
                   "ui_receipt_not_changed_cas")
            found.add(receipt["catalog_revision"])
        _check(found == set(range(self.revision + 1, self.revision + offset + 1)), "receipt_revision_mismatch")
        return True

    def begin(self, run=None):
        workbench = self._current()
        run = self._run() if run is None else run
        _check(self.catalog.snapshot() == self.original, "configuration_changed_before_save")
        return {**active_window(run, self.guard.count, "begin"), "channel_id": self.identifier,
                "original_endpoint": self.endpoint, "alternate_endpoint": self.alternate,
                "catalog_revision": self.revision, **workbench}

    def before_save(self):
        workbench = self._current()
        _check(self.catalog.snapshot() == self.original and set(self._receipts()) == self.old_receipts,
               "configuration_changed_before_save")
        return {**active_window(self._run(), self.guard.count, "before_save"), **workbench}

    def saved(self):
        workbench = self._current()
        if not self._saved(1):
            return {"saved": False}
        self.saved_observed = True
        run, publication = self._run(), self.owner.catalog_publication_status()
        _check(publication["configuration_owner"] == "beichen" and publication["publication_error"] is None,
               "publication_failed_after_save")
        active = self._active(run)
        pending = (publication["publication_pending"] is True
                   and publication["published_catalog_revision"] == self.revision)
        old = self.owner.channel_projection is self.projection and self._core_matches(self.projection)
        if active:
            _check(pending and old, "active_run_projection_changed")
        self.pending_observed = self.pending_observed or active and pending and old
        return {"saved": True, "changed": True, "catalog_revision": self.revision + 1,
                "active_at_receipt": active, "pending_observed": self.pending_observed,
                "old_projection_preserved": old, "credential_generation_unchanged": True,
                "credential_storage": "session", "credential_remembered": False,
                "restore_required": True, **workbench}

    def _core_matches(self, projection):
        exclusion = {"channels": {"__all__": {"api_key"}}}
        actual = self.app.llm_core_runtime.channels_config.model_dump(mode="json", exclude=exclusion)
        expected = projection.core_channels.model_dump(mode="json", exclude=exclusion)
        return actual == expected

    def _applied(self, offset):
        publication = self.owner.catalog_publication_status()
        _check(publication["configuration_owner"] == "beichen" and publication["publication_error"] is None,
               "publication_failed_after_save")
        if publication["publication_pending"]:
            return False
        projection = self.owner.channel_projection
        _check(publication["published_catalog_revision"] == self.revision + offset
               and projection.catalog_revision == self.revision + offset, "publication_revision_mismatch")
        demand = self.owner.call_queue.physical_demand()
        _check(self._core_matches(projection) and self.owner._managed_mutation_allowed()
               and demand["physical_call_count"] == demand["waiting_call_count"] == 0,
               "publication_not_original_idle_core")
        return True

    def applied(self):
        workbench = self._current()
        _check(self.saved_observed and self._saved(1), "saved_receipt_not_observed")
        run = self._run()
        _check(run["run_status"] == "completed" and run["final_acked"] is True
               and run["final_preview_matches"] is True and run["final_count"] > 0
               and run["final_count"] == run["ui_receipt_count"], "original_run_ack_incomplete")
        self.applied_observed = self._applied(1)
        return {"applied": self.applied_observed, "same_run_final_ack": True,
                "catalog_revision": self.revision + 1, "pending_observed": self.pending_observed,
                "restore_required": True, **workbench}

    def restored(self):
        workbench = self._current()
        _check(self.applied_observed, "restore_before_idle_publication")
        if not self._saved(2) or not self._applied(2):
            return {"restored": False, "restore_required": True}
        return {"restored": True, "restore_required": False, "pending_observed": self.pending_observed,
                "catalog_revision": self.revision + 2, "same_owner_and_scope": True,
                "original_configuration_restored": True, "credential_generation_unchanged": True,
                "credential_storage": "session", "credential_remembered": False,
                "observer_model_submissions": 0, **workbench}


def create_registered_running_channel_save_probe(bridge, registered, session, run_id):
    return RegisteredRunningChannelSaveProbe(bridge, registered, session, run_id)
