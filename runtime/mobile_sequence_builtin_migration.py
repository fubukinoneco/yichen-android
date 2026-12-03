"""Reference-only revisions of verified private Sequence publications.

Original packages, approvals, owner pins and run journals remain audit sources.
The release certificate is not a new sandbox result, publication or tool grant.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json

from core.beichen_hub.contracts import AbilityProtocol, ProtocolNodeType, canonical_json_hash, sequence_canonical_hash
from core.beichen_hub.errors import HubRuntimeError


POLICY_ID = "android_builtin_references_0171_v1"
PHONE_ID = "beichen.android.phone_control_guide"
SEQUENCE_ID = "beichen.sequence.authoring_guide"
TARGET_VERSIONS = {PHONE_ID: "2.1.0", SEQUENCE_ID: "1.0.12"}
_COMPATIBLE_RELEASE_HEADS = {PHONE_ID: frozenset({"2.1.0", "2.1.1"}),
    SEQUENCE_ID: frozenset({"1.0.12", "1.0.13", "1.0.14"})}


def graph_key(protocol):
    return (protocol.protocol_id, protocol.version, sequence_canonical_hash(protocol.model_dump(mode="json")))


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _reject(reason):
    raise HubRuntimeError("mobile.sequence.builtin_reference_migration." + reason,
        "Builtin reference revision blocked: " + reason + ". Original private material was not changed.")


@dataclass(frozen=True)
class ReferenceRevision:
    source: AbilityProtocol
    frozen: object
    protocol: AbilityProtocol
    bindings: object
    extra: dict
    certificate: dict
    package_hash: str


class BuiltinReferenceMigration:
    def __init__(self, owner):
        self.owner, self.store = owner, owner.store
        self.sources, self.revisions, self.by_target, self.failures = {}, {}, {}, {}
        self.blocked_protocol_ids = set()
        self.legacy = {(key[0], key[1]): key for key in self.store.protocols if key[0] in TARGET_VERSIONS}
        from mobile_phone_operation import historical_phone_operation_protocols
        from mobile_skill_guidance import historical_standard_guidance_protocols, standard_guidance_protocols
        current = {item.protocol_id: item for item in standard_guidance_protocols()}
        release_pins = {(item.protocol_id, item.version): item for item in (
            *historical_phone_operation_protocols(), *historical_standard_guidance_protocols(), *current.values())}
        compatible = {graph_key(item) for (identifier, version), item in release_pins.items()
            if version in _COMPATIBLE_RELEASE_HEADS.get(identifier, ())
            and self.store.protocols.get(graph_key(item)) == item}
        targets = {identifier: release_pins.get((identifier, version))
            for identifier, version in TARGET_VERSIONS.items()}
        self.targets = {identifier: item if item is not None
            and self.store.protocols.get(graph_key(item)) == item else None for identifier, item in targets.items()}
        self.current_builtins = {identifier: current[identifier] for identifier in TARGET_VERSIONS
            if identifier in current and current[identifier].version in _COMPATIBLE_RELEASE_HEADS[identifier]
            and self.store.protocols.get(graph_key(current[identifier])) == current[identifier]}
        # Older compatible heads can already be pinned by private publications.
        # Retain their eligibility so 0171 certificates are reconstructed exactly.
        self.eligible_builtin_keys = frozenset(compatible)
        self.eligible_builtin_versions = frozenset(key[:2] for key in compatible)
        # A guide-only release may advance the official reading head without
        # changing the approved 0171 target or any existing migration certificate.
        self.active = all(item is not None and identifier in self.current_builtins
            and self.store.heads.get(identifier, {}) == {
                "protocol_id": identifier, "version": current[identifier].version,
                "definition_hash": graph_key(current[identifier])[2], "state": "enabled", "revision": 1}
            for identifier, item in self.targets.items())
        self.result = {"policy_id": POLICY_ID, "status": "not_applicable", "targets": dict(TARGET_VERSIONS),
            "changed": [], "rejected": [], "remaining_active_old_builtin_refs": 0,
            "original_publications_preserved": True, "resumed_tasks": False, "grants_created": False}

    def _node(self, node, target, *, old_phone_guide=False):
        metadata = deepcopy(node.metadata)
        value = metadata["android_protocol_binding_v1"]
        if old_phone_guide:
            if value.get("input_bindings") != {}:
                _reject("old_phone_guide_inputs_not_empty")
            value["input_bindings"] = {"request": {"literal": {"action": "catalog"}}}
        value["version"] = target.version
        return node.model_copy(update={"metadata": metadata})

    def normalize(self, protocol):
        """Only new candidate references change, before the normal freeze/test."""
        if not self.active:
            return protocol
        nodes = []
        for node in protocol.nodes:
            value = node.metadata.get("android_protocol_binding_v1") if node.node_type == ProtocolNodeType.PROTOCOL else None
            if not isinstance(value, dict) or set(value) != {"protocol_id", "version", "input_bindings"}:
                nodes.append(node)
                continue
            identifier, version = value["protocol_id"], value["version"]
            if identifier in TARGET_VERSIONS and (identifier, version) not in self.eligible_builtin_versions:
                if (identifier, version) not in self.legacy:
                    _reject("unknown_builtin_version")
                node = self._node(node, self.targets[identifier],
                    old_phone_guide=identifier == PHONE_ID and version.startswith("1."))
            else:
                choices = [item for key, item in self.revisions.items() if key[:2] == (identifier, version)]
                if len(choices) == 1:
                    node = self._node(node, choices[0].protocol)
                elif any(key[:2] == (identifier, version) for key in self.failures):
                    _reject("private_dependency_revision_blocked")
            nodes.append(node)
        return AbilityProtocol.model_validate(protocol.model_copy(update={"nodes": nodes}).model_dump(mode="json"))

    def add_source(self, protocol, frozen):
        if not self.active:
            return
        key = graph_key(protocol)
        self.sources[key] = (protocol, frozen)
        try:
            self._derive(key, set())
        except Exception as error:
            self.failures[key] = getattr(error, "code", "mobile.sequence.builtin_reference_migration.invalid_source")

    def _derive(self, key, visiting):
        if key in self.revisions:
            return self.revisions[key].protocol
        if key in self.failures:
            _reject("private_dependency_revision_blocked")
        if key in visiting or len(visiting) >= 8:
            _reject("dependency_cycle_or_depth")
        protocol, frozen = self.sources[key]
        nodes, target_keys, changed = [], {}, False
        for node in protocol.nodes:
            if node.node_type != ProtocolNodeType.PROTOCOL:
                nodes.append(node)
                continue
            spec = self.store.extra_specs.get((key, node.node_id))
            if not isinstance(spec, dict):
                _reject("missing_original_dependency_pin")
            child_key = (spec["protocol_id"], spec["version"], spec["definition_hash"])
            child = self.store.protocols.get(child_key)
            if child is None:
                _reject("missing_dependency")
            if child_key[0] in TARGET_VERSIONS:
                target = child if child_key in self.eligible_builtin_keys else self.targets[child_key[0]]
            elif child_key in self.sources:
                target = self._derive(child_key, visiting | {key})
            else:
                target = child
            if graph_key(target) != child_key:
                changed = True
                node = self._node(node, target,
                    old_phone_guide=child_key[0] == PHONE_ID and child_key[1].startswith("1."))
            target_keys[node.node_id] = graph_key(target)
            nodes.append(node)
        if not changed:
            return protocol
        subject = {"policy_id": POLICY_ID, "source": list(key), "nodes": [item.model_dump(mode="json") for item in nodes]}
        version = protocol.version[:32] + ".android171." + canonical_json_hash(subject)[:16]
        revised = AbilityProtocol.model_validate(protocol.model_copy(update={"version": version, "nodes": nodes}).model_dump(mode="json"))
        target_key = graph_key(revised)
        if any(item[:2] == target_key[:2] and item != target_key for item in self.store.protocols):
            _reject("revision_version_collision")
        bindings = self.owner._bindings(revised, frozen, restoring=True)
        restored = {node_id: {"protocol_id": child[0], "version": child[1], "definition_hash": child[2]}
            for node_id, child in target_keys.items()}
        extra = self.owner._activation_specs(revised, bindings, restored_specs=restored)
        certificate = {"policy_id": POLICY_ID,
            "identity": {"workspace_id": self.owner.scope.workspace_id, "person_id": self.owner.scope.person_id},
            "source": {"protocol_id": key[0], "version": key[1], "definition_hash": key[2],
                "package_hash": frozen.package_hash, "candidate_id": frozen.candidate_id},
            "target": {"protocol_id": target_key[0], "version": target_key[1], "definition_hash": target_key[2]},
            "definition": revised.model_dump(mode="json"), "owner_bindings": extra,
            "scope": "builtin_references_only", "new_test_or_approval": False, "grants_created": False}
        package_hash = canonical_json_hash(certificate)
        revision = ReferenceRevision(protocol, frozen, revised, bindings, extra, certificate, package_hash)
        self.owner._install_material(revised, bindings, package_hash, extra)
        self.revisions[key] = revision
        self.by_target[target_key] = revision
        return revised

    @staticmethod
    def _schema(db):
        db.execute("CREATE TABLE IF NOT EXISTS sequence_builtin_reference_revisions ("
            "policy_id TEXT NOT NULL, protocol_id TEXT NOT NULL, source_version TEXT NOT NULL, "
            "source_definition_hash TEXT NOT NULL, target_version TEXT NOT NULL, target_definition_hash TEXT NOT NULL, "
            "package_hash TEXT NOT NULL, certificate_json TEXT NOT NULL, "
            "PRIMARY KEY(policy_id,protocol_id,source_version,source_definition_hash), UNIQUE(protocol_id,target_version))")

    def _bad_closure(self, key, blocked, visiting=None):
        if key in blocked:
            return True
        visiting = set() if visiting is None else visiting
        if key in visiting:
            return True
        protocol = self.store.protocols.get(key)
        if protocol is None:
            return True
        for node in protocol.nodes:
            if node.node_type == ProtocolNodeType.PROTOCOL:
                spec = self.store.extra_specs.get((key, node.node_id))
                if not isinstance(spec, dict) or self._bad_closure(
                        (spec["protocol_id"], spec["version"], spec["definition_hash"]), blocked, visiting | {key}):
                    return True
        return False

    def finish(self):
        if not self.active:
            return self.result
        app = self.owner.host.app
        if app.runtime.lifecycle_status.value != "starting" or any(self.store.active_dispatch_leases.values()):
            self.result["status"] = "deferred_until_restart"
            return self.result
        blocked = set(self.failures)
        with self.owner._provider()._database() as db:
            self._schema(db)
            for source, revision in self.revisions.items():
                collision = db.execute("SELECT policy_id,source_version,source_definition_hash FROM sequence_builtin_reference_revisions "
                    "WHERE protocol_id=? AND target_version=?", (source[0], revision.protocol.version)).fetchone()
                if collision is not None and tuple(collision) != (POLICY_ID, source[1], source[2]):
                    blocked.update((source, graph_key(revision.protocol)))
                    self.failures[source] = "mobile.sequence.builtin_reference_migration.certificate_version_collision"
                    continue
                row = db.execute("SELECT * FROM sequence_builtin_reference_revisions WHERE policy_id=? AND protocol_id=? "
                    "AND source_version=? AND source_definition_hash=?", (POLICY_ID, *source)).fetchone()
                if row is not None and (row["target_version"] != revision.protocol.version
                        or row["target_definition_hash"] != graph_key(revision.protocol)[2]
                        or row["package_hash"] != revision.package_hash
                        or row["certificate_json"] != _json(revision.certificate)):
                    blocked.add(source)
                    blocked.add(graph_key(revision.protocol))
                    self.failures[source] = "mobile.sequence.builtin_reference_migration.certificate_changed"
            invalid = {key for key in self.sources if self._bad_closure(
                graph_key(self.revisions[key].protocol) if key in self.revisions else key, blocked)}
            for key in invalid:
                self.failures.setdefault(key, "mobile.sequence.builtin_reference_migration.dependency_revision_blocked")
            good = {key: item for key, item in self.revisions.items() if key not in invalid}
            for source, revision in good.items():
                db.execute("INSERT OR IGNORE INTO sequence_builtin_reference_revisions VALUES (?,?,?,?,?,?,?,?)",
                    (POLICY_ID, *source, revision.protocol.version, graph_key(revision.protocol)[2],
                     revision.package_hash, _json(revision.certificate)))
            changed_heads = []
            for identifier, head in tuple(self.store.heads.items()):
                source = (identifier, head["version"], head["definition_hash"])
                revision = good.get(source) or self.by_target.get(source)
                original = graph_key(revision.source) if revision is not None else source
                if original in invalid:
                    self.blocked_protocol_ids.add(identifier)
                    continue
                if revision is None or original not in good:
                    continue
                target = graph_key(revision.protocol)
                if source == target:
                    continue
                count = db.execute("UPDATE sequence_activation_heads SET version=?,definition_hash=?,revision=revision+1 "
                    "WHERE protocol_id=? AND version=? AND definition_hash=? AND revision=? AND state=?",
                    (target[1], target[2], identifier, head["version"], head["definition_hash"], head["revision"], head["state"])).rowcount
                if count != 1:
                    _reject("head_revision_conflict")
                changed_heads.append({**head, "version": target[1], "definition_hash": target[2], "revision": head["revision"] + 1})
        for head in changed_heads:
            self.store.heads[head["protocol_id"]] = head
        # Eligibility is separate from evidence. No old graph, package, owner
        # pin, source file or audit row is deleted or rewritten by retirement.
        retired = {key for key in self.store.protocols if key[0] in TARGET_VERSIONS
            and key not in self.eligible_builtin_keys}
        retired.update(good)
        retired.update(invalid)
        retired.update(graph_key(item.protocol) for key, item in self.revisions.items() if key in invalid)
        self.store.reference_retired_keys = frozenset(retired)
        self.revisions = good
        self.by_target = {graph_key(item.protocol): item for item in good.values()}
        self.result.update({"status": "partial" if self.failures else "completed",
            "changed": [{"protocol_id": key[0], "source_version": key[1], "version": item.protocol.version}
                for key, item in good.items()],
            "rejected": [{"protocol_id": key[0], "version": key[1], "reason": reason}
                for key, reason in self.failures.items()]})
        return self.result

    def inventory(self):
        entries, stale, seen = [], [], set()

        def visit(key):
            if key in seen:
                return
            seen.add(key)
            protocol = self.store.protocols.get(key)
            if protocol is None or key in getattr(self.store, "reference_retired_keys", ()):
                stale.append({"protocol_id": key[0], "version": key[1], "reason": "definition_not_eligible"})
                return
            for node in protocol.nodes:
                if node.node_type != ProtocolNodeType.PROTOCOL:
                    continue
                spec = self.store.extra_specs.get((key, node.node_id), {})
                child = (spec.get("protocol_id"), spec.get("version"), spec.get("definition_hash"))
                if child[0] in TARGET_VERSIONS:
                    row = {"parent_protocol_id": key[0], "parent_version": key[1], "node_id": node.node_id,
                        "protocol_id": child[0], "version": child[1], "definition_hash": child[2]}
                    entries.append(row)
                    if child not in self.eligible_builtin_keys:
                        stale.append(row)
                visit(child)

        heads = []
        for head in self.store.heads.values():
            if head["protocol_id"] in self.blocked_protocol_ids or self.owner._bundled(head["protocol_id"]):
                continue
            heads.append(dict(head))
            visit((head["protocol_id"], head["version"], head["definition_hash"]))
        return {"policy_id": POLICY_ID, "targets": dict(TARGET_VERSIONS), "heads": heads,
            "builtin_references": entries, "stale_references": stale, "remaining_active_old_builtin_refs": len(stale),
            "blocked_protocol_ids": sorted(self.blocked_protocol_ids), "historical_audit_rewritten": False,
            "passed": not stale and not self.blocked_protocol_ids,
            "inventory_complete": not stale and not self.blocked_protocol_ids}
