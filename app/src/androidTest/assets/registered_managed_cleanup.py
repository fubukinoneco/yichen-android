"""Remove only the two settled entries from the completed managed test batch.

Uses the connected production owner and its normal native management port.
Does not remove published versions, receipts, assets, or task history.
"""

import json


ENTRY_REFS = (
    "android:skill:probe_skill_2f6e7a2bad734129babce5ca",
    "android:mcp:probe_mcp_2f6e7a2bad734129babce5ca",
)


def cleanup_registered_managed_entries(bridge, namespace):
    state, check = namespace["_state"], namespace["_check"]
    host = namespace["_scope"](bridge)
    owner, guard = bridge._require_owner(), state["guard"]
    check(owner.formal_host is host and owner.status()["state"] == "running",
          "managed_cleanup_original_owner_required")
    check(guard.count == 0 and guard.blocked == 0 and not state["runs"],
          "managed_cleanup_must_precede_new_business")
    old_no_live = guard.no_live
    guard.no_live = True

    def native(operation, payload):
        result = json.loads(bridge.component_invoke(
            "sequence", "managed." + operation, json.dumps(payload)))
        check(isinstance(result, dict) and "_host_error" not in result,
              "managed_cleanup_native_operation_failed_no_retry")
        return result

    before = native("snapshot", {})
    entries = {item["entry_ref"]: item for item in before["entries"]}
    present = set(entries).intersection(ENTRY_REFS)
    check(present in (set(), set(ENTRY_REFS)), "managed_cleanup_partial_pair_requires_review")
    revision = before["revision"]
    for index, entry_ref in enumerate(ENTRY_REFS if present else (), 1):
        native("save", {"operation": "remove", "entry_ref": entry_ref,
               "expected_revision": revision,
               "request_id": "cleanup_" + state["token"].replace("-", "") + "_" + str(index)})
        snapshot = native("snapshot", {})
        check(snapshot["revision"] == revision + 1, "managed_cleanup_revision_not_advanced")
        revision = snapshot["revision"]
    after = native("snapshot", {})
    check({item["entry_ref"]: item for item in after["entries"]} == {
        key: value for key, value in entries.items() if key not in ENTRY_REFS},
        "managed_cleanup_unrelated_entry_changed")
    check(guard.count == 0 and guard.blocked == 0, "managed_cleanup_network_attempted")
    guard.no_live = old_no_live
    return {"managed_entries_removed": bool(present), "already_absent": not present,
            "removed_entry_refs": list(ENTRY_REFS) if present else [],
            "existing_managed_entries_unchanged": True, "model_requests": 0,
            "published_versions_retained": True, "restart_required": bool(present)}
