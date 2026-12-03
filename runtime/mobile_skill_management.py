"""Native Tool / MCP / Skill views over the current Android owners."""

from core.beichen_hub.errors import HubRuntimeError
from mobile_beichen_managed_catalog import ManagedMCPEntry
from mobile_sequence_management import (
    MobileSequenceManagementError, _identifier, _json, _keys, _reject,
    invoke_sequence_management,
)
from mobile_skill_contract import protocol_id_for_skill, skill_id_for_protocol


def _public_graph_record(record):
    value = dict(record)
    if "protocol_id" in value:
        value["skill_id"] = skill_id_for_protocol(value.pop("protocol_id"))
    if "protocol_name" in value:
        value["display_name"] = value.pop("protocol_name")
    if "protocol_version" in value:
        value["skill_version"] = value.pop("protocol_version")
    return value


def _ordinary_tool_tree(tree, ordinary_ids):
    tools = [card for card in tree["tools"] if card["capability_id"] in ordinary_ids]
    parents = {card["package_id"]: card["parent_package_id"] for card in tree["packages"]}
    retained = set()
    for card in tools:
        package = card["package_id"]
        while package in parents and package not in retained:
            retained.add(package)
            package = parents[package]
    return {**tree, "tools": tools,
        "packages": [card for card in tree["packages"] if card["package_id"] in retained]}


def _active_skill_catalog(owner):
    catalog = owner.app.mobile_skill_catalog
    settings = owner.sequence_managed_settings
    from mobile_tool_navigation import capability_navigation_kind

    source_registry = owner.app.capability_registry
    inspection = source_registry.inspection_snapshot()
    ordinary_ids = {card["capability_id"] for card in inspection["tools"]
        if capability_navigation_kind(owner.app, card["capability_id"]) == "tool"}
    # Classification must refer to the same registrations as the inspection.
    if source_registry.generation != inspection["generation"]:
        _reject("management_generation_changed")
    registry = _ordinary_tool_tree(inspection, ordinary_ids)
    registry["registered_capabilities"] = len(ordinary_ids)
    registry["d0_capability_ids"] = [key for key in inspection["d0_capability_ids"] if key in ordinary_ids]
    if directory := registry.get("disclosure_directory"):
        registry["disclosure_directory"] = _ordinary_tool_tree(directory, ordinary_ids)

    mcps = []
    if settings is not None:
        managed, _, rows = settings.frozen()
        for entry in managed.entries:
            if isinstance(entry, ManagedMCPEntry):
                name = rows.get(entry.entry_ref, {}).get("projection", {}).get("display_name", entry.entry_ref)
                mcps.append({"mcp_id": entry.entry_ref, "display_name": name,
                    "configured": entry.desired_enabled, "tools": [
                        {"tool_ref": tool.managed_tool_ref, "display_name": tool.display_name,
                         "description": tool.description} for tool in entry.tools]})
    return {"registry": registry, "mcp": mcps,
        "skills": catalog.cards(include_on_request=True, include_disabled=True, include_flow=True, refresh_managed=False)}


def _skill_definition(owner, payload):
    _keys(payload, ("skill_id", "expected_source", "expected_version"))
    skill_id = _identifier(payload["skill_id"])
    if not all(isinstance(payload[key], str) and 1 <= len(payload[key]) <= 256
            for key in ("expected_source", "expected_version")):
        _reject()
    detail = owner.app.mobile_skill_catalog.detail(skill_id, refresh_managed=False)
    if (detail["skill_id"] != skill_id or detail["source"] != payload["expected_source"]
            or detail["version"] != payload["expected_version"]):
        _reject("management_generation_changed")
    if isinstance(detail.get("definition"), dict):
        detail = {**detail, "definition": _public_graph_record(detail["definition"])}
    if detail["source"] == "user":
        items = owner.app.sequence_activation_owner.lifecycle(protocol_id=detail["definition_ref"])["items"]
        if items:
            if items[0]["version"] != detail["version"] or (detail["state"] != "unavailable"
                    and items[0]["state"] != detail["state"]):
                _reject("management_generation_changed")
            detail = {**detail, "lifecycle": _public_graph_record(items[0])}
    return detail


def invoke_skill_catalog(owner, operation, payload):
    """Read owner projections without creating a model call or a disclosure receipt."""
    host = owner.formal_host
    # Managed writes may recheck identity while holding their settings lock.
    # Fence both ends of this read without reversing that lock order.
    host.identity.authorize(host.scope, action="mobile.runtime.boundary")
    if operation == "snapshot":
        _keys(payload)
        result = _active_skill_catalog(owner)
    else:
        try:
            result = _skill_definition(owner, payload)
        except HubRuntimeError as error:
            raise MobileSequenceManagementError("management_skill_unavailable") from error
    host.identity.authorize(host.scope, action="mobile.runtime.boundary")
    return _json(result)


def invoke_skill_management(owner, operation, payload):
    """Map native Skill names onto the same authorization, CAS and history owner."""
    legacy_operation = "management.protocol" if operation == "management.skill" else operation
    if "protocol_id" in payload or operation == "management.protocol":
        _reject()
    if "skill_id" in payload:
        if operation not in {"management.lifecycle", "management.skill", "management.journal",
                "management.set_enabled", "management.remove"}:
            _reject()
        payload = dict(payload)
        skill_id = _identifier(payload.pop("skill_id"))
        payload["protocol_id"] = protocol_id_for_skill(skill_id)
    result = invoke_sequence_management(owner, legacy_operation, payload)
    if operation == "management.snapshot":
        result = result["management"]
    if "protocol_generation" in result:
        result["skill_generation"] = result.pop("protocol_generation")
    if isinstance(result.get("items"), list):
        result["items"] = [_public_graph_record(item) for item in result["items"]]
    for key in ("definition", "lifecycle", "package"):
        if isinstance(result.get(key), dict):
            result[key] = _public_graph_record(result[key])
    return _public_graph_record(result)
