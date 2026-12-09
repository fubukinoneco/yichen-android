"""One passive directory over the installed graph and managed Skill owners."""
from contextlib import nullcontext
from dataclasses import dataclass
from importlib import resources
import json

from core.beichen_hub.contracts import ProtocolDisclosure, sequence_canonical_hash
from core.beichen_hub.errors import HUB_CAPABILITY_UNKNOWN, HubRuntimeError
from mobile_beichen_managed_catalog import ManagedSkillEntry
from mobile_skill_contract import protocol_id_for_skill, skill_id_for_protocol


_OFFICIAL_NAMES = {
    "beichen.skill.authoring_guide": "skill-authoring",
    "beichen.xingshi.operating_guide": "xingshi-operating",
    "beichen.android.phone_control_guide": "android-phone-operation",
    "yichen.framework.operating_guide": "yichen-operating",
    "beichen.hub.operating_guide": "beichen-operating",
    "beichen.data_chart.design": "data-chart-design",
    "beichen.multimedia.read": "media-reading",
    "beichen.notes.organize": "note-organizing",
}


def display_flow(protocol):
    return {"status": "available", "display_only": True, "schema_version": 1,
        "entry_node": protocol.entry_node,
        "nodes": [{"id": node.node_id, "type": node.node_type.value, "title": node.title}
            for node in protocol.nodes],
        "edges": [{"from": edge.from_node, "to": edge.to_node,
                   **({"label": edge.label} if edge.label is not None else {})}
            for edge in protocol.bindings]}


@dataclass(frozen=True)
class _OfficialSkill:
    name: str
    metadata: dict
    body: str
    files: tuple
    flow: dict | None


def _read_official_skill(protocol):
    identifier = skill_id_for_protocol(protocol.protocol_id)
    name = _OFFICIAL_NAMES[identifier]
    directory = resources.files("mobile_official_skills").joinpath(name)
    header, frontmatter, body = directory.joinpath("SKILL.md").read_text(encoding="utf-8").split("---\n", 2)
    # Release files use the JSON subset of YAML frontmatter, requiring no new
    # Android dependency. Their text and graph are display material only.
    metadata = json.loads(frontmatter)
    if (header or metadata["name"] != name or not metadata["description"]
            or metadata["metadata"]["yichen-skill"] != identifier or not body.strip()):
        raise ValueError("Official Skill metadata does not match its release registration")
    manifest = [f"{name}/SKILL.md"]
    flow = None
    if metadata["metadata"].get("yichen-flow") == "flow.json":
        flow = json.loads(directory.joinpath("flow.json").read_text(encoding="utf-8"))
        if flow != display_flow(protocol):
            raise ValueError("Official Skill display graph does not match its release registration")
        manifest.append(f"{name}/flow.json")
    return _OfficialSkill(name, metadata, body.strip(), tuple(manifest), flow)


def _absent():
    raise HubRuntimeError(HUB_CAPABILITY_UNKNOWN, "The Skill is not available in the current directory.")


class MobileSkillCatalog:
    def __init__(self, app, *, official_protocols, managed=None):
        self.app, self.managed = app, managed
        self.official = {protocol.protocol_id: _read_official_skill(protocol) for protocol in official_protocols}
        if {skill_id_for_protocol(key) for key in self.official} != set(_OFFICIAL_NAMES):
            raise ValueError("The official Skill directory does not cover exactly the Android release")

    @property
    def store(self):
        owner = getattr(self.app, "sequence_activation_owner", None)
        return owner.store if owner is not None else None

    def _graph_entries(self, *, include_on_request, include_disabled):
        store = self.store
        with store.lock if store is not None else nullcontext():
            active = {item.protocol_id: item for item in self.app.sequence_protocols.list_protocols()}
            entries = {identifier: (protocol, "enabled", protocol.version)
                for identifier, protocol in active.items()
                if include_on_request or protocol.disclosure == ProtocolDisclosure.CORE}
            if include_disabled and store is not None:
                for identifier, head in store.heads.items():
                    if identifier not in active and identifier not in self.official:
                        key = (identifier, head["version"], head["definition_hash"])
                        state = "unavailable" if head["state"] == "enabled" else head["state"]
                        entries[identifier] = (store.protocols.get(key), state, head["version"])
            return entries

    def _graph_card(self, identifier, protocol, state, version, *, include_flow):
        owned = self.official.get(identifier)
        enabled = state == "enabled"
        card = {"skill_id": skill_id_for_protocol(identifier), "definition_ref": identifier,
            "display_name": protocol.protocol_name if protocol is not None else identifier,
            "description": (protocol.description or "")[:512] if protocol is not None else "",
            "source": "official" if owned is not None else "user",
            "version": version, "enabled": enabled, "state": state}
        if include_flow:
            card["flow"] = owned.flow if owned is not None else display_flow(protocol) if protocol is not None else None
        return card

    def _managed_entries(self, *, refresh=True):
        if self.managed is None:
            return {}
        with self.managed._lock:
            if refresh:
                self.managed.refresh()
            catalog, revision, rows = self.managed.settings.frozen()
            active = (catalog, revision, rows) == (self.managed.catalog, self.managed.revision, self.managed.rows)
            trusted = {item.spec.pin.interface_ref_id for item in self.managed.owner_bindings.skills} if active else set()
            result = {}
            for entry in catalog.entries:
                if not isinstance(entry, ManagedSkillEntry):
                    continue
                row = rows.get(entry.entry_ref)
                enabled = (entry.desired_enabled and row is not None and self._managed_ref(entry, row) in trusted)
                result[entry.entry_ref] = (entry, row, enabled)
            return result

    @staticmethod
    def _managed_ref(entry, row):
        from mobile_sequence_managed_nodes import _skill_interface_ref
        return _skill_interface_ref(entry.skill_ref, entry.content_sha256, row["projection"],
            display_name=entry.display_name, description=entry.description)

    @staticmethod
    def _managed_card(entry, row, enabled, *, include_flow):
        from mobile_beichen_managed_catalog import canonical_sha256
        return {"skill_id": entry.entry_ref, "definition_ref": entry.entry_ref, "display_name": entry.display_name,
            "description": entry.description[:512], "source": "managed", "enabled": enabled,
            "state": "enabled" if enabled else ("unavailable" if entry.desired_enabled else "disabled"),
            "version": (canonical_sha256([entry.model_dump(mode="json"), row["projection"]])[:16]
                        if row is not None else entry.content_sha256), **({"flow": None} if include_flow else {})}

    def cards(self, *, include_on_request=False, include_disabled=False, include_flow=False, refresh_managed=True):
        graphs = self._graph_entries(include_on_request=include_on_request, include_disabled=include_disabled)
        cards = [self._graph_card(key, *values, include_flow=include_flow) for key, values in graphs.items()]
        cards.extend(self._managed_card(*values, include_flow=include_flow)
            for values in self._managed_entries(refresh=refresh_managed).values() if include_disabled or values[2])
        return sorted(cards, key=lambda item: (item["source"], item["skill_id"]))

    def managed_route(self, identifier):
        if self.managed is None:
            _absent()
        values = self._managed_entries().get(identifier)
        if values is None or not values[2]:
            _absent()
        entry, row, _ = values
        reference = self._managed_ref(entry, row)
        binding = self.managed.resolve_tool_binding(reference)
        if binding is None:
            _absent()
        return binding

    def detail(self, skill_id, *, include_disabled=True, refresh_managed=True, include_managed_body=True):
        identifier = protocol_id_for_skill(skill_id)
        if identifier.startswith("android:skill:"):
            values = self._managed_entries(refresh=refresh_managed).get(identifier)
            if values is None or not include_disabled and not values[2]:
                _absent()
            entry, row, enabled = values
            result = self._managed_card(*values, include_flow=True)
            projection = row["projection"] if row is not None else {}
            result.update(input_schema=projection.get("input_schema"), output_schema=projection.get("output_schema"),
                content_sha256=entry.content_sha256, files=[])
            if enabled:
                reference = self._managed_ref(entry, row)
                result["owner_ref"] = reference
                if include_managed_body:
                    source = self.managed.skill_authoring_source(reference, result["version"])
                    result["body"] = source["authoring_source"]["content"]
            return result
        entries = self._graph_entries(include_on_request=True, include_disabled=include_disabled)
        if identifier not in entries:
            _absent()
        protocol, state, version = entries[identifier]
        owned = self.official.get(identifier)
        result = self._graph_card(identifier, protocol, state, version, include_flow=True)
        if protocol is not None:
            definition = protocol.model_dump(mode="json")
            result.update(definition=definition, definition_hash=sequence_canonical_hash(definition),
                input_schema=protocol.metadata.get("input_schema"), output_schema=protocol.metadata.get("output_schema"))
        if owned is not None:
            result.update(name=owned.name, metadata=owned.metadata, body=owned.body, files=list(owned.files))
        return result
