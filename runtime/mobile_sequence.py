"""Original Sequence runtime with narrowly published Android owner bindings."""
from dataclasses import replace

from core.beichen_hub.application import _sequence_tool_arguments
from core.beichen_hub.contracts import (
    AbilityProtocol, ProtocolBinding, ProtocolDisclosure, ProtocolInterfaceCard,
    ProtocolInterfaceKind, ProtocolInterfaceRef, ProtocolNode, ProtocolNodeType,
)
from core.beichen_hub.sequence_protocol import (
    AbilityProtocolRegistry,
    CapabilityExecutorNodePort,
    ProtocolInterfaceManager,
    ProtocolInterfaceRegistry,
    ProtocolNodeDispatcher,
    ProtocolRuntime,
    RuntimeAbilityProtocolProvider,
    RuntimeProtocolInterfaceProvider,
    SQLiteProtocolInvocationJournal,
    StaticProtocolInterfaceProvider,
)
from core.beichen_hub.sequence_protocol.dispatcher import PublishedPolicyCompatibilityPort
from mobile_sequence_nodes import (
    BoundScriptOwnerPort, MobileMcpOwnerPort, MobileSkillOwnerPort,
    OwnerBindingSpec, PublishedScriptBinding, SequenceOwnerBindings,
    TrustedSkillBinding,
)
from mobile_sequence_skills import (
    PrepareSearchQuerySkillOwner, QUERY_SKILL_OWNER, QUERY_SKILL_REF,
    published_query_skill,
)
from mobile_sequence_frontend import MobileSequenceFrontendRuntime, frontend_interface_card


NETWORK_SEARCH_PROTOCOL_ID = "android.network.search"
SORT_SCRIPT_REF = "core/beichen_hub/sequence_protocol/general_search/semantic_weight_sort.py"


def network_search_protocol():
    return AbilityProtocol(
        protocol_id=NETWORK_SEARCH_PROTOCOL_ID, protocol_name="联网搜索",
        version="0.1.0", disclosure=ProtocolDisclosure.CORE,
        description="可选搜索编排：查询准备、360搜索和结果排序；简单搜索可直接调用 xsy_network_search，无需能力。",
        entry_node="prepare_query",
        when_to_use="A task needs current online sources and a search query has been supplied.",
        when_not_to_use="Background scanning or sending identity, conversation, images, files, or credentials.",
        output_contract="Original search results and errors; successful searches also include the original ranked summary.",
        nodes=[
            ProtocolNode(node_id="prepare_query", node_type=ProtocolNodeType.SKILL,
                title="Prepare Search Query", interface_ref=ProtocolInterfaceRef(
                    kind=ProtocolInterfaceKind.SKILL, ref_id=QUERY_SKILL_REF)),
            ProtocolNode(node_id="search", node_type=ProtocolNodeType.TOOL,
                title="Task Network Search", interface_ref=ProtocolInterfaceRef(
                    kind=ProtocolInterfaceKind.TOOL, ref_id="xsy.network.search"),
                metadata={"tool_argument_bindings": {
                    "query": {"context_key": "query"}, "limit": {"context_key": "limit"}}}),
            ProtocolNode(node_id="search_result", node_type=ProtocolNodeType.CONDITION,
                title="Check Explicit Search Route",
                instruction="Only route=search_succeeded enters ranking. All other outcomes preserve the search error."),
            ProtocolNode(node_id="rank_results", node_type=ProtocolNodeType.SCRIPT,
                title="Rank Original Search Results", interface_ref=ProtocolInterfaceRef(
                    kind=ProtocolInterfaceKind.SCRIPT, ref_id=SORT_SCRIPT_REF)),
            ProtocolNode(node_id="complete", node_type=ProtocolNodeType.OUTPUT,
                title="Return Search Results"),
            ProtocolNode(node_id="unavailable", node_type=ProtocolNodeType.OUTPUT,
                title="Return Original Search Failure"),
        ],
        bindings=[
            ProtocolBinding(from_node="prepare_query", to_node="search"),
            ProtocolBinding(from_node="search", to_node="search_result"),
            ProtocolBinding(from_node="search_result", to_node="rank_results", label="search_succeeded"),
            ProtocolBinding(from_node="search_result", to_node="unavailable", label="search_failed", is_default=True),
            ProtocolBinding(from_node="rank_results", to_node="complete"),
        ], tags=["android", "search"],
        metadata={"publication": "android_release_v1", "query_only_network_projection": True,
                  "search_provider": "so360_html", "supplier_fallback": False,
                  "maintenance_owner": "sequence_protocol", "standalone_tool_enabled": True},
    )


def _mobile_bindings(protocol, extra):
    definition = published_query_skill()
    definition_card = ProtocolInterfaceCard.model_validate_json(definition.card_json)
    spec = OwnerBindingSpec.create(protocol, "prepare_query", definition_card,
        argument_bindings={"query": {"context_key": "query"},
                           "limit": {"context_key": "limit", "default": 5}},
        owner_id=QUERY_SKILL_OWNER, permission_scope=definition_card.permission_scope,
        timeout_seconds=5.0)
    configured = extra or SequenceOwnerBindings()

    def authorize(context, permission_scope):
        if permission_scope == "sequence.local_data_transform":
            return True
        return configured.authorize is not None and configured.authorize(context, permission_scope) is True

    return replace(configured,
        skills=(TrustedSkillBinding(spec, definition, PrepareSearchQuerySkillOwner()), *configured.skills),
        scripts=(PublishedScriptBinding.bundled_sort(protocol, "rank_results", source_node_id="search"),
                 *configured.scripts),
        authorize=authorize)


def _interface_cards(bindings):
    cards = {}
    for item in (*bindings.skills, *bindings.mcps):
        card = item.spec.card()
        key = (card.kind, card.ref_id)
        if key in cards and cards[key] != card:
            raise ValueError("A Sequence interface cannot have conflicting owner definitions")
        cards[key] = card
    for item in bindings.scripts:
        card = ProtocolInterfaceCard(kind=ProtocolInterfaceKind.SCRIPT,
            ref_id=item.pin.interface_ref_id, display_name="Original Search Result Sorter",
            version=item.pin.protocol_version, source="android_sequence_release",
            description="Original release-pinned data-only search ranking implementation.",
            metadata={"source_sha256": item.handler.source_sha256,
                      "effect_profile": item.handler.effect_profile})
        cards.setdefault((card.kind, card.ref_id), card)
    frontend = frontend_interface_card()
    cards[(frontend.kind, frontend.ref_id)] = frontend
    return tuple(cards.values())


def bundled_executable_protocols():
    from mobile_data_chart import data_chart_protocol
    from mobile_journal_skill import note_organizing_protocol
    from mobile_multimedia import multimedia_protocol
    return (data_chart_protocol(), multimedia_protocol(), note_organizing_protocol())


def historical_executable_protocols():
    from mobile_data_chart_history import historical_data_chart_protocols
    from mobile_journal_skill import historical_note_organizing_protocols
    from mobile_multimedia_history import historical_multimedia_protocols
    from mobile_phone_operation import historical_phone_operation_protocols
    return (*historical_data_chart_protocols(), *historical_note_organizing_protocols(),
        *historical_multimedia_protocols(), *historical_phone_operation_protocols())


def compose_sequence(app, *, owner_bindings=None):
    from mobile_sequence_guidance import standard_guidance_protocols, historical_standard_guidance_protocols
    from mobile_sequence_framework_assets import retain_framework_guidance
    from mobile_phone_operation import historical_phone_operation_protocols, phone_operation_protocol
    published_guides = standard_guidance_protocols()
    executable_phone = (phone_operation_protocol(), *historical_phone_operation_protocols())
    app.sequence_framework_protocols, app.sequence_framework_assets = retain_framework_guidance(
        app.project_root, tuple(protocol for protocol in (
            *published_guides, *historical_standard_guidance_protocols()) if protocol not in executable_phone))
    published = (*published_guides, *bundled_executable_protocols())
    # Keep the trusted search building blocks available without installing a
    # default executable ability. User-authored protocols still require publication.
    bindings = _mobile_bindings(network_search_protocol(), owner_bindings)
    app.sequence_owner_bindings = bindings
    app.sequence_runtime_protocols = RuntimeAbilityProtocolProvider("android_protocols")
    # Current official IDs always come from this release. Retained exact pins
    # are execution evidence, never defaults or name-based user replacements.
    for protocol in published:
        app.sequence_runtime_protocols.register(protocol)
    app.sequence_protocols = AbilityProtocolRegistry(providers=(app.sequence_runtime_protocols,))
    app.sequence_runtime = MobileSequenceFrontendRuntime(
        registry=app.sequence_protocols,
        artifact_root=app.project_root / "artifacts",
        trusted_script_manifest=bindings.script_manifest(),
        node_dispatcher=ProtocolNodeDispatcher(),
        require_script_parent_operation=True,
        invocation_journal=SQLiteProtocolInvocationJournal(
            app.project_root / "runtime_state" / "beichen_hub" / "sequence_protocol_invocations.sqlite3"),
    )
    from mobile_sequence_disclosure import MobileSequenceDisclosureOwner
    app.sequence_runtime.android_disclosure_owner = MobileSequenceDisclosureOwner(app)
    app.sequence_runtime.install_node_dispatcher(ProtocolNodeDispatcher({
        ProtocolNodeType.SCRIPT: BoundScriptOwnerPort(bindings.scripts,
            manifest=app.sequence_runtime.trusted_script_manifest,
            invocation_journal=app.sequence_runtime.invocation_journal),
        ProtocolNodeType.SKILL: MobileSkillOwnerPort(bindings.skills,
            invocation_journal=app.sequence_runtime.invocation_journal, authorize=bindings.authorize),
        ProtocolNodeType.MCP: MobileMcpOwnerPort(bindings.mcps,
            invocation_journal=app.sequence_runtime.invocation_journal, authorize=bindings.authorize),
        # Like the desktop port, this is only a frozen marker, never an authorizer.
        ProtocolNodeType.POLICY: PublishedPolicyCompatibilityPort.from_protocols(published),
    }))
    app.sequence_managed_interface_provider = RuntimeProtocolInterfaceProvider("android_published_interfaces")
    for card in _interface_cards(bindings):
        app.sequence_managed_interface_provider.register(card)
    app.sequence_interfaces = ProtocolInterfaceRegistry(providers=(
        app.sequence_interface_store, app.sequence_managed_interface_provider))
    app.sequence_interface_manager = ProtocolInterfaceManager(
        registry=app.sequence_interfaces,
        file_store=app.sequence_interface_store,
        protocol_provider=app.sequence_protocols,
    )
    app.prompt_manager.sequence_protocol_provider = app.sequence_protocols


def refresh_managed_bindings(app, bindings):
    """Append immutable versions at the existing activation owner's idle boundary."""
    if type(bindings) is not SequenceOwnerBindings:
        raise TypeError("Sequence refresh requires issued owner bindings")
    activation = getattr(app, "sequence_activation_owner", None)
    if activation is None:
        raise RuntimeError("Sequence activation owner is not installed")
    store = activation.store
    provider = app.sequence_managed_interface_provider
    with store.lock:
        if any(store.active_dispatch_leases.values()) or any(
                callable(getattr(port, "health", None)) and port.health().get("active_owner_leases", 0)
                for port in (*store.original_ports.values(), *store.delegates.values())):
            raise RuntimeError("Sequence physical leases must drain before binding publication")
        old = store.bindings
        def append_versions(existing, additional):
            hashes = {item.spec.binding_hash for item in existing}
            return (*existing, *(item for item in additional if item.spec.binding_hash not in hashes))
        combined = replace(old, skills=append_versions(old.skills, bindings.skills),
            mcps=append_versions(old.mcps, bindings.mcps), authorize=bindings.authorize)
        existing = {(item.kind, item.ref_id): item for item in provider.load()}
        additions = []
        for item in (*bindings.skills, *bindings.mcps):
            card = item.spec.card()
            previous = existing.get((card.kind, card.ref_id))
            if previous is not None and previous != card:
                raise RuntimeError("An immutable Sequence interface ref cannot change material")
            if previous is None:
                additions.append(card)
        try:
            for card in additions:
                provider.register(card)
            if additions:
                app.sequence_interfaces.reload()
        except Exception:
            for card in additions:
                provider.unregister(ProtocolInterfaceRef(kind=card.kind, ref_id=card.ref_id))
            raise
        store.bindings = combined
        for kind, name in ((ProtocolNodeType.SKILL, "skills"), (ProtocolNodeType.MCP, "mcps")):
            store.delegates[kind].bindings = getattr(combined, name)
        app.sequence_owner_bindings = combined
        store.generation += 1
        return app.sequence_interfaces.generation


def bind_sequence_executor(app):
    app.sequence_runtime.install_node_owner_port(
        ProtocolNodeType.TOOL,
        CapabilityExecutorNodePort(
            executor=app.capability_executor,
            context_factory=lambda request: request.owner_context,
            argument_resolver=_sequence_tool_arguments,
        ),
    )


def sequence_snapshot(app):
    return {
        "registry": app.capability_registry.inspection_snapshot(),
        "disclosure": app.runtime_state.capability_disclosures.inspection_summary(),
        "execution": dict(app.capability_executor.health()),
        "protocol_catalog": app.sequence_protocols.snapshot(include_on_request=True).model_dump(mode="json"),
        "protocols": [item.model_dump(mode="json") for item in app.sequence_protocols.list_protocols()],
        "framework_assets": app.sequence_framework_assets,
        "sequence_runtime": dict(app.sequence_runtime.health()),
        "platform": "android",
        "node_owners": sorted(kind.value for kind in app.sequence_runtime.node_dispatcher._owner_ports),
        "node_owner_bindings": {"skill": len(app.sequence_owner_bindings.skills),
                                "mcp": len(app.sequence_owner_bindings.mcps),
                                "script": len(app.sequence_owner_bindings.scripts)},
        "node_owner_health": {kind.value: dict(port.health())
                              for kind, port in app.sequence_runtime.node_dispatcher._owner_ports.items()
                              if callable(getattr(port, "health", None))},
        "interfaces": app.sequence_interfaces.snapshot(include_on_request=True).model_dump(mode="json"),
    }
