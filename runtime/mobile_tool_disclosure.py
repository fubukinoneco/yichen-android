"""Mutable directory references over the original immutable execution registry.

Directory revisions never reload the registry or change an execution catalog.
The original Executor journal, not this reference store, proves a write.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import json
import threading
from types import SimpleNamespace

from pydantic import Field, field_validator, model_validator

from core.beichen_hub.capabilities import registry as registry_module
from core.beichen_hub.capabilities.labels import capability_display_name
from mobile_business_guidance import capability_operation_guide, package_operation_guide
from core.beichen_hub.contracts import CapabilityExposureMode, CapabilityPackage, canonical_json_hash, utc_now
from core.beichen_hub.contracts.common import ContractModel
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError


TOOL_DISCOVERY_NAMES = frozenset({
    "beichen_describe_capability", "beichen_explore_package", "beichen_list_capabilities",
    "beichen_skill_list", "beichen_skill_describe",
})


class ToolDisclosureError(HubRuntimeError):
    def __init__(self, suffix):
        code = "mobile.beichen.tools.directory." + suffix
        super().__init__(code, code)


def _reject(suffix):
    raise ToolDisclosureError(suffix)


class ToolDirectoryPackage(CapabilityPackage):
    order: int = Field(default=0, ge=0, le=1_000_000)


class ToolDirectoryPlacement(ContractModel):
    capability_id: str = Field(min_length=1, max_length=128)
    package_id: str | None = Field(default=None, max_length=128)
    behavior_path: tuple[str, ...] = Field(default=(), max_length=4)
    order: int = Field(default=0, ge=0, le=1_000_000)

    @field_validator("behavior_path")
    @classmethod
    def path_segments(cls, value):
        if any(not part.strip() or len(part.strip()) > 128 for part in value):
            raise ValueError("directory path segments must have 1-128 characters")
        return tuple(part.strip() for part in value)


class ToolDirectoryChanges(ContractModel):
    packages: tuple[ToolDirectoryPackage, ...] = Field(default=(), max_length=128)
    tools: tuple[ToolDirectoryPlacement, ...] = Field(default=(), max_length=512)
    remove_package_ids: tuple[str, ...] = Field(default=(), max_length=128)
    remove_tool_ids: tuple[str, ...] = Field(default=(), max_length=512)

    @model_validator(mode="after")
    def unique_references(self):
        for added, removed in (([item.package_id for item in self.packages], self.remove_package_ids),
                ([item.capability_id for item in self.tools], self.remove_tool_ids)):
            if len(set(added)) != len(added) or len(set(removed)) != len(removed) or set(added) & set(removed):
                _reject("duplicate_reference")
        if not any((self.packages, self.tools, self.remove_package_ids, self.remove_tool_ids)):
            _reject("empty_change")
        return self


def _default_packages(catalog):
    return {item.package_id: ToolDirectoryPackage.model_validate(item.model_dump(mode="json"))
        for item in (*registry_module.BECHEN_CAPABILITY_PACKAGES, *catalog.packages)}


def _visible_tools(catalog):
    return {item.capability_id: item for item in catalog.capabilities
        if item.exposure_mode == CapabilityExposureMode.DISCOVERABLE and item.enabled and item.llm_callable}


def _card(definition, placement):
    return {"target_kind": "tool", "target_id": definition.capability_id,
        "capability_id": definition.capability_id, "llm_name": definition.llm_name,
        "display_name": capability_display_name(definition), "description": definition.description[:512],
        "package_id": placement.package_id, "behavior_path": list(placement.behavior_path),
        "order": placement.order, "definition_hash": definition.definition_hash,
        "side_effect": definition.side_effect.value, "directly_available": definition.foundational,
        "guide": capability_operation_guide(definition.capability_id)}


class MobileToolDisclosureDirectory:
    def __init__(self, author):
        self.author = author
        self._activating: set[int] = set()

    def _visible(self, catalog):
        visible = _visible_tools(catalog)
        registry = getattr(getattr(self.author.host, "app", None), "capability_registry", None)
        if registry is None:
            return visible
        with registry._lock:
            current = registry._history.get(registry._generation)
            if current is None:
                return {}
            eligible = {key for key, item in current.registrations.items()
                if item.definition.enabled and item.definition.llm_callable
                and item.definition.exposure_mode == CapabilityExposureMode.DISCOVERABLE
                and (not hasattr(catalog, "work_mode_id") or registry._visible(
                    item.definition, catalog.work_mode_id, catalog.control_mode))}
        return {key: item for key, item in visible.items() if key in eligible}

    @contextmanager
    def _database(self):
        with self.author._database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS tool_directory_versions (revision INTEGER PRIMARY KEY, "
                "workspace_id TEXT NOT NULL, person_id TEXT NOT NULL, expected_revision INTEGER NOT NULL, "
                "payload_json TEXT NOT NULL, payload_hash TEXT NOT NULL, execution_id TEXT NOT NULL UNIQUE, "
                "state TEXT NOT NULL, output_json TEXT NOT NULL, created_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS tool_directory_head (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
                "revision INTEGER NOT NULL)")
            yield db

    def _head(self, db):
        return db.execute("SELECT v.* FROM tool_directory_versions v JOIN tool_directory_head h "
            "ON h.revision=v.revision WHERE h.singleton=1").fetchone()

    def _payload(self, row):
        if row is None:
            return {"packages": [], "tools": []}
        if (row["workspace_id"], row["person_id"]) != (self.author.scope.workspace_id, self.author.scope.person_id):
            _reject("not_owned")
        payload = json.loads(row["payload_json"])
        output = json.loads(row["output_json"])
        if (canonical_json_hash(payload) != row["payload_hash"] or output.get("directory_hash") != row["payload_hash"]
                or output.get("revision") != row["revision"] or output.get("previous_revision") != row["expected_revision"]):
            _reject("frozen_revision_changed")
        for item in payload["packages"]:
            ToolDirectoryPackage.model_validate(item)
        for item in payload["tools"]:
            ToolDirectoryPlacement.model_validate(item)
        if row["revision"] not in self._activating:
            if row["state"] != "completed":
                _reject("unknown_not_replayed")
            self.author._confirmed_execution(row["execution_id"], "rearrange_directory", row["expected_revision"],
                output, identity_key="expected_revision")
        return payload

    def _merge(self, changes, payload, catalog):
        changes = ToolDirectoryChanges.model_validate(changes)
        packages = {item["package_id"]: ToolDirectoryPackage.model_validate(item) for item in payload["packages"]}
        tools = {item["capability_id"]: ToolDirectoryPlacement.model_validate(item) for item in payload["tools"]}
        visible = self._visible(catalog)
        for item in changes.tools:
            if item.capability_id not in visible:
                _reject("tool_not_currently_visible")
            tools[item.capability_id] = item
        for key in changes.remove_tool_ids:
            if key not in tools:
                _reject("tool_reference_not_owned")
            tools.pop(key)
        for item in changes.packages:
            packages[item.package_id] = item
        for key in changes.remove_package_ids:
            if key not in packages:
                _reject("package_reference_not_owned")
            packages.pop(key)
        if len(packages) > 128 or len(tools) > 512:
            _reject("reference_limit")
        declarations = {**_default_packages(catalog), **packages}
        for item in declarations.values():
            parent, seen = item.parent_package_id, {item.package_id}
            while parent is not None:
                if parent in seen or parent not in declarations:
                    _reject("package_parent_invalid")
                seen.add(parent)
                parent = declarations[parent].parent_package_id
        for definition in visible.values():
            placement = tools.get(definition.capability_id)
            package_id = placement.package_id if placement is not None else definition.package_id
            if package_id is not None and package_id not in declarations:
                _reject("package_reference_missing")
        return {"packages": [packages[key].model_dump(mode="json") for key in sorted(packages)],
            "tools": [tools[key].model_dump(mode="json") for key in sorted(tools)]}

    def prepare(self, changes, expected_revision, catalog):
        with self._database() as db:
            if db.execute("SELECT 1 FROM tool_directory_versions WHERE state!='completed'").fetchone() is not None:
                _reject("unknown_not_replayed")
            row = self._head(db)
            revision = row["revision"] if row is not None else 0
            if expected_revision != revision:
                _reject("revision_conflict")
            payload = self._payload(row)
        return self._merge(changes, payload, catalog)

    def rearrange(self, changes, expected_revision, context):
        payload = self.prepare(changes, expected_revision, context.catalog_snapshot)
        revision = expected_revision + 1
        output = {"revision": revision, "previous_revision": expected_revision, "state": "rearranged",
            "directory_hash": canonical_json_hash(payload), "execution_registry_changed": False,
            "registry_generation": context.catalog_snapshot.generation}
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 512 * 1024:
            _reject("material_too_large")
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._head(db)
            if (row["revision"] if row is not None else 0) != expected_revision:
                _reject("revision_conflict")
            if db.execute("SELECT 1 FROM tool_directory_versions WHERE state!='completed'").fetchone() is not None:
                _reject("unknown_not_replayed")
            db.execute("INSERT INTO tool_directory_versions VALUES (?,?,?,?,?,?,?,?,?,?)",
                (revision, self.author.scope.workspace_id, self.author.scope.person_id, expected_revision,
                 encoded, output["directory_hash"], str(context.current_execution_id), "pending",
                 json.dumps(output, sort_keys=True), utc_now().isoformat()))
        try:
            self._activating.add(revision)
            with self._database() as db:
                pending = db.execute("SELECT * FROM tool_directory_versions WHERE revision=?", (revision,)).fetchone()
                if self._payload(pending) != payload:
                    _reject("readback_mismatch")
                db.execute("UPDATE tool_directory_versions SET state='completed' WHERE revision=? AND state='pending'", (revision,))
                db.execute("INSERT INTO tool_directory_head VALUES (1,?) ON CONFLICT(singleton) "
                    "DO UPDATE SET revision=excluded.revision", (revision,))
        except Exception as error:
            with self._database() as db:
                db.execute("UPDATE tool_directory_versions SET state='uncertain' WHERE revision=? AND state='pending'", (revision,))
            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                "The directory revision outcome is unknown; inspect its original execution, do not repeat it.") from error
        finally:
            self._activating.discard(revision)
        return output

    def project(self, catalog, *, include_overrides=False):
        with self._database() as db:
            row = self._head(db)
            unresolved = db.execute("SELECT revision FROM tool_directory_versions WHERE state!='completed' "
                "ORDER BY revision LIMIT 1").fetchone()
        revision, state, reason = (row["revision"] if row is not None else 0), "completed", None
        try:
            payload = self._payload(row)
        except Exception as error:
            payload, state = {"packages": [], "tools": []}, "unavailable"
            reason = getattr(error, "code", "mobile.beichen.tools.directory.original_execution_not_confirmed")
        packages = {**_default_packages(catalog), **{item["package_id"]: ToolDirectoryPackage.model_validate(item)
            for item in payload["packages"]}}
        placements = {item["capability_id"]: ToolDirectoryPlacement.model_validate(item) for item in payload["tools"]}
        cards, included = [], set()
        for definition in self._visible(catalog).values():
            placement = placements.get(definition.capability_id, ToolDirectoryPlacement(
                capability_id=definition.capability_id, package_id=definition.package_id,
                behavior_path=definition.behavior_path))
            # A retained reference never manufactures execution eligibility.
            if placement.package_id is not None and placement.package_id not in packages:
                placement = ToolDirectoryPlacement(capability_id=definition.capability_id,
                    package_id=definition.package_id, behavior_path=definition.behavior_path)
            cards.append(_card(definition, placement))
            cursor, seen = placement.package_id, set()
            while cursor in packages and cursor not in seen:
                seen.add(cursor)
                included.add(cursor)
                cursor = packages[cursor].parent_package_id
        result = {"revision": revision, "state": state, "unavailable_reason": reason,
            "unresolved_revision": unresolved[0] if unresolved is not None else None,
            "directory_hash": canonical_json_hash(payload), "execution_registry_changed": False,
            "packages": [{**item.model_dump(mode="json"), "guide": package_operation_guide(item.package_id)} for item in sorted(
                (packages[key] for key in included), key=lambda item: (item.order, item.package_id))],
            "tools": sorted(cards, key=lambda item: (item["order"], item["capability_id"]))}
        if include_overrides:
            result["overrides"] = payload
        return result

    def render(self, catalog):
        from mobile_tool_navigation import capability_navigation_kind

        supplied = {tool.name for tool in catalog.tools}
        available = supplied & TOOL_DISCOVERY_NAMES
        if not available:
            return ""
        describe = "beichen_describe_capability" in available
        explore = "beichen_explore_package" in available
        search = "beichen_list_capabilities" in available
        lines = ["Tools / MCP / Skill"]
        if describe or explore or search:
            projection = self.project(catalog)
            app = self.author.host.app
            for item in projection["tools"]:
                if item["llm_name"] in supplied:
                    continue
                kind = capability_navigation_kind(app, item["capability_id"])
                if kind == "mcp" or kind == "tool" and item["package_id"] is None:
                    lines.append(f"- [{kind}] {item['llm_name']} [{item['capability_id']}]: {item['description'][:160]}")
            if explore:
                for item in projection["packages"]:
                    if item["parent_package_id"] is None:
                        lines.append(f"- [tool_package] {item['display_name']} (package_id={item['package_id']}): "
                            f"{item['description'][:160]}")
        guidance = ["Use tools already supplied in this request directly."]
        tool_guidance = ("For a known exact tool name, use beichen_describe_capability only if its definition or needed specialized instructions are missing"
            if describe else "")
        if search:
            tool_guidance += ("; use " if tool_guidance else "Use ") + "beichen_list_capabilities to search by intent"
        if explore:
            tool_guidance += ("; use " if tool_guidance else "Use ") + "beichen_explore_package to browse packages"
        if tool_guidance:
            guidance.append(tool_guidance + ".")
        skill_list = "beichen_skill_list" in available
        skill_describe = "beichen_skill_describe" in available
        if skill_list and skill_describe:
            guidance.append("To discover and read Skill entries, use beichen_skill_list and beichen_skill_describe with the exact skill_id.")
        elif skill_list:
            guidance.append("Use beichen_skill_list to discover Skill entries.")
        elif skill_describe:
            guidance.append("Use beichen_skill_describe with the exact skill_id to read a Skill.")
        guidance.append("Directory references do not grant execution permission. Already disclosed tools retain their exact execution pins.")
        if describe or explore or search:
            guidance.append("Workbench task delegation and component-page materials use their registered tools here, "
                "not a separate framework capability directory or dynamic invoke envelope.")
        lines.append(" ".join(guidance))
        return "\n".join(lines)


_PROMPT_DIRECTORY = ContextVar("android_tool_disclosure_prompt", default=None)
_PROMPT_LOCK = threading.RLock()


def install_tool_disclosure_prompt(manager, directory):
    """Scope the Android renderer to one manager without mutating vendor files."""
    from core.beichen_hub.prompting import manager as manager_module
    from mobile_tool_contract_feedback import install_mobile_prompt_contracts
    install_mobile_prompt_contracts(manager)
    with _PROMPT_LOCK:
        if not getattr(manager_module.render_tool_navigation, "android_tool_disclosure", False):
            original_renderer = manager_module.render_tool_navigation

            @wraps(original_renderer)
            def render(*, catalog, **kwargs):
                active = _PROMPT_DIRECTORY.get()
                if active is None:
                    return original_renderer(catalog=catalog, **kwargs)
                kwargs["sequence_catalog"] = None
                remainder = original_renderer(catalog=SimpleNamespace(capabilities=[], packages=[],
                    control_mode=catalog.control_mode), **kwargs)
                return "\n\n".join(part for part in (active.render(catalog), remainder) if part)

            render.android_tool_disclosure = True
            manager_module.render_tool_navigation = render
    if getattr(manager, "_android_tool_disclosure", None) is directory:
        return
    original_freeze = manager.freeze

    @wraps(original_freeze)
    def freeze(*args, **kwargs):
        token = _PROMPT_DIRECTORY.set(directory)
        try:
            return original_freeze(*args, **kwargs)
        finally:
            _PROMPT_DIRECTORY.reset(token)

    manager.freeze = freeze
    manager._android_tool_disclosure = directory
