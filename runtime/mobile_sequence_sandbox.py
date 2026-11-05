"""Owned Android isolated tests and published Python SCRIPT execution.

Candidate text is data for the supplied native isolated-process port. It is
never imported or executed by this application process. Original authoring
admission, frozen candidates, publication and node operation journaling remain
the owners of authority and lifecycle.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import re
import threading
import time
from uuid import uuid4

from jsonschema import Draft202012Validator

from core.beichen_hub.contracts import (
    ProtocolInterfaceCard, ProtocolInterfaceKind, ProtocolNodeType,
    sequence_canonical_hash,
)
from core.beichen_hub.sequence_protocol import TrustedScriptHandler
from mobile_sequence_authoring import FrozenSequenceCandidate, _safe_path
from mobile_sequence_nodes import OwnerBindingSpec, TrustedNodePin, _OwnedNodePort, _schema


SCRIPT_REF = "android.sequence.isolated_python"
BINDING_KEY = "android_isolated_python_v1"
RUNNER_PROFILE = "signed_apk_v1"
_MAX_REQUEST_BYTES = 4 * 1024 * 1024
_MAX_ENVELOPE_BYTES = 512 * 1024 + 4096
_ENTRYPOINT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")


class MobileSequenceIsolationError(RuntimeError):
    def __init__(self, suffix, *, native_failure=None):
        self.code = "mobile.sequence.isolation." + suffix
        self.native_failure = native_failure
        super().__init__(self.code)


def _reject(suffix):
    raise MobileSequenceIsolationError(suffix)


def isolated_python_interface_card():
    return ProtocolInterfaceCard(kind=ProtocolInterfaceKind.SCRIPT, ref_id=SCRIPT_REF,
        display_name="Android Isolated Python", version="1", source="android_native_sequence_owner",
        permission_scope="sequence.local_data_transform",
        input_schema={"type": "object"}, output_schema={"type": "object"},
        description=("Execute only a published frozen UTF-8 implementation in a fresh Android isolated UID. "
            "Declare android_isolated_python_v1 in node.metadata with source_path, entrypoint, "
            "input_schema and output_schema; use tool_argument_bindings for public input mapping. "
            "Candidate tests/test_*.py use unittest and relative candidate imports. "
            "Source, tests and resources must pass the original save/validate/test/approve/publish workflow."),
        metadata={"binding_metadata_key": BINDING_KEY, "runner_profile": RUNNER_PROFILE,
                  "implementation_owner": "android_isolated_process", "host_import": False,
                  "android_permissions": [], "source_mode": "frozen_candidate_utf8_material"})


def _files(frozen):
    if type(frozen) is not FrozenSequenceCandidate:
        _reject("frozen_candidate_required")
    result, seen = [], set()
    for item in frozen.files:
        _safe_path(item.path)
        if item.path in seen or not isinstance(item.content, str):
            _reject("frozen_material_invalid")
        seen.add(item.path)
        item.content.encode("utf-8")
        result.append({"path": item.path, "content": item.content})
    if not result:
        _reject("frozen_material_missing")
    return result


def _json(value, maximum):
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > maximum:
        _reject("material_budget_exceeded")
    return encoded


def _envelope(raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > _MAX_ENVELOPE_BYTES:
        _reject("native_envelope_invalid")
    value = json.loads(raw)
    if (not isinstance(value, dict) or value.get("isolated") is not True
            or value.get("internet_permission") is not False
            or value.get("microphone_permission") is not False
            or value.get("runner_profile") != RUNNER_PROFILE
            or any(type(value.get(key)) is not int or value[key] < 1 for key in ("uid", "pid"))):
        _reject("native_isolation_not_verified")
    if value.get("error_type") is not None:
        error_type = value["error_type"]
        if not isinstance(error_type, str) or not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_.$]{0,191}", error_type):
            _reject("native_error_type_invalid")
        raise MobileSequenceIsolationError("native_execution_failed", native_failure={
            key: value[key] for key in ("isolated", "uid", "pid", "internet_permission",
                "microphone_permission", "runner_profile", "error_type")})
    result = value.get("result")
    if not isinstance(result, dict) or result.get("completed") is not True:
        _reject("native_result_invalid")
    return value


@dataclass(frozen=True, slots=True)
class _TestEvidence:
    frozen: FrozenSequenceCandidate
    material_hash: str
    envelope_json: str
    receipt_json: str
    script_contracts_json: str | None = None


class MobileSequenceSandboxOwner:
    component_name = "mobile_sequence_native_isolation_owner"

    def __init__(self, host, native_port):
        if native_port is None or any(not callable(getattr(native_port, key, None)) for key in ("execute", "cancel")):
            _reject("native_owner_unavailable")
        self.host, self.scope, self.native_port = host, host.scope, native_port
        self._lock = threading.RLock()
        self._changed = threading.Condition(self._lock)
        self._evidence = OrderedDict()
        self._operations = {}
        self._node_ports = []
        self._stopping = False
        self._cleanup_unknown = False

    def bind_node_port(self, port):
        with self._lock:
            if port not in self._node_ports:
                self._node_ports.append(port)

    def start(self):
        self._current()
        with self._lock:
            if self._operations or self._cleanup_unknown:
                _reject("physical_owner_cleanup_unknown")
            for port in self._node_ports:
                port.open_admission()
            self._stopping = False

    def stop(self):
        with self._lock:
            if self._cleanup_unknown:
                _reject("physical_owner_cleanup_unknown")
            self._stopping = True
            ports = tuple(self._node_ports)
            for port in ports:
                port.close_admission()
            operations = tuple(self._operations)
            # Drain uses the admitted native timeout, not a new work budget.
            deadline = max((time.monotonic(), *self._operations.values())) + 3
        for operation in operations:
            try:
                self.native_port.cancel(operation)
            except Exception:
                pass
        with self._changed:
            drained = self._changed.wait_for(lambda: not self._operations,
                                            max(0, deadline - time.monotonic()))
        if not drained or any(not port.wait_for_idle(max(0, deadline - time.monotonic())) for port in ports):
            with self._lock:
                self._cleanup_unknown = True
            _reject("physical_owner_cleanup_unknown")

    def _current(self):
        if self.host.scope != self.scope:
            _reject("scope_changed")
        with self.host.identity.authenticated_operation():
            self.host.identity.authorize(self.scope, action="mobile.sequence.isolation.owner")

    def health(self):
        with self._lock:
            closing = self._stopping
            unknown = self._cleanup_unknown
            operations = len(self._operations)
            ports = tuple(self._node_ports)
        leases = sum(port.health()["active_owner_leases"] for port in ports)
        state = "cleanup_unknown" if unknown else "stopping" if closing and (operations or leases) else "stopped" if closing else "installed"
        return {"state": state, "status": "degraded" if unknown or state == "stopping" else "stopped" if closing else "healthy",
                "active_native_leases": operations,
                "active_script_owner_leases": leases,
                "runner_profile": RUNNER_PROFILE,
                "android_process_owner": True, "host_candidate_import": False,
                "interface_ref_id": SCRIPT_REF}

    def installed_script_interfaces(self):
        self._current()
        card = self.host.app.sequence_interfaces.get(isolated_python_interface_card().ref())
        if card != isolated_python_interface_card():
            _reject("script_interface_changed")
        return [card.model_dump(mode="json")]

    def execute(self, operation_id, payload, *, timeout_seconds, cancellation_check):
        self._current()
        if not 1 <= timeout_seconds <= 180:
            _reject("timeout_invalid")
        if cancellation_check():
            _reject("cancelled_before_start")
        encoded = _json(payload, _MAX_REQUEST_BYTES)
        with self._changed:
            if self._stopping:
                _reject("owner_stopping")
            if operation_id in self._operations:
                _reject("operation_already_active")
            self._operations[operation_id] = time.monotonic() + timeout_seconds
        stopped = threading.Event()

        def watch():
            while not stopped.wait(0.05):
                try:
                    with self._lock:
                        closing = self._stopping
                    cancelled = closing or self.host.scope != self.scope or cancellation_check()
                except Exception:
                    cancelled = True
                if cancelled:
                    # A cancellation may race native admission. Repeating the
                    # idempotent operation-specific cancel closes that race.
                    try:
                        self.native_port.cancel(operation_id)
                    except Exception:
                        pass

        watcher = threading.Thread(target=watch, name="android-sequence-native-cancel", daemon=True)
        native_failure = None
        try:
            watcher.start()
            raw = self.native_port.execute(operation_id, encoded, int(timeout_seconds * 1000))
            try:
                result = _envelope(raw)
            except MobileSequenceIsolationError as error:
                if error.native_failure is None:
                    raise
                native_failure = error
        finally:
            stopped.set()
            if watcher.ident is not None:
                watcher.join(0.2)
            # execute returns only after native cancel/unbind/pipe teardown.
            with self._changed:
                self._operations.pop(operation_id, None)
                self._changed.notify_all()
        self._current()
        with self._lock:
            closing = self._stopping
        if closing or cancellation_check():
            _reject("cancelled_after_execution")
        if native_failure is not None:
            raise native_failure
        return result

    @staticmethod
    def _passed(envelope, *, script_contracts=None):
        result = envelope["result"]
        counters = ("tests_run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")
        if (any(type(result.get(key)) is not int or result[key] < 0 for key in counters)
                or result["tests_run"] < 1 or result.get("passed") is not True
                or any(result[key] for key in counters[1:])):
            _reject("isolated_tests_not_passed")
        if script_contracts is not None and (
                type(result.get("script_contracts_checked")) is not int
                or result["script_contracts_checked"] != len(script_contracts)
                or result.get("script_contracts_hash") != sequence_canonical_hash(script_contracts)):
            _reject("isolated_script_contracts_not_verified")

    def test(self, frozen, *, cancellation_check):
        files = _files(frozen)
        from core.beichen_hub.contracts import AbilityProtocol
        protocol = AbilityProtocol.model_validate_json(frozen.protocol_json)
        if not any(node.node_type == ProtocolNodeType.SCRIPT for node in protocol.nodes):
            return self._test_composition(frozen, protocol, cancellation_check)
        contracts = []
        for node in protocol.nodes:
            if (node.node_type == ProtocolNodeType.SCRIPT and node.interface_ref is not None
                    and node.interface_ref.ref_id == SCRIPT_REF):
                binding = isolated_script_binding(self.host, protocol, node, frozen)
                contracts.append({"source_path": binding.source_path, "entrypoint": binding.handler.entrypoint,
                    "argument_names": sorted(json.loads(binding.spec.argument_bindings_json))})
        operation = "sequence_test_" + uuid4().hex
        payload = {"operation": "test", "files": files}
        if contracts:
            payload["script_contracts"] = contracts
        envelope = self.execute(operation, payload,
            timeout_seconds=60, cancellation_check=cancellation_check)
        self._passed(envelope, script_contracts=contracts or None)
        ref = "android-sequence-isolated-" + uuid4().hex
        material_hash = sequence_canonical_hash(frozen.material_payload())
        receipt = {"check_kind": "sandbox", "status": "passed", "subject_package_hash": frozen.package_hash,
            "receipt_id": ref, "checker": "android_native_isolated_python_unittest_v1",
            "freeze_ref": frozen.freeze_ref, "candidate_manifest_hash": frozen.candidate_manifest_hash,
            "material_hash": material_hash, "operation_id": operation,
            "evidence_hash": sequence_canonical_hash(envelope),
            "isolation": {key: envelope[key] for key in ("isolated", "uid", "pid", "internet_permission",
                "microphone_permission", "runner_profile")}, "test_result": envelope["result"]}
        if contracts:
            receipt["script_contracts_hash"] = sequence_canonical_hash(contracts)
        with self._lock:
            while len(self._evidence) >= 64:
                self._evidence.popitem(last=False)
            self._evidence[ref] = _TestEvidence(frozen, material_hash,
                _json(envelope, _MAX_ENVELOPE_BYTES), _json(receipt, _MAX_ENVELOPE_BYTES),
                _json(contracts, _MAX_ENVELOPE_BYTES) if contracts else None)
        return ref

    def _test_composition(self, frozen, protocol, cancellation_check):
        """Check real installed bindings; do not invent Python or pretend to run a model."""
        self._current()
        if cancellation_check():
            _reject("cancelled_before_start")
        activation = self.host.app.mobile_sequence_authoring.activation_owner
        if activation is None:
            _reject("activation_owner_unavailable")
        activation._current(frozen)
        bindings = activation._bindings(protocol, frozen)
        specs = activation._activation_specs(protocol, bindings)
        if cancellation_check():
            _reject("cancelled_after_execution")
        envelope = {"check_kind": "installed_composition", "protocol_id": protocol.protocol_id,
            "version": protocol.version, "node_types": [node.node_type.value for node in protocol.nodes],
            "owner_specs": specs, "business_execution": "not_run"}
        ref = "android-sequence-composition-" + uuid4().hex
        material_hash = sequence_canonical_hash(frozen.material_payload())
        receipt = {"check_kind": "sandbox", "status": "passed", "subject_package_hash": frozen.package_hash,
            "receipt_id": ref, "checker": "android_installed_composition_preflight_v1",
            "freeze_ref": frozen.freeze_ref, "candidate_manifest_hash": frozen.candidate_manifest_hash,
            "material_hash": material_hash, "evidence_hash": sequence_canonical_hash(envelope),
            "test_scope": "installed_node_contracts", "business_execution": "not_run"}
        with self._lock:
            while len(self._evidence) >= 64:
                self._evidence.popitem(last=False)
            self._evidence[ref] = _TestEvidence(frozen, material_hash,
                _json(envelope, _MAX_ENVELOPE_BYTES), _json(receipt, _MAX_ENVELOPE_BYTES))
        return ref

    def verify(self, receipt_ref, frozen):
        self._current()
        with self._lock:
            evidence = self._evidence.get(receipt_ref)
        if (evidence is None or evidence.frozen != frozen
                or evidence.material_hash != sequence_canonical_hash(frozen.material_payload())):
            _reject("owned_evidence_not_found")
        receipt = json.loads(evidence.receipt_json)
        if receipt.get("checker") == "android_installed_composition_preflight_v1":
            envelope = json.loads(evidence.envelope_json)
        else:
            envelope = _envelope(evidence.envelope_json)
            contracts = json.loads(evidence.script_contracts_json) if evidence.script_contracts_json is not None else None
            self._passed(envelope, script_contracts=contracts)
            if contracts is not None and receipt.get("script_contracts_hash") != sequence_canonical_hash(contracts):
                _reject("owned_evidence_changed")
        if receipt["evidence_hash"] != sequence_canonical_hash(envelope):
            _reject("owned_evidence_changed")
        return receipt


class IsolatedScriptHandler(TrustedScriptHandler):
    def load_verified(self):
        _reject("application_process_import_forbidden")


@dataclass(frozen=True, slots=True)
class PublishedIsolatedScriptBinding:
    pin: TrustedNodePin
    handler: IsolatedScriptHandler
    spec: OwnerBindingSpec
    files: tuple
    source_path: str
    service: MobileSequenceSandboxOwner
    package_hash: str
    context_source_node_id: None = None

    def __post_init__(self):
        if (self.pin != self.spec.pin or self.pin.interface_ref_id != SCRIPT_REF
                or self.handler.protocol_id != self.pin.protocol_id or self.handler.node_id != self.pin.node_id):
            _reject("script_binding_invalid")

    def publication_spec(self):
        return {"owner_kind": "android_isolated_python_v1", "card": self.spec.card().model_dump(mode="json"),
            "binding_hash": self.spec.binding_hash, "source_path": self.source_path,
            "source_sha256": self.handler.source_sha256, "entrypoint": self.handler.entrypoint,
            "package_hash": self.package_hash, "runner_profile": RUNNER_PROFILE,
            "argument_bindings": json.loads(self.spec.argument_bindings_json)}


def isolated_script_binding(host, protocol, node, frozen):
    owner = getattr(host.app, "mobile_sequence_sandbox", None)
    if type(owner) is not MobileSequenceSandboxOwner:
        _reject("native_owner_unavailable")
    owner._current()
    card = host.app.sequence_interfaces.get(node.interface_ref)
    if card != isolated_python_interface_card():
        _reject("script_interface_changed")
    declaration = node.metadata.get(BINDING_KEY)
    if not isinstance(declaration, dict) or set(declaration) != {"source_path", "entrypoint", "input_schema", "output_schema"}:
        _reject("script_declaration_invalid")
    source_path, entrypoint = declaration["source_path"], declaration["entrypoint"]
    _safe_path(source_path)
    if not source_path.endswith(".py") or not isinstance(entrypoint, str) or _ENTRYPOINT.fullmatch(entrypoint) is None:
        _reject("script_declaration_invalid")
    _files(frozen)
    source = next((item for item in frozen.files if item.path == source_path), None)
    if source is None:
        _reject("frozen_script_missing")
    source_hash = hashlib.sha256(source.content.encode("utf-8")).hexdigest()
    # These are frozen per-node restrictions of the registered generic owner,
    # not dynamically registered interfaces or dynamically granted permissions.
    input_schema, output_schema = _schema(declaration["input_schema"]), _schema(declaration["output_schema"])
    if input_schema.get("type") != "object" or output_schema.get("type") != "object":
        _reject("script_schema_invalid")
    restricted_card = card.model_copy(update={"input_schema": input_schema, "output_schema": output_schema})
    spec = OwnerBindingSpec.create(protocol, node.node_id, restricted_card,
        argument_bindings=node.metadata.get("tool_argument_bindings", {}),
        owner_id="android_native_isolated_python", permission_scope=card.permission_scope)
    directory = host.app.mobile_sequence_authoring._root() / frozen.candidate_id
    handler = IsolatedScriptHandler(protocol_id=protocol.protocol_id, node_id=node.node_id,
        module_name="android_isolated_candidate", source_path=directory / source_path,
        source_sha256=source_hash, interface_ref_id=SCRIPT_REF, entrypoint=entrypoint,
        profile="android_isolated_python_v1", effect_profile="isolated_data_transform",
        authority_class="protocol_parent_authority")
    return PublishedIsolatedScriptBinding(spec.pin, handler, spec, tuple(frozen.files), source_path, owner, frozen.package_hash)


class MobileIsolatedScriptOwnerPort(_OwnedNodePort):
    kind = "script"

    def _target_receipt(self, binding):
        return {"interface_ref_id": SCRIPT_REF, "source_sha256": binding.handler.source_sha256,
                "package_hash": binding.package_hash, "runner_profile": RUNNER_PROFILE}

    def _execute(self, binding, arguments, request, operation_id, cancelled):
        path = binding.handler.source_path
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != binding.handler.source_sha256:
            _reject("published_source_changed")
        return binding.service.execute(operation_id, {"operation": "run",
            "files": [{"path": item.path, "content": item.content} for item in binding.files],
            "source_path": binding.source_path, "entrypoint": binding.handler.entrypoint, "arguments": arguments},
            timeout_seconds=binding.spec.timeout_seconds, cancellation_check=cancelled)

    def _output(self, binding, envelope):
        output = envelope["result"].get("output")
        if not isinstance(output, dict) or any(key.startswith("_") for key in output):
            _reject("script_result_invalid")
        Draft202012Validator(_schema(binding.spec.card().output_schema)).validate(output)
        return output


def install_mobile_sequence_sandbox(host, native_port):
    """First-party composition, before activation restore; never model registration."""
    if getattr(host.app, "mobile_sequence_sandbox", None) is not None:
        _reject("owner_already_installed")
    owner = MobileSequenceSandboxOwner(host, native_port)
    owner._current()
    card = isolated_python_interface_card()
    current = [item for item in host.app.sequence_interface_store.load()
               if item.kind == card.kind and item.ref_id == card.ref_id]
    if current and current != [card]:
        _reject("script_interface_conflict")
    if not current:
        host.app.sequence_interface_store.save(card)
    host.app.sequence_interfaces.reload()
    host.app.mobile_sequence_sandbox = owner
    return owner
