"""Workbench model selection backed by the authenticated Beichen catalog."""
from __future__ import annotations

from contextlib import contextmanager

from mobile_channel_catalog import (
    MobileChannelCatalog, MobileChannelError, MobileRuntimeProjection,
    MobileSharedCredentials, CoreChannelsConfig, WorkbenchChannelsConfig,
    _model_option_ref, channel_credential_ref,
)

from core.yichen_llm_workbench.contracts import LOCAL_LLAMA_ADAPTER, Operation, SUPPORTED_ADAPTERS


WORKBENCH_CHANNELS_MANAGED_BY_BEICHEN = "mobile.channels.workbench_channels_managed_by_beichen"
_UNSELECTED = "mobile.channels.workbench_parent_binding_required"
_INVALID = "mobile.channels.workbench_selected_route_unavailable"
_ADAPTERS = SUPPORTED_ADAPTERS - {LOCAL_LLAMA_ADAPTER}


class MobileWorkbenchModelCatalog(MobileChannelCatalog):
    """Keep Workbench search and its selection local; Beichen owns all routes."""

    def __init__(self, data_root, *, formal_host, beichen_catalog, credential_vault=None):
        if beichen_catalog.owner != "beichen" or beichen_catalog.formal_host is not formal_host:
            raise MobileChannelError("mobile.channels.workbench_source_invalid")
        self.beichen_catalog = beichen_catalog
        super().__init__(data_root, formal_host=formal_host, credential_vault=credential_vault, owner="workbench")
        # Separate frozen consumers let Beichen and Workbench publish at their
        # own idle boundaries without rebinding the other's tasks or credentials.
        self.credentials = MobileSharedCredentials(beichen_catalog)
        self.credentials._runtime_retired = True

    def _restore_protected_credentials(self):
        # Invoked by the base constructor after it validates the database scope.
        # Never load an old Workbench model secret. Search has separate tables
        # and a separate vault namespace; it is not part of this migration.
        with self.database.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mobile_workbench_model_selection (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                revision INTEGER NOT NULL CHECK(revision>0), model_option_ref TEXT,
                invalidated INTEGER NOT NULL DEFAULT 0 CHECK(invalidated IN (0,1)))""")
            db.execute("INSERT OR IGNORE INTO mobile_workbench_model_selection(singleton,revision) VALUES(1,1)")
            db.execute("""INSERT OR IGNORE INTO mobile_channel_vault_cleanup
                SELECT vault_ref FROM mobile_channel_protected_credentials""")
            db.execute("DELETE FROM mobile_channel_bindings")
            db.execute("DELETE FROM mobile_channels")
            db.execute("DELETE FROM mobile_channel_receipts")
            db.execute("DELETE FROM mobile_channel_receipt_tombstones")

    def _reject_independent_channels(self, *args, **kwargs):
        raise MobileChannelError(WORKBENCH_CHANNELS_MANAGED_BY_BEICHEN)

    apply = bind_model = set_model_permissions = import_legacy_configuration = _reject_independent_channels
    restore_credentials = load_session_credential = _reject_independent_channels

    @contextmanager
    def _model_authorized(self):
        with self._authorized(), self.beichen_catalog._authorized():
            yield

    def _selection(self, db):
        self._state(db)
        return db.execute("SELECT revision,model_option_ref,invalidated FROM mobile_workbench_model_selection WHERE singleton=1").fetchone()

    def _published_routes(self, db, state):
        source = self.beichen_catalog
        routes = {}
        if state["nonlocal_allowed"]:
            for identifier, (draft, generation) in source._rows(db).items():
                if (not draft.enabled or draft.channel_role != "chat" or draft.adapter not in _ADAPTERS
                        or source._availability(draft, generation, state) is not None):
                    continue
                for model in draft.models:
                    if Operation.CHAT in model.operations:
                        routes[_model_option_ref(identifier, model.model_id)] = (draft, generation, model)
        return routes

    def _observe_selection(self, db, selection, routes):
        reference = selection["model_option_ref"]
        if reference is not None and not selection["invalidated"] and reference not in routes:
            # Re-creating a route with the same IDs must not reauthorize it.
            db.execute("UPDATE mobile_workbench_model_selection SET invalidated=1,revision=revision+1 WHERE singleton=1")
            return self._selection(db)
        return selection

    def reconcile_model_selection(self):
        """Observe source changes before a later save can restore the same ref."""
        source = self.beichen_catalog
        with self._model_authorized(), source.database.transaction(write=False) as source_db, \
                self.database.transaction() as db:
            selection = self._selection(db)
            if selection["model_option_ref"] is not None and not selection["invalidated"]:
                self._observe_selection(db, selection, self._published_routes(source_db, source._state(source_db)))

    @staticmethod
    def _model_snapshot(catalog_revision, selection, routes):
        reference = selection["model_option_ref"]
        options = []
        for ref, (draft, _, model) in routes.items():
            display_name = draft.options.get("android_display_name")
            if not isinstance(display_name, str) or not display_name.strip():
                display_name = draft.channel_id
            options.append({"model_option_ref": ref, "channel_display_name": display_name,
                            "model_display_name": model.provider_model, "available": True})
        state = "unselected" if reference is None else ("invalid" if selection["invalidated"] else "available")
        return {"catalog_revision": catalog_revision, "selection_revision": selection["revision"],
                "model_option_ref": reference, "selection_state": state, "model_options": options}

    def _runtime_version(self, selection):
        return self.beichen_catalog._route_revision, selection["revision"]

    def workbench_version(self):
        with self._model_authorized(), self.database.transaction(write=False) as db:
            return self._runtime_version(self._selection(db))

    def workbench_model_snapshot(self):
        with self._model_authorized(), self.beichen_catalog.database.transaction(write=False) as source_db, \
                self.database.transaction() as db:
            state = self.beichen_catalog._state(source_db)
            routes = self._published_routes(source_db, state)
            selection = self._observe_selection(db, self._selection(db), routes)
            return self._model_snapshot(state["revision"], selection, routes)

    def select_workbench_model(self, *, model_option_ref, expected_catalog_revision):
        if model_option_ref is not None and not isinstance(model_option_ref, str):
            raise MobileChannelError("mobile.channels.binding_model_invalid")
        with self._model_authorized(), self.beichen_catalog.database.transaction(write=False) as source_db, \
                self.database.transaction() as db:
            state = self.beichen_catalog._state(source_db)
            self.beichen_catalog._revision(state, expected_catalog_revision)
            routes = self._published_routes(source_db, state)
            selection = self._selection(db)
            if model_option_ref is not None and model_option_ref not in routes:
                self._observe_selection(db, selection, routes)
            else:
                changed = selection["model_option_ref"] != model_option_ref or bool(selection["invalidated"])
                if changed:
                    db.execute("""UPDATE mobile_workbench_model_selection
                        SET model_option_ref=?,invalidated=0,revision=revision+1 WHERE singleton=1""", (model_option_ref,))
                    selection = self._selection(db)
                return {**self._model_snapshot(state["revision"], selection, routes), "changed": changed}
        raise MobileChannelError(_INVALID)

    def runtime_projection(self, *, allow_unconfigured=False):
        source = self.beichen_catalog
        with self._model_authorized():
            with source.database.transaction(write=False) as db:
                state = source._state(db)
                routes = self._published_routes(db, state)
            with self.database.transaction() as db:
                selection = self._observe_selection(db, self._selection(db), routes)
            reference = selection["model_option_ref"]
            selected = None if selection["invalidated"] else routes.get(reference)
            if selected is None:
                error = _UNSELECTED if reference is None else _INVALID
                if not allow_unconfigured:
                    raise MobileChannelError(error)
            else:
                error = None
            bindings = {"workbench": {"parent": None}}
            rows, credential_bindings, values, available_channels = [], {}, {}, frozenset()
            if selected is not None:
                draft, generation, model = selected
                identifier = draft.channel_id
                definition = draft.model_dump(mode="json", exclude={"models"})
                definition["models"] = [model.model_dump(mode="json")]
                if draft.auth_kind == "bearer":
                    credential_ref = channel_credential_ref(identifier)
                    secret = source._resolve_credential(credential_ref, generation)
                    credential_bindings[identifier] = (credential_ref, generation)
                    values[identifier] = secret
                    # The sealed provider verifies private route configuration
                    # against this authorized credential generation at dispatch.
                    definition["api_key"] = secret.get_secret_value()
                rows.append(definition)
                bindings["workbench"]["parent"] = {"channel_id": identifier, "model_id": model.model_id}
                available_channels = frozenset({identifier})
            projection = MobileRuntimeProjection(catalog_revision=state["revision"],
                core_channels=CoreChannelsConfig(channels=[]), workbench_channels=WorkbenchChannelsConfig(channels=rows),
                credentials=self.credentials, credential_checks={}, beichen_binding=None,
                workbench_model_ref=reference if selected is not None else None, bindings=bindings,
                route_errors={"workbench": error}, owner="workbench", credential_bindings=credential_bindings,
                _credential_values=values, _available_channels=available_channels,
                workbench_version=self._runtime_version(selection))
            return projection

    @contextmanager
    def bind_runtime_projection(self, projection, *, runtime_owner, active_check):
        source = self.beichen_catalog
        with self._model_authorized(), self.database.transaction(write=False) as db:
            if (type(projection) is not MobileRuntimeProjection or projection.owner != self.owner
                    or projection.credentials is not self.credentials or projection.workbench_model_ref is None
                    or not callable(active_check)):
                raise MobileChannelError("mobile.channels.runtime_projection_invalid")
            if projection.workbench_version != self._runtime_version(self._selection(db)):
                raise MobileChannelError("mobile.channels.revision_conflict")
            previous = self.credentials._runtime_binding
            if previous is not None and previous[0] is not runtime_owner:
                raise MobileChannelError("mobile.channels.runtime_owner_conflict")
            installed = (runtime_owner, projection, active_check)
            self.credentials._runtime_binding = installed
            self.credentials._runtime_retired = False
        # Provider publication may join workers; never pin identity or SQLite.
        try:
            yield
        except BaseException:
            with source._lock:
                if self.credentials._runtime_binding is installed:
                    self.credentials._runtime_binding = previous
                    self.credentials._runtime_retired = previous is None
            raise
        else:
            with source._lock:
                if previous is not None and previous[1] is not projection:
                    previous[1]._credential_values.clear()

    def release_runtime_projection(self, runtime_owner):
        with self._lock, self.beichen_catalog._lock:
            super().release_runtime_projection(runtime_owner)

    def close(self):
        with self._lock, self.beichen_catalog._lock:
            super().close()
            self.credentials._runtime_retired = True
