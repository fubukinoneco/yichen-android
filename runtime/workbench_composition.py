"""Android's parent-only composition of the original current Workbench kernel.

Pristine sources: upstream_workbench/MANIFEST.json. Adapted canonical files:
workbench_overlays/v2/provider_runtime_host.py (single-call shared queue and
trusted physical factory) and task_runtime_kernel.py (no Child/Web assembly,
shared credential authority, on-demand original retention). No issuer predicate,
caller scope, execution reducer, terminal validation or cleanup duration changes.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import threading
import time
from types import MappingProxyType

from channel_call_queue import ChannelCallQueue
from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.contracts import (
    ChannelsConfig, LOCAL_LLAMA_ADAPTER, Operation, RuntimeConfig,
)
from core.yichen_llm_workbench.runtime import route_definition_fingerprint
from core.yichen_llm_workbench.v2.admission import AdmissionTaskSettingsSnapshot
from core.yichen_llm_workbench.v2.artifacts import OutputProjectorRegistry
from core.yichen_llm_workbench.v2.budget import BudgetLimitVector, BudgetPolicySnapshot
from core.yichen_llm_workbench.v2.composition import ManagementContextPolicyRegistry, ManagementRouteRegistry
from core.yichen_llm_workbench.v2.config import RoleModelDefaults, WorkbenchV2Settings
from core.yichen_llm_workbench.v2.contracts import canonical_sha256
from core.yichen_llm_workbench.v2.control_settings import WorkbenchV2SettingsStore
from core.yichen_llm_workbench.v2.credential_store import channel_credential_ref
from core.yichen_llm_workbench.v2.kernel import (
    KernelControlPlanePlan, KernelProviderRuntimePlan, create_workbench_v2_production_kernel,
)
from core.yichen_llm_workbench.v2.measurements import FRAMEWORK_BUDGET_DIMENSIONS
from core.yichen_llm_workbench.v2.model_options import PrivateRouteBinding
from core.yichen_llm_workbench.v2.name_catalog import NameCatalog
from core.yichen_llm_workbench.v2.production_config import (
    ManagedNonWebToolBundle, ProductionConfigError, _context_policy, _model_catalog,
    _model_option_ref, _normalize_grants, _normalize_task_port_tool_refs,
    _register_non_web_result_projector, _route_for_model, _task_port_route,
    validate_workbench_v2_production_settings,
)
from core.yichen_llm_workbench.v2.production_host import _WorkbenchV2ProductionRootAuthority
from core.yichen_llm_workbench.v2.provider_runtime import ProviderRuntimeRouteRegistration
from core.yichen_llm_workbench.v2.provider_runtime_host import _prepare_provider_runtime_host
from core.yichen_llm_workbench.v2.provider_work_products import register_provider_work_product_projector
from core.yichen_llm_workbench.v2.standard_port_authority import StandardPortAuthorityRegistry
from core.yichen_llm_workbench.v2.standard_port_contracts import (
    StandardControlCallerGrant, StandardTaskCallerGrant,
)
from core.yichen_llm_workbench.v2.task_runtime_kernel import CurrentTaskProductionConfiguration
from core.yichen_llm_workbench.v2.title_policy import (
    ManagedTaskPortTitlePolicy, ManagedTaskPortTitleResolver, TitleSourceKind,
)


class _HostOriginAuthenticator:
    """Registration never substitutes for current native identity authentication."""

    def __init__(self, origins, host):
        if not callable(getattr(host, "authenticate", None)):
            raise TypeError("Workbench requires a trusted current origin authenticator")
        self._origins = MappingProxyType({canonical_sha256(origin): origin for origin in origins})
        self._host = host
        self._admission_gate = None
        for origin in origins:
            self.authenticate(origin)

    def authenticate(self, origin):
        if self._origins.get(canonical_sha256(origin)) != origin:
            raise ProductionConfigError("Task origin has no Android host registration")
        authenticated = self._host.authenticate(origin)
        if type(authenticated) is not type(origin) or authenticated != origin:
            raise ProductionConfigError("Current native authentication changed the Task origin")
        return authenticated

    def authorize_new_task(self):
        if self._admission_gate is not None:
            self._admission_gate()

    def bind_admission_gate(self, gate):
        if self._admission_gate is not None or not callable(gate):
            raise ProductionConfigError("Android Task admission gate is already bound or invalid")
        self._admission_gate = gate


def _mobile_budget(settings, snapshot, bundle):
    """Smaller management envelopes; original reservations/settlement stay intact."""
    hard = BudgetLimitVector.from_overrides(
        wall_time_ms=600_000, active_time_ms=600_000, main_lease_ms=600_000,
        tool_cost_units=32, model_retries=8, tool_retries=4, protocol_corrections=12,
        artifact_bytes=8 * 1_048_576, model_projection_bytes=2 * 1_048_576,
        ui_projection_bytes=2 * 1_048_576, step_working_set_bytes=16 * 1_048_576,
        database_write_bytes=8 * 1_048_576,
    )
    step = BudgetLimitVector.from_overrides(
        wall_time_ms=120_000, active_time_ms=120_000, main_lease_ms=120_000,
        model_retries=1, protocol_corrections=3, artifact_bytes=1_048_576,
        model_projection_bytes=262_144, ui_projection_bytes=262_144,
        step_working_set_bytes=4 * 1_048_576, database_write_bytes=1_048_576,
    )
    profiles = bundle.attempt_reservation_profiles
    peak = {field: max((getattr(profile.reservation, field) for profile in profiles), default=0)
            for field in FRAMEWORK_BUDGET_DIMENSIONS}
    initial = BudgetLimitVector.from_overrides(**{
        field: min(getattr(hard, field), getattr(step, field) * 3 + peak[field])
        for field in FRAMEWORK_BUDGET_DIMENSIONS
    })
    continuation = BudgetLimitVector.from_overrides(**{
        field: min(getattr(hard, field), getattr(step, field) * 2 + peak[field])
        for field in FRAMEWORK_BUDGET_DIMENSIONS
    })
    return BudgetPolicySnapshot.create(
        policy_ref="policy:android-parent-budget.v1", settings_revision=settings.revision,
        admission_task_settings_sha256=AdmissionTaskSettingsSnapshot.from_settings(settings).snapshot_sha256,
        hard_limits=hard, initial_soft_tranche=initial, maximum_step_attempt_reservation=step,
        maximum_continuation_tranche=continuation,
        closure_tranche=BudgetLimitVector.from_overrides(
            wall_time_ms=10_000, active_time_ms=10_000, artifact_bytes=262_144, database_write_bytes=262_144),
        minimum_marginal_value_bps=500, soft_warning_remaining_bps=1_000,
        fuse_on_unknown_dimensions=(),
        management_tool_registry_sha256=snapshot.registry_sha256 if profiles else None,
        tool_attempt_profiles=profiles,
    )


def _provider_catalog(host, channels_config, credential_store, credential_bindings, *, revision):
    if type(channels_config) is not ChannelsConfig or not channels_config.channels or any(
        not channel.enabled or channel.adapter == LOCAL_LLAMA_ADAPTER or channel.native_web_search_enabled
        or channel.max_concurrent != 1 or channel.channel_role != "chat"
        or any(Operation.CHAT not in model.operations for model in channel.models)
        for channel in channels_config.channels
    ):
        raise ProductionConfigError("Android Workbench requires enabled single-call chat channels without native search")
    bindings, models = {}, {}
    credential_refs = dict(credential_bindings or {})
    if set(credential_refs) - {channel.channel_id for channel in channels_config.channels}:
        raise ProductionConfigError("Credential scope names an unknown shared channel")
    for channel in channels_config.channels:
        if channel.auth_kind == "bearer":
            entry = credential_refs.get(channel.channel_id)
            if (entry is None or entry[0] != channel_credential_ref(channel.channel_id)
                    or type(entry[1]) is not int or entry[1] < 1 or credential_store is None):
                raise ProductionConfigError("Bearer channels require their actual shared credential authority")
        elif channel.channel_id in credential_refs:
            raise ProductionConfigError("Unauthenticated channels cannot carry a credential binding")
        for model in channel.models:
            reference = _model_option_ref(channel.channel_id, model.model_id)
            bindings[reference] = PrivateRouteBinding(
                channel_id=channel.channel_id, provider_id=channel.provider_id, model_id=model.model_id,
                adapter_id=channel.adapter, definition_fingerprint=route_definition_fingerprint(
                    channel, model, host._route_definition_material(channel, model)),
                credential_ref=credential_refs[channel.channel_id][0] if channel.auth_kind == "bearer" else None,
                credential_generation=credential_refs[channel.channel_id][1] if channel.auth_kind == "bearer" else 0,
            )
            models[reference] = model
    return bindings, models, _model_catalog(tuple(channels_config.channels), bindings, catalog_revision=revision)


class AndroidWorkbenchHost:
    """Host-owned lifecycle; published task ports retain original issued authority."""

    def __init__(self, *, root_authority, kernel_arguments, task_evidence, control_evidence):
        self._root_authority = root_authority
        self._arguments = kernel_arguments
        self._task_evidence = task_evidence
        self._control_evidence = control_evidence
        self._application = None
        self._kernel = None
        self._task_ports = {}
        self._control_ports = {}
        self._phase = "prepared"
        self._lock = threading.RLock()
        self._catalog_publication_pending = False
        kernel_arguments["composition"].origin_authenticator.bind_admission_gate(self._require_catalog_published)

    def _require_catalog_published(self):
        if self._catalog_publication_pending:
            raise ProductionConfigError("mobile.workbench.catalog_publication_pending")

    @property
    def phase(self):
        return self._phase

    @property
    def retention_error(self):
        return None if self._kernel is None else self._kernel.retention_last_error

    @property
    def catalog_publication_pending(self):
        return self._catalog_publication_pending

    def start(self):
        with self._lock:
            if self._phase == "running":
                return self
            if self._phase != "prepared":
                raise RuntimeError("Workbench host cannot restart a retired configuration")
            self._root_authority.require(self._arguments["control_plane_plan"].config_dir.parent)
            self._phase = "starting"
            try:
                application = create_workbench_v2_production_kernel(**self._arguments)
                self._application = application
                self._kernel = self._arguments["provider_runtime_host"]._owner
                if application.startup().startup_state != "handoff_complete":
                    raise RuntimeError("Current Workbench startup handoff is incomplete")
                self._task_ports = {name: application.issue_task_port(evidence=evidence)
                                    for name, evidence in self._task_evidence.items()}
                self._control_ports = {name: application.issue_control_port(evidence=evidence)
                                       for name, evidence in self._control_evidence.items()}
            except BaseException:
                self._phase = "failed"
                raise
            self._phase = "running"
            return self

    def task_port(self, name):
        with self._lock:
            if self._phase != "running":
                raise RuntimeError("Workbench is not running")
            return self._task_ports[name]

    def control_port(self, name):
        with self._lock:
            if self._phase != "running":
                raise RuntimeError("Workbench is not running")
            return self._control_ports[name]

    def call(self, name, payload):
        port = self.task_port(name)
        if payload.get("operation") == "llm.task.submit":
            # Use the same original admission lock as catalog publication.
            # A save interrupted after its durable settings update must not
            # admit a task against the previous physical route by racing it.
            with self._kernel._provider_config_lock:
                if self._catalog_publication_pending:
                    raise RuntimeError("mobile.workbench.catalog_publication_pending")
                response = port.call(payload)
        else:
            response = port.call(payload)
        # A concurrent shutdown must not turn a completed admission/ACK into
        # an ambiguous transport failure merely because housekeeping lost it.
        with self._lock:
            if self._phase == "running":
                self.maintain()
        return response

    def publish_channels(self, *, channels_config, default_model_ref, credential_bindings,
                         credential_store, catalog_revision):
        """New admissions change routes; admitted tasks keep original snapshots."""
        with self._lock:
            if self._phase != "running" or credential_store is not self._kernel.credential_store:
                raise RuntimeError("mobile.workbench.shared_credential_owner_changed")
            host = self._arguments["provider_runtime_host"]
            bindings, models, catalog = _provider_catalog(host, channels_config, credential_store,
                credential_bindings, revision=catalog_revision)
            kernel = self._kernel
            with kernel._provider_config_lock:
                settings = kernel.configuration.settings_store.load()
                roles = settings.role_default_model_refs.model_dump(mode="json")
                roles["chat"] = default_model_ref
                candidate = settings.model_copy(update={"default_main_model_ref": default_model_ref,
                    "role_default_model_refs": RoleModelDefaults.model_validate(roles)})
                validate_workbench_v2_production_settings(candidate, catalog)
                if default_model_ref not in models:
                    raise ProductionConfigError("Shared parent selection is not a current model option")
                self._catalog_publication_pending = True
                try:
                    settings, _ = kernel.configuration.settings_store.apply_patch(
                        {"default_main_model_ref": default_model_ref, "role_default_model_refs": roles},
                        expected_revision=settings.revision,
                        validator=lambda value: validate_workbench_v2_production_settings(value, catalog),
                    )
                    tool_snapshot = kernel.configuration.tool_registry.management_snapshot
                    admission = AdmissionTaskSettingsSnapshot.from_settings(settings)
                    registrations = tuple(ProviderRuntimeRouteRegistration(route=_route_for_model(
                        model=models[ref], binding=bindings[ref], settings=settings,
                        admission_task_settings_sha256=admission.snapshot_sha256,
                        tool_catalog_sha256=tool_snapshot.registry_sha256), private_route_binding=bindings[ref])
                        for ref in sorted(bindings))
                    # The desktop check targets its workbench-only JSON catalog.
                    # Android's authenticated shared catalog is its authority;
                    # do not create another directory or spoof that identity.
                    kernel.publish_provider_catalog(channels=channels_config, registrations=registrations,
                                                    model_options=catalog, catalog_identity=None)
                except BaseException:
                    # Exact caller retry may publish the same durable selection.
                    # No task, request or side effect is automatically repeated.
                    raise
                self._catalog_publication_pending = False
                return {"catalog_revision": catalog_revision, "settings_revision": settings.revision,
                        "published": True, "active_tasks_preserved": True}

    def maintain(self):
        with self._lock:
            if self._phase != "running":
                raise RuntimeError("Retention requires a running Workbench owner")
            kernel = self._kernel
            with kernel._application_operation_scope():
                kernel._maintain_retention()
                return {"error": kernel.retention_last_error}

    def bind_input_resolver(self, resolver):
        with self._lock:
            if self._phase != "prepared":
                raise RuntimeError("Trusted inputs must be bound before Workbench startup")
            self._arguments["provider_runtime_host"].bind_managed_input_resolver(resolver)

    def stop(self):
        with self._lock:
            if self._phase in {"stopped", "retired"}:
                return
            if self._phase == "prepared":
                self._arguments["provider_runtime_host"]._dispose_prepared()
            elif self._application is not None:
                self._application.stop()
            else:
                # Activation failure may poison the original issuer's roots.
                # Do not claim successful cleanup or release physical ownership.
                raise RuntimeError("Failed Workbench startup needs original issuer recovery")
            self._phase = "stopped"

    def retire(self):
        with self._lock:
            if self._phase == "retired":
                return
            if self._phase != "stopped":
                raise RuntimeError("Workbench must stop before retirement")
            if self._application is not None:
                self._application.retire()
            self._task_ports.clear()
            self._control_ports.clear()
            self._root_authority.close()
            self._phase = "retired"


def prepare_android_workbench(
    *, data_root: Path, runtime_instance_ref: str, channels_config: ChannelsConfig,
    default_model_ref: str, shared_call_queue: ChannelCallQueue,
    task_callers: Mapping[str, StandardTaskCallerGrant], origin_authenticator,
    runtime_config: RuntimeConfig | None = None,
    control_callers: Mapping[str, StandardControlCallerGrant] | None = None,
    credential_store=None, credential_bindings: Mapping[str, tuple[str, int]] | None = None,
    input_resolver=None, managed_non_web_tools: ManagedNonWebToolBundle | None = None,
    task_port_tool_refs: Mapping[str, tuple[str, ...]] | None = None,
    physical_provider_factory=None, context_tokens: int = 8192,
    synchronize_default_model: bool = False,
) -> AndroidWorkbenchHost:
    """Trusted process-local inputs only; never invoke with model-supplied grants.

    The shared catalog supplies resolved channels in memory and a read-only
    credential authority. No channel/credential JSON or local inference owner
    is created here. UI/JSON cannot set factories or registry evidence.
    """
    if type(channels_config) is not ChannelsConfig or not isinstance(shared_call_queue, ChannelCallQueue):
        raise TypeError("Workbench requires canonical channels and the shared call queue")
    tasks = _normalize_grants(task_callers, expected_type=StandardTaskCallerGrant, kind="Task")
    controls = (_normalize_grants(control_callers, expected_type=StandardControlCallerGrant, kind="Control")
                if control_callers else {})
    authenticator = _HostOriginAuthenticator(tuple(grant.origin for grant in tasks.values()), origin_authenticator)
    if any(grant.origin.beichen_consultation_allowed for grant in tasks.values()):
        raise ProductionConfigError("Reverse Beichen consultation is not integrated on Android")
    bundle = managed_non_web_tools if managed_non_web_tools is not None else ManagedNonWebToolBundle.empty()
    if type(bundle) is not ManagedNonWebToolBundle:
        raise TypeError("Workbench tools require the original sealed management bundle")
    excluded = {"workbench.common.child.coordination.v1", "workbench.common.ocr.pp.v1",
                "workbench.common.ocr.deepseek.v1", "workbench.common.web.search.v1", "workbench.common.web.open.v1"}
    if any(item.descriptor_ref in excluded for item in bundle.descriptors):
        raise ProductionConfigError("Child, OCR and Web tools are not assembled on Android")
    root = Path(data_root).resolve()
    from workbench_filesystem import install_posix_directory_handles
    install_posix_directory_handles()
    root_authority = _WorkbenchV2ProductionRootAuthority.acquire(root)
    host = None
    try:
        runtime = runtime_config or RuntimeConfig(worker_threads=1, max_active_jobs=1, queue_capacity=16,
                                                 request_timeout_seconds=30,
                                                 max_retries=0, max_result_bytes=262_144)
        if runtime.worker_threads != 1 or runtime.max_active_jobs != 1 or runtime.max_retries != 0:
            raise ProductionConfigError("Android Workbench physical runtime is bounded and never redispatches effects")
        kernel_root, control_root = root / "v2_kernel", root / "v2_control"
        host = _prepare_provider_runtime_host(
            data_root=kernel_root, resource_root=None, model_asset_root=None,
            runtime_config=runtime, channels_config=channels_config,
            shared_call_queue=shared_call_queue, physical_provider_factory=physical_provider_factory,
        )
        if input_resolver is not None:
            host.bind_managed_input_resolver(input_resolver)
        from core.yichen_llm_workbench.v2.tools.registry import UnifiedToolRegistry
        registry = UnifiedToolRegistry(clock=lambda: time.time_ns() // 1_000_000)
        projectors = OutputProjectorRegistry()
        register_provider_work_product_projector(projectors)
        for descriptor in bundle.descriptors:
            registry.register_management_descriptor(descriptor)
        _register_non_web_result_projector(projector_registry=projectors, descriptors=bundle.descriptors)
        tool_snapshot = registry.seal_management_registry()
        projectors.seal()
        bindings, models, catalog = _provider_catalog(host, channels_config, credential_store,
                                                    credential_bindings, revision=1)
        store = WorkbenchV2SettingsStore(control_root)
        settings = (store.load() if store.settings_path.exists() else store.initialize(WorkbenchV2Settings(
            default_main_model_ref=default_model_ref, role_default_model_refs=RoleModelDefaults(chat=default_model_ref),
            allowed_child_model_refs=(), child_slots_per_main=0, active_main_slots=1,
            compression_target_tokens=context_tokens,
        )))
        if settings.allowed_child_model_refs or settings.child_slots_per_main != 0 or settings.active_main_slots != 1:
            raise ProductionConfigError("Android Workbench persisted settings must remain parent-only")
        if synchronize_default_model and (settings.default_main_model_ref != default_model_ref
                or settings.role_default_model_refs.chat != default_model_ref):
            roles = settings.role_default_model_refs.model_dump(mode="json")
            roles["chat"] = default_model_ref
            settings, _ = store.apply_patch(
                {"default_main_model_ref": default_model_ref, "role_default_model_refs": roles},
                expected_revision=settings.revision,
                validator=lambda candidate: validate_workbench_v2_production_settings(candidate, catalog),
            )
        validate_workbench_v2_production_settings(settings, catalog)
        admission = AdmissionTaskSettingsSnapshot.from_settings(settings)
        routes = {ref: _route_for_model(model=models[ref], binding=binding, settings=settings,
                                       admission_task_settings_sha256=admission.snapshot_sha256,
                                       tool_catalog_sha256=tool_snapshot.registry_sha256)
                  for ref, binding in sorted(bindings.items())}
        registrations = tuple(ProviderRuntimeRouteRegistration(route=routes[ref], private_route_binding=bindings[ref])
                              for ref in sorted(bindings))
        host.bind_routes(registrations)
        port_refs = tuple(sorted({ref for grant in tasks.values() for ref in grant.allowed_task_port_refs}))
        tools_by_port = _normalize_task_port_tool_refs(task_port_refs=port_refs, tool_snapshot=tool_snapshot,
                                                     requested=task_port_tool_refs)
        port_routes = {ref: _task_port_route(model_route=routes[settings.default_main_model_ref],
                                            task_port_ref=ref, tool_snapshot=tool_snapshot,
                                            descriptor_refs=tools_by_port[ref]) for ref in port_refs}
        names = NameCatalog.load_managed()
        titles = ManagedTaskPortTitleResolver(tuple(ManagedTaskPortTitlePolicy(
            task_port_ref=ref, title_source_policy_ref="title-policy:goal." + canonical_sha256(ref)[:32],
            title_policy_version="natural-sentence-v1", source_kind=TitleSourceKind.GOAL,
        ) for ref in port_refs))
        config = CurrentTaskProductionConfiguration(
            data_root=kernel_root, runtime_instance_ref=runtime_instance_ref, settings_store=store,
            route_registry=ManagementRouteRegistry(port_routes, routes_by_model_ref=routes),
            policy_registry=ManagementContextPolicyRegistry({ref: _context_policy(
                settings_revision=settings.revision, admission_task_settings_sha256=admission.snapshot_sha256,
                system_instructions="Complete the supplied task within its acceptance contract and authorized tools.",
                task_port_ref=ref, capability=port_routes[ref].capability,
            ) for ref in port_refs}),
            tool_registry=registry, projector_registry=projectors,
            budget_policy=_mobile_budget(settings, tool_snapshot, bundle), name_catalog=names,
            title_resolver=titles, origin_authenticator=authenticator, child_coordination=None,
            credential_store=credential_store,
        )
        authority = StandardPortAuthorityRegistry()
        task_evidence = {name: authority.register_task(grant) for name, grant in tasks.items()}
        control_evidence = {name: authority.register_control(grant) for name, grant in controls.items()}
        authority.seal()
        arguments = dict(composition=config, effect_queue=None,
            provider_runtime_plan=KernelProviderRuntimePlan(runtime_config=runtime, channels_config=channels_config),
            provider_routes=registrations, provider_runtime_host=host,
            control_plane_plan=KernelControlPlanePlan(config_dir=control_root, model_options=catalog,
                                                    name_catalog=names, consultation_policies={}),
            standard_port_authority=authority, web_runtime_plan=None,
            tool_backends=bundle.backends, tool_backend_identity_authorities=bundle.backend_identity_authorities)
        return AndroidWorkbenchHost(root_authority=root_authority, kernel_arguments=arguments,
                                    task_evidence=task_evidence, control_evidence=control_evidence)
    except BaseException as error:
        try:
            if host is not None:
                host._dispose_prepared()
            root_authority.close()
        except Exception as cleanup:
            error.add_note("Android Workbench preparation cleanup failed: " + type(cleanup).__name__)
        raise

