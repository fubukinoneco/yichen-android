"""Version-bound mobile composition, separate from immutable desktop sources."""
from __future__ import annotations

import json
import os
import re
import threading
from contextlib import ExitStack, nullcontext
from pathlib import Path

from core.beichen_hub.application import BeichenApplication
from core.beichen_hub.agent.runner import AgentRunner
from core.beichen_hub.authz import BeichenAuthorizationCapabilityPolicy
from core.beichen_hub.capabilities import CapabilityExecutor, CapabilityRegistry, FoundationCapabilityProvider
from core.beichen_hub.capabilities.config import CapabilitiesConfig
from core.beichen_hub.capabilities.speech import SpeechCapabilityProvider
from core.beichen_hub.command_router import CommandRoutingProcessor
from core.beichen_hub.contracts import HubLifecycleStatus, HubRunStatus
from core.beichen_hub.errors import HUB_RUNTIME_START_FAILED, HUB_RUNTIME_STOP_FAILED, HubRuntimeError
from core.beichen_hub.native_frontend import NativeFrontendAdapter
from core.beichen_hub.personality_model import PersonalityModelBinding, SwitchOutcomeKind
from core.beichen_hub.runtime import BeichenHubRuntime
from core.beichen_hub.runtime_config import HubRuntimeConfig
from mobile_notebook_guidance import MobileNotebookCapabilityProvider
from mobile_run_terminal import native_run_terminal_reason
from channel_call_queue import ChannelCallQueue
from mobile_channels import MobileCoreRuntime, install_channel_queue


class MobileOwnerConstructionError(RuntimeError):
    """Keep an unpublished owner reachable until failed cleanup can be retried."""

    def __init__(self, owner):
        self.owner = owner
        super().__init__("mobile.owner.construction_cleanup_failed")


class MobileFoundationProvider:
    provider_id = "android_foundation"
    allowed = frozenset({
        "beichen.explore.package", "beichen.list_capabilities",
        "beichen.describe_capability", "beichen.request_input",
        "beichen.switch_work_mode",
        "beichen.sequence.list_protocols", "beichen.sequence.describe_protocol", "beichen.sequence.run_protocol",
        "beichen.schedule.create", "beichen.schedule.list", "beichen.schedule.cancel",
        "beichen.schedule.update", "beichen.schedule.delete",
    })

    def __init__(self, app):
        self.app = app
        self.sequence_runtime = app.sequence_runtime
        self.source = FoundationCapabilityProvider(
            app.persona_store,
            schedule_service=app.schedule_service,
            ability_protocol_service=app.sequence_protocols,
            ability_protocol_runtime=app.sequence_runtime,
            disclosure_repository=app.runtime_state.capability_disclosures,
        )

    def load(self):
        from mobile_sequence_disclosure import wrap_protocol_disclosure_registration
        from mobile_tool_navigation import wrap_navigation_registration
        from mobile_work_modes import wrap_mode_registration
        from mobile_guidance_reader import guidance_reader_registration
        from mobile_skill_contract import FOUNDATION_SKILL_IDS
        from mobile_skill_runtime import frontend_skill_submission_registrations, skill_registration

        items = tuple(item for item in self.source.load() if item.definition.capability_id in self.allowed)
        return (*(skill_registration(item, self.app) if item.definition.capability_id in FOUNDATION_SKILL_IDS
                  else wrap_mode_registration(wrap_protocol_disclosure_registration(wrap_navigation_registration(item,
                    directory=lambda: getattr(self.app, "mobile_tool_disclosure", None), app=self.app),
                    self.sequence_runtime), self.app) for item in items),
                *frontend_skill_submission_registrations(self.sequence_runtime),
                wrap_protocol_disclosure_registration(guidance_reader_registration(), self.sequence_runtime))


class MobileFormalMemoryProvider:
    provider_id = "android_formal_memory"

    def __init__(self, app, bridge, *, diagnostic=None):
        from core.beichen_hub.capabilities.yichen_gateway import YichenGatewayCapabilityProvider
        self.host = bridge
        self.diagnostic = diagnostic
        self.provider = YichenGatewayCapabilityProvider(bridge,
            agent_task_registry_provider=lambda: app.runtime_state.agent_tasks,
            disclosure_repository_provider=lambda: app.runtime_state.capability_disclosures)

    def load(self):
        from mobile_cognition_tools import cognition_tool_registrations
        from mobile_formal_capability import formal_run_registrations
        registrations = self.provider.load()
        result = (*cognition_tool_registrations(registrations, diagnostic=self.diagnostic),
                *formal_run_registrations(self.host, registrations),
                *(item for item in registrations if item.definition.capability_id in {
                    "beichen.xingshi.get_cognition", "beichen.xingshi.audit_cognition"}))
        if self.host.namespace_registry is not None:
            from mobile_xingshi_namespace_tools import namespace_tool_registrations
            return namespace_tool_registrations(result)
        return result


class MobileBeichenOwner:
    channel_id = "android_primary"
    model_id = "primary"
    credential_env = "YICHEN_LLM_OPENAI_ANDROID_KEY"

    def __init__(self, root: Path, config: dict, *, core_runtime=None, formal_host=None, shared_call_queue=None,
                 component_input_resolver=None, planning_service=None, channel_projection=None,
                 channel_catalog=None, conversation_target_port=None, device_read_port=None, speech_port=None,
                 workbench_task_port=None, component_pages=None,
                 automatic_task_port=None, sequence_execution_port=None, local_only=False, phone_alarm_port=None,
                 meme_library=None, search_service=None, web_read_service=None):
        self.search_service = search_service
        self.web_read_service = web_read_service
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.runs = set()
        self._feedback_run_cursor = 0
        self._claims = {}
        self._started = False
        self._application_started = False
        self._speech_gateway_started = False
        self._runtime_cleanup_unknown = False
        self._first_cleanup_failure = None
        self._first_start_failure = None
        self._start_lifecycle_before = None
        self._cleanup_lifecycle_before = None
        self.formal_host = formal_host
        self.beichen_usage = None
        from mobile_media_payload_cache import for_identity
        self.media_payload_cache = for_identity(formal_host.identity, scope=formal_host.scope) if formal_host is not None else None
        self._automatic_activity_scope = (None if formal_host is None else
            (formal_host.scope.auth_session_id, formal_host.scope.auth_generation))
        self._automatic_activity_publish_lock = threading.RLock()
        self.call_queue = (shared_call_queue if shared_call_queue is not None else
            channel_catalog.call_queue if channel_catalog is not None else ChannelCallQueue())
        self.workbench_gateway = None
        self.component_pages = component_pages
        self.sequence_managed_settings = None
        self.sequence_managed_nodes = None
        self.native_outbound = None
        self.meme_library = meme_library
        self.meme_integration = None
        self.workspace_runtime = None
        self.conversation_target_port = conversation_target_port
        self.device_read_port = device_read_port
        self.phone_alarm_port = phone_alarm_port
        self.speech_port = speech_port
        self.automatic_task_port = automatic_task_port
        self.sequence_execution_port = sequence_execution_port
        self.automatic_task_gate = self.automatic_tasks = None
        self.formal_automatic = None
        self.formal_manual = None
        self.formal_notices = None
        self._automatic_alarm_lock = threading.RLock()
        self._scheduled_alarm_millis = None
        self._automatic_activity_error = None
        self._automatic_notice_error = None
        self._direct_user_activity_error = None
        self.speech_commands = None
        self.speech_payloads = None
        self._storage_files = None
        self.governance_gateway = None
        self.governance_repository = None
        self.persona_content = None
        self.channel_projection = channel_projection
        self.channel_catalog = channel_catalog
        self._configuration_active = True
        self._configuration_lock = threading.RLock()
        self._configuration_pending = False
        self._configuration_error = None
        self._configuration_revision = None if channel_projection is None else channel_projection.catalog_revision
        self._configuration_requested_revision = self._configuration_revision
        self._configuration_worker = None
        self._configuration_event = 0
        self._device_provider = None
        self.data_charts = None
        self.multimedia = None
        self.journal_notes = None
        self.phone_operations = None
        self.local_only = local_only
        self.planning_service = planning_service
        self._close_failed = False
        self._uses_environment_key = channel_projection is None
        self._old_key = os.environ.get(self.credential_env) if self._uses_environment_key else None
        if self._uses_environment_key:
            os.environ[self.credential_env] = config["api_key"]
        else:
            binding = channel_projection.beichen_binding
            self.channel_id = None if binding is None else binding["channel_id"]
            self.model_id = None if binding is None else binding["model_id"]
        try:
            if channel_catalog is not None:
                with channel_catalog.bind_runtime_projection(channel_projection, runtime_owner=self,
                        active_check=lambda: self._configuration_active and not self._close_failed
                            and not self._runtime_cleanup_unknown):
                    pass
            self._write_config(config)
            if core_runtime is None:
                core_runtime = MobileCoreRuntime(config_dir=self.root / "llm_config", shared_call_queue=self.call_queue,
                    channels_config_override=None if channel_projection is None else channel_projection.core_channels,
                    credential_checks=None if channel_projection is None else channel_projection.credential_checks,
                    speech_port=speech_port, physical_work_settled=self._request_catalog_publication)
            else:
                from mobile_speech import install_mobile_speech_adapters
                install_mobile_speech_adapters(core_runtime, port=speech_port, shared_call_queue=self.call_queue,
                    credential_checks=None if channel_projection is None else channel_projection.credential_checks)
                install_channel_queue(core_runtime, self.call_queue,
                    credential_checks=None if channel_projection is None else channel_projection.credential_checks)
                if isinstance(core_runtime, MobileCoreRuntime):
                    core_runtime._physical_work_settled = self._request_catalog_publication
            ports = {}
            if formal_host is not None:
                if isinstance(core_runtime, MobileCoreRuntime):
                    from mobile_beichen_usage import BeichenUsage
                    self.beichen_usage = BeichenUsage(self.root, formal_host)
                    core_runtime.beichen_usage = self.beichen_usage
                from xingshi_context import SqliteFormalMemoryContextProvider
                from mobile_formal_host import AuthenticatedContextProvider
                from mobile_journal_ingress import JournalNotebookActiveStatus
                self.formal_context = AuthenticatedContextProvider(formal_host.identity,
                    SqliteFormalMemoryContextProvider(formal_host.memory, formal_host.context_scope),
                    omit=self._isolated_journal_query)
                ports = {
                    "identity_projection_port": formal_host.identity_port,
                    "governance_projection_port": formal_host.governance_port,
                    "capability_effect_authorizer": formal_host.effect_authorizer.authorize_tool,
                    "beichen_effect_authorizer": formal_host.effect_authorizer.authorize_beichen_tool,
                    "additional_context_providers": (self.formal_context,),
                    "notebook_active_status_provider": JournalNotebookActiveStatus(self._isolated_journal_query),
                }
            from mobile_user_data_retention import preflight, confirm_initialized, retained_xingshi_config
            graph_config = retained_xingshi_config(self.root)
            preflight(self.root, "notebook")
            preflight(self.root, "persona")
            self.app = BeichenApplication(
                project_root=self.root,
                core_config_dir=self.root / "llm_config",
                core_runtime=core_runtime,
                hub_config=HubRuntimeConfig(worker_threads=1, input_queue_size=16),
                capabilities_config=CapabilitiesConfig(worker_threads=2),
                xingshi_config=graph_config,
                **ports,
            )
            from mobile_response_outbox_integrity import install_response_outbox_integrity
            install_response_outbox_integrity(self.app)
            if self.media_payload_cache is not None:
                from mobile_speech_payloads import MobileSpeechPayloads
                self.speech_payloads = MobileSpeechPayloads(self)
                self.speech_payloads.install()
            from mobile_meme_integration import MobileMemeResponseAdapter
            from mobile_speech_payloads import trusted_synthesized_text
            self.app.information_control._outbound_adapter = MobileMemeResponseAdapter(
                speech_text=lambda response, attachment: trusted_synthesized_text(self, response, attachment))
            from mobile_user_attachments import install_framework_sticker_materializer
            install_framework_sticker_materializer(self.app.prompt_manager.content_adapter, self.root)
            from mobile_voice_messages import NativeVoiceMessages
            self.voice_messages = NativeVoiceMessages(self)
            if formal_host is not None:
                from mobile_workspace.inbound_media import install_workspace_media_materializer
                install_workspace_media_materializer(self.app, self.root)
                from mobile_workspace.runtime_port import MobileWorkspaceRuntime
                self.workspace_runtime = MobileWorkspaceRuntime(self)
                self.workspace_runtime.bind(self.app)
            else:
                from mobile_workspace.standard_adapter import WorkspaceInformationAdapter
                WorkspaceInformationAdapter.bind(self.app)
            confirm_initialized(self.root, "persona")
            from mobile_runtime_settings import install_mobile_runtime_settings
            install_mobile_runtime_settings(self.app)
            from mobile_model_roles import install_mobile_model_role_projection
            install_mobile_model_role_projection(self.app.model_role_settings)
            from mobile_visual_input import install_mobile_visual_input
            install_mobile_visual_input(self)
            if formal_host is not None:
                formal_host.bind(self.app)
                from mobile_deepseek import bind_mobile_deepseek_continuation
                bind_mobile_deepseek_continuation(self.app.llm_core_runtime, formal_host)
                from mobile_minimax import bind_mobile_compatible_reasoning
                bind_mobile_compatible_reasoning(self.app.llm_core_runtime, formal_host)
                from mobile_ollama import bind_mobile_ollama_continuation
                bind_mobile_ollama_continuation(self.app.llm_core_runtime, formal_host)
                if getattr(formal_host, "namespace_registry", None) is not None:
                    from mobile_xingshi_namespace import bind_namespace_notebook
                    bind_namespace_notebook(self.app, formal_host.namespace_registry)
                from mobile_sequence_managed_nodes import MobileManagedNodeSettings, MobileSequenceManagedNodes
                from mobile_skill_history import install_skill_managed_history
                install_skill_managed_history()
                self.sequence_managed_settings = MobileManagedNodeSettings(formal_host, self.root / "sequence_managed",
                    mutation_allowed=self._managed_mutation_allowed,
                    descriptor_refs_provider=lambda: tuple(item["descriptor_ref"] for item in self._managed_descriptor_options()))
                self.sequence_managed_nodes = MobileSequenceManagedNodes(formal_host, self.sequence_managed_settings,
                    credential_resolver=self.sequence_managed_settings.resolve_credential)
            if self.channel_id is not None:
                snapshot = self.app.personality_model.snapshot()
                outcome = self.app.personality_model.switch_model(
                    PersonalityModelBinding(channel_id=self.channel_id, model_id=self.model_id),
                    expected_revision=snapshot.revision if snapshot.revision is not None else 0,
                )
                if outcome.kind not in {SwitchOutcomeKind.ACTIVATED, SwitchOutcomeKind.UNCHANGED}:
                    raise RuntimeError("Personality model selection failed: " + outcome.kind.value)
            if channel_projection is not None:
                from mobile_model_roles import project_specialist_roles
                channel_enabled = {channel.channel_id: channel.enabled for channel in channel_projection.core_channels.channels}
                project_specialist_roles(self.app.model_role_settings, {
                    role: None if binding is None else {**binding, "enabled":
                        role == "vision" or channel_enabled.get(binding["channel_id"], False)}
                    for role, binding in channel_projection.bindings["beichen"].items()
                    if role != "primary_chat"
                })
            from mobile_media_payload_cache import submit_native_event
            self.adapter = NativeFrontendAdapter(self.app, event_submitter=lambda event: submit_native_event(self, event))
            if formal_host is not None:
                from workbench_beichen_gateway import WorkbenchBeichenGateway
                from mobile_workbench_owner import IndependentWorkbenchTaskPort
                self.workbench_gateway = WorkbenchBeichenGateway(self.root,
                    workbench=(workbench_task_port if workbench_task_port is not None
                               else IndependentWorkbenchTaskPort()),
                    application=self.app, formal_host=formal_host,
                    planning_service=planning_service)
                formal_host.workbench_gateway = self.workbench_gateway
                from mobile_governance_gateway import MobileGovernanceGateway
                self.governance_gateway = MobileGovernanceGateway(self)
                formal_host.governance_gateway = self.governance_gateway
            self._compose_mobile_runtime()
            if formal_host is not None:
                from mobile_speech import MobileSpeechCommands
                self.speech_commands = MobileSpeechCommands(self)
            if isinstance(core_runtime, MobileCoreRuntime):
                core_runtime.bind_physical_activity_observer(self._publish_automatic_activity)
        except BaseException:
            self._configuration_active = False
            if self.channel_catalog is not None:
                self.channel_catalog.release_runtime_projection(self)
            self._close_managed_nodes()
            cleanup_errors = []
            try:
                if hasattr(self, "app"):
                    self._stop_application()
            except BaseException as error:
                cleanup_errors.append(error)
            self._restore_key()
            if cleanup_errors:
                self._close_failed = True
                raise MobileOwnerConstructionError(self) from cleanup_errors[0]
            raise

    def _close_managed_nodes(self):
        if self.sequence_managed_nodes is not None:
            self.sequence_managed_nodes.close()
        if self.sequence_managed_settings is not None:
            self.sequence_managed_settings.close()

    def catalog_publication_status(self):
        with self._configuration_lock:
            return {"configuration_owner": "beichen", "publication_pending": self._configuration_pending,
                "published_catalog_revision": self._configuration_revision,
                "publication_error": self._configuration_error}

    def publish_catalog(self, catalog_revision):
        with self._configuration_lock:
            if self.channel_catalog is None or self.channel_projection is None:
                self._configuration_pending = True
                self._configuration_error = "mobile.channels.runtime_catalog_unavailable"
                return self.catalog_publication_status()
            catalog_revision = max(catalog_revision, self._configuration_requested_revision or 0,
                self._configuration_revision or 0)
            self._configuration_requested_revision = catalog_revision
            self._configuration_pending = catalog_revision != self._configuration_revision
            self._configuration_error = None
        self._request_catalog_publication()
        return self.catalog_publication_status()

    def _request_catalog_publication(self):
        self._settle_media_payloads()
        with self._configuration_lock:
            if not self._configuration_pending or not self._configuration_active:
                return
            self._configuration_event += 1
            if self._configuration_worker is not None:
                return

            def publish():
                try:
                    while True:
                        with self._configuration_lock:
                            event = self._configuration_event
                        self._publish_catalog_once()
                        with self._configuration_lock:
                            if (not self._configuration_pending or not self._configuration_active
                                    or event == self._configuration_event):
                                self._configuration_worker = None
                                return
                except Exception:
                    with self._configuration_lock:
                        self._configuration_error = "mobile.channels.catalog_publication_failed"
                finally:
                    with self._configuration_lock:
                        if self._configuration_worker is threading.current_thread():
                            self._configuration_worker = None

            worker = threading.Thread(target=publish, name="android-beichen-config", daemon=True)
            self._configuration_worker = worker
            try:
                worker.start()
            except Exception:
                self._configuration_worker = None
                self._configuration_error = "mobile.channels.catalog_publication_failed"

    def _settle_media_payloads(self):
        if getattr(self, "app", None) is None:
            return
        charts = getattr(self, "data_charts", None)
        if charts is not None:
            try:
                charts.maintenance()
            except Exception:
                pass
        multimedia = getattr(self, "multimedia", None)
        if multimedia is not None:
            try:
                multimedia.maintenance()
            except Exception:
                pass
        from mobile_media_payload_cache import settle_idle_runs
        try:
            settle_idle_runs(self)
        except Exception:
            pass

    def _publish_catalog_once(self):
        from mobile_channel_catalog import MobileChannelError
        from mobile_model_roles import project_specialist_roles
        with self._configuration_lock:
            if (not self._configuration_pending or not self._configuration_active
                    or not self._started or self._close_failed or self._runtime_cleanup_unknown):
                return
        runtime, core = self.app.runtime, self.app.llm_core_runtime
        with ExitStack() as stack:
            checks = stack.enter_context(ExitStack())
            try:
                checks.enter_context(self.channel_catalog._authorized())
            except Exception:
                with self._configuration_lock:
                    self._configuration_error = "mobile.channels.catalog_publication_failed"
                return
            coordinator = runtime._coordinator
            if coordinator is None:
                return
            locks = [runtime._lock, core._lifecycle_lock]
            if self.speech_commands is not None:
                locks.append(self.speech_commands._lock)
            for lock in locks:
                if not lock.acquire(blocking=False):
                    return
                stack.callback(lock.release)
            if not coordinator._condition.acquire(blocking=False):
                return
            checks.callback(coordinator._condition.release)
            if (coordinator.active_count or coordinator.queued_count or not self._managed_mutation_allowed()
                    or self.formal_host is not None and self.formal_host.formal_execution_active_count()):
                return
            health = self.app.capability_executor.health()
            demand = self.call_queue.physical_demand()
            signals = self.automatic_tasks.snapshot()
            if (health["active_executions"] or health["abandoned_running_executions"]
                    or demand["physical_call_count"] or demand["waiting_call_count"]
                    or self.app.scheduler.original_execution_count() or signals["pending"] or signals["executing"]
                    or self.formal_automatic is not None and self.formal_automatic.active_count()
                    or self.speech_commands is not None
                        and (self.speech_commands._transcribing
                            or any(not future.done() for future in self.speech_commands._pending.values()))):
                return
            with self._configuration_lock:
                if not self._configuration_active or not self._configuration_pending:
                    return
            try:
                projection = self.channel_catalog.runtime_projection(allow_unconfigured=True)
                with self.channel_catalog.bind_runtime_projection(projection, runtime_owner=self,
                        active_check=lambda: self._configuration_active and not self._close_failed
                            and not self._runtime_cleanup_unknown):
                    # Native auth precedes nonblocking ingress acquisition.
                    # Neither auth nor scheduler locks span the generation join.
                    checks.close()
                    if not core.publish_mobile_channels(projection.core_channels, projection.credential_checks):
                        raise MobileChannelError("mobile.channels.catalog_publication_deferred")
                    if not self._configuration_active:
                        raise MobileChannelError("mobile.channels.catalog_publication_deferred")
                    binding = projection.beichen_binding
                    if binding is not None:
                        snapshot = self.app.personality_model.snapshot()
                        outcome = self.app.personality_model.switch_model(PersonalityModelBinding(**binding),
                            expected_revision=snapshot.revision if snapshot.revision is not None else 0)
                        if outcome.kind not in {SwitchOutcomeKind.ACTIVATED, SwitchOutcomeKind.UNCHANGED}:
                            raise MobileChannelError("mobile.channels.model_publication_failed")
                    enabled = {channel.channel_id: channel.enabled for channel in projection.core_channels.channels}
                    project_specialist_roles(self.app.model_role_settings, {
                        role: None if selected is None else {**selected,
                            "enabled": role == "vision" or enabled.get(selected["channel_id"], False)}
                        for role, selected in projection.bindings["beichen"].items() if role != "primary_chat"})
                    if self._device_provider is not None and self.device_read_port is not None:
                        from mobile_device_read_tools import install_device_read_image_projection
                        install_device_read_image_projection(self._device_provider,
                            channel_catalog=self.channel_catalog, expected_bindings=projection.bindings["beichen"],
                            channel_projection=projection)
                with self._configuration_lock:
                    self.channel_projection = projection
                    self.channel_id = None if binding is None else binding["channel_id"]
                    self.model_id = None if binding is None else binding["model_id"]
                    self._configuration_revision = projection.catalog_revision
                    self._configuration_pending = self._configuration_requested_revision != projection.catalog_revision
                    self._configuration_error = None
            except MobileChannelError as error:
                if error.code != "mobile.channels.catalog_publication_deferred":
                    with self._configuration_lock:
                        self._configuration_error = "mobile.channels.catalog_publication_failed"
                return
            except Exception as error:
                with self._configuration_lock:
                    if core._mobile_publication_cleanup_unknown:
                        self._runtime_cleanup_unknown = self._close_failed = True
                        self._configuration_error = "mobile.owner.runtime_cleanup_unknown.restart_required"
                        self._remember_cleanup_failure("channels.publication_cleanup_unproven", "llm-core", error)
                        self._finish_cleanup_failure()
                    else:
                        self._configuration_error = "mobile.channels.catalog_publication_failed"
                return
        self._publish_automatic_activity()
        try:
            self.automatic_tasks_rearm()
        except Exception as error:
            self._automatic_activity_error = type(error).__name__

    def _managed_mutation_allowed(self, *, writing_run=None):
        if not self._configuration_active or self._runtime_cleanup_unknown:
            return False
        counts = self.app.runtime_state.run_repository.status_counts()
        if writing_run is not None:
            record = self.app.runtime_state.run_repository.get(writing_run)
            if record is None or record.state.status is not HubRunStatus.RUNNING:
                return False
            counts = {**counts, HubRunStatus.RUNNING.value: counts.get(HubRunStatus.RUNNING.value, 0) - 1}
        if any(counts.get(status.value, 0) for status in (HubRunStatus.QUEUED, HubRunStatus.RUNNING,
                HubRunStatus.WAITING_FOR_INPUT, HubRunStatus.WAITING_FOR_CONFIRMATION)):
            return False
        for port in self.app.sequence_runtime.node_dispatcher._owner_ports.values():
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
        sandbox = getattr(self.app, "mobile_sequence_sandbox", None)
        if sandbox is not None:
            health = sandbox.health()
            if (health["active_native_leases"] or health["active_script_owner_leases"]
                    or health["state"] == "cleanup_unknown"):
                return False
        return True

    def _managed_authoring_mutation_allowed(self, request, context):
        if (request.capability_id == "beichen.skill.authoring.put_mcp"
                and context.current_execution_id == request.execution_id):
            provider = self.app.mobile_sequence_mcp_authoring
            provider.assert_authority(request, provider.definition, context, require_confirmation=True)
            return self._managed_mutation_allowed(writing_run=str(request.run_id))
        provider = self.app.mobile_sequence_authoring
        if (request.capability_id != "beichen.skill.authoring.put_skill"
                or context.current_execution_id != request.execution_id):
            return False
        provider.assert_authority(request, provider.definitions["put_skill"], context)
        return self._managed_mutation_allowed(writing_run=str(request.run_id))

    def managed_request(self, operation, payload):
        """Native local management only; never a model capability or remote port."""
        from mobile_sequence_managed_nodes import MobileManagedRequestError
        try:
            if not self._configuration_active or self.sequence_managed_settings is None:
                raise PermissionError("mobile.sequence.managed.owner_unavailable")
            settings = self.sequence_managed_settings
            handlers = {"snapshot": settings.snapshot, "save": settings.save, "discover": settings.discover,
                "credential.set": settings.credential_set, "credential.clear": settings.credential_clear}
            if operation not in handlers or not isinstance(payload, dict) or operation == "snapshot" and payload:
                raise ValueError("mobile.sequence.managed.operation_invalid")
            result = handlers[operation]() if operation == "snapshot" else handlers[operation](payload)
            result["restart_required"] = settings.frozen() != (
                self.sequence_managed_nodes.catalog, self.sequence_managed_nodes.revision, self.sequence_managed_nodes.rows)
            if operation in {"snapshot", "save"}:
                result["descriptor_options"] = [] if result["restart_required"] else self._managed_descriptor_options()
            return result
        except MobileManagedRequestError as error:
            return {"_host_error": {"code": error.code, "retryable": False, "outcome_unknown": error.outcome_unknown}}
        except Exception as error:
            import re
            code = str(error)
            if re.fullmatch(r"mobile\.sequence\.[a-z_.]+", code) is None:
                code = "mobile.sequence.managed.permission_denied" if isinstance(error, PermissionError) else (
                    "mobile.sequence.managed.request_invalid" if isinstance(error, (ValueError, TypeError, KeyError)) else "mobile.sequence.managed.operation_failed")
            return {"_host_error": {"code": code, "retryable": False, "outcome_unknown": False}}
        finally:
            if isinstance(payload, dict):
                payload.pop("bearer", None)

    def storage_file_request(self, operation, payload, *, attachment_port=None, workbench_owner=None):
        from mobile_storage_files import MobileStorageFiles
        if self._storage_files is None:
            self._storage_files = MobileStorageFiles(self)
        return self._storage_files.request(operation, payload, attachment_port=attachment_port,
                                           workbench_owner=workbench_owner)

    def _managed_descriptor_options(self, *, include_schemas=False):
        from mobile_sequence_managed_nodes import beichen_tool_descriptor_options
        return beichen_tool_descriptor_options(self.app, include_schemas=include_schemas)

    def _write_config(self, config):
        directory = self.root / "llm_config"
        directory.mkdir(exist_ok=True)
        channels = {"schema_version": "1.0", "channels": [{
            "channel_id": self.channel_id, "provider_id": "openai", "adapter": "openai",
            "enabled": True, "channel_role": "chat", "base_url": config.get("base_url", "https://localhost.invalid/v1"),
            "auth_kind": "bearer", "credential_ref": "env:" + self.credential_env,
            "max_concurrent": 1, "models": [{
                "model_id": self.model_id, "provider_model": config.get("model_id", "inactive"),
                "operations": ["chat"], "capabilities": ["tool_calling"],
            }],
        }]}
        if self.channel_projection is not None:
            # Actual definitions and credentials enter only through the live
            # projection. A disk loader cannot activate this installation alone.
            channels = {"schema_version": "1.0", "channels": []}
        runtime = {
            "schema_version": "1.0", "worker_threads": 1, "input_queue_size": 16,
            "output_queue_size": 0, "coordinator_interval_seconds": 0.05,
            "recovery_snapshot_path": str(self.root / "llm_recovery.json"),
            "media": {
                "allowed_local_roots": [str(self.root / "uploads"), str(self.root / "artifacts")],
                "artifact_dir": str(self.root / "artifacts"),
            },
        }
        for filename, payload in (("channels.json", channels), ("runtime.json", runtime),
                                  ("debug.json", {"schema_version": "1.0", "console": False, "jsonl_path": None})):
            (directory / filename).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _isolated_journal_query(self, query):
        return self.journal_notes is not None and self.journal_notes.owns_query(query)

    def _compose_mobile_runtime(self):
        app = self.app
        original = app.runtime
        from mobile_sequence import compose_sequence, bind_sequence_executor
        from mobile_skill_catalog import MobileSkillCatalog
        from mobile_skill_guidance import install_skill_guidance
        from mobile_skill_runtime import install_frontend_skill_contract, install_skill_metadata
        from mobile_automatic_tasks import (MobileAutomaticTaskColdGate, MobileScheduleEventSource,
            MobileScheduleRepository, MobileScheduleService, MobileScheduleSignalWorker,
            bind_automatic_task_executor)
        from core.beichen_hub.scheduling.service import ScheduleService
        compose_sequence(app, owner_bindings=None if self.sequence_managed_nodes is None else self.sequence_managed_nodes.owner_bindings)
        install_skill_guidance(app)
        app.mobile_skill_catalog = MobileSkillCatalog(app,
            official_protocols=app.sequence_runtime_protocols.load(), managed=self.sequence_managed_nodes)
        install_frontend_skill_contract()
        install_skill_metadata()
        original_schedules = app.runtime_state.schedules
        repository = MobileScheduleRepository(original_schedules._database, original_schedules._codec)
        app.runtime_state.schedules = repository
        self.automatic_task_gate = MobileAutomaticTaskColdGate(repository,
            run_repository=app.runtime_state.run_repository)
        scheduler_config = app.scheduler.config
        app.schedule_service = MobileScheduleService(ScheduleService(repository,
            request_policy_provider=app.free_plan_request_policy), self.automatic_tasks_rearm)
        # Pin this private composition callback explicitly, not a second business implementation.
        terminal_observer = original._terminal_run_observer
        from mobile_speech_payloads import MobileSpeechCapabilityProvider
        providers = [MobileFoundationProvider(app), MobileNotebookCapabilityProvider(
                app.xingshi_graph.notebook_v3_repository,
                availability_provider=app._xingshi_thread_ledger_available,
            ), MobileSpeechCapabilityProvider(self) if self.speech_payloads is not None else SpeechCapabilityProvider(app.speech)]
        if self.formal_host is not None:
            from mobile_conversation_routes import MobileConversationRouter
            self.native_outbound = MobileConversationRouter(self, self.conversation_target_port)
            providers.append(self.native_outbound)
            if self.meme_library is not None:
                from mobile_meme_integration import MobileMemeIntegration
                from mobile_meme_tools import MobileMemeProvider, install_meme_metadata
                self.meme_integration = MobileMemeIntegration(self, self.meme_library)
                install_meme_metadata()
                providers.append(MobileMemeProvider(self.formal_host, self.meme_library,
                    send=self.meme_integration.send, import_attachment=self.meme_integration.import_attachment))
            providers.append(MobileFormalMemoryProvider(app, self.formal_host,
                diagnostic=getattr(self.automatic_task_port, "recordDiagnosticJson", None)))
            from mobile_workbench_tools import MobileWorkbenchTaskProvider, install_workbench_task_metadata
            install_workbench_task_metadata()
            providers.append(MobileWorkbenchTaskProvider(self.workbench_gateway))
            if self.component_pages is not None:
                from mobile_component_tools import MobileComponentToolsProvider, install_component_tools_metadata
                install_component_tools_metadata()
                providers.append(MobileComponentToolsProvider(self.formal_host, self.component_pages))
            providers.append(self.formal_host.formal_task_provider())
            from mobile_personal_tools import MobilePersonalToolsProvider, install_personal_tool_metadata
            install_personal_tool_metadata()
            providers.append(MobilePersonalToolsProvider(self.formal_host, self.root, self.planning_service,
                personal_context=getattr(self.device_read_port, "personal_context", None)))
            from mobile_governance_gateway import MobileGovernanceProvider
            providers.append(MobileGovernanceProvider(self.governance_gateway))
            from mobile_document_capabilities import MobileDocumentProvider, install_document_metadata
            from mobile_workspace_documents import WorkspaceDocumentFiles
            install_document_metadata()
            document_files = WorkspaceDocumentFiles(self.root / "documents", self.formal_host.identity.library_path,
                getattr(self.device_read_port, "documents_port", None), self.formal_host.scope.auth_session_id,
                self.formal_host.scope.auth_generation)
            document_provider = MobileDocumentProvider(self.formal_host, self.root / "documents",
                diagnostic=getattr(self.automatic_task_port, "recordDiagnosticJson", None),
                files=document_files)
            providers.append(document_provider)
            from mobile_data_chart import MobileDataChartProvider, install_data_chart_metadata
            install_data_chart_metadata()
            self.data_charts = MobileDataChartProvider(self)
            providers.append(self.data_charts)
            from mobile_multimedia import MobileMultimediaProvider, install_multimedia_metadata
            install_multimedia_metadata()
            self.multimedia = MobileMultimediaProvider(self, document_files)
            providers.append(self.multimedia)
            from mobile_network_search import MobileNetworkSearchProvider
            providers.append(MobileNetworkSearchProvider(self.formal_host,
                diagnostic=getattr(self.automatic_task_port, "recordDiagnosticJson", None),
                search_service=self.search_service))
            from mobile_web_reader_tools import MobileWebReaderProvider
            providers.append(MobileWebReaderProvider(self.formal_host, read=self.web_read_service))
            from mobile_sequence_authoring import MobileSequenceAuthoringAuthorizationPolicy
            from mobile_skill_authoring import make_skill_authoring_provider, install_skill_authoring_contract
            install_skill_authoring_contract()
            sequence_authoring_provider = make_skill_authoring_provider(self.formal_host,
                managed_settings=self.sequence_managed_settings, managed_nodes=self.sequence_managed_nodes,
                managed_writer_gate=self._managed_authoring_mutation_allowed,
                managed_descriptor_options=lambda: self._managed_descriptor_options(include_schemas=True))
            app.mobile_sequence_authoring = sequence_authoring_provider
            providers.append(sequence_authoring_provider)
            from mobile_beichen_tool_authoring import (
                install_mobile_beichen_tool_authoring, MobileBeichenToolAuthoringAuthorizationPolicy)
            tool_authoring_provider = install_mobile_beichen_tool_authoring(self.formal_host)
            providers.append(tool_authoring_provider)
            from mobile_sequence_mcp_author import (MobileSequenceMcpAuthoringProvider,
                MobileSequenceMcpAuthoringAuthorizationPolicy, install_mcp_author_metadata)
            install_mcp_author_metadata()
            mcp_authoring_provider = MobileSequenceMcpAuthoringProvider(self.formal_host,
                authoring_provider=sequence_authoring_provider, managed_settings=self.sequence_managed_settings,
                managed_writer_gate=self._managed_authoring_mutation_allowed)
            app.mobile_sequence_mcp_authoring = mcp_authoring_provider
            providers.append(mcp_authoring_provider)
            from mobile_sequence_material_use import MobileSequenceMaterialUseProvider, install_material_use_metadata
            install_material_use_metadata()
            material_use_provider = MobileSequenceMaterialUseProvider(self.formal_host, self.sequence_managed_nodes)
            app.mobile_sequence_material_use = material_use_provider
            providers.append(material_use_provider)
            from mobile_device_read_tools import (MobileDeviceReadProvider, MobileDeviceReadAuthorizationPolicy,
                                                  install_device_read_metadata, install_device_read_image_projection)
            install_device_read_metadata()
            device_provider = MobileDeviceReadProvider(self.formal_host, self.device_read_port,
                delivery_files=document_files.legacy)
            self._device_provider = device_provider
            providers.append(device_provider)
            from mobile_phone_operation import MobilePhoneOperationProvider, install_phone_operation_metadata
            install_phone_operation_metadata()
            self.phone_operations = MobilePhoneOperationProvider(self)
            providers.append(self.phone_operations)
            from mobile_external_document_tools import (MobileExternalDocumentProvider,
                MobileExternalDocumentAuthorizationPolicy, install_external_document_metadata)
            install_external_document_metadata()
            external_document_provider = MobileExternalDocumentProvider(self.formal_host, self.device_read_port)
            providers.append(external_document_provider)
            from mobile_phone_alarm import (MobilePhoneAlarmProvider, MobilePhoneAlarmAuthorizationPolicy,
                                            install_phone_alarm_metadata)
            install_phone_alarm_metadata()
            phone_alarm_provider = MobilePhoneAlarmProvider(self.formal_host, self.phone_alarm_port)
            app.mobile_phone_alarm = phone_alarm_provider
            providers.append(phone_alarm_provider)
            from mobile_journal_notes import MobileJournalNotesProvider, supports_journal_port
            journal_port = getattr(self.device_read_port, "journal_port", None)
            if supports_journal_port(journal_port):
                from mobile_journal_skill import install_journal_note_metadata
                install_journal_note_metadata()
                self.journal_notes = MobileJournalNotesProvider(self, journal_port,
                    prepare_delivery=document_provider.prepare_saved_note_pair)
                document_provider.journal_notes = self.journal_notes
                providers.append(self.journal_notes)
            if (self.device_read_port is not None and self.channel_catalog is not None
                    and self.channel_projection is not None):
                install_device_read_image_projection(device_provider, channel_catalog=self.channel_catalog,
                    expected_bindings=self.channel_projection.bindings["beichen"],
                    channel_projection=self.channel_projection)
                self.multimedia.install_vision()
                if self.journal_notes is not None:
                    from mobile_device_read_tools import register_admitted_media_projection
                    register_admitted_media_projection(self.journal_notes)
                    self.journal_notes._vision_installed = True
        app.capability_registry = CapabilityRegistry(
            providers=tuple(providers),
            persona_store=app.persona_store, config=CapabilitiesConfig(worker_threads=2),
        )
        app.prompt_manager.tool_navigation_provider = app.capability_registry
        policy = BeichenAuthorizationCapabilityPolicy(
            effect_authorizer=self.formal_host.effect_authorizer.authorize_tool if self.formal_host else None,
            beichen_effect_authorizer=self.formal_host.effect_authorizer.authorize_beichen_tool if self.formal_host else None,
        )
        if self.formal_host is not None:
            from mobile_schedule_authority import MobileScheduleAuthorizationPolicy
            policy = MobileScheduleAuthorizationPolicy(self.formal_host, self.native_outbound, policy)
            policy = MobileDeviceReadAuthorizationPolicy(device_provider, policy)
            policy = MobileExternalDocumentAuthorizationPolicy(external_document_provider, policy)
            policy = MobilePhoneAlarmAuthorizationPolicy(phone_alarm_provider, policy)
            policy = MobileSequenceAuthoringAuthorizationPolicy(sequence_authoring_provider, delegate=policy)
            policy = MobileBeichenToolAuthoringAuthorizationPolicy(tool_authoring_provider, delegate=policy)
            policy = MobileSequenceMcpAuthoringAuthorizationPolicy(mcp_authoring_provider, delegate=policy)
            if self.journal_notes is not None:
                from mobile_journal_ingress import MobileJournalAuthorizationPolicy
                policy = MobileJournalAuthorizationPolicy(delegate=policy, notes=self.journal_notes)
        app.capability_executor = CapabilityExecutor(
            registry=app.capability_registry, recorder=app.xingshi_graph.recorder,
            config=CapabilitiesConfig(worker_threads=2),
            policy=policy,
            repository=app.runtime_state.tool_executions,
        )
        original_abandon = app.capability_executor._abandon

        def abandon(request, future, reason, *, root_event):
            original_abandon(request, future, reason, root_event=root_event)
            future.add_done_callback(lambda completed: self._request_catalog_publication())

        app.capability_executor._abandon = abandon
        bind_sequence_executor(app)
        sequence_activation = None
        sequence_sandbox = None
        if self.formal_host is not None:
            if self.sequence_execution_port is not None:
                from mobile_sequence_sandbox import install_mobile_sequence_sandbox
                sequence_sandbox = install_mobile_sequence_sandbox(self.formal_host, self.sequence_execution_port)
                app.mobile_sequence_authoring.sandbox_owner = sequence_sandbox
            from mobile_sequence_activation import install_mobile_sequence_activation
            from mobile_skill_history import bind_skill_managed_receipt_history, bind_skill_publication_history
            from mobile_skill_tool_history import bind_archived_tool_validation, install_archived_skill_dispatcher
            install_archived_skill_dispatcher(app)
            sequence_activation = install_mobile_sequence_activation(self.formal_host)
            bind_skill_publication_history(sequence_activation)
            bind_archived_tool_validation(sequence_activation)
            bind_skill_managed_receipt_history(self.sequence_managed_nodes)
            app.mobile_sequence_authoring.activation_owner = sequence_activation
            tool_authoring_provider.bind_execution_owners(isolated_owner=sequence_sandbox,
                owner_bindings=self.sequence_managed_nodes)
        bind_automatic_task_executor(app,
            self.formal_host.effect_authorizer.authorize_beichen_tool if self.formal_host else None)
        app.scheduler = MobileScheduleEventSource(repository, cold_gate=self.automatic_task_gate,
            config=scheduler_config, recorder=app.xingshi_graph.recorder,
            script_runner=app.free_plan_script_port, arm_alarm=self._arm_automatic_task_alarm,
            operation_guard=self._automatic_scheduler_guard,
            admitted=self._automatic_task_admitted, execution_admission=self._automatic_execution_admission,
            run_registered=self.runs.add)
        self.automatic_tasks = MobileScheduleSignalWorker(self._automatic_terminal_tick,
            settled=self._automatic_signals_settled)

        def observe_terminal(run_id):
            try:
                if terminal_observer is not None:
                    terminal_observer(run_id)
            finally:
                from mobile_deepseek import discard_mobile_deepseek_run
                from mobile_minimax import discard_mobile_compatible_reasoning_run
                from mobile_ollama import discard_mobile_ollama_run
                try:
                    discard_mobile_deepseek_run(app.llm_core_runtime, run_id)
                    discard_mobile_compatible_reasoning_run(app.llm_core_runtime, run_id)
                    discard_mobile_ollama_run(app.llm_core_runtime, run_id)
                finally:
                    if self.phone_operations is not None:
                        self.phone_operations.abandon_run(run_id)
                    if self._device_provider is not None:
                        self._device_provider.abandon_phone_run(run_id)
                    app.sequence_runtime.abandon_run(run_id)
                    if self.data_charts is not None:
                        self.data_charts.abandon_run(run_id)
                    if self.multimedia is not None:
                        self.multimedia.abandon_run(run_id)
                    if self.journal_notes is not None:
                        self.journal_notes.abandon_run(run_id)
                if self._application_started and self._configuration_active:
                    self.automatic_tasks.signal()
                    self._publish_automatic_activity()
        runner_type, runtime_type = AgentRunner, BeichenHubRuntime
        processor_type = CommandRoutingProcessor
        runtime_options = {}
        if self.formal_host is not None:
            from mobile_formal_scheduling import (mobile_formal_session_repository,
                MobileFormalAgentRunner, MobileFormalBeichenRuntime)
            from mobile_self_echo import MobileCommandRoutingProcessor, install_self_prompt_context
            app.runtime_state.agent_sessions = mobile_formal_session_repository(app.runtime_state.agent_sessions)
            runner_type, runtime_type = MobileFormalAgentRunner, MobileFormalBeichenRuntime
            processor_type = MobileCommandRoutingProcessor
            install_self_prompt_context(app.prompt_manager)
            runtime_options["formal_host"] = self.formal_host
            runtime_options["scheduled_response_router"] = self.native_outbound
            runtime_options["workspace_output_ready"] = self._publish_workspace_output_ready
            runtime_options["workspace_feedback"] = self.workspace_runtime.feedback
        app.agent_runner = runner_type(
            prompt_manager=app.prompt_manager, gateway=app.llm_gateway,
            capability_executor=app.capability_executor,
            recorder=app.xingshi_graph.recorder, thought_recorder=app.information_control,
            config=app.agent_runner.config,
            session_repository=app.runtime_state.agent_sessions,
            primary_route_provider=app._primary_personality_route,
            model_role_status=app.model_role_status,
            budget_controller=app.lifecycle_budget,
            disclosure_repository=app.runtime_state.capability_disclosures,
            interaction_response_supported=lambda event: event.source.adapter == "native_frontend",
        )
        if isinstance(app.llm_core_runtime, MobileCoreRuntime):
            app.llm_core_runtime.bind_chat_timeout_diagnostics(
                app.agent_runner, getattr(self.automatic_task_port, "recordDiagnosticJson", None))
            if self._automatic_activity_scope is not None and callable(
                    getattr(self.automatic_task_port, "publishNativePreviewReady", None)):
                app.llm_core_runtime.bind_native_preview_ready(self._publish_native_preview_ready)
        from mobile_tool_contract_feedback import install_tool_contract_feedback
        from mobile_work_modes import install_native_work_mode_priority
        install_native_work_mode_priority(app)
        install_tool_contract_feedback(app.agent_runner,
            diagnostic=getattr(self.automatic_task_port, "recordDiagnosticJson", None))
        if self.phone_operations is not None:
            from mobile_phone_operation import install_phone_operation_prompt
            install_phone_operation_prompt(app.prompt_manager, self.phone_operations)
        from mobile_skill_runtime import install_skill_frontend_runner
        install_skill_frontend_runner(app.agent_runner, app.sequence_runtime)
        if self.formal_host is not None:
            from mobile_phone_attachment_replay import install_phone_attachment_replay
            install_phone_attachment_replay(app.agent_runner, device_provider)
        if self.meme_integration is not None:
            self.meme_integration.install(app.agent_runner)
        app.processor = processor_type(
            delegate=app.agent_runner, prompt_manager=app.prompt_manager,
            prompt_inspection=app.prompt_inspection,
        )
        local_components = (app.experience_journal, app.xingshi_graph, app.runtime_state,
                            self.automatic_task_gate, app.information_control,
                            app.response_delivery, app.capability_registry,
                            app.sequence_interfaces, app.sequence_protocols) + (
                            (sequence_activation.restoration_component,) if sequence_activation is not None else ())
        app.runtime = runtime_type(
            processor=app.processor, config=app.hub_config,
            repository=app.runtime_state.run_repository,
            native_response_delivery_closer=app.runtime_state.close_native_conversation,
            components=local_components if self.local_only else (app.experience_journal, app.xingshi_graph, app.runtime_state,
                        self.automatic_task_gate, self.automatic_tasks,
                        app.information_control, app.response_delivery, app.llm_gateway,
                        app.capability_registry, app.capability_executor,
                        app.sequence_interfaces, app.sequence_protocols, app.sequence_runtime) +
                       ((sequence_activation.restoration_component,) if sequence_activation is not None else ()) +
                       ((sequence_sandbox,) if sequence_sandbox is not None else ()),
            event_sources=(app.scheduler,) if (self.automatic_task_port is not None
                and not self.local_only and self.channel_id is not None) else (),
            recorder=app.xingshi_graph.recorder, response_delivery=app.response_delivery,
            process_observer=self._observe_runtime_cleanup,
            terminal_run_observer=observe_terminal,
            personality_capacity_provider=app._primary_personality_capacity,
            information_control=app.information_control,
            logical_work_threads=app.runtime_state.logical_work_threads,
            logical_work_threads_available=(lambda: False) if self.local_only else original._logical_work_threads_available,
            information_adapter=app.runtime_state.information_adapter,
            **runtime_options,
        )
        # BeichenApplication initially bound its first runtime. Keep the same
        # original outbox controller, but route late feedback to this owner.
        app.outbound_messaging.bind_terminal_event_sink(app.runtime.submit_event)
        from mobile_context_limit_feedback import install_context_limit_feedback
        install_context_limit_feedback(app.runtime)
        if self.formal_host is not None:
            self.formal_host.bind_formal_activity_observer(self._formal_activity_changed)
        if self.local_only:
            from core.beichen_hub.bootstrap_contracts import BootstrapEffectsGate, BootstrapProgressSink
            app.runtime.bind_bootstrap_contracts(BootstrapEffectsGate(app.runtime.generation + 1),
                                               BootstrapProgressSink(initial_stage="android.local_prepare"))

    def start(self):
        from mobile_interaction_expiry_idle import install_mobile_interaction_expiry_wait
        install_mobile_interaction_expiry_wait(self.app.runtime)
        self._start_lifecycle_before = self.app.runtime.lifecycle_status.value
        try:
            self.app.start()
            self._application_started = True
            if self.app.xingshi_graph.notebook_available:
                from mobile_user_data_retention import confirm_initialized
                confirm_initialized(self.root, "notebook")
        except BaseException as error:
            self._remember_start_failure(error)
            raise
        from mobile_coordinator_idle import install_mobile_coordinator_wait
        install_mobile_coordinator_wait(self.app.runtime, settled=self._request_catalog_publication)
        if self.formal_host is not None:
            self.formal_host.catch_up()
            if self.governance_repository is None and self.formal_host.identity.governance_supported:
                self.formal_host.ensure_business()
                from mobile_governance_repository import MobileGovernanceRepository
                from mobile_persona import bind_content_owner
                self.governance_repository = MobileGovernanceRepository(
                    self.formal_host.database, self.formal_host.identity)
                self.persona_content = bind_content_owner(self.governance_repository, self.app,
                    reconcile_self=self.formal_host.reconcile_beichen_self_identity)
            self.formal_host.reconcile_beichen_self_identity(self.app)
            from mobile_xingshi_notice import install_mobile_xingshi_notices
            install_mobile_xingshi_notices(self)
        if self.formal_host is not None and self.automatic_task_port is not None and not self.local_only:
            self.formal_host._formal_state_publisher = self._publish_formal_state
            self.formal_host._formal_schedule_signal = self.automatic_tasks.signal
            from mobile_formal_manual_driver import MobileFormalManualDriver
            self.formal_manual = MobileFormalManualDriver(self.formal_host,
                admission=self._formal_automatic_admission, request_tick=self.automatic_tasks.signal,
                diagnostic=getattr(self.automatic_task_port, "recordDiagnosticJson", None))
            self.formal_host._formal_manual = self.formal_manual
            self.formal_automatic = self.formal_host.bind_automatic_organizer(
                execution_admission=self._formal_automatic_admission,
                request_tick=self.automatic_tasks.signal)
        self._started = True
        self.runs.update(record.state.run_id for record in self.app.runtime.list_waiting_run_records())
        self._publish_automatic_activity()
        if not self.local_only and self.channel_id is None:
            self._project_automatic_definition_alarm()
        if self.formal_automatic is not None:
            self.automatic_tasks.signal()
        elif self.local_only:
            self._project_automatic_definition_alarm()
        if not self.local_only and self.channel_id is not None:
            self._publish_automatic_alarm()

    def prepare_speech(self):
        from mobile_speech import MobileSpeechError
        if (not self._started or not self._application_started or not self._configuration_active
                or self._close_failed or self._runtime_cleanup_unknown or self.formal_host is None
                or self.formal_host.app is not self.app):
            raise MobileSpeechError("mobile.speech.owner_unavailable")
        with self.formal_host.identity.authenticated_operation():
            self.formal_host.governance.authorize(self.formal_host.scope, action="beichen.speech")
            if self.local_only:
                self.app.runtime._bootstrap_effects_gate.require_closed()
                # Local preparation does not own the gateway in its component list.
                self._speech_gateway_started = True
            try:
                self.app.llm_gateway.start()
                self.formal_host.governance.authorize(self.formal_host.scope, action="beichen.speech")
                if self.local_only:
                    self.app.runtime._bootstrap_effects_gate.require_closed()
            except BaseException:
                if self._speech_gateway_started:
                    try:
                        self.app.llm_gateway.stop()
                    except BaseException as cleanup_error:
                        self._cleanup_lifecycle_before = self.app.runtime.lifecycle_status.value
                        self._remember_cleanup_failure("speech_gateway.stop_failed",
                            self.app.llm_gateway.component_name, cleanup_error)
                        self._finish_cleanup_failure()
                        self._runtime_cleanup_unknown = True
                        self._close_failed = True
                        raise RuntimeError("mobile.owner.runtime_cleanup_unknown.restart_required") from cleanup_error
                    else:
                        self._speech_gateway_started = False
                raise
        return self.status()

    def _automatic_task_admitted(self):
        return (self.automatic_task_port is not None and self._configuration_active
                and not self._configuration_pending
                and not self.local_only
                and self.channel_id is not None
                and self.automatic_task_gate is not None and self.automatic_task_gate.admitted()
                and self.automatic_tasks is not None and self.automatic_tasks.accepting()
                and self.formal_host is not None
                and self.formal_host.identity.status().get("authenticated") is True)

    def _automatic_scheduler_guard(self):
        # The bound formal identity is pinned before the scheduler lock. Local
        # composition has no executable scheduler and retains its original gate.
        host = self.formal_host
        return nullcontext() if host is None else host.identity.authenticated_operation()

    def _arm_automatic_task_alarm(self, when):
        with self._automatic_alarm_lock:
            self._scheduled_alarm_millis = None if when is None else int(when.timestamp() * 1000)
        # This callback runs under the scheduler lock. Only stage its original
        # intent here; combined deadlines take driver locks outside this guard.
        return "deferred_until_signals_settled"

    def _publish_automatic_alarm(self):
        if self.automatic_task_port is None:
            return "blocked_no_native_port"
        if not self.local_only and self.channel_id is None:
            return self._project_automatic_definition_alarm()
        formal = self.formal_automatic
        formal_due = None if formal is None else formal.next_due_at_millis()
        manual = getattr(self, "formal_manual", None)
        manual_due = None if manual is None else manual.next_due_at_millis()
        notices = getattr(self, "formal_notices", None)
        notice_due = None if notices is None else notices.next_due_at_millis()
        with self._automatic_alarm_lock:
            deadlines = [value for value in (self._scheduled_alarm_millis, formal_due, manual_due, notice_due) if value is not None]
            millis = min(deadlines) if deadlines else None
            return str(self.automatic_task_port.armAlarmJson(json.dumps({"due_at_millis": millis})))

    def _automatic_signals_settled(self):
        self._publish_automatic_activity()
        self._publish_automatic_alarm()
        self._request_catalog_publication()

    def _formal_activity_changed(self):
        self._publish_automatic_activity()
        self._request_catalog_publication()

    def _publish_formal_state(self, state, scope):
        port = self.automatic_task_port
        publish = getattr(port, "publishFormalStateJson", None) if port is not None else None
        if not callable(publish) or not self._started or self.formal_host is None:
            return False
        with self.formal_host.identity.authenticated_operation():
            view = self.formal_host._data_view_for_formal_run(state["run_id"])
            if view.scope != scope:
                return False
            view._storage_authority().authorize(scope, action="xingshi.formal.manual_read")
            value = {"scope": {key: getattr(scope, key) for key in (
                "person_id", "workspace_id", "source_scope_id", "auth_session_id", "auth_generation")},
                "run": state, "observed_at_unix_ms": self.formal_host.now()}
            return publish(json.dumps(value, separators=(",", ":")), scope.auth_session_id,
                self.app.runtime.generation) is True

    def _formal_automatic_admission(self):
        if not self._automatic_task_admitted() or self._direct_user_activity_error is not None:
            return False
        self._publish_automatic_activity(required=True)
        return self.automatic_task_port.executionAdmission() is True

    def record_direct_user_activity(self):
        if self.formal_automatic is not None:
            try:
                self.formal_automatic.record_user_activity()
                self._direct_user_activity_error = None
            except Exception as error:
                # The original input is already accepted: do not invite a
                # duplicate send, but block automatic admission until repaired.
                self._direct_user_activity_error = type(error).__name__

    def _automatic_activity_count(self):
        host = self.formal_host
        physical = 0 if host is None else host.formal_execution_active_count()
        core = getattr(getattr(self, "app", None), "llm_core_runtime", None)
        if isinstance(core, MobileCoreRuntime):
            # Speech and cancelled JNI tails have original Core ownership even
            # after a Beichen run or its logical configuration has ended.
            physical += core.physical_execution_active_count()
        if (not self._configuration_active or not hasattr(self, "app")
                or not self.app.runtime_state._database.started):
            return physical
        counts = self.app.runtime_state.run_repository.status_counts()
        busy = sum(counts.get(status.value, 0) for status in (HubRunStatus.QUEUED, HubRunStatus.RUNNING))
        source = self.app.scheduler.original_execution_count()
        formal = getattr(self, "formal_automatic", None)
        manual = getattr(self, "formal_manual", None)
        notices = getattr(self, "formal_notices", None)
        return (physical + busy + source + (0 if formal is None else formal.active_count())
                + (0 if manual is None else manual.active_count())
                + (0 if notices is None else notices.active_count()))

    def _automatic_maintenance_pending(self):
        if not self._configuration_active or self.automatic_tasks is None:
            return False
        signals = self.automatic_tasks.snapshot()
        return bool(signals["pending"] or signals["executing"])

    def _formal_activity_count(self):
        host = self.formal_host
        manual = getattr(self, "formal_manual", None)
        automatic = getattr(self, "formal_automatic", None)
        return ((0 if host is None else host.formal_execution_active_count())
                + (0 if manual is None else manual.active_job_count())
                + (0 if automatic is None else automatic.active_job_count()))

    def _publish_native_preview_ready(self, run_id, session_id, invocation_id):
        if (self._started and self._configuration_active and not self._close_failed
                and not self._runtime_cleanup_unknown and self._automatic_activity_scope is not None):
            self.automatic_task_port.publishNativePreviewReady(
                run_id, session_id, invocation_id, *self._automatic_activity_scope)

    def _publish_workspace_output_ready(self, source_workspace_id):
        # Publication can hold the coordinator condition. Use only the captured
        # scope; Java posts the hint and checks current scope/source ownership.
        try:
            scope = self._automatic_activity_scope
            publish = getattr(self.automatic_task_port, "publishWorkspaceOutputReady", None)
            if (not callable(publish) or not self._configuration_active
                    or self._close_failed or self._runtime_cleanup_unknown
                    or not isinstance(source_workspace_id, str) or not source_workspace_id
                    or not isinstance(scope, tuple) or len(scope) != 2
                    or not isinstance(scope[0], str) or not scope[0]
                    or type(scope[1]) is not int or not 1 <= scope[1] < 1 << 63):
                return False
            return publish(source_workspace_id, *scope) is True
        except Exception:
            return False

    def _publish_automatic_activity(self, *, required=False):
        # Native publishing posts asynchronously; no callback takes business locks.
        # Serialize the original snapshot with its publication, not a new ledger.
        with self._automatic_activity_publish_lock:
            try:
                publish_formal = getattr(self.automatic_task_port, "publishFormalActivity", None)
                if publish_formal is not None:
                    if self._automatic_activity_scope is None:
                        raise RuntimeError("mobile.schedule.activity_scope_unavailable")
                    if not publish_formal(self._formal_activity_count(), *self._automatic_activity_scope):
                        raise RuntimeError("mobile.schedule.activity_scope_rejected")
                count = self._automatic_activity_count()
                maintenance = self._automatic_maintenance_pending()
            except Exception as error:
                self._automatic_activity_error = type(error).__name__
                if required:
                    raise
                return None
            if self.automatic_task_port is not None:
                try:
                    if self._automatic_activity_scope is None:
                        raise RuntimeError("mobile.schedule.activity_scope_unavailable")
                    if not self.automatic_task_port.publishActivity(count, maintenance, *self._automatic_activity_scope):
                        raise RuntimeError("mobile.schedule.activity_scope_rejected")
                    self._automatic_activity_error = None
                except Exception as error:
                    self._automatic_activity_error = type(error).__name__
                    if required:
                        raise
            return count

    def _automatic_execution_admission(self, task, occurrence):
        if not self._automatic_task_admitted():
            return False
        self._publish_automatic_activity(required=True)
        return self.automatic_task_port.executionAdmission() is True

    def _automatic_terminal_tick(self):
        try:
            if self._automatic_task_admitted():
                first_error = None
                try:
                    if self.formal_manual is not None:
                        self.formal_manual.tick_once()
                except Exception as error:
                    first_error = error
                try:
                    with self.formal_host.identity.authenticated_operation():
                        self.app.scheduler.terminal_changed()
                except Exception as error:
                    if first_error is None:
                        first_error = error
                try:
                    if self.formal_automatic is not None:
                        self.formal_automatic.tick_once()
                except Exception as error:
                    if first_error is None:
                        first_error = error
                notices = getattr(self, "formal_notices", None)
                self._automatic_notice_error = None
                try:
                    if notices is not None:
                        notices.tick_once()
                except Exception as error:
                    self._automatic_notice_error = "mobile.xingshi.notice.tick_failed"
                    if first_error is None:
                        first_error = error
                if first_error is not None:
                    raise first_error
        finally:
            # The worker's executing flag is still held until this returns.
            self._publish_automatic_activity()

    def automatic_tasks_tick(self):
        if not self._automatic_task_admitted():
            raise RuntimeError("mobile.schedule.admission_required")
        if not self.automatic_tasks.signal():
            raise RuntimeError("mobile.schedule.admission_required")
        # Preserve the scoped native handoff without reading scheduler health under its execution lock.
        self._publish_automatic_activity()
        return {"accepted": True}

    def automatic_tasks_rearm(self):
        self.app.runtime.mobile_interaction_expiry_wait.notify()
        if self.local_only or self.channel_id is None:
            self._project_automatic_definition_alarm()
        else:
            self.app.scheduler.definition_changed()
            self._publish_automatic_alarm()
        return self.automatic_tasks_status()

    def _automatic_definition_deadline(self):
        if self.automatic_task_port is None:
            return None
        host = self.formal_host
        if host is None or not self.automatic_task_gate.admitted():
            raise RuntimeError("mobile.schedule.admission_required")
        with host.identity.authenticated_operation():
            host.governance.authorize(host.scope, action="mobile.runtime.boundary")
            next_at = self.app.runtime_state.schedules.next_wake_at()
            deadlines = [value for value in (
                None if next_at is None else int(next_at.timestamp() * 1000),
                host.automatic_definition_due_at_millis()) if value is not None]
            return min(deadlines) if deadlines else None

    def _project_automatic_definition_alarm(self):
        if self.automatic_task_port is None:
            return "blocked_no_native_port"
        deadline = self._automatic_definition_deadline()
        if (not self.local_only and self.channel_id is None
                and deadline is not None and deadline <= self.formal_host.now()):
            # A blocked route retains its definitions, not an immediate wake loop.
            deadline = None
        return str(self.automatic_task_port.armAlarmJson(json.dumps({"due_at_millis": deadline})))

    def automatic_tasks_status(self):
        status = ("blocked_no_native_port" if self.automatic_task_port is None else
                  "blocked_identity" if self.formal_host is None or not self._configuration_active else
                  "active" if self._automatic_task_admitted() else "blocked_admission")
        notices = getattr(self, "formal_notices", None)
        return {"status": status, "scheduler": self.app.scheduler.health(),
                "cold_admission": self.automatic_task_gate.health(),
                "signals": self.automatic_tasks.snapshot(), "active_count": self._automatic_activity_count(),
                "maintenance_pending": self._automatic_maintenance_pending(),
                "native_projection_error": self._automatic_activity_error,
                "direct_activity_error": self._direct_user_activity_error,
                "notice_tick_error": getattr(self, "_automatic_notice_error", None),
                "xingshi_notices": None if notices is None or status != "active" else notices.status()}

    def _restore_key(self):
        if not self._uses_environment_key:
            return
        if self._old_key is None:
            os.environ.pop(self.credential_env, None)
        else:
            os.environ[self.credential_env] = self._old_key

    def _revoke_persona_owner(self):
        if self.governance_repository is not None:
            self.governance_repository.close()
            self.governance_repository = None
            self.persona_content = None

    def _remember_cleanup_failure(self, event, component_name, error=None, *, exception_type=None, code=None):
        if self._first_cleanup_failure is not None:
            return
        if error is not None:
            exception_type = type(error).__name__
            code = error.code if isinstance(error, HubRuntimeError) else None
        self._first_cleanup_failure = {
            "event": event, "component_name": component_name,
            "exception_type": exception_type, "code": code,
            "lifecycle_before": self._cleanup_lifecycle_before or self._start_lifecycle_before,
            "lifecycle_after": None,
        }

    @staticmethod
    def _exception_diagnostic(error):
        causes, seen = [], set()
        source_root = Path(__file__).resolve().parent.parent
        while error is not None and id(error) not in seen and len(causes) < 4:
            seen.add(id(error))
            frames, traceback = [], error.__traceback__
            while traceback is not None:
                frame = traceback.tb_frame
                filename = Path(frame.f_code.co_filename)
                relative = None
                try:
                    candidate = filename.resolve().relative_to(source_root)
                    if candidate.parts and candidate.parts[0] in {"runtime", "vendor", "upstream_workbench"}:
                        relative = candidate.as_posix()
                except (OSError, ValueError):
                    pass
                # AssetFinder paths differ on Android; use only trusted source module names.
                module = frame.f_globals.get("__name__", "")
                if relative is None and isinstance(module, str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.]*", module):
                    suffix = "/__init__.py" if filename.name == "__init__.py" else ".py"
                    if module.startswith("core."):
                        prefix = "upstream_workbench/" if module.startswith("core.yichen_llm_workbench") else "vendor/"
                        relative = prefix + module.replace(".", "/") + suffix
                    elif "." not in module and module.startswith(("mobile_", "android_", "workbench_", "xingshi_", "channel_call_queue")):
                        relative = "runtime/" + module + ".py"
                if relative is not None:
                    frames.append({"file": relative, "function": frame.f_code.co_name,
                                   "line": traceback.tb_lineno})
                traceback = traceback.tb_next
            causes.append({"exception_type": type(error).__name__,
                "code": error.code if isinstance(error, HubRuntimeError) else None,
                "frames": frames[-12:]})
            error = error.__cause__ if error.__cause__ is not None else (
                None if error.__suppress_context__ else error.__context__)
        return causes

    def _remember_start_failure(self, error=None, *, exception_type=None):
        if self._first_start_failure is None:
            self._first_start_failure = {
                "event": "runtime.start_failed", "component_name": "beichen.runtime",
                "exception_type": exception_type, "code": HUB_RUNTIME_START_FAILED,
                "lifecycle_before": self._start_lifecycle_before,
                "lifecycle_after": self.app.runtime.lifecycle_status.value, "causes": [],
            }
        if error is not None and not self._first_start_failure["causes"]:
            causes = self._exception_diagnostic(error)
            self._first_start_failure["causes"] = causes
            if self._first_start_failure["exception_type"] is None:
                self._first_start_failure["exception_type"] = type(error).__name__
            current = error
            for _ in range(4):
                component = getattr(current, "beichen_start_component", None)
                if isinstance(component, str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,79}", component):
                    self._first_start_failure["component_name"] = component
                    break
                current = current.__cause__ if current.__cause__ is not None else (
                    None if current.__suppress_context__ else current.__context__)
                if current is None:
                    break

    def _observe_runtime_cleanup(self, event):
        if event.get("event") == "runtime.start_failed":
            self._remember_start_failure(exception_type=event.get("exception_type"))
        elif event.get("event") in {"component.stop_failed", "event_source.stop_failed", "component.rollback_failed"}:
            self._remember_cleanup_failure(event["event"], event.get("component_name"),
                exception_type=event.get("exception_type"), code=HUB_RUNTIME_STOP_FAILED)

    def _finish_cleanup_failure(self):
        if self._first_cleanup_failure is not None and self._first_cleanup_failure["lifecycle_after"] is None:
            self._first_cleanup_failure["lifecycle_after"] = self.app.runtime.lifecycle_status.value

    def _stop_application(self):
        if self.journal_notes is not None:
            self.journal_notes.close()
        if getattr(self, "phone_operations", None) is not None:
            self.phone_operations.close()
        if self._device_provider is not None:
            self._device_provider.close_phone_runs()
        if getattr(self, "data_charts", None) is not None:
            self.data_charts.close()
        if getattr(self, "multimedia", None) is not None:
            self.multimedia.close()
        revocation_error = None
        try:
            self._revoke_persona_owner()
        except BaseException as error:
            revocation_error = error
        runtime = self.app.runtime
        before = runtime.lifecycle_status
        self._cleanup_lifecycle_before = before.value
        activated = self._application_started or before not in {
            HubLifecycleStatus.INITIALIZED, HubLifecycleStatus.STOPPED,
        }
        try:
            self.app.stop()
        except BaseException as error:
            self._remember_cleanup_failure("application.stop_failed", "android.application", error)
            # The original runtime drops its started-resource list even when
            # a component fails to stop; an empty second stop is not recovery.
            if activated:
                self._runtime_cleanup_unknown = True
            raise
        finally:
            try:
                if self._speech_gateway_started:
                    try:
                        self.app.llm_gateway.stop()
                    except BaseException as error:
                        self._remember_cleanup_failure("speech_gateway.stop_failed",
                            self.app.llm_gateway.component_name, error)
                        self._runtime_cleanup_unknown = True
                        raise
                    else:
                        self._speech_gateway_started = False
            finally:
                self._finish_cleanup_failure()
        if before == HubLifecycleStatus.FAILED or runtime.lifecycle_status != HubLifecycleStatus.STOPPED:
            # Startup rollback also forgets failed resources. A FAILED owner
            # cannot prove cleanup by subsequently stopping its empty list.
            self._remember_cleanup_failure("runtime.cleanup_unproven", "beichen.runtime",
                exception_type="RuntimeError", code="mobile.owner.runtime_cleanup_unknown.restart_required")
            self._finish_cleanup_failure()
            self._runtime_cleanup_unknown = True
            raise RuntimeError("mobile.owner.runtime_cleanup_unknown.restart_required")
        self._application_started = False
        if self.formal_automatic is not None:
            self.formal_automatic.stop()
        if self.formal_manual is not None:
            self.formal_manual.stop()
        notices = getattr(self, "formal_notices", None)
        if notices is not None:
            notices.stop()
        if revocation_error is not None:
            raise revocation_error

    def stop(self, *, preserve_automatic_definitions=False):
        if self._runtime_cleanup_unknown:
            raise RuntimeError("mobile.owner.runtime_cleanup_unknown.restart_required")
        definition_deadline = None
        project_definitions = (preserve_automatic_definitions and self.automatic_task_port is not None and self._started
            and self.formal_host is not None and self.formal_host.identity.status().get("authenticated") is True)
        if project_definitions:
            try:
                definition_deadline = self._automatic_definition_deadline()
            except Exception:
                # Revoked authority must not prevent shutdown or retain its alarm.
                project_definitions = False
        with self._configuration_lock:
            self._configuration_active = False
        self._close_managed_nodes()
        if self.automatic_tasks is not None:
            self.automatic_tasks.close_admission()
        try:
            if self.speech_commands is not None:
                self.speech_commands.close()
            # Revoke this Beichen generation before its own runtime drain.
            self._revoke_persona_owner()
            from core.beichen_hub.errors import HubRuntimeError, HUB_RESPONSE_DELIVERY_LEASE_MISMATCH
            for response_id, delivery in tuple(self._claims.items()):
                try:
                    self.app.runtime.nack_response(
                        response_id, consumer_id=delivery.consumer_id, lease_id=delivery.lease_id,
                        retryable=True, error_code="android.consumer.closed", retry_delay_seconds=0,
                    )
                except HubRuntimeError as error:
                    if error.code != HUB_RESPONSE_DELIVERY_LEASE_MISMATCH:
                        raise
            self._claims.clear()
            if self.workspace_runtime is not None:
                self.workspace_runtime.close()
        except BaseException:
            self._close_failed = True
            raise
        finally:
            # Revoke future shared credential resolutions even if provider cleanup fails.
            # Keep the native owner object for diagnosis; never turn an unknown stop into success.
            self._configuration_active = False
            try:
                self._stop_application()
                if project_definitions:
                    self.automatic_task_port.armAlarmJson(json.dumps({"due_at_millis": definition_deadline}))
                elif self.automatic_task_port is not None:
                    self.automatic_task_port.armAlarmJson(json.dumps({"due_at_millis": None}))
            except BaseException:
                self._close_failed = True
                raise
            finally:
                self._started = False
                self._configuration_active = False
                self._restore_key()
                if self.channel_catalog is not None:
                    self.channel_catalog.release_runtime_projection(self)
                self._publish_automatic_activity()

    def ack(self, response_id, consumer_id, lease_id):
        response = self.app.runtime.inspect_response(response_id).response
        outbound = self.native_outbound is not None and response is not None and (
            "mobile_outbound_intent_id" in response.metadata or "mobile_scheduled_origin" in response.metadata)
        if outbound:
            with self.formal_host.identity.authenticated_operation():
                intent = self.native_outbound.validate_delivery(response_id)
                self.app.runtime.ack_response(response_id, consumer_id=consumer_id, lease_id=lease_id,
                    output_modality=self.speech_commands.output_modality(response_id) if self.speech_commands else None)
                if intent is not None:
                    self.native_outbound.settle_delivery(response_id)
        else:
            self.app.runtime.ack_response(response_id, consumer_id=consumer_id, lease_id=lease_id,
                output_modality=self.speech_commands.output_modality(response_id) if self.speech_commands else None)
        if self.speech_commands is not None:
            self.speech_commands.settled(response_id)
        current = self._claims.get(response_id)
        if current is not None and current.lease_id == lease_id:
            self._claims.pop(response_id, None)
        if self.automatic_tasks is not None:
            self.automatic_tasks.signal()
        self._request_catalog_publication()

    def reject_delivery(self, response_id, consumer_id, lease_id):
        if self.native_outbound is None:
            raise ValueError("mobile.conversation.delivery_scope_invalid")
        with self.formal_host.identity.authenticated_operation():
            intent = self.native_outbound.validate_delivery(response_id)
            self.app.runtime.nack_response(response_id, consumer_id=consumer_id, lease_id=lease_id,
                retryable=False, error_code="mobile.conversation.target_unavailable")
            if intent is not None:
                self.native_outbound.settle_delivery(response_id)
            current = self._claims.get(response_id)
            if current is not None and current.lease_id == lease_id:
                self._claims.pop(response_id, None)
        self._settle_media_payloads()

    def submit(self, text, session_id, work_mode_override=None, *, input_modality=None, attachments=None,
               voice_attachment=None):
        self.require_beichen_route()
        from mobile_work_modes import ANDROID_GLOBAL_WORK_MODE_SESSION_ID, resolve_mode
        from mobile_user_attachments import local_attachment_input
        if input_modality is not None and input_modality != "voice":
            raise ValueError("mobile.speech.input_modality_invalid")
        if session_id == ANDROID_GLOBAL_WORK_MODE_SESSION_ID:
            raise ValueError("mobile.work_mode.reserved_session")
        work_mode_id = None if work_mode_override is None else resolve_mode(self.app, work_mode_override)
        if self.formal_host is not None:
            self.formal_host.catch_up()
        model_attachments, internal_hints = local_attachment_input(attachments, self.root)
        if voice_attachment is not None:
            from mobile_voice_messages import voice_reference
            if attachments or text or input_modality != "voice":
                raise ValueError("mobile.speech.input_modality_invalid")
            voice_reference(voice_attachment, self.root)
            model_attachments = [voice_attachment]
        result = self.adapter.submit_message(
            text=text, session_id=session_id, channel_id=self.channel_id, model_id=self.model_id,
            work_mode_id=work_mode_id,
            input_modality=input_modality,
            attachments=model_attachments,
            internal_hints=internal_hints,
            **self.trusted_submission_scope(session_id),
        )
        self.runs.add(result["run_id"])
        from mobile_media_payload_cache import bind_local_run
        bind_local_run(self, attachments, result["run_id"], session_id)
        self.record_direct_user_activity()
        self._publish_automatic_activity()
        return result

    def require_beichen_route(self):
        if self._configuration_pending:
            from mobile_channel_catalog import MobileChannelError
            raise MobileChannelError("mobile.channels.catalog_publication_pending")
        if self.local_only:
            from mobile_channel_catalog import MobileChannelError
            raise MobileChannelError("mobile.channels.execution_not_prepared")
        if self.channel_projection is not None and self.channel_projection.beichen_binding is None:
            from mobile_channel_catalog import MobileChannelError
            raise MobileChannelError(self.channel_projection.route_errors.get("beichen")
                                     or "mobile.channels.beichen_primary_binding_required")

    def trusted_submission_scope(self, session_id):
        if self.formal_host is None:
            return {}
        trusted = self.formal_host.governance.trusted_host_scope(session_id)
        return {"actor_id": trusted["owner_id"], "actor_name": self.formal_host.identity.status()["display_name"],
                "workspace_id": trusted["workspace_id"], "trusted_host_scope": trusted}

    @staticmethod
    def validate_activity_cursors(cursors):
        if not isinstance(cursors, dict) or len(cursors) > 256 or any(
            not isinstance(key, str) or len(key) > 128 or type(value) is not int or not 0 <= value <= 2**63 - 1
            for key, value in cursors.items()
        ):
            raise ValueError("mobile.activity.cursor_invalid")

    def _observe_workbench_feedback(self):
        if self.workbench_gateway is None:
            return False
        page = self.workbench_gateway.registered_feedback_runs(after=self._feedback_run_cursor, limit=32)
        self.runs.update(page["run_ids"])
        self._feedback_run_cursor = page["cursor"]
        return page["more"]

    def poll(self, *, receive_deliveries=True, activity_cursors=None, governance_pump=True,
             conversation_debug_session_id=None, preview_session_id=None):
        from mobile_activity import MobileActivityReader, order_page
        if conversation_debug_session_id is not None and (
                not isinstance(conversation_debug_session_id, str) or not 1 <= len(conversation_debug_session_id) <= 128):
            raise ValueError("mobile.conversation_debug.request_invalid")
        if preview_session_id is not None and (not isinstance(preview_session_id, str)
                or not 1 <= len(preview_session_id) <= 128
                or conversation_debug_session_id not in (None, preview_session_id)):
            raise ValueError("mobile.native_preview.request_invalid")
        live_session = preview_session_id or conversation_debug_session_id
        cursors = {} if activity_cursors is None else activity_cursors
        self.validate_activity_cursors(cursors)
        if (self.formal_host is not None
                and self.formal_host._self_identity_status.get("retry_pending") is True):
            self.formal_host.reconcile_beichen_self_identity(self.app, retry_deferred=True)
        if self.native_outbound is not None:
            self.native_outbound.pump()
        governance_feedback = (self.governance_gateway.pump()
            if governance_pump and self.governance_gateway is not None else None)
        feedback_more = self._observe_workbench_feedback()
        remaining = max(0, 256 - len(self._claims))
        deliveries = self.app.runtime.claim_responses(
            adapter="native_frontend", instance_id="native-default",
            consumer_id="android-ui", limit=min(16, remaining), lease_seconds=120,
        ) if receive_deliveries and remaining else ()
        self._claims.update((delivery.response.response_id, delivery) for delivery in deliveries)
        self.runs.update(delivery.response.run_id for delivery in deliveries)
        states = []
        activity = []
        pending_activity = set()
        eligible = []
        prepared_deliveries = []
        reader = MobileActivityReader(self.app.xingshi_graph.trace_repository)
        for run_id in tuple(self.runs):
            record = self.app.runtime.get_run_record(run_id)
            workspace = getattr(self, "workspace_runtime", None)
            external_workspace = workspace is not None and workspace.owns_record(record)
            scheduled = not external_workspace and self.native_outbound is not None and self.native_outbound.is_scheduled_run(record)
            terminal_reason = None if external_workspace or scheduled else native_run_terminal_reason(record)
            states.append({**record.state.model_dump(mode="json"),
                           "session_id": record.root_event.session.session_id,
                           **({"terminal_reason": terminal_reason} if terminal_reason is not None else {}),
                           **({"external_workspace": True} if external_workspace else {}),
                           **({"internal_automation": True} if scheduled else {})})
            if external_workspace:
                # The workspace adapter owns this outbox. Never turn its trace,
                # reasoning, speech or reply into a native conversation projection.
                continue
            if scheduled:
                # Internal task traces stay internal. Its authorized outward
                # messages use the existing flat native-delivery/ACK path.
                if receive_deliveries:
                    for response_id, delivery in self._claims.items():
                        if delivery.response.run_id != run_id:
                            continue
                        self.native_outbound.validate_delivery(response_id)
                        if self.speech_commands is None:
                            eligible.append(response_id)
                        else:
                            projected = self.speech_commands.prepare_delivery(delivery)
                            if projected is None:
                                pending_activity.add(run_id)
                            else:
                                prepared_deliveries.append(projected)
                continue
            if receive_deliveries:
                if (record.root_event.session.session_id == live_session
                        and states[-1]["status"] == "running" and isinstance(self.app.llm_core_runtime, MobileCoreRuntime)):
                    preview = self.app.llm_core_runtime.native_preview(run_id, live_session)
                    if preview is not None:
                        states[-1]["native_preview"] = preview
                page = reader.page(run_id, record.root_event.session.session_id, cursors.get(run_id, 0))
                page["after"] = cursors.get(run_id, 0)
                page, selected = order_page(page, self._claims, self.app.runtime.inspect_response)
                if self.speech_commands is not None:
                    from mobile_speech import order_speech_page
                    page, projected = order_speech_page(page, self._claims, self.speech_commands.prepare_delivery)
                    prepared_deliveries.extend(projected)
                else:
                    eligible.extend(selected)
                activity.append(page)
                if page["more"] or page["cursor"] > cursors.get(run_id, 0):
                    pending_activity.add(run_id)
        for response_id in eligible:
            delivery = self._claims[response_id]
            prepared_deliveries.append({**delivery.model_dump(mode="json"), "response_id": response_id})
        terminal = {"completed", "failed", "cancelled", "timed_out"}
        self.runs.difference_update(state["run_id"] for state in states if state["status"] in terminal
                                   and state["run_id"] not in pending_activity
                                   and (receive_deliveries or state.get("external_workspace") is True))
        self._publish_automatic_activity()
        from mobile_conversation_debug import debug_state, read_conversation_debug
        self._settle_media_payloads()
        try:
            debug = {**debug_state(self.app), "session_id": conversation_debug_session_id,
                     "run_ids": [], "items": [], "cot_truncated": False}
            changed = [page["run_id"] for page in activity
                if page["session_id"] == conversation_debug_session_id and page["cursor"] > page["after"]]
            if debug["cot_enabled"] and conversation_debug_session_id is not None and changed:
                debug = read_conversation_debug(self, {"session_id": conversation_debug_session_id,
                                                      "run_ids": changed[:64]})
        except Exception:
            debug = {"cot_enabled": False, "cot_truncated": True, "items": [], "run_ids": [],
                     "session_id": conversation_debug_session_id}
        return {
            "deliveries": prepared_deliveries,
            "runs": states,
            "activity": activity,
            "conversation_debug": debug,
            "governance_feedback": governance_feedback,
            "workbench_observation_more": feedback_more,
            "speech_pending": self.speech_commands.pending_count() if self.speech_commands else 0,
        }

    def status(self):
        return {
            "state": "cleanup_unknown" if self._runtime_cleanup_unknown else (
                "cleanup_failed" if self._close_failed else ("running" if self._started else "closed")),
            "restart_required": self._runtime_cleanup_unknown,
            "first_cleanup_failure": None if self._first_cleanup_failure is None else dict(self._first_cleanup_failure),
            "execution": "copied_beichen_harness", "storage": "sqlite",
            "local_only": self.local_only,
            **self.catalog_publication_status(),
            "model_routes": {} if self.channel_projection is None else {
                owner: {"available": error is None, "error_code": error}
                for owner, error in self.channel_projection.route_errors.items()},
            "workspace_role": "join_only", "listeners": [],
            "scheduled_tasks": self.automatic_tasks_status(), "local_text_model": "not_implemented",
            "background_execution": "native_guarded_active_tasks" if self.automatic_task_port is not None
                else "blocked_no_native_port", "voice_wake": "native_user_start_required"
                if self.speech_port is not None else "blocked_no_native_port",
            "formal_memory": self.formal_host.health() if self.formal_host else "not_implemented", "source_count": 379,
        }
