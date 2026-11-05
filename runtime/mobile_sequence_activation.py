"""Activate original Sequence graphs using already trusted Android owners.

This owner never imports candidate code. Stable ports are installed before the
original Runtime starts; publication only appends immutable version bindings.
Fresh SCRIPT implementations require the separately installed native isolated owner.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import json
import re
import threading
import time
from uuid import uuid4

from core.beichen_hub.contracts import (
    AbilityProtocol, ConfirmationGrant, ControlMode, ProtocolNodeType,
    canonical_json_hash, sequence_canonical_hash,
)
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN
from core.beichen_hub.sequence_protocol.dispatcher import (
    CapabilityExecutorNodePort, ProtocolNodeDispatchRequest, ProtocolNodeDispatchResult,
    ProtocolNodeDispatchStatus, PublishedPolicyCompatibilityPort,
)
from core.beichen_hub.sequence_protocol.package import _validate_published_package
from core.beichen_hub.sequence_protocol import NodeReferenceChecker
from core.beichen_hub.sequence_protocol.registry import RuntimeAbilityProtocolProvider
from core.beichen_hub.sequence_protocol.script_manifest import TrustedScriptManifest
from mobile_sequence_authoring import (
    FrozenSequenceCandidate, FrozenSequenceMaterial, MobileSequenceAuthoringProvider,
)
from mobile_sequence_management import _interface_catalog
from mobile_sequence_nodes import (
    BoundScriptOwnerPort, MobileMcpOwnerPort, MobileSkillOwnerPort, PublishedScriptBinding,
    SequenceOwnerBindings, TrustedNodePin,
)
from mobile_sequence_extra_nodes import (
    EXTRA_NODE_TYPES, extra_owner_ports, validate_extra_binding,
)
from mobile_sequence_frontend import MobileSequenceFrontendOwnerPort, validate_frontend_binding


_FORWARDED = frozenset({ProtocolNodeType.SCRIPT, ProtocolNodeType.SKILL,
    ProtocolNodeType.MCP, ProtocolNodeType.POLICY, ProtocolNodeType.FRONTEND}) | EXTRA_NODE_TYPES
_INTERNAL = frozenset({ProtocolNodeType.CONDITION, ProtocolNodeType.OUTPUT})
_EXPECTED = {ProtocolNodeType.SCRIPT: BoundScriptOwnerPort,
    ProtocolNodeType.SKILL: MobileSkillOwnerPort, ProtocolNodeType.MCP: MobileMcpOwnerPort,
    ProtocolNodeType.POLICY: PublishedPolicyCompatibilityPort}


def _reject(suffix):
    raise HubRuntimeError("mobile.sequence.activation." + suffix,
        "Sequence activation blocked: " + suffix + ". Construction authority is separate from node dependencies; do not invent an approval or add a SCRIPT to bypass this error.")


def _key(protocol):
    return (protocol.protocol_id, protocol.version,
        sequence_canonical_hash(protocol.model_dump(mode="json")))


def _ref(node):
    return node.interface_ref.ref_id if node.interface_ref is not None else None


_FROZEN_GRAPH = "android_sequence_frozen_graph_v1"


class _ActivationInvocationJournal:
    """Admission at the existing journal begin, not a second journal or grant."""
    def __init__(self, store, delegate):
        self.store, self.delegate = store, delegate
        self._local = threading.local()

    def __getattr__(self, name):
        return getattr(self.delegate, name)

    @contextmanager
    def bind_admission(self, runtime, protocol, owner_context):
        before = getattr(self._local, "current", None)
        self._local.current = (runtime, protocol, owner_context)
        try:
            yield
        finally:
            self._local.current = before

    def begin(self, pin):
        binding = dict(pin.caller_binding)
        binding.pop(_FROZEN_GRAPH, None)
        current = getattr(self._local, "current", None)
        if current is None:
            # Direct compatibility journal records are not frozen admission evidence.
            return self.delegate.begin(replace(pin, caller_binding=binding))
        runtime, protocol, context = current
        if (pin.protocol_id, pin.protocol_version) != (protocol.protocol_id, protocol.version):
            _reject("admission_definition_changed")
        with self.store.owner.host.identity.authenticated_operation(), self.store.lock:
            binding.update(self.store.owner.freeze_invocation(runtime, protocol, context, pin))
            self.delegate.begin(replace(pin, caller_binding=binding))


@dataclass(frozen=True, slots=True)
class _ActivationPlan:
    reference: str
    frozen: FrozenSequenceCandidate
    protocol: AbilityProtocol
    bindings: SequenceOwnerBindings
    sandbox_json: str
    extra_bindings_json: str
    store_generation: int
    runtime_generation: int
    governance_revision: int
    issued_at: float


class MobileSequenceActivationManifest:
    """Version-aware facade; no source discovery or source-derived test trust."""
    def __init__(self, store, original_manifest):
        self.store, self.original_manifest = store, original_manifest

    def resolve(self, protocol, node):
        with self.store.lock:
            key = _key(protocol)
            if key not in self.store.protocols or (key in self.store.reference_retired_keys
                    and key not in getattr(self.store.reference_frozen_dispatch, "keys", ())):
                return None
            request = ProtocolNodeDispatchRequest(protocol=protocol, node=node, context={})
            binding = next((item for item in self.store.bindings.scripts if item.pin.matches(request)), None)
            return binding.handler if binding is not None else None

    def summary(self):
        with self.store.lock:
            records = [{"pin": {"protocol_id": item.pin.protocol_id,
                "protocol_version": item.pin.protocol_version, "node_id": item.pin.node_id,
                "definition_hash": item.pin.definition_hash},
                "handler": item.handler.publication_record()}
                for item in self.store.bindings.scripts]
            body = {"original_manifest_hash": self.original_manifest.manifest_hash,
                "published_bindings": records}
            return {"profile": "android_existing_trusted_versions_v1",
                "effect_profile": "handler_declared", "authority_class": "protocol_parent_authority",
                "handler_count": len(records), "manifest_hash": sequence_canonical_hash(body),
                "source_hashes": sorted({item.handler.source_sha256 for item in self.store.bindings.scripts})}


class _ActivationStore:
    def __init__(self, host):
        app = host.app
        self.app, self.lock, self.generation = app, threading.RLock(), 0
        self.bindings = app.sequence_owner_bindings
        if type(self.bindings) is not SequenceOwnerBindings:
            _reject("bindings_owner_mismatch")
        self.protocols = {_key(item): item.model_copy(deep=True)
            for item in app.sequence_runtime_protocols.load()}
        self.heads = {key[0]: {"protocol_id": key[0], "version": key[1], "definition_hash": key[2],
            "state": "enabled", "revision": 1} for key in self.protocols}
        self.protocols.update({_key(item): item.model_copy(deep=True) for item in app.sequence_framework_protocols})
        from mobile_sequence import historical_executable_protocols
        self.protocols.update({_key(item): item.model_copy(deep=True) for item in historical_executable_protocols()})
        self.bundled_protocols = frozenset(self.protocols)
        from mobile_sequence import network_search_protocol
        # Retain source pins without publishing a third default ability.
        self.bundled_script_sources = (network_search_protocol(),)
        self.package_hashes = {}
        self.extra_specs = {}
        self.reference_retired_keys = frozenset()
        self.reference_frozen_dispatch = threading.local()
        self.original_manifest = app.sequence_runtime.trusted_script_manifest
        if type(self.original_manifest) is not TrustedScriptManifest:
            _reject("script_manifest_owner_mismatch")
        self.original_ports = dict(app.sequence_runtime.node_dispatcher._owner_ports)
        for kind, expected in _EXPECTED.items():
            if type(self.original_ports.get(kind)) is not expected:
                _reject(kind.value + "_owner_mismatch")
        for kind, name in ((ProtocolNodeType.SCRIPT, "scripts"),
                (ProtocolNodeType.SKILL, "skills"), (ProtocolNodeType.MCP, "mcps")):
            if self.original_ports[kind].bindings != getattr(self.bindings, name):
                _reject(kind.value + "_binding_mismatch")
        self.manifest = MobileSequenceActivationManifest(self, self.original_manifest)
        journal = _ActivationInvocationJournal(self, app.sequence_runtime.invocation_journal)
        app.sequence_runtime.invocation_journal = journal
        # Exactly one physical lease table per kind, across all new versions.
        self.delegates = {
            ProtocolNodeType.SCRIPT: BoundScriptOwnerPort(self.bindings.scripts,
                manifest=self.manifest, invocation_journal=journal, authorize=self.bindings.authorize),
            ProtocolNodeType.SKILL: MobileSkillOwnerPort(self.bindings.skills,
                invocation_journal=journal, authorize=self.bindings.authorize),
            ProtocolNodeType.MCP: MobileMcpOwnerPort(self.bindings.mcps,
                invocation_journal=journal, authorize=self.bindings.authorize),
            ProtocolNodeType.POLICY: PublishedPolicyCompatibilityPort.from_protocols(tuple(self.protocols.values())),
        }
        sandbox = getattr(app, "mobile_sequence_sandbox", None)
        if sandbox is not None:
            sandbox.bind_node_port(self.delegates[ProtocolNodeType.SCRIPT].isolated_delegate)
        additional = extra_owner_ports(host, self)
        additional[ProtocolNodeType.FRONTEND] = MobileSequenceFrontendOwnerPort(host, self)
        self.original_ports.update(additional)
        self.delegates.update(additional)
        self.active_dispatch_leases = {kind: 0 for kind in _FORWARDED}


class MobileSequenceActivationPort:
    """A fixed trusted forwarder, not a replacement tool or authority owner."""
    def __init__(self, store, node_type):
        if type(store) is not _ActivationStore or node_type not in _FORWARDED:
            raise ValueError("invalid Sequence activation port")
        self.store, self.node_type = store, node_type
        self.original_delegate = store.original_ports[node_type]
        self.delegate = store.delegates[node_type]

    def snapshot_binding_status(self):
        """First-party objects for the checkpoint's exact-type/lease checks.

        Synchronous counts never replace the delegate's physical owner leases
        or the checkpoint's real thread/pool joins after a timeout.
        """
        with self.store.lock:
            return {"node_type": self.node_type, "original_delegate": self.original_delegate,
                "delegate": self.delegate, "store": self.store,
                "generation": self.store.generation,
                "active_dispatch_leases": self.store.active_dispatch_leases[self.node_type],
                "manifest": self.store.manifest, "original_manifest": self.store.original_manifest}

    def dispatch(self, request):
        with self.store.owner.host.identity.authenticated_operation(), self.store.lock:
            protocol = self.store.protocols.get(_key(request.protocol))
            declared = (next((item for item in protocol.nodes if item.node_id == request.node.node_id), None)
                if protocol is not None else None)
            if declared != request.node or request.node.node_type != self.node_type:
                return ProtocolNodeDispatchResult(status=ProtocolNodeDispatchStatus.BLOCKED,
                    reason_code="activation_version_not_owned",
                    message="The node is not part of this exact active frozen version.")
            retired = _key(protocol) in self.store.reference_retired_keys
            if retired and not self.store.owner.is_frozen_request(request):
                return ProtocolNodeDispatchResult(status=ProtocolNodeDispatchStatus.BLOCKED,
                    reason_code="protocol_reference_retired",
                    message="The archived graph is retained evidence, not a new execution entry.")
            head = self.store.heads.get(protocol.protocol_id)
            if head is not None and head["state"] != "enabled" and not self.store.owner.is_frozen_request(request):
                return ProtocolNodeDispatchResult(status=ProtocolNodeDispatchStatus.BLOCKED,
                    reason_code="protocol_new_admission_disabled",
                    message="Only an already admitted exact frozen invocation can continue this withdrawn protocol.")
            previous_frozen = getattr(self.store.reference_frozen_dispatch, "keys", ())
            if retired:
                frozen = self.store.owner._frozen_ancestry(request.protocol_invocation_id, protocol, request.owner_context)
                self.store.reference_frozen_dispatch.keys = frozenset((item["protocol_id"], item["version"], item["definition_hash"])
                    for item in frozen["frozen_protocols"])
            self.store.active_dispatch_leases[self.node_type] += 1
        try:
            return self.delegate.dispatch(request)
        finally:
            with self.store.lock:
                if retired:
                    self.store.reference_frozen_dispatch.keys = previous_frozen
                self.store.active_dispatch_leases[self.node_type] -= 1


class MobileSequenceActivationOwner:
    """Actual prepare/commit for existing owners; no fake sandbox producer."""
    def __init__(self, host, store):
        self.host, self.scope, self.store = host, host.scope, store
        store.owner = self
        from mobile_sequence_builtin_migration import BuiltinReferenceMigration
        self.reference_migration = BuiltinReferenceMigration(self)
        self._plans = OrderedDict()
        self._restored = False
        self._restoration_rejections = {}
        self.restoration_component = MobileSequencePublicationRestoration(self)

    def _bundled(self, protocol_id):
        return any(key[0] == protocol_id for key in self.store.bundled_protocols)

    @staticmethod
    def _head_key(head):
        return (head["protocol_id"], head["version"], head["definition_hash"])

    def lifecycle(self, *, protocol_id=None, limit=24, offset=0):
        if (type(limit) is not int or not 1 <= limit <= 64 or type(offset) is not int or not 0 <= offset <= 1000000
                or protocol_id is not None and (not isinstance(protocol_id, str) or not 1 <= len(protocol_id) <= 256)):
            _reject("lifecycle_request_invalid")
        with self.store.lock:
            heads = sorted((head for head in self.store.heads.values()
                if protocol_id is None or head["protocol_id"] == protocol_id), key=lambda head: head["protocol_id"])
            registered = {item.protocol_id: item for item in self.host.app.sequence_protocols.list_protocols()}
            items = []
            for head in heads[offset:offset + limit]:
                definition = self.store.protocols.get(self._head_key(head))
                items.append({**head, "protocol_name": definition.protocol_name if definition else head["protocol_id"],
                    "standard": self._bundled(head["protocol_id"]), "manageable": not self._bundled(head["protocol_id"]),
                    "registered": definition is not None and registered.get(head["protocol_id"]) == definition,
                    "definition_available": definition is not None,
                    "version_count": sum(key[0] == head["protocol_id"] for key in self.store.protocols),
                    "unavailable_reason": self._restoration_rejections.get((head["protocol_id"], head["version"]))
                        if definition is None else None,
                    "history_preserved": True})
            return {"items": items, "total": len(heads), "offset": offset,
                "next_offset": offset + len(items) if offset + len(items) < len(heads) else None,
                "protocol_generation": self.host.app.sequence_protocols.generation}

    def check_lifecycle_change(self, operation, *, protocol_id, expected_revision, enabled=None):
        with self.store.lock:
            if (operation not in {"set_enabled", "remove"} or not isinstance(protocol_id, str)
                    or type(expected_revision) is not int or expected_revision < 1
                    or operation == "set_enabled" and type(enabled) is not bool
                    or operation == "remove" and enabled is not None):
                _reject("lifecycle_request_invalid")
            if self._bundled(protocol_id):
                _reject("standard_protocol_protected")
            head = self.store.heads.get(protocol_id)
            if head is None or self._head_key(head) not in self.store.protocols:
                _reject("lifecycle_publication_unavailable")
            if head["revision"] != expected_revision:
                _reject("lifecycle_revision_conflict")
            return dict(head)

    def _sync_catalog(self, head):
        provider = self.host.app.sequence_runtime_protocols
        if type(provider) is not RuntimeAbilityProtocolProvider:
            _reject("protocol_provider_replaced")
        with provider._lock:
            current = next((item for item in provider.load() if item.protocol_id == head["protocol_id"]), None)
            target = self.store.protocols.get(self._head_key(head)) if head["state"] == "enabled" else None
            if head["state"] == "enabled" and target is None:
                _reject("lifecycle_publication_unavailable")
            actual = next((item for item in self.host.app.sequence_protocols.list_protocols()
                if item.protocol_id == head["protocol_id"]), None)
            if current == target and actual == target:
                return self.host.app.sequence_protocols.generation
            if current != target and current is not None:
                if _key(current) not in self.store.protocols:
                    _reject("current_version_not_owned")
                provider.unregister(head["protocol_id"])
            if current != target and target is not None:
                provider.register(target)
            generation = self.host.app.sequence_protocols.reload()
            actual = next((item for item in self.host.app.sequence_protocols.list_protocols()
                if item.protocol_id == head["protocol_id"]), None)
            if actual != target:
                _reject("registry_readback_changed")
            return generation

    def change_lifecycle(self, operation, *, protocol_id, expected_revision, authority, assert_authority, enabled=None):
        with self.host.identity.authenticated_operation(), self.store.lock:
            assert_authority()
            self.host.governance.authorize(self.scope, action="mobile.sequence.lifecycle.write")
            if self.host.scope != self.scope or self.host.app.runtime.lifecycle_status.value != "running":
                _reject("lifecycle_scope_revoked")
            old = self.check_lifecycle_change(operation, protocol_id=protocol_id,
                expected_revision=expected_revision, enabled=enabled)
            state = "removed" if operation == "remove" else "enabled" if enabled else "disabled"
            head = {**old, "state": state, "revision": old["revision"] + 1}
            provider = self._provider()
            with provider._database() as db:
                changed = db.execute("UPDATE sequence_activation_heads SET state=?,revision=revision+1,authority_json=? "
                    "WHERE protocol_id=? AND version=? AND definition_hash=? AND revision=? AND state=?",
                    (state, json.dumps(authority, ensure_ascii=False), protocol_id, old["version"],
                     old["definition_hash"], expected_revision, old["state"])).rowcount
                if changed != 1:
                    _reject("lifecycle_revision_conflict")
                native_operation_id = provider._record_lifecycle_commit(db, operation, authority, old, head)
            # Persist CAS before touching the callable catalog. Admission uses the
            # same lock and truth even if a later physical catalog readback fails.
            self.store.heads[protocol_id] = head
            self.store.generation += 1
            try:
                generation = self._sync_catalog(head)
                assert_authority()
                if native_operation_id is not None:
                    provider._settle_native_lifecycle(native_operation_id, "completed")
                return {**head, "registry_generation": generation, "history_preserved": True,
                    "inflight_policy": "continue_frozen", "new_calls_allowed": state == "enabled"}
            except Exception:
                if native_operation_id is not None:
                    try:
                        provider._settle_native_lifecycle(native_operation_id, "uncertain")
                    except Exception:
                        pass
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "The lifecycle head changed but catalog completion is unknown; read lifecycle before any new decision.",
                    details={"error_code": "mobile.sequence.activation.lifecycle_commit_uncertain"}) from None

    def _frozen_targets(self, protocol):
        targets, visited = [], {}

        def collect(definition, depth):
            key = _key(definition)
            if depth >= 8 or key in visited and visited[key] <= depth:
                return
            if key not in visited:
                targets.append({"protocol_id": key[0], "version": key[1], "definition_hash": key[2],
                    "package_hash": self.store.package_hashes.get(key)})
            visited[key] = depth
            for node in definition.nodes:
                if node.node_type != ProtocolNodeType.PROTOCOL:
                    continue
                spec = self.store.extra_specs.get((key, node.node_id))
                child_key = (spec["protocol_id"], spec["version"], spec["definition_hash"]) if spec else None
                child = self.store.protocols.get(child_key)
                head = self.store.heads.get(spec["protocol_id"]) if spec else None
                retained_guide = False
                if child is not None and head is None and child_key in self.store.bundled_protocols:
                    from mobile_sequence_framework_assets import RETAINED_GUIDE_IDS, STANDARD_GUIDE_IDS, _guidance
                    # Retiring a read-only guide removes discovery, not an
                    # already published graph's exact immutable dependency.
                    retained_guide = (child.protocol_id in RETAINED_GUIDE_IDS - STANDARD_GUIDE_IDS
                        and _guidance(child))
                if child is not None and (retained_guide or head is not None and head["state"] == "enabled"):
                    collect(child, depth + 1)

        collect(protocol, 0)
        return targets

    def _live_invocation(self, invocation_id, protocol, context):
        from core.beichen_hub.capabilities.provider import ToolExecutionContext
        if not isinstance(context, ToolExecutionContext) or context.current_execution_id is None:
            _reject("frozen_parent_unavailable")
        run = self.host.trusted_run(str(context.run_id), read_only=True)
        if (run.root_event != context.root_event or run.state.status.value not in {"running", "waiting_for_input"}
                or context.runtime_generation != self.host.app.runtime.generation or context.is_cancelled()):
            _reject("frozen_parent_unavailable")
        row = self.host.app.sequence_runtime.invocation_journal.read(invocation_id)
        if row is None or row["status"] != "running" or row["finished_at"] is not None:
            _reject("frozen_parent_unavailable")
        binding = json.loads(row["caller_binding_json"])
        frozen = binding.get(_FROZEN_GRAPH)
        key = _key(protocol)
        if ((row["protocol_id"], row["protocol_version"], row["parent_operation_id"]) != (
                key[0], key[1], str(context.current_execution_id)) or binding.get("run_id") != str(context.run_id)
                or binding.get("invocation_id") != str(context.invocation_id) or not isinstance(frozen, dict)
                or frozen.get("definition_hash") != key[2]
                or frozen.get("package_hash") != self.store.package_hashes.get(key)):
            _reject("frozen_parent_unavailable")
        return row, frozen

    def _frozen_ancestry(self, invocation_id, protocol, context):
        row, frozen = self._live_invocation(invocation_id, protocol, context)
        current, seen = protocol, {invocation_id}
        while frozen.get("parent_protocol_invocation_id") is not None:
            parent_id, node_id = frozen["parent_protocol_invocation_id"], frozen["parent_protocol_node_id"]
            if parent_id in seen or len(seen) >= 8:
                _reject("frozen_parent_unavailable")
            seen.add(parent_id)
            parent_row = self.host.app.sequence_runtime.invocation_journal.read(parent_id)
            if parent_row is None:
                _reject("frozen_parent_unavailable")
            parent_marker = json.loads(parent_row["caller_binding_json"]).get(_FROZEN_GRAPH, {})
            parent_key = (parent_row["protocol_id"], parent_row["protocol_version"], parent_marker.get("definition_hash"))
            parent = self.store.protocols.get(parent_key)
            if parent is None:
                _reject("frozen_parent_unavailable")
            parent_row, parent_marker = self._live_invocation(parent_id, parent, context)
            spec = self.store.extra_specs.get((parent_key, node_id))
            if (parent_row["current_node_id"] != node_id or spec is None
                    or (spec["protocol_id"], spec["version"], spec["definition_hash"]) != _key(current)
                    or spec["package_hash"] != self.store.package_hashes.get(_key(current))
                    or frozen.get("root_protocol_invocation_id") != parent_marker.get("root_protocol_invocation_id")):
                _reject("frozen_parent_unavailable")
            current, frozen, row = parent, parent_marker, parent_row
        if frozen.get("root_protocol_invocation_id") != row["invocation_id"]:
            _reject("frozen_parent_unavailable")
        return frozen

    def freeze_invocation(self, runtime, protocol, context, pin):
        key = _key(protocol)
        request = getattr(runtime, "_nested_parent_request", None)
        if request is None:
            if key in self.store.reference_retired_keys:
                _reject("protocol_reference_retired")
            head = self.store.heads.get(protocol.protocol_id)
            if head is not None and (head["state"] != "enabled" or self._head_key(head) != key):
                _reject("protocol_new_admission_disabled")
            if self.host.app.sequence_protocols.get(protocol.protocol_id) != protocol:
                _reject("admission_definition_changed")
            disclosure = getattr(runtime, "android_disclosure_owner", None)
            if disclosure is not None:
                disclosure.assert_admission(protocol, context)
            root_id, targets = pin.invocation_id, self._frozen_targets(protocol)
        else:
            if (request.owner_context is not context or request.node.node_type != ProtocolNodeType.PROTOCOL
                    or request.protocol_invocation_id is None):
                _reject("frozen_parent_unavailable")
            parent_row, _ = self._live_invocation(request.protocol_invocation_id, request.protocol, context)
            spec = self.store.extra_specs.get((_key(request.protocol), request.node.node_id))
            if (parent_row["current_node_id"] != request.node.node_id or spec is None
                    or (spec["protocol_id"], spec["version"], spec["definition_hash"]) != key
                    or spec["package_hash"] != self.store.package_hashes.get(key)):
                _reject("frozen_parent_unavailable")
            parent = self._frozen_ancestry(request.protocol_invocation_id, request.protocol, context)
            targets, root_id = parent["frozen_protocols"], parent["root_protocol_invocation_id"]
            exact = {"protocol_id": key[0], "version": key[1], "definition_hash": key[2],
                "package_hash": self.store.package_hashes.get(key)}
            if exact not in targets:
                _reject("protocol_new_admission_disabled")
        binding = {"run_id": str(context.run_id), "invocation_id": str(context.invocation_id)} if context is not None else {}
        return {**binding, _FROZEN_GRAPH: {"definition_hash": key[2], "package_hash": self.store.package_hashes.get(key),
            "frozen_protocols": targets, "root_protocol_invocation_id": root_id,
            "parent_protocol_invocation_id": request.protocol_invocation_id if request is not None else None,
            "parent_protocol_node_id": request.node.node_id if request is not None else None}}

    def is_frozen_request(self, request):
        try:
            row, _ = self._live_invocation(request.protocol_invocation_id, request.protocol, request.owner_context)
            self._frozen_ancestry(request.protocol_invocation_id, request.protocol, request.owner_context)
            return row["current_node_id"] == request.node.node_id
        except Exception:
            return False

    def _provider(self):
        provider = getattr(self.host.app, "mobile_sequence_authoring", None)
        if type(provider) is not MobileSequenceAuthoringProvider or provider.host is not self.host:
            _reject("authoring_owner_mismatch")
        return provider

    def _current(self, frozen, *, plan=None):
        if type(frozen) is not FrozenSequenceCandidate or self.host.scope != self.scope:
            _reject("scope_mismatch")
        self.host.governance.authorize(self.scope, action="mobile.sequence.activation")
        app = self.host.app
        if app.runtime.lifecycle_status.value != "running":
            _reject("runtime_unavailable")
        if self._provider()._generations() != (frozen.protocol_generation,
                frozen.interface_generation, frozen.tool_generation):
            _reject("dependencies_changed")
        if plan is not None and (app.runtime.generation != plan.runtime_generation
                or self.host.governance.status()["governance_revision"] != plan.governance_revision
                or self.store.generation != plan.store_generation
                or time.monotonic() - plan.issued_at > 90):
            _reject("plan_revoked")
        if app.sequence_runtime.trusted_script_manifest is not self.store.manifest:
            _reject("manifest_replaced")
        for kind in _FORWARDED:
            port = app.sequence_runtime.node_dispatcher._owner_ports.get(kind)
            if type(port) is not MobileSequenceActivationPort or port.store is not self.store:
                _reject("dispatcher_replaced")

    def _bindings(self, protocol, frozen, *, restoring=False):
        app, source = self.host.app, self.store.bindings
        skills, mcps, scripts = [], [], []
        for node in protocol.nodes:
            kind = node.node_type
            if kind in _INTERNAL or kind == ProtocolNodeType.POLICY:
                continue
            if kind in EXTRA_NODE_TYPES or kind == ProtocolNodeType.FRONTEND:
                continue
            if kind == ProtocolNodeType.TOOL:
                port = app.sequence_runtime.node_dispatcher._owner_ports.get(kind)
                if type(port) is not CapabilityExecutorNodePort or port.executor is not app.capability_executor:
                    _reject("tool_owner_unavailable")
                if restoring:
                    mode = app.persona_store.resolve_work_mode("native-sequence")
                    tools = app.capability_registry.snapshot(mode, ControlMode.PROJECT).capabilities
                    if _ref(node) not in {item.capability_id for item in tools if item.enabled}:
                        _reject("restored_tool_owner_unavailable")
                else:
                    provider = self._provider()
                    proof = provider._freezes[frozen.freeze_ref]
                    # The original static check already proved the exact real
                    # tool against this unchanged tool generation.
                    if proof.frozen != frozen:
                        _reject("frozen_tool_proof_changed")
                continue
            if kind in {ProtocolNodeType.SKILL, ProtocolNodeType.MCP}:
                candidates = [item for item in getattr(source, "skills" if kind == ProtocolNodeType.SKILL else "mcps")
                    if item.spec.pin.interface_ref_id == _ref(node)]
                if not candidates or source.authorize is None:
                    _reject(kind.value + "_owner_unavailable")
                original = candidates[0]
                comparable = lambda item: (item.spec.card_json, item.spec.argument_bindings_json,
                    item.spec.owner_id, item.spec.permission_scope, item.spec.timeout_seconds,
                    item.spec.max_result_bytes, id(item.service),
                    item.definition if kind == ProtocolNodeType.SKILL else (item.server_id, item.tool_name, item.output_keys))
                if any(comparable(item) != comparable(original) for item in candidates):
                    _reject(kind.value + "_owner_ambiguous")
                method = "execute" if kind == ProtocolNodeType.SKILL else "call_tool"
                if original.service is None or not callable(getattr(original.service, method, None)):
                    _reject(kind.value + "_service_unavailable")
                if app.sequence_interfaces.get(node.interface_ref) != original.spec.card():
                    _reject(kind.value + "_interface_changed")
                spec = replace(original.spec, pin=TrustedNodePin.from_protocol(protocol, node.node_id))
                (skills if kind == ProtocolNodeType.SKILL else mcps).append(replace(original, spec=spec))
                continue
            if kind == ProtocolNodeType.SCRIPT:
                from mobile_sequence_sandbox import SCRIPT_REF, isolated_script_binding
                if _ref(node) == SCRIPT_REF:
                    try:
                        scripts.append(isolated_script_binding(self.host, protocol, node, frozen))
                    except Exception as error:
                        raise HubRuntimeError("mobile.sequence.activation.isolated_script_owner_binding_unavailable",
                            "Isolated SCRIPT binding failed: " + str(getattr(error, "code", type(error).__name__))) from error
                    continue
                candidates = [item for item in source.scripts if item.pin.interface_ref_id == _ref(node)]
                if not candidates:
                    _reject("new_script_owner_unavailable")
                original = candidates[0]
                signature = lambda item: (item.handler.source_path, item.handler.source_sha256,
                    item.handler.module_name, item.handler.entrypoint, item.handler.profile,
                    item.handler.effect_profile, item.handler.authority_class)
                if any(signature(item) != signature(original) for item in candidates):
                    _reject("script_owner_ambiguous")
                if hashlib.sha256(original.handler.source_path.read_bytes()).hexdigest() != original.handler.source_sha256:
                    _reject("trusted_script_source_changed")
                declared = next((item for item in frozen.files if item.path == _ref(node)), None)
                if declared is not None and hashlib.sha256(declared.content.encode("utf-8")).hexdigest() != original.handler.source_sha256:
                    _reject("candidate_script_not_trusted_source")
                source_id = original.context_source_node_id
                if source_id is not None:
                    original_protocol = None
                    for source_protocol in (*self.store.protocols.values(), *self.store.bundled_script_sources):
                        script_node = next((item for item in source_protocol.nodes
                            if item.node_id == original.pin.node_id), None)
                        if script_node is not None and original.pin.matches(ProtocolNodeDispatchRequest(
                                protocol=source_protocol, node=script_node, context={})):
                            original_protocol = source_protocol
                            break
                    source_node = next((item for item in original_protocol.nodes if item.node_id == source_id), None) if original_protocol else None
                    choices = [item for item in protocol.nodes if source_node is not None
                        and item.node_type == source_node.node_type and item.interface_ref == source_node.interface_ref]
                    if len(choices) != 1:
                        _reject("script_source_binding_unavailable")
                    source_id = choices[0].node_id
                handler = replace(original.handler, protocol_id=protocol.protocol_id,
                    node_id=node.node_id, interface_ref_id=_ref(node))
                scripts.append(PublishedScriptBinding(TrustedNodePin.from_protocol(protocol, node.node_id), handler, source_id))
                continue
            # Keep the original eleven-type schema. An uninstalled owner is a
            # real missing execution dependency, not a declaration-only pass.
            _reject(kind.value + "_owner_unavailable")
        return SequenceOwnerBindings(tuple(skills), tuple(mcps), tuple(scripts), source.authorize)

    def _extra_bindings(self, protocol, *, restored_specs=None):
        values = {}
        for node in protocol.nodes:
            if node.node_type not in EXTRA_NODE_TYPES and node.node_type != ProtocolNodeType.FRONTEND:
                continue
            try:
                validate = validate_frontend_binding if node.node_type == ProtocolNodeType.FRONTEND else validate_extra_binding
                arguments = {}
                if node.node_type == ProtocolNodeType.PROTOCOL and restored_specs is not None:
                    spec = restored_specs.get(node.node_id)
                    if not isinstance(spec, dict):
                        _reject("restored_execution_binding_changed")
                    arguments["restored_protocol_key"] = (spec.get("protocol_id"),
                        spec.get("version"), spec.get("definition_hash"))
                values[node.node_id] = validate(self.host, self.store, protocol, node, **arguments)
            except Exception as error:
                raise HubRuntimeError("mobile.sequence.activation." + node.node_type.value + "_owner_binding_unavailable",
                    "Node " + node.node_id + " binding invalid: " + str(error)[:512]) from error
        return values

    def _activation_specs(self, protocol, bindings, *, restored_specs=None):
        from mobile_sequence_sandbox import PublishedIsolatedScriptBinding
        values = self._extra_bindings(protocol, restored_specs=restored_specs)
        for binding in bindings.scripts:
            if type(binding) is PublishedIsolatedScriptBinding:
                values[binding.pin.node_id] = binding.publication_spec()
        return values

    def prepare(self, frozen, *, sandbox_receipt):
        with self.host.identity.authenticated_operation(), self.store.lock:
            self._current(frozen)
            provider = self._provider()
            if provider._freeze(frozen.freeze_ref).frozen != frozen:
                _reject("freeze_changed")
            ref = provider._sandbox_receipts.get(frozen.freeze_ref)
            if ref is None or provider.sandbox_owner is None:
                _reject("verified_sandbox_required")
            verified = provider.sandbox_owner.verify(ref, frozen)
            if verified != sandbox_receipt:
                _reject("sandbox_owner_mismatch")
            protocol = AbilityProtocol.model_validate_json(frozen.protocol_json)
            if self._bundled(protocol.protocol_id):
                _reject("standard_protocol_protected")
            bindings = self._bindings(protocol, frozen)
            extra = self._activation_specs(protocol, bindings)
            if _key(protocol) in self.store.protocols:
                _reject("version_already_active")
            while len(self._plans) >= 32:
                self._plans.popitem(last=False)
            plan = _ActivationPlan("android-sequence-activation-" + uuid4().hex, frozen, protocol,
                bindings, json.dumps(verified, ensure_ascii=False, sort_keys=True),
                json.dumps(extra, ensure_ascii=False, sort_keys=True), self.store.generation,
                self.host.app.runtime.generation, self.host.governance.status()["governance_revision"], time.monotonic())
            self._plans[plan.reference] = plan
            return plan

    def _publication(self, plan):
        provider, frozen = self._provider(), plan.frozen
        directory, protocol, package, candidate = provider._candidate(frozen.candidate_id)
        if (protocol != plan.protocol or package.package_hash != frozen.package_hash
                or candidate["candidate_manifest_hash"] != frozen.candidate_manifest_hash):
            _reject("published_material_changed")
        if not (directory / "published_manifest.json").is_file():
            _reject("genuine_publication_required")
        _validate_published_package(directory, protocol)
        publication = json.loads((directory / "published_manifest.json").read_text(encoding="utf-8"))
        with provider._database() as db:
            row = db.execute("SELECT p.*,o.workspace_id,o.person_id,o.auth_session_id,o.auth_generation,"
                "o.operation,o.status AS operation_status,o.approval_json FROM sequence_authoring_publications p "
                "JOIN sequence_authoring_operations o USING(execution_id) WHERE p.protocol_id=? AND p.version=?",
                (frozen.protocol_id, frozen.version)).fetchone()
        if (row is None or row["status"] != "pending" or row["operation_status"] != "pending"
                or row["operation"] != "publish_candidate" or row["candidate_id"] != frozen.candidate_id
                or row["package_hash"] != frozen.package_hash or row["approval_ref"] != publication["approval_ref"]
                or json.loads(row["frozen_json"]) != frozen.material_payload()
                or json.loads(row["sandbox_receipt_json"]) != json.loads(plan.sandbox_json)
                or publication["sandbox_check_receipt"] != json.loads(plan.sandbox_json)
                or (row["workspace_id"], row["person_id"], row["auth_session_id"], row["auth_generation"])
                != (self.scope.workspace_id, self.scope.person_id, self.scope.auth_session_id, self.scope.auth_generation)):
            _reject("genuine_publication_required")
        proof = json.loads(row["approval_json"])
        state = self.host.governance.status()
        if (proof.get("frozen_package_hash") != frozen.package_hash or proof.get("frozen_version") != frozen.version
                or proof.get("governance_revision") != state["governance_revision"]
                or proof.get("runtime_generation") != self.host.app.runtime.generation
                or proof.get("device_id") != self.host.identity.status().get("device_id")):
            _reject("publication_authority_changed")
        run = self.host.trusted_run(proof["run_id"], read_only=True)
        if (run.state.status.value != "running" or str(run.root_event.event_id) != proof.get("root_event_id")
                or str(run.trigger_event.event_id) != proof.get("trigger_event_id")):
            _reject("publication_run_changed")
        return protocol

    def _register_current(self, protocol):
        provider = self.host.app.sequence_runtime_protocols
        if type(provider) is not RuntimeAbilityProtocolProvider:
            _reject("protocol_provider_replaced")
        # The original catalog owns one current definition per stable ID.
        # Published packages and in-flight immutable version pins stay intact.
        with provider._lock:
            current = next((item for item in provider.load()
                if item.protocol_id == protocol.protocol_id), None)
            if current is not None:
                if current.version == protocol.version or _key(current) not in self.store.protocols:
                    _reject("current_version_not_owned")
                provider.unregister(protocol.protocol_id)
            provider.register(protocol)
            generation = self.host.app.sequence_protocols.reload()
            if self.host.app.sequence_protocols.get(protocol.protocol_id) != protocol:
                _reject("registry_readback_changed")
            return generation

    def _restored_extra_bindings(self, frozen):
        with self._provider()._database() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                    "name='sequence_activation_owner_bindings'").fetchone() is None:
                return None
            row = db.execute("SELECT package_hash,bindings_json FROM sequence_activation_owner_bindings "
                "WHERE protocol_id=? AND version=?", (frozen.protocol_id, frozen.version)).fetchone()
        if row is None:
            return None
        if row["package_hash"] != frozen.package_hash:
            _reject("restored_execution_binding_changed")
        result = json.loads(row["bindings_json"])
        if not isinstance(result, dict):
            _reject("restored_execution_binding_changed")
        return result

    def _stored_extra_bindings(self, frozen, extra, *, restoring=False):
        with self._provider()._database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS sequence_activation_owner_bindings ("
                "protocol_id TEXT NOT NULL, version TEXT NOT NULL, package_hash TEXT NOT NULL, "
                "bindings_json TEXT NOT NULL, PRIMARY KEY(protocol_id,version))")
            row = db.execute("SELECT package_hash,bindings_json FROM sequence_activation_owner_bindings "
                "WHERE protocol_id=? AND version=?", (frozen.protocol_id, frozen.version)).fetchone()
            if restoring:
                # Pre-adapter inert versions need no new owner bindings. Extra nodes must never
                # silently bind a newer memory schema or different child release after restart.
                if row is None and not extra:
                    return
                if row is None or row["package_hash"] != frozen.package_hash or json.loads(row["bindings_json"]) != extra:
                    _reject("restored_execution_binding_changed")
            else:
                if row is not None:
                    _reject("execution_binding_already_reserved")
                db.execute("INSERT INTO sequence_activation_owner_bindings VALUES (?,?,?,?)",
                    (frozen.protocol_id, frozen.version, frozen.package_hash,
                     json.dumps(extra, ensure_ascii=False, sort_keys=True)))

    def _extend_owner_bindings(self, bindings):
        combined = replace(self.store.bindings,
            skills=(*self.store.bindings.skills, *bindings.skills),
            mcps=(*self.store.bindings.mcps, *bindings.mcps),
            scripts=(*self.store.bindings.scripts, *bindings.scripts))
        self.store.bindings = combined
        for kind, name in ((ProtocolNodeType.SCRIPT, "scripts"),
                (ProtocolNodeType.SKILL, "skills"), (ProtocolNodeType.MCP, "mcps")):
            self.store.delegates[kind].bindings = getattr(combined, name)
        self.host.app.sequence_owner_bindings = combined

    def _retain_active_material(self, protocol, package_hash, extra):
        self.store.protocols[_key(protocol)] = protocol.model_copy(deep=True)
        self.store.package_hashes[_key(protocol)] = package_hash
        self.store.extra_specs.update({(_key(protocol), node_id): spec for node_id, spec in extra.items()})
        policy = PublishedPolicyCompatibilityPort.from_protocols(tuple(self.store.protocols.values()))
        self.store.delegates[ProtocolNodeType.POLICY]._allowed_nodes = policy._allowed_nodes

    def _install_material(self, protocol, bindings, package_hash, extra):
        self._extend_owner_bindings(bindings)
        self._retain_active_material(protocol, package_hash, extra)
        self.store.generation += 1

    def _activate(self, protocol, bindings, frozen, extra, *, restoring=False):
        self._stored_extra_bindings(frozen, extra, restoring=restoring)
        self._extend_owner_bindings(bindings)
        generation = self.host.app.sequence_protocols.generation if restoring else self._register_current(protocol)
        self._retain_active_material(protocol, frozen.package_hash, extra)
        if not restoring:
            key = _key(protocol)
            try:
                with self._provider()._database() as db:
                    row = db.execute("SELECT revision FROM sequence_activation_heads WHERE protocol_id=?",
                        (protocol.protocol_id,)).fetchone()
                    revision = row["revision"] + 1 if row is not None else 1
                    db.execute("INSERT INTO sequence_activation_heads VALUES (?,?,?,?,?,?) "
                        "ON CONFLICT(protocol_id) DO UPDATE SET version=excluded.version,definition_hash=excluded.definition_hash,"
                        "state=excluded.state,revision=excluded.revision,authority_json=excluded.authority_json",
                        (key[0], key[1], key[2], "enabled", revision,
                         json.dumps({"authority": "original_publication", "candidate_id": frozen.candidate_id})))
                self.store.heads[key[0]] = {"protocol_id": key[0], "version": key[1], "definition_hash": key[2],
                    "state": "enabled", "revision": revision}
            except Exception:
                self.store.heads[key[0]] = {"protocol_id": key[0], "version": key[1], "definition_hash": key[2],
                    "state": "disabled", "revision": 1}
                raise
        self.store.generation += 1
        return generation

    def _restore_heads(self, rejected):
        source_keys = self.reference_migration.sources if self.reference_migration.active else self.store.protocols
        latest = {key[0]: key for key in source_keys if not self._bundled(key[0])}
        with self._provider()._database() as db:
            # Old completed publications had no lifecycle head. Only verified,
            # restored material can adopt the former enabled-current behavior.
            for key in latest.values():
                db.execute("INSERT OR IGNORE INTO sequence_activation_heads VALUES (?,?,?,?,?,?)",
                    (key[0], key[1], key[2], "enabled", 1,
                     json.dumps({"authority": "legacy_verified_publication"})))
            rows = db.execute("SELECT protocol_id,version,definition_hash,state,revision FROM sequence_activation_heads").fetchall()
        valid_heads = []
        for row in rows:
            head = dict(row)
            if self._bundled(head["protocol_id"]):
                rejected.append({"protocol_id": head["protocol_id"], "version": head["version"],
                    "reason": "mobile.sequence.activation.standard_protocol_protected"})
                continue
            self.store.heads[head["protocol_id"]] = head
            try:
                if head["state"] not in {"enabled", "disabled", "removed"} or type(head["revision"]) is not int or head["revision"] < 1:
                    _reject("restored_head_invalid")
                valid_heads.append(head["protocol_id"])
            except Exception as error:
                if not any(item["protocol_id"] == head["protocol_id"] and item["version"] == head["version"] for item in rejected):
                    rejected.append({"protocol_id": head["protocol_id"], "version": head["version"],
                        "reason": error.code if isinstance(error, HubRuntimeError) else "mobile.sequence.activation.restored_head_invalid"})
        self.reference_migration.finish()
        for identifier in valid_heads:
            head = self.store.heads[identifier]
            if identifier in self.reference_migration.blocked_protocol_ids:
                rejected.append({"protocol_id": identifier, "version": head["version"],
                    "reason": "mobile.sequence.builtin_reference_migration.current_head_blocked"})
                continue
            try:
                self._sync_catalog(head)
            except Exception as error:
                if not any(item["protocol_id"] == identifier and item["version"] == head["version"] for item in rejected):
                    rejected.append({"protocol_id": identifier, "version": head["version"],
                        "reason": getattr(error, "code", "mobile.sequence.activation.restored_head_invalid")})

    def current_builtin_reference_inventory(self):
        with self.store.lock:
            return self.reference_migration.inventory()

    def _restored_material(self, row):
        provider = self._provider()
        body = json.loads(row["frozen_json"])
        protocol = AbilityProtocol.model_validate(body["definition"])
        frozen = FrozenSequenceCandidate(body["freeze_ref"], body["candidate_id"],
            body["protocol_id"], body["version"], protocol.model_dump_json(),
            body["package_hash"], body["candidate_manifest_hash"],
            body["protocol_generation"], body["interface_generation"], body["tool_generation"],
            tuple(FrozenSequenceMaterial(**item) for item in body["files"]))
        if body != frozen.material_payload():
            _reject("restored_frozen_material_changed")
        directory, current, package, candidate = provider._candidate(row["candidate_id"])
        if (current != protocol or protocol.protocol_id != frozen.protocol_id or protocol.version != frozen.version
                or row["protocol_id"] != protocol.protocol_id or row["version"] != protocol.version
                or frozen.candidate_id != row["candidate_id"] or package.package_hash != row["package_hash"]
                or package.package_hash != frozen.package_hash
                or candidate["candidate_manifest_hash"] != frozen.candidate_manifest_hash
                or [{"path": item.path, "content": item.content} for item in package.files] != body["files"]):
            _reject("restored_frozen_material_changed")
        _validate_published_package(directory, protocol)
        manifest = json.loads((directory / "published_manifest.json").read_text(encoding="utf-8"))
        proof, result = json.loads(row["approval_json"]), json.loads(row["result_json"])
        if (row["operation"] != "publish_candidate" or row["operation_status"] != "completed"
                or row["status"] != "completed"
                or (row["workspace_id"], row["person_id"]) != (self.scope.workspace_id, self.scope.person_id)
                or proof.get("workspace_id") != self.scope.workspace_id or proof.get("person_id") != self.scope.person_id
                or proof.get("auth_session_id") != row["auth_session_id"] or proof.get("auth_generation") != row["auth_generation"]
                or proof.get("execution_id") != row["execution_id"]
                or proof.get("device_id") != self.host.identity.status().get("device_id")
                or proof.get("frozen_package_hash") != frozen.package_hash or proof.get("frozen_version") != frozen.version
                or proof.get("arguments_hash") != canonical_json_hash({"freeze_ref": frozen.freeze_ref})
                or not isinstance(row["approval_ref"], str)
                or re.fullmatch(r"android-sequence-approved-[0-9a-f]{32}", row["approval_ref"]) is None
                or row["approval_ref"] != manifest["approval_ref"]
                or json.loads(row["static_receipt_json"]) != manifest["static_check_receipt"]
                or json.loads(row["sandbox_receipt_json"]) != manifest["sandbox_check_receipt"]
                or not isinstance(result, dict) or result.get("publication_state") != "published"
                or result.get("activation") != "active" or result.get("protocol_id") != protocol.protocol_id
                or result.get("version") != protocol.version or result.get("candidate_id") != frozen.candidate_id):
            _reject("restored_publication_not_owned")
        if proof.get("authority") == "authenticated_beichen_run":
            run = self.host.app.runtime_state.run_repository.get(proof.get("run_id"))
            source = run.root_event.source.metadata.get("beichen_trusted_host_scope") if run is not None else None
            if (proof.get("confirmation_grant") is not None or type(proof.get("beichen_core_enabled")) is not bool
                    or run is None or str(run.root_event.event_id) != proof.get("root_event_id")
                    or not isinstance(source, dict) or source.get("workspace_id") != proof.get("workspace_id")
                    or source.get("owner_id") != proof.get("person_id")
                    or source.get("desktop_worker_generation") != proof.get("auth_generation")
                    or source.get("desktop_session_id") != run.root_event.session.session_id):
                _reject("restored_approval_invalid")
        elif proof.get("authority") == "beichen_core":
            if proof.get("beichen_core_enabled") is not True or proof.get("confirmation_grant") is not None:
                _reject("restored_approval_invalid")
        elif proof.get("authority") == "authenticated_human_core":
            grant = ConfirmationGrant.model_validate(proof.get("confirmation_grant"))
            if (grant.run_id != proof.get("run_id") or grant.tool_call_id != proof.get("tool_call_id")
                    or grant.capability_id != "beichen.sequence.authoring.publish_candidate"
                    or grant.arguments_hash != proof.get("arguments_hash")
                    or grant.catalog_generation != proof.get("catalog_generation")
                    or grant.catalog_hash != proof.get("catalog_hash")):
                _reject("restored_approval_invalid")
        else:
            _reject("restored_approval_invalid")
        check = NodeReferenceChecker().check_protocol(protocol, _interface_catalog(self.host.app))
        if not check.valid:
            _reject("restored_interface_dependency_unavailable")
        return protocol, frozen

    def restore_completed_publications(self):
        """Load durable definitions once; never restore a task or grant."""
        with self.host.identity.authenticated_operation(), self.store.lock:
            self.host.governance.authorize(self.scope, action="mobile.sequence.activation.restore")
            app = self.host.app
            if self.host.scope != self.scope or app.runtime.lifecycle_status.value not in {"starting", "running"}:
                _reject("restore_lifecycle_mismatch")
            if self._restored:
                _reject("restore_already_attempted")
            self._restored = True
            restored, rejected = [], []
            provider = self._provider()
            with provider._database() as db:
                rows = db.execute("SELECT p.*,o.workspace_id,o.person_id,o.auth_session_id,o.auth_generation,"
                    "o.operation,o.status AS operation_status,o.approval_json,o.result_json "
                    "FROM sequence_authoring_publications p JOIN sequence_authoring_operations o USING(execution_id) "
                    "WHERE p.status='completed' ORDER BY o.created_at,p.rowid").fetchall()
            for row in rows:
                try:
                    protocol, frozen = self._restored_material(row)
                    bindings = self._bindings(protocol, frozen, restoring=True)
                    extra = self._activation_specs(protocol, bindings,
                        restored_specs=self._restored_extra_bindings(frozen))
                    self.host.governance.authorize(self.scope, action="mobile.sequence.activation.restore")
                    if _key(protocol) in self.store.protocols:
                        _reject("restored_version_already_active")
                    self._activate(protocol, bindings, frozen, extra, restoring=True)
                    self.reference_migration.add_source(protocol, frozen)
                    restored.append({"protocol_id": protocol.protocol_id, "version": protocol.version})
                except Exception as error:
                    rejected.append({"protocol_id": row["protocol_id"], "version": row["version"],
                        "reason": error.code if isinstance(error, HubRuntimeError) else "mobile.sequence.activation.restored_record_invalid"})
            self._restore_heads(rejected)
            inventory = self.current_builtin_reference_inventory()
            self.reference_migration.result["remaining_active_old_builtin_refs"] = inventory["remaining_active_old_builtin_refs"]
            self._restoration_rejections = {(item["protocol_id"], item["version"]): item["reason"]
                for item in rejected}
            self.host.governance.authorize(self.scope, action="mobile.sequence.activation.restore")
            return {"restored": restored, "rejected": rejected, "resumed_tasks": False,
                "restored_grants": False, "builtin_reference_migration": self.reference_migration.result}

    def commit(self, plan, frozen):
        with self.host.identity.authenticated_operation(), self.store.lock:
            if type(plan) is not _ActivationPlan or self._plans.pop(plan.reference, None) is not plan or plan.frozen != frozen:
                _reject("owned_plan_required")
            self._current(frozen, plan=plan)
            protocol = self._publication(plan)
            # Repeat readiness without importing a candidate or granting any
            # new authority; publication cannot change an owner's bindings.
            bindings = self._bindings(protocol, frozen)
            extra = self._activation_specs(protocol, bindings)
            if bindings != plan.bindings or json.dumps(extra, ensure_ascii=False, sort_keys=True) != plan.extra_bindings_json:
                _reject("execution_owner_changed")
            # Only the approved graph enters the original provider. A failed
            # reload/readback never adds it to the forwarder's active map.
            generation = self._activate(protocol, bindings, frozen, extra)
            return {"activated": True, "protocol_id": protocol.protocol_id, "version": protocol.version,
                "registry_generation": generation}


class MobileSequencePublicationRestoration:
    component_name = "mobile_sequence_publication_restoration"

    def __init__(self, owner):
        self.owner, self.result = owner, None

    def start(self):
        self.result = self.owner.restore_completed_publications()

    def stop(self):
        pass

    def health(self):
        return {"status": "not_started" if self.result is None else "healthy" if not self.result["rejected"] else "degraded",
            "restored_versions": 0 if self.result is None else len(self.result["restored"]),
            "rejected_versions": 0 if self.result is None else len(self.result["rejected"]),
            "resumed_tasks": False, "restored_grants": False}


def install_mobile_sequence_activation(host):
    """Trusted composition only: call after bind_sequence_executor, before start.

    The authoring provider separately receives this owner; no sandbox owner is
    created here. Add owner.restoration_component immediately after the
    original sequence_runtime in the Hub Runtime's managed components.
    """
    app, runtime = host.app, host.app.sequence_runtime
    if runtime.health()["status"] != "stopped":
        _reject("install_requires_stopped_runtime")
    if getattr(app, "sequence_activation_owner", None) is not None:
        _reject("activation_already_installed")
    store = _ActivationStore(host)
    runtime.frontend_host = host
    dispatcher = runtime.node_dispatcher
    for kind in _FORWARDED:
        dispatcher = dispatcher.with_owner_port(kind, MobileSequenceActivationPort(store, kind))
    runtime.install_node_dispatcher(dispatcher)
    runtime.trusted_script_manifest = store.manifest
    owner = MobileSequenceActivationOwner(host, store)
    app.sequence_activation_owner = owner
    return owner
