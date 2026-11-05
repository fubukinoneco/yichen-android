"""Independent Workbench callers projected into the original task port."""
from __future__ import annotations

import hashlib
import threading
import weakref

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.contracts import ChannelsConfig
from core.yichen_llm_workbench.v2.contracts import OwnerRef, TaskOriginEnvelope, TaskOriginKind
from core.yichen_llm_workbench.v2.production_config import _model_option_ref, _merge_managed_non_web_tool_bundles
from core.yichen_llm_workbench.v2.standard_port_contracts import (
    CONTROL_CATALOG_READ_AUTHORITY, CONTROL_DIAGNOSTICS_AUTHORITY,
    CONTROL_MODEL_OPTIONS_READ_AUTHORITY, CONTROL_SETTINGS_READ_AUTHORITY,
    CONTROL_SETTINGS_WRITE_AUTHORITY, CONTROL_TASK_CANCEL_AUTHORITY,
    CONTROL_TASK_FUSE_AUTHORITY, CONTROL_TASK_OBSERVATION_READ_AUTHORITY,
    ControlDisclosureClass, ControlTaskScope, StandardControlCallerGrant,
    StandardTaskCallerGrant,
)
from workbench_composition import prepare_android_workbench
from mobile_workbench_documents import MobileWorkbenchDocuments, WorkbenchDocumentAuthority


class MobileWorkbench:
    COMPONENT = "inspiration"
    BEICHEN = "beichen"
    PORTS = {COMPONENT: "port:component-inspiration", BEICHEN: "port:beichen"}

    CONTROL = "mobile-management"
    CONTROL_OPERATIONS = frozenset({"llm.control.catalog", "llm.control.snapshot", "llm.control.apply",
        "llm.control.observation.task.list", "llm.control.observation.task.get",
        "llm.control.observation.task.transcript", "llm.control.task.cancel", "llm.control.task.fuse",
        "llm.control.diagnostics", "llm.control.diagnostics.capture"})
    MOBILE_SETTINGS = frozenset({"compression_target_tokens", "default_reasoning_option_ref", "agent_name_display_locale"})

    def __init__(self, root, *, formal_host, queue, physical_provider_factory=None,
                 input_resolver=None, channels_config, credential_store,
                 credential_bindings, default_model_ref, managed_nodes=None, beichen_authorizer=None,
                 activity_observer=None, completion_observer=None, component_pages=None, document_files=None,
                 search_service=None, web_read_service=None):
        self.formal_host = formal_host
        self.scope = formal_host.scope
        self._active = True
        self._accepting = True
        self.call_queue = queue
        self._beichen_authorizer = beichen_authorizer
        self._activity_observer = activity_observer
        self._completion_observer = completion_observer
        self._activity_lock = threading.Lock()
        self._observed_futures = weakref.WeakSet()
        self._origins = {}
        self.PORTS = dict(type(self).PORTS)
        self.managed_nodes = managed_nodes
        if managed_nodes is not None:
            from mobile_workbench_managed_nodes_legacy import MobileSequenceManagedNodes
            if type(managed_nodes) is not MobileSequenceManagedNodes or managed_nodes.host is not formal_host:
                raise ValueError("mobile.workbench.managed_owner_invalid")
            self.PORTS.update(managed_nodes.skill_task_ports)
        if type(channels_config) is not ChannelsConfig or not default_model_ref:
            raise ValueError("mobile.workbench.projection_invalid")
        self.credentials = credential_store
        matches = [(channel, model) for channel in channels_config.channels for model in channel.models
                   if _model_option_ref(channel.channel_id, model.model_id) == default_model_ref]
        if len(matches) != 1:
            raise ValueError("mobile.workbench.parent_selection_invalid")
        channel, model = matches[0]
        self.channel_id, self.catalog_model_id, self.model_id = channel.channel_id, model.model_id, model.provider_model
        self.model_ref = default_model_ref
        auth_context = "android.auth:" + hashlib.sha256(
            (self.scope.workspace_id + "\0" + self.scope.auth_session_id).encode()).hexdigest()
        for name, kind in ((self.COMPONENT, TaskOriginKind.COMPONENT), (self.BEICHEN, TaskOriginKind.BEICHEN)):
            self._origins[name] = TaskOriginEnvelope(
                envelope_kind="trusted_task_origin", origin_kind=kind,
                owner=OwnerRef(owner_namespace="yichen.android", owner_id=self.scope.person_id),
                caller_ref="component:yichen.inspiration_generator" if name == self.COMPONENT else "beichen:android",
                authenticated=True, authentication_context_ref=auth_context,
                beichen_consultation_allowed=False,
            )
        if component_pages is not None:
            if component_pages.scope != self.scope:
                raise PermissionError("component.page.scope_mismatch")
            from component_page_port import component_caller_ref, component_task_port_ref
            def authorize_pages(_action):
                self.formal_host.identity.authorize(self.scope, action="mobile.runtime.boundary")
            for item in component_pages.list(authorize=authorize_pages)["components"]:
                manifest = item.get("published_manifest")
                if manifest is None or not manifest["apis"]:
                    continue
                component_id = item["component_id"]
                self.PORTS[component_id] = component_task_port_ref(component_id)
                self._origins[component_id] = self._origins[self.COMPONENT].model_copy(update={
                    "caller_ref": component_caller_ref(component_id)})
        if managed_nodes is not None:
            for caller in managed_nodes.skill_task_ports:
                self._origins[caller] = self._origins[self.BEICHEN].model_copy(update={"caller_ref": "beichen:android:" + caller})
        self._control_grant = StandardControlCallerGrant(
            owner=OwnerRef(owner_namespace="yichen.android", owner_id=self.scope.person_id),
            caller_ref="host:android-workbench-management", authentication_context_ref=auth_context,
            authenticated=True, disclosure_class=ControlDisclosureClass.WORKBENCH_OWNER,
            task_scope=ControlTaskScope.WORKBENCH_MANAGEMENT, authority_refs=(
                CONTROL_CATALOG_READ_AUTHORITY, CONTROL_MODEL_OPTIONS_READ_AUTHORITY,
                CONTROL_SETTINGS_READ_AUTHORITY, CONTROL_SETTINGS_WRITE_AUTHORITY,
                CONTROL_TASK_OBSERVATION_READ_AUTHORITY, CONTROL_TASK_CANCEL_AUTHORITY,
                CONTROL_TASK_FUSE_AUTHORITY, CONTROL_DIAGNOSTICS_AUTHORITY,
            ),
        )
        self.document_task_ports = (self.PORTS[self.BEICHEN],)
        document_authority = WorkbenchDocumentAuthority(self)
        self.documents = MobileWorkbenchDocuments(root=formal_host.database.path.parent / "documents",
            library_path=formal_host.identity.library_path,
            authorize=document_authority.authorize, can_release=document_authority.can_release, files=document_files)
        managed_bundle = self.documents.bundle
        task_tools = {self.PORTS[self.BEICHEN]: self.documents.descriptor_refs}
        self.network = None
        self.network_task_ports = (self.PORTS[self.BEICHEN],)
        if managed_nodes is not None:
            managed_bundle = _merge_managed_non_web_tool_bundles(self.documents.bundle, managed_nodes.managed_non_web_tools)
            task_tools[self.PORTS[self.BEICHEN]] = tuple(sorted((*self.documents.descriptor_refs,
                *(item.descriptor_ref for item in managed_nodes.managed_non_web_tools.descriptors))))
            task_tools.update(managed_nodes.task_port_tool_refs)
            self.document_task_ports = (self.PORTS[self.BEICHEN], *(port for port, refs in managed_nodes.task_port_tool_refs.items()
                if set(refs).intersection(self.documents.descriptor_refs)))
        if search_service is not None:
            from mobile_workbench_network import MobileWorkbenchNetwork, WorkbenchNetworkAuthority
            network_authority = WorkbenchNetworkAuthority(self)
            self.network = MobileWorkbenchNetwork(search=search_service, read=web_read_service,
                authorize=network_authority.authorize, can_release=network_authority.can_release)
            managed_bundle = _merge_managed_non_web_tool_bundles(managed_bundle, self.network.bundle)
            task_tools[self.PORTS[self.BEICHEN]] = tuple(sorted((*task_tools[self.PORTS[self.BEICHEN]],
                *self.network.descriptor_refs)))
        self.host = prepare_android_workbench(
            data_root=root / "workbench", runtime_instance_ref="runtime:android-workbench",
            channels_config=channels_config, default_model_ref=default_model_ref,
            shared_call_queue=queue,
            task_callers={name: StandardTaskCallerGrant(origin=origin, allowed_task_port_refs=(self.PORTS[name],)) for name, origin in self._origins.items()},
            control_callers={self.CONTROL: self._control_grant},
            origin_authenticator=self, credential_store=self.credentials,
            credential_bindings=credential_bindings,
            synchronize_default_model=True,
            physical_provider_factory=physical_provider_factory,
            input_resolver=input_resolver,
            managed_non_web_tools=managed_bundle,
            task_port_tool_refs=task_tools,
        )

    def authenticate(self, origin):
        with self.formal_host.identity.authenticated_operation():
            if not self._active or origin not in self._origins.values():
                raise PermissionError("mobile.workbench.origin_not_registered")
            self.formal_host.governance.authorize(self.scope, action="workbench.call")
            if not self._active:
                raise PermissionError("mobile.workbench.configuration_closed")
            return origin

    def start(self):
        self.host.start()
        if self.managed_nodes is not None:
            self.managed_nodes.bind_workbench(self)
        self._observe_activity()

    def _notify_activity(self):
        if self._activity_observer is not None:
            # Projection failure cannot replay or change an original Task result.
            try:
                self._activity_observer(self)
            except Exception:
                pass

    def _observe_activity(self):
        kernel = self.host._kernel
        if kernel is not None:
            futures = []
            with self._activity_lock:
                for session in kernel.coordinator.sessions():
                    future = session.future
                    if future is not None and future not in self._observed_futures:
                        self._observed_futures.add(future)
                        futures.append(future)
            # add_done_callback may invoke immediately; never hold the scan lock.
            for future in futures:
                future.add_done_callback(self._task_completed)
        self._notify_activity()

    def _task_completed(self, future):
        self._notify_activity()
        if self._completion_observer is not None:
            try:
                self._completion_observer(self)
            except Exception:
                pass

    def authorize_component(self):
        self.authenticate(self._origins[self.COMPONENT])

    def call_component(self, payload):
        self.authorize_component()
        result = self._call(self.COMPONENT, payload)
        self.authorize_component()
        return result

    def authorize_authored_component(self, component_id):
        origin = self._origins.get(component_id)
        if not component_id.startswith("user.") or origin is None:
            raise PermissionError("component.page.workbench_activation_pending")
        self.authenticate(origin)

    def call_authored_component(self, component_id, payload):
        self.authorize_authored_component(component_id)
        result = self._call(component_id, payload)
        self.authorize_authored_component(component_id)
        return result

    def call_beichen(self, run_id, payload):
        self._validate_beichen(run_id)
        result = self._call(self.BEICHEN, payload)
        self._validate_beichen(run_id)
        return result

    def call_sequence_skill(self, caller, run_id, payload):
        if self.managed_nodes is None or caller not in self.managed_nodes.skill_task_ports:
            raise PermissionError("mobile.workbench.skill_caller_not_registered")
        self.managed_nodes._live()
        self._validate_beichen(run_id)
        self.authenticate(self._origins[caller])
        result = self._call(caller, payload)
        self.authenticate(self._origins[caller])
        self._validate_beichen(run_id)
        return result

    def _validate_beichen(self, run_id):
        with self.formal_host.identity.authenticated_operation():
            if not callable(self._beichen_authorizer):
                raise PermissionError("mobile.workbench.beichen_owner_unavailable")
            self._beichen_authorizer(run_id, self.scope)
            self.authenticate(self._origins[self.BEICHEN])

    def authorize_beichen(self, run_id):
        self._validate_beichen(run_id)

    def _call(self, caller, payload):
        if not isinstance(payload, dict) or any(key in payload for key in ("origin", "owner", "authenticated", "caller_ref")):
            raise ValueError("mobile.workbench.caller_payload_invalid")
        value = dict(payload)
        if value.get("operation") == "llm.task.submit":
            if not self._accepting:
                raise PermissionError("mobile.workbench.disabled")
            if "task_port_ref" in value and value["task_port_ref"] != self.PORTS[caller]:
                raise PermissionError("mobile.workbench.task_port_scope_mismatch")
            value["task_port_ref"] = self.PORTS[caller]
        try:
            result = self.host.call(caller, value)
        finally:
            self._observe_activity()
        return result.model_dump(mode="json") if hasattr(result, "model_dump") else result

    def close_admission(self):
        self._accepting = False

    def stage_catalog(self):
        # The original Task admission gate, not cancellation of issued work.
        self.host._catalog_publication_pending = True

    @property
    def available(self):
        return self._active and self._accepting and self.host.phase == "running"

    def owner_epoch(self):
        if not self._active or self.host.phase != "running":
            raise RuntimeError("mobile.workbench.owner_unavailable")
        return self.host._kernel._current_tasks.owner_epoch

    def execution_demand(self):
        """Original futures/physical leases, separate from unresolved ledger facts."""
        kernel = self.host._kernel
        result = {"active_task_count": 0, "execution_active_count": 0, "open_attempt_count": 0,
                  "unknown_attempt_count": 0, "pending_child_count": 0,
                  **self.call_queue.physical_demand()}
        if kernel is None:
            result["active_demand_count"] = result["physical_call_count"]
            return result
        for session in kernel.coordinator.sessions():
            state = session.owner.snapshot()
            result["open_attempt_count"] += state.open_attempt_count
            result["unknown_attempt_count"] += state.unknown_attempt_count
            result["pending_child_count"] += state.pending_child_count
            if session.future is not None and not session.future.done():
                result["execution_active_count"] += 1
            if (not session.done.is_set() or state.open_attempt_count
                    or state.unknown_attempt_count or state.pending_child_count):
                result["active_task_count"] += 1
        result["active_demand_count"] = max(result["execution_active_count"], result["physical_call_count"])
        return result

    def call_control(self, payload):
        """Issued human-management port, never forwarded by Beichen tools."""
        if not isinstance(payload, dict) or payload.get("operation") not in self.CONTROL_OPERATIONS:
            raise ValueError("mobile.workbench.control_operation_invalid")
        if payload.get("operation") == "llm.control.apply":
            patch = payload.get("patch")
            if not isinstance(patch, dict) or set(patch) - self.MOBILE_SETTINGS:
                raise ValueError("mobile.workbench.control_settings_invalid")
        self.authorize_component()
        try:
            result = self.host.control_port(self.CONTROL).call(dict(payload))
        finally:
            self._observe_activity()
        self.authorize_component()
        value = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
        if payload.get("operation") == "llm.control.observation.task.transcript":
            from workbench_failure_diagnostics import transcript_failure_diagnostics
            diagnostics = transcript_failure_diagnostics(value)
            if diagnostics:
                value = {**value, "failure_diagnostics": diagnostics}
        return value

    def maintain(self):
        self.authorize_component()
        if not self.host._lock.acquire(blocking=False):
            return {"error": None, "busy": True}
        try:
            result = self.host.maintain()
        finally:
            self.host._lock.release()
        self.authorize_component()
        if result["error"] is None:
            self.documents.prune()
            if self.network is not None:
                self.network.prune()
        self._observe_activity()
        return result

    def publish_projection(self, projection, *, credential_bindings):
        """Trusted catalog publication, without restarting or replaying tasks."""
        from mobile_channel_catalog import MobileRuntimeProjection
        if type(projection) is not MobileRuntimeProjection or projection.credentials is not self.credentials:
            raise ValueError("mobile.workbench.shared_projection_invalid")
        if projection.workbench_model_ref is None:
            from mobile_channel_catalog import MobileChannelError
            raise MobileChannelError(projection.route_errors.get("workbench")
                                     or "mobile.channels.workbench_parent_binding_required")
        self.authorize_component()
        result = self.host.publish_channels(channels_config=projection.workbench_channels,
            default_model_ref=projection.workbench_model_ref, credential_store=projection.credentials,
            credential_bindings=credential_bindings, catalog_revision=projection.catalog_revision)
        self.authorize_component()
        selected = projection.bindings["workbench"]["parent"]
        channel = next(item for item in projection.workbench_channels.channels if item.channel_id == selected["channel_id"])
        model = next(item for item in channel.models if item.model_id == selected["model_id"])
        self.channel_id, self.catalog_model_id, self.model_id = channel.channel_id, model.model_id, model.provider_model
        self.model_ref = projection.workbench_model_ref
        return result

    def status(self):
        documents = self.documents.status()
        documents["accepting_new_actions"] = self._active and self._accepting and self.host.phase == "running"
        documents["available"] = documents["available"] and documents["accepting_new_actions"]
        documents["task_ports"] = list(self.document_task_ports) if self.documents.descriptor_refs else []
        return {"state": self.host.phase, "parents": 1, "child_agents": False,
                "ocr": False, "web_search": False, "channel_id": self.channel_id,
                "selected_model": self.model_id, "catalog_model_id": self.catalog_model_id,
                "model_option_ref": self.model_ref, "retention": "original_seven_day_business_history",
                "documents": documents,
                "network_package": None if self.network is None else self.network.status(),
                "restart_policy": "no_task_replay_terminal_history_only",
                "management": {"standard_control_port": True, "task_observation": True,
                               "task_cancel": True, "retention_error": self.host.retention_error,
                               "catalog_publication_pending": self.host.catalog_publication_pending}}

    def stop(self):
        # Never pin the native identity lock while waiting for provider locks
        # or physical completion. Revoke admission/queued dispatch first.
        self.close_admission()
        self._active = False
        try:
            self.host.stop()
            self.host.retire()
            self.documents.close()
            if self.network is not None:
                self.network.close()
        finally:
            self._notify_activity()
